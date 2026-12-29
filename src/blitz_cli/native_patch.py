"""Native tamper-check patch for Blitz's ``blitz_core.node``.

Blitz 3.0.35 ships a native module that verifies ``app.asar`` (and a few other
files) against hashes baked into the binary.  Repacking the ASAR — even with
zero source changes — makes that check fail and the app exits with code 3
while writing ``E6 Error.`` to ``crash.log``.

The verifier is one large LTO function.  At the point where the ``E6`` error
is about to be raised, the compiler emitted::

    84 db              test bl, bl
    0f 84 <rel32>      je   <verification passed>

``bl`` holds the "mismatch" flag.  Replacing ``test bl, bl`` with
``xor ebx, ebx`` keeps the instruction length identical, sets ZF, and makes
the branch always take the success path.  The rest of the app is untouched.

The module is copied from ``resources/binaries`` into
``%APPDATA%/Blitz/blitz-deps/<version>`` on launch, so existing cached copies
are patched as well.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from pathlib import Path
from typing import List, Literal, Optional, Sequence

from .exceptions import PatchError
from .hashes import sha256_file
from .logging import get_logger

logger = get_logger()

CoreState = Literal["pristine", "patched", "unknown"]

# 22-byte signature around the fatal E6 branch.  The first two bytes are the
# instruction we replace.  The following bytes (conditional jump + the E6
# message setup) make the anchor unique inside blitz_core.node.
_PRISTINE_SIGNATURE = bytes.fromhex("84db0f84a2010000c644243006488d542430488d0d")
_PATCHED_SIGNATURE = bytes.fromhex("31db0f84a2010000c644243006488d542430488d0d")


def core_state(path: Path) -> CoreState:
    """Return whether *path* contains the pristine or patched verifier."""
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise PatchError(
            f"Cannot read native module: {path}",
            detail=str(exc),
        ) from exc

    if data.count(_PATCHED_SIGNATURE) == 1 and data.count(_PRISTINE_SIGNATURE) == 0:
        return "patched"
    if data.count(_PRISTINE_SIGNATURE) == 1 and data.count(_PATCHED_SIGNATURE) == 0:
        return "pristine"
    return "unknown"


def backup_path(path: Path) -> Path:
    """Return the pristine-copy path kept next to the live native module."""
    return path.with_name(path.name + ".orig")


def ensure_pristine_core(path: Path) -> Optional[Path]:
    """Ensure a pristine backup of the native module exists.

    If the live module is already patched, restore it from the ``.orig`` copy
    first so that backup snapshots are always taken from pristine bytes.

    Returns:
        Path to the pristine backup, or ``None`` if the live module is
        patched/unknown and no usable pristine copy is available.
    """
    if not path.exists():
        return None

    backup = backup_path(path)
    state = core_state(path)

    if state == "pristine":
        # Always mirror the live pristine module. A stale .orig from an older
        # Blitz build must never be restored over a newer native module.
        if (
            not backup.exists()
            or core_state(backup) != "pristine"
            or sha256_file(backup) != sha256_file(path)
        ):
            shutil.copy2(path, backup)
            logger.info("Saved pristine native backup: %s", backup.name)
        return backup

    if state == "patched":
        if backup.exists() and core_state(backup) == "pristine":
            shutil.copy2(backup, path)
            logger.info("Restored native module from pristine backup")
            return backup
        return None

    logger.warning("Unrecognized native module layout: %s", path)
    return None


def patch_core(path: Path) -> bool:
    """Apply the verifier bypass to a single native module.

    Returns:
        ``True`` if the file was modified, ``False`` if it was already patched.

    Raises:
        PatchError: If the expected signature is missing or ambiguous.
    """
    state = core_state(path)
    if state == "patched":
        return False
    if state != "pristine":
        raise PatchError(
            f"Unsupported native module layout: {path}",
            detail=(
                "This Blitz build does not match the known verifier signature. "
                "The native tamper-check bypass cannot be applied safely."
            ),
        )

    data = path.read_bytes()
    patched = data.replace(_PRISTINE_SIGNATURE, _PATCHED_SIGNATURE, 1)
    if patched == data:  # pragma: no cover - guarded by core_state
        raise PatchError("Native patch produced no change", detail=str(path))

    try:
        path.write_bytes(patched)
    except OSError as exc:
        raise PatchError(
            f"Cannot write patched native module: {path}",
            detail=str(exc),
        ) from exc

    logger.info("Patched native tamper check: %s", path)
    return True


def update_native_hash_manifest(src_dir: Path, core_path: Path) -> bool:
    """Refresh ``src/binary-hashes.json`` for the patched ``blitz_core.node``.

    Blitz 3.0.42 added a JavaScript-side SHA-256 check that compares
    ``%APPDATA%/Blitz/blitz-deps/<version>/blitz_core.node`` against this
    manifest.  Older builds do not ship the manifest, so they are left alone.

    Returns:
        ``True`` when the manifest was updated, ``False`` when no matching
        manifest entry needed changing.
    """
    manifest = src_dir / "src" / "binary-hashes.json"
    if not manifest.exists():
        return False
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PatchError(
            "Cannot read the native module hash manifest",
            detail=f"{manifest}: {exc}",
        ) from exc
    if not isinstance(data, dict) or "blitz_core.node" not in data:
        raise PatchError(
            "Native module hash manifest has an unexpected layout",
            detail=f"{manifest} does not contain a 'blitz_core.node' entry",
        )
    digest = hashlib.sha256(core_path.read_bytes()).hexdigest()
    if data["blitz_core.node"] == digest:
        return False
    data["blitz_core.node"] = digest
    try:
        manifest.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError as exc:
        raise PatchError(
            "Cannot update the native module hash manifest",
            detail=f"{manifest}: {exc}",
        ) from exc
    logger.info("Updated binary-hashes.json for patched %s", core_path.name)
    return True


def _cache_roots() -> List[Path]:
    """Return Blitz user-data roots that may contain a ``blitz-deps`` cache."""
    roots: List[Path] = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        roots.append(Path(appdata) / "Blitz")

    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        roots.append(Path(xdg) / "Blitz")

    home = Path.home()
    roots.extend(
        [
            home / "Library" / "Application Support" / "Blitz",  # macOS
            home / ".config" / "Blitz",  # Linux
            home / ".config" / "blitz",
        ]
    )

    unique: List[Path] = []
    seen: set[Path] = set()
    for root in roots:
        if root in seen:
            continue
        seen.add(root)
        unique.append(root)
    return unique


def cached_core_paths() -> List[Path]:
    """Return copies of ``blitz_core.node`` cached under Blitz's data dirs."""
    found: List[Path] = []
    for root in _cache_roots():
        deps_dir = root / "blitz-deps"
        if deps_dir.is_dir():
            found.extend(deps_dir.glob("*/blitz_core.node"))
    return sorted(set(found))


