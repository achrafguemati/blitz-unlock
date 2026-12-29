"""Command-line interface for blitz-unlock.

Safety properties enforced here:

* ``--dry-run`` never kills Blitz, creates backups, downloads installers, or
  modifies an ASAR.  It may read metadata and fetch a small update manifest.
* Patching extracts to a temporary directory, validates JavaScript, and
  repacks to a sibling archive that is swapped into place atomically.
* After patching, Blitz is launched to prove the build starts. A failed launch
  restores the pristine ASAR and native module and verifies the rollback.
* Unverified builds are attempted; if patching fails, the pristine ASAR and
  native module are restored and Blitz stays usable without patches.
* A failed patch restores the pristine ASAR and native module before exiting.
"""

from __future__ import annotations

import argparse
import json
import logging
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

import requests

from . import __version__
from .asar import (
    derive_unpack_glob,
    extract_asar,
    parse_asar_header,
    repack_asar,
    require_node_tools,
)
from .backup import BackupManager
from .config import (
    RECOMMENDED_DISABLED_PATCHES,
    RECOMMENDED_ENABLED_PATCHES,
    BlitzCLIConfig,
    config_root,
    config_to_dict,
    default_config_path,
    load_config,
    write_recommended_config,
)
from .electron_fuse import (
    integrity_fuse_state,
    patch_integrity_fuse,
    restore_integrity_fuse,
)
from .exceptions import (
    BackupError,
    BlitzCLIError,
    DependencyError,
    VerificationError,
)
from .hashes import sha256_file
from .installer import (
    download_installer,
    get_update_info,
    install_blitz,
    wait_for_asar,
)
from .logging import get_logger, setup_logging
from .macos_installer import install_macos_dmg, resign_macos_app
from .native_patch import (
    backup_path,
    cached_core_paths,
    core_state,
    ensure_pristine_core,
    patch_cached_cores,
    patch_core,
    sync_cached_cores,
    update_native_hash_manifest,
)
from .patch_engine import apply_all_patches, load_patches
from .platform import (
    BlitzPlatformPaths,
    PlatformInfo,
    blitz_executable,
    kill_blitz_processes,
    resolve_platform_paths,
)
from .version import BlitzVersion, is_version_supported, read_blitz_version

logger = get_logger()

# Blitz versions verified against the included patches. Other versions are
# still attempted; failures are rolled back and Blitz stays unpatched.
SUPPORTED_BLITZ_VERSIONS = ["3.0.35", "3.0.41", "3.0.42"]
REPO = "achrafguemati/blitz-unlock"
RELEASES_URL = f"https://github.com/{REPO}/releases/latest"
LATEST_INSTALLER_URL = f"{RELEASES_URL}/download/install.bat"

# Marker embedded in every patched source file. Used to detect an already-patched
# ASAR so we never mistake a patched build for a pristine backup.
PATCH_MARKER = b"blitz-unlock:"

# Files to back up before patching (attribute names on BlitzPlatformPaths).
BACKUP_FILES_ATTRS = ["asar", "index_node", "blitz_core_node"]

# Update/patch retry policy. A transient failure gets one more attempt; after
# that the install is left in its normal, unpatched state.
PATCH_ATTEMPTS = 2
INSTALL_ATTEMPTS = 2

# Results from the post-patch launch check. A normal self-healing rollback is
# safe to report as a successful upgrade (Blitz still works, just unpatched);
# a rollback that cannot start Blitz is a hard failure.
PATCH_VERIFIED = 0
ROLLED_BACK = 1
ROLLBACK_UNVERIFIED = 2

DISK_SPACE_WARNING_BYTES = 512 * 1024 * 1024


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="blitz",
        description="Safe customization and privacy tool for the Blitz desktop client.",
        epilog=(
            "Run 'blitz doctor' to diagnose an installation, or 'blitz status --json' "
            "for machine-readable output."
        ),
    )
    _add_common_options(parser)
    parser.add_argument(
        "--version",
        action="version",
        version=f"blitz-unlock {__version__}",
        help="Show the installed blitz-unlock version and exit",
    )
    parser.add_argument(
        "--list-patches",
        action="store_true",
        help="List available patches and exit (legacy alias for 'blitz patches')",
    )

    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND")
    common = argparse.ArgumentParser(add_help=False)
    _add_common_options(common)

    def add(name: str, help_text: str, aliases: Sequence[str] = ()) -> argparse.ArgumentParser:
        return subparsers.add_parser(
            name,
            parents=[common],
            help=help_text,
            aliases=list(aliases),
        )

    upgrade = add("upgrade", "Install the latest Blitz, then patch it safely (default)")
    upgrade.add_argument("installer", nargs="?", type=Path, help="Optional local Blitz installer")
    upgrade.add_argument(
        "--no-verify",
        action="store_true",
        help="Do not launch Blitz after patching (not recommended)",
    )

    install = add("install", "Download and install Blitz without patching")
    install.add_argument("installer", nargs="?", type=Path, help="Optional local Blitz installer")

    patch = add("patch", "Patch an existing Blitz installation")
    patch.add_argument("installer", nargs="?", type=Path, help="Optional local Blitz installer")
    patch.add_argument(
        "--no-verify",
        action="store_true",
        help="Do not launch Blitz after patching (not recommended)",
    )

    status = add("status", "Show installation, patch, and backup status")
    status.add_argument("--json", action="store_true", help="Emit machine-readable JSON")

    doctor = add("doctor", "Check Blitz, Node.js, backups, and network health")
    doctor.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    doctor.add_argument("--offline", action="store_true", help="Skip the network check")

    verify = add("verify", "Launch Blitz and confirm it stays running")
    verify.add_argument(
        "--no-launch",
        action="store_true",
        help="Check files only; do not launch Blitz",
    )

    rollback = add("rollback", "Restore the pristine files from a backup snapshot")
    rollback.add_argument(
        "--snapshot",
        default="latest",
        help="Snapshot to restore (default: latest)",
    )
    rollback.add_argument(
        "--list",
        action="store_true",
        dest="list_snapshots",
        help="List available snapshots and exit",
    )

    patches = add("patches", "List available patches and their enabled state")
    patches.add_argument("--json", action="store_true", help="Emit machine-readable JSON")

    config_cmd = add("config", "Show or write the blitz-unlock configuration")
    config_cmd.add_argument(
        "--write-recommended",
        action="store_true",
        help="Write the recommended patch configuration (creates a .bak first)",
    )
    config_cmd.add_argument("--path", action="store_true", help="Print the config path")
    config_cmd.add_argument("--json", action="store_true", help="Emit machine-readable JSON")

    update = add("update", "Check GitHub for a newer blitz-unlock release")
    update.add_argument("--json", action="store_true", help="Emit machine-readable JSON")

    return parser


def _add_common_options(parser: argparse.ArgumentParser) -> None:
    """Add options that work before or after a subcommand.

    ``SUPPRESS`` defaults ensure a value from the main parser is not reset by
    the subparser when the flag appears before the command.
    """
    parser.add_argument(
        "--config",
        type=Path,
        default=argparse.SUPPRESS,
        help="Path to a YAML/TOML configuration file",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Preview actions without changing Blitz",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Enable debug logging",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Show warnings and errors only",
    )
    parser.add_argument(
        "--no-backup",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Skip creating a backup before patching",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Accepted for compatibility; unverified builds are attempted by default",
    )
    parser.add_argument(
        "--strict-versions",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Only patch Blitz versions listed as verified in this release",
    )


