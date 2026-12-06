"""Contract tests for the installer scripts.

These files are shipped outside the Python package, so a normal import test
cannot catch a broken asset name, a missing checksum step, or a line-ending
regression that would stop cmd.exe from parsing the batch file.
"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
INSTALL_BAT = REPO_ROOT / "install.bat"
INSTALL_SH = REPO_ROOT / "install.sh"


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


def test_install_sh_prefers_the_verified_release_wheel():
    text = INSTALL_SH.read_text(encoding="utf-8")

    assert "blitz-unlock-wheel.zip" in text
    assert "SHA256SUMS.txt" in text
    assert "verify_release_zip" in text
    assert "install_from_source" in text


def test_release_publishes_the_shell_installer_for_one_click_updates():
    workflow = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")

    # The in-app updater downloads install.sh from the latest release on
    # macOS/Linux, so it must be a published, checksum-listed asset.
    assert "cp install.bat install.sh release-assets/" in workflow
    assert "sha256sum install.bat install.sh" in workflow
