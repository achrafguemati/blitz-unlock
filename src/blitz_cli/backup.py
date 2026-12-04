"""Backup and rollback for Blitz installation files.

Creates a manifest-backed snapshot of files before patching, enabling atomic
rollback to a known-good state.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from .exceptions import BackupError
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
                name: {
                    "path": e.path,
                    "sha256": e.sha256,
                    "size": e.size,
                }
                for name, e in self.entries.items()
            },
        }

    @classmethod
    def from_dict(cls, data: dict) -> "BackupManifest":
        entries = {
            name: BackupEntry(
                path=e["path"],
                sha256=e["sha256"],
                size=e["size"],
            )
            for name, e in data.get("entries", {}).items()
        }
        return cls(
            version=data.get("version", 1),
            blitz_version=data.get("blitz_version"),
            platform=data.get("platform"),
            entries=entries,
        )


class BackupManager:
    """Manages backup snapshots and rollback for Blitz installation files."""

    def __init__(self, backup_dir: Path) -> None:
        self.backup_dir = backup_dir
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        self.manifest_path = backup_dir / "manifest.json"

    def _sha256(self, path: Path) -> str:
        h = hashlib.sha256()
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()

    def create_snapshot(
        self,
        files: List[Path],
        blitz_version: Optional[str] = None,
        platform: Optional[str] = None,
        snapshot_name: str = "latest",
        base_dir: Optional[Path] = None,
    ) -> BackupManifest:
        """Create a backup snapshot of the given files.

        Files are copied into ``backup_dir/<snapshot_name>/`` and a manifest
        with SHA-256 checksums is written. Paths in the manifest are stored
        relative to ``base_dir`` (or just the file name if no base is given)
        so that snapshots are portable across machines.

        Args:
            files: Files to back up.
            blitz_version: Detected Blitz version.
            platform: Platform string.
            snapshot_name: Name of the snapshot directory.
            base_dir: Base directory for computing relative paths.

        Returns:
            The created :class:`BackupManifest`.
        """
        snapshot_dir = self.backup_dir / snapshot_name
        if snapshot_dir.exists():
            shutil.rmtree(snapshot_dir, ignore_errors=True)
        snapshot_dir.mkdir(parents=True, exist_ok=True)

        manifest = BackupManifest(
            blitz_version=blitz_version,
            platform=platform,
        )

        for src in files:
            if not src.exists():
                logger.warning("Backup skipped — file does not exist: %s", src)
                continue
            if base_dir is not None:
                try:
                    rel = str(src.relative_to(base_dir))
                except ValueError:
                    rel = src.name
            else:
                rel = src.name
            dest = snapshot_dir / rel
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
                sha256=self._sha256(src),
                size=src.stat().st_size,
            )

        self._write_manifest(manifest, snapshot_name)
        logger.info(
            "Created backup snapshot '%s' with %d files",
            snapshot_name,
            len(manifest.entries),
        )
        return manifest

    def _write_manifest(self, manifest: BackupManifest, snapshot_name: str) -> None:
        snapshot_dir = self.backup_dir / snapshot_name
        manifest_path = snapshot_dir / "manifest.json"
        try:
            with manifest_path.open("w", encoding="utf-8") as f:
                json.dump(manifest.to_dict(), f, indent=2)
        except OSError as exc:
            raise BackupError(
                f"Failed to write backup manifest to {manifest_path}",
                detail=str(exc),
            ) from exc

        # Also write a "latest" symlink/copy for convenience.
        latest_manifest = self.backup_dir / "manifest.latest.json"
        try:
            with latest_manifest.open("w", encoding="utf-8") as f:
                json.dump(manifest.to_dict(), f, indent=2)
        except OSError as exc:
            raise BackupError(
                f"Failed to write latest manifest to {latest_manifest}",
                detail=str(exc),
            ) from exc

    def load_manifest(self, snapshot_name: str = "latest") -> BackupManifest:
        """Load a backup manifest from disk."""
        manifest_path = self.backup_dir / snapshot_name / "manifest.json"
        if not manifest_path.exists():
            # Fall back to the flat latest manifest.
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
        return BackupManifest.from_dict(data)

    def verify_snapshot(self, snapshot_name: str = "latest") -> List[str]:
        """Verify that all backed-up files still match their recorded checksums.

        Returns a list of relative paths that have changed or are missing.
        """
        manifest = self.load_manifest(snapshot_name)
        snapshot_dir = self.backup_dir / snapshot_name
        changed: List[str] = []

        for rel, _entry in manifest.entries.items():
            backup_path = snapshot_dir / rel
            if not backup_path.exists():
                changed.append(rel)
                continue
            actual = self._sha256(backup_path)
            if actual != _entry.sha256:
                changed.append(rel)

        return changed

    def rollback(
        self,
        snapshot_name: str = "latest",
        target_dir: Optional[Path] = None,
        verify_first: bool = True,
    ) -> None:
        """Roll back files from a backup snapshot.

        If ``target_dir`` is given, files are restored relative to that
        directory. Otherwise the paths in the manifest are used as-is (they
        are absolute paths recorded at backup time).

        Args:
            snapshot_name: Which snapshot to roll back from.
            target_dir: Base directory for restored files.
            verify_first: Verify snapshot integrity before restoring.

        Raises:
            BackupError: If verification fails or restore fails.
        """
        if verify_first:
            changed = self.verify_snapshot(snapshot_name)
            if changed:
                raise BackupError(
                    "Backup snapshot integrity check failed",
                    detail=f"Changed or missing files: {', '.join(changed)}",
                )

        manifest = self.load_manifest(snapshot_name)
        snapshot_dir = self.backup_dir / snapshot_name

        for rel, _entry in manifest.entries.items():
            backup_path = snapshot_dir / rel
            if not backup_path.exists():
                raise BackupError(
                    f"Backup file missing during rollback: {rel}",
                    detail=f"Snapshot: {snapshot_name}",
                )

            if target_dir is not None:
                dest = target_dir / rel
            else:
                dest = Path(rel)

            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copy2(backup_path, dest)
            except OSError as exc:
                raise BackupError(
                    f"Failed to restore {rel} to {dest}",
                    detail=str(exc),
                ) from exc

        logger.info("Rollback complete from snapshot '%s'", snapshot_name)

    def list_snapshots(self) -> List[str]:
        """List available snapshot directory names."""
        if not self.backup_dir.exists():
            return []
        return sorted(
            d.name
            for d in self.backup_dir.iterdir()
            if d.is_dir() and (d / "manifest.json").exists()
        )
