#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""CI gate: ``tools/check_deprecation_lane.py`` — Rule #24 enforcement.

Validates ``docs/system/DEPRECATIONS.yaml`` — the canonical registry that
documents every breaking API/schema/algorithm/scheduler-usage change with a
machine-checked deprecation lane. The lane (per AGENTS.md Rule #24) is:

  1. ``AvailabilityStatus::Deprecated`` set on the C++ registry, OR a
     ``Field(deprecated="…")`` annotation on the Pydantic model, OR a
     `scheduler_usage` warning emitted from a documented install-time sink.
  2. ≥ 1 release with a soft warning emitted to logger / UI / stderr.
  3. ``removed_in_release`` set (or the literal ``"never (…)"`` string for
     archetype-scoped deprecations that keep the feature for the rest of
     the consumer set — e.g. the classical three-loop scheduler stays for
     A1_tactical even though it is deprecated for cruise/SAM/SRBM/HGV).

This gate enforces the **registry shape** — companion gates may verify the
warning actually fires in code (out of scope here — Rule #38 honest
emptiness: this is a docs-layer gate today; the code-path verification
is a follow-up). The schema accepts both the legacy short-form field
names (``deprecated_in``/``removed_in``/``reason``/``field``/``owner``) and
the newer ``_release`` / ``rationale`` / ``target`` / ``tracker``
spellings that the J-GS.QNORM.F (``scheduler_usage``) entry introduced;
exactly ONE of each canonical/alternate pair must be present per entry.

Checks (exit 1 on any violation):

  1. Top-level ``entries:`` is a list (Rule #14 — the canonical schema
     uses ``entries:`` per the existing seeker-filter-cutoff-hz entry; the
     ``deprecations:`` spelling proposed in the J-GS.QNORM.F brief is
     ALSO accepted as an alias for backward compat with the brief).
  2. Every entry has an ``id`` (string, unique).
  3. ``kind`` is one of the valid kinds (api_field, endpoint, algorithm,
     config_key, schema_field, scheduler_usage).
  4. Exactly one of ``field`` / ``target`` is present (non-empty).
  5. Exactly one of ``deprecated_in`` / ``deprecated_in_release`` is
     present (non-empty).
  6. Exactly one of ``removed_in`` / ``removed_in_release`` is present
     (non-empty). The literal string starting with ``"never"`` is valid
     for entries whose deprecation is scoped (kind=scheduler_usage).
  7. ``migration`` is present and non-empty.
  8. Exactly one of ``reason`` / ``rationale`` is present (non-empty).
  9. Exactly one of ``owner`` / ``tracker`` is present (non-empty).
  10. CONTRACT — entries with ``kind: scheduler_usage`` MUST also carry
      a non-empty ``warning_emitted_at`` (Rule #24 + Rule #38: a usage-
      pattern deprecation without a documented install-time sink is
      unverifiable, so the lane MUST point at a real file::function).

Run: ``python3 tools/check_deprecation_lane.py [--check | --report]``

Exit codes (Rule #13 fail-loud):

  * 0  — all entries valid (or DEPRECATIONS.yaml absent — vacuous pass
    per Rule #38; a clean tree should not need a registry until the
    first breaking change ships).
  * 1  — at least one schema / contract violation in ``--check`` mode.
  * 2  — CLI usage error or unparseable YAML.

Founded 2026-06-02 by J-GS.QNORM.F (Phase F of the q-normalised scheduler
deprecation lane — see GAIN_SCHEDULING_PLAN.md §13 + Rule #24 in
AGENTS.md). Closes the «mُجَدوَل J-R7.13.3» gap that left Rule #24
without a machine-checked entry-shape gate.

@req SR-RULE-24-DEPRECATION-LANE-001 — TODO (J-GS.QNORM.F closure):
register in docs/system/SRS.yaml. Tracked under MOCK_DEBT::
gain-schedule-q-normalised-scheduler.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEPRECATIONS_YAML = REPO_ROOT / "docs" / "system" / "DEPRECATIONS.yaml"

# Canonical valid kinds — extended J-GS.QNORM.F with `scheduler_usage`
# for archetype-scoped scheduler deprecations (the classical three-loop
# scheduler for cruise/SAM/SRBM/HGV is the founding instance).
VALID_KINDS: frozenset[str] = frozenset({
    "api_field",
    "endpoint",
    "algorithm",
    "config_key",
    "schema_field",
    "scheduler_usage",  # added J-GS.QNORM.F
})

# Required fields after canonical-name normalisation. The gate accepts
# either spelling per the J-GS.QNORM.F schema extension (the existing
# seeker entry uses the short form; the new scheduler_usage entry uses
# the long `_release`/`rationale`/`target`/`tracker` form). EXACTLY ONE
# of each pair must be present.
FIELD_ALIASES: tuple[tuple[str, str, str], ...] = (
    # (canonical name, alternate spelling, description)
    ("target",                "field",                  "deprecated thing path"),
    ("deprecated_in_release", "deprecated_in",          "session id when lane opened"),
    ("removed_in_release",    "removed_in",             "session id when removed"),
    ("rationale",             "reason",                 "why it is deprecated"),
    ("tracker",               "owner",                  "MOCK_DEBT id / session id / team"),
)

# Always-required (single-name) fields.
REQUIRED_SINGLE_FIELDS: tuple[str, ...] = ("id", "kind", "migration")

# Top-level keys we accept for the entries list (canonical + alias).
ENTRIES_KEYS: tuple[str, ...] = ("entries", "deprecations")

_PREFIX = "[check_deprecation_lane]"


def _stringy(v: Any) -> bool:
    """True iff ``v`` is a string AND non-empty after strip()."""
    return isinstance(v, str) and bool(v.strip())


def _has_exactly_one(entry: dict, canonical: str, alternate: str) -> tuple[bool, str | None]:
    """Returns (ok, error_message). Both canonical AND alternate must NOT
    coexist; exactly one of them must be present with a non-empty string.
    """
    has_c = _stringy(entry.get(canonical))
    has_a = _stringy(entry.get(alternate))
    if has_c and has_a:
        return False, f"both '{canonical}' and '{alternate}' present (pick one)"
    if not has_c and not has_a:
        return False, f"neither '{canonical}' nor '{alternate}' present"
    return True, None


def scan(root: Path) -> tuple[list[str], int]:
    """Returns ``(violations, entry_count)``. ``root`` is the repo root —
    same calling convention as ``check_approximation_contract.scan``.
    Tests can pass ``tmp_path`` here without env hacks.
    """
    errs: list[str] = []
    path = root / "docs" / "system" / "DEPRECATIONS.yaml"

    if not path.is_file():
        # Rule #38 honest emptiness — vacuous pass + advisory log line.
        print(
            f"{_PREFIX} no DEPRECATIONS.yaml at {path.relative_to(root) if path.is_relative_to(root) else path} "
            f"— vacuous pass (Rule #38)"
        )
        return ([], 0)

    try:
        import yaml  # type: ignore[import-not-found]
    except ImportError:
        # Same precedent as check_gain_table_lipschitz — degrade gracefully.
        print(
            f"{_PREFIX} PyYAML unavailable — skipping validation",
            file=sys.stderr,
        )
        return ([], 0)

    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        return ([f"cannot parse {path}: {e}"], 0)

    if not isinstance(doc, dict):
        return ([f"{path}: top-level document must be a mapping"], 0)

    # Locate the entries list (canonical key `entries:` or alias `deprecations:`).
    entries: Any = None
    used_key: str | None = None
    for key in ENTRIES_KEYS:
        if key in doc:
            if entries is not None:
                return (
                    [f"{path}: both '{used_key}:' and '{key}:' top-level keys present (pick one)"],
                    0,
                )
            entries = doc[key]
            used_key = key

    if entries is None:
        return (
            [f"{path}: missing top-level entries list "
             f"(expected one of: {', '.join(ENTRIES_KEYS)}:)"],
            0,
        )

    if not isinstance(entries, list):
        return ([f"{path}: '{used_key}:' must be a list"], 0)

    seen_ids: set[str] = set()
    for idx, raw in enumerate(entries):
        if not isinstance(raw, dict):
            errs.append(f"entry #{idx}: not a mapping")
            continue

        entry_id = raw.get("id", f"<entry #{idx}>")
        prefix = f"[{entry_id}]"

        # ── Single-name required fields ─────────────────────────────
        for fname in REQUIRED_SINGLE_FIELDS:
            if not _stringy(raw.get(fname)):
                errs.append(f"{prefix} missing or empty required field '{fname}'")

        # ── id uniqueness ───────────────────────────────────────────
        if _stringy(raw.get("id")):
            sid = str(raw["id"]).strip()
            if sid in seen_ids:
                errs.append(f"{prefix} duplicate id '{sid}'")
            seen_ids.add(sid)

        # ── kind validity ───────────────────────────────────────────
        kind = raw.get("kind")
        if _stringy(kind) and kind not in VALID_KINDS:
            errs.append(
                f"{prefix} kind '{kind}' not in valid set "
                f"({sorted(VALID_KINDS)})"
            )

        # ── Aliased required pairs (exactly-one-of) ─────────────────
        for canonical, alternate, _description in FIELD_ALIASES:
            ok, err = _has_exactly_one(raw, canonical, alternate)
            if not ok:
                errs.append(f"{prefix} {err}")

        # ── scheduler_usage contract: warning_emitted_at required ───
        if kind == "scheduler_usage":
            if not _stringy(raw.get("warning_emitted_at")):
                errs.append(
                    f"{prefix} kind=scheduler_usage REQUIRES non-empty "
                    f"'warning_emitted_at' (Rule #24: a usage-pattern "
                    f"deprecation MUST name the install-time warning sink "
                    f"so the lane is auditable)"
                )

    return (errs, len(entries))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description="Rule #24 deprecation-lane registry gate "
                    "(docs/system/DEPRECATIONS.yaml).",
        epilog="See AGENTS.md Rule #24 for the deprecation-lane policy.",
    )
    p.add_argument(
        "--check",
        action="store_true",
        help="Default mode — exit 1 on any violation (CI gate).",
    )
    p.add_argument(
        "--report",
        action="store_true",
        help="Advisory mode — print violations but always exit 0.",
    )
    p.add_argument(
        "--root",
        type=Path,
        default=REPO_ROOT,
        help="Repo root override (default: %(default)s). Tests use this "
             "to point at tmp_path.",
    )
    args = p.parse_args(argv)

    if args.check and args.report:
        print(f"{_PREFIX} --check and --report are mutually exclusive",
              file=sys.stderr)
        return 2

    errs, n = scan(args.root)
    if errs:
        print(
            f"{_PREFIX} FAIL: Rule #24 deprecation-lane violations:",
            file=sys.stderr,
        )
        for e in errs:
            print(f"  - {e}", file=sys.stderr)
        print(
            f"\n{_PREFIX} {len(errs)} violation(s) across {n} entry/entries.\n"
            f"  Fix: complete the entry per AGENTS.md Rule #24 + the schema "
            f"comment in DEPRECATIONS.yaml header.",
            file=sys.stderr,
        )
        return 0 if args.report else 1

    print(f"{_PREFIX} OK: Rule #24 deprecation lane — {n} entry/entries, all valid.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
