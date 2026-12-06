"""blitz-unlock — customization tool for the Blitz desktop client.

Provides local feature, UI, and privacy patches for the Blitz Electron
application. It changes only files on the user's machine; it does not modify
Blitz servers, payment systems, or other accounts.
"""

from __future__ import annotations

from typing import Any

from ._version import __version__
from .exceptions import BlitzCLIError
from .version import BlitzVersion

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
