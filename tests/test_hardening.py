"""Regression tests for hardening changes.

These cover the failure modes found during the audit: unverified downloads,
non-atomic ASAR replacement, dry-run side effects, stale pristine backups, and
untrusted rollback manifests.
"""

from __future__ import annotations

import base64
import hashlib
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from blitz_cli import __version__
from blitz_cli.asar import read_asar_header, repack_asar
from blitz_cli.backup import BackupManager, BackupManifest
from blitz_cli.cli import (
    PATCH_VERIFIED,
    ROLLBACK_UNVERIFIED,
    ROLLED_BACK,
    _ensure_pristine,
    _install_from_installer,
    _verify_patch_or_rollback,
    check_blitz_launch,
    run_patch_on_installed,
    run_status,
)
from blitz_cli.config import BlitzCLIConfig
from blitz_cli.exceptions import ASARError, BackupError, VerificationError
from blitz_cli.hashes import VerifiedDownload, sha512_b64_file
from blitz_cli.installer import (
    UpdateInfo,
    _update_info_from_yml,
    download_installer,
    install_blitz,
)
from blitz_cli.platform import PlatformInfo, resolve_platform_paths
from blitz_cli.version import BlitzVersion

# ── Verified downloads ───────────────────────────────────────────────────────


class _FakeResponse:
    def __init__(self, content: bytes, *, status_error: Exception | None = None) -> None:
        self._content = content
        self.headers = {"Content-Length": str(len(content))}
        self._status_error = status_error

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def raise_for_status(self) -> None:
        if self._status_error is not None:
            raise self._status_error

    def iter_content(self, chunk_size: int = 65536):
        for start in range(0, len(self._content), chunk_size):
            yield self._content[start : start + chunk_size]


def _fake_get(content: bytes, *, status_error: Exception | None = None):
    def get(*_args, **_kwargs):
        return _FakeResponse(content, status_error=status_error)

    return get


def test_verified_download_writes_matching_file(monkeypatch, tmp_path):
    data = b"installer bytes" * 1000
    digest = base64.b64encode(hashlib.sha512(data).digest()).decode("ascii")
    monkeypatch.setattr("requests.get", _fake_get(data))

    dest = tmp_path / "Blitz.exe"
    with VerifiedDownload(
        "https://blitz-main.blitz.gg/Blitz.exe",
        dest,
        expected_sha512_b64=digest,
        expected_size=len(data),
    ):
        pass

    assert dest.read_bytes() == data


def test_verified_download_sha_mismatch_leaves_no_file(monkeypatch, tmp_path):
    data = b"unexpected content"
    digest = base64.b64encode(hashlib.sha512(b"expected content").digest()).decode("ascii")
    monkeypatch.setattr("requests.get", _fake_get(data))

    dest = tmp_path / "Blitz.exe"
    with pytest.raises(VerificationError, match="SHA-512"):
        with VerifiedDownload(
            "https://blitz-main.blitz.gg/Blitz.exe",
            dest,
            expected_sha512_b64=digest,
        ):
            pass

    assert not dest.exists()


def test_verified_download_rejects_wrong_size(monkeypatch, tmp_path):
    data = b"short"
    monkeypatch.setattr("requests.get", _fake_get(data))

    with pytest.raises(VerificationError, match="size"):
        with VerifiedDownload(
            "https://blitz-main.blitz.gg/Blitz.exe",
            tmp_path / "Blitz.exe",
            expected_size=len(data) + 1,
        ):
            pass

    assert not (tmp_path / "Blitz.exe").exists()


def test_verified_download_wraps_http_errors(monkeypatch, tmp_path):
    import requests

    monkeypatch.setattr(
        "requests.get",
        _fake_get(b"", status_error=requests.HTTPError("404")),
    )

    with pytest.raises(VerificationError, match="Download failed"):
        with VerifiedDownload(
            "https://blitz-main.blitz.gg/Blitz.exe",
            tmp_path / "Blitz.exe",
        ):
            pass


def test_download_installer_requires_digest_when_verification_enabled():
    info = UpdateInfo(
        version=BlitzVersion.parse("3.0.37"),
        url="https://blitz-main.blitz.gg/Blitz-3.0.37.exe",
        sha512=None,
        size=None,
        filename="Blitz-3.0.37.exe",
    )

    with pytest.raises(VerificationError, match="SHA-512"):
        download_installer(info, BlitzCLIConfig())


