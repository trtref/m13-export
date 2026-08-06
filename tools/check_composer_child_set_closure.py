#!/usr/bin/env python3
"""tools/check_composer_child_set_closure.py — Rule #86 CI gate.

For every composer registered in `COMPOSER_CHILD_SETS.yaml`, verify that:

  1. Schema completeness — every required key is present.
  2. The composer class file + the child-set constant exist (file is
     read + the constant is grep-checked as a top-level frozenset
     literal).
  3. The runtime-mirror file + constant exist (same checks).
  4. For `closure_check.enforce == 'subset'`:
       a) The YAML `children` list is the EXACT mirror of the runtime
          frozenset constant (loaded at gate time via importlib for
          ground-truth, not just YAML-vs-source-text).
       b) Every id in `children` is ALSO in the runtime-mirror
          frozenset (the strict Rule #86 invariant).
       c) No catalogued-but-non-runnable id leaks into the composer
          child-set source file (the founding D6 anti-pattern: the
          literal strings `"factor-graph"` + `"mht"` inside
          `CHAIN_CHILD_BACKENDS`).
  5. For `closure_check.enforce == 'subset_with_exemptions'`:
       Every id in `children` is either in the runtime mirror OR has
       an `exemptions[]` entry with `rationale` + `tracker` (MOCK_DEBT
       id) + `remove_by_session` (Rule #11 closure discipline).
  6. status: enforced ⇒ all the above invariants must hold.
  7. status: deferred ⇒ requires `tracker` (MOCK_DEBT id) +
     `remove_by_session` so a known closure gap can be tracked without
     blocking the build.

This is the founding gate for Rule #86 (Composer Child-Set Semantic
Closure), established 2026-06-05 in session J-D6.RULE86.1 after
discovering the D6 contradiction: `CHAIN_CHILD_BACKENDS` admitted
`factor-graph` (offline post-flight smoother — no per-tick `predict()`)
and `mht` (target-state tracker, not a vehicle-state estimator) as legal
children of the real-time `EstimatorChain` composer.

The gate ships blocking-from-day-one because the founding shipped clean
(`CHAIN_CHILD_BACKENDS` shrunk from 6 to 4 strict-subset entries, all
existing chain tests passing).

Modes:
  --report   Emit findings, exit 0 (advisory).
  --check    Exit 1 on any closure violation (the default in CI).
  --json     Machine-readable manifest of every composer's check results.

@req SR-RULE86-001 Rule #86 — Composer Child-Set Semantic Closure
@req Rule #59      Test-the-tester compliance — see
                   tools/tests/test_check_composer_child_set_closure.py
"""
from __future__ import annotations

import argparse
import importlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Set

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
REGISTRY = REPO_ROOT / "docs" / "system" / "COMPOSER_CHILD_SETS.yaml"

REQUIRED_COMPOSER_KEYS = {
    "id", "status", "composer", "children", "runnable_mirror",
    "closure_check",
}
REQUIRED_COMPOSER_BLOCK_KEYS = {
    "file", "class", "validator_attribute",
    "child_set_constant", "child_set_file",
}
REQUIRED_MIRROR_BLOCK_KEYS = {"file", "constant"}
REQUIRED_CLOSURE_KEYS = {"enforce"}
ENFORCED_REQUIRES = {"founding_session"}
DEFERRED_REQUIRES = {"tracker", "remove_by_session"}
VALID_STATUSES = {"enforced", "deferred"}
VALID_ENFORCE_MODES = {"subset", "subset_with_exemptions"}
REQUIRED_EXEMPTION_KEYS = {"id", "rationale", "tracker", "remove_by_session"}


def load_registry(path: Path = REGISTRY) -> Dict[str, Any]:
    if not path.exists():
        return {"schema_version": 1, "composers": []}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def _module_path_from_file(file_str: str) -> str:
    """`py_glue/m13_py/server/gnc_config.py` → `m13_py.server.gnc_config`.

    The repo ships `py_glue/` as a `sys.path` root in CI; the runtime
    imports look like `m13_py.server.gnc_config`. We mirror that.
    """
    parts = Path(file_str).with_suffix("").parts
    if parts and parts[0] == "py_glue":
        parts = parts[1:]
    return ".".join(parts)


