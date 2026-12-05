"""ASAR archive management for Blitz customization.

Handles extraction, patching, and repacking of Electron ``app.asar`` archives
with preservation of unpacked native modules and idempotent operation.
"""

from __future__ import annotations

import json
import shutil
import struct
import subprocess
from collections import defaultdict
from pathlib import Path
from typing import Set, Tuple

from .exceptions import ASARError, DependencyError
from .logging import get_logger

logger = get_logger()

# Pin the packer. An unpinned ``npx`` fetch can silently move to a release that
# requires a newer Node.js than the user has, which would break patching at the
# worst possible moment. 3.4.x supports Node.js 18+ and the CLI flags used here.
ASAR_CLI = "@electron/asar@3.4.1"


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


def parse_asar_header(asar_path: Path) -> Tuple[Set[str], Set[str]]:
    """Parse an ASAR archive header.

    Returns:
        (all_files, unpacked_files) — sets of forward-slash relative paths.

    Raises:
        ASARError: If the file cannot be read or parsed.
    """
    try:
        with asar_path.open("rb") as f:
            header_block = f.read(1024 * 1024)
    except OSError as exc:
        raise ASARError(
            f"Cannot read ASAR file: {asar_path}",
            detail=str(exc),
        ) from exc

    if len(header_block) < 16:
        raise ASARError(
            f"ASAR file too small to contain header: {asar_path}",
            detail=f"Read {len(header_block)} bytes, need at least 16",
        )

    try:
        json_len = struct.unpack_from("<I", header_block, 12)[0]
        header_json = header_block[16 : 16 + json_len]
        header = json.loads(header_json)
    except (struct.error, json.JSONDecodeError, IndexError) as exc:
        raise ASARError(
            f"Malformed ASAR header in {asar_path}",
            detail=str(exc),
        ) from exc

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


def extract_asar(src: Path, dest: Path, node_path: str, npx_path: str) -> None:
    """Extract an ASAR archive to a directory.

    Raises:
        ASARError: If extraction fails.
    """
    dest.mkdir(parents=True, exist_ok=True)
    try:
        subprocess.run(
            [npx_path, "--yes", ASAR_CLI, "extract", str(src), str(dest)],
            check=True,
            capture_output=True,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.CalledProcessError as exc:
        raise ASARError(
            f"Failed to extract ASAR: {src}",
            detail=exc.stderr.decode("utf-8", errors="replace") if exc.stderr else str(exc),
        ) from exc
    except FileNotFoundError as exc:
        raise ASARError(
            f"npx not found or not executable: {npx_path}",
            detail=str(exc),
        ) from exc


def repack_asar(
    src: Path,
    out: Path,
    unpack_glob: str,
    node_path: str,
    npm_path: str,
    npx_path: str,
    preserve_unpacked: bool = True,
) -> None:
    """Repack a directory into an ASAR archive.

    Uses the ``@electron/asar`` CLI (``asar pack``) which is more reliable
    across Node.js versions than the ``createPackageWithOptions`` API.

    Optionally preserves installer-placed ``app.asar.unpacked/`` files so that
    native modules keep their original security attributes on Windows.

    Raises:
        ASARError: If repacking fails.
    """
    unpacked_dir = out.parent / (out.name + ".unpacked")
    backup_dir = out.parent / (out.name + ".unpacked.bak")

    if preserve_unpacked and unpacked_dir.exists():
        if backup_dir.exists():
            shutil.rmtree(backup_dir, ignore_errors=True)
        shutil.copytree(unpacked_dir, backup_dir)

    try:
        # ``asar pack`` accepts exactly one ``--unpack`` glob. Brace
        # patterns like "{**/a/**,**/b/**}" are expanded by minimatch, so
        # the whole expression must be passed as a single argument.
        # Splitting it into multiple ``--unpack`` flags silently drops all
        # but the last pattern, which packs native modules into the archive
        # and makes Electron crash when it extracts them to a temp dir.
        unpack_args: list[str] = []
        if unpack_glob:
            unpack_args = ["--unpack", unpack_glob]

        cmd = [
            npx_path,
            "--yes",
            ASAR_CLI,
            "pack",
            str(src),
            str(out),
        ] + unpack_args

        subprocess.run(cmd, check=True, capture_output=True, stdin=subprocess.DEVNULL)
    except subprocess.CalledProcessError as exc:
        raise ASARError(
            f"Failed to repack ASAR to {out}",
            detail=exc.stderr.decode("utf-8", errors="replace") if exc.stderr else str(exc),
        ) from exc
    finally:
        if preserve_unpacked and backup_dir.exists():
            if unpacked_dir.exists():
                shutil.rmtree(unpacked_dir, ignore_errors=True)
            shutil.copytree(backup_dir, unpacked_dir)
            shutil.rmtree(backup_dir, ignore_errors=True)
