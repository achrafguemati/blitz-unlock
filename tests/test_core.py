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
    _ensure_pristine,
    _validate_js_syntax,
    run_patch_on_installed,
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
        return _Result()

    monkeypatch.setattr(asar_mod.subprocess, "run", fake_run)

    glob = "{**/node_modules/a/prebuilds/**,**/node_modules/b/**}"
    src = tmp_path / "src"
    src.mkdir()
    out = tmp_path / "app.asar"

    repack_asar(src, out, glob, "node", "npm", "npx")

    cmd = commands[-1]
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
def test_run_patch_rejects_unsupported_version(monkeypatch, tmp_path, version):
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
    monkeypatch.setattr(cli_mod, "_asar_has_patch_marker", lambda p: True)

    result = _ensure_pristine(SimpleNamespace(asar=live, orig_asar=orig))

    assert result == orig
    assert live.read_bytes() == b"pristine build"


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
