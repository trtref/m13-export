"""Shared readers for the rule manifest and seven-principle navigation map."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml


MANIFEST_REL = Path("docs/system/RULES/_MANIFEST.txt")
PRINCIPLES_REL = Path("docs/system/RULES/_PRINCIPLES.yaml")


class RulePrincipleConfigError(ValueError):
    """Raised when rule navigation metadata cannot be parsed."""


def load_manifest(root: Path) -> dict[int, tuple[str, str]]:
    """Return ``rule_number -> (file_stem, title)`` from the manifest."""
    path = root / MANIFEST_REL
    if not path.is_file():
        raise RulePrincipleConfigError(f"{MANIFEST_REL}: missing")

    entries: dict[int, tuple[str, str]] = {}
    for line_number, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(),
        start=1,
    ):
        if not line.strip():
            continue
        parts = line.split("\t", 2)
        if len(parts) != 3:
            raise RulePrincipleConfigError(
                f"{MANIFEST_REL}:{line_number}: expected 3 tab-separated fields"
            )
        raw_number, stem, title = parts
        try:
            number = int(raw_number)
        except ValueError as exc:
            raise RulePrincipleConfigError(
                f"{MANIFEST_REL}:{line_number}: invalid rule number {raw_number!r}"
            ) from exc
        if number in entries:
            raise RulePrincipleConfigError(
                f"{MANIFEST_REL}:{line_number}: duplicate Rule #{number}"
            )
        entries[number] = (stem, title)
    return entries


def load_principles(root: Path) -> dict[str, Any]:
    """Load the navigation-only principle map."""
    path = root / PRINCIPLES_REL
    if not path.is_file():
        raise RulePrincipleConfigError(f"{PRINCIPLES_REL}: missing")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise RulePrincipleConfigError(
            f"{PRINCIPLES_REL}: malformed YAML: {exc}"
        ) from exc
    if not isinstance(data, dict):
        raise RulePrincipleConfigError(f"{PRINCIPLES_REL}: root must be a mapping")
    return data
