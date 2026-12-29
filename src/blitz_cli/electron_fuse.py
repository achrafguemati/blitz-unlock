"""Electron ASAR integrity fuse handling for Blitz executables.

Blitz 3.0.42 enables Electron's ``EnableEmbeddedAsarIntegrityValidation`` fuse.
Electron then validates the ASAR header against a build-time hash and aborts
before any JavaScript runs when ``app.asar`` is repacked.  Flipping that single
fuse state byte from ``1`` to ``0`` lets the patched archive load; a small
sidecar records the change so rollback can restore the pristine executable.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Literal, Optional

from .exceptions import PatchError
from .logging import get_logger

logger = get_logger()

FUSE_SENTINEL = b"dL7pKGdnNz796PbbjQWNKmHXBZaB9tsX"
_FUSE_WIRE_VERSION = 1
_INTEGRITY_FUSE_INDEX = 4
_FUSE_ENABLED = ord("1")
_FUSE_DISABLED = ord("0")
_SIDECAR_SUFFIX = ".blitz-unlock-fuse.json"

FuseState = Literal["enabled", "disabled", "missing", "unknown"]


def _sidecar_path(exe_path: Path) -> Path:
    return exe_path.with_name(exe_path.name + _SIDECAR_SUFFIX)


def _wire_state_offset(data: bytes) -> Optional[int]:
    """Return the byte offset of the ASAR integrity fuse state, if valid."""
    first = data.find(FUSE_SENTINEL)
    if first < 0:
        return None
    if data.find(FUSE_SENTINEL, first + len(FUSE_SENTINEL)) >= 0:
        return None
    base = first + len(FUSE_SENTINEL)
    if base + 2 > len(data) or data[base] != _FUSE_WIRE_VERSION:
        return None
    count = data[base + 1]
    if count <= _INTEGRITY_FUSE_INDEX or base + 2 + count > len(data):
        return None
    return base + 2 + _INTEGRITY_FUSE_INDEX


def integrity_fuse_state(exe_path: Path) -> FuseState:
    """Read the executable's ASAR integrity fuse state without modifying it."""
    try:
        data = exe_path.read_bytes()
    except OSError:
        return "missing"
    offset = _wire_state_offset(data)
    if offset is None:
        return "unknown" if FUSE_SENTINEL in data else "missing"
    state = data[offset]
    if state == _FUSE_ENABLED:
        return "enabled"
    if state == _FUSE_DISABLED:
        return "disabled"
    return "unknown"


def _write_sidecar(sidecar: Path, patched_sha256: str) -> None:
    record = {"original_state": "1", "patched_sha256": patched_sha256}
    tmp = sidecar.with_name(sidecar.name + ".tmp")
    tmp.write_text(json.dumps(record), encoding="utf-8")
    os.replace(tmp, sidecar)


def patch_integrity_fuse(exe_path: Optional[Path]) -> bool:
    """Disable the embedded ASAR integrity fuse when the build enables it.

    Returns:
        ``True`` when the fuse byte was flipped, ``False`` when the executable
        is missing, already disabled, or lacks a recognized Electron fuse wire.
    """
    if exe_path is None or not exe_path.exists():
        return False

    state = integrity_fuse_state(exe_path)
    if state == "disabled":
        sidecar = _sidecar_path(exe_path)
        if sidecar.exists():
            try:
                record = json.loads(sidecar.read_text(encoding="utf-8"))
                current = hashlib.sha256(exe_path.read_bytes()).hexdigest()
                if record.get("patched_sha256") != current:
                    sidecar.unlink(missing_ok=True)
            except (OSError, json.JSONDecodeError):
                sidecar.unlink(missing_ok=True)
        logger.info("Electron ASAR integrity fuse is already disabled: %s", exe_path.name)
        return False

    if state != "enabled":
        logger.warning(
            "Electron ASAR integrity fuse not recognized in %s (%s); leaving it untouched",
            exe_path,
            state,
        )
        return False

    try:
        with exe_path.open("r+b") as handle:
            data = handle.read()
            offset = _wire_state_offset(data)
            if offset is None or data[offset] != _FUSE_ENABLED:
                raise PatchError(
                    f"Cannot locate the Electron ASAR integrity fuse in {exe_path}",
                    detail="The executable fuse wire changed; Blitz was left untouched.",
                )
            handle.seek(offset)
            handle.write(bytes([_FUSE_DISABLED]))
            handle.flush()
            os.fsync(handle.fileno())
    except OSError as exc:
        raise PatchError(
            f"Cannot disable the Electron ASAR integrity fuse in {exe_path}",
            detail=str(exc),
        ) from exc

    sidecar = _sidecar_path(exe_path)
    try:
        _write_sidecar(sidecar, hashlib.sha256(exe_path.read_bytes()).hexdigest())
    except OSError as exc:
        # Never leave the executable modified without a rollback record.
        try:
            with exe_path.open("r+b") as handle:
                handle.seek(offset)
                handle.write(bytes([_FUSE_ENABLED]))
                handle.flush()
                os.fsync(handle.fileno())
        except OSError:
            pass
        raise PatchError(
            f"Cannot record the ASAR integrity fuse change for {exe_path}",
            detail=str(exc),
        ) from exc

    logger.info("Disabled Electron ASAR integrity fuse: %s", exe_path)
    return True


def restore_integrity_fuse(exe_path: Optional[Path]) -> bool:
    """Restore the ASAR integrity fuse if this executable was patched by us."""
    if exe_path is None or not exe_path.exists():
        return False
    sidecar = _sidecar_path(exe_path)
    if not sidecar.exists():
        return False
    try:
        record = json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    try:
        current = hashlib.sha256(exe_path.read_bytes()).hexdigest()
        if record.get("patched_sha256") != current:
            # Blitz updated or replaced the executable; the old sidecar is stale.
            sidecar.unlink(missing_ok=True)
            return False
        with exe_path.open("r+b") as handle:
            data = handle.read()
            offset = _wire_state_offset(data)
            if offset is None or data[offset] != _FUSE_DISABLED:
                return False
            handle.seek(offset)
            handle.write(bytes([_FUSE_ENABLED]))
            handle.flush()
            os.fsync(handle.fileno())
        sidecar.unlink(missing_ok=True)
    except OSError as exc:
        logger.warning(
            "Could not restore the Electron ASAR integrity fuse in %s: %s",
            exe_path,
            exc,
        )
        return False
    logger.info("Restored Electron ASAR integrity fuse: %s", exe_path)
    return True
