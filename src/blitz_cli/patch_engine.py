"""Patch engine: loads, validates, and applies JSON patches to extracted ASAR source.

Patch files live in ``patches/`` and describe text-level modifications to
Blitz's Electron source files. Patches are restricted to the extracted tree and
can only use the supported replace/insert operations.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from .exceptions import PatchError
from .logging import get_logger

logger = get_logger()

# Patch operations supported by the engine.
ALLOWED_PATCH_TYPES = {"replace", "insert_after_regex"}


@dataclass
class Patch:
    """A single validated patch."""

    name: str  # derived from filename stem
    file: str  # relative path inside extracted ASAR src
    patch_type: str  # "replace" or "insert_after_regex"
    priority: int = 0
    description: str = ""
    find: Optional[str] = None
    replace: Optional[str] = None
    pattern: Optional[str] = None
    insert: Optional[str] = None

    @classmethod
    def from_dict(cls, name: str, data: Dict[str, Any]) -> "Patch":
        """Validate and construct a Patch from a JSON dict."""
        # Required fields.
        for key in ("file", "type"):
            if key not in data:
                raise PatchError(
                    f"Patch '{name}' missing required field: {key}",
                    detail=f"Patch file: {name}.json",
                )

        patch_type = data["type"]
        if patch_type not in ALLOWED_PATCH_TYPES:
            raise PatchError(
                f"Patch '{name}' has unsupported type: {patch_type}",
                detail=f"Allowed types: {sorted(ALLOWED_PATCH_TYPES)}",
            )

        file_path = data["file"]
        if not isinstance(file_path, str) or not file_path:
            raise PatchError(
                f"Patch '{name}' has invalid 'file' field",
                detail=f"Got: {file_path!r}",
            )

        # Reject absolute paths and traversal outside the extracted ASAR.
        parsed_path = Path(file_path)
        if parsed_path.is_absolute() or ".." in parsed_path.parts:
            raise PatchError(
                f"Patch '{name}' 'file' must stay inside the extracted ASAR: {file_path}",
                detail="Absolute paths and path traversal in patch definitions are prohibited",
            )

        try:
            priority = int(data.get("priority", 0))
        except (TypeError, ValueError) as exc:
            raise PatchError(
                f"Patch '{name}' has invalid 'priority' field",
                detail=str(exc),
            ) from exc
        description = str(data.get("description", ""))

        if patch_type == "replace":
            if "find" not in data or "replace" not in data:
                raise PatchError(
                    f"Patch '{name}' of type 'replace' requires 'find' and 'replace'",
                    detail="Missing field in patch definition",
                )
            return cls(
                name=name,
                file=file_path,
                patch_type=patch_type,
                priority=priority,
                description=description,
                find=str(data["find"]),
                replace=str(data["replace"]),
            )

        # insert_after_regex
        if "pattern" not in data or "insert" not in data:
            raise PatchError(
                f"Patch '{name}' of type 'insert_after_regex' requires 'pattern' and 'insert'",
                detail="Missing field in patch definition",
            )
        # Validate regex compiles.
        try:
            re.compile(str(data["pattern"]))
        except re.error as exc:
            raise PatchError(
                f"Patch '{name}' has invalid regex pattern",
                detail=str(exc),
            ) from exc
        return cls(
            name=name,
            file=file_path,
            patch_type=patch_type,
            priority=priority,
            description=description,
            pattern=str(data["pattern"]),
            insert=str(data["insert"]),
        )


def load_patches(patches_dir: Path) -> List[Patch]:
    """Load all patch JSON files from a directory, sorted by priority.

    Returns:
        List of :class:`Patch` sorted by priority (ascending).

    Raises:
        PatchError: If any patch file is invalid.
    """
    if not patches_dir.exists():
        logger.info("Patches directory does not exist: %s", patches_dir)
        return []

    patch_files = sorted(patches_dir.glob("*.json"))
    patches: List[Patch] = []

    for pf in patch_files:
        name = pf.stem
        try:
            data = json.loads(pf.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise PatchError(
                f"Invalid JSON in patch file: {pf}",
                detail=str(exc),
            ) from exc
        except (OSError, UnicodeDecodeError) as exc:
            raise PatchError(
                f"Cannot read patch file: {pf}",
                detail=str(exc),
            ) from exc
        try:
            patch = Patch.from_dict(name, data)
        except PatchError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise PatchError(
                f"Failed to parse patch '{name}'",
                detail=str(exc),
            ) from exc
        patches.append(patch)
        logger.debug("Loaded patch '%s' (priority=%d)", name, patch.priority)

    patches.sort(key=lambda p: p.priority)
    return patches


def apply_patch(src: Path, patch: Patch) -> None:
    """Apply a single patch to a file inside the extracted ASAR source.

    Raises:
        PatchError: If the target file is missing or the patch cannot apply.
    """
    target = src / patch.file
    if not target.exists():
        raise PatchError(
            f"Target file not found for patch '{patch.name}': {target}",
            detail=f"Patch expects: {patch.file}",
        )

    # A crafted ASAR could contain a symlink that points outside the extracted
    # tree. Reject links and verify the resolved target stays inside ``src``.
    src_root = src.resolve()
    if target.is_symlink():
        raise PatchError(
            f"Refusing to patch a symlink for '{patch.name}': {target}",
            detail="Patch targets must be regular files inside the extracted ASAR",
        )
    try:
        target.resolve().relative_to(src_root)
    except ValueError as exc:
        raise PatchError(
            f"Patch target escapes the extracted ASAR for '{patch.name}': {target}",
            detail="Patch targets must stay inside the extracted ASAR",
        ) from exc

    try:
        text = target.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise PatchError(
            f"Target file is not valid UTF-8 for patch '{patch.name}': {target}",
            detail=str(exc),
        ) from exc
    except OSError as exc:
        raise PatchError(
            f"Cannot read target file for patch '{patch.name}': {target}",
            detail=str(exc),
        ) from exc

    original = text

    if patch.patch_type == "replace":
        if patch.find is None or patch.replace is None:  # pragma: no cover
            raise PatchError(
                f"Patch '{patch.name}' missing find/replace",
                detail="Internal error",
            )
        if patch.find not in text:
            raise PatchError(
                f"Find string not found for patch '{patch.name}' in {patch.file}",
                detail=(f"Search string (first 80 chars): {patch.find[:80]!r}"),
            )
        text = text.replace(patch.find, patch.replace, 1)

    elif patch.patch_type == "insert_after_regex":  # pragma: no cover - covered by from_dict
        if patch.pattern is None or patch.insert is None:  # pragma: no cover
            raise PatchError(
                f"Patch '{patch.name}' missing pattern/insert",
                detail="Internal error",
            )
        m = re.search(patch.pattern, text, re.DOTALL)
        if not m:
            raise PatchError(
                f"Regex pattern not matched for patch '{patch.name}' in {patch.file}",
                detail=f"Pattern: {patch.pattern[:80]!r}",
            )
        pos = m.end()
        text = text[:pos] + patch.insert + text[pos:]

    else:  # pragma: no cover - validated in from_dict
        raise PatchError(
            f"Unknown patch type: {patch.patch_type}",
            detail=f"Patch: {patch.name}",
        )

    if text == original:
        logger.warning(
            "Patch '%s' applied to %s but produced no change",
            patch.name,
            patch.file,
        )

    try:
        target.write_text(text, encoding="utf-8")
    except OSError as exc:
        raise PatchError(
            f"Cannot write patched file {target}",
            detail=str(exc),
        ) from exc

    logger.info("Applied patch '%s' to %s", patch.name, patch.file)


def apply_all_patches(
    src: Path,
    patches: List[Patch],
    *,
    strict: bool = False,
) -> List[str]:
    """Apply a list of patches in order.

    By default, patches that fail to apply are skipped with a warning and the
    remaining patches continue. With ``strict=True`` the first failure raises
    :class:`PatchError`, so callers can abort before installing a partial set.
    Returns a list of patch names that failed (empty in strict mode on success).
    """
    if not patches:
        logger.info("No patches to apply")
        return []

    logger.info("Applying %d patch(es) ...", len(patches))
    failed: List[str] = []
    for patch in patches:
        try:
            apply_patch(src, patch)
        except PatchError as exc:
            if strict:
                raise PatchError(
                    f"Patch '{patch.name}' cannot be applied; aborting before "
                    "any patched files go live",
                    detail=str(exc),
                ) from exc
            logger.warning("Patch '%s' skipped: %s", patch.name, exc)
            failed.append(patch.name)
    if failed:
        logger.warning("%d patch(es) skipped: %s", len(failed), ", ".join(failed))
    logger.info(
        "Patch application complete (%d applied, %d skipped).",
        len(patches) - len(failed),
        len(failed),
    )
    return failed
