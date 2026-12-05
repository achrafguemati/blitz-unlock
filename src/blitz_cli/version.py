"""Blitz version detection from installed application metadata.

Reads the Blitz application version from ``package.json`` inside the ASAR
archive, enabling version gating so patches are only applied to known,
compatible builds.

ASAR archives are *not* standard zip files — they use a custom header format.
We parse the header directly and read ``package.json`` from the data area
using its recorded offset and size.
"""

from __future__ import annotations

import json
import re
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple, cast

from .exceptions import ASARError, VersionError
from .logging import get_logger

logger = get_logger()


@dataclass(frozen=True)
class BlitzVersion:
    """Parsed Blitz application version."""

    major: int
    minor: int
    patch: int
    prerelease: Optional[str] = None
    build: Optional[str] = None

    @property
    def release_tuple(self) -> tuple:
        return (self.major, self.minor, self.patch)

    @classmethod
    def parse(cls, version_string: str) -> "BlitzVersion":
        """Parse a version string like ``1.4.2`` or ``1.4.2-beta.1``."""
        v = version_string.strip()
        build = None
        prerelease = None
        if "+" in v:
            v, build = v.split("+", 1)
        if "-" in v:
            v, prerelease = v.split("-", 1)
        parts = v.split(".")
        if len(parts) != 3:
            raise VersionError(
                f"Cannot parse Blitz version: {version_string!r}",
                detail="Expected format MAJOR.MINOR.PATCH",
            )
        try:
            major, minor, patch = (int(p) for p in parts)
        except ValueError as exc:
            raise VersionError(
                f"Cannot parse Blitz version: {version_string!r}",
                detail=str(exc),
            ) from exc
        return cls(major=major, minor=minor, patch=patch, prerelease=prerelease, build=build)

    def __str__(self) -> str:
        s = f"{self.major}.{self.minor}.{self.patch}"
        if self.prerelease:
            s += f"-{self.prerelease}"
        if self.build:
            s += f"+{self.build}"
        return s

    def __lt__(self, other: "BlitzVersion") -> bool:
        if not isinstance(other, BlitzVersion):
            return NotImplemented
        return self.release_tuple < other.release_tuple

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, BlitzVersion):
            return NotImplemented
        return self.release_tuple == other.release_tuple


def _parse_asar_header_with_offsets(
    asar_path: Path,
) -> Tuple[dict, int]:
    """Parse the ASAR header and return (header_dict, header_len).

    The ASAR binary layout:
      bytes 0-11:  placeholder (12 zero bytes)
      bytes 12-15: header length as uint32 little-endian
      bytes 16+:   UTF-8 JSON header

    Raises:
        ASARError: If the file cannot be read or the header is malformed.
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
        header_len = struct.unpack_from("<I", header_block, 12)[0]
        header = json.loads(header_block[16 : 16 + header_len])
    except (struct.error, json.JSONDecodeError, IndexError) as exc:
        raise ASARError(
            f"Malformed ASAR header in {asar_path}",
            detail=str(exc),
        ) from exc

    return header, header_len


def _find_file_entry(
    node: dict,
    target_name: str,
    prefix: str = "",
) -> Optional[dict]:
    """Walk the ASAR header file tree to find a file entry by name.

    Returns the entry dict (with ``size`` and ``offset``) or ``None``.
    """
    for name, entry in node.get("files", {}).items():
        rel = f"{prefix}/{name}" if prefix else name
        if "files" in entry:
            result = _find_file_entry(entry, target_name, rel)
            if result is not None:
                return result
        if rel == target_name:
            return cast(dict, entry)
    return None


def _read_file_from_asar(
    asar_path: Path,
    header: dict,
    header_len: int,
    target_name: str,
) -> Optional[bytes]:
    """Read a file's content from an ASAR archive's data area.

    Args:
        asar_path: Path to the ASAR file.
        header: Parsed ASAR header dict.
        header_len: Length of the header JSON in bytes.
        target_name: Forward-slash relative path of the file to read.

    Returns:
        File content as bytes, or ``None`` if not found.
    """
    entry = _find_file_entry(header, target_name)
    if entry is None:
        return None
    if "files" in entry:
        return None  # It's a directory, not a file

    offset = int(entry.get("offset", 0))
    size = int(entry.get("size", 0))

    try:
        with asar_path.open("rb") as f:
            # Data area starts right after the header (byte 16 + header_len)
            f.seek(16 + header_len + offset)
            return f.read(size)
    except OSError as exc:
        raise ASARError(
            f"Cannot read file '{target_name}' from ASAR: {asar_path}",
            detail=str(exc),
        ) from exc


def read_blitz_version(asar_path: Path) -> Optional[BlitzVersion]:
    """Read the Blitz version from ``package.json`` inside an ASAR archive.

    Parses the ASAR header directly (ASAR is not a standard zip file) and
    reads ``package.json`` from the data area using its recorded offset.

    Returns:
        A :class:`BlitzVersion` if found, otherwise ``None``.

    Raises:
        ASARError: If the ASAR cannot be read.
        VersionError: If the version string is malformed.
    """
    try:
        header, header_len = _parse_asar_header_with_offsets(asar_path)
    except ASARError:
        raise

    try:
        raw = _read_file_from_asar(asar_path, header, header_len, "package.json")
    except ASARError:
        raise

    if raw is None:
        return None

    try:
        text = raw.decode("utf-8")
        data = json.loads(text)
        version_string = data.get("version")
    except (UnicodeDecodeError, json.JSONDecodeError):
        # package.json may contain garbage before/after, or be truncated.
        # Fall back to a regex scan for the "version" field.
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ASARError(
                f"Malformed package.json inside ASAR: {asar_path}",
                detail=str(exc),
            ) from exc
        m = re.search(r'"version"\s*:\s*"([^"]+)"', text)
        if not m:
            raise ASARError(
                f"Malformed package.json inside ASAR: {asar_path}",
                detail="No 'version' field found",
            ) from None
        version_string = m.group(1)

    if not version_string:
        return None

    try:
        return BlitzVersion.parse(str(version_string))
    except VersionError as exc:
        raise ASARError(
            f"Cannot parse Blitz version from ASAR: {asar_path}",
            detail=str(exc),
        ) from exc
    if not version_string:
        return None

    try:
        return BlitzVersion.parse(str(version_string))
    except VersionError as exc:
        raise ASARError(
            f"Cannot parse Blitz version from ASAR: {asar_path}",
            detail=str(exc),
        ) from exc


def is_version_supported(
    version: Optional[BlitzVersion],
    supported: list,
) -> bool:
    """Check whether a detected Blitz version is in the supported list.

    ``supported`` is a list of version strings (e.g. ``["1.4.2", "1.4.3"]``).
    Returns False if version is None or not in the list.
    """
    if version is None:
        return False
    try:
        supported_parsed = [BlitzVersion.parse(v) for v in supported]
    except VersionError:
        return False
    return version in supported_parsed
