"""Tests for the Electron ASAR integrity fuse bypass and native hash manifest refresh."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from blitz_cli.electron_fuse import (
    integrity_fuse_state,
    patch_integrity_fuse,
    restore_integrity_fuse,
)
from blitz_cli.exceptions import PatchError
from blitz_cli.native_patch import update_native_hash_manifest

SENTINEL = b"dL7pKGdnNz796PbbjQWNKmHXBZaB9tsX"


def _write_fake_exe(path: Path, states: str = "00001101", version: int = 1) -> bytes:
    data = (
        b"MZ"
        + b"\x00" * 96
        + SENTINEL
        + bytes([version, len(states)])
        + states.encode("ascii")
        + b"\x00" * 96
    )
    path.write_bytes(data)
    return data


def test_integrity_fuse_state_patch_and_restore(tmp_path):
    exe = tmp_path / "Blitz.exe"
    original = _write_fake_exe(exe)

    assert integrity_fuse_state(exe) == "enabled"
    assert patch_integrity_fuse(exe) is True
    assert integrity_fuse_state(exe) == "disabled"
    assert exe.read_bytes() != original

    # Idempotent while the fuse is already disabled.
    assert patch_integrity_fuse(exe) is False
    assert integrity_fuse_state(exe) == "disabled"

    assert restore_integrity_fuse(exe) is True
    assert integrity_fuse_state(exe) == "enabled"
    assert exe.read_bytes() == original
    assert not (tmp_path / "Blitz.exe.blitz-unlock-fuse.json").exists()


def test_integrity_fuse_skips_missing_and_unknown_layouts(tmp_path):
    missing = tmp_path / "Missing.exe"
    assert integrity_fuse_state(missing) == "missing"
    assert patch_integrity_fuse(missing) is False

    no_wire = tmp_path / "NoWire.exe"
    no_wire.write_bytes(b"plain executable")
    before = no_wire.read_bytes()
    assert integrity_fuse_state(no_wire) == "missing"
    assert patch_integrity_fuse(no_wire) is False
    assert no_wire.read_bytes() == before

    bad_version = tmp_path / "BadVersion.exe"
    _write_fake_exe(bad_version, version=2)
    before = bad_version.read_bytes()
    assert integrity_fuse_state(bad_version) == "unknown"
    assert patch_integrity_fuse(bad_version) is False
    assert bad_version.read_bytes() == before


def test_restore_integrity_fuse_ignores_stale_sidecar_after_update(tmp_path):
    exe = tmp_path / "Blitz.exe"
    _write_fake_exe(exe)
    assert patch_integrity_fuse(exe) is True

    # Simulate Blitz auto-update replacing the executable while the sidecar
    # from the previous build is still present.
    replacement = _write_fake_exe(exe, states="01001101")
    assert restore_integrity_fuse(exe) is False
    assert exe.read_bytes() == replacement
    assert integrity_fuse_state(exe) == "enabled"
    assert not (tmp_path / "Blitz.exe.blitz-unlock-fuse.json").exists()


def test_update_native_hash_manifest_updates_only_blitz_core(tmp_path):
    src_dir = tmp_path / "asar-src"
    (src_dir / "src").mkdir(parents=True)
    manifest = src_dir / "src" / "binary-hashes.json"
    original = {"index.node": "abc", "blitz_core.node": "old"}
    manifest.write_text(json.dumps(original, indent=2), encoding="utf-8")
    core = tmp_path / "blitz_core.node"
    core.write_bytes(b"patched native module bytes")
    expected = hashlib.sha256(core.read_bytes()).hexdigest()

    assert update_native_hash_manifest(src_dir, core) is True
    updated = json.loads(manifest.read_text(encoding="utf-8"))
    assert updated == {"index.node": "abc", "blitz_core.node": expected}
    assert update_native_hash_manifest(src_dir, core) is False


def test_update_native_hash_manifest_skips_older_builds_and_rejects_bad_layout(tmp_path):
    src_dir = tmp_path / "asar-src"
    src_dir.mkdir()
    core = tmp_path / "blitz_core.node"
    core.write_bytes(b"core")

    assert update_native_hash_manifest(src_dir, core) is False

    manifest = src_dir / "src" / "binary-hashes.json"
    manifest.parent.mkdir()
    manifest.write_text("not json", encoding="utf-8")
    with pytest.raises(PatchError):
        update_native_hash_manifest(src_dir, core)

    manifest.write_text(json.dumps({"index.node": "abc"}), encoding="utf-8")
    with pytest.raises(PatchError):
        update_native_hash_manifest(src_dir, core)
