"""Configuration management for blitz-cli.

Configuration can be supplied via a YAML/TOML file at
``~/.config/blitz-unlock/config.yaml`` (or ``config.toml``) or via environment
variables prefixed with ``BLITZ_CLI_``.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

try:
    import yaml  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover
    yaml = None

try:
    import tomllib  # type: ignore[import-not-found]  # Python 3.11+
except ModuleNotFoundError:  # pragma: no cover
    try:
        import tomli as tomllib
    except ImportError:  # pragma: no cover
        tomllib = None

from .exceptions import ConfigurationError
from .logging import get_logger

logger = get_logger()


CONFIG_DIR = Path.home() / ".config" / "blitz-unlock"
CONFIG_YAML = CONFIG_DIR / "config.yaml"
CONFIG_TOML = CONFIG_DIR / "config.toml"

# Older builds wrote their config under blitz-cli/. Keep reading it if the
# blitz-unlock file does not exist yet.
LEGACY_CONFIG_DIR = Path.home() / ".config" / "blitz-cli"
LEGACY_CONFIG_YAML = LEGACY_CONFIG_DIR / "config.yaml"
LEGACY_CONFIG_TOML = LEGACY_CONFIG_DIR / "config.toml"

ENV_PREFIX = "BLITZ_CLI_"


@dataclass
class BlitzPaths:
    """Platform-resolved Blitz installation paths."""

    app_dir: Path
    asar: Path
    orig_asar: Path
    unpacked_dir: Path
    binaries_dir: Path
    index_node: Path
    blitz_core_node: Path

    @property
    def exists(self) -> bool:
        return self.app_dir.exists() and self.asar.exists()


@dataclass
class BlitzCLIConfig:
    """User configuration for blitz-cli."""

    # Installation
    install_dir: Path = Path.home() / ".blitz-cli"
    auto_install_deps: bool = True

    # Behaviour
    dry_run: bool = False
    verbose: bool = False
    quiet: bool = False
    force: bool = False
    no_backup: bool = False
    strict_versions: bool = False

    # Patch control
    enabled_patches: List[str] = field(default_factory=list)
    disabled_patches: List[str] = field(default_factory=list)

    # Update control
    verify_downloads: bool = True
    require_signed_updates: bool = False
    update_channel: str = "stable"

    # Paths (resolved per-platform)
    blitz: BlitzPaths = field(
        default_factory=lambda: BlitzPaths(
            app_dir=Path(),
            asar=Path(),
            orig_asar=Path(),
            unpacked_dir=Path(),
            binaries_dir=Path(),
            index_node=Path(),
            blitz_core_node=Path(),
        )
    )

    # Extra
    extra: Dict[str, Any] = field(default_factory=dict)


def load_config(config_path: Optional[Path] = None) -> BlitzCLIConfig:
    """Load configuration from file and environment.

    Priority (highest to lowest): explicit ``config_path`` argument >
    default config files > environment variables > defaults.

    Args:
        config_path: Explicit path to a YAML or TOML config file.

    Returns:
        A populated :class:`BlitzCLIConfig`.
    """
    cfg = BlitzCLIConfig()

    # 1. Explicit config file.
    path: Optional[Path] = config_path
    if path is None:
        candidates = (
            CONFIG_YAML,
            CONFIG_TOML,
            LEGACY_CONFIG_YAML,
            LEGACY_CONFIG_TOML,
        )
        path = next((c for c in candidates if c.exists()), None)

    if path is not None:
        if not path.exists():
            logger.warning("Config file not found, using defaults: %s", path)
        else:
            data = _load_config_file(path)
            cfg = _apply_config_data(cfg, data)

    # 2. Environment variables override file config.
    cfg = _apply_env_overrides(cfg)

    return cfg


def _load_config_file(path: Path) -> Dict[str, Any]:
    suffix = path.suffix.lower()
    if suffix in (".yaml", ".yml"):
        if yaml is None:
            raise ConfigurationError(
                "PyYAML is required to read YAML config files",
                detail=f"Install with: pip install pyyaml (file: {path})",
            )
        with path.open("r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    if suffix == ".toml":
        if tomllib is None:
            raise ConfigurationError(
                "tomllib/tomli is required to read TOML config files",
                detail=f"Install with: pip install tomli (file: {path})",
            )
        with path.open("rb") as f:
            return tomllib.load(f) or {}
    raise ConfigurationError(
        f"Unsupported config file format: {suffix}",
        detail=f"Use .yaml, .yml, or .toml (file: {path})",
    )


def _apply_config_data(cfg: BlitzCLIConfig, data: Dict[str, Any]) -> BlitzCLIConfig:
    if not isinstance(data, dict):
        raise ConfigurationError("Configuration file must contain a mapping at top level")

    # Top-level scalar fields.
    for key in (
        "install_dir",
        "auto_install_deps",
        "dry_run",
        "verbose",
        "quiet",
        "force",
        "no_backup",
        "verify_downloads",
        "require_signed_updates",
        "update_channel",
    ):
        if key in data:
            setattr(cfg, key, data[key])

    # List fields.
    for key in ("enabled_patches", "disabled_patches"):
        if key in data:
            value = data[key]
            if not isinstance(value, list):
                raise ConfigurationError(
                    f"Config '{key}' must be a list of strings",
                    detail=f"Got {type(value).__name__}",
                )
            setattr(cfg, key, [str(v) for v in value])

    # Extra passthrough.
    if "extra" in data and isinstance(data["extra"], dict):
        cfg.extra.update(data["extra"])

    return cfg


def _apply_env_overrides(cfg: BlitzCLIConfig) -> BlitzCLIConfig:
    env_map: Dict[str, tuple[str, Callable[[str], Any]]] = {
        "BLITZ_CLI_DRY_RUN": ("dry_run", lambda v: v.lower() in ("1", "true", "yes")),
        "BLITZ_CLI_VERBOSE": ("verbose", lambda v: v.lower() in ("1", "true", "yes")),
        "BLITZ_CLI_QUIET": ("quiet", lambda v: v.lower() in ("1", "true", "yes")),
        "BLITZ_CLI_FORCE": ("force", lambda v: v.lower() in ("1", "true", "yes")),
        "BLITZ_CLI_NO_BACKUP": ("no_backup", lambda v: v.lower() in ("1", "true", "yes")),
        "BLITZ_CLI_VERIFY_DOWNLOADS": (
            "verify_downloads",
            lambda v: v.lower() in ("1", "true", "yes"),
        ),
        "BLITZ_CLI_STRICT_VERSIONS": (
            "strict_versions",
            lambda v: v.lower() in ("1", "true", "yes"),
        ),
        "BLITZ_CLI_UPDATE_CHANNEL": ("update_channel", str),
    }
    for env_var, (attr, conv) in env_map.items():
        val = os.environ.get(env_var)
        if val is not None:
            setattr(cfg, attr, conv(val))
    return cfg
