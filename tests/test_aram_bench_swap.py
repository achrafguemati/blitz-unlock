"""Tests for the ARAM bench-swap cooldown patch."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from blitz_cli.config import (
    RECOMMENDED_DISABLED_PATCHES,
    RECOMMENDED_ENABLED_PATCHES,
)
from blitz_cli.patch_engine import apply_patch, load_patches

REPO_ROOT = Path(__file__).resolve().parents[1]
PATCHES_DIR = REPO_ROOT / "src" / "blitz_cli" / "patches"
HARNESS = Path(__file__).resolve().parent / "aram_bench_swap_harness.js"

FIXTURE = """function createBrowserView(env, url) {
  const browserView = env.browserView;
  const log = env.log;
  const overrideUserAgent = env.overrideUserAgent;

  browserView.webContents.loadURL(url);

  overrideUserAgent(browserView, url);
  return browserView;
}
module.exports = createBrowserView;
"""

SIGNATURE = (
    "var E=2500;function D(e){return e?{benchChampions:"
    "e.benchChampions.map(({championId:e})=>({championId:e}))}:null}"
    "export{E as n};"
)
PATCHED_SIGNATURE = SIGNATURE.replace("var E=2500;", "var E=0;", 1)


def _patches() -> dict:
    return {patch.name: patch for patch in load_patches(PATCHES_DIR)}


def _write_fixture(tmp_path: Path, source: str = FIXTURE) -> tuple[Path, Path]:
    root = tmp_path / "root"
    target = root / "src" / "createWindow.js"
    target.parent.mkdir(parents=True)
    target.write_text(source, encoding="utf-8")
    return root, target


def _node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required for the ARAM patch harness")
    return node


def _run_harness(tmp_path: Path, patch_names: list[str], with_cdp: bool) -> dict:
    patches = _patches()
    assert "aram-bench-swap" in patches
    root, target = _write_fixture(tmp_path)
    for name in patch_names:
        apply_patch(root, patches[name])
    args = [_node(), str(HARNESS), str(target)]
    if with_cdp:
        args.append("with-cdp")
    result = subprocess.run(
        args,
        capture_output=True,
        text=True,
        timeout=30,
        stdin=subprocess.DEVNULL,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def _by_id(items: list[dict]) -> dict:
    return {item["requestId"]: item for item in items}


def _assert_service_worker_bypassed(run: dict) -> None:
    commands = run["commands"]
    methods = [command["method"] for command in commands]
    assert "Network.enable" in methods
    assert "Network.setBypassServiceWorker" in methods
    bypass_calls = [
        command for command in commands if command["method"] == "Network.setBypassServiceWorker"
    ]
    assert bypass_calls
    assert all(command.get("bypass") is True for command in bypass_calls)
    network_enable = methods.index("Network.enable")
    bypass = methods.index("Network.setBypassServiceWorker")
    fetch_enable = len(methods) - 1 - methods[::-1].index("Fetch.enable")
    assert network_enable < bypass < fetch_enable


def test_aram_bench_swap_patch_is_enabled_and_safe_to_scope():
    patches = _patches()
    assert "aram-bench-swap" in patches
    patch = patches["aram-bench-swap"]

    assert patch.file == "src/createWindow.js"
    assert patch.patch_type == "replace"
    assert patch.priority > patches["cdp-pro-subscriber"].priority
    assert patch.priority < patches["update-badge"].priority
    assert patch.find == patches["cdp-pro-subscriber"].find
    assert "/* blitz-unlock:aram-bench-swap */" in patch.replace
    assert "aram-bench-swap" in RECOMMENDED_ENABLED_PATCHES
    assert "aram-bench-swap" not in RECOMMENDED_DISABLED_PATCHES
    assert "benchSwapChampion" not in patch.replace
    assert "requestChampionSwap" not in patch.replace
    assert "Date.now" not in patch.replace
    assert "window.location" not in patch.replace
    assert "var E=2500;function D(e){return e?{benchChampions:" in patch.replace
    assert '"var E=0;"' in patch.replace


def test_aram_bench_swap_patch_applies_alone_and_with_neighbors(tmp_path: Path):
    patches = _patches()
    assert "aram-bench-swap" in patches
    for patch_names, markers in [
        (["aram-bench-swap"], ["/* blitz-unlock:aram-bench-swap */"]),
        (
            ["cdp-pro-subscriber", "aram-bench-swap", "update-badge"],
            [
                "/* blitz-unlock:pro-web */",
                "/* blitz-unlock:aram-bench-swap */",
                "/* blitz-unlock:update-badge */",
            ],
        ),
    ]:
        root, target = _write_fixture(tmp_path / "-".join(patch_names))
        for name in patch_names:
            apply_patch(root, patches[name])
        source = target.read_text(encoding="utf-8")
        assert source.count("  browserView.webContents.loadURL(url);") == 1
        positions = []
        for marker in markers:
            assert marker in source
            positions.append(source.index(marker))
        assert positions == sorted(positions)
        check = subprocess.run(
            [_node(), "--check", str(target)],
            capture_output=True,
            text=True,
            timeout=30,
            stdin=subprocess.DEVNULL,
        )
        assert check.returncode == 0, check.stderr


def test_aram_bench_swap_rewrites_only_the_remote_cooldown_chunk(tmp_path: Path):
    run = _run_harness(tmp_path, ["cdp-pro-subscriber", "aram-bench-swap"], with_cdp=True)
    fulfilled = _by_id(run["fulfilled"])

    assert set(fulfilled) == {"auth-1", "chunk-1", "chunk-2"}
    assert run["continued"] == ["chunk-3", "chunk-4", "chunk-5", "other-1"]

    for request_id in ("chunk-1", "chunk-2"):
        response = fulfilled[request_id]
        assert response["responseCode"] == 200
        assert response["body"] == PATCHED_SIGNATURE
        names = {header["name"].lower() for header in response["responseHeaders"]}
        assert "content-length" not in names
        assert "content-encoding" not in names
        assert "transfer-encoding" not in names
        assert "content-type" in names
    headers = {
        header["name"].lower(): header["value"]
        for header in fulfilled["chunk-1"]["responseHeaders"]
    }
    assert headers.get("x-test") == "keep"

    auth = fulfilled["auth-1"]["body"]
    assert "PRO_SUBSCRIBER" in auth
    assert any(
        isinstance(entry[0], str) and "Rewrote auth response with PRO_SUBSCRIBER" in " ".join(entry)
        for entry in run["logs"]
    )

    enable_calls = [command for command in run["commands"] if command["method"] == "Fetch.enable"]
    assert len(enable_calls) == 2
    patterns = enable_calls[-1]["patterns"]
    assert any(
        pattern["urlPattern"] == "https://auth.blitz.gg/graphql*"
        and pattern["requestStage"] == "Response"
        for pattern in patterns
    )
    assert any(
        "blitz-desktop.blitz.gg" in pattern["urlPattern"] and pattern["requestStage"] == "Response"
        for pattern in patterns
    )
    _assert_service_worker_bypassed(run)


def test_aram_bench_swap_works_without_the_pro_web_patch(tmp_path: Path):
    run = _run_harness(tmp_path, ["aram-bench-swap"], with_cdp=False)
    fulfilled = _by_id(run["fulfilled"])

    assert set(fulfilled) == {"chunk-1", "chunk-2"}
    assert run["continued"] == [
        "auth-1",
        "chunk-3",
        "chunk-4",
        "chunk-5",
        "other-1",
    ]
    for request_id in ("chunk-1", "chunk-2"):
        assert fulfilled[request_id]["body"] == PATCHED_SIGNATURE
    enable_calls = [command for command in run["commands"] if command["method"] == "Fetch.enable"]
    assert len(enable_calls) == 1
    assert any(
        "blitz-desktop.blitz.gg" in pattern["urlPattern"] for pattern in enable_calls[0]["patterns"]
    )
    _assert_service_worker_bypassed(run)