@pytest.mark.parametrize(
    "filename",
    [
        "..\\evil.exe",
        "../evil.exe",
        "C:\\Windows\\evil.exe",
        "/tmp/evil.exe",
        ".",
        "..",
        "evil.exe:stream",
    ],
)
def test_download_installer_rejects_unsafe_filename(filename):
    info = UpdateInfo(
        version=None,
        url="https://blitz-main.blitz.gg/Blitz.exe",
        sha512=None,
        size=None,
        filename=filename,
    )

    with pytest.raises(VerificationError, match="unsafe installer filename"):
        download_installer(info, BlitzCLIConfig(verify_downloads=False))


# ── Update manifest validation ───────────────────────────────────────────────


def test_manifest_rejects_untrusted_host():
    text = "version: 3.0.37\nfiles:\n  - url: https://evil.example/Blitz.exe\n"
    with pytest.raises(VerificationError, match="untrusted download host"):
        _update_info_from_yml(text, SimpleNamespace(system="Windows"), "latest.yml")


def test_manifest_rejects_malformed_sha512():
    text = (
        "version: 3.0.37\nfiles:\n"
        "  - url: Blitz-3.0.37.exe\n    sha512: not-base64!\n    size: 10\n"
    )
    update = _update_info_from_yml(text, SimpleNamespace(system="Windows"), "latest.yml")
    assert update.sha512 is None
    assert update.size == 10


def test_manifest_picks_dmg_for_macos():
    text = (
        "version: 3.0.37\nfiles:\n"
        "  - url: Blitz-3.0.37.zip\n"
        "  - url: Blitz-3.0.37.dmg\n"
        "    sha512: " + base64.b64encode(b"x" * 64).decode() + "\n"
    )
    update = _update_info_from_yml(text, SimpleNamespace(system="Darwin"), "latest-mac.yml")
    assert update.filename == "Blitz-3.0.37.dmg"
    assert update.sha512 is not None


# ── ASAR parsing and repacking ───────────────────────────────────────────────


def _write_asar(path: Path, header: bytes, data: bytes = b"") -> None:
    path.write_bytes(b"\x00" * 12 + len(header).to_bytes(4, "little") + header + data)


def test_read_asar_header_above_one_megabyte(tmp_path):
    header = b'{"files":{}}' + b" " * (1024 * 1024 + 4096)
    asar = tmp_path / "app.asar"
    _write_asar(asar, header)

    parsed, header_len = read_asar_header(asar)

    assert parsed == {"files": {}}
    assert header_len == len(header)


def test_repack_failure_keeps_live_archive(monkeypatch, tmp_path):
    import blitz_cli.asar as asar_mod

    live = tmp_path / "app.asar"
    live.write_bytes(b"live archive")
    src = tmp_path / "src"
    src.mkdir()

    def failing_run(*_args, **_kwargs):
        raise subprocess.CalledProcessError(1, "npx", stderr=b"pack failed")

    monkeypatch.setattr(asar_mod.subprocess, "run", failing_run)

    with pytest.raises(ASARError, match="Failed to repack"):
        repack_asar(src, live, "", "npx")

    assert live.read_bytes() == b"live archive"
    assert not list(tmp_path.glob(".*.new*"))


def test_repack_rejects_out_of_bounds_archive(monkeypatch, tmp_path):
    import blitz_cli.asar as asar_mod

    live = tmp_path / "app.asar"
    live.write_bytes(b"live archive")
    src = tmp_path / "src"
    src.mkdir()

    def fake_run(cmd, **_kwargs):
        header = b'{"files":{"src":{"files":{"main.js":{"size":9999,"offset":0}}}}}'
        _write_asar(Path(cmd[5]), header)
        return SimpleNamespace(stderr=b"")

    monkeypatch.setattr(asar_mod.subprocess, "run", fake_run)

    with pytest.raises(ASARError, match="out of bounds"):
        repack_asar(src, live, "", "npx")

    assert live.read_bytes() == b"live archive"


def test_repack_unpacked_mismatch_keeps_live_archive(monkeypatch, tmp_path):
    import blitz_cli.asar as asar_mod

    live = tmp_path / "app.asar"
    live.write_bytes(b"live archive")
    src = tmp_path / "src"
    src.mkdir()

    def fake_run(cmd, **_kwargs):
        header = b'{"files":{"src":{"files":{"main.js":{"size":0,"offset":0}}}}}'
        _write_asar(Path(cmd[5]), header)
        return SimpleNamespace(stderr=b"")

    monkeypatch.setattr(asar_mod.subprocess, "run", fake_run)

    with pytest.raises(ASARError, match="unpacked-file flags"):
        repack_asar(
            src,
            live,
            "",
            "npx",
            expected_unpacked={"native/blitz_core.node"},
        )

    assert live.read_bytes() == b"live archive"


