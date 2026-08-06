#!/usr/bin/env python3
"""Rule #78 — Hash Stability Under Schema Evolution Discipline.

CI gate that catches accidental schema changes that would silently
break the hash of every stored signed record. Reads
``docs/system/HASH_STABILITY_FIXTURES.yaml``, recomputes each
fixture's hash via the live ``_hash_stability`` recipe, and asserts
byte-identical output.

WHEN THIS GATE FAILS — interpreting the output
==============================================

Output: ``[FAIL] <fixture_id>: expected <X> got <Y>``

Means: a schema change in the codebase has moved the hash of an
exemplar that was sealed at fixture creation time. Three legitimate
responses (in order of preference):

  1. **Revert the schema change.** The fixture exists to keep v1
     stable; if your change moves an existing record's hash, every
     signed record in production is now unverifiable.

  2. **Make the change Optional + None-defaulted.** If you need a
     new field, declare it ``Optional[X] = None``. The v1 hash
     recipe uses ``exclude_none=True`` so the new field doesn't
     enter the hash until someone populates it — backward-compat
     preserved.

  3. **Bump to v2 + ship a migration.** If the change is unavoidable
     (e.g. flipping a non-None default), this is the heavy hammer:
        a. Add ``compute_draft_hash_v2`` in ``_hash_stability.py``
           alongside v1.
        b. Bump ``CURRENT_DRAFT_HASH_VERSION`` to 2.
        c. Ship ``tools/migrate_hash_schema.py --to-version 2`` and
           run it on every deployment before the new code lands.
        d. Add new fixtures for v2 in ``HASH_STABILITY_FIXTURES.yaml``
           (legacy v1 entries stay frozen forever).

USAGE
=====

  python3 tools/check_hash_stability.py [--check | --report | --json]

Modes:
  --check  (default) — exit 0 on success, 1 on any drift. Use in CI.
  --report — same as --check but always exits 0 (advisory mode for
             the early-adoption window).
  --json   — emit machine-readable JSON to stdout instead of human
             text. Useful for CI dashboards.

@req Rule #78 (Hash Stability Under Schema Evolution Discipline)
     + Rule #20 (Determinism — gate output is deterministic)
     + Rule #13 (Fail-Loud — non-zero exit on drift, never silent)
     + Rule #59 (Test-the-Tester — gate has its own unit tests in
                 ``tools/tests/test_check_hash_stability.py``)
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

# Add py_glue to sys.path so we can import the live `_hash_stability` recipes.
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "py_glue"))

import yaml  # PyYAML — already a transitive dep

from m13_py.server import _hash_stability  # noqa: E402


FIXTURES_PATH = REPO_ROOT / "docs" / "system" / "HASH_STABILITY_FIXTURES.yaml"


# ---------------------------------------------------------------------------
# Data types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FixtureResult:
    """Outcome of recomputing one fixture's hash."""

    fixture_id: str
    kind: str
    algorithm_version: int
    expected_hash: str
    actual_hash: Optional[str]
    ok: bool
    error: Optional[str]  # populated on dispatcher / parse failure

    def to_dict(self) -> Dict[str, Any]:
        return {
            "fixture_id": self.fixture_id,
            "kind": self.kind,
            "algorithm_version": self.algorithm_version,
            "expected_hash": self.expected_hash,
            "actual_hash": self.actual_hash,
            "ok": self.ok,
            "error": self.error,
        }


# ---------------------------------------------------------------------------
# Fixture loading + validation
# ---------------------------------------------------------------------------