def _load_runtime_frozenset(
    file_path: str, constant_name: str,
) -> Set[str] | None:
    """Import the runtime module + return the frozenset constant.

    Returns None if the import or attribute lookup fails — the caller
    treats that as a fatal closure check error (the runtime SSOT is
    the ground truth; if we can't load it we can't verify the closure).
    """
    py_glue_src = REPO_ROOT / "py_glue"
    if str(py_glue_src) not in sys.path:
        sys.path.insert(0, str(py_glue_src))
    module_path = _module_path_from_file(file_path)
    try:
        mod = importlib.import_module(module_path)
    except Exception as exc:  # allow-silent-except: prints ✗ to stderr + returns None ⇒ caller records a fatal closure-check error (runtime SSOT unloadable)
        print(
            f"  ✗ runtime import failed: {module_path} ({type(exc).__name__}: {exc})",
            file=sys.stderr,
        )
        return None
    obj = getattr(mod, constant_name, None)
    if obj is None:
        print(
            f"  ✗ runtime constant missing: {module_path}.{constant_name}",
            file=sys.stderr,
        )
        return None
    if not isinstance(obj, (set, frozenset)):
        print(
            f"  ✗ runtime constant {module_path}.{constant_name} is "
            f"{type(obj).__name__}, expected (frozen)set",
            file=sys.stderr,
        )
        return None
    return set(obj)


def _grep_constant_definition(
    file_path: Path, constant_name: str,
) -> bool:
    """Verify the constant is defined as a top-level frozenset in the
    file (cheap source-text check; complements the importlib load)."""
    if not file_path.exists():
        return False
    text = file_path.read_text(encoding="utf-8")
    # Match: `CONSTANT_NAME: frozenset[...] = frozenset({` or similar
    pattern = re.compile(
        rf"^{re.escape(constant_name)}\s*(?::\s*frozenset\b[^=]*?)?=\s*frozenset\(",
        re.MULTILINE,
    )
    return bool(pattern.search(text))


def _grep_non_runnable_ids_in_composer_file(
    composer_file: Path,
    non_runnable_ids: Set[str],
    constant_name: str,
) -> List[str]:
    """The founding D6 anti-pattern: a non-runnable id literally typed
    inside the composer's child-set frozenset. We scan the file for
    the constant's frozenset body and check whether any non-runnable
    id appears in that body.

    Returns the list of leaked ids (empty list means clean).
    """
    if not composer_file.exists():
        return []
    text = composer_file.read_text(encoding="utf-8")
    # Capture the body of the frozenset({ ... }) for the named constant
    body_pattern = re.compile(
        rf"^{re.escape(constant_name)}\s*(?::\s*frozenset\b[^=]*?)?=\s*frozenset\(\s*\{{(.*?)\}}\s*\)",
        re.MULTILINE | re.DOTALL,
    )
    match = body_pattern.search(text)
    if not match:
        return []
    body = match.group(1)
    leaked = []
    for nid in sorted(non_runnable_ids):
        # Search for "<nid>" or '<nid>' as a string literal in the body
        if re.search(rf"""['"]{re.escape(nid)}['"]""", body):
            leaked.append(nid)
    return leaked


