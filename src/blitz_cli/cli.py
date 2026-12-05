"""Command-line interface for blitz-cli.

Provides the ``blitz`` entry point with subcommands:
  blitz              download, install, and patch Blitz (safe update)
  blitz upgrade      install the latest Blitz, then patch or stay normal
  blitz install      download and install Blitz (no patching)
  blitz patch        patch an existing Blitz installation
  blitz patch <file> install from a local file, then patch
  blitz update       update blitz-cli itself
  blitz rollback     roll back to the last backup snapshot
  blitz status       show installation and version status
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, List, Optional

from . import __version__
from .asar import (
    derive_unpack_glob,
    extract_asar,
    parse_asar_header,
    repack_asar,
    require_node_tools,
)
from .backup import BackupManager
from .config import BlitzCLIConfig, load_config
from .exceptions import BlitzCLIError
from .hashes import sha256_file
from .installer import (
    download_installer,
    get_installer_url,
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
)
from .patch_engine import apply_all_patches, load_patches
from .platform import (
    BlitzPlatformPaths,
    PlatformInfo,
    kill_blitz_processes,
    resolve_platform_paths,
)
from .version import BlitzVersion, is_version_supported, read_blitz_version

logger = get_logger()

# Blitz versions known to be compatible with the included patches.
SUPPORTED_BLITZ_VERSIONS = ["3.0.35"]

# Marker embedded in every patched source file. Used to detect an already-patched
# ASAR so we never mistake a patched build for a pristine backup.
PATCH_MARKER = b"blitz-unlock:"

# Files to back up before patching (attribute names on BlitzPlatformPaths).
BACKUP_FILES_ATTRS = [
    "asar",
    "index_node",
    "blitz_core_node",
]

# Update/patch retry policy. A transient failure gets one more attempt; after
# that the install is left in its normal, unpatched state.
PATCH_ATTEMPTS = 2
INSTALL_ATTEMPTS = 2


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="blitz",
        description="Customization tool for the Blitz desktop client.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Path to a YAML/TOML configuration file",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be done without making changes",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable debug logging",
    )
    parser.add_argument(
        "--no-backup",
        action="store_true",
        help="Skip creating a backup before patching",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Try patching an unsupported Blitz version (still all-or-nothing)",
    )
    parser.add_argument(
        "--strict-versions",
        action="store_true",
        help="Kept for compatibility; unsupported versions are rejected by default",
    )
    parser.add_argument(
        "--list-patches",
        action="store_true",
        help="List available patches and exit",
    )
    parser.add_argument(
        "command",
        nargs="?",
        choices=(
            "install",
            "patch",
            "upgrade",
            "update",
            "rollback",
            "status",
            "verify",
        ),
        help="Command to run",
    )
    parser.add_argument(
        "installer",
        nargs="?",
        type=Path,
        default=None,
        help="Path to a local Blitz installer (for 'patch' or 'upgrade')",
    )
    return parser


def resolve_config(argv: List[str]) -> BlitzCLIConfig:
    """Parse CLI flags that affect config and load configuration."""
    # Quick parse of known flags before full parsing.
    config_path = None
    dry_run = False
    verbose = False
    no_backup = False
    force = False
    strict_versions = False
    args = list(argv)
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--config" and i + 1 < len(args):
            config_path = Path(args[i + 1])
            i += 2
        elif a == "--dry-run":
            dry_run = True
            i += 1
        elif a == "--verbose":
            verbose = True
            i += 1
        elif a == "--no-backup":
            no_backup = True
            i += 1
        elif a == "--force":
            force = True
            i += 1
        elif a == "--strict-versions":
            strict_versions = True
            i += 1
        elif a == "--list-patches":
            i += 1
        else:
            i += 1

    config = load_config(config_path)
    if dry_run:
        config.dry_run = True
    if verbose:
        config.verbose = True
    if no_backup:
        config.no_backup = True
    if force:
        config.force = True
    if strict_versions:
        config.strict_versions = True
    return config


def main(argv: Optional[List[str]] = None) -> int:
    """Entry point for the ``blitz`` console script.

    Returns:
        Process exit code (0 = success, non-zero = failure).
    """
    if argv is None:
        argv = sys.argv[1:]

    parser = build_arg_parser()
    args = parser.parse_args(argv)

    config = resolve_config(argv)
    setup_logging(
        level=10 if config.verbose else 20,
        log_file=None,
    )

    try:
        # --list-patches works with or without a command.
        if args.list_patches:
            patches_dir = Path(__file__).resolve().parent / "patches"
            patches = load_patches(patches_dir)
            print("Available patches:")
            for p in patches:
                print(f"  {p.name:30s} priority={p.priority:3d}  {p.description}")
            return 0

        if args.command is None:
            # Default: safe update — install, patch twice, fall back to normal.
            return run_full_flow(config, args.installer)
        if args.command == "install":
            return run_install_only(config, args.installer)
        if args.command == "patch":
            return run_patch_only(config, args.installer)
        if args.command == "upgrade":
            return run_upgrade(config, args.installer)
        if args.command == "update":
            return run_self_update(config)
        if args.command == "rollback":
            return run_rollback(config)
        if args.command == "status":
            return run_status(config)
        if args.command == "verify":
            return run_verify(config)
        parser.error(f"Unknown command: {args.command}")
    except BlitzCLIError as exc:
        logger.error("Error: %s", exc)
        if exc.detail:
            logger.error("Detail: %s", exc.detail)
        return 1
    except Exception as exc:  # noqa: BLE001
        logger.error("Unexpected error: %s", exc)
        if config.verbose:
            logger.exception("Full traceback:")
        return 1


# ── Command flows ──────────────────────────────────────────────────────────


def run_full_flow(config: BlitzCLIConfig, installer: Optional[Path]) -> int:
    """Download, install, and safely patch Blitz (default command)."""
    return run_upgrade(config, installer)


def _install_from_installer(
    config: BlitzCLIConfig,
    info: PlatformInfo,
    paths: BlitzPlatformPaths,
    installer: Path,
) -> None:
    """Install a Blitz build and wait until its ASAR is available."""
    if info.system == "Darwin":
        # macOS .dmg cannot be executed directly — mount and copy instead.
        install_macos_dmg(installer, paths.app_dir)
        wait_for_asar(paths)
        resign_macos_app(paths.app_dir)
    else:
        install_blitz(installer, info, config)
        wait_for_asar(paths)


def _read_installed_version(paths: BlitzPlatformPaths) -> Optional[BlitzVersion]:
    """Read the installed Blitz version, returning ``None`` on failure."""
    try:
        if paths.asar.exists():
            return read_blitz_version(paths.asar)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not detect Blitz version: %s", exc)
    return None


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
    files = [f for f in files if f.exists()]
    if not files:
        return

    backup_dir = paths.app_dir.parent / ".blitz-cli-backups"
    try:
        BackupManager(backup_dir).create_snapshot(
            files,
            blitz_version=str(version) if version else None,
            platform=f"{info.system} {info.machine}",
            snapshot_name="pre-update",
            base_dir=paths.app_dir,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not create a pre-update backup: %s", exc)


def _restore_pre_update_snapshot(
    config: BlitzCLIConfig,
    paths: BlitzPlatformPaths,
    info: PlatformInfo,
) -> bool:
    """Restore the files snapshotted before an update, if possible."""
    if config.no_backup:
        return False

    backup_dir = paths.app_dir.parent / ".blitz-cli-backups"
    manager = BackupManager(backup_dir)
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
    except Exception as exc:  # noqa: BLE001
        logger.error("Could not restore the pre-update backup: %s", exc)
        return False
    return True


def _ensure_normal_install(paths: BlitzPlatformPaths) -> bool:
    """Best-effort restore of unpatched files so Blitz runs normally.

    Never copies a pristine backup from a different Blitz version over the live
    build. Returns ``True`` if anything was restored.
    """
    restored = False

    try:
        if paths.asar.exists() and _asar_has_patch_marker(paths.asar):
            if paths.orig_asar.exists():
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

    return restored


def run_upgrade(config: BlitzCLIConfig, installer: Optional[Path]) -> int:
    """Install the latest Blitz, then patch it or leave it running normally.

    This works from a patched or unpatched install. The installer always runs
    before patching, so a new build is accepted even when its source anchors are
    not supported yet. After installation, patching gets two attempts; if both
    fail, the pristine files are restored and Blitz stays on the new build,
    unpatched. A failed installer is retried once and then the previous files
    are restored.
    """
    info = PlatformInfo.detect()
    paths = resolve_platform_paths(info)

    logger.info("Platform: %s (%s)", info.system, info.machine)
    logger.info("Blitz install dir: %s", paths.app_dir)

    current_version = _read_installed_version(paths)
    latest_version: Optional[BlitzVersion] = None
    installer_path = installer

    if installer_path is None:
        latest_version, url = get_update_info(info)
        if (
            current_version is not None
            and latest_version is not None
            and not (current_version < latest_version)
        ):
            logger.info(
                "Blitz %s is already the latest published build; patching without " "reinstalling.",
                current_version,
            )
            if config.dry_run:
                logger.info(
                    "[dry-run] Would patch the installed Blitz %s in place " "(up to %d attempts).",
                    current_version,
                    PATCH_ATTEMPTS,
                )
                return 0
        else:
            if latest_version is not None:
                logger.info("Latest published Blitz build: %s", latest_version)
            if config.dry_run:
                logger.info(
                    "[dry-run] Would download %s, install Blitz %s, and patch it "
                    "(up to %d attempts).",
                    url,
                    latest_version or "latest",
                    PATCH_ATTEMPTS,
                )
                return 0
            installer_path = download_installer(url, config)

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
                _install_from_installer(config, info, paths, installer_path)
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

    if not is_version_supported(version, SUPPORTED_BLITZ_VERSIONS) and not config.force:
        _ensure_normal_install(paths)
        logger.warning(
            "Blitz %s is installed. blitz-unlock %s does not support this build yet, "
            "so no patches were applied. Blitz will run normally.",
            version or "unknown",
            __version__,
        )
        return 0

    try:
        result = run_patch_on_installed(config, paths, info)
    except Exception as exc:  # noqa: BLE001
        logger.error("Patching failed: %s", exc)
        result = 1

    if result != 0:
        _ensure_normal_install(paths)
        logger.warning(
            "Blitz %s was updated, but the patches could not be applied. "
            "Blitz will run normally without patches.",
            version or "unknown",
        )
        return 0

    logger.info("Blitz %s is updated and patched.", version)
    return 0


def run_install_only(config: BlitzCLIConfig, installer: Optional[Path]) -> int:
    """Download and install Blitz without patching."""
    info = PlatformInfo.detect()
    paths = resolve_platform_paths(info)

    if installer is None:
        url = get_installer_url(info)
        if config.dry_run:
            logger.info("[dry-run] Would download %s and install Blitz.", url)
            return 0
        installer_path = download_installer(url, config)
    else:
        installer_path = installer

    _install_from_installer(config, info, paths, installer_path)

    logger.info("Blitz installed (no patching).")
    return 0


def run_patch_only(config: BlitzCLIConfig, installer: Optional[Path]) -> int:
    """Patch an existing Blitz installation, optionally reinstalling first."""
    info = PlatformInfo.detect()
    paths = resolve_platform_paths(info)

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

    return run_patch_on_installed(config, paths, info)


def run_patch_on_installed(
    config: BlitzCLIConfig,
    paths: BlitzPlatformPaths,
    info: PlatformInfo,
) -> int:
    """Core patching logic against an installed Blitz.

    Ordering matters for safety:

    1. Establish a pristine ``app.asar.orig`` (never a patched build).
    2. Restore the live ``app.asar`` from it, so the backup is pristine.
    3. Back up the pristine files.
    4. Extract, patch, and **syntax-check** the result with ``node --check``.
    5. Only then repack over the live ``app.asar``.

    A failing patch or invalid JavaScript aborts before the live ASAR is
    touched, so a bad patch can never leave Blitz unlaunchable.
    """
    if not paths.asar.exists():
        logger.error("Blitz app.asar not found at %s", paths.asar)
        return 1

    # Version detection.
    version: Optional[BlitzVersion] = None
    try:
        version = read_blitz_version(paths.asar)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not detect Blitz version: %s", exc)
    if version:
        logger.info("Detected Blitz version: %s", version)
    else:
        logger.warning("Could not detect Blitz version")

    if not is_version_supported(version, SUPPORTED_BLITZ_VERSIONS):
        supported = ", ".join(SUPPORTED_BLITZ_VERSIONS)
        if not config.force:
            logger.error(
                "Blitz %s is not supported by blitz-unlock %s (supported: %s).",
                version or "unknown",
                __version__,
                supported,
            )
            logger.error("No patch files were changed. Blitz will start normally without patches.")
            logger.error(
                "Update blitz-unlock when this build is supported, or use --force "
                "only after verifying the patch anchors yourself."
            )
            return 1
        logger.warning(
            "Blitz %s is not in the supported list (%s); trying anyway because "
            "--force was given. Any failed patch aborts the whole run.",
            version or "unknown",
            supported,
        )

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
    backup_dir = paths.app_dir.parent / ".blitz-cli-backups"
    backup_mgr = BackupManager(backup_dir)
    if not config.no_backup:
        files_to_backup = [getattr(paths, a) for a in BACKUP_FILES_ATTRS]
        files_to_backup = [f for f in files_to_backup if f.exists()]
        if files_to_backup:
            backup_mgr.create_snapshot(
                files_to_backup,
                blitz_version=str(version) if version else None,
                platform=f"{info.system} {info.machine}",
                snapshot_name="latest",
                base_dir=paths.app_dir,
            )

    # Load patches.
    patches_dir = Path(__file__).resolve().parent.parent / "patches"
    if not patches_dir.exists():
        patches_dir = Path(__file__).resolve().parent / "patches"
    patches = load_patches(patches_dir)

    # Filter by enabled/disabled config.
    if config.enabled_patches:
        patches = [p for p in patches if p.name in config.enabled_patches]
    if config.disabled_patches:
        patches = [p for p in patches if p.name not in config.disabled_patches]

    if not patches:
        logger.info("No patches enabled — skipping source patching.")
        return 0

    # Extract, patch, validate, repack.
    node_path, npm_path, npx_path = require_node_tools()

    all_files, unpacked = parse_asar_header(paths.asar)
    unpack_glob = derive_unpack_glob(all_files, unpacked)

    return _run_patch_attempts(
        lambda: _apply_patches_and_repack(
            paths,
            patches,
            node_path,
            npm_path,
            npx_path,
            unpack_glob,
            unpacked,
        ),
        lambda: _restore_pristine_files(paths, pristine, core_pristine),
    )


def _apply_patches_and_repack(
    paths: BlitzPlatformPaths,
    patches: List,
    node_path: str,
    npm_path: str,
    npx_path: str,
    unpack_glob: str,
    unpacked: set,
) -> None:
    """Apply all patches to a temporary extraction and repack the live ASAR.

    Raises on the first failure, before or during the live replacement. Callers
    restore the pristine files in that case.
    """
    with tempfile.TemporaryDirectory(prefix="blitz-asar-") as tmp:
        src_dir = Path(tmp) / "asar-src"
        extract_asar(paths.asar, src_dir, node_path, npx_path)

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

        repack_asar(
            src_dir,
            paths.asar,
            unpack_glob,
            node_path,
            npm_path,
            npx_path,
            preserve_unpacked=True,
        )

        # Guard against a repack that drops the ASAR "unpacked" flags.
        # Native modules would then be packed into the archive and
        # Electron would try to load them from a temp directory without
        # their dependent DLLs, crashing on startup.
        _, repacked_unpacked = parse_asar_header(paths.asar)
        if repacked_unpacked != unpacked:
            missing = sorted(unpacked - repacked_unpacked)
            raise BlitzCLIError(
                "Repacked ASAR lost unpacked-file flags",
                detail=(
                    f"{len(missing)} native file(s) would be packed, e.g. " + ", ".join(missing[:3])
                ),
            )


def _restore_pristine_files(
    paths: BlitzPlatformPaths,
    pristine: Path,
    core_pristine: Optional[Path],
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


def _asar_has_patch_marker(asar_path: Path) -> bool:
    """Return True if the ASAR contains a blitz-unlock patch marker."""
    try:
        with asar_path.open("rb") as f:
            data = f.read()
    except OSError:
        return False
    return PATCH_MARKER in data


def _ensure_pristine(paths: BlitzPlatformPaths) -> Optional[Path]:
    """Ensure a pristine ``app.asar.orig`` exists and restore the live ASAR.

    Returns the pristine path, or ``None`` if the live ASAR is already patched
    and no pristine backup is available (meaning we cannot safely proceed).
    """
    if paths.orig_asar.exists():
        live_version: Optional[BlitzVersion] = None
        orig_version: Optional[BlitzVersion] = None
        try:
            live_version = read_blitz_version(paths.asar)
        except Exception:  # noqa: BLE001
            pass
        try:
            orig_version = read_blitz_version(paths.orig_asar)
        except Exception:  # noqa: BLE001
            pass

        if live_version is not None and orig_version is not None and live_version != orig_version:
            # A Blitz update replaced app.asar but left the pristine copy from
            # the previous build. Never downgrade the live build to stale files.
            if _asar_has_patch_marker(paths.asar):
                logger.error(
                    "Live app.asar is Blitz %s but the pristine backup is %s. "
                    "The patched build cannot be recovered automatically.",
                    live_version,
                    orig_version,
                )
                return None
            shutil.copy2(paths.asar, paths.orig_asar)
            logger.info(
                "Blitz %s detected; refreshed pristine app.asar.orig (was %s).",
                live_version,
                orig_version,
            )
            return paths.orig_asar

        # Same build: restore the known-pristine copy over any previous patch.
        if sha256_file(paths.orig_asar) != sha256_file(paths.asar):
            shutil.copy2(paths.orig_asar, paths.asar)
            logger.info("Restored app.asar from pristine backup")
        return paths.orig_asar

    if _asar_has_patch_marker(paths.asar):
        return None

    shutil.copy2(paths.asar, paths.orig_asar)
    logger.info("Saved pristine app.asar backup")
    return paths.orig_asar


def _validate_js_syntax(
    src_dir: Path,
    patches: List,
    node_path: str,
) -> List[tuple]:
    """Run ``node --check`` on each distinct patched .js file.

    Returns a list of (relative_path, error_output) for files that fail.
    """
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
            )
        except OSError as exc:
            failures.append((rel, str(exc)))
            continue
        if result.returncode != 0:
            failures.append((rel, (result.stderr or result.stdout).strip()))
    return failures


def run_self_update(config: BlitzCLIConfig) -> int:
    """Update blitz-cli itself from GitHub (placeholder — needs signed releases)."""
    logger.warning(
        "Self-update is disabled in this release. "
        "Reinstall blitz-cli from the official source to update.",
    )
    logger.info("Current version: %s", __version__)
    return 0


def run_rollback(config: BlitzCLIConfig) -> int:
    """Roll back Blitz to the last backup snapshot."""
    info = PlatformInfo.detect()
    paths = resolve_platform_paths(info)

    print(f"Blitz install dir: {paths.app_dir}")
    print(f"app.asar exists: {paths.asar.exists()}")

    backup_dir = paths.app_dir.parent / ".blitz-cli-backups"
    print(f"Backup dir: {backup_dir}")
    print(f"Backup dir exists: {backup_dir.exists()}")

    backup_mgr = BackupManager(backup_dir)

    snapshots = backup_mgr.list_snapshots()
    print(f"Available snapshots: {snapshots if snapshots else 'none'}")

    if not snapshots:
        logger.error("No backup snapshots found in %s", backup_dir)
        print("Nothing to roll back. Blitz files may already be original.")
        return 1

    snapshot = "latest"
    if snapshot not in snapshots:
        logger.error("'latest' snapshot not found")
        print(f"Available: {', '.join(snapshots)}")
        return 1

    # Verify before rollback.
    changed = backup_mgr.verify_snapshot(snapshot)
    if changed:
        logger.error("Backup snapshot integrity check failed: %s", ", ".join(changed))
        print("Backup files are corrupted. Cannot roll back safely.")
        return 1

    # Kill Blitz before restoring files.
    print("Stopping Blitz processes...")
    kill_blitz_processes(info, paths.app_dir)

    # Restore files.
    print("Restoring original files from backup...")
    backup_mgr.rollback(snapshot_name=snapshot, target_dir=paths.app_dir, verify_first=False)
    refreshed = sync_cached_cores(paths.blitz_core_node)
    if refreshed:
        print(f"Refreshed {refreshed} cached native module(s).")
    logger.info("Rollback complete. Relaunch Blitz to use the restored files.")
    print("Rollback complete. Relaunch Blitz to use the restored files.")
    return 0


def run_status(config: BlitzCLIConfig) -> int:
    """Show installation and version status."""
    info = PlatformInfo.detect()
    paths = resolve_platform_paths(info)

    print(f"Platform: {info.system} ({info.machine})")
    print(f"Blitz install dir: {paths.app_dir}")
    print(f"Blitz installed: {paths.app_dir.exists()}")
    print(f"app.asar exists: {paths.asar.exists()}")

    if paths.asar.exists():
        try:
            version = read_blitz_version(paths.asar)
            print(f"Blitz version: {version or 'unknown'}")
        except Exception as exc:  # noqa: BLE001
            print(f"Blitz version: error reading ({exc})")

    if paths.blitz_core_node.exists():
        try:
            print(f"Native tamper check: {core_state(paths.blitz_core_node)}")
        except Exception as exc:  # noqa: BLE001
            print(f"Native tamper check: error reading ({exc})")

    backup_dir = paths.app_dir.parent / ".blitz-cli-backups"
    if backup_dir.exists():
        snapshots = BackupManager(backup_dir).list_snapshots()
        print(f"Backup snapshots: {', '.join(snapshots) if snapshots else 'none'}")
    else:
        print("Backup snapshots: none")

    return 0


def run_verify(config: BlitzCLIConfig) -> int:
    """Verify that Blitz can launch after patching."""
    info = PlatformInfo.detect()
    paths = resolve_platform_paths(info)

    print("=== Blitz Verification ===")
    print()

    # Check installation.
    if not paths.app_dir.exists():
        print(f"FAIL: Blitz not installed at {paths.app_dir}")
        return 1
    print(f"OK: Blitz install dir: {paths.app_dir}")

    if not paths.asar.exists():
        print(f"FAIL: app.asar not found at {paths.asar}")
        return 1
    print("OK: app.asar exists")

    # Check backup snapshots.
    backup_dir = paths.app_dir.parent / ".blitz-cli-backups"
    if backup_dir.exists():
        snapshots = BackupManager(backup_dir).list_snapshots()
        if snapshots:
            print(f"OK: Backup snapshots: {', '.join(snapshots)}")
        else:
            print("WARN: No backup snapshots found")
    else:
        print("WARN: No backup directory found")

    # Try to launch Blitz.exe.
    blitz_exe = paths.app_dir / "Blitz.exe"
    if not blitz_exe.exists():
        print(f"WARN: Blitz.exe not found at {blitz_exe}")
        print("      Cannot auto-launch to verify.")
        return 0

    print("Launching Blitz.exe to verify it starts...")
    print(f"  {blitz_exe}")

    # Blitz enforces a single-instance lock; a second launch exits immediately.
    # Stop any running instance so the test measures a real cold start.
    try:
        kill_blitz_processes(info, paths.app_dir)
        time.sleep(1)
    except Exception:  # noqa: BLE001
        pass

    try:
        proc = subprocess.Popen(
            [str(blitz_exe)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
        )
    except Exception as exc:
        print(f"FAIL: Could not launch Blitz.exe: {exc}")
        return 1

    # Wait up to ~10 seconds: a broken build usually exits within a few seconds.
    deadline = time.time() + 10
    while time.time() < deadline and proc.poll() is None:
        time.sleep(0.5)

    # Check if process is still running.
    if proc.poll() is None:
        print("OK: Blitz launched successfully (process is running).")
        # Leave it running so the user can confirm the UI, but report PID.
        print(f"      Blitz PID: {proc.pid}")
        return 0
    else:
        exit_code = proc.poll()
        print(f"FAIL: Blitz exited immediately with code {exit_code}.")
        print("      The patched Blitz may not work correctly.")
        print("      Run: blitz rollback  (to restore original files)")
        return 1


if __name__ == "__main__":
    sys.exit(main())
