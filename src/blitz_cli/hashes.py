"""SHA-256 verification utilities for downloads and files.

Provides download verification against pinned checksums and atomic
download-to-temp-then-verify semantics.
"""

from __future__ import annotations

import hashlib
import tempfile
from pathlib import Path
from typing import Optional, Union

from .exceptions import VerificationError
from .logging import get_logger

logger = get_logger()


def sha256_file(path: Union[str, Path], chunk_size: int = 65536) -> str:
    """Compute the SHA-256 digest of a file.

    Args:
        path: Path to the file.
        chunk_size: Read chunk size in bytes.

    Returns:
        Hex-encoded SHA-256 digest.
    """
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(chunk_size), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    """Compute the SHA-256 digest of a byte string."""
    return hashlib.sha256(data).hexdigest()


def verify_sha256(path: Union[str, Path], expected: str) -> bool:
    """Verify that a file's SHA-256 matches the expected digest.

    Returns:
        True if the digest matches, False otherwise.

    Raises:
        VerificationError: If the file cannot be read.
    """
    try:
        actual = sha256_file(path)
    except OSError as exc:
        raise VerificationError(
            f"Cannot read file for verification: {path}",
            detail=str(exc),
        ) from exc
    if actual.lower() != expected.lower():
        logger.warning(
            "SHA-256 mismatch for %s: expected %s, got %s",
            path,
            expected,
            actual,
        )
        return False
    return True


class VerifiedDownload:
    """Context manager that downloads to a temp file and verifies SHA-256.

    On success, the temp file is renamed to the final destination. On failure,
    the temp file is cleaned up and no partial file is left at the destination.
    """

    def __init__(
        self,
        url: str,
        destination: Path,
        expected_sha256: Optional[str] = None,
        timeout: int = 120,
    ) -> None:
        self.url = url
        self.destination = Path(destination)
        self.expected_sha256 = expected_sha256
        self.timeout = timeout
        self._temp_path: Optional[Path] = None
        self._tmp_dir: Optional[tempfile.TemporaryDirectory] = None

    def __enter__(self) -> "VerifiedDownload":
        import requests  # imported here to keep it optional at import time

        self._tmp_dir = tempfile.TemporaryDirectory(prefix="blitz-dl-")
        self._temp_path = Path(self._tmp_dir.name) / "download"

        try:
            with requests.get(self.url, stream=True, timeout=self.timeout) as r:
                r.raise_for_status()
                with self._temp_path.open("wb") as f:
                    for chunk in r.iter_content(chunk_size=65536):
                        if chunk:
                            f.write(chunk)
        except Exception as exc:
            self._cleanup()
            raise VerificationError(
                f"Download failed: {self.url}",
                detail=str(exc),
            ) from exc

        if self.expected_sha256 is not None:
            if not verify_sha256(self._temp_path, self.expected_sha256):
                self._cleanup()
                raise VerificationError(
                    f"SHA-256 verification failed for {self.url}",
                    detail=f"Expected {self.expected_sha256}",
                )

        return self

    def __exit__(
        self,
        exc_type: Optional[type[BaseException]],
        exc_val: Optional[BaseException],
        exc_tb: Optional[object],
    ) -> None:
        if exc_type is not None:
            self._cleanup()
            return

        # Move the verified temp file to the destination atomically.
        assert self._temp_path is not None
        self.destination.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._temp_path.replace(self.destination)
        except OSError as exc:
            self._cleanup()
            raise VerificationError(
                f"Failed to move downloaded file to {self.destination}",
                detail=str(exc),
            ) from exc
        self._cleanup()

    def _cleanup(self) -> None:
        if self._temp_path and self._temp_path.exists():
            try:
                self._temp_path.unlink()
            except OSError:
                pass
        if self._tmp_dir is not None:
            try:
                self._tmp_dir.cleanup()
            except Exception:
                pass