# ── Dry-run guarantees ───────────────────────────────────────────────────────


def test_dry_run_patch_does_not_kill_back_up_or_write(monkeypatch, tmp_path):
    import blitz_cli.cli as cli_mod

    live = tmp_path / "app.asar"
    live.write_bytes(b"live")
    paths = SimpleNamespace(
        asar=live,
        orig_asar=tmp_path / "app.asar.orig",
        app_dir=tmp_path,
        blitz_core_node=tmp_path / "blitz_core.node",
    )
    monkeypatch.setattr(cli_mod, "read_blitz_version", lambda _p: BlitzVersion.parse("3.0.35"))
    monkeypatch.setattr(cli_mod, "kill_blitz_processes", lambda *_a: pytest.fail("must not kill"))
    monkeypatch.setattr(
        cli_mod,
        "BackupManager",
        lambda *_a: pytest.fail("must not create backups"),
    )
    monkeypatch.setattr(cli_mod, "_enabled_patches", lambda _c: [object()])

    assert run_patch_on_installed(BlitzCLIConfig(dry_run=True), paths, object()) == 0
    assert live.read_bytes() == b"live"


def test_dry_run_install_does_not_kill(monkeypatch, tmp_path):
    import blitz_cli.installer as installer_mod

    installer = tmp_path / "Blitz.exe"
    installer.write_bytes(b"installer")
    monkeypatch.setattr(
        installer_mod,
        "kill_blitz_processes",
        lambda *_a: pytest.fail("must not kill"),
    )

    install_blitz(
        installer,
        SimpleNamespace(system="Windows"),
        BlitzCLIConfig(dry_run=True),
        tmp_path,
    )


# ── Post-install verification ────────────────────────────────────────────────


def test_install_verifier_rejects_wrong_version(monkeypatch, tmp_path):
    import blitz_cli.cli as cli_mod

    paths = SimpleNamespace(asar=tmp_path / "app.asar", app_dir=tmp_path)
    paths.asar.write_bytes(b"asar")
    monkeypatch.setattr(cli_mod, "install_blitz", lambda *_a, **_k: None)
    monkeypatch.setattr(cli_mod, "wait_for_asar", lambda *_a, **_k: None)
    monkeypatch.setattr(
        cli_mod,
        "_read_installed_version",
        lambda _p: BlitzVersion.parse("3.0.35"),
    )

    with pytest.raises(VerificationError, match="does not match"):
        _install_from_installer(
            BlitzCLIConfig(),
            SimpleNamespace(system="Windows"),
            paths,
            tmp_path / "Blitz.exe",
            expected_version=BlitzVersion.parse("3.0.37"),
        )


def test_install_verifier_accepts_expected_version(monkeypatch, tmp_path):
    import blitz_cli.cli as cli_mod

    paths = SimpleNamespace(asar=tmp_path / "app.asar", app_dir=tmp_path)
    paths.asar.write_bytes(b"asar")
    monkeypatch.setattr(cli_mod, "install_blitz", lambda *_a, **_k: None)
    monkeypatch.setattr(cli_mod, "wait_for_asar", lambda *_a, **_k: None)
    monkeypatch.setattr(
        cli_mod,
        "_read_installed_version",
        lambda _p: BlitzVersion.parse("3.0.37"),
    )

    _install_from_installer(
        BlitzCLIConfig(),
        SimpleNamespace(system="Windows"),
        paths,
        tmp_path / "Blitz.exe",
        expected_version=BlitzVersion.parse("3.0.37"),
    )


# ── Post-patch launch verification ───────────────────────────────────────────


class _FakeProcess:
    def __init__(self, exit_code: int | None) -> None:
        self.pid = 4242
        self._exit_code = exit_code

    def poll(self) -> int | None:
        return self._exit_code


def _launch_paths(tmp_path: Path):
    executable = tmp_path / "Blitz.exe"
    executable.write_bytes(b"")
    return SimpleNamespace(app_dir=tmp_path), executable


