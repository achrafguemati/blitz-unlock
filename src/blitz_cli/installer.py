"""Installer discovery, verification, and execution for Blitz.

Blitz's electron-updater feed publishes the installer filename, size, and
SHA-512 digest.  Those values are parsed from YAML and enforced before an
installer is executed, so a corrupted download or a changed feed cannot silently
run an unexpected binary.
"""

from __future__ import annotations

import atexit
import base64
import binascii
import re
import shutil
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple
from urllib.parse import unquote, urljoin, urlparse

import requests
import yaml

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
UPDATE_HOST = "blitz-main.blitz.gg"
_MAX_MANIFEST_BYTES = 1024 * 1024
_USER_AGENT = "blitz-unlock/2.4 (+https://github.com/achrafguemati/blitz-unlock)"


@dataclass(frozen=True)
class UpdateInfo:
    """Verified metadata for the latest Blitz build on this platform."""

    version: Optional[BlitzVersion]
    url: str
    sha512: Optional[str]
    size: Optional[int]
    filename: str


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

    url = f"{UPDATE_BASE}/{yml_name}"
    try:
        with requests.get(
            url,
            timeout=(10, 20),
            headers={"User-Agent": _USER_AGENT, "Accept": "text/yaml, text/plain"},
            stream=True,
        ) as response:
            response.raise_for_status()
            chunks: list[bytes] = []
            total = 0
            for chunk in response.iter_content(chunk_size=64 * 1024):
                if not chunk:
                    continue
                total += len(chunk)
                if total > _MAX_MANIFEST_BYTES:
                    raise VerificationError(
                        f"Blitz update manifest is unexpectedly large: {yml_name}",
                        detail=f"More than {_MAX_MANIFEST_BYTES} bytes",
                    )
                chunks.append(chunk)
    except VerificationError:
        raise
    except requests.RequestException as exc:
        raise VerificationError(
            f"Failed to fetch {yml_name} from Blitz update server",
            detail=str(exc),
        ) from exc

    try:
        return yml_name, b"".join(chunks).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise VerificationError(
            f"Blitz update manifest is not valid UTF-8: {yml_name}",
            detail=str(exc),
        ) from exc


def _coerce_size(value: object) -> Optional[int]:
    if value is None:
        return None
    try:
        size = int(str(value))
    except (TypeError, ValueError):
        return None
    return size if size > 0 else None


def _validate_sha512(value: object) -> Optional[str]:
    if not isinstance(value, str) or not value.strip():
        return None
    digest = value.strip()
    try:
        raw = base64.b64decode(digest, validate=True)
    except (binascii.Error, ValueError):
        logger.warning("Ignoring malformed SHA-512 value in Blitz update feed")
        return None
    if len(raw) != 64:
        logger.warning("Ignoring SHA-512 value with an unexpected length in Blitz update feed")
        return None
    return digest


def _resolve_installer_url(raw_url: str) -> str:
    """Resolve a manifest URL and reject any host outside Blitz's feed."""
    candidate = raw_url.strip()
    if not candidate:
        raise VerificationError("Blitz update manifest contains an empty installer URL")
    resolved = urljoin(f"{UPDATE_BASE}/", candidate)
    parsed = urlparse(resolved)
    if parsed.scheme != "https" or parsed.netloc != UPDATE_HOST:
        raise VerificationError(
            "Blitz update manifest points to an untrusted download host",
            detail=f"{resolved} (expected https://{UPDATE_HOST}/...)",
        )
    if not parsed.path or parsed.path.endswith("/"):
        raise VerificationError(
            "Blitz update manifest contains an invalid installer URL",
            detail=resolved,
        )
    return resolved


def _pick_file_entry(data: dict, info: PlatformInfo) -> dict:
    files = data.get("files")
    if isinstance(files, list):
        candidates = [entry for entry in files if isinstance(entry, dict) and entry.get("url")]
        if info.system == "Windows":
            for entry in candidates:
                if str(entry["url"]).lower().endswith(".exe"):
                    return entry
        elif info.system == "Darwin":
            for entry in candidates:
                if str(entry["url"]).lower().endswith(".dmg"):
                    return entry
        if candidates:
            return candidates[0]
    return {}