def load_fixtures(path: Path = FIXTURES_PATH) -> Dict[str, Any]:
    """Load + minimally validate the fixtures YAML.

    Raises ``FileNotFoundError`` if the file is missing,
    ``ValueError`` if the top-level shape is wrong. Per-fixture
    schema validation happens in :func:`recompute_fixture` so the
    caller can decide whether a bad fixture is a fatal error (CI) or
    a recoverable one (dashboard).
    """
    if not path.exists():
        raise FileNotFoundError(
            f"hash-stability fixtures not found at {path}. "
            f"Rule #78 requires this file to exist — run "
            f"`python3 tools/regenerate_hash_stability_fixtures.py` "
            f"to seed it."
        )
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(
            f"{path}: top-level must be a mapping, got {type(raw).__name__}"
        )
    if "fixtures" not in raw or not isinstance(raw["fixtures"], list):
        raise ValueError(
            f"{path}: missing or non-list `fixtures` field"
        )
    return raw


def _validate_fixture_shape(fix: Dict[str, Any]) -> Optional[str]:
    """Return None if the fixture is well-shaped; an error string otherwise."""
    required = {"id", "kind", "algorithm_version", "expected_hash", "payload"}
    missing = required - set(fix.keys())
    if missing:
        return f"missing fields: {sorted(missing)}"
    if not isinstance(fix["id"], str) or not fix["id"]:
        return "`id` must be a non-empty string"
    if not isinstance(fix["kind"], str):
        return "`kind` must be a string"
    if not isinstance(fix["algorithm_version"], int) or fix["algorithm_version"] < 1:
        return "`algorithm_version` must be a positive int"
    exp = fix["expected_hash"]
    if not isinstance(exp, str) or len(exp) != 64:
        return "`expected_hash` must be a 64-char hex string"
    try:
        int(exp, 16)
    except ValueError:
        return "`expected_hash` is not valid hex"
    if not isinstance(fix["payload"], dict):
        return "`payload` must be a mapping"
    return None


# ---------------------------------------------------------------------------
# Recipe routing
# ---------------------------------------------------------------------------


# Kinds → exclude_keys (mirrors the per-domain `_HASH_EXCLUDE` constants).
# We embed the values here (rather than importing) so the gate can run
# without pulling in the full server module at startup — the fixture's
# `payload` is already the post-exclude dict, so this set is only a
# defense against a future fixture that accidentally embeds the
# excluded keys.
_KIND_TO_EXCLUDE_KEYS: Dict[str, frozenset] = {
    "mission_draft": frozenset({"createdAt", "lastEditedAt"}),
    "vehicle_draft": frozenset({"createdAt", "lastEditedAt"}),
}


def recompute_fixture(fix: Dict[str, Any]) -> FixtureResult:
    """Recompute a fixture's hash via the live dispatcher.

    Returns a :class:`FixtureResult` regardless of outcome — even
    on parse / dispatcher errors. The caller decides whether errors
    are fatal (the CI mode treats every non-ok result as a failure).
    """
    shape_err = _validate_fixture_shape(fix)
    if shape_err is not None:
        return FixtureResult(
            fixture_id=str(fix.get("id", "<unknown>")),
            kind=str(fix.get("kind", "<unknown>")),
            algorithm_version=int(fix.get("algorithm_version", 0) or 0),
            expected_hash=str(fix.get("expected_hash", "")),
            actual_hash=None,
            ok=False,
            error=f"bad fixture shape: {shape_err}",
        )

    fixture_id = fix["id"]
    kind = fix["kind"]
    version = fix["algorithm_version"]
    expected = fix["expected_hash"]
    payload = fix["payload"]

    if kind not in _KIND_TO_EXCLUDE_KEYS:
        return FixtureResult(
            fixture_id=fixture_id,
            kind=kind,
            algorithm_version=version,
            expected_hash=expected,
            actual_hash=None,
            ok=False,
            error=(
                f"unknown kind '{kind}'. Supported: "
                f"{sorted(_KIND_TO_EXCLUDE_KEYS.keys())}. Add a new "
                f"kind by extending `_KIND_TO_EXCLUDE_KEYS` in this "
                f"gate + the canonical excluded-key set on the "
                f"server-side module."
            ),
        )

    try:
        actual = _hash_stability.dispatch_draft_hash(
            payload,
            exclude_keys=_KIND_TO_EXCLUDE_KEYS[kind],
            version=version,
        )
    except _hash_stability.UnknownDraftHashAlgorithmError as exc:
        return FixtureResult(
            fixture_id=fixture_id,
            kind=kind,
            algorithm_version=version,
            expected_hash=expected,
            actual_hash=None,
            ok=False,
            error=f"unsupported algorithm version: {exc}",
        )

    return FixtureResult(
        fixture_id=fixture_id,
        kind=kind,
        algorithm_version=version,
        expected_hash=expected,
        actual_hash=actual,
        ok=(actual == expected),
        error=None,
    )


