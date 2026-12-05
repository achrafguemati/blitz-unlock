"""ASAR archive management for Blitz customization.

The module keeps all binary-format knowledge in one place: header parsing,
extraction, and transactional repacking.  A repack never writes directly over
the live ``app.asar``; it builds a sibling archive first, validates the
unpacked-file flags, and only then swaps the files into place.  If anything
fails, the previous archive and ``app.asar.unpacked`` directory remain usable.
"""

from __future__ import annotations

import filecmp
import json
import os
import shutil
import struct
import subprocess
from collections import defaultdict
from pathlib import Path
from typing import Iterable, Optional, Set, Tuple

from .exceptions import ASARError, DependencyError
from .logging import get_logger

logger = get_logger()

# Pin the packer. An unpinned ``npx`` fetch can silently move to a release that
# requires a newer Node.js than the user has, which would break patching at the
# worst possible moment. 3.4.x supports Node.js 18+ and the CLI flags used here.
ASAR_CLI = "@electron/asar@3.4.1"

ASAR_PREFIX_SIZE = 16
MAX_HEADER_SIZE = 64 * 1024 * 1024
DEFAULT_ASAR_TIMEOUT = 600


def require_node_tools() -> Tuple[str, str, str]:
    """Locate node, npm, and npx on PATH.

    Returns:
        Tuple of (node_path, npm_path, npx_path).

    Raises:
        DependencyError: If any tool is missing.
    """
    missing = []
    for name in ("node", "npm", "npx"):
        if shutil.which(name) is None:
            missing.append(name)
    if missing:
        raise DependencyError(
            "Missing required Node.js tools",
            detail=", ".join(missing) + " — install Node.js and ensure it is on PATH",
        )
    node_path = shutil.which("node")
    npm_path = shutil.which("npm")
    npx_path = shutil.which("npx")
    if node_path is None or npm_path is None or npx_path is None:  # pragma: no cover
        raise DependencyError(
            "Missing required Node.js tools",
            detail="node, npm, and npx must all be on PATH",
        )
    return (node_path, npm_path, npx_path)


def read_asar_header(asar_path: Path) -> Tuple[dict, int]:
    """Read and parse the JSON header of an ASAR archive.

    The ASAR binary layout is:

    * bytes 0-11: placeholder
    * bytes 12-15: header length as uint32 little-endian
    * bytes 16+: UTF-8 JSON header

    The header is read using its declared length instead of a fixed buffer, so
    large Electron archives do not fail merely because their file index is
    bigger than one megabyte.

    Returns:
        ``(header_dict, header_len)``.

    Raises:
        ASARError: If the file cannot be read or the header is malformed.
    """
    try:
        file_size = asar_path.stat().st_size
        with asar_path.open("rb") as f:
            prefix = f.read(ASAR_PREFIX_SIZE)
            if len(prefix) < ASAR_PREFIX_SIZE:
                raise ASARError(
                    f"ASAR file too small to contain header: {asar_path}",
                    detail=f"Read {len(prefix)} bytes, need at least {ASAR_PREFIX_SIZE}",
                )
            header_len = struct.unpack_from("<I", prefix, 12)[0]
            if header_len == 0:
                raise ASARError(
                    f"ASAR header is empty: {asar_path}",
                    detail="The archive declares a zero-length header",
                )
            if header_len > MAX_HEADER_SIZE:
                raise ASARError(
                    f"ASAR header is unexpectedly large: {asar_path}",
                    detail=f"Declared {header_len} bytes (limit {MAX_HEADER_SIZE})",
                )
            if ASAR_PREFIX_SIZE + header_len > file_size:
                raise ASARError(
                    f"ASAR header extends past end of file: {asar_path}",
                    detail=(
                        f"Header needs {ASAR_PREFIX_SIZE + header_len} bytes, "
                        f"file has {file_size}"
                    ),
                )
            f.seek(ASAR_PREFIX_SIZE)
            header_bytes = f.read(header_len)
    except ASARError:
        raise
    except OSError as exc:
        raise ASARError(
            f"Cannot read ASAR file: {asar_path}",
            detail=str(exc),
        ) from exc

    try:
        header = json.loads(header_bytes)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ASARError(
            f"Malformed ASAR header in {asar_path}",
            detail=str(exc),
        ) from exc
    if not isinstance(header, dict):
        raise ASARError(
            f"Malformed ASAR header in {asar_path}",
            detail="Header root is not a JSON object",
        )
    return header, header_len


