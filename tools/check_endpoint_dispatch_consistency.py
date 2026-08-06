#!/usr/bin/env python3
"""tools/check_endpoint_dispatch_consistency.py — Rule #84 CI gate.

For every endpoint pair registered in `ENDPOINT_DISPATCH_PAIRS.yaml`,
verify that:

  1. The pre-flight endpoint file + function exist.
  2. The runtime endpoint file + function exist.
  3. The pre-flight dispatch_check helper exists in the pre-flight file.
  4. The pre-flight imports the SAME runnable-set SSOT the runtime uses
     (no copy-paste of the runnable set in the pre-flight). This is the
     Rule #23 invariant that closes the dispatch drift FROM THE SOURCE
     — if the two endpoints both reference RUNNABLE_NAVIGATION_BACKENDS,
     they CANNOT disagree on what's runnable.
  5. The non_runnable_reason_map (e.g. NAV_NON_RUNNABLE_REASON) exists
     in the runtime module — the same dict the pre-flight quotes from.
  6. Pre-flight + runtime modules import from EACH OTHER for the runnable
     set (the actual smoking-gun check that proves the cross-endpoint
     guarantee — pre-flight imports the runtime's SSOT, runtime owns it).

This is the founding gate for Rule #84 (Endpoint Dispatch Consistency),
established 2026-06-05 in session J-D4.RULE84.1 after discovering the
D4 catastrophic drift (chain backend validates on /validate, 422s on
/runs). The gate ships blocking-from-day-one because the founding
shipped clean — zero regression, 261 + 15 tests green.

Modes:
  --report   Emit findings, exit 0 (advisory).
  --check    Exit 1 on any drift (the default in CI).
  --json     Machine-readable manifest of every pair's check results.

@req SR-RULE84-001 Rule #84 — Endpoint Dispatch Consistency
@req Rule #59      Test-the-tester compliance — see
                   tools/tests/test_check_endpoint_dispatch_consistency.py
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
REGISTRY = REPO_ROOT / "docs" / "system" / "ENDPOINT_DISPATCH_PAIRS.yaml"

REQUIRED_PAIR_KEYS = {"id", "status", "field", "pre_flight", "runtime"}
REQUIRED_PRE_FLIGHT_KEYS = {"endpoint", "file", "function", "accepted_via"}
REQUIRED_RUNTIME_KEYS = {
    "endpoint", "file", "function", "accepted_via",
}
ENFORCED_REQUIRES = {"founding_session"}
DEFERRED_REQUIRES = {"tracker", "remove_by_session"}
VALID_STATUSES = {"enforced", "deferred"}


def load_registry(path: Path = REGISTRY) -> Dict[str, Any]:
    """Read + parse the registry. Returns {} when missing (fresh checkout)."""
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8")
    data = yaml.safe_load(text) or {}
    if not isinstance(data, dict):
        raise ValueError(
            f"{path.name}: top-level must be a mapping, got {type(data).__name__}"
        )
    return data


def _file_contains_symbol(file_path: Path, symbol: str) -> bool:
    """Grep-style existence check for a top-level def / variable / class.

    Looks for: `def <symbol>(`, `class <symbol>(`, `class <symbol>:`,
    `<symbol> = `, `<symbol>: ` (typed assignment, Pydantic Field, ...).
    Used to confirm both endpoints + the dispatch_check helper + the
    runnable-set SSOT exist where the registry claims they do.
    """
    if not file_path.exists():
        return False
    text = file_path.read_text(encoding="utf-8")
    patterns = [
        rf"\bdef\s+{re.escape(symbol)}\s*\(",
        rf"\bclass\s+{re.escape(symbol)}\s*[\(\:]",
        rf"^{re.escape(symbol)}\s*[:=]",
    ]
    for pat in patterns:
        if re.search(pat, text, re.MULTILINE):
            return True
    return False


# J-NCS.D1 (2026-06-05) — Rule #84 MDB sub-clause helper.
#
# The founding Rule #84 gate operates on Python ↔ Python pairs
# (one HTTP endpoint validates the catalog enum, the other dispatches
# against a runnable set, both share the SSOT via Python imports).
# The J-NCS.D1 extension adds a YAML-shaped pre-flight: `MDB.yaml`'s
# `algorithms:` block IS the wizard's catalog (it's what the operator's
# wizard picker reads), but the runtime dispatches against the Python
# `RUNNABLE_*_BACKENDS` frozensets in `gnc_factories.py`. The two MUST
# agree — otherwise a passthrough_control entry can land in MDB.yaml,
# the wizard renders it, the operator picks it, and the run silently
# falls back to the legacy `fins` allocation (the J-NCS.A1 scenario
# pre-fix).
#
# The check is reusable in shape (same `_check_pair` invariants) but
# the underlying file operation is YAML key lookup, not Python AST grep
# — so this sibling helper lands next to `_file_contains_symbol` and
# the registry entry simply sets `pre_flight.file: docs/system/MDB.yaml`
# to opt into the YAML path.
def _yaml_contains_key(yaml_path: Path, key_path: List[str],
                       target_key: str) -> bool:
    """Check if a YAML file contains ``target_key`` under ``key_path``.

    Sibling of :func:`_file_contains_symbol` for YAML-shaped pre-flights
    (J-NCS.D1). The existing helper works on Python AST grep; this one
    walks a nested YAML mapping. Same return contract (bool), same usage
    pattern.

    Example::

        _yaml_contains_key(MDB_YAML, ["algorithms"], "passthrough")
        # ⇒ True when MDB.yaml has `algorithms.passthrough:` defined.
    """
    if not yaml_path.exists():
        return False
    try:
        data = yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError:
        return False
    cursor: Any = data
    for segment in key_path:
        if not isinstance(cursor, dict):
            return False
        cursor = cursor.get(segment, {})
    return isinstance(cursor, dict) and target_key in cursor


def _file_imports_symbol_from(file_path: Path, symbol: str,
                              source_module_hint: str = "") -> bool:
    """Verify the pre-flight imports the symbol — the SSOT invariant.

    Rule #84 invariant: the pre-flight check helper MUST reference the
    SAME runnable-set frozenset/dict the runtime dispatches against. If
    we see ``from .X import RUNNABLE_NAVIGATION_BACKENDS`` (or
    ``from .X import (..., RUNNABLE_NAVIGATION_BACKENDS, ...)``) in the
    pre-flight, we know the two endpoints share the SSOT — refactor-proof.

    ``source_module_hint``: optional substring the import line must contain
    (e.g. ``"gnc_factories"``) to disambiguate identically-named symbols
    that might live in multiple modules.
    """
    if not file_path.exists():
        return False
    text = file_path.read_text(encoding="utf-8")
    # Look for the symbol in an import statement. We accept:
    #   from .X import SYM
    #   from .X import (SYM, ...)
    #   from .X import (... SYM,)
    # but reject plain top-level definitions (that would mean the
    # pre-flight DEFINES its own copy — a Rule #23 violation).
    import_pat = re.compile(
        rf"^\s*from\s+[\w\.\s]+\s+import\s+(?:\(|\b)[^()]*\b{re.escape(symbol)}\b",
        re.MULTILINE,
    )
    for match in import_pat.finditer(text):
        # When a hint is provided, the matching import line must include
        # the substring (so we know it's the right module).
        if source_module_hint and source_module_hint not in match.group(0):
            continue
        return True
    # Multi-line import: `from X import (\n  A,\n  B,\n  SYM,\n)`.
    block_pat = re.compile(
        r"^\s*from\s+([\w\.\s]+)\s+import\s+\(([^)]+)\)",
        re.MULTILINE | re.DOTALL,
    )
    for match in block_pat.finditer(text):
        from_path = match.group(1).strip()
        body = match.group(2)
        if source_module_hint and source_module_hint not in from_path:
            continue
        # Each line in the body is an identifier (possibly with trailing
        # comma + comment); test whole-token to avoid substring matches
        # like 'RUNNABLE_NAVIGATION_BACKENDS' matching 'RUNNABLE_X'.
        for token in re.split(r"[,\s]+", body):
            stripped = token.strip()
            if stripped == symbol:
                return True
    return False


def _is_mdb_subclause_pair(pair: Dict[str, Any]) -> bool:
    """J-NCS.D1 — true when the pre-flight is the MDB.yaml static manifest.

    The MDB sub-clause branches on the pre-flight file extension: a
    `.yaml` pre-flight means we run the YAML-shaped MDB-visible ⊆ Runnable
    check; a `.py` pre-flight means we run the founding Python-shaped
    SSOT-import check.
    """
    pre = pair.get("pre_flight") or {}
    pre_file = str(pre.get("file") or "")
    return pre_file.endswith(".yaml") or pre_file.endswith(".yml")


def _check_mdb_subclause(pair: Dict[str, Any]) -> List[str]:
    """J-NCS.D1 — MDB-visible ⊆ Runnable ∪ Hidden invariants.

    Run once per kind (control, guidance, navigation, allocation). For
    each kind the registry entry pins:

    * ``pre_flight.file`` = ``docs/system/MDB.yaml``
    * ``pre_flight.accepted_via`` = the kind name (e.g. ``"control"``)
    * ``runtime.file`` = ``py_glue/m13_py/server/gnc_factories.py``
    * ``runtime.accepted_via`` = the frozenset name
      (e.g. ``RUNNABLE_CONTROL_BACKENDS``)

    Two invariants:

    1. **MDB-visible ⊆ Runnable** — every backend the wizard renders MUST
       be runnable end-to-end. A wizard option the run pipeline rejects
       is the J-NCS.A1 catastrophic shape (operator picks
       ``passthrough_control``, run falls back to default).
    2. **Runnable \\ MDB-visible ⊆ hidden_debug_backends[kind]** — every
       runnable backend that ISN'T shown in the wizard MUST be explicitly
       opted out in ``hidden_debug_backends.<kind>`` with a rationale.
       This catches the OPPOSITE drift: the runtime grew a backend but
       nobody added the MDB entry, so the wizard silently ignores it.
    """
    issues: List[str] = []
    pre = pair.get("pre_flight") or {}
    runtime = pair.get("runtime") or {}

    mdb_path = REPO_ROOT / pre["file"]
    rt_path = REPO_ROOT / runtime["file"]
    if not mdb_path.exists():
        issues.append(f"pre_flight.file (MDB) does not exist: {pre['file']}")
        return issues
    if not rt_path.exists():
        issues.append(f"runtime.file does not exist: {runtime['file']}")
        return issues

    # Load MDB.yaml — we need both `algorithms:` and `hidden_debug_backends:`
    try:
        mdb = yaml.safe_load(mdb_path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        issues.append(f"failed to parse MDB.yaml: {exc}")
        return issues

    kind = pre.get("accepted_via")
    if not isinstance(kind, str) or not kind:
        issues.append(
            "pre_flight.accepted_via must be a non-empty kind string "
            "(control | guidance | navigation | allocation)"
        )
        return issues

    # MDB-visible = { id IN MDB.yaml::algorithms WHERE kind == <kind> }.
    # The MDB schema declares each algorithm under a YAML key + an explicit
    # `id:` override (the J-NCS.A1 codegen pattern). When `id:` is absent,
    # the YAML key IS the runtime id. We resolve both forms here.
    mdb_visible: set[str] = set()
    algorithms = mdb.get("algorithms") or {}
    if not isinstance(algorithms, dict):
        issues.append("MDB.yaml::algorithms must be a mapping")
        return issues
    for yaml_key, spec in algorithms.items():
        if not isinstance(spec, dict):
            continue
        spec_kind = spec.get("kind")
        if spec_kind != kind:
            continue
        # Prefer explicit `id:` (passthrough-control yaml_key, id: passthrough);
        # fall back to the YAML key.
        runtime_id = spec.get("id") or yaml_key
        if isinstance(runtime_id, str):
            mdb_visible.add(runtime_id)

    # Hidden = { ids explicitly opted out for this kind }.
    hidden_block = mdb.get("hidden_debug_backends") or {}
    if not isinstance(hidden_block, dict):
        issues.append("MDB.yaml::hidden_debug_backends must be a mapping")
        return issues
    hidden = hidden_block.get(kind) or []
    if not isinstance(hidden, list):
        issues.append(
            f"MDB.yaml::hidden_debug_backends.{kind} must be a list of ids"
        )
        return issues
    hidden_set: set[str] = {h for h in hidden if isinstance(h, str)}

    # Runnable = the frozenset in gnc_factories.py — extract by parsing
    # the source. The exact frozenset values must live in
    # `gnc_factories.RUNNABLE_*_BACKENDS`. We pull them via regex so the
    # gate doesn't require importing the server module (which transitively
    # pulls in FastAPI + pybind + half the universe — too heavy for CI).
    runnable_name = runtime.get("accepted_via")
    if not isinstance(runnable_name, str) or not runnable_name:
        issues.append(
            "runtime.accepted_via must be the frozenset name "
            "(e.g. RUNNABLE_CONTROL_BACKENDS)"
        )
        return issues

    runnable = _parse_runnable_frozenset(rt_path, runnable_name)
    if runnable is None:
        issues.append(
            f"could not locate `{runnable_name} = frozenset({{...}})` in "
            f"{runtime['file']} — the runnable-set extraction expects a "
            f"single literal frozenset declaration."
        )
        return issues

    # `hidden_debug_backends[kind]` semantics: ids the wizard hides from
    # the operator's runtime picker even though they may be catalog-visible
    # (e.g. an L1Adaptive controller that is a design-time tool, OR an
    # offline factor-graph nav backend). It serves as the explicit opt-out
    # on BOTH sides of the parity check — neither invariant should
    # complain about a backend in this list.

    # Invariant 1: (MDB-visible \ Hidden) ⊆ Runnable.
    # Every catalog entry the wizard EXPOSES to the operator must be
    # runnable end-to-end. Catalog-but-explicitly-hidden entries are OK.
    visible_to_operator = mdb_visible - hidden_set
    visible_but_not_runnable = sorted(visible_to_operator - runnable)
    if visible_but_not_runnable:
        issues.append(
            f"MDB-visible ids NOT in {runnable_name} and NOT in "
            f"hidden_debug_backends.{kind}: {visible_but_not_runnable}. "
            f"The wizard exposes them to the operator but the runner "
            f"cannot execute them — J-NCS.A1 catastrophic shape. Either "
            f"add to the runnable set, remove from MDB, or list under "
            f"hidden_debug_backends.{kind} with a justification."
        )

    # Invariant 2: Runnable \ MDB-visible \ Hidden = ∅.
    # Every runnable backend must be either in the catalog (operator-
    # facing) OR explicitly opted out via hidden_debug. The remaining
    # set is "the runner accepts it but nobody decided whether to expose
    # it" — silent drift.
    silent_runnable = sorted(runnable - mdb_visible - hidden_set)
    if silent_runnable:
        issues.append(
            f"Runnable ids NOT in MDB nor in hidden_debug_backends.{kind}: "
            f"{silent_runnable}. The runner accepts them but the wizard "
            f"can't render them, AND they aren't opted out explicitly — "
            f"silent drift. Either add to MDB.yaml::algorithms (with the "
            f"kind tag) or list under hidden_debug_backends.{kind} with "
            f"a justification."
        )

    return issues


def _parse_runnable_frozenset(rt_path: Path, name: str) -> set[str] | None:
    """Extract the literal ids inside ``<name> = frozenset({...})``.

    The check parses `gnc_factories.py` as text (regex) instead of
    importing the module — keeps the CI gate fast + avoids dragging
    pybind / FastAPI into the test runner. The frozenset MUST be a
    single-statement literal; we don't follow re-assignment.
    """
    if not rt_path.exists():
        return None
    text = rt_path.read_text(encoding="utf-8")
    pat = re.compile(
        rf"{re.escape(name)}\s*[:][^=]*=\s*frozenset\s*\(\s*\{{([^}}]*)\}}\s*\)",
        re.MULTILINE,
    )
    # Allow either typed or untyped assignment.
    match = pat.search(text)
    if match is None:
        pat2 = re.compile(
            rf"{re.escape(name)}\s*=\s*frozenset\s*\(\s*\{{([^}}]*)\}}\s*\)",
            re.MULTILINE,
        )
        match = pat2.search(text)
    if match is None:
        return None
    body = match.group(1)
    out: set[str] = set()
    for token in re.findall(r"['\"]([^'\"]+)['\"]", body):
        out.add(token)
    return out


def _check_pair(pair: Dict[str, Any]) -> List[str]:
    """Run all Rule #84 checks for a single pair. Returns list of issues."""
    issues: List[str] = []

    # 1. Schema completeness.
    missing_top = REQUIRED_PAIR_KEYS - set(pair.keys())
    if missing_top:
        issues.append(
            f"missing top-level keys: {sorted(missing_top)}"
        )
        return issues  # Can't continue without the basics.

    pair_id = pair["id"]
    status = pair["status"]

    # J-NCS.D1 — branch on file extension. MDB-shaped pre-flights run
    # the YAML-vs-runnable parity check instead of the Python-shaped
    # SSOT-import check. The founding Rule #84 invariants are not
    # applicable to a static-manifest pre-flight (there's no dispatch
    # helper to grep — the manifest is the dispatch).
    if _is_mdb_subclause_pair(pair):
        if status != "enforced":
            # We still accept deferred MDB pairs (founding 30-day grace),
            # but they need the tracker contract.
            if status == "deferred":
                missing_def = DEFERRED_REQUIRES - set(pair.keys())
                if missing_def:
                    issues.append(
                        f"status=deferred requires keys: {sorted(missing_def)}"
                    )
            else:
                issues.append(
                    f"status '{status}' not in {sorted(VALID_STATUSES)}"
                )
            return issues
        # Enforced MDB pair: require founding metadata + run the parity check.
        missing_enforced = ENFORCED_REQUIRES - set(pair.keys())
        if missing_enforced:
            issues.append(
                f"status=enforced requires keys: {sorted(missing_enforced)}"
            )
        issues.extend(_check_mdb_subclause(pair))
        return issues

    if status not in VALID_STATUSES:
        issues.append(
            f"status '{status}' not in {sorted(VALID_STATUSES)}"
        )

    pre_flight = pair.get("pre_flight") or {}
    runtime = pair.get("runtime") or {}
    missing_pre = REQUIRED_PRE_FLIGHT_KEYS - set(pre_flight.keys())
    missing_rt = REQUIRED_RUNTIME_KEYS - set(runtime.keys())
    if missing_pre:
        issues.append(
            f"pre_flight missing keys: {sorted(missing_pre)}"
        )
    if missing_rt:
        issues.append(
            f"runtime missing keys: {sorted(missing_rt)}"
        )
    if missing_pre or missing_rt:
        return issues

    if status == "enforced":
        # 2. dispatch_check helper required + must exist.
        if "dispatch_check" not in pre_flight:
            issues.append(
                "status=enforced requires pre_flight.dispatch_check"
            )
            return issues
        missing_enforced = ENFORCED_REQUIRES - set(pair.keys())
        if missing_enforced:
            issues.append(
                f"status=enforced requires keys: {sorted(missing_enforced)}"
            )
    elif status == "deferred":
        missing_deferred = DEFERRED_REQUIRES - set(pair.keys())
        if missing_deferred:
            issues.append(
                f"status=deferred requires keys: {sorted(missing_deferred)}"
            )

    # 3. File existence.
    pre_file = REPO_ROOT / pre_flight["file"]
    rt_file = REPO_ROOT / runtime["file"]
    if not pre_file.exists():
        issues.append(
            f"pre_flight.file does not exist: {pre_flight['file']}"
        )
    if not rt_file.exists():
        issues.append(
            f"runtime.file does not exist: {runtime['file']}"
        )
    if not pre_file.exists() or not rt_file.exists():
        return issues

    # 4. Symbol existence.
    if not _file_contains_symbol(pre_file, pre_flight["function"]):
        issues.append(
            f"pre_flight.function '{pre_flight['function']}' not found "
            f"in {pre_flight['file']}"
        )
    if not _file_contains_symbol(rt_file, runtime["function"]):
        issues.append(
            f"runtime.function '{runtime['function']}' not found "
            f"in {runtime['file']}"
        )

    if status == "enforced":
        # The dispatch_check helper lives in the pre-flight file.
        if not _file_contains_symbol(pre_file, pre_flight["dispatch_check"]):
            issues.append(
                f"pre_flight.dispatch_check '{pre_flight['dispatch_check']}' "
                f"not found in {pre_flight['file']}"
            )

    # 5. Runtime-side SSOT existence (the runnable set + the reason map).
    runnable_ssot = runtime["accepted_via"]
    if not _file_contains_symbol(rt_file, runnable_ssot):
        issues.append(
            f"runtime.accepted_via '{runnable_ssot}' not found in "
            f"{runtime['file']} (the runnable-set SSOT must live where "
            f"the runtime dispatches from — Rule #23)"
        )
    if "non_runnable_reason_map" in runtime:
        reason_map = runtime["non_runnable_reason_map"]
        if not _file_contains_symbol(rt_file, reason_map):
            issues.append(
                f"runtime.non_runnable_reason_map '{reason_map}' not found "
                f"in {runtime['file']} (the reason map must live with the "
                f"runnable set)"
            )

    if status == "enforced":
        # 6. The smoking-gun invariant: the pre-flight imports the runtime's
        # SSOT (Rule #23 single source — the gate's reason to exist).
        rt_module_hint = Path(runtime["file"]).stem  # e.g. "gnc_factories"
        if not _file_imports_symbol_from(
            pre_file, runnable_ssot, source_module_hint=rt_module_hint
        ):
            issues.append(
                f"pre_flight ({pre_flight['file']}) does NOT import "
                f"'{runnable_ssot}' from the runtime module "
                f"({rt_module_hint}). Rule #84 + #23 invariant: the "
                f"pre-flight MUST dispatch against the same SSOT the "
                f"runtime uses — otherwise the two endpoints can drift "
                f"again. Add `from .{rt_module_hint} import {runnable_ssot}` "
                f"to the pre-flight."
            )
        if "non_runnable_reason_map" in runtime:
            reason_map = runtime["non_runnable_reason_map"]
            # The reason map import is also required so the pre-flight
            # can surface the SAME diagnostic text the runtime would.
            # _CONTROL_NON_RUNNABLE_REASON lives in the pre-flight itself
            # (not the runtime) so this check is conditional on whether
            # the reason map starts with '_' (private to the pre-flight
            # module — the control side case) vs not (the nav side case,
            # imported from runtime).
            if not reason_map.startswith("_"):
                if not _file_imports_symbol_from(
                    pre_file, reason_map, source_module_hint=rt_module_hint,
                ):
                    issues.append(
                        f"pre_flight does NOT import '{reason_map}' from "
                        f"{rt_module_hint}. Add it so the same diagnostic "
                        f"text reaches the operator at /validate."
                    )

    return issues


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Rule #84 — Endpoint Dispatch Consistency CI gate."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--report", action="store_true",
                      help="advisory mode (always exit 0)")
    mode.add_argument("--check", action="store_true",
                      help="blocking mode (exit 1 on any drift)")
    mode.add_argument("--json", action="store_true",
                      help="machine-readable JSON output")
    parser.add_argument("--registry", type=Path, default=REGISTRY,
                        help=f"registry path (default: {REGISTRY})")
    args = parser.parse_args()

    try:
        data = load_registry(args.registry)
    except (ValueError, yaml.YAMLError) as exc:
        print(f"ERROR: failed to load registry: {exc}", file=sys.stderr)
        return 2

    pairs = data.get("pairs") or []

    findings: List[Dict[str, Any]] = []
    for pair in pairs:
        pair_id = pair.get("id", "<unnamed>")
        issues = _check_pair(pair)
        findings.append({
            "id": pair_id,
            "status": pair.get("status", "unknown"),
            "issues": issues,
            "ok": not issues,
        })

    bad = [f for f in findings if not f["ok"]]

    if args.json:
        json.dump(
            {
                "registry": str(args.registry.relative_to(REPO_ROOT)),
                "total": len(findings),
                "ok": len(findings) - len(bad),
                "bad": len(bad),
                "findings": findings,
            },
            sys.stdout, indent=2, sort_keys=True,
        )
        sys.stdout.write("\n")
        return 0

    # Human-readable.
    print(f"Rule #84 endpoint-dispatch consistency: {len(pairs)} pair(s)")
    for f in findings:
        marker = "OK" if f["ok"] else "FAIL"
        print(f"  [{marker}] {f['id']} (status={f['status']})")
        for issue in f["issues"]:
            print(f"     - {issue}")

    if bad and args.check:
        print(
            f"\n✗ {len(bad)} pair(s) failed Rule #84 — see issues above.",
            file=sys.stderr,
        )
        return 1
    if not bad:
        print("\n✓ All Rule #84 pairs verified — no dispatch drift.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
