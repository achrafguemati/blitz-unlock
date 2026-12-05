"""Platform abstraction for Blitz installation paths and commands.

Resolves Blitz install locations, asar paths, binary paths, and platform
specific commands (installer execution, process killing, code signing).
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .exceptions import DependencyError, PlatformError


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


def resolve_platform_paths(info: PlatformInfo) -> BlitzPlatformPaths:
    """Return Blitz installation paths for the detected platform.

    Raises:
        PlatformError: If the platform is not supported.
    """
    if info.system == "Windows":
        local_app_data = os.environ.get("LOCALAPPDATA")
        if not local_app_data:
            raise PlatformError(
                "LOCALAPPDATA environment variable is not set",
                detail="Cannot determine Blitz install directory on Windows",
            )

        # Common Blitz install locations on Windows
        candidate_paths = [
            Path(local_app_data) / "Programs" / "Blitz",
            Path(local_app_data) / "Blitz",
            Path("C:/Program Files/Blitz"),
            Path("C:/Program Files (x86)/Blitz"),
            Path("C:/Blitz"),
        ]

        app_dir: Path | None = None
        for candidate in candidate_paths:
            if candidate.exists() and (candidate / "resources" / "app.asar").exists():
                app_dir = candidate
                break

        # If no candidate found, default to LOCALAPPDATA/Programs/Blitz
        if app_dir is None:
            app_dir = Path(local_app_data) / "Programs" / "Blitz"

        return BlitzPlatformPaths(
            app_dir=app_dir,
            asar=app_dir / "resources" / "app.asar",
            orig_asar=app_dir / "resources" / "app.asar.orig",
            unpacked_dir=app_dir / "resources" / "app.asar.unpacked",
            binaries_dir=app_dir / "resources" / "binaries",
            index_node=app_dir / "resources" / "binaries" / "index.node",
            blitz_core_node=app_dir / "resources" / "binaries" / "blitz_core.node",
            installer_ext=".exe",
        )

    if info.system == "Darwin":
        app_dir = Path("/Applications/Blitz.app")
        return BlitzPlatformPaths(
            app_dir=app_dir,
            asar=app_dir / "Contents" / "Resources" / "app.asar",
            orig_asar=app_dir / "Contents" / "Resources" / "app.asar.orig",
            unpacked_dir=app_dir / "Contents" / "Resources" / "app.asar.unpacked",
            binaries_dir=app_dir / "Contents" / "Frameworks",
            index_node=app_dir / "Contents" / "Frameworks" / "index.node",
            blitz_core_node=app_dir / "Contents" / "Frameworks" / "blitz_core.node",
            installer_ext=".dmg",
        )

    if info.system == "Linux":
        app_dir = Path("/opt/Blitz")
        return BlitzPlatformPaths(
            app_dir=app_dir,
            asar=app_dir / "resources" / "app.asar",
            orig_asar=app_dir / "resources" / "app.asar.orig",
            unpacked_dir=app_dir / "resources" / "app.asar.unpacked",
            binaries_dir=app_dir / "resources" / "binaries",
            index_node=app_dir / "resources" / "binaries" / "index.node",
            blitz_core_node=app_dir / "resources" / "binaries" / "blitz_core.node",
            installer_ext=".deb",
        )

    raise PlatformError(
        f"Unsupported platform: {info.system}",
        detail="blitz-cli supports Windows, macOS (Darwin), and Linux",
    )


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
                "Get-CimInstance Win32_Process -Filter \"Name='Blitz.exe'\" | "
                "Where-Object { $_.ExecutablePath -eq $env:BLITZ_KILL_EXE } | "
                "ForEach-Object { Stop-Process -Id $_.ProcessId -Force "
                "-ErrorAction SilentlyContinue }"
            )
            env = dict(os.environ, BLITZ_KILL_EXE=exe_path)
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
            )

            # Stop-Process returns before every child has released its file
            # handles. Poll briefly so callers can safely replace the native
            # module immediately afterwards.
            deadline = time.monotonic() + 10
            check_script = (
                "$p = Get-CimInstance Win32_Process -Filter "
                "\"Name='Blitz.exe'\" | Where-Object { $_.ExecutablePath -eq "
                "$env:BLITZ_KILL_EXE }; if ($p) { 'alive' }"
            )
            while time.monotonic() < deadline:
                check = subprocess.run(
                    [
                        "powershell",
                        "-NoProfile",
                        "-NonInteractive",
                        "-Command",
                        check_script,
                    ],
                    capture_output=True,
                    text=True,
                    stdin=subprocess.DEVNULL,
                    env=env,
                )
                if "alive" not in (check.stdout or ""):
                    break
                time.sleep(0.5)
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
        subprocess.run(
            ["pkill", "-f", "Blitz.app"],
            capture_output=True,
            stdin=subprocess.DEVNULL,
        )
    else:  # Linux
        subprocess.run(
            ["pkill", "-f", "blitz"],
            capture_output=True,
            stdin=subprocess.DEVNULL,
        )


def run_installer(installer: Path, info: PlatformInfo) -> None:
    """Execute a platform installer with the correct silent flags.

    Raises:
        subprocess.CalledProcessError: If the installer exits non-zero.
    """
    if info.system == "Windows":
        subprocess.run([str(installer), "/S"], check=True)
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
    cmd = ["codesign", "--force", "--sign", "-", str(path)]
    if deep:
        cmd.insert(3, "--deep")
    subprocess.run(cmd, check=True, capture_output=True)


def clear_quarantine(path: Path) -> None:
    """Clear macOS quarantine extended attributes (best effort)."""
    if platform.system() != "Darwin":
        return
    subprocess.run(
        ["xattr", "-dr", "com.apple.quarantine", str(path)],
        capture_output=True,
    )