def parse_asar_header(asar_path: Path) -> Tuple[Set[str], Set[str]]:
    """Parse an ASAR archive header.

    Returns:
        (all_files, unpacked_files) — sets of forward-slash relative paths.

    Raises:
        ASARError: If the file cannot be read or parsed.
    """
    header, _header_len = read_asar_header(asar_path)

    all_files: Set[str] = set()
    unpacked: Set[str] = set()

    def walk(node: dict, prefix: str = "") -> None:
        for name, entry in node.get("files", {}).items():
            rel = f"{prefix}/{name}" if prefix else name
            if isinstance(entry, dict) and "files" in entry:
                walk(entry, rel)
            else:
                all_files.add(rel)
                if isinstance(entry, dict) and entry.get("unpacked"):
                    unpacked.add(rel)

    walk(header)
    return all_files, unpacked


def validate_asar(path: Path) -> int:
    """Validate that every packed file entry stays inside the archive.

    A truncated or interrupted ``asar pack`` can leave a syntactically valid
    header whose offsets point past the end of the file. Electron would then
    crash while starting. Checking bounds before the live swap turns that into
    a clean, recoverable error.

    Returns:
        Number of packed file entries checked.

    Raises:
        ASARError: If any entry is out of bounds.
    """
    header, header_len = read_asar_header(path)
    data_start = ASAR_PREFIX_SIZE + header_len
    try:
        archive_size = path.stat().st_size
    except OSError as exc:
        raise ASARError(f"Cannot read ASAR file: {path}", detail=str(exc)) from exc

    checked = 0

    def walk(node: dict) -> None:
        nonlocal checked
        for name, entry in node.get("files", {}).items():
            if not isinstance(entry, dict):
                raise ASARError(
                    f"Malformed ASAR entry in {path}",
                    detail=f"Entry {name!r} is not an object",
                )
            if "files" in entry:
                walk(entry)
                continue
            if entry.get("unpacked") or "link" in entry:
                continue
            try:
                offset = int(entry.get("offset", 0))
                size = int(entry.get("size", 0))
            except (TypeError, ValueError) as exc:
                raise ASARError(
                    f"Malformed ASAR entry in {path}",
                    detail=f"Entry {name!r} has a non-numeric offset or size",
                ) from exc
            if offset < 0 or size < 0 or data_start + offset + size > archive_size:
                raise ASARError(
                    f"ASAR entry is out of bounds in {path}",
                    detail=(
                        f"{name}: offset={offset} size={size} "
                        f"data_start={data_start} archive={archive_size}"
                    ),
                )
            checked += 1

    walk(header)
    return checked


def _tree_files(root: Path) -> dict[str, Path]:
    return {path.relative_to(root).as_posix(): path for path in root.rglob("*") if path.is_file()}


def _trees_equal(left: Path, right: Path) -> bool:
    """Return True when two directory trees contain identical files."""
    left_files = _tree_files(left)
    right_files = _tree_files(right)
    if set(left_files) != set(right_files):
        return False
    for rel, left_path in left_files.items():
        right_path = right_files[rel]
        try:
            if left_path.stat().st_size != right_path.stat().st_size:
                return False
        except OSError:
            return False
        if not filecmp.cmp(left_path, right_path, shallow=False):
            return False
    return True


