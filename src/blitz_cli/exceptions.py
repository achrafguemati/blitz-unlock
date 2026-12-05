"""Custom exceptions for blitz-unlock.

Every error raised by blitz-unlock should be a subclass of BlitzCLIError so
callers can catch all project-specific errors with a single ``except``.
"""

from __future__ import annotations

from typing import Optional


class BlitzCLIError(Exception):
    """Base exception for all blitz-cli errors."""

    def __init__(self, message: str, detail: Optional[str] = None) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail

    def __str__(self) -> str:
        if self.detail:
            return f"{self.message} ({self.detail})"
        return self.message


class PlatformError(BlitzCLIError):
    """Raised when the current platform is not supported."""


class NotInstalledError(BlitzCLIError):
    """Raised when Blitz is not installed at the expected location."""


class PatchError(BlitzCLIError):
    """Raised when a patch cannot be applied."""


class ASARError(BlitzCLIError):
    """Raised when ASAR archive operations fail."""


class VerificationError(BlitzCLIError):
    """Raised when checksum or signature verification fails."""


class BackupError(BlitzCLIError):
    """Raised when backup or rollback operations fail."""


class DependencyError(BlitzCLIError):
    """Raised when a required external dependency is missing."""


class VersionError(BlitzCLIError):
    """Raised when a Blitz version is unsupported or cannot be detected."""


class ConfigurationError(BlitzCLIError):
    """Raised when configuration is invalid or missing."""
