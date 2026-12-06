"""Regression tests for platform-specific paths and version metadata."""

from __future__ import annotations

from pathlib import Path

from blitz_cli import __version__
from blitz_cli.installer import _USER_AGENT
from blitz_cli.platform import PlatformInfo, codesign_apply, resolve_platform_paths

try:  # Python 3.11+
    import tomllib
except ImportError:  # pragma: no cover - Python 3.10
    import tomli as tomllib  # type: ignore[no-redef]

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_macos_paths_use_resources_binaries(monkeypatch, tmp_path):
    """Blitz's native verifier lives under Contents/Resources/binaries on macOS."""
    app_dir = tmp_path / "Blitz.app"
    monkeypatch.setenv("BLITZ_CLI_BLITZ_DIR", str(app_dir))

    paths = resolve_platform_paths(
        PlatformInfo(system="Darwin", machine="arm64", is_64bit=True, is_arm64=True)
    )

    assert paths.asar == app_dir / "Contents" / "Resources" / "app.asar"
    assert paths.binaries_dir == app_dir / "Contents" / "Resources" / "binaries"
    assert paths.blitz_core_node == (
        app_dir / "Contents" / "Resources" / "binaries" / "blitz_core.node"
    )
    assert paths.index_node == (app_dir / "Contents" / "Resources" / "binaries" / "index.node")


def test_codesign_deep_flag_precedes_sign_argument(monkeypatch):
    import blitz_cli.platform as platform_mod

    calls: list[list[str]] = []
    monkeypatch.setattr(platform_mod.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(platform_mod.subprocess, "run", lambda cmd, **kwargs: calls.append(cmd))

    target = Path("/Applications/Blitz.app/Contents/Frameworks/Helper.app")
    codesign_apply(target, deep=True)

    assert calls == [["codesign", "--force", "--deep", "--sign", "-", str(target)]]


def test_codesign_without_deep_is_valid(monkeypatch):
    import blitz_cli.platform as platform_mod

    calls: list[list[str]] = []
    monkeypatch.setattr(platform_mod.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(platform_mod.subprocess, "run", lambda cmd, **kwargs: calls.append(cmd))

    target = Path("/Applications/Blitz.app")
    codesign_apply(target)

    assert calls == [["codesign", "--force", "--sign", "-", str(target)]]


def test_user_agent_tracks_package_version():
    assert _USER_AGENT.startswith(f"blitz-unlock/{__version__} ")


def test_version_module_matches_pyproject():
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert data["project"]["version"] == __version__