def derive_unpack_glob(all_files: Set[str], unpacked: Set[str]) -> str:
    """Derive minimal unpack glob patterns for originally-unpacked files.

    Mirrors the logic from the original project but is unit-testable and
    clearly documented. Returns a glob string suitable for
    ``@electron/asar`` ``createPackageWithOptions``, or ``""`` when nothing
    is unpacked.
    """
    all_dir_children: dict = defaultdict(set)
    for p in all_files:
        parts = p.split("/")
        for depth in range(1, len(parts)):
            parent = "/".join(parts[:depth])
            child = "/".join(parts[: depth + 1])
            all_dir_children[parent].add(child)

    fully_unpacked: Set[str] = set()

    def is_full(node: str) -> bool:
        if node in fully_unpacked:
            return True
        children = all_dir_children.get(node)
        if not children:
            return node in unpacked
        result = all(is_full(c) for c in children)
        if result:
            fully_unpacked.add(node)
        return result

    for d in list(all_dir_children):
        is_full(d)

    minimal: list[str] = []
    for d in sorted(fully_unpacked):
        parts = d.split("/")
        parent = "/".join(parts[:-1])
        if parent not in fully_unpacked:
            minimal.append(f"**/{d}/**")

    covered: Set[str] = set()
    for g in minimal:
        bare = g.removeprefix("**/")[:-3]
        for p in unpacked:
            if p == bare or p.startswith(bare + "/"):
                covered.add(p)
    for p in unpacked:
        if p not in covered:
            minimal.append(f"**/{p}")

    if not minimal:
        return ""
    if len(minimal) == 1:
        return minimal[0]
    return "{" + ",".join(minimal) + "}"