def _config_from_args(args: argparse.Namespace) -> BlitzCLIConfig:
    config = load_config(getattr(args, "config", None))
    for attr in ("dry_run", "verbose", "quiet", "force", "no_backup", "strict_versions"):
        if hasattr(args, attr):
            setattr(config, attr, getattr(args, attr))
    return config


def _configure_logging(config: BlitzCLIConfig, *, json_output: bool = False) -> None:
    if config.quiet:
        level = logging.WARNING
    elif config.verbose:
        level = logging.DEBUG
    else:
        level = logging.INFO
    setup_logging(
        level=level,
        log_file=config_root() / "blitz-cli.log",
        stream=sys.stderr if json_output else sys.stdout,
    )


def main(argv: Optional[List[str]] = None) -> int:
    """Entry point for the ``blitz`` console script."""
    if argv is None:
        argv = sys.argv[1:]

    parser = build_arg_parser()
    args = parser.parse_args(argv)

    # Configure early so config-loading warnings honor --quiet/--json.
    early_config = BlitzCLIConfig(
        verbose=getattr(args, "verbose", False),
        quiet=getattr(args, "quiet", False),
    )
    _configure_logging(early_config, json_output=bool(getattr(args, "json", False)))

    try:
        config = _config_from_args(args)
        _configure_logging(config, json_output=bool(getattr(args, "json", False)))

        command = args.command
        if args.list_patches:
            return run_patches(config, json_output=bool(getattr(args, "json", False)))

        if command is None or command == "upgrade":
            return run_upgrade(
                config,
                getattr(args, "installer", None),
                verify_launch=not bool(getattr(args, "no_verify", False)),
            )
        if command == "install":
            return run_install_only(config, getattr(args, "installer", None))
        if command == "patch":
            return run_patch_only(
                config,
                getattr(args, "installer", None),
                verify_launch=not bool(getattr(args, "no_verify", False)),
            )
        if command == "status":
            return run_status(config, json_output=bool(getattr(args, "json", False)))
        if command == "doctor":
            return run_doctor(
                config,
                json_output=bool(getattr(args, "json", False)),
                offline=bool(getattr(args, "offline", False)),
            )
        if command == "verify":
            return run_verify(config, no_launch=bool(getattr(args, "no_launch", False)))
        if command == "rollback":
            return run_rollback(
                config,
                snapshot=str(getattr(args, "snapshot", "latest")),
                list_only=bool(getattr(args, "list_snapshots", False)),
            )
        if command == "patches":
            return run_patches(config, json_output=bool(getattr(args, "json", False)))
        if command == "config":
            return run_config(
                config,
                write_recommended=bool(getattr(args, "write_recommended", False)),
                show_path=bool(getattr(args, "path", False)),
                json_output=bool(getattr(args, "json", False)),
            )
        if command == "update":
            return run_self_update(json_output=bool(getattr(args, "json", False)))

        parser.error(f"Unknown command: {command}")
        return 2
    except KeyboardInterrupt:
        logger.error("Cancelled.")
        return 130
    except BlitzCLIError as exc:
        logger.error("Error: %s", exc)
        if exc.detail:
            logger.error("Detail: %s", exc.detail)
        return 1
    except Exception as exc:  # noqa: BLE001
        logger.error("Unexpected error: %s", exc)
        if getattr(args, "verbose", False):
            logger.exception("Full traceback:")
        return 1


# ── Shared helpers ───────────────────────────────────────────────────────────


def _backup_dir(paths: BlitzPlatformPaths) -> Path:
    return paths.app_dir.parent / ".blitz-cli-backups"


def _patches_dir() -> Path:
    return Path(__file__).resolve().parent / "patches"


def _enabled_patches(config: BlitzCLIConfig) -> List:
    patches = load_patches(_patches_dir())
    if config.enabled_patches:
        patches = [patch for patch in patches if patch.name in config.enabled_patches]
    if config.disabled_patches:
        patches = [patch for patch in patches if patch.name not in config.disabled_patches]
    return patches


def _read_installed_version(paths: BlitzPlatformPaths) -> Optional[BlitzVersion]:
    try:
        if paths.asar.exists():
            return read_blitz_version(paths.asar)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not detect Blitz version: %s", exc)
    return None


def _asar_has_patch_marker(asar_path: Path) -> bool:
    """Return True if the ASAR contains a blitz-unlock patch marker.

    The archive is streamed in chunks so a 20 MB app.asar is not copied into
    memory just to look for a short ASCII marker.
    """
    if not asar_path.exists():
        return False
    overlap = len(PATCH_MARKER) - 1
    tail = b""
    try:
        with asar_path.open("rb") as f:
            while True:
                chunk = f.read(1024 * 1024)
                if not chunk:
                    return False
                haystack = tail + chunk
                if PATCH_MARKER in haystack:
                    return True
                tail = haystack[-overlap:] if overlap else b""
    except OSError:
        return False


def _snapshot_before_update(
    config: BlitzCLIConfig,
    paths: BlitzPlatformPaths,
    info: PlatformInfo,
    version: Optional[BlitzVersion],
) -> None:
    """Snapshot the current files so a failed installer can be undone."""
    if config.no_backup:
        logger.warning("Skipping pre-update backup (--no-backup).")
        return

    files = [getattr(paths, attr) for attr in BACKUP_FILES_ATTRS]
    files = [path for path in files if path.exists()]
    if not files:
        return

    try:
        BackupManager(_backup_dir(paths)).create_snapshot(
            files,
            blitz_version=str(version) if version else None,
            platform=f"{info.system} {info.machine}",
            snapshot_name="pre-update",
            base_dir=paths.app_dir,
        )
    except BackupError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise BackupError(
            "Could not create the pre-update backup; aborting before changing Blitz.",
            detail=str(exc),
        ) from exc


def _restore_pre_update_snapshot(
    config: BlitzCLIConfig,
    paths: BlitzPlatformPaths,
    info: PlatformInfo,
) -> bool:
    """Restore the files snapshotted before an update, if possible."""
    if config.no_backup:
        return False

    manager = BackupManager(_backup_dir(paths))
    if "pre-update" not in manager.list_snapshots():
        return False

    try:
        changed = manager.verify_snapshot("pre-update")
        if changed:
            logger.error(
                "Pre-update backup is damaged; cannot restore it: %s",
                ", ".join(changed),
            )
            return False
        kill_blitz_processes(info, paths.app_dir)
        manager.rollback("pre-update", target_dir=paths.app_dir, verify_first=False)
        sync_cached_cores(paths.blitz_core_node)
        restore_integrity_fuse(_executable_path(paths))
        _resign_if_macos(paths)
    except Exception as exc:  # noqa: BLE001
        logger.error("Could not restore the pre-update backup: %s", exc)
        return False
    return True


def _executable_path(paths: BlitzPlatformPaths) -> Optional[Path]:
    """Return Blitz's launcher path when *paths* describes a real install."""
    if not hasattr(paths, "app_dir"):
        return None
    return blitz_executable(paths)


