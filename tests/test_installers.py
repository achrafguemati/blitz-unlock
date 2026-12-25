"""Contract tests for the Windows installer scripts.

These files are shipped outside the Python package, so a normal import test
cannot catch a broken asset name, a missing checksum step, or a line-ending
regression that would stop cmd.exe from parsing the batch file.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
INSTALL_BAT = REPO_ROOT / "install.bat"
INSTALL_PS1 = REPO_ROOT / "install.ps1"
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
RELEASE_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "release.yml"


def test_install_bat_is_ascii_crlf_and_verifies_release_checksums():
    data = INSTALL_BAT.read_bytes()

    assert data, "install.bat is missing"
    assert all(byte < 128 for byte in data), "install.bat must stay ASCII for cmd.exe"
    assert data.count(b"\n") == data.count(b"\r\n"), "install.bat must use CRLF"

    text = data.decode("ascii")
    assert "blitz-unlock-wheel.zip" in text
    assert "SHA256SUMS.txt" in text
    assert ":VerifySHA256" in text
    assert ":ChecksumFailed" in text


def test_install_bat_fails_closed_without_release_checksums():
    text = INSTALL_BAT.read_text(encoding="ascii")

    # There is deliberately no unverified source fallback: an unavailable
    # release or checksum file stops the install with instructions.
    assert "SOURCE_ZIP" not in text
    assert ":DownloadSource" not in text
    assert "using the latest source instead" not in text
    assert "Release checksums are unavailable; refusing to install." in text


def test_install_bat_provisions_pinned_private_runtimes():
    text = INSTALL_BAT.read_text(encoding="ascii")

    # A machine without Python, Node.js, winget, or administrator rights must
    # still be able to install. The downloads are versioned and hash-pinned.
    assert "python-3.14.10-embed-amd64.zip" in text
    assert "90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159" in text
    assert "node-v24.23.0-win-x64.zip" in text
    assert "7f8cb5585b380e593928948c25f94dedea987f5f5a8d51fbbf3b2a1511cc8772" in text
    assert "BLITZ_UNLOCK_FORCE_PORTABLE" in text
    assert '--target "%PIP_TARGET%"' in text
    assert "call :CleanPortablePackage" in text
    assert 'rmdir /s /q "%PIP_TARGET%\\blitz_cli"' in text

    # The embeddable interpreter must not inherit user site-packages or
    # PYTHONPATH: an older blitz_cli in %APPDATA% must never win.
    assert "echo Lib\\site-packages" in text
    assert "echo import site" not in text
    assert "python314._pth" in text
    assert ":WritePortablePth" in text
    assert "call :WritePortablePth" in text
    assert '"%PY_DIR%\\python.exe" -m pip --version' in text

    # Hash verification must fail closed, and must work before Python exists.
    assert ":VerifyFileHashPS" in text
    assert "$env:BLITZ_HASH_FILE" in text
    assert "if (-not $h -or $h -ne $env:BLITZ_HASH_EXPECTED)" in text

    # Paths reach PowerShell through the environment, so apostrophes in a
    # Windows profile name cannot break quoting.
    assert "$env:DL_URL" in text and "$env:DL_OUT" in text
    assert "$env:ZIP_FILE" in text and "$env:ZIP_DEST" in text


def test_install_bat_has_no_undefined_subroutine_targets():
    text = INSTALL_BAT.read_text(encoding="ascii")

    labels = set(re.findall(r"^:([A-Za-z0-9_]+)\s*$", text, re.MULTILINE))
    references = set(re.findall(r"\b(?:call|goto)\s+:([A-Za-z0-9_]+)", text))

    assert references - labels == set()


def test_install_bat_uses_a_safe_working_directory_and_launcher():
    text = INSTALL_BAT.read_text(encoding="ascii")

    assert 'cd /d "%WORK%"' in text
    assert ":RunUpgrade" in text
    assert "call :ResetWork" in text
    assert 'cd /d "%LOCALAPPDATA%\\blitz-unlock"' in text
    assert "blitz.cmd" in text


def test_ci_runs_the_windows_installer_smoke_test():
    workflow = CI_WORKFLOW.read_text(encoding="utf-8")

    assert "windows-installer-smoke" in workflow
    assert "BLITZ_UNLOCK_FORCE_PORTABLE" in workflow
    assert "install.bat --dry-run --yes" in workflow
    assert "private Python was not installed" in workflow
    assert "private Node.js was not installed" in workflow


def test_installers_hash_without_powershell_modules():
    # install.bat is routinely launched from PowerShell 7. The Windows
    # PowerShell child process inherits PSModulePath from pwsh, so cmdlets such
    # as Get-FileHash can be unavailable. Both installers must use .NET instead.
    for text in (
        INSTALL_BAT.read_text(encoding="ascii"),
        INSTALL_PS1.read_text(encoding="utf-8-sig"),
    ):
        assert "[System.Security.Cryptography.SHA256]::Create()" in text
        assert "[BitConverter]::ToString" in text
        assert "Get-FileHash" not in text


def test_install_ps1_verifies_the_release_installer():
    text = INSTALL_PS1.read_text(encoding="utf-8-sig")

    assert "SHA256SUMS.txt" in text
    assert "System.Security.Cryptography.SHA256" in text
    assert "install.bat did not match its published SHA-256 checksum" in text
    assert "raw.githubusercontent.com/$repo/main/install.bat" not in text
    assert "sourceUrl" not in text


def test_release_publishes_only_the_windows_installer():
    workflow = RELEASE_WORKFLOW.read_text(encoding="utf-8")

    assert "cp install.bat release-assets/" in workflow
    assert "cp install.bat install.sh release-assets/" not in workflow
    assert "sha256sum install.bat blitz-unlock-wheel.zip" in workflow
    assert "install.sh" not in workflow


def test_install_bat_refreshes_recommended_config_through_package():
    text = INSTALL_BAT.read_text(encoding="utf-8")

    assert "call :WriteConfig" in text
    assert '"%PYTHON%" -m blitz_cli --config "%CONFIG%" config --write-recommended' in text
    assert "exit /b %ERRORLEVEL%" in text
    assert 'findstr /C:"privacy-block-telemetry"' not in text
    assert 'findstr /C:"update-badge"' not in text
    assert ":WriteConfigNow" not in text
    assert ":RewriteConfig" not in text


def test_write_recommended_config_adds_new_patch_to_existing_config(tmp_path):
    import yaml

    from blitz_cli.config import (
        RECOMMENDED_DISABLED_PATCHES,
        RECOMMENDED_ENABLED_PATCHES,
        write_recommended_config,
    )

    old_enabled = [name for name in RECOMMENDED_ENABLED_PATCHES if name != "aram-bench-swap"]
    old_disabled = list(RECOMMENDED_DISABLED_PATCHES)
    config_path = tmp_path / "config.yaml"
    old_text = yaml.safe_dump(
        {
            "enabled_patches": old_enabled + ["custom-patch"],
            "disabled_patches": old_disabled,
        },
        sort_keys=False,
    )
    config_path.write_text(old_text, encoding="utf-8")

    changed, backup = write_recommended_config(config_path)

    assert changed is True
    assert backup is not None
    assert backup.read_text(encoding="utf-8") == old_text
    data = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    assert "aram-bench-swap" in data["enabled_patches"]
    assert "custom-patch" in data["enabled_patches"]
    assert set(RECOMMENDED_ENABLED_PATCHES) <= set(data["enabled_patches"])
    assert set(RECOMMENDED_DISABLED_PATCHES) <= set(data["disabled_patches"])
