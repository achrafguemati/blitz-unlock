"""Platform abstraction for Blitz installation paths and commands.

Resolves Blitz install locations, asar paths, binary paths, and platform
specific commands (installer execution, process killing, code signing).
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, cast

from .exceptions import DependencyError, PlatformError
from .logging import get_logger

logger = get_logger()

BLITZ_DIR_ENV = "BLITZ_CLI_BLITZ_DIR"


@dataclass(frozen=True)
class PlatformInfo:
    """Detected platform characteristics."""

    system: str  # "Windows", "Darwin", "Linux"
    machine: str  # "x86_64", "AMD64", "arm64", "aarch64", ...
    is_64bit: bool
    is_arm64: bool

    @classmethod
    def detect(cls) -> "PlatformInfo":
        system = platform.system()
        machine = platform.machine().lower()
        is_64bit = platform.architecture()[0] == "64bit"
        is_arm64 = machine in ("arm64", "aarch64")
        return cls(
            system=system,
            machine=machine,
            is_64bit=is_64bit,
            is_arm64=is_arm64,
        )


@dataclass(frozen=True)
class BlitzPlatformPaths:
    """Resolved Blitz paths for the current platform."""

    app_dir: Path
    asar: Path
    orig_asar: Path
    unpacked_dir: Path
    binaries_dir: Path
    index_node: Path
    blitz_core_node: Path
    installer_ext: str


def _has_asar(path: Path) -> bool:
    return (path / "resources" / "app.asar").exists()


def _windows_registry_candidates() -> list[Path]:
    """Return Blitz install paths recorded by the Windows uninstaller."""
    if platform.system() != "Windows":  # pragma: no cover - platform-specific
        return []

    try:
        import winreg
    except ImportError:  # pragma: no cover - Windows always has winreg
        return []

    # typeshed only exposes winreg's constants on Windows; casting keeps the
    # Windows-only block type-checkable when CI runs mypy on Linux/macOS.
    registry = cast(Any, winreg)
    candidates: list[Path] = []
    uninstall_root = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
    for hive in (registry.HKEY_CURRENT_USER, registry.HKEY_LOCAL_MACHINE):
        for view_flag in (registry.KEY_WOW64_64KEY, registry.KEY_WOW64_32KEY):
            try:
                root = registry.OpenKey(hive, uninstall_root, 0, registry.KEY_READ | view_flag)
            except OSError:
                continue
            try:
                index = 0
                while True:
                    try:
                        subkey_name = registry.EnumKey(root, index)
                    except OSError:
                        break
                    index += 1
                    try:
                        with registry.OpenKey(root, subkey_name) as subkey:
                            display_name = str(
                                registry.QueryValueEx(subkey, "DisplayName")[0] or ""
                            )
                            if "blitz" not in display_name.lower():
                                continue
                            install_location = registry.QueryValueEx(subkey, "InstallLocation")[0]
                            if install_location:
                                candidates.append(Path(str(install_location)))
                            display_icon = registry.QueryValueEx(subkey, "DisplayIcon")[0]
                            if display_icon:
                                icon_path = Path(str(display_icon).strip('"').split(",")[0])
                                candidates.append(icon_path.parent)
                    except OSError:
                        continue
            finally:
                root.Close()
    return candidates


def _windows_candidates() -> list[Path]:
    local_app_data = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    program_files = Path(os.environ.get("ProgramFiles", "C:/Program Files"))
    program_files_x86 = Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)"))
    candidates = [
        local_app_data / "Programs" / "Blitz",
        local_app_data / "Blitz",
        program_files / "Blitz",
        program_files_x86 / "Blitz",
        Path("C:/Blitz"),
        Path("C:/Program Files/Blitz"),
        Path("C:/Program Files (x86)/Blitz"),
    ]
    candidates.extend(_windows_registry_candidates())
    return candidates


def _pick_app_dir(candidates: list[Path], has_asar: bool = True) -> Path:
    for candidate in candidates:
        if candidate.exists() and (not has_asar or _has_asar(candidate)):
            return candidate
    return candidates[0]


def _paths_for(app_dir: Path, system: str) -> BlitzPlatformPaths:
    if system == "Darwin":
        resources = app_dir / "Contents" / "Resources"
        # Verified against the official Blitz 3.0.35 universal build: the
        # native verifier ships at Contents/Resources/binaries/blitz_core.node.
        # Contents/Frameworks only holds Electron helpers, not Blitz modules.
        binaries = resources / "binaries"
        installer_ext = ".dmg"
    else:
        resources = app_dir / "resources"
        binaries = resources / "binaries"
        installer_ext = ".exe" if system == "Windows" else ".deb"

    return BlitzPlatformPaths(
        app_dir=app_dir,
        asar=resources / "app.asar",
        orig_asar=resources / "app.asar.orig",
        unpacked_dir=resources / "app.asar.unpacked",
        binaries_dir=binaries,
        index_node=binaries / "index.node",
        blitz_core_node=binaries / "blitz_core.node",
        installer_ext=installer_ext,
    )


def resolve_platform_paths(info: PlatformInfo) -> BlitzPlatformPaths:
    """Return Blitz installation paths for the detected platform.

    An explicit ``BLITZ_CLI_BLITZ_DIR`` always wins, which is useful for
    portable installs and for testing.  Otherwise common install locations and
    the Windows uninstall registry are checked.

    Raises:
        PlatformError: If the platform is not supported.
    """
    override = os.environ.get(BLITZ_DIR_ENV)
    if override:
        return _paths_for(Path(override).expanduser(), info.system)

    if info.system == "Windows":
        app_dir = _pick_app_dir(_windows_candidates())
        return _paths_for(app_dir, "Windows")

    if info.system == "Darwin":
        app_dir = _pick_app_dir(
            [Path("/Applications/Blitz.app"), Path.home() / "Applications" / "Blitz.app"]
        )
        return _paths_for(app_dir, "Darwin")

    if info.system == "Linux":
        app_dir = _pick_app_dir(
            [
                Path("/opt/Blitz"),
                Path("/usr/lib/blitz"),
                Path("/usr/share/blitz"),
                Path.home() / ".local" / "share" / "blitz",
            ]
        )
        return _paths_for(app_dir, "Linux")

    raise PlatformError(
        f"Unsupported platform: {info.system}",
        detail="blitz-unlock supports Windows, macOS (Darwin), and Linux",
    )


def blitz_executable(paths: BlitzPlatformPaths) -> Optional[Path]:
    """Return the launchable Blitz executable for the current platform."""
    candidates = {
        "Windows": [paths.app_dir / "Blitz.exe"],
        "Darwin": [paths.app_dir / "Contents" / "MacOS" / "Blitz"],
        "Linux": [paths.app_dir / "blitz", paths.app_dir / "Blitz"],
    }
    for candidate in candidates.get(platform.system(), []):
        if candidate.exists():
            return candidate
    return None


def require_command(name: str) -> str:
    """Return the path to an external command, or raise DependencyError."""
    path = shutil.which(name)
    if path is None:
        raise DependencyError(
            f"Required command not found: {name}",
            detail=f"Install {name} and ensure it is on PATH",
        )
    return path


def kill_blitz_processes(info: PlatformInfo, app_dir: Optional[Path] = None) -> None:
    """Best-effort termination of running Blitz processes.

    Failures are logged but not raised — the caller decides how to handle
    locked files.

    On Windows the CLI entry point is itself named ``blitz.exe`` (console
    scripts are case-insensitive image names), so name-based ``taskkill``
    would kill the patcher. When *app_dir* is provided, only processes whose
    executable path matches the Blitz install are terminated.
    """
    if info.system == "Windows":
        if app_dir is not None:
            exe_path = str((app_dir / "Blitz.exe").resolve())
            script = (
                "$target = $env:BLITZ_KILL_EXE; "
                "$procs = Get-CimInstance Win32_Process -Filter \"Name='Blitz.exe'\" | "
                "Where-Object { $_.ExecutablePath -eq $target }; "
                "$procs | ForEach-Object { Stop-Process -Id $_.ProcessId -Force "
                "-ErrorAction SilentlyContinue }; "
                "$deadline = (Get-Date).AddSeconds(10); "
                "while ((Get-Date) -lt $deadline) { "
                "  $alive = Get-CimInstance Win32_Process -Filter \"Name='Blitz.exe'\" | "
                "    Where-Object { $_.ExecutablePath -eq $target }; "
                "  if (-not $alive) { break }; "
                "  Start-Sleep -Milliseconds 250 "
                "}"
            )
            env = dict(os.environ, BLITZ_KILL_EXE=exe_path)
            try:
                subprocess.run(
                    [
                        "powershell",
                        "-NoProfile",
                        "-NonInteractive",
                        "-Command",
                        script,
                    ],
                    capture_output=True,
                    stdin=subprocess.DEVNULL,
                    env=env,
                    timeout=20,
                )
            except (OSError, subprocess.TimeoutExpired):
                logger.debug("PowerShell process cleanup failed; trying taskkill")
            return

        # Exclude this process as a fallback when the install path is unknown.
        subprocess.run(
            [
                "taskkill",
                "/F",
                "/IM",
                "Blitz.exe",
                "/T",
                "/FI",
                f"PID ne {os.getpid()}",
            ],
            capture_output=True,
            stdin=subprocess.DEVNULL,
        )
    elif info.system == "Darwin":
        pattern = str(app_dir) if app_dir is not None else "Blitz.app"
        subprocess.run(
            ["pkill", "-f", pattern],
            capture_output=True,
            stdin=subprocess.DEVNULL,
        )
    else:  # Linux
        # Match the install path, never the bare word "blitz": the CLI itself
        # may be running from a path containing that word.
        pattern = str(app_dir) if app_dir is not None else "/Blitz"
        subprocess.run(
            ["pkill", "-f", pattern],
            capture_output=True,
            stdin=subprocess.DEVNULL,
        )


def run_installer(installer: Path, info: PlatformInfo) -> None:
    """Execute a platform installer with the correct silent flags.

    Raises:
        subprocess.CalledProcessError: If the installer exits non-zero.
    """
    if info.system == "Windows":
        subprocess.run([str(installer), "/S"], check=True, timeout=900)
    elif info.system == "Darwin":
        # macOS .dmg mounting and app copying is handled by the macOS
        # installer module (needs hdiutil).
        raise PlatformError(
            "macOS .dmg install must use mount-and-copy, not direct execution",
            detail="See macos_installer() in installer module",
        )
    elif info.system == "Linux":
        subprocess.run(["sudo", "dpkg", "-i", str(installer)], check=True)
    else:
        raise PlatformError(
            f"Cannot run installer on {info.system}",
            detail="Unsupported platform for installer execution",
        )


def codesign_remove(path: Path) -> None:
    """Remove code signature from a macOS bundle (best effort)."""
    if platform.system() != "Darwin":
        return
    subprocess.run(
        ["codesign", "--remove-signature", str(path)],
        capture_output=True,
    )


def codesign_apply(path: Path, deep: bool = False) -> None:
    """Apply an ad-hoc code signature to a macOS path (best effort)."""
    if platform.system() != "Darwin":
        return
    cmd = ["codesign", "--force"]
    if deep:
        cmd.append("--deep")
    cmd.extend(["--sign", "-", str(path)])
    subprocess.run(cmd, check=True, capture_output=True)


def clear_quarantine(path: Path) -> None:
    """Clear macOS quarantine extended attributes (best effort)."""
    if platform.system() != "Darwin":
        return
    subprocess.run(
        ["xattr", "-dr", "com.apple.quarantine", str(path)],
        capture_output=True,
    )
