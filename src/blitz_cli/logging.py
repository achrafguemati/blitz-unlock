"""Structured logging for blitz-cli.

Provides a single configured logger used throughout the package.
Console output is human-readable; file output (when enabled) is JSON lines.
"""

from __future__ import annotations

import logging
import sys
from logging import Logger
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import IO, Optional

try:
    import pythonjsonlogger.jsonlogger as jsonlogger  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - optional dependency
    jsonlogger = None


_LOGGER_NAME = "blitz_cli"
_DEFAULT_LEVEL = logging.INFO
_LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def setup_logging(
    level: int = _DEFAULT_LEVEL,
    log_file: Optional[Path] = None,
    json_logs: bool = False,
    stream: Optional[IO[str]] = None,
) -> Logger:
    """Configure and return the blitz-cli logger.

    Args:
        level: Logging level (default INFO).
        log_file: Optional path to a rotating log file.
        json_logs: Emit JSON lines to the log file when true.
        stream: Console stream. Defaults to stdout; JSON commands pass stderr
            so command output stays machine-readable.

    Returns:
        The configured :class:`logging.Logger`.
    """
    logger = logging.getLogger(_LOGGER_NAME)
    logger.setLevel(level)
    logger.propagate = False

    # Clear any handlers added by previous calls (idempotent).
    for existing_handler in logger.handlers[:]:
        logger.removeHandler(existing_handler)
        try:
            existing_handler.close()
        except Exception:  # noqa: BLE001 - best-effort cleanup
            pass

    # Console handler — always human readable.
    console_handler = logging.StreamHandler(stream if stream is not None else sys.stdout)
    console_handler.setLevel(level)
    console_formatter = logging.Formatter(fmt=_LOG_FORMAT, datefmt=_DATE_FORMAT)
    console_handler.setFormatter(console_formatter)
    logger.addHandler(console_handler)

    # Optional rotating file handler.
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            log_file, maxBytes=5_000_000, backupCount=3, encoding="utf-8"
        )
        file_handler.setLevel(level)
        if json_logs and jsonlogger is not None:
            file_formatter = jsonlogger.JsonFormatter(
                fmt="%(asctime)s %(levelname)s %(name)s %(message)s",
                datefmt=_DATE_FORMAT,
            )
        else:
            file_formatter = logging.Formatter(fmt=_LOG_FORMAT, datefmt=_DATE_FORMAT)
        file_handler.setFormatter(file_formatter)
        logger.addHandler(file_handler)

    return logger


def get_logger() -> Logger:
    """Return the configured blitz-cli logger (configures on first call)."""
    logger = logging.getLogger(_LOGGER_NAME)
    if not logger.handlers:
        setup_logging()
    return logger