def test_check_launch_detects_running_process(monkeypatch, tmp_path):
    import blitz_cli.cli as cli_mod

    paths, executable = _launch_paths(tmp_path)
    monkeypatch.setattr(cli_mod, "blitz_executable", lambda _p: executable)
    monkeypatch.setattr(cli_mod, "kill_blitz_processes", lambda *_a: None)
    monkeypatch.setattr(cli_mod.time, "sleep", lambda _s: None)
    monkeypatch.setattr(
        cli_mod.subprocess,
        "Popen",
        lambda *_a, **_k: _FakeProcess(None),
    )

    ok, detail = check_blitz_launch(paths, SimpleNamespace(), wait_seconds=0)

    assert ok is True
    assert "running" in detail


def test_check_launch_detects_immediate_exit(monkeypatch, tmp_path):
    import blitz_cli.cli as cli_mod

    paths, executable = _launch_paths(tmp_path)
    monkeypatch.setattr(cli_mod, "blitz_executable", lambda _p: executable)
    monkeypatch.setattr(cli_mod, "kill_blitz_processes", lambda *_a: None)
    monkeypatch.setattr(cli_mod.time, "sleep", lambda _s: None)
    monkeypatch.setattr(
        cli_mod.subprocess,
        "Popen",
        lambda *_a, **_k: _FakeProcess(3),
    )

    ok, detail = check_blitz_launch(paths, SimpleNamespace(), wait_seconds=0)

    assert ok is False
    assert "code 3" in detail


def test_patch_rolls_back_when_patched_build_does_not_start(monkeypatch, tmp_path):
    import blitz_cli.cli as cli_mod

    paths = SimpleNamespace(app_dir=tmp_path)
    results = iter([(False, "exited immediately with code 1"), (True, "process is running")])
    monkeypatch.setattr(cli_mod, "check_blitz_launch", lambda *_a, **_k: next(results))
    restored = []
    monkeypatch.setattr(
        cli_mod,
        "_restore_pristine_files",
        lambda *_a: restored.append(True),
    )

    assert (
        _verify_patch_or_rollback(
            paths,
            SimpleNamespace(),
            tmp_path / "app.asar.orig",
            None,
        )
        == ROLLED_BACK
    )
    assert restored == [True]


def test_patch_reports_failure_when_rollback_does_not_start(monkeypatch, tmp_path):
    import blitz_cli.cli as cli_mod

    paths = SimpleNamespace(app_dir=tmp_path)
    results = iter([(False, "exited immediately with code 1"), (False, "exited with code 3")])
    monkeypatch.setattr(cli_mod, "check_blitz_launch", lambda *_a, **_k: next(results))
    restored = []
    monkeypatch.setattr(
        cli_mod,
        "_restore_pristine_files",
        lambda *_a: restored.append(True),
    )

    assert (
        _verify_patch_or_rollback(
            paths,
            SimpleNamespace(),
            tmp_path / "app.asar.orig",
            None,
        )
        == ROLLBACK_UNVERIFIED
    )
    assert restored == [True]


def test_patch_accepts_build_that_stays_running(monkeypatch, tmp_path):
    import blitz_cli.cli as cli_mod

    paths = SimpleNamespace(app_dir=tmp_path)
    monkeypatch.setattr(
        cli_mod,
        "check_blitz_launch",
        lambda *_a, **_k: (True, "process 42 is running"),
    )
    monkeypatch.setattr(
        cli_mod,
        "_restore_pristine_files",
        lambda *_a: pytest.fail("must not roll back"),
    )

    assert (
        _verify_patch_or_rollback(
            paths,
            SimpleNamespace(),
            tmp_path / "app.asar.orig",
            None,
        )
        == PATCH_VERIFIED
    )


# ── Pristine backup safety ───────────────────────────────────────────────────


def test_pristine_refuses_patched_live_with_unreadable_backup(monkeypatch, tmp_path):
    import blitz_cli.cli as cli_mod

    live = tmp_path / "app.asar"
    orig = tmp_path / "app.asar.orig"
    live.write_bytes(b"patched live")
    orig.write_bytes(b"unreadable backup")
    monkeypatch.setattr(cli_mod, "_asar_has_patch_marker", lambda p: p == live)
    monkeypatch.setattr(
        cli_mod,
        "read_blitz_version",
        lambda p: BlitzVersion.parse("3.0.35") if p == live else (_ for _ in ()).throw(OSError()),
    )

    assert _ensure_pristine(SimpleNamespace(asar=live, orig_asar=orig)) is None
    assert live.read_bytes() == b"patched live"


