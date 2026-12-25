"""Configuration management for blitz-unlock.

Configuration is loaded from ``~/.config/blitz-unlock/config.yaml`` (or
``config.toml``), the legacy ``~/.config/blitz-cli/`` path, an explicit
``--config`` file, or ``BLITZ_CLI_*`` environment variables.  The installer's
recommended patch set is defined here so the batch installer, docs, and CLI all
use one source of truth.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import yaml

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

RECOMMENDED_ENABLED_PATCHES = (
    "pro-subscriber",
    "cdp-pro-subscriber",
    "aram-bench-swap",
    "remove-ad-slots",
    "disable-autoupdate",
    "ota-suppress",
    "privacy-anon-machine-id",
    "privacy-machine-info-off",
    "privacy-crash-reports-off",
    "privacy-machine-segment-off",
    "privacy-install-ping-off",
    "privacy-machine-id-file",
    "privacy-block-telemetry",
    "update-badge",
)
RECOMMENDED_DISABLED_PATCHES = ("ad-block",)


def config_root() -> Path:
    """Return the user configuration directory."""
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg).expanduser() / "blitz-unlock"
    return Path.home() / ".config" / "blitz-unlock"


CONFIG_DIR = config_root()
CONFIG_YAML = CONFIG_DIR / "config.yaml"
CONFIG_TOML = CONFIG_DIR / "config.toml"

# Older builds wrote their config under blitz-cli/. Keep reading it if the
# blitz-unlock file does not exist yet.
LEGACY_CONFIG_DIR = Path.home() / ".config" / "blitz-cli"
LEGACY_CONFIG_YAML = LEGACY_CONFIG_DIR / "config.yaml"
LEGACY_CONFIG_TOML = LEGACY_CONFIG_DIR / "config.toml"

ENV_PREFIX = "BLITZ_CLI_"

_BOOL_FIELDS = {
    "dry_run",
    "verbose",
    "quiet",
    "force",
    "no_backup",
    "strict_versions",
    "verify_downloads",
}


@dataclass
class BlitzCLIConfig:
    """User configuration for blitz-cli."""

    # Behaviour
    dry_run: bool = False
    verbose: bool = False
    quiet: bool = False
    force: bool = False  # accepted for backwards compatibility; patches are attempted anyway
    no_backup: bool = False
    strict_versions: bool = False  # only patch builds listed as verified in this release

    # Patch control
    enabled_patches: List[str] = field(default_factory=list)
    disabled_patches: List[str] = field(default_factory=list)

    # Update control
    verify_downloads: bool = True

    # Resolved metadata (not written to config files).
    config_path: Optional[Path] = None


def default_config_path() -> Path:
    """Return the preferred writable config path."""
    return CONFIG_YAML


def load_config(config_path: Optional[Path] = None) -> BlitzCLIConfig:
    """Load configuration from file and environment.

    Priority (highest to lowest): explicit ``config_path`` argument >
    ``BLITZ_CLI_CONFIG`` > default config files > environment variables >
    defaults.

    Args:
        config_path: Explicit path to a YAML or TOML config file.

    Returns:
        A populated :class:`BlitzCLIConfig`.
    """
    cfg = BlitzCLIConfig()

    # 1. Explicit config file.
    path: Optional[Path] = config_path
    if path is None:
        env_path = os.environ.get(f"{ENV_PREFIX}CONFIG")
        if env_path:
            path = Path(env_path).expanduser()
    if path is None:
        candidates = (
            CONFIG_YAML,
            CONFIG_TOML,
            LEGACY_CONFIG_YAML,
            LEGACY_CONFIG_TOML,
        )
        path = next((candidate for candidate in candidates if candidate.exists()), None)

    if path is not None:
        cfg.config_path = path
        if not path.exists():
            logger.warning("Config file not found, using defaults: %s", path)
        else:
            data = _load_config_file(path)
            cfg = _apply_config_data(cfg, data)
            cfg.config_path = path

    # 2. Environment variables override file config.
    cfg = _apply_env_overrides(cfg)
    return cfg


def _load_config_file(path: Path) -> Dict[str, Any]:
    suffix = path.suffix.lower()
    try:
        if suffix in (".yaml", ".yml"):
            with path.open("r", encoding="utf-8") as f:
                data = yaml.safe_load(f)
        elif suffix == ".toml":
            if tomllib is None:
                raise ConfigurationError(
                    "tomllib/tomli is required to read TOML config files",
                    detail=f"Install with: pip install tomli (file: {path})",
                )
            with path.open("rb") as f:
                data = tomllib.load(f)
        else:
            raise ConfigurationError(
                f"Unsupported config file format: {suffix}",
                detail=f"Use .yaml, .yml, or .toml (file: {path})",
            )
    except OSError as exc:
        raise ConfigurationError(
            f"Cannot read config file: {path}",
            detail=str(exc),
        ) from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ConfigurationError("Configuration file must contain a mapping at top level")
    return data


def _as_bool(value: object, key: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"1", "true", "yes", "on"}:
            return True
        if lowered in {"0", "false", "no", "off"}:
            return False
    raise ConfigurationError(f"Config '{key}' must be a boolean", detail=f"Got {value!r}")


def _apply_config_data(cfg: BlitzCLIConfig, data: Dict[str, Any]) -> BlitzCLIConfig:
    if not isinstance(data, dict):
        raise ConfigurationError("Configuration file must contain a mapping at top level")

    for key in _BOOL_FIELDS:
        if key in data:
            setattr(cfg, key, _as_bool(data[key], key))

    for key in ("enabled_patches", "disabled_patches"):
        if key in data:
            value = data[key]
            if not isinstance(value, list):
                raise ConfigurationError(
                    f"Config '{key}' must be a list of strings",
                    detail=f"Got {type(value).__name__}",
                )
            setattr(cfg, key, [str(item).strip() for item in value if str(item).strip()])

    unknown = set(data) - _BOOL_FIELDS - {"enabled_patches", "disabled_patches"}
    if unknown:
        logger.debug("Ignoring unknown config keys: %s", ", ".join(sorted(unknown)))
    return cfg


def _apply_env_overrides(cfg: BlitzCLIConfig) -> BlitzCLIConfig:
    env_map: Dict[str, tuple[str, Callable[[str], Any]]] = {
        "BLITZ_CLI_DRY_RUN": ("dry_run", lambda v: _as_bool(v, "BLITZ_CLI_DRY_RUN")),
        "BLITZ_CLI_VERBOSE": ("verbose", lambda v: _as_bool(v, "BLITZ_CLI_VERBOSE")),
        "BLITZ_CLI_QUIET": ("quiet", lambda v: _as_bool(v, "BLITZ_CLI_QUIET")),
        "BLITZ_CLI_FORCE": ("force", lambda v: _as_bool(v, "BLITZ_CLI_FORCE")),
        "BLITZ_CLI_NO_BACKUP": ("no_backup", lambda v: _as_bool(v, "BLITZ_CLI_NO_BACKUP")),
        "BLITZ_CLI_VERIFY_DOWNLOADS": (
            "verify_downloads",
            lambda v: _as_bool(v, "BLITZ_CLI_VERIFY_DOWNLOADS"),
        ),
        "BLITZ_CLI_STRICT_VERSIONS": (
            "strict_versions",
            lambda v: _as_bool(v, "BLITZ_CLI_STRICT_VERSIONS"),
        ),
    }
    for env_var, (attr, convert) in env_map.items():
        value = os.environ.get(env_var)
        if value is not None:
            setattr(cfg, attr, convert(value))
    return cfg


def recommended_config_text() -> str:
    """Return the recommended YAML configuration as text."""
    lines = [
        "# blitz-unlock configuration",
        "# Generated by install.bat / blitz config --write-recommended.",
        "",
        "enabled_patches:",
    ]
    lines.extend(f"  - {name}" for name in RECOMMENDED_ENABLED_PATCHES)
    lines.append("disabled_patches:")
    lines.extend(f"  - {name}" for name in RECOMMENDED_DISABLED_PATCHES)
    lines.extend(
        [
            "",
            "# Behaviour",
            "dry_run: false",
            "verbose: false",
            "no_backup: false",
            "force: false",
            "verify_downloads: true",
            "",
        ]
    )
    return "\n".join(lines)


def _config_is_current(data: Dict[str, Any]) -> bool:
    """Return True when a loaded config already enables the recommended set."""
    enabled = data.get("enabled_patches")
    disabled = data.get("disabled_patches")
    if not isinstance(enabled, list) or not isinstance(disabled, list):
        return False
    enabled_names = {str(item) for item in enabled}
    disabled_names = {str(item) for item in disabled}
    return (
        set(RECOMMENDED_ENABLED_PATCHES) <= enabled_names
        and set(RECOMMENDED_DISABLED_PATCHES) <= disabled_names
    )


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(path.name + ".tmp")
    try:
        temp_path.write_text(text, encoding="utf-8", newline="\n")
        os.replace(temp_path, path)
    except OSError as exc:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise ConfigurationError(
            f"Could not write configuration file: {path}",
            detail=str(exc),
        ) from exc


def write_recommended_config(
    path: Optional[Path] = None,
    *,
    force: bool = False,
) -> tuple[bool, Optional[Path]]:
    """Write or update the recommended patch configuration.

    Existing values are preserved where possible: missing recommended patch
    names are appended instead of dropping the user's other settings.  A
    ``.bak`` copy is written before a changed file is replaced.

    Returns:
        ``(changed, backup_path)``.

    Raises:
        ConfigurationError: If the file cannot be written.
    """
    target = Path(path) if path is not None else default_config_path()
    existing_data: Dict[str, Any] = {}
    backup: Optional[Path] = None

    if target.exists():
        try:
            existing_data = _load_config_file(target)
        except ConfigurationError:
            existing_data = {}
        if not force and _config_is_current(existing_data):
            logger.info("Recommended patch configuration is already current: %s", target)
            return False, None

        backup = target.with_name(target.name + ".bak")
        try:
            backup.write_text(target.read_text(encoding="utf-8"), encoding="utf-8")
        except OSError as exc:
            raise ConfigurationError(
                f"Could not back up configuration before updating: {target}",
                detail=str(exc),
            ) from exc

        enabled = existing_data.get("enabled_patches")
        disabled = existing_data.get("disabled_patches")
        merged_enabled = [str(item) for item in enabled] if isinstance(enabled, list) else []
        merged_disabled = [str(item) for item in disabled] if isinstance(disabled, list) else []
        for name in RECOMMENDED_ENABLED_PATCHES:
            if name not in merged_enabled:
                merged_enabled.append(name)
        for name in RECOMMENDED_DISABLED_PATCHES:
            if name not in merged_disabled:
                merged_disabled.append(name)
        existing_data["enabled_patches"] = merged_enabled
        existing_data["disabled_patches"] = merged_disabled
        existing_data.setdefault("verify_downloads", True)
        text = yaml.safe_dump(existing_data, sort_keys=False, allow_unicode=True)
        _write_atomic(target, text)
        logger.info("Updated patch configuration: %s (backup: %s)", target, backup.name)
        return True, backup

    _write_atomic(target, recommended_config_text())
    logger.info("Wrote recommended patch configuration: %s", target)
    return True, None


def config_to_dict(config: BlitzCLIConfig) -> Dict[str, Any]:
    """Return the effective configuration as JSON-serializable data."""
    return {
        "config_path": str(config.config_path) if config.config_path else None,
        "dry_run": config.dry_run,
        "verbose": config.verbose,
        "quiet": config.quiet,
        "force": config.force,
        "no_backup": config.no_backup,
        "verify_downloads": config.verify_downloads,
        "enabled_patches": list(config.enabled_patches),
        "disabled_patches": list(config.disabled_patches),
    }


__all__ = [
    "BlitzCLIConfig",
    "CONFIG_DIR",
    "CONFIG_YAML",
    "RECOMMENDED_DISABLED_PATCHES",
    "RECOMMENDED_ENABLED_PATCHES",
    "config_to_dict",
    "default_config_path",
    "load_config",
    "recommended_config_text",
    "write_recommended_config",
]