def patch_cached_cores(paths: Sequence[Path]) -> int:
    """Patch every cached native module that matches the known signature.

    Cached modules that do not match are left alone: they may belong to a
    different Blitz version.  Returns the number of files modified.
    """
    changed = 0
    for path in paths:
        try:
            if patch_core(path):
                changed += 1
        except PatchError as exc:
            logger.warning("Skipping cached native module %s: %s", path, exc)
    return changed


def sync_cached_cores(source: Path) -> int:
    """Copy the pristine native module over every cached copy.

    Used after rollback so the next launch does not keep using a patched
    module from the dependency cache.  Waits briefly for dying Blitz
    processes to release their handles.

    Cached modules with an unrecognized layout are left untouched: they may
    belong to a different Blitz build, and overwriting them could break that
    build's verifier.
    """
    try:
        source_state = core_state(source)
        source_digest = sha256_file(source)
    except (PatchError, OSError) as exc:
        logger.warning("Cannot refresh cached native modules: %s", exc)
        return 0
    if source_state != "pristine":
        logger.warning(
            "Cannot refresh cached native modules from a %s source: %s",
            source_state,
            source,
        )
        return 0

    changed = 0
    for path in cached_core_paths():
        if path == source:
            continue
        try:
            state = core_state(path)
        except PatchError as exc:
            logger.warning("Skipping cached native module %s: %s", path, exc)
            continue
        if state == "unknown":
            logger.warning(
                "Skipping unrecognized cached native module (possibly another Blitz build): %s",
                path,
            )
            continue
        if state == "pristine":
            try:
                if sha256_file(path) == source_digest:
                    continue
            except OSError as exc:
                logger.warning("Could not compare cached native module %s: %s", path, exc)
                continue

        last_exc: Optional[BaseException] = None
        for _ in range(10):
            try:
                shutil.copy2(source, path)
                changed += 1
                last_exc = None
                break
            except OSError as exc:
                last_exc = exc
                time.sleep(0.5)
        if last_exc is not None:
            logger.warning("Could not refresh cached native module %s: %s", path, last_exc)
    return changed