def _update_info_from_yml(text: str, info: PlatformInfo, yml_name: str) -> UpdateInfo:
    """Parse an electron-updater manifest into verified update metadata."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise VerificationError(
            f"Could not parse {yml_name} from Blitz update server",
            detail=str(exc),
        ) from exc
    if not isinstance(data, dict):
        raise VerificationError(
            f"Could not parse {yml_name} from Blitz update server",
            detail="Manifest root is not a mapping",
        )

    version: Optional[BlitzVersion] = None
    raw_version = data.get("version")
    if raw_version is not None:
        try:
            version = BlitzVersion.parse(str(raw_version))
        except VersionError as exc:
            logger.warning(
                "Could not parse Blitz version %r from %s: %s",
                raw_version,
                yml_name,
                exc,
            )

    entry = _pick_file_entry(data, info)
    raw_url = entry.get("url") or data.get("path")
    if not isinstance(raw_url, str) or not raw_url.strip():
        suffix = {"Windows": ".exe", "Darwin": ".dmg"}.get(info.system, "")
        match = re.search(rf"url:\s*(\S+{re.escape(suffix)})", text)
        if not match:
            raise VerificationError(
                f"Could not parse installer filename from {yml_name}",
                detail=f"Server response: {text[:200]}",
            )
        raw_url = match.group(1)

    url = _resolve_installer_url(raw_url)
    filename = Path(unquote(urlparse(url).path)).name
    sha512 = _validate_sha512(entry.get("sha512") or data.get("sha512"))
    size = _coerce_size(entry.get("size") or data.get("size"))

    if version is None:
        logger.warning("Blitz update feed did not publish a parseable version")
    if sha512 is None:
        logger.warning("Blitz update feed did not publish a usable SHA-512 digest")

    return UpdateInfo(
        version=version,
        url=url,
        sha512=sha512,
        size=size,
        filename=filename,
    )


def get_update_info(info: PlatformInfo) -> UpdateInfo:
    """Return the latest Blitz build metadata from Blitz's update feed."""
    yml_name, text = _fetch_latest_yml(info)
    return _update_info_from_yml(text, info, yml_name)


def download_installer(info: UpdateInfo, config: BlitzCLIConfig) -> Path:
    """Download a Blitz installer and verify its size and SHA-512 digest.

    Raises:
        VerificationError: On download, size, checksum, or configuration
            failure.  Verification is mandatory unless ``verify_downloads`` is
            explicitly disabled.
    """
    if config.verify_downloads and info.sha512 is None:
        raise VerificationError(
            "Blitz's update feed did not publish a SHA-512 digest for this installer",
            detail=(
                "Refusing to run an unverified installer. Set verify_downloads: false "
                "only if you accept that risk."
            ),
        )

    filename = Path(info.filename)
    if filename.name != info.filename or filename.name in {"", ".", ".."}:
        raise VerificationError(
            "Blitz update feed contains an unsafe installer filename",
            detail=info.filename,
        )

    dest_dir = Path(tempfile.mkdtemp(prefix="blitz-installer-"))
    # The installer is only needed for this process. Clean it up on exit so a
    # 140 MB download is not left behind after every upgrade.
    atexit.register(shutil.rmtree, dest_dir, True)
    dest = dest_dir / filename.name
    logger.info("Downloading Blitz installer from %s", info.url)

    with VerifiedDownload(
        info.url,
        dest,
        expected_sha512_b64=info.sha512 if config.verify_downloads else None,
        expected_size=info.size if config.verify_downloads else None,
        timeout=(15, 300),
        max_bytes=1024 * 1024 * 1024,
    ):
        pass  # VerifiedDownload moves the file to dest on exit

    size_mb = dest.stat().st_size / 1_048_576
    logger.info("Installer downloaded and verified: %s (%.0f MB)", dest.name, size_mb)
    return dest


def install_blitz(
    installer: Path,
    info: PlatformInfo,
    config: BlitzCLIConfig,
    app_dir: Optional[Path] = None,
) -> None:
    """Install Blitz from a local installer file.

    Kills running Blitz processes first, then executes the platform installer.
    When ``app_dir`` is known, only processes from that installation are
    stopped, so other Blitz installs on the same machine are undisturbed.

    Raises:
        VerificationError: If the installer does not exist or has the wrong
            extension for this platform.
    """
    if not installer.exists():
        raise VerificationError(
            f"Installer not found: {installer}",
            detail="Provide a valid path to a Blitz installer",
        )

    expected_suffix = {"Windows": ".exe", "Linux": ".deb"}.get(info.system)
    if expected_suffix and installer.suffix.lower() != expected_suffix:
        raise VerificationError(
            f"Installer has the wrong file type for {info.system}: {installer.name}",
            detail=f"Expected a {expected_suffix} file",
        )

    if config.dry_run:
        logger.info("[dry-run] Would install Blitz from %s", installer)
        return

    kill_blitz_processes(info, app_dir)
    logger.info("Installing Blitz from %s ...", installer.name)
    run_installer(installer, info)
    logger.info("Blitz installed successfully")


def wait_for_asar(paths: BlitzPlatformPaths, timeout: int = 120, interval: float = 2.0) -> None:
    """Wait for app.asar to appear after installation.

    Raises:
        VerificationError: If app.asar does not appear within the timeout.
    """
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


__all__ = [
    "UPDATE_BASE",
    "UpdateInfo",
    "download_installer",
    "get_update_info",
    "install_blitz",
    "wait_for_asar",
]