def _run_asar(command: list[str], action: str, timeout: int) -> None:
    try:
        subprocess.run(
            command,
            check=True,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise ASARError(
            f"{action} timed out after {timeout}s",
            detail="Check your network connection and Node.js installation",
        ) from exc
    except subprocess.CalledProcessError as exc:
        raise ASARError(
            f"{action} failed",
            detail=exc.stderr.decode("utf-8", errors="replace") if exc.stderr else str(exc),
        ) from exc
    except FileNotFoundError as exc:
        raise ASARError(
            "npx not found or not executable",
            detail=str(exc),
        ) from exc


def extract_asar(
    src: Path,
    dest: Path,
    npx_path: str,
    *,
    timeout: int = DEFAULT_ASAR_TIMEOUT,
) -> None:
    """Extract an ASAR archive to a directory.

    Raises:
        ASARError: If extraction fails or times out.
    """
    dest.mkdir(parents=True, exist_ok=True)
    _run_asar(
        [npx_path, "--yes", ASAR_CLI, "extract", str(src), str(dest)],
        f"Failed to extract ASAR: {src}",
        timeout,
    )


def _remove_tree(path: Path) -> None:
    try:
        if path.is_dir():
            shutil.rmtree(path)
        elif path.exists():
            path.unlink()
    except OSError as exc:  # pragma: no cover - best effort cleanup
        logger.debug("Could not remove temporary path %s: %s", path, exc)


def _restore_unpacked(live_unpacked: Path, backup_unpacked: Path) -> None:
    """Put the original unpacked directory back after a failed swap."""
    if not backup_unpacked.exists():
        return
    try:
        _remove_tree(live_unpacked)
        os.replace(backup_unpacked, live_unpacked)
    except OSError as exc:  # pragma: no cover - best effort recovery
        logger.error("Could not restore %s from %s: %s", live_unpacked, backup_unpacked, exc)


def repack_asar(
    src: Path,
    out: Path,
    unpack_glob: str,
    npx_path: str,
    *,
    expected_unpacked: Optional[Iterable[str]] = None,
    timeout: int = DEFAULT_ASAR_TIMEOUT,
) -> None:
    """Repack a directory into an ASAR archive transactionally.

    The archive is built next to ``out``, checked for header/offset integrity,
    and only then renamed over the live file.  An identical
    ``app.asar.unpacked`` tree is left untouched; a changed tree is swapped
    with a rollback copy. A crash or failed pack cannot leave Electron with a
    truncated archive.

    Args:
        src: Directory containing the patched application files.
        out: Final ``app.asar`` path.
        unpack_glob: Single glob describing files that must stay unpacked.
        npx_path: Path to ``npx``.
        expected_unpacked: Optional set of unpacked paths the finished archive
            must contain.  A mismatch aborts before the live archive is touched.
        timeout: Maximum time for the pack command.

    Raises:
        ASARError: If packing, validation, or the final swap fails.
    """
    out.parent.mkdir(parents=True, exist_ok=True)
    suffix = f".{os.getpid()}.new"
    tmp_out = out.with_name(f".{out.name}{suffix}")
    tmp_unpacked = tmp_out.with_name(tmp_out.name + ".unpacked")
    live_unpacked = out.with_name(out.name + ".unpacked")
    backup_unpacked = out.with_name(out.name + ".unpacked.old")

    _remove_tree(tmp_out)
    _remove_tree(tmp_unpacked)
    _remove_tree(backup_unpacked)

    unpack_args: list[str] = []
    if unpack_glob:
        # ``asar pack`` accepts exactly one ``--unpack`` glob. Brace patterns
        # like "{**/a/**,**/b/**}" are expanded by minimatch, so the whole
        # expression must be passed as a single argument. Splitting it into
        # multiple ``--unpack`` flags silently drops all but the last pattern,
        # which packs native modules into the archive and makes Electron crash
        # when it extracts them to a temp directory.
        unpack_args = ["--unpack", unpack_glob]

    command = [
        npx_path,
        "--yes",
        ASAR_CLI,
        "pack",
        str(src),
        str(tmp_out),
    ] + unpack_args

    _run_asar(command, f"Failed to repack ASAR to {out}", timeout)

    if not tmp_out.exists():
        _remove_tree(tmp_unpacked)
        raise ASARError(
            f"ASAR pack reported success but produced no archive: {tmp_out}",
            detail="The @electron/asar CLI did not create the expected output file",
        )

    try:
        _all_files, actual_unpacked = parse_asar_header(tmp_out)
        validate_asar(tmp_out)
        if expected_unpacked is not None:
            expected = set(expected_unpacked)
            if actual_unpacked != expected:
                missing = sorted(expected - actual_unpacked)
                extra = sorted(actual_unpacked - expected)
                detail_parts = []
                if missing:
                    detail_parts.append(f"missing: {', '.join(missing[:3])}")
                if extra:
                    detail_parts.append(f"unexpected: {', '.join(extra[:3])}")
                raise ASARError(
                    "Repacked ASAR has different unpacked-file flags",
                    detail="; ".join(detail_parts) or "unpacked set changed",
                )
    except Exception:
        _remove_tree(tmp_out)
        _remove_tree(tmp_unpacked)
        raise

    # The patcher only changes files inside the archive. When the generated
    # unpacked tree is byte-identical to the live one, leave the live directory
    # alone. This removes the only multi-step swap window in the common case.
    reuse_live_unpacked = (
        tmp_unpacked.is_dir()
        and live_unpacked.is_dir()
        and _trees_equal(tmp_unpacked, live_unpacked)
    )
    if reuse_live_unpacked:
        _remove_tree(tmp_unpacked)

    swapped_unpacked = False
    try:
        if tmp_unpacked.exists():
            if live_unpacked.exists():
                os.replace(live_unpacked, backup_unpacked)
            os.replace(tmp_unpacked, live_unpacked)
            swapped_unpacked = True
        elif expected_unpacked and set(expected_unpacked) and not live_unpacked.is_dir():
            raise ASARError(
                "Repacked ASAR did not produce an unpacked directory",
                detail=f"Expected unpacked files under {live_unpacked}",
            )

        os.replace(tmp_out, out)
    except ASARError:
        if swapped_unpacked:
            _restore_unpacked(live_unpacked, backup_unpacked)
        _remove_tree(tmp_out)
        _remove_tree(tmp_unpacked)
        raise
    except OSError as exc:
        if swapped_unpacked:
            _restore_unpacked(live_unpacked, backup_unpacked)
        _remove_tree(tmp_out)
        _remove_tree(tmp_unpacked)
        raise ASARError(
            f"Could not replace live ASAR: {out}",
            detail=str(exc),
        ) from exc

    _remove_tree(backup_unpacked)
    _remove_tree(tmp_unpacked)
    logger.info("Repacked ASAR atomically: %s", out.name)
