"""Tests for the update-status badge and its generated patch."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from blitz_cli import __version__
from blitz_cli.cli import SUPPORTED_BLITZ_VERSIONS
from blitz_cli.patch_engine import apply_patch, load_patches

REPO_ROOT = Path(__file__).resolve().parents[1]
PATCHES_DIR = REPO_ROOT / "src" / "blitz_cli" / "patches"
MANIFEST_PATH = REPO_ROOT / "patch-manifest.json"
BUILD_SCRIPT = REPO_ROOT / "tools" / "build_update_badge.py"
RENDERER_SOURCE = REPO_ROOT / "tools" / "update_badge_renderer.js"
MAIN_SOURCE = REPO_ROOT / "tools" / "update_badge_main.js"
MAIN_HARNESS = REPO_ROOT / "tests" / "update_badge_main_harness.js"


def load_manifest() -> dict:
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def test_manifest_is_valid():
    manifest = load_manifest()
    assert manifest["schema"] == 1
    assert manifest["patch_version"] == __version__
    assert isinstance(manifest["latest_blitz_version"], str)
    assert manifest["latest_blitz_version"]
    assert isinstance(manifest["supported_versions"], list)
    assert manifest["supported_versions"]
    assert all(isinstance(v, str) and v for v in manifest["supported_versions"])
    assert manifest["release_url"].startswith("https://github.com/")
    assert manifest["download_url"].startswith("https://blitz.gg/")


def test_manifest_matches_patch_version_and_cli_support():
    manifest = load_manifest()
    assert manifest["patch_version"] == __version__
    assert manifest["supported_versions"] == SUPPORTED_BLITZ_VERSIONS


def test_update_badge_patch_is_generated_and_up_to_date():
    result = subprocess.run(
        [sys.executable, str(BUILD_SCRIPT), "--check"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_update_badge_patch_metadata():
    patches = {p.name: p for p in load_patches(PATCHES_DIR)}
    assert "update-badge" in patches
    patch = patches["update-badge"]
    assert patch.file == "src/createWindow.js"
    assert patch.patch_type == "replace"
    assert patch.priority > patches["cdp-pro-subscriber"].priority
    assert "blitz-unlock:update-badge" in (patch.replace or "")
    assert "browserView.webContents.loadURL(url);" in (patch.replace or "")

    generated = json.loads((PATCHES_DIR / "update-badge.json").read_text(encoding="utf-8"))
    assert generated["_generated"]["patch_version"] == __version__


def test_update_badge_renderer_does_not_fetch():
    """The renderer must not make network requests; the main process checks."""
    source = RENDERER_SOURCE.read_text(encoding="utf-8")
    assert "fetch(" not in source
    assert "XMLHttpRequest" not in source


def test_update_badge_has_manual_check_bridge():
    renderer = RENDERER_SOURCE.read_text(encoding="utf-8")
    main = MAIN_SOURCE.read_text(encoding="utf-8")
    assert "blitz-unlock:check" in renderer
    assert '"blitz-unlock:check:"' in main
    assert "BRIDGE_TOKEN" in main
    assert "console-message" in main
    assert "check(true)" in main


def test_update_badge_patch_applies_and_is_valid_js(tmp_path):
    patches = {p.name: p for p in load_patches(PATCHES_DIR)}
    patch = patches["update-badge"]

    target = tmp_path / "src" / "createWindow.js"
    target.parent.mkdir(parents=True)
    target.write_text(
        "function createBrowserView({ url }) {\n"
        "  const browserView = { webContents: {} };\n"
        "  browserView.webContents.loadURL(url);\n"
        "  return browserView;\n"
        "}\n",
        encoding="utf-8",
    )

    apply_patch(tmp_path, patch)

    text = target.read_text(encoding="utf-8")
    assert text.count("browserView.webContents.loadURL(url);") == 1
    assert "blitz-unlock:update-badge" in text
    assert "__RENDERER_JSON__" not in text
    assert "__PATCH_VERSION__" not in text

    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required to syntax-check the patched file")
    result = subprocess.run(
        [node, "--check", str(target)],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
    )
    assert result.returncode == 0, result.stderr


def test_update_badge_offers_one_click_installer():
    renderer = RENDERER_SOURCE.read_text(encoding="utf-8")
    main = MAIN_SOURCE.read_text(encoding="utf-8")
    assert "blitz-unlock:run-installer" in renderer
    assert '"blitz-unlock:run-installer:"' in main
    assert "startInstaller" in main
    assert "Update now" in renderer
    assert "SHA256SUMS.txt" in main
    assert "checksum mismatch" in main
    assert "RELEASE_DOWNLOAD_BASE" in main
    assert "releases/download/v" in main
    # The renderer only sends a fixed signal; main downloads and verifies the
    # official installer itself.
    assert 'REPATCH_COMMAND = "blitz patch"' not in renderer
    assert 'UPGRADE_COMMAND = "blitz upgrade"' not in renderer


def test_update_badge_installs_only_the_manifest_release_after_verification():
    main = MAIN_SOURCE.read_text(encoding="utf-8")

    # The installer comes from the exact version advertised by the manifest,
    # not from /releases/latest, so a manifest update cannot silently run an
    # older or newer release.
    assert "RELEASE_DOWNLOAD_BASE + releaseVersion" in main
    assert "releaseBase + INSTALLER_NAME" in main
    assert 'releaseBase + "SHA256SUMS.txt"' in main
    assert "TRUSTED_DOWNLOAD_HOSTS" in main

    # Nothing is written or executed until the installer matches its release
    # checksum. The verification happens before openInstaller().
    verify_at = main.index("sha256(installer) !== expected")
    open_at = main.index("openInstaller(scriptPath)")
    assert verify_at < open_at
    assert 'throw new Error("checksum mismatch")' in main
    assert "Could not start the update" in main


def test_update_badge_action_is_isolated_and_requires_a_real_click():
    renderer = RENDERER_SOURCE.read_text(encoding="utf-8")
    main = MAIN_SOURCE.read_text(encoding="utf-8")

    # The badge runs in its own world with a per-load token, so page scripts
    # cannot read the token or replay the update signal.
    assert "executeJavaScriptInIsolatedWorld" in main
    assert "ISOLATED_WORLD_ID" in main
    assert "BRIDGE_TOKEN" in main
    assert "window.__blitzUnlockBridgeToken" in main
    assert "signalMain(INSTALLER_SIGNAL)" in renderer
    assert "console.info(INSTALLER_SIGNAL)" not in renderer

    # Synthetic clicks from page scripts are not user gestures.
    assert "event.isTrusted" in renderer
    assert "browserView.webContents.executeJavaScript(" not in main


def test_update_badge_auto_updates_are_windows_only():
    renderer = RENDERER_SOURCE.read_text(encoding="utf-8")
    main = MAIN_SOURCE.read_text(encoding="utf-8")

    assert 'const INSTALLER_NAME = "install.bat";' in main
    assert "install.sh" not in main
    assert 'AUTO_UPDATE_SUPPORTED = process.platform === "win32"' in main
    assert "Automatic updates are available on Windows only" in main
    assert "autoUpdate: AUTO_UPDATE_SUPPORTED" in main

    # Other platforms still get accurate status, but no action button.
    assert "s.autoUpdate === false" in renderer
    assert "automatic updates are available on Windows only" in renderer


def test_update_badge_updater_is_hidden_and_non_interactive():
    main = MAIN_SOURCE.read_text(encoding="utf-8")

    assert "spawnHiddenCommand" in main
    assert "wscript.exe" in main
    assert "WScript.Shell" in main
    assert "shell.Run" in main
    assert "0, True" in main
    assert "WScript.Quit" in main
    assert "windowsHide: true" in main
    assert '"/d", "/c"' not in main
    assert '"--yes"' in main
    assert '"/k"' not in main
    assert "terminal window" not in main


def test_update_badge_skips_reinstall_when_patch_is_current():
    main = MAIN_SOURCE.read_text(encoding="utf-8")

    assert "installedLauncherPath" in main
    assert "canUseInstalledLauncher" in main
    assert "cleanVersion(releaseVersion) === cleanVersion(PATCH_VERSION)" in main
    assert 'if (!base) return "";' in main
    assert "existsSync" in main
    assert 'path.join(base, "blitz-unlock", "bin", "blitz.cmd")' in main
    assert "spawnHiddenCommand(launcherPath" in main
    assert '["upgrade"]' in main

    fast = main.index("canUseInstalledLauncher(releaseVersion)")
    verified = main.index("fetchBuffer(releaseBase + INSTALLER_NAME)")
    assert fast < verified

    assert "if (installerInFlight || installerStarted) return;" in main
    assert 'child.once("exit"' in main
    assert "The update is running in the background." in main
    assert "stopped before finishing" in main


def _run_update_harness(scenario: str, patch_version: str = "2.8.4") -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required to exercise the badge updater")

    result = subprocess.run(
        [node, str(MAIN_HARNESS), str(MAIN_SOURCE), scenario, patch_version],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_update_badge_fast_path_runs_hidden_launcher():
    run = _run_update_harness("fast")

    assert len(run["spawnCalls"]) == 1
    call = run["spawnCalls"][0]
    assert call["command"] == "wscript.exe"
    assert len(call["args"]) == 1
    assert call["args"][0].endswith(".vbs")
    assert call["options"]["detached"] is True
    assert call["options"]["windowsHide"] is True
    assert not any("install.bat" in url or "SHA256SUMS" in url for url in run["httpRequests"])
    assert run["actionResults"][0] == {
        "ok": True,
        "message": "Updating Blitz... This can take a minute or two.",
    }
    assert any("running in the background" in item["message"] for item in run["actionResults"])

    assert len(run["vbsCalls"]) == 1
    vbs = run["vbsCalls"][0]["text"]
    assert "WScript.Shell" in vbs
    assert "shell.Run" in vbs
    assert "0, True" in vbs
    assert "WScript.Quit" in vbs
    assert "blitz.cmd" in vbs
    assert "upgrade" in vbs


def test_update_badge_missing_launcher_falls_back_to_verified_installer():
    run = _run_update_harness("missing-launcher")

    assert len(run["spawnCalls"]) == 1
    call = run["spawnCalls"][0]
    assert call["command"] == "wscript.exe"
    assert len(call["args"]) == 1
    assert call["args"][0].endswith(".vbs")
    assert call["options"]["detached"] is True
    assert call["options"]["windowsHide"] is True
    assert any(url.endswith("/install.bat") for url in run["httpRequests"])
    assert any(url.endswith("/SHA256SUMS.txt") for url in run["httpRequests"])

    assert len(run["vbsCalls"]) == 1
    vbs = run["vbsCalls"][0]["text"]
    assert "install.bat" in vbs
    assert "--yes" in vbs
    assert "CurrentDirectory" in vbs
    assert "WScript.Quit" in vbs


def test_update_badge_missing_localappdata_falls_back_to_verified_installer():
    run = _run_update_harness("missing-localappdata")

    assert len(run["spawnCalls"]) == 1
    assert run["spawnCalls"][0]["command"] == "wscript.exe"
    assert any(url.endswith("/install.bat") for url in run["httpRequests"])

    vbs = run["vbsCalls"][0]["text"]
    assert "install.bat" in vbs
    assert "--yes" in vbs


def test_update_badge_older_patch_uses_verified_installer():
    run = _run_update_harness("older-patch", patch_version="2.8.3")

    assert len(run["spawnCalls"]) == 1
    call = run["spawnCalls"][0]
    assert call["command"] == "wscript.exe"
    assert any(url.endswith("/install.bat") for url in run["httpRequests"])

    vbs = run["vbsCalls"][0]["text"]
    assert "install.bat" in vbs
    assert "--yes" in vbs


def test_update_badge_failed_update_clears_state_and_can_retry():
    run = _run_update_harness("failed-fast")

    assert len(run["spawnCalls"]) == 2
    assert all(call["command"] == "wscript.exe" for call in run["spawnCalls"])
    assert all("blitz.cmd" in call["text"] for call in run["vbsCalls"])
    assert any(
        not item["ok"] and "stopped before finishing" in item["message"]
        for item in run["actionResults"]
    )


def test_update_badge_duplicate_click_starts_one_update():
    run = _run_update_harness("duplicate")

    assert len(run["spawnCalls"]) == 1


def test_update_badge_checksum_mismatch_starts_nothing():
    run = _run_update_harness("checksum-mismatch")

    assert run["spawnCalls"] == []
    assert any(
        not item["ok"] and "checksum mismatch" in item["message"] for item in run["actionResults"]
    )


def test_update_badge_describes_background_updates():
    renderer = RENDERER_SOURCE.read_text(encoding="utf-8")
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")

    assert "terminal window" not in renderer
    assert "Runs the installed launcher or the checksum-verified installer" in renderer
    assert "The update is running in the background." in renderer
    assert "Blitz will restart when it finishes." in renderer
    assert "Updating Blitz..." in renderer
    assert "This can take a minute or two." in renderer
    assert "Update now runs the installed launcher when the patch is current" in renderer
    assert "Download the official installer and update Blitz now" not in renderer
    assert (
        "Update now downloads the official installer, verifies its SHA-256 checksum, then runs it"
        not in renderer
    )

    assert "terminal window" not in readme
    assert "If the running blitz-unlock version matches" in readme
    assert "Updates Blitz in the background without opening a console window" in readme
    assert "Downloads `install.bat` for the exact release advertised" not in readme
    assert "Pressing **Update now** also downloads" not in readme


def test_update_badge_panel_preserves_keyboard_focus_on_rerender():
    renderer = RENDERER_SOURCE.read_text(encoding="utf-8")

    # Re-rendering every few seconds must not steal focus from the control the
    # user is using (or from the page when the dialog is not focused).
    assert 'setAttribute("data-bu-focus", "close")' in renderer
    assert 'setAttribute("data-bu-focus", "check")' in renderer
    assert 'setAttribute("data-bu-focus", "update")' in renderer
    assert 'setAttribute("data-bu-focus", "release")' in renderer
    assert "hadFocus" in renderer
    assert "openPanel(false)" in renderer


def test_update_badge_sources_are_valid_javascript():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required to syntax-check the badge sources")
    for path in (RENDERER_SOURCE, MAIN_SOURCE):
        result = subprocess.run(
            [node, "--check", str(path)],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
        )
        assert result.returncode == 0, f"{path.name}: {result.stderr}"


def test_update_badge_sources_are_present():
    assert RENDERER_SOURCE.exists()
    assert MAIN_SOURCE.exists()
    assert "window.__blitzUnlockUpdate" in MAIN_SOURCE.read_text(encoding="utf-8")


def test_update_badge_does_not_block_unverified_blitz_versions():
    renderer = RENDERER_SOURCE.read_text(encoding="utf-8")

    assert "needs a patch" not in renderer
    assert "isn't supported yet" not in renderer
    assert "Patching is blocked" not in renderer
    assert 'key: "blitz:" + latest' in renderer
    assert "untested" not in renderer
    assert "isn't verified" not in renderer
    assert "still attempts the patches" not in renderer


def test_update_badge_sits_in_header_after_version():
    renderer = RENDERER_SOURCE.read_text(encoding="utf-8")

    # Anchored to the real header layout, not a guessed corner offset.
    assert 'document.querySelector(".app-version")' in renderer
    assert 'document.querySelector(".blitz-logo")' in renderer
    assert "iconLeft" in renderer
    assert 'ui.icon.style.left = metrics.iconLeft + "px";' in renderer
    assert 'ui.icon.style.right = "auto";' in renderer
    assert 'right = "12px"' not in renderer

    # Native top-bar button styling and a filled 18 px glyph.
    assert "width:28px;height:28px;border-radius:8px" in renderer
    assert "rgba(71,74,82,.5)" in renderer
    assert "blitz-unlock-shield-mask" in renderer


def test_update_badge_panel_keeps_user_copy_minimal():
    renderer = RENDERER_SOURCE.read_text(encoding="utf-8")

    assert "On patch failure" not in renderer
    assert "Blitz runs unpatched" not in renderer
    assert "Checks run on launch" not in renderer
    assert "They send no account, machine, or usage data" not in renderer
    assert "Installed Blitz verified" not in renderer
    assert "Latest Blitz verified" not in renderer
    assert "attempted anyway" not in renderer


def _badge_state(**overrides):
    state = {
        "installed": "3.0.35",
        "latestBlitz": "3.0.35",
        "patchVersion": __version__,
        "patchLatest": __version__,
        "supportedVersions": ["3.0.35"],
        "autoUpdate": True,
        "error": None,
        "checking": False,
        "installing": False,
    }
    state.update(overrides)
    return state


def _badge_status(tmp_path, **overrides):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required to exercise the badge renderer")

    harness = tmp_path / "badge_status.js"
    harness.write_text(
        """
