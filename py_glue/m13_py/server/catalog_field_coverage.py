"""Catalog field coverage evaluator for catalog scenario mode.

Reads ``docs/system/CATALOG_FIELD_COVERAGE.yaml`` and returns the
catalog-reference direct-run gaps that the backend must expose instead of
fabricating defaults.

@req SR-DSN-SCENARIO-PERSIST-006 Rule #1 Rule #13 Rule #16
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List

import yaml


_REPO_ROOT = Path(__file__).resolve().parents[3]
_REGISTRY_PATH = _REPO_ROOT / "docs" / "system" / "CATALOG_FIELD_COVERAGE.yaml"
_MISSING = object()


def _strip_prefix(path: str) -> str:
    return path[len("rocket_properties.") :] if path.startswith("rocket_properties.") else path


def _path_value(raw: Dict[str, Any], path: str) -> Any:
    cur: Any = raw
    for part in _strip_prefix(path).split("."):
        if not part:
            return _MISSING
        if not isinstance(cur, dict) or part not in cur:
            return _MISSING
        cur = cur[part]
    return cur


def _present(value: Any) -> bool:
    if value is _MISSING or value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, dict)):
        return bool(value)
    return True


def _geo_site_complete(value: Any) -> bool:
    if not isinstance(value, dict):
        return False
    lat = value.get("lat_deg")
    lon = value.get("lon_deg")
    alt = value.get("alt_m")
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (lat, lon, alt)):
        return False
    return not (float(lat) == 0.0 and float(lon) == 0.0 and float(alt) == 0.0)


@lru_cache(maxsize=1)
def _registry_entries() -> List[Dict[str, Any]]:
    data = yaml.safe_load(_REGISTRY_PATH.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("CATALOG_FIELD_COVERAGE.yaml root must be a mapping")
    entries = data.get("entries")
    if not isinstance(entries, list):
        raise ValueError("CATALOG_FIELD_COVERAGE.yaml entries must be a list")
    out: List[Dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("CATALOG_FIELD_COVERAGE.yaml entry must be a mapping")
        out.append(dict(entry))
    return out


def _dedupe(items: List[str]) -> List[str]:
    seen: set[str] = set()
    out: List[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _entry_applies(raw: Dict[str, Any], entry: Dict[str, Any]) -> bool:
    """Return whether one registry entry applies to this catalog payload.

    ``applies_when`` is deliberately a small, closed predicate language.  The
    coverage registry is DAL-B decision data: silently ignoring a misspelled
    operator or a partially-authored predicate would weaken a direct-run gate,
    so malformed predicates fail loud here as well as in the static checker.

    ``not_equals`` treats a missing path as not equal.  This keeps legacy
    catalogs (which omit ``recommended_gnc.gnc_mode``) on the classical
    separated-stack requirements; only an explicit ``fused_reserve`` value
    receives the fused-stack contract.
    """
    predicate = entry.get("applies_when")
    if predicate is None:
        return True

    entry_id = entry.get("id", "<unknown-id>")
    if not isinstance(predicate, dict):
        raise ValueError(
            f"CATALOG_FIELD_COVERAGE.yaml [{entry_id}] applies_when "
            "must be a mapping"
        )
    expected_keys = {"path", "operator", "value"}
    if set(predicate) != expected_keys:
        raise ValueError(
            f"CATALOG_FIELD_COVERAGE.yaml [{entry_id}] applies_when keys "
            f"must be exactly {sorted(expected_keys)}"
        )

    path = predicate.get("path")
    operator = predicate.get("operator")
    expected = predicate.get("value")
    if not isinstance(path, str) or not path.startswith("rocket_properties."):
        raise ValueError(
            f"CATALOG_FIELD_COVERAGE.yaml [{entry_id}] applies_when.path "
            "must start with 'rocket_properties.'"
        )
    if operator not in {"equals", "not_equals"}:
        raise ValueError(
            f"CATALOG_FIELD_COVERAGE.yaml [{entry_id}] applies_when.operator "
            "must be 'equals' or 'not_equals'"
        )
    if not isinstance(expected, str) or not expected.strip():
        raise ValueError(
            f"CATALOG_FIELD_COVERAGE.yaml [{entry_id}] applies_when.value "
            "must be a non-empty string"
        )

    actual = _path_value(raw, path)
    if operator == "equals":
        return actual is not _MISSING and actual == expected
    return actual is _MISSING or actual != expected


def catalog_reference_direct_run_gaps(raw: Dict[str, Any]) -> List[str]:
    """Evaluate direct-run catalog gaps declared in the coverage registry."""
    gaps: List[str] = []
    for entry in _registry_entries():
        if entry.get("completeness_check") is False:
            continue
        required_for = entry.get("required_for")
        if not isinstance(required_for, list) or "catalog-reference-direct-run" not in required_for:
            continue
        if not _entry_applies(raw, entry):
            continue

        status_path = entry.get("status_path")
        gap_on_values = entry.get("gap_on_values")
        if isinstance(status_path, str) and isinstance(gap_on_values, dict):
            status_value = _path_value(raw, status_path)
            if isinstance(status_value, str):
                gap = gap_on_values.get(status_value)
                if isinstance(gap, str) and gap:
                    gaps.append(gap)

        consistency = entry.get("consistency")
        if isinstance(consistency, dict):
            left_path = consistency.get("left_path")
            right_path = consistency.get("right_path")
            template = consistency.get("gap_template")
            if isinstance(left_path, str) and isinstance(right_path, str) and isinstance(template, str):
                left = _path_value(raw, left_path)
                right = _path_value(raw, right_path)
                if _present(left) and _present(right) and left != right:
                    gaps.append(template.format(left=left, right=right))

        paths = entry.get("catalog_paths")
        completion_gap = entry.get("completion_gap")
        if not isinstance(paths, list) or not isinstance(completion_gap, str):
            continue
        if entry.get("zero_zero_zero_policy") == "reject_as_catalog_truth":
            if not any(_geo_site_complete(_path_value(raw, str(path))) for path in paths):
                gaps.append(completion_gap)
            continue
        if entry.get("missing_policy") == "missing-catalog-input":
            if not any(_present(_path_value(raw, str(path))) for path in paths):
                gaps.append(completion_gap)

    return _dedupe(gaps)
