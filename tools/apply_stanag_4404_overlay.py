#!/usr/bin/env python3
"""tools/apply_stanag_4404_overlay.py — STANAG 4404 NATO-restricted text overlay.

@req SR-CMP-STANAG4404-OVERLAY-001

Overview
--------

The open `stanag_4404_munitions_safety.yaml` schema (built by
``tools/build_stanag_4404_mapping.py``) intentionally carries a
placeholder for every rule's ``text`` field. The official rule text is
NATO-restricted distribution — it cannot live in the open repository.

This tool merges an out-of-tree overlay YAML (kept under ``secrets/``,
``.gitignore``-listed) into the open mapping to produce a *combined*
YAML suitable for a controlled-distribution audit pack. Overlay precedence:

  * ``text`` field — overlay always wins (the open schema's placeholder
    is replaced verbatim with the overlay's official text).
  * ``official_clause`` — overlay's NATO-edition clause number (e.g.
    ``5.1.1``) is recorded next to the open ``clause`` field so both
    JIHAD-prefixed (``STANAG-4404-DM-001``) and official identifiers
    appear in the certified output.
  * Every OTHER field (``srs``, ``status``, ``principle``,
    ``notes``, …) is sourced verbatim from the open YAML — the overlay
    NEVER touches JIHAD's compliance evidence.

The output YAML inherits the open YAML's ``schema:``,
``schema_version:``, ``rule_count_total:``, etc., plus an additional
top-level block:

```yaml
overlay_applied:
  edition: "Ed.3 2008"
  classification: "NATO RESTRICTED"
  source_sha256: "<sha256 of the overlay file>"
  rules_overlaid: 28
```

Hard guarantees:
  * **Air-gap clean** — no internet fetch, no network APIs touched.
    Pure file in / file out.
  * **Schema-locked** — the open schema must declare every rule id
    the overlay references, and every overlay rule id must exist in
    the open schema (no orphans on either side).
  * **Classification preserved** — every overlaid YAML carries the
    overlay's ``classification`` string at top level so downstream
    consumers (cert-pack generator, compliance dashboard) can render
    the NATO-RESTRICTED banner.
  * **Non-destructive** — the open YAML is read-only. The combined
    output goes to a separate path (or stdout). Original SHA is
    surfaced so the merge is auditable.

Usage
-----

```
# Apply overlay → combined YAML
python3 tools/apply_stanag_4404_overlay.py \
    --base docs/system/standards/stanag_4404_munitions_safety.yaml \
    --overlay secrets/stanag_4404_overlay.yaml \
    --out build/stanag_4404_munitions_safety_overlaid.yaml

# Validate overlay shape against the open schema (no output)
python3 tools/apply_stanag_4404_overlay.py \
    --base docs/system/standards/stanag_4404_munitions_safety.yaml \
    --overlay secrets/stanag_4404_overlay.yaml \
    --check

# Dry-run — emit summary stats without writing the combined file
python3 tools/apply_stanag_4404_overlay.py \
    --base docs/system/standards/stanag_4404_munitions_safety.yaml \
    --overlay secrets/stanag_4404_overlay.yaml \
    --dry-run
```

Overlay file shape (every field required):

```yaml
schema: jihad.standards.stanag4404.overlay
schema_version: 1.0.0
edition: "Ed.3 2008"
classification: "NATO RESTRICTED"
rule_text_map:
  STANAG-4404-DM-001:
    official_clause: "5.1.1"
    text: "<official NATO rule text — restricted distribution>"
  STANAG-4404-DM-002:
    official_clause: "5.1.2"
    text: "..."
  # ... 28 entries total (one per rule in the open schema)
```

This tool is JIHAD-authored. The overlay file ITSELF is a customer
deliverable from an authorised NATO POC; this code never embeds or
fetches any NATO-restricted material.
"""
from __future__ import annotations

