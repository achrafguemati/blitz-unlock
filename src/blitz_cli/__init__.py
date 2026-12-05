"""blitz-cli — Customization tool for the Blitz desktop client.

Provides UI customization and user-preference patches for the Blitz
Electron desktop application. Does not bypass authentication, licensing,
or security controls.
"""

from __future__ import annotations

from typing import Any

from .exceptions import BlitzCLIError
from .version import BlitzVersion

__version__ = "2.1.0"
__all__ = ["main", "BlitzCLIError", "BlitzVersion", "__version__"]


def __getattr__(name: str) -> Any:
    """Lazily expose ``main`` without importing the CLI on package import.

    Eagerly importing ``.cli`` here triggers Python's
    "found in sys.modules after import of package" warning whenever the CLI is
    executed with ``python -m blitz_cli.cli``.
    """
    if name == "main":
        from .cli import main as _main

        return _main
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