def _resign_if_macos(paths: BlitzPlatformPaths) -> None:
    """Re-apply the ad-hoc macOS signature after any ASAR replacement.

    The signature covers ``app.asar``; restoring or patching it invalidates
    Apple's signature and Gatekeeper would block the next launch.
    """
    if sys.platform != "darwin":
        return
    try:
        resign_macos_app(paths.app_dir)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not re-sign the macOS app: %s", exc)


def _ensure_normal_install(paths: BlitzPlatformPaths) -> bool:
    """Best-effort restore of unpatched files so Blitz runs normally."""
    restored = False

    try:
        if paths.asar.exists() and _asar_has_patch_marker(paths.asar):
            if paths.orig_asar.exists() and not _asar_has_patch_marker(paths.orig_asar):
                live_version = None
                orig_version = None
                try:
                    live_version = read_blitz_version(paths.asar)
                except Exception:  # noqa: BLE001
                    pass
                try:
                    orig_version = read_blitz_version(paths.orig_asar)
                except Exception:  # noqa: BLE001
                    pass
                if live_version is None or orig_version is None or live_version == orig_version:
                    shutil.copy2(paths.orig_asar, paths.asar)
                    logger.warning("Restored unpatched %s.", paths.asar.name)
                    restored = True
                else:
                    logger.error(
                        "Cannot safely unpatch app.asar: live build is %s but the "
                        "pristine copy is %s.",
                        live_version,
                        orig_version,
                    )
    except Exception as exc:  # noqa: BLE001
        logger.error("Could not restore unpatched app.asar: %s", exc)

    try:
        if paths.blitz_core_node.exists() and core_state(paths.blitz_core_node) == "patched":
            pristine_core = backup_path(paths.blitz_core_node)
            if pristine_core.exists() and core_state(pristine_core) == "pristine":
                shutil.copy2(pristine_core, paths.blitz_core_node)
                refreshed = sync_cached_cores(paths.blitz_core_node)
                logger.warning(
                    "Restored unpatched %s%s.",
                    paths.blitz_core_node.name,
                    f" and {refreshed} cached copy(ies)" if refreshed else "",
                )
                restored = True
    except Exception as exc:  # noqa: BLE001
        logger.error("Could not restore the unpatched native module: %s", exc)

    try:
        if restore_integrity_fuse(_executable_path(paths)):
            restored = True
    except Exception as exc:  # noqa: BLE001
        logger.error("Could not restore the Electron ASAR integrity fuse: %s", exc)

    if restored:
        _resign_if_macos(paths)
    return restored


def _ensure_pristine(paths: BlitzPlatformPaths) -> Optional[Path]:
    """Ensure a pristine ``app.asar.orig`` exists and restore the live ASAR.

    The live archive is authoritative when it is unpatched: a stale ``.orig``
    from an older Blitz build is refreshed instead of ever being copied back.
    When the live archive is patched, it is only replaced by a ``.orig`` whose
    version can be read and matches the live version. This prevents an
    interrupted or stale backup from silently downgrading Blitz.

    Returns:
        The pristine path, or ``None`` when the live ASAR is patched and no
        verified same-version pristine copy exists.
    """
    live_patched = _asar_has_patch_marker(paths.asar)

    if not paths.orig_asar.exists():
        if live_patched:
            logger.error("Live app.asar contains patches, but no app.asar.orig backup exists.")
            return None
        shutil.copy2(paths.asar, paths.orig_asar)
        logger.info("Saved pristine app.asar backup")
        return paths.orig_asar

    if _asar_has_patch_marker(paths.orig_asar):
        # A previous interrupted run must never turn a patched file into the
        # "pristine" restore point. If the live install is unpatched, replace
        # the bad backup with it; otherwise refuse to continue.
        if not live_patched:
            shutil.copy2(paths.asar, paths.orig_asar)
            logger.warning("Replaced a patched app.asar.orig with the live pristine file.")
            return paths.orig_asar
        logger.error("The pristine backup app.asar.orig also contains patches.")
        logger.error("Reinstall Blitz (or restore an original app.asar) and run again.")
        return None

    live_version = _read_installed_version(paths)
    try:
        orig_version = read_blitz_version(paths.orig_asar)
    except Exception:  # noqa: BLE001
        orig_version = None
    same_version = (
        live_version is not None and orig_version is not None and live_version == orig_version
    )

    if not live_patched:
        # The live build is pristine and therefore authoritative. Refresh a
        # missing, stale, or unreadable .orig rather than restoring it.
        if not same_version or sha256_file(paths.orig_asar) != sha256_file(paths.asar):
            shutil.copy2(paths.asar, paths.orig_asar)
            logger.info(
                "Refreshed pristine app.asar.orig from the installed Blitz %s build.",
                live_version or "(unknown version)",
            )
        return paths.orig_asar

    # The live build is patched. Only a verified same-version pristine copy
    # may be copied over it; otherwise the user must reinstall Blitz.
    if not same_version:
        logger.error(
            "Live app.asar is patched but cannot be safely matched to the "
            "pristine backup (live: %s, backup: %s).",
            live_version or "unknown",
            orig_version or "unknown",
        )
        logger.error("Reinstall Blitz (or restore an original app.asar) and run again.")
        return None

    if sha256_file(paths.orig_asar) != sha256_file(paths.asar):
        shutil.copy2(paths.orig_asar, paths.asar)
        logger.info("Restored app.asar from pristine backup")
    return paths.orig_asar


# ── Upgrade and install flows ───────────────────────────────────────────────


def run_full_flow(config: BlitzCLIConfig, installer: Optional[Path]) -> int:
    """Download, install, and safely patch Blitz (default command)."""
    return run_upgrade(config, installer)


def _install_from_installer(
    config: BlitzCLIConfig,
    info: PlatformInfo,
    paths: BlitzPlatformPaths,
    installer: Path,
    *,
    expected_version: Optional[BlitzVersion] = None,
) -> None:
    """Install a Blitz build, wait for its ASAR, and verify the version.

    When the installer came from Blitz's update feed, ``expected_version`` is
    checked against the build that actually landed on disk. This catches a
    silent installer failure instead of later claiming an update was applied.
    """
    if config.dry_run:
        logger.info("[dry-run] Would install Blitz from %s.", installer)
        return
    if info.system == "Darwin":
        # macOS .dmg cannot be executed directly — mount and copy instead.
        install_macos_dmg(installer, paths.app_dir)
        wait_for_asar(paths)
        resign_macos_app(paths.app_dir)
    else:
        install_blitz(installer, info, config, paths.app_dir)
        wait_for_asar(paths)

    if expected_version is None:
        return
    installed = _read_installed_version(paths)
    if installed is None:
        raise VerificationError(
            "Could not verify the Blitz version after installation",
            detail=f"Expected {expected_version}, but app.asar metadata was unreadable",
        )
    if installed != expected_version:
        raise VerificationError(
            "The installed Blitz version does not match the update feed",
            detail=f"Expected {expected_version}, found {installed}",
        )
    logger.info("Verified installed Blitz version: %s", installed)