def check_composer(composer: Dict[str, Any]) -> List[str]:
    """Run all Rule #86 invariants for a single composer entry.

    Returns a list of human-readable error messages (empty list = pass).
    """
    errors: List[str] = []
    cid = composer.get("id", "<missing id>")

    # 1) Schema completeness — top-level required keys
    missing_top = REQUIRED_COMPOSER_KEYS - set(composer.keys())
    if missing_top:
        errors.append(f"missing required keys: {sorted(missing_top)}")
        return errors  # Can't run deeper checks without the structure

    # 1b) status validity
    status = composer["status"]
    if status not in VALID_STATUSES:
        errors.append(
            f"invalid status '{status}'; must be one of "
            f"{sorted(VALID_STATUSES)}"
        )
        return errors

    # 1c) composer block schema
    comp_block = composer["composer"]
    if not isinstance(comp_block, dict):
        errors.append("composer block must be a mapping")
        return errors
    missing_comp = REQUIRED_COMPOSER_BLOCK_KEYS - set(comp_block.keys())
    if missing_comp:
        errors.append(
            f"composer block missing required keys: {sorted(missing_comp)}"
        )

    # 1d) runnable_mirror block schema
    mirror_block = composer["runnable_mirror"]
    if not isinstance(mirror_block, dict):
        errors.append("runnable_mirror block must be a mapping")
        return errors
    missing_mirror = REQUIRED_MIRROR_BLOCK_KEYS - set(mirror_block.keys())
    if missing_mirror:
        errors.append(
            f"runnable_mirror block missing required keys: {sorted(missing_mirror)}"
        )

    # 1e) closure_check block schema
    closure_block = composer["closure_check"]
    if not isinstance(closure_block, dict):
        errors.append("closure_check block must be a mapping")
        return errors
    missing_closure = REQUIRED_CLOSURE_KEYS - set(closure_block.keys())
    if missing_closure:
        errors.append(
            f"closure_check block missing required keys: {sorted(missing_closure)}"
        )

    # 1f) enforce mode validity
    enforce_mode = closure_block.get("enforce")
    if enforce_mode not in VALID_ENFORCE_MODES:
        errors.append(
            f"invalid closure_check.enforce '{enforce_mode}'; must be one "
            f"of {sorted(VALID_ENFORCE_MODES)}"
        )
        return errors

    # 1g) status-conditional requires
    if status == "enforced":
        missing_enforced = ENFORCED_REQUIRES - set(composer.keys())
        if missing_enforced:
            errors.append(
                f"status=enforced requires: {sorted(missing_enforced)}"
            )
    elif status == "deferred":
        missing_deferred = DEFERRED_REQUIRES - set(composer.keys())
        if missing_deferred:
            errors.append(
                f"status=deferred requires: {sorted(missing_deferred)}"
            )

    # Stop here on schema-level errors; the runtime checks below assume
    # the schema is consistent.
    if errors:
        return errors

    # 2) Composer file + constant exist (source-text grep)
    comp_file = REPO_ROOT / comp_block["child_set_file"]
    comp_const = comp_block["child_set_constant"]
    if not comp_file.exists():
        errors.append(
            f"composer.child_set_file does not exist: {comp_file}"
        )
        return errors
    if not _grep_constant_definition(comp_file, comp_const):
        errors.append(
            f"composer.child_set_constant '{comp_const}' not defined as "
            f"top-level frozenset in {comp_block['child_set_file']}"
        )

    # 3) Runtime mirror file + constant exist (source-text grep)
    mirror_file = REPO_ROOT / mirror_block["file"]
    mirror_const = mirror_block["constant"]
    if not mirror_file.exists():
        errors.append(
            f"runnable_mirror.file does not exist: {mirror_file}"
        )
        return errors
    if not _grep_constant_definition(mirror_file, mirror_const):
        errors.append(
            f"runnable_mirror.constant '{mirror_const}' not defined as "
            f"top-level frozenset in {mirror_block['file']}"
        )

    # Stop early if existence checks failed
    if errors:
        return errors

    # 4a) Load both frozensets at runtime (the ground truth)
    composer_actual = _load_runtime_frozenset(
        comp_block["child_set_file"], comp_const,
    )
    mirror_actual = _load_runtime_frozenset(
        mirror_block["file"], mirror_const,
    )
    if composer_actual is None or mirror_actual is None:
        errors.append(
            "could not import runtime frozensets for closure check "
            f"(composer={comp_const}, mirror={mirror_const})"
        )
        return errors

    # 4b) YAML `children` is the exact mirror of the runtime composer set
    yaml_children = set(composer["children"])
    if yaml_children != composer_actual:
        only_in_yaml = sorted(yaml_children - composer_actual)
        only_in_runtime = sorted(composer_actual - yaml_children)
        errors.append(
            f"YAML children != runtime {comp_const} frozenset "
            f"(only-in-YAML: {only_in_yaml}, "
            f"only-in-runtime: {only_in_runtime}). Update the YAML to "
            "mirror the runtime exactly so the gate ground-truth stays "
            "honest."
        )

    # 4c) Strict-subset enforcement: composer ⊆ runtime mirror
    if enforce_mode == "subset":
        leaked = sorted(composer_actual - mirror_actual)
        if leaked:
            errors.append(
                f"closure violation (subset): {leaked} present in "
                f"{comp_const} but not in {mirror_const}. Either remove "
                f"from the composer, or change closure_check.enforce to "
                f"'subset_with_exemptions' and add documented exemptions."
            )
    elif enforce_mode == "subset_with_exemptions":
        exemption_ids = {
            ex["id"] for ex in closure_block.get("exemptions", [])
            if isinstance(ex, dict) and "id" in ex
        }
        # Schema-check every exemption block
        for ex in closure_block.get("exemptions", []):
            if not isinstance(ex, dict):
                errors.append("exemption entry must be a mapping")
                continue
            missing_ex = REQUIRED_EXEMPTION_KEYS - set(ex.keys())
            if missing_ex:
                errors.append(
                    f"exemption '{ex.get('id', '<missing id>')}' missing "
                    f"required keys: {sorted(missing_ex)}"
                )
        leaked = sorted(composer_actual - mirror_actual - exemption_ids)
        if leaked:
            errors.append(
                f"closure violation (subset_with_exemptions): {leaked} "
                f"present in {comp_const}, NOT in {mirror_const}, and "
                f"NOT in the documented exemptions list. Add each id to "
                f"closure_check.exemptions with rationale + tracker + "
                f"remove_by_session, or remove from the composer."
            )

    # 5) D6 anti-pattern leak check — non-runnable ids literally typed
    #    inside the composer's child-set source. Even if the runtime
    #    frozenset is clean (because someone refactored it via a list
    #    comprehension), the source code shouldn't whisper the ids the
    #    composer is supposed to exclude. We compute the "non-runnable"
    #    set as anything the runtime knows about (via a sibling enum
    #    or REASON dict) that the runtime mirror rejected.
    #
    #    For the founding entry, we cross-reference `NAV_NON_RUNNABLE_REASON`
    #    in the gnc_factories module — every id in that dict is, by
    #    construction, NOT in `RUNNABLE_NAVIGATION_BACKENDS`. The leak
    #    check ensures none of those ids appear as a string literal
    #    inside `CHAIN_CHILD_BACKENDS`.
    if status == "enforced" and enforce_mode == "subset":
        mirror_module_path = _module_path_from_file(mirror_block["file"])
        try:
            mirror_mod = importlib.import_module(mirror_module_path)
        except ImportError as exc:
            # The runtime mirror was already imported successfully earlier
            # in this function (via `_load_runtime_frozenset` → an error is
            # appended there if it fails). If it nonetheless cannot import
            # here, the D6 leak sub-check cannot run — fail loud rather than
            # silently skipping a Rule #86 safety check (Rule #13).
            errors.append(
                f"Rule #86 leak check could not import runtime mirror "
                f"{mirror_module_path!r}: {type(exc).__name__}: {exc}. "
                f"Cannot verify the D6 anti-pattern leak."
            )
            mirror_mod = None
        non_runnable_ids: Set[str] = set()
        if mirror_mod is not None:
            for attr in dir(mirror_mod):
                if "NON_RUNNABLE_REASON" in attr:
                    candidate = getattr(mirror_mod, attr, None)
                    if isinstance(candidate, dict):
                        non_runnable_ids |= set(candidate.keys())
        if non_runnable_ids:
            leaked = _grep_non_runnable_ids_in_composer_file(
                comp_file, non_runnable_ids, comp_const,
            )
            if leaked:
                errors.append(
                    f"D6 anti-pattern leak: {leaked} appear as string "
                    f"literals inside {comp_const}'s frozenset body but "
                    f"are listed in NAV_NON_RUNNABLE_REASON. Remove them "
                    f"from the composer source (Rule #86 founding scenario)."
                )

    return errors


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Rule #86 — Composer Child-Set Semantic Closure gate"
    )
    parser.add_argument(
        "--check", action="store_true",
        help="Exit 1 on any closure violation (CI default)",
    )
    parser.add_argument(
        "--report", action="store_true",
        help="Emit findings, exit 0 (advisory)",
    )
    parser.add_argument(
        "--json", action="store_true",
        help="Machine-readable JSON manifest of every composer",
    )
    parser.add_argument(
        "--registry", type=Path, default=REGISTRY,
        help=f"Registry path (default: {REGISTRY.relative_to(REPO_ROOT)})",
    )
    args = parser.parse_args()

    if not args.check and not args.report and not args.json:
        args.check = True  # CI default

    registry = load_registry(args.registry)
    composers = registry.get("composers", []) or []

    results: List[Dict[str, Any]] = []
    total_errors = 0

    for composer in composers:
        errors = check_composer(composer)
        results.append({
            "id": composer.get("id", "<missing id>"),
            "status": composer.get("status", "<missing status>"),
            "errors": errors,
            "ok": len(errors) == 0,
        })
        total_errors += len(errors)

    if args.json:
        print(json.dumps({
            "schema_version": registry.get("schema_version", 1),
            "results": results,
            "summary": {
                "composers": len(results),
                "passing": sum(1 for r in results if r["ok"]),
                "failing": sum(1 for r in results if not r["ok"]),
                "total_errors": total_errors,
            },
        }, indent=2))
        return 0

    # Human-readable output
    try:
        registry_display = args.registry.relative_to(REPO_ROOT)
    except ValueError:
        registry_display = args.registry
    print(f"Rule #86 — Composer Child-Set Semantic Closure")
    print(f"Registry: {registry_display}")
    print(f"Composers: {len(results)}")
    print()
    for result in results:
        status_icon = "✓" if result["ok"] else "✗"
        print(f"  {status_icon} {result['id']} ({result['status']})")
        for err in result["errors"]:
            print(f"      ✗ {err}")
    print()
    print(f"Summary: {sum(1 for r in results if r['ok'])}/{len(results)} "
          f"composers passing, {total_errors} total errors")

    if args.check and total_errors > 0:
        print("\nFAIL — at least one closure violation. Fix the composer "
              "source or update COMPOSER_CHILD_SETS.yaml.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