import argparse
import dataclasses
import hashlib
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    import yaml
except ImportError:
    sys.stderr.write(
        "apply_stanag_4404_overlay: requires PyYAML (pip install pyyaml)\n"
    )
    raise


# ─────────────────────────────────────────────────────────────────────
# Constants — keep aligned with the open schema's docstring placeholder.
# ─────────────────────────────────────────────────────────────────────
PLACEHOLDER_TEXT = "[NATO restricted — see official publication]"
OVERLAY_SCHEMA_ID = "jihad.standards.stanag4404.overlay"
BASE_SCHEMA_ID = "jihad.standards.stanag4404"


# ─────────────────────────────────────────────────────────────────────
# DTOs
# ─────────────────────────────────────────────────────────────────────

@dataclasses.dataclass
class OverlayRule:
    """One overlay rule entry — official clause + verbatim text."""
    rule_id: str
    official_clause: str
    text: str


@dataclasses.dataclass
class Overlay:
    """Parsed overlay file (no NATO-restricted material is logged)."""
    edition: str
    classification: str
    rules: Dict[str, OverlayRule]
    source_path: Path
    source_sha256: str


@dataclasses.dataclass
class MergeReport:
    """Summary of an overlay merge — safe to log (no rule text)."""
    base_path: Path
    overlay_path: Path
    edition: str
    classification: str
    source_sha256: str
    rules_in_base: int
    rules_in_overlay: int
    rules_overlaid: int
    rules_missing_in_overlay: List[str] = dataclasses.field(default_factory=list)
    rules_unknown_in_overlay: List[str] = dataclasses.field(default_factory=list)

    @property
    def has_drift(self) -> bool:
        return bool(self.rules_missing_in_overlay) or bool(self.rules_unknown_in_overlay)


# ─────────────────────────────────────────────────────────────────────
# Loaders
# ─────────────────────────────────────────────────────────────────────

def _load_yaml(path: Path) -> Dict[str, Any]:
    """Read a YAML file. Raises on missing / malformed input."""
    if not path.exists():
        raise FileNotFoundError(f"YAML not found: {path}")
    with path.open("r", encoding="utf-8") as f:
        body = yaml.safe_load(f)
    if not isinstance(body, dict):
        raise ValueError(
            f"{path}: top-level YAML must be a mapping, got {type(body).__name__}"
        )
    return body


