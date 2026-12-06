#!/usr/bin/env python3
"""Build the ``update-badge`` patch from its JavaScript sources.

The patch engine only supports JSON patches, so the renderer script and the
main-process checker are embedded into a single ``replace`` patch. Edit the
files in ``tools/`` and run this script to regenerate the patch:

    python tools/build_update_badge.py

Use ``--check`` in CI/tests to fail when the generated patch is stale.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
PATCH_PATH = ROOT / "src" / "blitz_cli" / "patches" / "update-badge.json"
RENDERER_PATH = TOOLS / "update_badge_renderer.js"
MAIN_PATH = TOOLS / "update_badge_main.js"
VERSION_PATH = ROOT / "src" / "blitz_cli" / "_version.py"

FIND = "  browserView.webContents.loadURL(url);"

DESCRIPTION = (
    "Add a non-intrusive patch-status indicator to the Blitz top navigation. "
    "The main process checks the public blitz-unlock manifest and Blitz's "
    "latest.yml feed, then pushes the result to a renderer badge. It shows "
    "when a newer Blitz build has been verified with the patch, when a patch "
    "update is available, and when a Blitz build is untested but patches will "
    "still be attempted. It never enables Blitz auto-update and sends no "
    "account or machine identifiers."
)


def _sha256(path: Path) -> str:
    # Hash the logical file content so a CRLF checkout (Windows CI) produces
    # the same digest as an LF checkout.
    data = path.read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def package_version() -> str:
    text = VERSION_PATH.read_text(encoding="utf-8")
    match = re.search(r'^__version__\s*=\s*"([^"]+)"', text, re.MULTILINE)
    if not match:
        raise SystemExit(f"Could not find __version__ in {VERSION_PATH}")
    return match.group(1)


def build_patch() -> Dict[str, Any]:
    renderer = RENDERER_PATH.read_text(encoding="utf-8")
    main = MAIN_PATH.read_text(encoding="utf-8")
    version = package_version()

    main = main.replace("__RENDERER_JSON__", json.dumps(renderer, ensure_ascii=False))
    main = main.replace("__PATCH_VERSION__", version)

    replacement = main.rstrip("\n") + "\n\n" + FIND

    return {
        "priority": 20,
        "file": "src/createWindow.js",
        "description": DESCRIPTION,
        "type": "replace",
        "find": FIND,
        "replace": replacement,
        "_generated": {
            "by": "tools/build_update_badge.py",
            "patch_version": version,
            "renderer_sha256": _sha256(RENDERER_PATH),
            "main_sha256": _sha256(MAIN_PATH),
        },
    }


def serialize(patch: Dict[str, Any]) -> str:
    return json.dumps(patch, indent=2, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Exit non-zero if the checked-in patch is out of date",
    )
    args = parser.parse_args(argv)

    expected = serialize(build_patch())

    if args.check:
        if not PATCH_PATH.exists():
            print(f"missing generated patch: {PATCH_PATH}", file=sys.stderr)
            return 1
        current = PATCH_PATH.read_text(encoding="utf-8")
        if current != expected:
            print(
                "update-badge.json is out of date; run " "python tools/build_update_badge.py",
                file=sys.stderr,
            )
            return 1
        print("update-badge.json is up to date")
        return 0

    PATCH_PATH.write_text(expected, encoding="utf-8", newline="\n")
    print(f"wrote {PATCH_PATH.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
