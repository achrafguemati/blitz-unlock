"""Contract tests for the Windows installer scripts.

These files are shipped outside the Python package, so a normal import test
cannot catch a broken asset name, a missing checksum step, or a line-ending
regression that would stop cmd.exe from parsing the batch file.
"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
INSTALL_BAT = REPO_ROOT / "install.bat"
INSTALL_PS1 = REPO_ROOT / "install.ps1"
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


def test_install_ps1_verifies_the_release_installer():
    text = INSTALL_PS1.read_text(encoding="utf-8-sig")

    assert "SHA256SUMS.txt" in text
    assert "Get-FileHash" in text
    assert "install.bat did not match its published SHA-256 checksum" in text
    assert "raw.githubusercontent.com/$repo/main/install.bat" not in text
    assert "sourceUrl" not in text


def test_release_publishes_only_the_windows_installer():
    workflow = RELEASE_WORKFLOW.read_text(encoding="utf-8")

    assert "cp install.bat release-assets/" in workflow
    assert "cp install.bat install.sh release-assets/" not in workflow
    assert "sha256sum install.bat blitz-unlock-wheel.zip" in workflow
    assert "install.sh" not in workflow