def test_pristine_refreshes_stale_backup_when_live_is_clean(monkeypatch, tmp_path):
    import blitz_cli.cli as cli_mod

    live = tmp_path / "app.asar"
    orig = tmp_path / "app.asar.orig"
    live.write_bytes(b"new build")
    orig.write_bytes(b"old build")
    monkeypatch.setattr(cli_mod, "_asar_has_patch_marker", lambda _p: False)
    monkeypatch.setattr(cli_mod, "read_blitz_version", lambda _p: BlitzVersion.parse("3.0.37"))

    assert _ensure_pristine(SimpleNamespace(asar=live, orig_asar=orig)) == orig
    assert orig.read_bytes() == b"new build"


# ── Backups ──────────────────────────────────────────────────────────────────


def test_backup_manager_does_not_create_directory_when_listing(tmp_path):
    backup_dir = tmp_path / "does-not-exist"
    manager = BackupManager(backup_dir)

    assert manager.list_snapshots() == []
    assert not backup_dir.exists()


def test_rollback_requires_explicit_target(tmp_path):
    manager = BackupManager(tmp_path / "backups")
    with pytest.raises(BackupError, match="target directory is required"):
        manager.rollback("latest")


def test_manifest_rejects_unsafe_paths():
    with pytest.raises(BackupError, match="Unsafe path"):
        BackupManifest.from_dict(
            {
                "entries": {
                    "evil": {
                        "path": "../../Windows/System32/drivers/etc/hosts",
                        "sha256": "x",
                        "size": 1,
                    }
                }
            }
        )


def test_manifest_rejects_malformed_entries():
    with pytest.raises(BackupError, match="Invalid backup manifest entry"):
        BackupManifest.from_dict({"entries": {"bad": {"path": "ok", "size": 1}}})


def test_snapshot_rejects_file_outside_base_dir(tmp_path):
    install = tmp_path / "Blitz"
    install.mkdir()
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"do not back up")

    manager = BackupManager(tmp_path / "backups")
    with pytest.raises(BackupError, match="outside"):
        manager.create_snapshot([outside], base_dir=install)


def test_verify_snapshot_detects_wrong_size(tmp_path):
    payload = tmp_path / "payload.bin"
    payload.write_bytes(b"backup data")
    manager = BackupManager(tmp_path / "backups")
    manager.create_snapshot([payload], base_dir=tmp_path, snapshot_name="latest")

    manifest_path = tmp_path / "backups" / "latest" / "manifest.json"
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    data["entries"]["payload.bin"]["size"] = 999
    manifest_path.write_text(json.dumps(data), encoding="utf-8")

    assert manager.verify_snapshot("latest") == ["payload.bin"]


def test_load_manifest_rejects_invalid_json(tmp_path):
    manager = BackupManager(tmp_path / "backups")
    snapshot = tmp_path / "backups" / "latest"
    snapshot.mkdir(parents=True)
    (snapshot / "manifest.json").write_text("{not json", encoding="utf-8")

    with pytest.raises(BackupError, match="Failed to read backup manifest"):
        manager.load_manifest("latest")


# ── Version semantics ────────────────────────────────────────────────────────


def test_prerelease_sorts_before_stable():
    assert BlitzVersion.parse("3.0.0-beta.1") < BlitzVersion.parse("3.0.0")


def test_build_metadata_does_not_affect_equality_or_hash():
    plain = BlitzVersion.parse("3.0.35")
    build = BlitzVersion.parse("3.0.35+abcdef")
    assert plain == build
    assert hash(plain) == hash(build)


# ── Platform discovery and CLI output ───────────────────────────────────────


def test_platform_dir_environment_override(monkeypatch, tmp_path):
    target = tmp_path / "Portable Blitz"
    monkeypatch.setenv("BLITZ_CLI_BLITZ_DIR", str(target))

    paths = resolve_platform_paths(
        PlatformInfo(system="Windows", machine="AMD64", is_64bit=True, is_arm64=False)
    )

    assert paths.app_dir == target
    assert paths.asar == target / "resources" / "app.asar"


def test_status_json_is_valid_json(monkeypatch, capsys):
    import blitz_cli.cli as cli_mod

    monkeypatch.setattr(cli_mod, "_collect_status", lambda _c: {"ok": True, "version": __version__})

    assert run_status(BlitzCLIConfig(), json_output=True) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload == {"ok": True, "version": __version__}


def test_sha512_b64_file_matches_expected(tmp_path):
    path = tmp_path / "data.bin"
    path.write_bytes(b"abc")
    expected = base64.b64encode(hashlib.sha512(b"abc").digest()).decode("ascii")
    assert sha512_b64_file(path) == expected
