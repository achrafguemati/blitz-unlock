"""blitz-cli — Customization tool for the Blitz desktop client.

Provides UI customization and user-preference patches for the Blitz
Electron desktop application. Does not bypass authentication, licensing,
or security controls.
"""

from .cli import main
from .exceptions import BlitzCLIError
from .version import BlitzVersion

__version__ = "2.0.0"
__all__ = ["main", "BlitzCLIError", "BlitzVersion", "__version__"]
