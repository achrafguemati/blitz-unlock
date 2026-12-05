"""Blitz version detection from installed application metadata.

Reads the Blitz application version from ``package.json`` inside the ASAR
archive, enabling version gating so patches are only applied to known,
compatible builds.  ASAR header parsing lives in :mod:`blitz_cli.asar` so the
format is implemented once.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence, cast

from .asar import read_asar_header
from .exceptions import ASARError, VersionError
from .logging import get_logger

logger = get_logger()

_VERSION_RE = re.compile(
    r"^(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)"
    r"(?:-(?P<prerelease>[0-9A-Za-z.-]+))?"
    r"(?:\+(?P<build>[0-9A-Za-z.-]+))?$"
)


@dataclass(frozen=True)
class BlitzVersion:
    """Parsed Blitz application version with SemVer-style precedence."""

    major: int
    minor: int
    patch: int
    prerelease: Optional[str] = None
    build: Optional[str] = None

    @property
    def release_tuple(self) -> tuple[int, int, int]:
        return (self.major, self.minor, self.patch)

    @property
    def _precedence_key(self) -> tuple:
        """Return a key that orders prereleases before stable releases."""
        if not self.prerelease:
            return (1,)
        parts: list[tuple[int, object]] = []
        for part in self.prerelease.split("."):
            if part.isdigit():
                parts.append((0, int(part)))
            else:
                parts.append((1, part))
        return (0, tuple(parts))

    @classmethod
    def parse(cls, version_string: str) -> "BlitzVersion":
        """Parse a version string such as ``3.0.35`` or ``3.1.0-beta.1``.

        Raises:
            VersionError: If the string is not a valid version.
        """
        raw = str(version_string).strip()
        match = _VERSION_RE.match(raw)
        if match is None:
            raise VersionError(
                f"Cannot parse Blitz version: {version_string!r}",
                detail="Expected format MAJOR.MINOR.PATCH",
            )
        return cls(
            major=int(match.group("major")),
            minor=int(match.group("minor")),
            patch=int(match.group("patch")),
            prerelease=match.group("prerelease"),
            build=match.group("build"),
        )

    def __str__(self) -> str:
        value = f"{self.major}.{self.minor}.{self.patch}"
        if self.prerelease:
            value += f"-{self.prerelease}"
        if self.build:
            value += f"+{self.build}"
        return value

    def __lt__(self, other: "BlitzVersion") -> bool:
        if not isinstance(other, BlitzVersion):
            return NotImplemented
        return (self.release_tuple, self._precedence_key) < (
            other.release_tuple,
            other._precedence_key,
        )

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, BlitzVersion):
            return NotImplemented
        # Build metadata does not affect SemVer precedence.
        return (self.release_tuple, self._precedence_key) == (
            other.release_tuple,
            other._precedence_key,
        )

    def __hash__(self) -> int:
        return hash((self.release_tuple, self._precedence_key))


def _find_file_entry(
    node: dict,
    target_name: str,
    prefix: str = "",
) -> Optional[dict]:
    """Walk the ASAR header file tree to find a file entry by name."""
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

    Returns:
        File content as bytes, or ``None`` if not found.

    Raises:
        ASARError: If the recorded offset or size points outside the archive.
    """
    entry = _find_file_entry(header, target_name)
    if entry is None:
        return None
    if "files" in entry:
        return None  # It's a directory, not a file

    offset = int(entry.get("offset", 0))
    size = int(entry.get("size", 0))
    data_start = 16 + header_len

    try:
        file_size = asar_path.stat().st_size
    except OSError as exc:
        raise ASARError(
            f"Cannot read file '{target_name}' from ASAR: {asar_path}",
            detail=str(exc),
        ) from exc

    if offset < 0 or size < 0 or data_start + offset + size > file_size:
        raise ASARError(
            f"Invalid entry bounds for '{target_name}' in {asar_path}",
            detail=(f"offset={offset} size={size} data_start={data_start} file_size={file_size}"),
        )

    try:
        with asar_path.open("rb") as f:
            f.seek(data_start + offset)
            return f.read(size)
    except OSError as exc:
        raise ASARError(
            f"Cannot read file '{target_name}' from ASAR: {asar_path}",
            detail=str(exc),
        ) from exc


def read_blitz_version(asar_path: Path) -> Optional[BlitzVersion]:
    """Read the Blitz version from ``package.json`` inside an ASAR archive.

    Returns:
        A :class:`BlitzVersion` if found, otherwise ``None``.

    Raises:
        ASARError: If the ASAR or its ``package.json`` cannot be read.
        VersionError: If the version string is malformed.
    """
    header, header_len = read_asar_header(asar_path)
    raw = _read_file_from_asar(asar_path, header, header_len, "package.json")
    if raw is None:
        return None

    try:
        text = raw.decode("utf-8")
        data = json.loads(text)
        version_string = data.get("version") if isinstance(data, dict) else None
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
        match = re.search(r'"version"\s*:\s*"([^"]+)"', text)
        if not match:
            raise ASARError(
                f"Malformed package.json inside ASAR: {asar_path}",
                detail="No 'version' field found",
            ) from None
        version_string = match.group(1)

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
    supported: Sequence[str],
) -> bool:
    """Check whether a detected Blitz version is in the supported list."""
    if version is None:
        return False
    try:
        supported_parsed = [BlitzVersion.parse(value) for value in supported]
    except VersionError:
        return False
    return version in supported_parsed


__all__ = [
    "BlitzVersion",
    "is_version_supported",
    "read_blitz_version",
]