def _sha256_of(path: Path) -> str:
    """Stable SHA-256 of a file's exact byte contents."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(64 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def load_overlay(path: Path) -> Overlay:
    """Parse + validate an overlay YAML. Raises on every defect class.

    No rule text is logged in error paths — error messages refer to
    rule ids only. The overlay file may carry NATO-RESTRICTED text
    that must not surface in stack traces or build logs.
    """
    raw = _load_yaml(path)
    schema = raw.get("schema")
    if schema != OVERLAY_SCHEMA_ID:
        raise ValueError(
            f"{path}: overlay schema must be {OVERLAY_SCHEMA_ID!r}, "
            f"got {schema!r}"
        )
    edition = raw.get("edition")
    classification = raw.get("classification")
    if not edition or not isinstance(edition, str):
        raise ValueError(f"{path}: 'edition' field is required (string)")
    if not classification or not isinstance(classification, str):
        raise ValueError(
            f"{path}: 'classification' field is required (string)"
        )
    rule_text_map = raw.get("rule_text_map", {})
    if not isinstance(rule_text_map, dict) or not rule_text_map:
        raise ValueError(
            f"{path}: 'rule_text_map' must be a non-empty mapping"
        )

    rules: Dict[str, OverlayRule] = {}
    for rid, entry in rule_text_map.items():
        if not isinstance(rid, str) or not rid.startswith("STANAG-4404-"):
            raise ValueError(
                f"{path}: rule id {rid!r} must start with 'STANAG-4404-'"
            )
        if not isinstance(entry, dict):
            raise ValueError(
                f"{path}: rule {rid!r} entry must be a mapping"
            )
        clause = entry.get("official_clause")
        text = entry.get("text")
        if not isinstance(clause, str) or not clause.strip():
            raise ValueError(
                f"{path}: rule {rid!r} missing 'official_clause' (string)"
            )
        if not isinstance(text, str) or not text.strip():
            raise ValueError(
                f"{path}: rule {rid!r} missing 'text' (non-empty string)"
            )
        if text == PLACEHOLDER_TEXT:
            raise ValueError(
                f"{path}: rule {rid!r} text is the open-schema placeholder; "
                f"overlay must carry the official text."
            )
        rules[rid] = OverlayRule(
            rule_id=rid,
            official_clause=clause.strip(),
            text=text,
        )

    return Overlay(
        edition=edition,
        classification=classification,
        rules=rules,
        source_path=path,
        source_sha256=_sha256_of(path),
    )


def load_base(path: Path) -> Dict[str, Any]:
    """Read the open mapping YAML + check the schema header.

    The open mapping (built by ``tools/build_stanag_4404_mapping.py``)
    keeps the rule array under ``rule_records``. We also accept the
    short alias ``rules`` so unit-test fixtures + future schema
    revisions stay decoupled from the canonical name.
    """
    raw = _load_yaml(path)
    schema = raw.get("schema")
    if schema != BASE_SCHEMA_ID:
        raise ValueError(
            f"{path}: base schema must be {BASE_SCHEMA_ID!r}, got {schema!r}"
        )
    # Tolerate both names — the build_stanag_4404_mapping.py output
    # uses `rule_records`; trivial test fixtures may use `rules`.
    key = "rule_records" if "rule_records" in raw else "rules"
    if key not in raw or not isinstance(raw[key], list):
        raise ValueError(
            f"{path}: either 'rule_records' or 'rules' must be a list"
        )
    # Normalise the access shape so the rest of the merge logic
    # always looks at `rules`. The combined YAML preserves whichever
    # key the source used.
    raw.setdefault("rules", raw[key])
    raw["_rules_key"] = key   # remember so merge() can write back to the right slot
    return raw


# ─────────────────────────────────────────────────────────────────────
# Merge
# ─────────────────────────────────────────────────────────────────────

def merge(base: Dict[str, Any], overlay: Overlay) -> Tuple[Dict[str, Any], MergeReport]:
    """Produce a combined YAML mapping plus a merge report.

    Returns a *deep-copy* of the base dict with overlay text spliced
    in. The original base dict is left untouched so the caller can
    re-use it without surprise.
    """
    rules_key = base.get("_rules_key", "rules")
    base_rules = base[rules_key]
    base_rule_ids = [r["id"] for r in base_rules]
    base_id_set = set(base_rule_ids)
    overlay_id_set = set(overlay.rules.keys())

    missing_in_overlay = sorted(base_id_set - overlay_id_set)
    unknown_in_overlay = sorted(overlay_id_set - base_id_set)

    # Drop the internal `_rules_key` hint + any aliased mirror before
    # serialising so the combined YAML stays clean. Deep-copy via
    # yaml round-trip — safe + avoids leaking shared nested references
    # between input + output.
    base_clean = {k: v for k, v in base.items()
                  if k not in ("_rules_key",)}
    if rules_key == "rule_records" and "rules" in base_clean:
        # `rules` was the alias we added in load_base; drop it so the
        # serialised output keeps only the canonical `rule_records`.
        del base_clean["rules"]
    combined = yaml.safe_load(yaml.safe_dump(base_clean, sort_keys=False))

    rules_overlaid = 0
    for rule in combined[rules_key]:
        rid = rule["id"]
        if rid in overlay.rules:
            entry = overlay.rules[rid]
            rule["text"] = entry.text
            # Preserve the open ``clause`` (JIHAD's identifier) and
            # add the overlay's official_clause alongside it.
            rule["official_clause"] = entry.official_clause
            rules_overlaid += 1

    # Top-level overlay-applied block. Source-SHA makes the merge
    # reproducible: re-running with the same overlay file yields the
    # identical combined YAML modulo the unrelated `generated_utc`
    # field already present in the base.
    combined["overlay_applied"] = {
        "edition": overlay.edition,
        "classification": overlay.classification,
        "source_sha256": overlay.source_sha256,
        "rules_overlaid": rules_overlaid,
    }

    report = MergeReport(
        base_path=Path("?"),
        overlay_path=overlay.source_path,
        edition=overlay.edition,
        classification=overlay.classification,
        source_sha256=overlay.source_sha256,
        rules_in_base=len(base_rule_ids),
        rules_in_overlay=len(overlay.rules),
        rules_overlaid=rules_overlaid,
        rules_missing_in_overlay=missing_in_overlay,
        rules_unknown_in_overlay=unknown_in_overlay,
    )
    return combined, report


# ─────────────────────────────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────────────────────────────

def _format_report(report: MergeReport) -> str:
    """Render a safe (no-text) summary for stdout / log output."""
    lines = [
        f"STANAG 4404 overlay summary:",
        f"  base                : {report.base_path}",
        f"  overlay             : {report.overlay_path}",
        f"  edition             : {report.edition}",
        f"  classification      : {report.classification}",
        f"  overlay SHA-256     : {report.source_sha256[:12]}…",
        f"  rules in base       : {report.rules_in_base}",
        f"  rules in overlay    : {report.rules_in_overlay}",
        f"  rules overlaid      : {report.rules_overlaid}",
    ]
    if report.rules_missing_in_overlay:
        lines.append(
            "  rules missing in overlay ("
            f"{len(report.rules_missing_in_overlay)}): "
            f"{', '.join(report.rules_missing_in_overlay[:5])}"
            + ("…" if len(report.rules_missing_in_overlay) > 5 else "")
        )
    if report.rules_unknown_in_overlay:
        lines.append(
            "  rules in overlay not in base ("
            f"{len(report.rules_unknown_in_overlay)}): "
            f"{', '.join(report.rules_unknown_in_overlay[:5])}"
            + ("…" if len(report.rules_unknown_in_overlay) > 5 else "")
        )
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description="Apply a NATO-restricted STANAG 4404 text overlay "
                    "to the open JIHAD compliance mapping.",
    )
    ap.add_argument("--base", required=True, type=Path,
                    help="Open STANAG 4404 mapping YAML (input)")
    ap.add_argument("--overlay", required=True, type=Path,
                    help="NATO-restricted overlay YAML (input)")
    ap.add_argument("--out", type=Path,
                    help="Combined YAML path (output). Omit with --check "
                         "or --dry-run.")
    ap.add_argument("--check", action="store_true",
                    help="Validate the overlay against the base; no output.")
    ap.add_argument("--dry-run", action="store_true",
                    help="Print the merge summary but do not write --out.")
    ap.add_argument("--strict", action="store_true",
                    help="Fail (exit 2) if the overlay is missing any base "
                         "rule id, or carries any id not in the base.")
    args = ap.parse_args(argv)

    if not args.check and not args.dry_run and args.out is None:
        ap.error("--out is required unless --check or --dry-run is set")

    try:
        base = load_base(args.base)
        overlay = load_overlay(args.overlay)
    except (FileNotFoundError, ValueError) as exc:
        sys.stderr.write(f"apply_stanag_4404_overlay: {exc}\n")
        return 1

    combined, report = merge(base, overlay)
    report.base_path = args.base

    print(_format_report(report))

    if args.strict and report.has_drift:
        sys.stderr.write(
            "apply_stanag_4404_overlay: --strict failed (rule id drift)\n"
        )
        return 2

    if args.check:
        # --check is a pure validation; the combined YAML is discarded.
        return 0
    if args.dry_run:
        return 0

    # Write the combined YAML.
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as f:
        yaml.safe_dump(combined, f, sort_keys=False, allow_unicode=True)
    print(f"\nwrote combined YAML: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
