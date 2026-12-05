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
    assert '"blitz-unlock:check"' in main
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


def test_update_badge_offers_safe_upgrade_command():
    renderer = RENDERER_SOURCE.read_text(encoding="utf-8")
    assert 'UPGRADE_COMMAND = "blitz upgrade"' in renderer
    assert 'REPATCH_COMMAND = "blitz patch"' in renderer
    assert "blitz patch --force" not in renderer


def test_update_badge_sources_are_present():
    assert RENDERER_SOURCE.exists()
    assert MAIN_SOURCE.exists()
    assert "window.__blitzUnlockUpdate" in MAIN_SOURCE.read_text(encoding="utf-8")