const fs = require("fs");
const vm = require("vm");
const sourcePath = process.argv[2];
const state = JSON.parse(process.argv[3]);
global.window = {
  __blitzUnlockUpdate: state,
  addEventListener: function () {},
};
global.document = {
  readyState: "loading",
  addEventListener: function () {},
};
global.localStorage = {
  getItem: function () { return null; },
  setItem: function () {},
};
vm.runInThisContext(fs.readFileSync(sourcePath, "utf8"), { filename: sourcePath });
process.stdout.write(JSON.stringify(window.__blitzUnlockBadgeStatus()));
""",
        encoding="utf-8",
    )
    result = subprocess.run(
        [node, str(harness), str(RENDERER_SOURCE), json.dumps(_badge_state(**overrides))],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_badge_offers_update_for_newer_blitz_build(tmp_path):
    status = _badge_status(tmp_path, latestBlitz="3.0.99")

    assert status["key"] == "blitz:3.0.99"
    assert status["tone"] == "warn"
    assert status["action"] == "installer"
    assert status["label"] == "Blitz 3.0.99 is available"
    assert "Update now to install it and reapply the patches." in status["detail"]
    assert "untested" not in status["detail"]
    assert "verified" not in status["detail"]
    assert "untested" not in status["hint"]
    assert "runs normally without patches" not in status["hint"]


def test_badge_reports_unverified_installed_build_as_up_to_date(tmp_path):
    status = _badge_status(
        tmp_path,
        installed="3.0.99",
        latestBlitz="3.0.99",
        supportedVersions=["3.0.35"],
    )

    assert status["key"] == "ok"
    assert status["tone"] == "ok"
    assert status["action"] is None
    assert status["label"] == "You're up to date"
    assert status["detail"] == f"Patch {__version__} is active on Blitz 3.0.99."
    assert "untested" not in status["detail"]
    assert "verified" not in status["detail"]


def test_badge_still_reports_offline_without_offering_an_update(tmp_path):
    status = _badge_status(tmp_path, error="offline")

    assert status["key"] == "unknown"
    assert status["action"] is None
    assert "unreachable" in status["detail"]
