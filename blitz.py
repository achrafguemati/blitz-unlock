#!/usr/bin/env python3
"""Backward-compatible shim.

blitz-unlock has moved to a src-layout package (`src/blitz_cli/`). This root-level
``blitz.py`` delegates to the installed package so existing scripts and
workflows that call ``python blitz.py`` keep working.

Install the package first:

    pip install .

Then run:

    python blitz.py
    blitz        # preferred (console script installed by pip)
"""

from __future__ import annotations

import sys

try:
    from blitz_cli.cli import main
except ImportError as exc:
    print(
        "blitz-unlock package is not installed. Run:\n"
        "    pip install .\n"
        "or:\n"
        "    pip install -e .   (editable, for development)",
        file=sys.stderr,
    )
    raise SystemExit(1) from exc

if __name__ == "__main__":
    sys.exit(main())
