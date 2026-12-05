"""Hashing and verified download utilities.

Downloads are streamed to a temporary file, optionally checked against an
expected size and SHA-256/SHA-512 digest, and only then moved into place.  The
same helpers are used for Blitz installers, release assets, and local file
integrity checks.
"""

from __future__ import annotations

import base64
import hashlib
import shutil
import tempfile
from pathlib import Path
from typing import Optional, Union

from .exceptions import VerificationError
from .logging import get_logger

logger = get_logger()

_DEFAULT_CHUNK_SIZE = 64 * 1024
_DEFAULT_MAX_DOWNLOAD = 1024 * 1024 * 1024  # 1 GiB


def digest_file(
    path: Union[str, Path],
    algorithm: str = "sha256",
    chunk_size: int = _DEFAULT_CHUNK_SIZE,
) -> bytes:
    """Return the raw digest of a file."""
    try:
        hasher = hashlib.new(algorithm)
    except ValueError as exc:  # pragma: no cover - programmer error
        raise VerificationError(f"Unsupported hash algorithm: {algorithm}") from exc
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(chunk_size), b""):
            hasher.update(chunk)
    return hasher.digest()


def sha256_file(path: Union[str, Path], chunk_size: int = _DEFAULT_CHUNK_SIZE) -> str:
    """Compute the lowercase hex SHA-256 digest of a file."""
    return digest_file(path, "sha256", chunk_size).hex()


def sha256_bytes(data: bytes) -> str:
    """Compute the lowercase hex SHA-256 digest of a byte string."""
    return hashlib.sha256(data).hexdigest()


def sha512_b64_file(path: Union[str, Path], chunk_size: int = _DEFAULT_CHUNK_SIZE) -> str:
    """Compute the base64 SHA-512 digest used by electron-builder feeds."""
    return base64.b64encode(digest_file(path, "sha512", chunk_size)).decode("ascii")


def verify_sha256(path: Union[str, Path], expected: str) -> bool:
    """Verify that a file's SHA-256 matches the expected hex digest."""
    try:
        actual = sha256_file(path)
    except OSError as exc:
        raise VerificationError(
            f"Cannot read file for verification: {path}",
            detail=str(exc),
        ) from exc
    if actual.lower() != expected.strip().lower():
        logger.warning(
            "SHA-256 mismatch for %s: expected %s, got %s",
            path,
            expected,
            actual,
        )
        return False
    return True


def verify_sha512_b64(path: Union[str, Path], expected: str) -> bool:
    """Verify a base64-encoded SHA-512 digest."""
    try:
        actual = sha512_b64_file(path)
    except OSError as exc:
        raise VerificationError(
            f"Cannot read file for verification: {path}",
            detail=str(exc),
        ) from exc
    if actual != expected.strip():
        logger.warning(
            "SHA-512 mismatch for %s: expected %s, got %s",
            path,
            expected,
            actual,
        )
        return False
    return True


class VerifiedDownload:
    """Context manager that downloads to a temp file and verifies it.

    On success, the temp file is moved to the final destination. On failure,
    no partial file is left at the destination.  ``expected_size`` is checked
    when provided, before hashing, so a truncated download fails quickly.
    """

    def __init__(
        self,
        url: str,
        destination: Path,
        expected_sha256: Optional[str] = None,
        expected_sha512_b64: Optional[str] = None,
        expected_size: Optional[int] = None,
        timeout: tuple[float, float] = (15, 120),
        max_bytes: int = _DEFAULT_MAX_DOWNLOAD,
    ) -> None:
        self.url = url
        self.destination = Path(destination)
        self.expected_sha256 = expected_sha256
        self.expected_sha512_b64 = expected_sha512_b64
        self.expected_size = expected_size
        self.timeout = timeout
        self.max_bytes = max_bytes
        self._temp_path: Optional[Path] = None
        self._tmp_dir: Optional[tempfile.TemporaryDirectory] = None
        self._byte_count = 0

    def __enter__(self) -> "VerifiedDownload":
        import requests  # imported here to keep it optional at import time

        self._byte_count = 0
        self._tmp_dir = tempfile.TemporaryDirectory(prefix="blitz-dl-")
        self._temp_path = Path(self._tmp_dir.name) / "download"

        try:
            with requests.get(self.url, stream=True, timeout=self.timeout) as response:
                response.raise_for_status()
                content_length = response.headers.get("Content-Length")
                if content_length is not None:
                    try:
                        declared_size = int(content_length)
                    except (TypeError, ValueError):
                        declared_size = None
                    if declared_size is not None:
                        if declared_size > self.max_bytes:
                            raise VerificationError(
                                f"Download is larger than the safety limit: {self.url}",
                                detail=f"{declared_size} bytes > {self.max_bytes} bytes",
                            )
                        if self.expected_size is not None and declared_size != self.expected_size:
                            raise VerificationError(
                                f"Download size does not match the update manifest: {self.url}",
                                detail=(
                                    f"Expected {self.expected_size}, "
                                    f"server reports {declared_size}"
                                ),
                            )

                with self._temp_path.open("wb") as f:
                    for chunk in response.iter_content(chunk_size=_DEFAULT_CHUNK_SIZE):
                        if not chunk:
                            continue
                        self._byte_count += len(chunk)
                        if self._byte_count > self.max_bytes:
                            raise VerificationError(
                                f"Download exceeded the safety limit: {self.url}",
                                detail=f"More than {self.max_bytes} bytes",
                            )
                        f.write(chunk)
        except Exception as exc:
            self._cleanup()
            if isinstance(exc, VerificationError):
                raise
            raise VerificationError(
                f"Download failed: {self.url}",
                detail=str(exc),
            ) from exc

        if self.expected_size is not None and self._byte_count != self.expected_size:
            self._cleanup()
            raise VerificationError(
                f"Downloaded size does not match the update manifest: {self.url}",
                detail=f"Expected {self.expected_size}, got {self._byte_count}",
            )

        if self.expected_sha256 is not None:
            if not verify_sha256(self._temp_path, self.expected_sha256):
                self._cleanup()
                raise VerificationError(
                    f"SHA-256 verification failed for {self.url}",
                    detail=f"Expected {self.expected_sha256}",
                )

        if self.expected_sha512_b64 is not None:
            if not verify_sha512_b64(self._temp_path, self.expected_sha512_b64):
                self._cleanup()
                raise VerificationError(
                    f"SHA-512 verification failed for {self.url}",
                    detail="The downloaded file does not match Blitz's signed update feed",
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

        assert self._temp_path is not None
        self.destination.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._temp_path.replace(self.destination)
        except OSError:
            # The temp directory may be on a different volume. Fall back to a
            # copy-and-delete so a verified download still succeeds.
            try:
                shutil.move(str(self._temp_path), str(self.destination))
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


__all__ = [
    "VerifiedDownload",
    "digest_file",
    "sha256_bytes",
    "sha256_file",
    "sha512_b64_file",
    "verify_sha256",
    "verify_sha512_b64",
]