def run_upgrade(
    config: BlitzCLIConfig,
    installer: Optional[Path],
    *,
    verify_launch: bool = True,
) -> int:
    """Install the latest Blitz, then attempt to patch it.

    This works from a patched or unpatched install. The installer always runs
    before patching, so a new build is accepted even when its source anchors
    have not been verified yet. After installation, patching gets two attempts;
    if both fail, the pristine files are restored and Blitz stays on the new
    build, unpatched. A failed installer is retried once and then the previous
    files are restored. Returns non-zero when an installed build cannot start
    even after the pristine files are restored.
    """
    info = PlatformInfo.detect()
    paths = resolve_platform_paths(info)

    logger.info("Platform: %s (%s)", info.system, info.machine)
    logger.info("Blitz install dir: %s", paths.app_dir)

    current_version = _read_installed_version(paths)
    installer_path = installer
    expected_version: Optional[BlitzVersion] = None

    if installer_path is None:
        update = get_update_info(info)
        if (
            current_version is not None
            and update.version is not None
            and not (current_version < update.version)
        ):
            logger.info(
                "Blitz %s is already the latest published build; patching without reinstalling.",
                current_version,
            )
            if config.dry_run:
                logger.info(
                    "[dry-run] Would patch the installed Blitz %s in place (up to %d attempts).",
                    current_version,
                    PATCH_ATTEMPTS,
                )
                return 0
        else:
            if update.version is not None:
                logger.info("Latest published Blitz build: %s", update.version)
            if config.dry_run:
                logger.info(
                    "[dry-run] Would download %s, install Blitz %s, and patch it "
                    "(up to %d attempts).",
                    update.url,
                    update.version or "latest",
                    PATCH_ATTEMPTS,
                )
                return 0
            installer_path = download_installer(update, config)
            expected_version = update.version

    if config.dry_run:
        logger.info(
            "[dry-run] Would install Blitz%s and patch it (up to %d attempts).",
            f" from {installer_path.name}" if installer_path is not None else "",
            PATCH_ATTEMPTS,
        )
        return 0

    if installer_path is not None:
        _snapshot_before_update(config, paths, info, current_version)

        installed = False
        last_error: Optional[BaseException] = None
        for attempt in range(1, INSTALL_ATTEMPTS + 1):
            try:
                logger.info(
                    "Installing Blitz update (attempt %d/%d) ...",
                    attempt,
                    INSTALL_ATTEMPTS,
                )
                _install_from_installer(
                    config,
                    info,
                    paths,
                    installer_path,
                    expected_version=expected_version,
                )
                installed = True
                break
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                logger.error(
                    "Blitz update attempt %d/%d failed: %s",
                    attempt,
                    INSTALL_ATTEMPTS,
                    exc,
                )
                if attempt < INSTALL_ATTEMPTS:
                    time.sleep(1)

        if not installed:
            logger.error("Blitz could not be updated.")
            if _restore_pre_update_snapshot(config, paths, info):
                logger.error("Restored the previous Blitz installation files.")
                _ensure_normal_install(paths)
            elif last_error is not None:
                logger.error("Last installer error: %s", last_error)
            logger.error(
                "Blitz was not updated and will run in its current state; verify it "
                "still starts before trying again."
            )
            return 1

    if not paths.asar.exists():
        logger.error("Blitz app.asar not found at %s", paths.asar)
        return 1

    version = _read_installed_version(paths)
    if version is not None:
        logger.info("Installed Blitz version: %s", version)
    else:
        logger.warning("Could not detect the installed Blitz version.")

    try:
        result = run_patch_on_installed(
            config,
            paths,
            info,
            verify_launch=verify_launch,
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("Patching failed: %s", exc)
        result = 1

    if result != 0:
        _ensure_normal_install(paths)
        if result == ROLLBACK_UNVERIFIED:
            logger.error(
                "Blitz %s was updated, but it does not start after the failed patch.",
                version or "unknown",
            )
            logger.error("Reinstall Blitz from https://blitz.gg/download and run again.")
            return 1
        logger.warning(
            "Blitz %s was updated, but the patches could not be applied. "
            "This build is not supported by blitz-unlock %s yet; Blitz will "
            "run normally without patches.",
            version or "unknown",
            __version__,
        )
        return 0

    logger.info("Blitz %s is updated and patched.", version)
    return 0


def run_install_only(config: BlitzCLIConfig, installer: Optional[Path]) -> int:
    """Download and install Blitz without patching."""
    info = PlatformInfo.detect()
    paths = resolve_platform_paths(info)

    expected_version: Optional[BlitzVersion] = None
    if installer is None:
        update = get_update_info(info)
        if config.dry_run:
            logger.info("[dry-run] Would download %s and install Blitz.", update.url)
            return 0
        installer_path = download_installer(update, config)
        expected_version = update.version
    else:
        installer_path = installer

    if config.dry_run:
        logger.info("[dry-run] Would install Blitz from %s.", installer_path)
        return 0

    _install_from_installer(
        config,
        info,
        paths,
        installer_path,
        expected_version=expected_version,
    )
    logger.info("Blitz installed (no patching).")
    return 0


def run_patch_only(
    config: BlitzCLIConfig,
    installer: Optional[Path],
    *,
    verify_launch: bool = True,
) -> int:
    """Patch an existing Blitz installation, optionally reinstalling first."""
    info = PlatformInfo.detect()
    paths = resolve_platform_paths(info)

    if config.dry_run and installer is not None:
        logger.info("[dry-run] Would install Blitz from %s, then patch it.", installer)
        return 0

    if not paths.app_dir.exists():
        logger.error("Blitz is not installed at %s", paths.app_dir)
        if installer is not None:
            logger.info("Installer provided — installing Blitz first ...")
            _install_from_installer(config, info, paths, installer)
        else:
            logger.error("Provide an installer path: blitz patch <installer>")
            return 1
    elif installer is not None:
        # Blitz already installed but user provided an installer — reinstall.
        _install_from_installer(config, info, paths, installer)

    return run_patch_on_installed(config, paths, info, verify_launch=verify_launch)


def run_patch_on_installed(
    config: BlitzCLIConfig,
    paths: BlitzPlatformPaths,
    info: PlatformInfo,
    *,
    verify_launch: bool = True,
) -> int:
    """Core patching logic against an installed Blitz.

    Every build is attempted, including versions newer than the verified list.
    The result decides support: if any anchor fails, validation fails, or the
    patched app does not launch, the pristine files are restored and Blitz is
    left running normally without patches. ``--strict-versions`` opts back into
    rejecting unverified builds before touching any file.

    Ordering matters for safety:

    1. Establish a pristine ``app.asar.orig`` (never a patched build).
    2. Restore the live ``app.asar`` from it, so the backup is pristine.
    3. Back up the pristine files.
    4. Extract, patch, and **syntax-check** the result with ``node --check``.
    5. Repack and atomically replace the live ASAR.
    6. Launch Blitz and confirm it stays running; roll back and verify the
       rollback if it does not. ``--no-verify`` skips this launch.
    """
    if not paths.asar.exists():
        logger.error("Blitz app.asar not found at %s", paths.asar)
        return 1

    version = _read_installed_version(paths)
    if version:
        logger.info("Detected Blitz version: %s", version)
    else:
        logger.warning("Could not detect Blitz version")

    verified = is_version_supported(version, SUPPORTED_BLITZ_VERSIONS)
    if not verified and config.strict_versions:
        logger.error(
            "Blitz %s is not in the verified list for blitz-unlock %s (%s).",
            version or "unknown",
            __version__,
            ", ".join(SUPPORTED_BLITZ_VERSIONS),
        )
        logger.error("No patch files were changed. Blitz will start normally without patches.")
        logger.error(
            "Run without --strict-versions to attempt the patches anyway, or "
            "update blitz-unlock when this build is verified."
        )
        return 1
    if not verified:
        logger.warning(
            "Blitz %s is not in the verified list (%s); attempting the patches "
            "anyway. If any patch fails, Blitz is restored and left unpatched.",
            version or "unknown",
            ", ".join(SUPPORTED_BLITZ_VERSIONS),
        )

    patches = _enabled_patches(config)
    if config.dry_run:
        logger.info(
            "[dry-run] Would prepare pristine backups, apply %d patch(es), validate "
            "JavaScript, patch the native verifier, and repack app.asar atomically.",
            len(patches),
        )
        if not verified:
            logger.warning(
                "[dry-run] This build is unverified; patches would be attempted "
                "and rolled back if they fail."
            )
        return 0

    # Kill running Blitz processes so files can be replaced.
    kill_blitz_processes(info, paths.app_dir)

    # --- Establish pristine source ----------------------------------------
    pristine = _ensure_pristine(paths)
    if pristine is None:
        logger.error(
            "The installed app.asar already contains blitz-unlock patches, but no "
            "pristine app.asar.orig backup exists."
        )
        logger.error("Reinstall Blitz (or restore an original app.asar) and run again.")
        return 1

    # The native module verifies the ASAR. It must be patched before the
    # repacked ASAR goes live, otherwise Blitz exits with code 3.
    core_pristine = ensure_pristine_core(paths.blitz_core_node)
    if core_pristine is None:
        logger.error(
            "Cannot prepare the native module at %s: no pristine %s backup "
            "exists and the current file is not recognized.",
            paths.blitz_core_node,
            paths.blitz_core_node.name + ".orig",
        )
        logger.error("Reinstall Blitz and run again.")
        return 1

    # --- Backup BEFORE patching, from the pristine live ASAR --------------
    if not config.no_backup:
        files_to_backup = [getattr(paths, attr) for attr in BACKUP_FILES_ATTRS]
        files_to_backup = [path for path in files_to_backup if path.exists()]
        if files_to_backup:
            BackupManager(_backup_dir(paths)).create_snapshot(
                files_to_backup,
                blitz_version=str(version) if version else None,
                platform=f"{info.system} {info.machine}",
                snapshot_name="latest",
                base_dir=paths.app_dir,
            )

    if not patches:
        logger.info("No patches enabled — skipping source patching.")
        return 0

    # Extract, patch, validate, repack.
    node_path, _npm_path, npx_path = require_node_tools()
    _all_files, unpacked = parse_asar_header(paths.asar)
    unpack_glob = derive_unpack_glob(_all_files, unpacked)
    exe_path = _executable_path(paths)

    result = _run_patch_attempts(
        lambda: _apply_patches_and_repack(
            paths,
            patches,
            node_path,
            npx_path,
            unpack_glob,
            unpacked,
            exe_path,
        ),
        lambda: _restore_pristine_files(paths, pristine, core_pristine, exe_path),
    )
    if result == 0:
        _resign_if_macos(paths)
        if not verify_launch:
            logger.info(
                "Skipping launch verification (--no-verify). Run 'blitz verify' "
                "before relying on Blitz."
            )
            return 0
        return _verify_patch_or_rollback(paths, info, pristine, core_pristine, exe_path)
    return result


def _verify_patch_or_rollback(
    paths: BlitzPlatformPaths,
    info: PlatformInfo,
    pristine: Path,
    core_pristine: Optional[Path],
    exe_path: Optional[Path] = None,
) -> int:
    """Confirm a patched Blitz starts, rolling back if it does not.

    Returns:
        ``PATCH_VERIFIED`` when the patched build starts. On failure the
        pristine files are restored and a second launch confirms that Blitz is
        usable again; returns ``ROLLED_BACK`` in that case and
        ``ROLLBACK_UNVERIFIED`` when even the restored build does not start.
    """
    logger.info("Verifying that patched Blitz starts ...")
    ok, detail = check_blitz_launch(paths, info)
    if ok:
        logger.info("Blitz launched successfully (%s).", detail)
        return PATCH_VERIFIED

    logger.error("Patched Blitz did not start: %s", detail)
    logger.error("Rolling back to the pristine files ...")
    _restore_pristine_files(paths, pristine, core_pristine, exe_path)
    rollback_ok, rollback_detail = check_blitz_launch(paths, info)
    if rollback_ok:
        logger.error("Rollback verified; Blitz starts normally (%s).", rollback_detail)
        logger.error("Patching failed; Blitz is left unpatched.")
        return ROLLED_BACK

    logger.error(
        "Rollback restored the files, but Blitz still does not start: %s",
        rollback_detail,
    )
    logger.error("Patching failed; reinstall Blitz from https://blitz.gg/download.")
    return ROLLBACK_UNVERIFIED


def _apply_patches_and_repack(
    paths: BlitzPlatformPaths,
    patches: List,
    node_path: str,
    npx_path: str,
    unpack_glob: str,
    unpacked: set,
    exe_path: Optional[Path] = None,
) -> None:
    """Apply all patches to a temporary extraction and repack atomically.

    Raises on the first failure, before or during the live replacement. Callers
    restore the pristine files in that case.
    """
    with tempfile.TemporaryDirectory(prefix="blitz-asar-") as tmp:
        src_dir = Path(tmp) / "asar-src"
        extract_asar(paths.asar, src_dir, npx_path)

        # All-or-nothing: a single missing anchor aborts before the live
        # ASAR is replaced, so Blitz keeps its normal, working files.
        apply_all_patches(src_dir, patches, strict=True)

        # Validate the JavaScript of every patched file before touching
        # the live install. A syntax error here means Blitz would not boot.
        failures = _validate_js_syntax(src_dir, patches, node_path)
        if failures:
            for rel, err in failures:
                logger.error("Invalid JavaScript after patching %s:\n%s", rel, err)
            raise BlitzCLIError(
                "Patched source failed syntax validation",
                detail=f"{len(failures)} file(s) would not load",
            )

        # Let the native verifier accept the repacked ASAR. Patch the
        # resources copy and any cached copy Blitz may load instead.
        patch_core(paths.blitz_core_node)
        cached_changed = patch_cached_cores(cached_core_paths())
        if cached_changed:
            logger.info("Patched %d cached native module(s)", cached_changed)

        # Blitz 3.0.42 validates blitz_core.node's SHA-256 in JavaScript before
        # loading it. Refresh the manifest so the patched module stays intact.
        update_native_hash_manifest(src_dir, paths.blitz_core_node)

        # Newer Electron builds enable embedded ASAR integrity validation and
        # exit before JavaScript runs if the repacked archive's header differs.
        patch_integrity_fuse(exe_path if exe_path is not None else _executable_path(paths))

        repack_asar(
            src_dir,
            paths.asar,
            unpack_glob,
            npx_path,
            expected_unpacked=unpacked,
        )


def _restore_pristine_files(
    paths: BlitzPlatformPaths,
    pristine: Path,
    core_pristine: Optional[Path],
    exe_path: Optional[Path] = None,
) -> None:
    """Put the pristine ASAR and native module back after a failed attempt."""
    logger.error("Restoring pristine app.asar.")
    shutil.copy2(pristine, paths.asar)
    if core_pristine is not None and core_pristine.exists():
        shutil.copy2(core_pristine, paths.blitz_core_node)
        logger.error("Restored pristine %s.", paths.blitz_core_node.name)
        refreshed = sync_cached_cores(paths.blitz_core_node)
        if refreshed:
            logger.error("Restored %d cached native module(s).", refreshed)
    try:
        if restore_integrity_fuse(exe_path if exe_path is not None else _executable_path(paths)):
            logger.error("Restored Electron ASAR integrity fuse.")
    except Exception as exc:  # noqa: BLE001
        logger.error("Could not restore the Electron ASAR integrity fuse: %s", exc)
    _resign_if_macos(paths)
    logger.error("Rollback complete. Blitz will start normally without patches.")


def _run_patch_attempts(
    apply: Callable[[], None],
    restore: Callable[[], None],
    attempts: int = PATCH_ATTEMPTS,
) -> int:
    """Run ``apply`` up to ``attempts`` times, restoring between failures.

    Returns ``0`` on success. After the final failure the normal, unpatched
    state is restored and ``1`` is returned.
    """
    for attempt in range(1, attempts + 1):
        try:
            apply()
            logger.info("Patching complete.")
            return 0
        except Exception as exc:  # noqa: BLE001
            logger.error("Patching attempt %d/%d failed: %s", attempt, attempts, exc)
            try:
                restore()
            except Exception as restore_exc:  # noqa: BLE001
                logger.error("Could not restore pristine files: %s", restore_exc)
            if attempt < attempts:
                logger.warning("Retrying patch attempt %d/%d ...", attempt + 1, attempts)

    logger.error(
        "Patching failed after %d attempts. Blitz will start normally without patches.",
        attempts,
    )
    return 1


def _validate_js_syntax(
    src_dir: Path,
    patches: List,
    node_path: str,
) -> List[tuple]:
    """Run ``node --check`` on each distinct patched .js file."""
    failures: List[tuple] = []
    seen = set()
    for patch in patches:
        rel = patch.file
        if rel in seen:
            continue
        seen.add(rel)
        target = src_dir / rel
        if not target.exists() or target.suffix != ".js":
            continue
        try:
            result = subprocess.run(
                [node_path, "--check", str(target)],
                capture_output=True,
                text=True,
                stdin=subprocess.DEVNULL,
                timeout=60,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            failures.append((rel, str(exc)))
            continue
        if result.returncode != 0:
            failures.append((rel, (result.stderr or result.stdout).strip()))
    return failures


# ── Status, diagnostics, and maintenance ────────────────────────────────────


def _collect_status(config: BlitzCLIConfig) -> Dict[str, Any]:
    info = PlatformInfo.detect()
    paths = resolve_platform_paths(info)

    version: Optional[BlitzVersion] = None
    version_error: Optional[str] = None
    if paths.asar.exists():
        try:
            version = read_blitz_version(paths.asar)
        except Exception as exc:  # noqa: BLE001
            version_error = str(exc)

    native_state: Optional[str] = None
    if paths.blitz_core_node.exists():
        try:
            native_state = core_state(paths.blitz_core_node)
        except Exception as exc:  # noqa: BLE001
            native_state = f"error: {exc}"

    orig_state: Optional[str] = None
    core_orig = backup_path(paths.blitz_core_node)
    if core_orig.exists():
        try:
            orig_state = core_state(core_orig)
        except Exception as exc:  # noqa: BLE001
            orig_state = f"error: {exc}"

    exe_path = blitz_executable(paths)
    fuse_state: Optional[str] = None
    if exe_path is not None:
        try:
            fuse_state = integrity_fuse_state(exe_path)
        except Exception as exc:  # noqa: BLE001
            fuse_state = f"error: {exc}"

    backup_mgr = BackupManager(_backup_dir(paths))
    backups = backup_mgr.list_snapshots()

    return {
        "package": {
            "name": "blitz-unlock",
            "version": __version__,
            "python": sys.version.split()[0],
        },
        "platform": {
            "system": info.system,
            "machine": info.machine,
            "supported": info.system in {"Windows", "Darwin", "Linux"},
        },
        "blitz": {
            "installed": paths.app_dir.exists(),
            "app_dir": str(paths.app_dir),
            "asar": str(paths.asar),
            "asar_exists": paths.asar.exists(),
            "version": str(version) if version else None,
            "version_error": version_error,
            "verified": is_version_supported(version, SUPPORTED_BLITZ_VERSIONS),
            # Kept for JSON compatibility; "verified" is the current name.
            "supported": is_version_supported(version, SUPPORTED_BLITZ_VERSIONS),
            "patched": _asar_has_patch_marker(paths.asar),
            "native": native_state,
            "native_backup": orig_state,
            "executable": str(exe_path) if exe_path else None,
            "asar_integrity_fuse": fuse_state,
        },
        "backups": {
            "directory": str(_backup_dir(paths)),
            "snapshots": backups,
        },
        "config": config_to_dict(config),
    }


def _print_status(data: Dict[str, Any]) -> None:
    package = data["package"]
    platform = data["platform"]
    blitz = data["blitz"]
    backups = data["backups"]
    config = data["config"]

    print(f"blitz-unlock {package['version']}  |  Python {package['python']}")
    print(f"Platform: {platform['system']} ({platform['machine']})")
    print()
    print(f"Blitz installed: {'yes' if blitz['installed'] else 'no'}")
    print(f"Install dir: {blitz['app_dir']}")
    if blitz["asar_exists"]:
        print(f"Blitz version: {blitz['version'] or 'unknown'}")
        verified = blitz.get("verified", blitz["supported"])
        print("Version verified: " + ("yes" if verified else "no (patches are still attempted)"))
        if blitz["patched"] and blitz["native"] == "patched":
            print("Patches: applied")
        elif blitz["patched"]:
            print(f"Patches: partial (native verifier is {blitz['native'] or 'missing'})")
        else:
            print("Patches: not applied")
        print(f"Native verifier: {blitz['native'] or 'missing'}")
        print(f"Native backup: {blitz['native_backup'] or 'missing'}")
        print(f"ASAR integrity fuse: {blitz.get('asar_integrity_fuse') or 'missing'}")
    else:
        print(f"app.asar: missing ({blitz['asar']})")

    print()
    print(f"Backups: {', '.join(backups['snapshots']) if backups['snapshots'] else 'none'}")
    print(f"Config: {config['config_path'] or 'defaults (no file yet)'}")
    if config["enabled_patches"]:
        print(f"Enabled patches: {len(config['enabled_patches'])}")
    if config["disabled_patches"]:
        print(f"Disabled patches: {', '.join(config['disabled_patches'])}")


def run_status(config: BlitzCLIConfig, json_output: bool = False) -> int:
    """Show installation and version status without changing anything."""
    data = _collect_status(config)
    if json_output:
        print(json.dumps(data, indent=2))
    else:
        _print_status(data)
    return 0


def _check_entry(name: str, status: str, detail: str) -> Dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def run_doctor(
    config: BlitzCLIConfig,
    json_output: bool = False,
    offline: bool = False,
) -> int:
    """Run read-only health checks and return non-zero on any hard failure."""
    checks: List[Dict[str, str]] = []

    python_ok = sys.version_info >= (3, 10)
    checks.append(
        _check_entry(
            "Python",
            "PASS" if python_ok else "FAIL",
            f"{sys.version.split()[0]} (requires 3.10+)",
        )
    )

    try:
        data = _collect_status(config)
    except Exception as exc:  # noqa: BLE001
        checks.append(_check_entry("Platform", "FAIL", str(exc)))
        return _finish_doctor(checks, json_output)

    platform = data["platform"]
    blitz = data["blitz"]
    backups = data["backups"]
    paths = resolve_platform_paths(PlatformInfo.detect())

    checks.append(
        _check_entry(
            "Platform",
            "PASS" if platform["supported"] else "FAIL",
            f"{platform['system']} ({platform['machine']})",
        )
    )
    checks.append(
        _check_entry(
            "Blitz installation",
            "PASS" if blitz["installed"] else "FAIL",
            blitz["app_dir"],
        )
    )
    checks.append(
        _check_entry(
            "app.asar",
            "PASS" if blitz["asar_exists"] else "FAIL",
            blitz["asar"],
        )
    )

    if blitz["asar_exists"]:
        version_ok = bool(blitz["version"]) and not blitz["version_error"]
        checks.append(
            _check_entry(
                "Blitz version",
                "PASS" if version_ok else "FAIL",
                blitz["version"] or blitz["version_error"] or "unknown",
            )
        )
        checks.append(
            _check_entry(
                "Patch verification",
                "PASS" if blitz["verified"] else "WARN",
                (
                    f"{blitz['version']} is verified"
                    if blitz["verified"]
                    else (
                        f"{blitz['version'] or 'unknown'} is untested; "
                        "patches are still attempted"
                    )
                ),
            )
        )
        if blitz["patched"]:
            native_ok = blitz["native"] == "patched"
            checks.append(
                _check_entry(
                    "Native verifier",
                    "PASS" if native_ok else "FAIL",
                    f"state={blitz['native'] or 'missing'}",
                )
            )
        else:
            checks.append(
                _check_entry(
                    "Native verifier",
                    "PASS" if blitz["native"] in {None, "pristine"} else "WARN",
                    f"state={blitz['native'] or 'missing'}",
                )
            )

        if blitz["patched"]:
            checks.append(
                _check_entry(
                    "Pristine ASAR backup",
                    (
                        "PASS"
                        if Path(paths.orig_asar).exists()
                        and not _asar_has_patch_marker(paths.orig_asar)
                        else "FAIL"
                    ),
                    str(paths.orig_asar),
                )
            )

    try:
        require_node_tools()
        node_version = _command_version(["node", "--version"])
        checks.append(_check_entry("Node.js", "PASS", node_version))
    except (DependencyError, OSError, subprocess.TimeoutExpired) as exc:
        checks.append(
            _check_entry(
                "Node.js",
                "FAIL" if blitz["installed"] else "WARN",
                f"{exc}. Install Node.js 18+ to patch Blitz.",
            )
        )

    if backups["snapshots"]:
        try:
            changed = BackupManager(Path(backups["directory"])).verify_snapshot("latest")
            checks.append(
                _check_entry(
                    "Latest backup",
                    "FAIL" if changed else "PASS",
                    f"changed or missing: {', '.join(changed)}" if changed else "checksums match",
                )
            )
        except BackupError as exc:
            checks.append(_check_entry("Latest backup", "WARN", str(exc)))
    else:
        checks.append(
            _check_entry(
                "Backups",
                "WARN",
                "No snapshots yet; one is created before the first patch.",
            )
        )

    usage_path = paths.app_dir.parent if paths.app_dir.parent.exists() else Path.home()
    try:
        free = shutil.disk_usage(usage_path).free
        checks.append(
            _check_entry(
                "Disk space",
                "PASS" if free >= DISK_SPACE_WARNING_BYTES else "WARN",
                f"{free / (1024 * 1024):.0f} MB free at {usage_path}",
            )
        )
    except OSError as exc:
        checks.append(_check_entry("Disk space", "WARN", str(exc)))

    if offline:
        checks.append(_check_entry("Blitz update feed", "SKIP", "offline mode"))
    else:
        try:
            update = get_update_info(PlatformInfo.detect())
            feed_version = str(update.version) if update.version else "unknown"
            if update.version and blitz["version"]:
                try:
                    installed = BlitzVersion.parse(str(blitz["version"]))
                    behind = installed < update.version
                except Exception:  # noqa: BLE001
                    behind = False
            else:
                behind = False
            checks.append(
                _check_entry(
                    "Blitz update feed",
                    "WARN" if behind else "PASS",
                    (
                        f"new build available: {feed_version}"
                        if behind
                        else f"latest build: {feed_version}"
                    ),
                )
            )
        except Exception as exc:  # noqa: BLE001
            checks.append(_check_entry("Blitz update feed", "WARN", str(exc)))

    return _finish_doctor(checks, json_output)


def _finish_doctor(checks: List[Dict[str, str]], json_output: bool) -> int:
    failed = any(check["status"] == "FAIL" for check in checks)
    if json_output:
        print(json.dumps({"ok": not failed, "checks": checks}, indent=2))
    else:
        print("=== blitz-unlock doctor ===")
        for check in checks:
            print(f"[{check['status']:4s}] {check['name']}: {check['detail']}")
        print()
        if failed:
            print("Result: attention required. Fix the FAIL items above.")
        else:
            print("Result: healthy. No blocking problems found.")
    return 1 if failed else 0


def _command_version(command: List[str]) -> str:
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        timeout=10,
    )
    output = (result.stdout or result.stderr).strip()
    return output or "installed"


LAUNCH_VERIFY_SECONDS = 10


def check_blitz_launch(
    paths: BlitzPlatformPaths,
    info: PlatformInfo,
    *,
    wait_seconds: float = LAUNCH_VERIFY_SECONDS,
) -> tuple[bool, str]:
    """Launch Blitz and confirm the process survives startup.

    A broken build normally exits within a few seconds. Existing Blitz
    processes are stopped first because Blitz enforces a single-instance lock;
    otherwise a second launch would exit immediately and look like a failure.

    Returns:
        ``(True, detail)`` when the process is still running, otherwise
        ``(False, reason)``.
    """
    executable = blitz_executable(paths)
    if executable is None:
        return False, f"Blitz executable not found under {paths.app_dir}"

    try:
        kill_blitz_processes(info, paths.app_dir)
        time.sleep(1)
    except Exception as exc:  # noqa: BLE001
        logger.debug("Could not stop existing Blitz processes: %s", exc)

    try:
        process = subprocess.Popen(
            [str(executable)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
        )
    except OSError as exc:
        return False, f"could not launch Blitz: {exc}"

    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline and process.poll() is None:
        time.sleep(0.5)

    exit_code = process.poll()
    if exit_code is None:
        return True, f"process {process.pid} is running"
    return False, f"exited immediately with code {exit_code}"


def run_verify(config: BlitzCLIConfig, no_launch: bool = False) -> int:
    """Verify that Blitz can launch after patching."""
    info = PlatformInfo.detect()
    paths = resolve_platform_paths(info)

    print("=== Blitz verification ===")
    print()

    if not paths.app_dir.exists():
        print(f"FAIL: Blitz not installed at {paths.app_dir}")
        return 1
    print(f"OK: Blitz install dir: {paths.app_dir}")

    if not paths.asar.exists():
        print(f"FAIL: app.asar not found at {paths.asar}")
        return 1
    print("OK: app.asar exists")

    backup_dir = _backup_dir(paths)
    snapshots = BackupManager(backup_dir).list_snapshots()
    if snapshots:
        print(f"OK: Backup snapshots: {', '.join(snapshots)}")
    else:
        print("WARN: No backup snapshots found")

    executable = blitz_executable(paths)
    if executable is None:
        print(f"FAIL: Blitz executable not found under {paths.app_dir}")
        return 1

    if no_launch or config.dry_run:
        print(f"OK: Launch skipped; would start {executable}")
        return 0

    print("Launching Blitz to verify it starts...")
    print(f"  {executable}")

    ok, detail = check_blitz_launch(paths, info)
    if ok:
        print(f"OK: Blitz launched successfully ({detail}).")
        return 0

    print(f"FAIL: Blitz did not stay running: {detail}.")
    print("      The patched Blitz may not work correctly.")
    print("      Run: blitz rollback  (to restore original files)")
    return 1


def run_rollback(
    config: BlitzCLIConfig,
    snapshot: str = "latest",
    list_only: bool = False,
) -> int:
    """Roll back Blitz to a backup snapshot."""
    info = PlatformInfo.detect()
    paths = resolve_platform_paths(info)
    manager = BackupManager(_backup_dir(paths))
    snapshots = manager.list_snapshots()

    if list_only:
        if snapshots:
            print("Available snapshots:")
            for name in snapshots:
                print(f"  {name}")
        else:
            print("No backup snapshots found.")
        return 0

    if not snapshots:
        logger.error("No backup snapshots found in %s", _backup_dir(paths))
        return 1
    if snapshot not in snapshots:
        logger.error("Snapshot not found: %s", snapshot)
        logger.info("Available: %s", ", ".join(snapshots))
        return 1

    changed = manager.verify_snapshot(snapshot)
    if changed:
        logger.error("Backup snapshot integrity check failed: %s", ", ".join(changed))
        logger.error("Backup files are corrupted. Cannot roll back safely.")
        return 1

    if config.dry_run:
        logger.info(
            "[dry-run] Would restore snapshot '%s' to %s and refresh cached native modules.",
            snapshot,
            paths.app_dir,
        )
        return 0

    logger.info("Stopping Blitz processes...")
    kill_blitz_processes(info, paths.app_dir)
    logger.info("Restoring files from snapshot '%s'...", snapshot)
    manager.rollback(snapshot_name=snapshot, target_dir=paths.app_dir, verify_first=False)
    refreshed = sync_cached_cores(paths.blitz_core_node)
    if refreshed:
        logger.info("Refreshed %d cached native module(s).", refreshed)
    restore_integrity_fuse(_executable_path(paths))
    _resign_if_macos(paths)
    logger.info("Rollback complete. Relaunch Blitz to use the restored files.")
    return 0


def run_patches(config: BlitzCLIConfig, json_output: bool = False) -> int:
    """List every bundled patch and whether the current config enables it."""
    patches = load_patches(_patches_dir())
    enabled_names = set(config.enabled_patches)
    disabled_names = set(config.disabled_patches)

    rows = []
    for patch in patches:
        if enabled_names:
            enabled = patch.name in enabled_names and patch.name not in disabled_names
        else:
            enabled = patch.name not in disabled_names
        rows.append(
            {
                "name": patch.name,
                "priority": patch.priority,
                "enabled": enabled,
                "description": patch.description,
            }
        )

    if json_output:
        print(json.dumps({"patches": rows}, indent=2))
        return 0

    print(f"{'PATCH':30s} {'ON':3s} {'PRI':4s} DESCRIPTION")
    for row in rows:
        state = "yes" if row["enabled"] else "no"
        print(f"{row['name']:30s} {state:3s} {row['priority']:>4d} {row['description']}")
    print()
    print(f"Recommended enabled: {', '.join(RECOMMENDED_ENABLED_PATCHES)}")
    print(f"Recommended disabled: {', '.join(RECOMMENDED_DISABLED_PATCHES)}")
    return 0


def run_config(
    config: BlitzCLIConfig,
    write_recommended: bool = False,
    show_path: bool = False,
    json_output: bool = False,
) -> int:
    """Show effective configuration or write the recommended patch set."""
    if show_path and not write_recommended and not json_output:
        print(config.config_path or default_config_path())
        return 0

    if write_recommended:
        target = config.config_path or default_config_path()
        if config.dry_run:
            logger.info("[dry-run] Would write recommended configuration to %s", target)
            return 0
        changed, backup = write_recommended_config(target)
        if json_output:
            print(
                json.dumps(
                    {
                        "path": str(target),
                        "changed": changed,
                        "backup": str(backup) if backup else None,
                    },
                    indent=2,
                )
            )
        elif changed:
            print(f"Updated configuration: {target}")
            if backup:
                print(f"Previous version saved as: {backup}")
        else:
            print(f"Configuration is already current: {target}")
        return 0

    data = config_to_dict(config)
    if json_output:
        print(json.dumps(data, indent=2))
        return 0

    print(f"Config: {data['config_path'] or 'defaults (no file yet)'}")
    for key in ("dry_run", "verbose", "quiet", "force", "no_backup", "verify_downloads"):
        print(f"{key}: {data[key]}")
    print(f"enabled_patches: {', '.join(data['enabled_patches']) or '(all)'}")
    print(f"disabled_patches: {', '.join(data['disabled_patches']) or '(none)'}")
    return 0


def run_self_update(json_output: bool = False) -> int:
    """Check GitHub for a newer release without executing remote code."""
    url = f"https://api.github.com/repos/{REPO}/releases/latest"
    try:
        response = requests.get(
            url,
            timeout=(10, 20),
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": f"blitz-unlock/{__version__}",
            },
        )
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError) as exc:
        logger.error("Could not check for updates: %s", exc)
        return 1

    tag = str(payload.get("tag_name") or "").lstrip("v")
    html_url = str(payload.get("html_url") or RELEASES_URL)
    latest = tag or "unknown"
    update_available = False
    try:
        from packaging.version import InvalidVersion, Version

        update_available = Version(latest) > Version(__version__)
    except (InvalidVersion, TypeError):
        logger.warning("Could not compare versions (%s vs %s).", __version__, latest)

    if json_output:
        print(
            json.dumps(
                {
                    "current": __version__,
                    "latest": latest,
                    "update_available": update_available,
                    "url": html_url,
                },
                indent=2,
            )
        )
        return 0

    print(f"Installed: blitz-unlock {__version__}")
    print(f"Latest release: {latest}")
    if update_available:
        print()
        print("A newer release is available.")
        if sys.platform == "win32":
            print(f"Download and run: {LATEST_INSTALLER_URL}")
        else:
            print(f"Download: {html_url}")
            print("Then reinstall with the wheel or the source installer.")
    else:
        print("You are up to date.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