# ---------------------------------------------------------------------------
# Driver
# ---------------------------------------------------------------------------


def run_checks(
    fixtures_path: Path = FIXTURES_PATH,
) -> List[FixtureResult]:
    """Load every fixture + recompute every hash. Returns the results.

    A higher-level driver decides whether failures are CI-fatal."""
    raw = load_fixtures(fixtures_path)
    results: List[FixtureResult] = []
    for fix in raw["fixtures"]:
        results.append(recompute_fixture(fix))
    return results


def _format_human(results: List[FixtureResult]) -> str:
    """Pretty-print results for the terminal."""
    lines: List[str] = []
    lines.append(
        f"Rule #78 — Hash Stability Under Schema Evolution Discipline"
    )
    lines.append("=" * 70)
    fail_count = 0
    for r in results:
        if r.ok:
            lines.append(f"  [OK]   {r.fixture_id} ({r.kind} v{r.algorithm_version})")
        elif r.error:
            lines.append(
                f"  [SKIP] {r.fixture_id} ({r.kind} v{r.algorithm_version}): {r.error}"
            )
            fail_count += 1
        else:
            lines.append(
                f"  [FAIL] {r.fixture_id} ({r.kind} v{r.algorithm_version})\n"
                f"         expected: {r.expected_hash}\n"
                f"         actual:   {r.actual_hash}"
            )
            fail_count += 1

    lines.append("-" * 70)
    ok_count = sum(1 for r in results if r.ok)
    lines.append(
        f"Summary: {ok_count}/{len(results)} fixtures OK, "
        f"{fail_count} drift(s) detected."
    )

    if fail_count:
        lines.append("")
        lines.append(
            "Rule #78 contract violated. Three legitimate responses:\n"
            "  1. Revert the schema change.\n"
            "  2. Make the new field Optional[X] = None (hash unchanged).\n"
            "  3. Ship a v2 algorithm + migration (heavy hammer)."
        )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Rule #78 hash-stability gate. Recomputes every fixture in "
            "HASH_STABILITY_FIXTURES.yaml and asserts byte-identical hashes."
        )
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="(default) exit 1 on any drift. Used by CI.",
    )
    parser.add_argument(
        "--report",
        action="store_true",
        help="Print results but always exit 0 (advisory mode).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON instead of human text.",
    )
    parser.add_argument(
        "--fixtures",
        type=Path,
        default=FIXTURES_PATH,
        help=f"Path to the fixtures file (default: {FIXTURES_PATH}).",
    )
    args = parser.parse_args()

    try:
        results = run_checks(args.fixtures)
    except (FileNotFoundError, ValueError) as exc:
        msg = f"FATAL: {exc}"
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc), "results": []}))
        else:
            print(msg, file=sys.stderr)
        # In report mode a missing fixtures file is still a fatal config
        # error — the gate can't honestly report success on an empty set.
        return 1

    if args.json:
        ok = all(r.ok for r in results)
        print(json.dumps(
            {
                "ok": ok,
                "results": [r.to_dict() for r in results],
                "total": len(results),
                "passed": sum(1 for r in results if r.ok),
                "failed": sum(1 for r in results if not r.ok),
            },
            indent=2,
        ))
    else:
        print(_format_human(results))

    any_failures = any(not r.ok for r in results)
    if args.report:
        return 0
    return 1 if any_failures else 0


if __name__ == "__main__":
    sys.exit(main())
