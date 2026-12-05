"""macOS-specific installer: mount DMG, copy app, re-sign bundle."""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
from pathlib import Path
from typing import Optional

from .exceptions import VerificationError
from .logging import get_logger
from .platform import clear_quarantine, codesign_apply, codesign_remove, require_command

logger = get_logger()


def install_macos_dmg(dmg_path: Path, app_dir: Path) -> None:
    """Mount a Blitz .dmg, copy the app to /Applications, and detach.

    Args:
        dmg_path: Path to the downloaded .dmg installer.
        app_dir: Destination app bundle path (e.g. /Applications/Blitz.app).

    Raises:
        VerificationError: If mount, copy, or detach fails.
    """
    hdiutil = require_command("hdiutil")
    mount_point: Optional[str] = None

    logger.info("Mounting disk image %s ...", dmg_path.name)
    try:
        result = subprocess.run(
            [hdiutil, "attach", str(dmg_path), "-nobrowse", "-noverify", "-plist"],
            capture_output=True,
            check=True,
            timeout=180,
        )
    except subprocess.CalledProcessError as exc:
        raise VerificationError(
            f"Failed to mount disk image: {dmg_path}",
            detail=exc.stderr.decode("utf-8", errors="replace") if exc.stderr else str(exc),
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise VerificationError(
            f"Timed out mounting disk image: {dmg_path}",
            detail=f"hdiutil did not finish within {exc.timeout}s",
        ) from exc

    staging_dir = app_dir.with_name(app_dir.name + ".blitz-new")
    old_dir = app_dir.with_name(app_dir.name + ".blitz-old")
    try:
        stdout = result.stdout
        xml_start = stdout.find(b"<?xml")
        if xml_start == -1:
            xml_start = stdout.find(b"bplist")
        if xml_start > 0:
            stdout = stdout[xml_start:]
        info = plistlib.loads(stdout)
        mount_point = next(
            (e["mount-point"] for e in info["system-entities"] if "mount-point" in e),
            None,
        )
        if mount_point is None:
            raise VerificationError(
                "Could not determine mount point from hdiutil output",
                detail="hdiutil attach did not return a mount-point",
            )

        app_src = Path(mount_point) / "Blitz.app"
        if not app_src.exists():
            raise VerificationError(
                "Blitz.app not found inside disk image",
                detail=f"Expected at {app_src}",
            )

        for path in (staging_dir, old_dir):
            if path.exists():
                shutil.rmtree(path)
        logger.info("Copying Blitz.app to a staging directory")
        shutil.copytree(app_src, staging_dir)
        if app_dir.exists():
            os.replace(app_dir, old_dir)
        try:
            os.replace(staging_dir, app_dir)
        except OSError:
            if old_dir.exists() and not app_dir.exists():
                os.replace(old_dir, app_dir)
            raise
        if old_dir.exists():
            shutil.rmtree(old_dir, ignore_errors=True)
    finally:
        if staging_dir.exists():
            shutil.rmtree(staging_dir, ignore_errors=True)
        logger.info("Detaching disk image ...")
        if mount_point is not None:
            subprocess.run(
                [hdiutil, "detach", mount_point, "-quiet"],
                capture_output=True,
                timeout=60,
            )


def resign_macos_app(app_dir: Path) -> None:
    """Remove the original code signature and apply ad-hoc signatures.

    The ASAR repack invalidates Apple's signature, so we re-sign with an
    ad-hoc identity and clear quarantine attributes so Gatekeeper allows
    the app to launch.

    This is best-effort: failures are logged but not raised.
    """
    try:
        codesign_remove(app_dir)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to remove code signature: %s", exc)

    frameworks_dir = app_dir / "Contents" / "Frameworks"
    if frameworks_dir.exists():
        fw = frameworks_dir / "Electron Framework.framework"
        libs = fw / "Versions" / "A" / "Libraries"
        if libs.exists():
            for dylib in libs.glob("*.dylib"):
                try:
                    codesign_apply(dylib)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Failed to sign %s: %s", dylib, exc)

        for helper in frameworks_dir.glob("*.app"):
            try:
                codesign_apply(helper, deep=True)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed to sign helper %s: %s", helper, exc)

    try:
        codesign_apply(app_dir)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to sign main bundle: %s", exc)

    try:
        clear_quarantine(app_dir)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to clear quarantine: %s", exc)

    logger.info("macOS re-signing complete")
