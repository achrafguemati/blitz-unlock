"""Unit tests for blitz-cli core modules."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from blitz_cli.asar import (
    derive_unpack_glob,
    parse_asar_header,
    repack_asar,
    require_node_tools,
)
from blitz_cli.backup import BackupEntry, BackupManager, BackupManifest
from blitz_cli.cli import (
    _asar_has_patch_marker,
    _ensure_normal_install,
    _ensure_pristine,
    _run_patch_attempts,
    _validate_js_syntax,
    run_patch_on_installed,
    run_upgrade,
)
from blitz_cli.config import BlitzCLIConfig, load_config
from blitz_cli.exceptions import (
    BackupError,
    BlitzCLIError,
    DependencyError,
    PatchError,
    PlatformError,
    VerificationError,
    VersionError,
)
from blitz_cli.hashes import sha256_bytes, sha256_file, verify_sha256
from blitz_cli.patch_engine import (
    Patch,
    apply_all_patches,
    apply_patch,
    load_patches,
)
from blitz_cli.platform import (
    PlatformInfo,
    resolve_platform_paths,
)
from blitz_cli.version import BlitzVersion, is_version_supported

# ── Version ───────────────────────────────────────────────────────────────────


def test_version_parse_basic():
    v = BlitzVersion.parse("1.4.2")
    assert v.major == 1
    assert v.minor == 4
    assert v.patch == 2
    assert str(v) == "1.4.2"


def test_version_parse_prerelease():
    v = BlitzVersion.parse("1.4.2-beta.1")
    assert v.prerelease == "beta.1"
    assert str(v) == "1.4.2-beta.1"


def test_version_parse_build():
    v = BlitzVersion.parse("1.4.2+abc123")
    assert v.build == "abc123"
    assert str(v) == "1.4.2+abc123"


def test_version_parse_invalid():
    with pytest.raises(VersionError):
        BlitzVersion.parse("not-a-version")
    with pytest.raises(VersionError):
        BlitzVersion.parse("1.4")


def test_version_comparison():
    assert BlitzVersion.parse("1.4.2") < BlitzVersion.parse("1.4.3")
    assert BlitzVersion.parse("1.4.2") == BlitzVersion.parse("1.4.2")
    assert BlitzVersion.parse("1.5.0") > BlitzVersion.parse("1.4.9")


def test_is_version_supported():
    assert is_version_supported(BlitzVersion.parse("1.4.2"), ["1.4.2", "1.4.3"])
    assert not is_version_supported(BlitzVersion.parse("1.5.0"), ["1.4.2", "1.4.3"])
    assert not is_version_supported(None, ["1.4.2"])


# ── Hashes ────────────────────────────────────────────────────────────────────


def test_sha256_deterministic():
    with tempfile.NamedTemporaryFile(delete=False) as f:
        f.write(b"hello world")
        path = Path(f.name)
    try:
        digest = sha256_file(path)
        assert digest == sha256_bytes(b"hello world")
        assert len(digest) == 64
    finally:
        path.unlink()


def test_verify_sha256_match_and_mismatch():
    with tempfile.NamedTemporaryFile(delete=False) as f:
        f.write(b"data")
        path = Path(f.name)
    try:
        digest = sha256_file(path)
        assert verify_sha256(path, digest) is True
        assert verify_sha256(path, "0" * 64) is False
    finally:
        path.unlink()


# ── ASAR header ──────────────────────────────────────────────────────────────


def _make_asar(tmp: Path, files: dict) -> Path:
    """Build a minimal ASAR-like file for header-parsing tests.

    ASAR binary format (simplified):
      bytes 0-11:  magic / version placeholder (12 zero bytes)
      bytes 12-15: header length as uint32 little-endian
      bytes 16+:   UTF-8 JSON header

    The JSON header nests directories under "files" keys:
      {"files": {"src": {"files": {"main.js": {"size": N, "offset": 0}}}}}
    """
    asar_path = tmp / "app.asar"
    header = {"files": {}}
    for name, entry in files.items():
        parts = name.split("/")
        node = header["files"]
        for part in parts[:-1]:
            if part not in node:
                node[part] = {"files": {}}
            node = node[part]["files"]
        file_entry = entry if isinstance(entry, dict) else {"size": len(entry), "offset": 0}
        node[parts[-1]] = file_entry
    header_bytes = json.dumps(header).encode("utf-8")
    header_len = len(header_bytes)
    with asar_path.open("wb") as f:
        f.write(b"\x00" * 12)  # placeholder (magic + offset)
        f.write(header_len.to_bytes(4, "little"))
        f.write(header_bytes)
    return asar_path


def test_parse_asar_header():
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        asar = _make_asar(
            tmp_path,
            {
                "src/main.js": "console.log('hi');",
                "src/native.module.node": b"\x00\x01",
            },
        )
        all_files, unpacked = parse_asar_header(asar)
        assert "src/main.js" in all_files
        assert "src/native.module.node" in all_files
        assert unpacked == set()


def test_parse_asar_header_unpacked():
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        asar = _make_asar(
            tmp_path,
            {
                "native/blitz_core.node": {"size": 10, "offset": 0, "unpacked": True},
                "src/main.js": "x",
            },
        )
        all_files, unpacked = parse_asar_header(asar)
        assert "native/blitz_core.node" in unpacked


def test_derive_unpack_glob():
    all_files = {
        "a/b/c.js",
        "a/b/d.js",
        "a/e.js",
        "top.js",
        "native/blitz_core.node",
        "native/helper.node",
    }
    unpacked = {"native/blitz_core.node", "native/helper.node"}
    glob = derive_unpack_glob(all_files, unpacked)
    assert "native" in glob


def test_repack_asar_passes_single_unpack_glob(monkeypatch, tmp_path):
    """The CLI accepts one --unpack glob; brace patterns must stay intact."""
    import blitz_cli.asar as asar_mod

    commands = []

    class _Result:
        stderr = b""

    def fake_run(cmd, **kwargs):
        commands.append(cmd)
        if len(cmd) >= 6 and cmd[3] == "pack":
            header = b'{"files":{}}'
            Path(cmd[5]).write_bytes(b"\x00" * 12 + len(header).to_bytes(4, "little") + header)
        return _Result()

    monkeypatch.setattr(asar_mod.subprocess, "run", fake_run)

    glob = "{**/node_modules/a/prebuilds/**,**/node_modules/b/**}"
    src = tmp_path / "src"
    src.mkdir()
    out = tmp_path / "app.asar"

    repack_asar(src, out, glob, "npx")

    cmd = commands[-1]
    assert "@electron/asar@3.4.1" in cmd
    assert cmd.count("--unpack") == 1
    assert cmd[cmd.index("--unpack") + 1] == glob


def test_require_node_tools_missing(monkeypatch):
    import blitz_cli.asar as asar_mod

    monkeypatch.setattr(asar_mod.shutil, "which", lambda name: None)
    with pytest.raises(DependencyError):
        require_node_tools()


# ── Platform ──────────────────────────────────────────────────────────────────


def test_platform_info_detect():
    info = PlatformInfo.detect()
    assert info.system in ("Windows", "Darwin", "Linux")
    assert info.is_64bit is True


def test_resolve_platform_paths_unsupported(monkeypatch):
    info = PlatformInfo(system="FreeBSD", machine="amd64", is_64bit=True, is_arm64=False)
    with pytest.raises(PlatformError):
        resolve_platform_paths(info)


def test_pre_update_backup_failure_aborts(monkeypatch, tmp_path):
    import blitz_cli.cli as cli_mod

    class FailingBackupManager:
        def __init__(self, *_args, **_kwargs):
            pass

        def create_snapshot(self, *_args, **_kwargs):
            raise OSError("disk full")

    monkeypatch.setattr(cli_mod, "BackupManager", FailingBackupManager)

    app_dir = tmp_path / "Blitz"
    app_dir.mkdir()
    asar = app_dir / "resources" / "app.asar"
    asar.parent.mkdir(parents=True)
    asar.write_bytes(b"live")
    paths = SimpleNamespace(
        app_dir=app_dir,
        asar=asar,
        index_node=app_dir / "resources" / "binaries" / "index.node",
        blitz_core_node=app_dir / "resources" / "binaries" / "blitz_core.node",
    )
    info = SimpleNamespace(system="Windows", machine="AMD64")

    with pytest.raises(BackupError, match="pre-update backup"):
        cli_mod._snapshot_before_update(BlitzCLIConfig(), paths, info, None)


# ── Backup ────────────────────────────────────────────────────────────────────


def test_backup_snapshot_and_rollback():
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        # Create a file to back up
        src_file = tmp_path / "app.asar"
        src_file.write_bytes(b"original asar content")

        backup_dir = tmp_path / "backups"
        mgr = BackupManager(backup_dir)

        manifest = mgr.create_snapshot([src_file], blitz_version="1.4.2", platform="Linux x86_64")
        assert len(manifest.entries) == 1
        entry = list(manifest.entries.values())[0]
        assert entry.size == len(b"original asar content")

        # Modify the original
        src_file.write_bytes(b"modified content")

        # Rollback restores
        mgr.rollback(snapshot_name="latest", target_dir=tmp_path, verify_first=False)
        assert src_file.read_bytes() == b"original asar content"


def test_backup_verify_detects_change():
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        src_file = tmp_path / "app.asar"
        src_file.write_bytes(b"original")

        backup_dir = tmp_path / "backups"
        mgr = BackupManager(backup_dir)
        mgr.create_snapshot([src_file])

        src_file.write_bytes(b"changed")
        mgr.verify_snapshot("latest")
        # verify_snapshot checks backup copies are intact (they are);
        # the original file's hash now diverges from the manifest entry.
        manifest = mgr.load_manifest("latest")
        entry = list(manifest.entries.values())[0]
        from blitz_cli.hashes import sha256_file

        assert sha256_file(src_file) != entry.sha256


def test_backup_manifest_roundtrip():
    manifest = BackupManifest(
        version=1,
        blitz_version="1.4.2",
        platform="Linux x86_64",
        entries={
            "resources/app.asar": BackupEntry(
                path="resources/app.asar",
                sha256="abc123",
                size=100,
            ),
        },
    )
    data = manifest.to_dict()
    restored = BackupManifest.from_dict(data)
    assert restored.blitz_version == "1.4.2"
    assert len(restored.entries) == 1


# ── Config ────────────────────────────────────────────────────────────────────


def test_config_defaults():
    cfg = BlitzCLIConfig()
    assert cfg.dry_run is False
    assert cfg.verbose is False
    assert cfg.verify_downloads is True


def test_config_load_nonexistent_file(tmp_path):
    cfg = load_config(tmp_path / "does-not-exist.yaml")
    assert isinstance(cfg, BlitzCLIConfig)


# ── Patch engine ─────────────────────────────────────────────────────────────


def test_patch_replace_applies():
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp)
        target = src / "foo.js"
        target.write_text("browserView.webContents.loadURL(url);\n\n  overrideUserAgent")

        patch = Patch(
            name="test",
            file="foo.js",
            patch_type="replace",
            find="browserView.webContents.loadURL(url);",
            replace="  (async () => { browserView.webContents.loadURL(url); })();",
        )
        apply_patch(src, patch)
        text = target.read_text()
        assert "(async () => {" in text
        assert "overrideUserAgent" in text


def test_patch_replace_missing_find_raises():
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp)
        target = src / "foo.js"
        target.write_text("nothing here")
        patch = Patch(
            name="test",
            file="foo.js",
            patch_type="replace",
            find="NOT PRESENT",
            replace="x",
        )
        with pytest.raises(PatchError):
            apply_patch(src, patch)


def test_patch_insert_after_regex():
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp)
        target = src / "foo.js"
        target.write_text("if (version === app.getVersion() || !windows.client) return;\n")
        patch = Patch(
            name="test",
            file="foo.js",
            patch_type="insert_after_regex",
            pattern=r"if \(version === app\.getVersion\(\) \|\| !windows\.client\) return;",
            insert='\n    await write("currentOTAVersion", version);\n    return;',
        )
        apply_patch(src, patch)
        text = target.read_text()
        assert 'write("currentOTAVersion", version)' in text


def test_run_patch_attempts_retries_once_then_succeeds():
    calls = {"apply": 0, "restore": 0}

    def apply():
        calls["apply"] += 1
        if calls["apply"] == 1:
            raise PatchError("transient")

    def restore():
        calls["restore"] += 1

    assert _run_patch_attempts(apply, restore) == 0
    assert calls == {"apply": 2, "restore": 1}


def test_run_patch_attempts_stops_after_two_failures():
    calls = {"apply": 0, "restore": 0}

    def apply():
        calls["apply"] += 1
        raise PatchError("still broken")

    def restore():
        calls["restore"] += 1

    assert _run_patch_attempts(apply, restore) == 1
    assert calls == {"apply": 2, "restore": 2}


def test_apply_all_patches_strict_aborts_on_first_failure(tmp_path):
    target = tmp_path / "foo.js"
    target.write_text("anchor")
    good = Patch(
        name="good",
        file="foo.js",
        patch_type="replace",
        find="anchor",
        replace="patched",
    )
    bad = Patch(
        name="bad",
        file="foo.js",
        patch_type="replace",
        find="missing",
        replace="x",
    )
    with pytest.raises(PatchError, match="bad"):
        apply_all_patches(tmp_path, [good, bad], strict=True)


def test_patch_path_traversal_rejected():
    with pytest.raises(PatchError):
        Patch.from_dict(
            "bad",
            {
                "file": "../../etc/passwd",
                "type": "replace",
                "find": "x",
                "replace": "y",
            },
        )


def test_patch_unsupported_type_rejected():
    with pytest.raises(PatchError):
        Patch.from_dict(
            "bad",
            {
                "file": "foo.js",
                "type": "delete",
            },
        )


def test_load_patches_from_dir(tmp_path):
    patches_dir = tmp_path / "patches"
    patches_dir.mkdir()
    (patches_dir / "test.json").write_text(
        json.dumps(
            {
                "priority": 5,
                "file": "src/a.js",
                "type": "replace",
                "find": "old",
                "replace": "new",
                "description": "test patch",
            }
        )
    )
    patches = load_patches(patches_dir)
    assert len(patches) == 1
    assert patches[0].name == "test"
    assert patches[0].priority == 5


def test_privacy_patches_are_present_and_valid():
    patches_dir = Path(__file__).resolve().parents[1] / "src" / "blitz_cli" / "patches"
    patches = {p.name: p for p in load_patches(patches_dir)}
    expected = {
        "privacy-anon-machine-id",
        "privacy-block-telemetry",
        "privacy-crash-reports-off",
        "privacy-install-ping-off",
        "privacy-machine-id-file",
        "privacy-machine-info-off",
        "privacy-machine-segment-off",
    }
    assert expected <= set(patches)
    for name in expected:
        patch = patches[name]
        assert patch.patch_type == "replace"
        assert patch.find
        assert patch.replace
        assert "blitz-unlock" in patch.replace


def test_privacy_install_ping_patch_applies_to_known_updater_layouts(tmp_path):
    patches_dir = Path(__file__).resolve().parents[1] / "src" / "blitz_cli" / "patches"
    patch = {p.name: p for p in load_patches(patches_dir)}["privacy-install-ping-off"]
    layouts = {
        "3.0.35": (
            "    const installDetails = await getInstallationDetails();\n"
            "    let machineId;\n"
            "    try {\n"
            "      machineId = getMachineID();\n"
            '      log.info("[core]", "machineID", machineId);\n'
            "    } catch (e) {\n"
            '      log.error("[core]", "machineID not found");\n'
            "    }\n"
            "\n"
            "    if (!installDetails && machineId) {\n"
            '      fetch("https://science.v2.iesdev.com/append");\n'
            "    }\n"
        ),
        "3.0.41": (
            "    const installDetails = await getInstallationDetails();\n"
            "    let machineId;\n"
            "    try {\n"
            "      machineId = getMachineID();\n"
            '      log.info("[core]", `Machine ID ${machineId}`);\n'
            "    } catch (e) {\n"
            '      log.error("[core]", `Machine ID unavailable: ${errorMessage(e)}`);\n'
            "    }\n"
            "\n"
            "    if (!installDetails && machineId) {\n"
            '      fetch("https://science.v2.iesdev.com/append");\n'
            "    }\n"
        ),
    }
    for version, source in layouts.items():
        root = tmp_path / version
        target = root / "src" / "autoUpdater" / "index.js"
        target.parent.mkdir(parents=True)
        target.write_text(source, encoding="utf-8")
        apply_patch(root, patch)
        patched = target.read_text(encoding="utf-8")
        assert "blitz-unlock: privacy - never log or report the machine id." in patched
        assert "    return;\n    let machineId;" in patched


def test_cdp_patch_includes_privacy_guards():
    patches_dir = Path(__file__).resolve().parents[1] / "src" / "blitz_cli" / "patches"
    patches = {p.name: p for p in load_patches(patches_dir)}
    replace = patches["cdp-pro-subscriber"].replace
    assert "science.v2.iesdev.com" in replace
    assert "googletagmanager.com" in replace
    assert "geo-ip" in replace
    assert "computerSpecs = null" in replace


# ── Patch safety ──────────────────────────────────────────────────────────────


def test_asar_has_patch_marker(tmp_path):
    pristine = tmp_path / "pristine.asar"
    pristine.write_bytes(b"\x00" * 64 + b"ordinary application data")
    assert _asar_has_patch_marker(pristine) is False

    patched = tmp_path / "patched.asar"
    patched.write_bytes(b"\x00" * 64 + b"/* blitz-unlock:pro */")
    assert _asar_has_patch_marker(patched) is True


def test_asar_has_patch_marker_missing_file(tmp_path):
    assert _asar_has_patch_marker(tmp_path / "does-not-exist.asar") is False


@pytest.mark.parametrize(
    "version",
    [None, BlitzVersion.parse("3.0.37")],
    ids=["unknown", "newer"],
)
def test_run_patch_attempts_unverified_version(monkeypatch, tmp_path, version):
    import blitz_cli.cli as cli_mod

    asar = tmp_path / "app.asar"
    asar.write_bytes(b"fake asar")
    paths = SimpleNamespace(asar=asar, app_dir=tmp_path)
    config = BlitzCLIConfig()
    monkeypatch.setattr(cli_mod, "read_blitz_version", lambda p: version)
    touched = []
    monkeypatch.setattr(cli_mod, "kill_blitz_processes", lambda *a: touched.append("kill"))
    monkeypatch.setattr(cli_mod, "_ensure_pristine", lambda p: touched.append("pristine"))

    assert run_patch_on_installed(config, paths, SimpleNamespace()) == 1
    assert touched == ["kill", "pristine"]


def test_run_patch_strict_versions_rejects_unverified_version(monkeypatch, tmp_path):
    import blitz_cli.cli as cli_mod

    asar = tmp_path / "app.asar"
    asar.write_bytes(b"fake asar")
    paths = SimpleNamespace(asar=asar, app_dir=tmp_path)
    config = BlitzCLIConfig(strict_versions=True)
    monkeypatch.setattr(cli_mod, "read_blitz_version", lambda p: BlitzVersion.parse("3.0.37"))
    touched = []
    monkeypatch.setattr(cli_mod, "kill_blitz_processes", lambda *a: touched.append("kill"))
    monkeypatch.setattr(cli_mod, "_ensure_pristine", lambda p: touched.append("pristine"))

    assert run_patch_on_installed(config, paths, SimpleNamespace()) == 1
    assert touched == []


def test_ensure_pristine_refreshes_after_blitz_update(monkeypatch, tmp_path):
    import blitz_cli.cli as cli_mod

    live = tmp_path / "app.asar"
    orig = tmp_path / "app.asar.orig"
    live.write_bytes(b"new pristine build")
    orig.write_bytes(b"old pristine build")
    versions = {
        live: BlitzVersion.parse("3.0.37"),
        orig: BlitzVersion.parse("3.0.35"),
    }
    monkeypatch.setattr(cli_mod, "read_blitz_version", lambda p: versions[p])
    monkeypatch.setattr(cli_mod, "_asar_has_patch_marker", lambda p: False)

    result = _ensure_pristine(SimpleNamespace(asar=live, orig_asar=orig))

    assert result == orig
    assert live.read_bytes() == b"new pristine build"
    assert orig.read_bytes() == b"new pristine build"


def test_ensure_pristine_refuses_patched_version_mismatch(monkeypatch, tmp_path):
    import blitz_cli.cli as cli_mod

    live = tmp_path / "app.asar"
    orig = tmp_path / "app.asar.orig"
    live.write_bytes(b"patched live build")
    orig.write_bytes(b"old pristine build")
    versions = {
        live: BlitzVersion.parse("3.0.37"),
        orig: BlitzVersion.parse("3.0.35"),
    }
    monkeypatch.setattr(cli_mod, "read_blitz_version", lambda p: versions[p])
    monkeypatch.setattr(cli_mod, "_asar_has_patch_marker", lambda p: True)

    result = _ensure_pristine(SimpleNamespace(asar=live, orig_asar=orig))

    assert result is None
    assert live.read_bytes() == b"patched live build"
    assert orig.read_bytes() == b"old pristine build"


def test_ensure_pristine_restores_same_version_patch(monkeypatch, tmp_path):
    import blitz_cli.cli as cli_mod

    live = tmp_path / "app.asar"
    orig = tmp_path / "app.asar.orig"
    live.write_bytes(b"patched build")
    orig.write_bytes(b"pristine build")
    version = BlitzVersion.parse("3.0.35")
    monkeypatch.setattr(cli_mod, "read_blitz_version", lambda p: version)
    monkeypatch.setattr(cli_mod, "_asar_has_patch_marker", lambda p: p == live)

    result = _ensure_pristine(SimpleNamespace(asar=live, orig_asar=orig))

    assert result == orig
    assert live.read_bytes() == b"pristine build"


def _upgrade_paths(tmp_path):
    app_dir = tmp_path / "Blitz"
    asar = app_dir / "resources" / "app.asar"
    asar.parent.mkdir(parents=True)
    asar.write_bytes(b"new build")
    return SimpleNamespace(
        app_dir=app_dir,
        asar=asar,
        orig_asar=asar.with_name("app.asar.orig"),
        unpacked_dir=app_dir / "resources" / "app.asar.unpacked",
        binaries_dir=app_dir / "resources" / "binaries",
        index_node=app_dir / "resources" / "binaries" / "index.node",
        blitz_core_node=app_dir / "resources" / "binaries" / "blitz_core.node",
        installer_ext=".exe",
    )


def _mock_upgrade_platform(monkeypatch, cli_mod, paths):
    info = SimpleNamespace(system="Windows", machine="AMD64")
    monkeypatch.setattr(cli_mod, "PlatformInfo", SimpleNamespace(detect=lambda: info))
    monkeypatch.setattr(cli_mod, "resolve_platform_paths", lambda _info: paths)
    return info


def _update_info(version: str = "3.0.37", filename: str = "Blitz-3.0.37.exe"):
    from blitz_cli.installer import UpdateInfo

    return UpdateInfo(
        version=BlitzVersion.parse(version),
        url=f"https://blitz-main.blitz.gg/{filename}",
        sha512=None,
        size=None,
        filename=filename,
    )


def test_get_update_info_parses_version_and_url(monkeypatch):
    import blitz_cli.installer as installer_mod

    monkeypatch.setattr(
        installer_mod,
        "_fetch_latest_yml",
        lambda _info: (
            "latest.yml",
            "version: 3.0.37\nfiles:\n  - url: Blitz-3.0.37.exe\n    size: 123\n",
        ),
    )

    update = installer_mod.get_update_info(SimpleNamespace(system="Windows"))

    assert str(update.version) == "3.0.37"
    assert update.url == "https://blitz-main.blitz.gg/Blitz-3.0.37.exe"
    assert update.filename == "Blitz-3.0.37.exe"
    assert update.size == 123


def test_run_upgrade_skips_reinstall_when_already_latest(monkeypatch, tmp_path):
    import blitz_cli.cli as cli_mod

    paths = _upgrade_paths(tmp_path)
    _mock_upgrade_platform(monkeypatch, cli_mod, paths)
    latest = BlitzVersion.parse("3.0.35")
    monkeypatch.setattr(cli_mod, "_read_installed_version", lambda _p: latest)
    monkeypatch.setattr(cli_mod, "get_update_info", lambda _i: _update_info("3.0.35"))
    monkeypatch.setattr(cli_mod, "download_installer", lambda *_a: pytest.fail("must not download"))
    monkeypatch.setattr(
        cli_mod, "_install_from_installer", lambda *_a: pytest.fail("must not install")
    )
    monkeypatch.setattr(cli_mod, "run_patch_on_installed", lambda *_a: 0)

    assert run_upgrade(BlitzCLIConfig(), None) == 0


def test_run_upgrade_dry_run_never_downloads_or_touches_blitz(monkeypatch, tmp_path):
    import blitz_cli.cli as cli_mod

    paths = _upgrade_paths(tmp_path)
    _mock_upgrade_platform(monkeypatch, cli_mod, paths)
    monkeypatch.setattr(cli_mod, "_read_installed_version", lambda _p: BlitzVersion.parse("3.0.35"))
    monkeypatch.setattr(cli_mod, "get_update_info", lambda _i: _update_info())
    monkeypatch.setattr(cli_mod, "download_installer", lambda *_a: pytest.fail("must not download"))
    monkeypatch.setattr(
        cli_mod, "_install_from_installer", lambda *_a: pytest.fail("must not install")
    )
    monkeypatch.setattr(
        cli_mod, "_snapshot_before_update", lambda *_a: pytest.fail("must not snapshot")
    )
    monkeypatch.setattr(
        cli_mod, "run_patch_on_installed", lambda *_a: pytest.fail("must not patch")
    )

    assert run_upgrade(BlitzCLIConfig(dry_run=True), None) == 0


def test_run_install_only_dry_run_never_downloads(monkeypatch, tmp_path):
    import blitz_cli.cli as cli_mod

    paths = _upgrade_paths(tmp_path)
    _mock_upgrade_platform(monkeypatch, cli_mod, paths)
    monkeypatch.setattr(cli_mod, "get_update_info", lambda _i: _update_info())
    monkeypatch.setattr(cli_mod, "download_installer", lambda *_a: pytest.fail("must not download"))

    assert cli_mod.run_install_only(BlitzCLIConfig(dry_run=True), None) == 0


def test_run_upgrade_installs_and_falls_back_to_normal_when_patch_fails(monkeypatch, tmp_path):
    import blitz_cli.cli as cli_mod

    paths = _upgrade_paths(tmp_path)
    _mock_upgrade_platform(monkeypatch, cli_mod, paths)
    versions = iter([BlitzVersion.parse("3.0.35"), BlitzVersion.parse("3.0.37")])
    installer = tmp_path / "Blitz-3.0.37.exe"
    monkeypatch.setattr(cli_mod, "_read_installed_version", lambda _p: next(versions))
    monkeypatch.setattr(cli_mod, "get_update_info", lambda _i: _update_info())
    monkeypatch.setattr(cli_mod, "download_installer", lambda *_a: installer)
    monkeypatch.setattr(cli_mod, "_snapshot_before_update", lambda *_a: None)
    installed = []
    monkeypatch.setattr(
        cli_mod,
        "_install_from_installer",
        lambda *args, **_kwargs: installed.append(args[3]),
    )
    monkeypatch.setattr(cli_mod, "run_patch_on_installed", lambda *_a: 1)
    restored = []
    monkeypatch.setattr(cli_mod, "_ensure_normal_install", lambda p: restored.append(p) or True)

    assert run_upgrade(BlitzCLIConfig(), None) == 0
    assert installed == [installer]
    assert restored == [paths]


def test_run_upgrade_fails_when_rollback_cannot_start(monkeypatch, tmp_path):
    import blitz_cli.cli as cli_mod

    paths = _upgrade_paths(tmp_path)
    _mock_upgrade_platform(monkeypatch, cli_mod, paths)
    versions = iter([BlitzVersion.parse("3.0.35"), BlitzVersion.parse("3.0.37")])
    installer = tmp_path / "Blitz-3.0.37.exe"
    monkeypatch.setattr(cli_mod, "_read_installed_version", lambda _p: next(versions))
    monkeypatch.setattr(cli_mod, "get_update_info", lambda _i: _update_info())
    monkeypatch.setattr(cli_mod, "download_installer", lambda *_a: installer)
    monkeypatch.setattr(cli_mod, "_snapshot_before_update", lambda *_a: None)
    monkeypatch.setattr(cli_mod, "_install_from_installer", lambda *_a, **_k: None)
    monkeypatch.setattr(
        cli_mod,
        "run_patch_on_installed",
        lambda *_a, **_k: cli_mod.ROLLBACK_UNVERIFIED,
    )
    monkeypatch.setattr(cli_mod, "_ensure_normal_install", lambda _p: True)

    assert run_upgrade(BlitzCLIConfig(), None) == 1


def test_run_upgrade_attempts_patch_on_unverified_build(monkeypatch, tmp_path):
    import blitz_cli.cli as cli_mod

    paths = _upgrade_paths(tmp_path)
    _mock_upgrade_platform(monkeypatch, cli_mod, paths)
    versions = iter([BlitzVersion.parse("3.0.35"), BlitzVersion.parse("3.0.37")])
    monkeypatch.setattr(cli_mod, "_read_installed_version", lambda _p: next(versions))
    monkeypatch.setattr(cli_mod, "get_update_info", lambda _i: _update_info())
    monkeypatch.setattr(cli_mod, "download_installer", lambda *_a: tmp_path / "Blitz-3.0.37.exe")
    monkeypatch.setattr(cli_mod, "_snapshot_before_update", lambda *_a: None)
    monkeypatch.setattr(cli_mod, "_install_from_installer", lambda *_a, **_k: None)
    patched = []
    monkeypatch.setattr(
        cli_mod,
        "run_patch_on_installed",
        lambda *_a, **_k: patched.append(True) or 0,
    )

    assert run_upgrade(BlitzCLIConfig(), None) == 0
    assert patched == [True]


def test_run_upgrade_retries_installer_twice_then_restores(monkeypatch, tmp_path):
    import blitz_cli.cli as cli_mod

    paths = _upgrade_paths(tmp_path)
    _mock_upgrade_platform(monkeypatch, cli_mod, paths)
    monkeypatch.setattr(cli_mod, "_read_installed_version", lambda _p: BlitzVersion.parse("3.0.35"))
    monkeypatch.setattr(cli_mod, "get_update_info", lambda _i: _update_info())
    monkeypatch.setattr(cli_mod, "download_installer", lambda *_a: tmp_path / "Blitz-3.0.37.exe")
    monkeypatch.setattr(cli_mod, "_snapshot_before_update", lambda *_a: None)
    attempts = []

    def fail_install(*_args, **_kwargs):
        attempts.append(1)
        raise RuntimeError("installer failed")

    monkeypatch.setattr(cli_mod, "_install_from_installer", fail_install)
    monkeypatch.setattr(cli_mod.time, "sleep", lambda _s: None)
    restored = []
    monkeypatch.setattr(
        cli_mod,
        "_restore_pre_update_snapshot",
        lambda *_a: restored.append(True) or True,
    )
    normal = []
    monkeypatch.setattr(cli_mod, "_ensure_normal_install", lambda p: normal.append(p) or True)
    monkeypatch.setattr(
        cli_mod, "run_patch_on_installed", lambda *_a: pytest.fail("must not patch")
    )

    assert run_upgrade(BlitzCLIConfig(), None) == 1
    assert len(attempts) == 2
    assert restored == [True]
    assert normal == [paths]


def test_ensure_normal_install_restores_unpatched_files(monkeypatch, tmp_path):
    import blitz_cli.cli as cli_mod

    live = tmp_path / "app.asar"
    orig = tmp_path / "app.asar.orig"
    live.write_bytes(b"patched /* blitz-unlock:pro */")
    orig.write_bytes(b"pristine build")
    core = tmp_path / "blitz_core.node"
    core_orig = tmp_path / "blitz_core.node.orig"
    core.write_bytes(b"patched native")
    core_orig.write_bytes(b"pristine native")

    version = BlitzVersion.parse("3.0.35")
    monkeypatch.setattr(cli_mod, "read_blitz_version", lambda _p: version)
    monkeypatch.setattr(
        cli_mod,
        "core_state",
        lambda p: "patched" if p == core else "pristine",
    )
    synced = []
    monkeypatch.setattr(cli_mod, "sync_cached_cores", lambda p: synced.append(p) or 0)

    paths = SimpleNamespace(asar=live, orig_asar=orig, blitz_core_node=core)

    assert _ensure_normal_install(paths) is True
    assert live.read_bytes() == b"pristine build"
    assert core.read_bytes() == b"pristine native"
    assert synced == [core]


def test_validate_js_syntax(tmp_path):
    import shutil

    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")

    src = tmp_path / "src"
    src.mkdir()

    good = src / "good.js"
    good.write_text("const x = 1;\n")

    bad = src / "bad.js"
    bad.write_text("const = ;\n")

    class _P:
        def __init__(self, rel):
            self.file = rel

    patches = [_P("good.js"), _P("bad.js")]
    failures = _validate_js_syntax(src, patches, node)

    assert len(failures) == 1
    rel, err = failures[0]
    assert rel == "bad.js"
    assert err


# ── Native patch ─────────────────────────────────────────────────────────────


def _write_fake_core(path: Path, patched: bool = False) -> None:
    from blitz_cli.native_patch import _PATCHED_SIGNATURE, _PRISTINE_SIGNATURE

    signature = _PATCHED_SIGNATURE if patched else _PRISTINE_SIGNATURE
    path.write_bytes(b"\x00" * 64 + signature + b"\x00" * 64)


def test_native_core_patch_is_idempotent_and_restorable(tmp_path):
    from blitz_cli.native_patch import core_state, ensure_pristine_core, patch_core

    core = tmp_path / "blitz_core.node"
    _write_fake_core(core)

    assert core_state(core) == "pristine"
    backup = ensure_pristine_core(core)
    assert backup == tmp_path / "blitz_core.node.orig"
    assert backup is not None and backup.exists()
    assert core_state(backup) == "pristine"

    assert patch_core(core) is True
    assert core_state(core) == "patched"
    assert patch_core(core) is False

    restored = ensure_pristine_core(core)
    assert restored == backup
    assert core_state(core) == "pristine"


def test_native_core_backup_refreshes_when_build_changes(tmp_path):
    from blitz_cli.native_patch import (
        _PRISTINE_SIGNATURE,
        core_state,
        ensure_pristine_core,
    )

    core = tmp_path / "blitz_core.node"
    _write_fake_core(core)
    backup = ensure_pristine_core(core)
    assert backup is not None

    # Simulate an update writing a different pristine native module.
    core.write_bytes(b"\x01" * 64 + _PRISTINE_SIGNATURE + b"\x00" * 64)
    assert ensure_pristine_core(core) == backup
    assert backup.read_bytes() == core.read_bytes()
    assert core_state(backup) == "pristine"


def test_native_core_rejects_unknown_layout(tmp_path):
    from blitz_cli.native_patch import core_state, patch_core

    core = tmp_path / "blitz_core.node"
    core.write_bytes(b"\x00" * 128)

    assert core_state(core) == "unknown"
    with pytest.raises(PatchError):
        patch_core(core)


def test_native_core_patched_without_backup_is_not_restorable(tmp_path):
    from blitz_cli.native_patch import ensure_pristine_core

    core = tmp_path / "blitz_core.node"
    _write_fake_core(core, patched=True)

    assert ensure_pristine_core(core) is None


def test_patch_cached_cores(monkeypatch, tmp_path):
    from blitz_cli.native_patch import cached_core_paths, core_state, patch_cached_cores

    cache = tmp_path / "Blitz" / "blitz-deps" / "3.0.35"
    cache.mkdir(parents=True)
    cached = cache / "blitz_core.node"
    _write_fake_core(cached)

    monkeypatch.setenv("APPDATA", str(tmp_path))
    paths = cached_core_paths()
    assert cached in paths

    assert patch_cached_cores(paths) == 1
    assert core_state(cached) == "patched"


def test_sync_cached_cores_skips_unknown_layouts(monkeypatch, tmp_path):
    from blitz_cli.native_patch import core_state, sync_cached_cores

    source = tmp_path / "live" / "blitz_core.node"
    source.parent.mkdir()
    _write_fake_core(source)

    deps = tmp_path / "Blitz" / "blitz-deps"
    known = deps / "3.0.35" / "blitz_core.node"
    known.parent.mkdir(parents=True)
    _write_fake_core(known, patched=True)

    unknown = deps / "2.9.0" / "blitz_core.node"
    unknown.parent.mkdir(parents=True)
    unknown_bytes = b"\x00" * 128
    unknown.write_bytes(unknown_bytes)

    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert sync_cached_cores(source) == 1

    assert core_state(known) == "pristine"
    assert known.read_bytes() == source.read_bytes()
    # An unrecognized module may belong to another Blitz build and must not
    # be overwritten with this build's pristine module.
    assert unknown.read_bytes() == unknown_bytes


# ── Exceptions ────────────────────────────────────────────────────────────────


def test_blitz_cli_error_hierarchy():
    assert issubclass(PatchError, BlitzCLIError)
    assert issubclass(VerificationError, BlitzCLIError)
    assert issubclass(PlatformError, BlitzCLIError)
    assert issubclass(DependencyError, BlitzCLIError)
    assert issubclass(BackupError, BlitzCLIError)
    assert issubclass(VersionError, BlitzCLIError)

    err = BlitzCLIError("msg", detail="detail")
    assert "detail" in str(err)
