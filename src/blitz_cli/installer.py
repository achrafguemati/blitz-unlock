"""Installer download and execution for Blitz.

Handles fetching the Blitz installer from Blitz's update channel, verifying
checksums, and running platform-specific installation.
"""

from __future__ import annotations

import atexit
import re
import shutil
import tempfile
from pathlib import Path
from typing import Optional, Tuple

import requests

from .config import BlitzCLIConfig
from .exceptions import VerificationError, VersionError
from .hashes import VerifiedDownload
from .logging import get_logger
from .platform import (
    BlitzPlatformPaths,
    PlatformInfo,
    kill_blitz_processes,
    run_installer,
)
from .version import BlitzVersion

logger = get_logger()

# Blitz update channel endpoints.
UPDATE_BASE = "https://blitz-main.blitz.gg"
LATEST_YML = {"Windows": "latest.yml", "Darwin": "latest-mac.yml"}

# Pinned SHA-256 checksums for known installer files.
# Format: {filename: sha256hex}
# Populate these from Blitz's official release notes / download page.
INSTALLER_CHECKSUMS: dict = {}


def _fetch_latest_yml(info: PlatformInfo) -> Tuple[str, str]:
    """Fetch the platform update manifest and return ``(name, text)``."""
    yml_name = LATEST_YML.get(info.system)
    if not yml_name:
        raise VerificationError(
            f"No auto-detected installer URL for platform: {info.system}",
            detail=(
                "Download the Blitz installer from https://blitz.gg/download "
                "and run: blitz patch <path-to-installer>"
            ),
        )

    try:
        r = requests.get(f"{UPDATE_BASE}/{yml_name}", timeout=15)
        r.raise_for_status()
    except requests.RequestException as exc:
        raise VerificationError(
            f"Failed to fetch {yml_name} from Blitz update server",
            detail=str(exc),
        ) from exc

    return yml_name, r.text


def _installer_url_from_yml(text: str, info: PlatformInfo, yml_name: str) -> str:
    """Extract the installer URL from a fetched update manifest."""
    if info.system == "Windows":
        m = re.search(r"^path:\s*(\S+\.exe)", text, re.MULTILINE)
    elif info.system == "Darwin":
        m = re.search(r"url:\s*(Blitz[^\s]+\.dmg)", text)
    else:
        raise VerificationError(
            "Linux installer URL cannot be auto-detected",
            detail=(
                "Download from https://blitz.gg/download and run: "
                "blitz patch <path-to-installer>"
            ),
        )

    if not m:
        raise VerificationError(
            f"Could not parse installer filename from {yml_name}",
            detail=f"Server response: {text[:200]}",
        )

    return f"{UPDATE_BASE}/{m.group(1).strip()}"


def get_update_info(info: PlatformInfo) -> Tuple[Optional[BlitzVersion], str]:
    """Return ``(latest_version, installer_url)`` from Blitz's update feed.

    The version is optional so callers can still install when the feed's
    version field cannot be parsed.
    """
    yml_name, text = _fetch_latest_yml(info)
    version: Optional[BlitzVersion] = None
    version_match = re.search(r"^version:\s*(\S+)", text, re.MULTILINE)
    if version_match:
        raw_version = version_match.group(1).strip().strip("'\"")
        try:
            version = BlitzVersion.parse(raw_version)
        except VersionError as exc:
            logger.warning(
                "Could not parse Blitz version %r from %s: %s",
                raw_version,
                yml_name,
                exc,
            )
    return version, _installer_url_from_yml(text, info, yml_name)


def get_installer_url(info: PlatformInfo) -> str:
    """Resolve the Blitz installer URL for the current platform.

    Fetches the platform-specific ``latest.yml`` from Blitz's update server
    and extracts the installer file URL.

    Raises:
        VerificationError: If the URL cannot be determined.
    """
    yml_name, text = _fetch_latest_yml(info)
    return _installer_url_from_yml(text, info, yml_name)


def download_installer(
    url: str,
    config: BlitzCLIConfig,
    expected_sha256: Optional[str] = None,
) -> Path:
    """Download the Blitz installer with SHA-256 verification.

    Args:
        url: Installer download URL.
        config: Application configuration.
        expected_sha256: Optional expected SHA-256 digest. If provided and
            verification fails, the download is aborted.

    Returns:
        Path to the downloaded installer file.

    Raises:
        VerificationError: On download or checksum failure.
    """
    dest_dir = Path(tempfile.mkdtemp(prefix="blitz-installer-"))
    # The installer is only needed for this process. Clean it up on exit so a
    # 140 MB download is not left behind after every upgrade.
    atexit.register(shutil.rmtree, dest_dir, True)
    dest = dest_dir / Path(url).name
    logger.info("Downloading Blitz installer from %s", url)

    try:
        with VerifiedDownload(url, dest, expected_sha256=expected_sha256):
            pass  # VerifiedDownload moves the file to dest on exit
    except VerificationError:
        raise

    size_mb = dest.stat().st_size / 1_048_576
    logger.info("Installer downloaded: %s (%.0f MB)", dest.name, size_mb)
    return dest


def install_blitz(
    installer: Path,
    info: PlatformInfo,
    config: BlitzCLIConfig,
) -> None:
    """Install Blitz from a local installer file.

    Kills running Blitz processes first, then executes the platform installer.

    Args:
        installer: Path to the installer file.
        info: Detected platform info.
        config: Application configuration.

    Raises:
        VerificationError: If the installer does not exist.
    """
    if not installer.exists():
        raise VerificationError(
            f"Installer not found: {installer}",
            detail="Provide a valid path to a Blitz installer",
        )

    kill_blitz_processes(info)

    if config.dry_run:
        logger.info("[dry-run] Would install Blitz from %s", installer)
        return

    logger.info("Installing Blitz from %s ...", installer.name)
    run_installer(installer, info)
    logger.info("Blitz installed successfully")


def wait_for_asar(paths: BlitzPlatformPaths, timeout: int = 120, interval: float = 2.0) -> None:
    """Wait for app.asar to appear after installation.

    Raises:
        VerificationError: If app.asar does not appear within the timeout.
    """
    import time

    elapsed = 0.0
    while elapsed < timeout:
        if paths.asar.exists():
            return
        time.sleep(interval)
        elapsed += interval
    raise VerificationError(
        f"app.asar not found at {paths.asar} after installation",
        detail=f"Timed out after {timeout}s",
    )
