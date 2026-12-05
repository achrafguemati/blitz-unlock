"""Backup and rollback for Blitz installation files.

Snapshots are staged in a temporary directory, checksum-verified, and renamed
into place so an interrupted backup never becomes the "latest" restore point.
Restores are likewise written to a sibling temporary file and atomically
replaced.  Manifest paths are validated to keep rollback inside the Blitz
installation directory.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from .exceptions import BackupError
from .hashes import sha256_file
from .logging import get_logger

logger = get_logger()


@dataclass
class BackupEntry:
    """Record of a single backed-up file."""

    path: str  # relative to backup root
    sha256: str
    size: int


@dataclass
class BackupManifest:
    """Manifest describing a backup snapshot."""

    version: int = 1
    blitz_version: Optional[str] = None
    platform: Optional[str] = None
    entries: Dict[str, BackupEntry] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "blitz_version": self.blitz_version,
            "platform": self.platform,
            "entries": {
                name: {"path": entry.path, "sha256": entry.sha256, "size": entry.size}
                for name, entry in self.entries.items()
            },
        }

    @classmethod
    def from_dict(cls, data: dict) -> "BackupManifest":
        raw_entries = data.get("entries", {})
        if not isinstance(raw_entries, dict):
            raise BackupError(
                "Invalid backup manifest",
                detail="'entries' must be a mapping of paths to checksums",
            )
        entries: Dict[str, BackupEntry] = {}
        for name, entry in raw_entries.items():
            if not isinstance(entry, dict):
                raise BackupError(
                    f"Invalid backup manifest entry: {name!r}",
                    detail="Each entry must be a mapping",
                )
            try:
                rel = _validate_relative_path(str(entry["path"]))
                digest = str(entry["sha256"])
                size = int(str(entry["size"]))
            except (KeyError, TypeError, ValueError) as exc:
                raise BackupError(
                    f"Invalid backup manifest entry: {name!r}",
                    detail=str(exc),
                ) from exc
            if not digest:
                raise BackupError(
                    f"Invalid backup manifest entry: {name!r}",
                    detail="Missing SHA-256 digest",
                )
            entries[str(name)] = BackupEntry(path=rel, sha256=digest, size=size)
        return cls(
            version=int(str(data.get("version", 1))),
            blitz_version=data.get("blitz_version"),
            platform=data.get("platform"),
            entries=entries,
        )


def _validate_relative_path(value: str) -> str:
    path = Path(value)
    drive_prefix = len(path.parts) > 0 and len(path.parts[0]) >= 2 and path.parts[0][1] == ":"
    if (
        not value
        or path.is_absolute()
        or drive_prefix
        or value.startswith(("/", "\\"))
        or any(part in {"..", ""} for part in path.parts)
    ):
        raise BackupError(
            f"Unsafe path in backup manifest: {value!r}",
            detail="Backup paths must stay inside the target directory",
        )
    return value


def _validate_snapshot_name(value: str) -> str:
    if not value or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", value):
        raise BackupError(
            f"Invalid backup snapshot name: {value!r}",
            detail="Use letters, digits, dots, dashes, or underscores (for example 'latest')",
        )
    return value


def _remove_path(path: Path) -> None:
    try:
        if path.is_dir():
            shutil.rmtree(path)
        elif path.exists():
            path.unlink()
    except OSError as exc:  # pragma: no cover - best effort cleanup
        logger.debug("Could not remove %s: %s", path, exc)


class BackupManager:
    """Manages backup snapshots and rollback for Blitz installation files."""

    def __init__(self, backup_dir: Path) -> None:
        self.backup_dir = Path(backup_dir)
        self.manifest_path = self.backup_dir / "manifest.json"

    def _ensure_dir(self) -> None:
        try:
            self.backup_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise BackupError(
                f"Could not create backup directory: {self.backup_dir}",
                detail=str(exc),
            ) from exc

    def create_snapshot(
        self,
        files: List[Path],
        blitz_version: Optional[str] = None,
        platform: Optional[str] = None,
        snapshot_name: str = "latest",
        base_dir: Optional[Path] = None,
    ) -> BackupManifest:
        """Create a checksummed backup snapshot of the given files.

        Files are copied into a staging directory and only promoted to
        ``backup_dir/<snapshot_name>`` after every copy and manifest write
        succeeds.

        Raises:
            BackupError: If the snapshot cannot be created.
        """
        snapshot_name = _validate_snapshot_name(snapshot_name)
        self._ensure_dir()
        snapshot_dir = self.backup_dir / snapshot_name
        staging_dir = self.backup_dir / f".{snapshot_name}.tmp-{os.getpid()}"
        old_dir = self.backup_dir / f".{snapshot_name}.old-{os.getpid()}"
        _remove_path(staging_dir)
        _remove_path(old_dir)
        staging_dir.mkdir(parents=True, exist_ok=True)

        manifest = BackupManifest(
            blitz_version=blitz_version,
            platform=platform,
        )

        try:
            for src in files:
                if not src.exists():
                    logger.warning("Backup skipped — file does not exist: %s", src)
                    continue
                if base_dir is not None:
                    try:
                        rel = str(src.relative_to(base_dir))
                    except ValueError as exc:
                        raise BackupError(
                            f"Backup file is outside {base_dir}: {src}",
                            detail=(
                                "Refusing to back up a file that rollback could not "
                                "restore safely"
                            ),
                        ) from exc
                else:
                    rel = src.name
                rel = _validate_relative_path(rel)
                dest = staging_dir / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                try:
                    shutil.copy2(src, dest)
                except OSError as exc:
                    raise BackupError(
                        f"Failed to back up {src}",
                        detail=str(exc),
                    ) from exc
                manifest.entries[rel] = BackupEntry(
                    path=rel,
                    sha256=sha256_file(dest),
                    size=dest.stat().st_size,
                )

            self._write_manifest(manifest, staging_dir)
            if snapshot_dir.exists():
                os.replace(snapshot_dir, old_dir)
            os.replace(staging_dir, snapshot_dir)
            _remove_path(old_dir)
        except Exception as exc:
            _remove_path(staging_dir)
            if old_dir.exists() and not snapshot_dir.exists():
                try:
                    os.replace(old_dir, snapshot_dir)
                except OSError:  # pragma: no cover - best effort recovery
                    pass
            if isinstance(exc, BackupError):
                raise
            raise BackupError(
                f"Failed to create backup snapshot '{snapshot_name}'",
                detail=str(exc),
            ) from exc

        logger.info(
            "Created backup snapshot '%s' with %d files",
            snapshot_name,
            len(manifest.entries),
        )
        return manifest

    def _write_manifest(self, manifest: BackupManifest, snapshot_dir: Path) -> None:
        manifest_path = snapshot_dir / "manifest.json"
        try:
            with manifest_path.open("w", encoding="utf-8") as f:
                json.dump(manifest.to_dict(), f, indent=2)
        except OSError as exc:
            raise BackupError(
                f"Failed to write backup manifest to {manifest_path}",
                detail=str(exc),
            ) from exc

    def load_manifest(self, snapshot_name: str = "latest") -> BackupManifest:
        """Load and validate a backup manifest from disk."""
        snapshot_name = _validate_snapshot_name(snapshot_name)
        manifest_path = self.backup_dir / snapshot_name / "manifest.json"
        if not manifest_path.exists() and snapshot_name == "latest":
            # Older releases also wrote a flat manifest. Read it only as a
            # compatibility fallback for the default snapshot.
            manifest_path = self.backup_dir / "manifest.latest.json"
        if not manifest_path.exists():
            raise BackupError(
                f"No backup manifest found in {self.backup_dir}",
                detail="Create a snapshot before attempting rollback",
            )
        try:
            with manifest_path.open("r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError) as exc:
            raise BackupError(
                f"Failed to read backup manifest: {manifest_path}",
                detail=str(exc),
            ) from exc
        if not isinstance(data, dict):
            raise BackupError(f"Invalid backup manifest: {manifest_path}")
        return BackupManifest.from_dict(data)

    def verify_snapshot(self, snapshot_name: str = "latest") -> List[str]:
        """Return relative paths whose backup copy is missing or has changed."""
        manifest = self.load_manifest(snapshot_name)
        snapshot_dir = self.backup_dir / _validate_snapshot_name(snapshot_name)
        changed: List[str] = []

        for rel, entry in manifest.entries.items():
            backup_path = snapshot_dir / rel
            if not backup_path.exists():
                changed.append(rel)
                continue
            try:
                if backup_path.stat().st_size != entry.size:
                    changed.append(rel)
                    continue
                if sha256_file(backup_path) != entry.sha256:
                    changed.append(rel)
            except OSError:
                changed.append(rel)
        return changed

    def _atomic_restore(self, source: Path, destination: Path) -> None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        temp = destination.with_name(destination.name + ".blitz-restore")
        _remove_path(temp)
        try:
            shutil.copy2(source, temp)
            os.replace(temp, destination)
        except OSError as exc:
            _remove_path(temp)
            raise BackupError(
                f"Failed to restore {destination}",
                detail=str(exc),
            ) from exc

    def rollback(
        self,
        snapshot_name: str = "latest",
        target_dir: Optional[Path] = None,
        verify_first: bool = True,
    ) -> None:
        """Restore files from a backup snapshot into ``target_dir``.

        ``target_dir`` is required: the CLI must never write manifest entries
        relative to the current working directory.

        Raises:
            BackupError: If verification fails or a restore cannot be written.
        """
        if target_dir is None:
            raise BackupError(
                "Rollback target directory is required",
                detail="This safety check prevents writing files into the current directory",
            )

        snapshot_name = _validate_snapshot_name(snapshot_name)
        target_dir = Path(target_dir)
        if verify_first:
            changed = self.verify_snapshot(snapshot_name)
            if changed:
                raise BackupError(
                    "Backup snapshot integrity check failed",
                    detail=f"Changed or missing files: {', '.join(changed)}",
                )

        manifest = self.load_manifest(snapshot_name)
        snapshot_dir = self.backup_dir / snapshot_name
        if not snapshot_dir.is_dir():
            raise BackupError(
                f"Backup snapshot directory is missing: {snapshot_dir}",
                detail="The manifest exists but its files were not found",
            )

        for rel, _entry in manifest.entries.items():
            backup_path = snapshot_dir / rel
            if not backup_path.exists():
                raise BackupError(
                    f"Backup file missing during rollback: {rel}",
                    detail=f"Snapshot: {snapshot_name}",
                )
            self._atomic_restore(backup_path, target_dir / rel)

        logger.info("Rollback complete from snapshot '%s'", snapshot_name)

    def list_snapshots(self) -> List[str]:
        """List available snapshot directory names."""
        if not self.backup_dir.exists():
            return []
        snapshots: List[str] = []
        for path in sorted(self.backup_dir.iterdir()):
            if not path.is_dir() or path.name.startswith("."):
                continue
            if (path / "manifest.json").exists():
                snapshots.append(path.name)
        return snapshots


__all__ = ["BackupEntry", "BackupManager", "BackupManifest"]
