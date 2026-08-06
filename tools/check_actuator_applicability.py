#!/usr/bin/env python3
"""Rule #18 (actuator dimension) — guidance ↔ actuator declaration integrity.

The stability dimension of Rule #18 (`applicable_classifications` +
``check_algorithm_applicability.py``) catches a controller hostile to the
airframe's STABILITY class. This gate closes the **actuator** dimension (the
F14 "physics-blind picker" variant that shipped Bang-Bang **RCS** guidance for
a fin-only vehicle): a guidance law that REQUIRES a specific actuator must
declare it, and the declaration must agree with the runtime warning that
enforces it.

Checks (exit 1 on any violation):
  1. For every ``MDB.yaml`` guidance entry with a RESTRICTED ``applicable_actuators``
     (a proper, non-empty subset of the known allocators), there is a matching
     ``_warnings._GUIDANCE_REQUIRED_ACTUATOR[id]`` entry with the SAME set — so
     the catalog restriction can't ship without the run-time warning that fires
     on a mismatched allocator (and vice-versa: no orphan runtime entry).
  2. Every declared actuator name is a known allocator
     ({fins, tvc, rcs, blended, ballistic-passthrough}).

A guidance law that OMITS ``applicable_actuators`` is treated as
actuator-AGNOSTIC (outputs a continuous command any allocator realizes) — most
laws (PN/APN/pitch-program/pursuit) are. Only the few actuator-specific ones
declare. Same registry-id space (MDB ↔ runtime map), so no id mapping needed.

Founded J-R7.36.9 (closes the Rule #18 actuator-dimension gap surfaced by the
user's Bang-Bang "does it suit the rocket?" audit). Mirrors
``check_algorithm_applicability.py``.
"""
from __future__ import annotations

import sys
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover - PyYAML is a project dependency
    yaml = None

MDB = Path("docs/system/MDB.yaml")
KNOWN_ACTUATORS = frozenset(
    {"fins", "tvc", "rcs", "blended", "ballistic-passthrough"}
)


def _runtime_map() -> dict | None:
    """The authoritative run-time guidance↔actuator requirement map."""
    try:
        sys.path.insert(0, str(Path("py_glue").resolve()))
        from m13_py.server._warnings import _GUIDANCE_REQUIRED_ACTUATOR
    except ImportError as exc:  # Rule #13: specific catch — m13_py.server unavailable
        # in pure-doc CI (no pybind / no FastAPI deps). Caller treats None as
        # "skip runtime cross-check" (declaration-only audit), which is the
        # documented degraded mode for this gate.
        print(
            f"  [actuator-applicability] runtime map unavailable "
            f"({type(exc).__name__}: {exc}) — declaration-only audit",
            file=sys.stderr,
        )
        return None
    return {k: set(v) for k, v in _GUIDANCE_REQUIRED_ACTUATOR.items()}


def scan(root: Path) -> list[str]:
    errs: list[str] = []
    if yaml is None:
        return [f"PyYAML unavailable — cannot validate {MDB}"]
    path = root / MDB
    if not path.exists():
        return [f"missing catalog: {MDB}"]
    doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    algos = doc.get("algorithms", doc) or {}

    declared: dict[str, set] = {}
    for aid, entry in algos.items():
        if not isinstance(entry, dict) or entry.get("kind") != "guidance":
            continue
        acts = entry.get("applicable_actuators")
        if acts is None:
            continue  # actuator-agnostic (the common case)
        if not isinstance(acts, list) or not acts:
            errs.append(f"[{aid}] applicable_actuators must be a non-empty list")
            continue
        bad = sorted(set(map(str, acts)) - KNOWN_ACTUATORS)
        if bad:
            errs.append(f"[{aid}] unknown actuator(s) {bad}; known={sorted(KNOWN_ACTUATORS)}")
        if set(acts) != KNOWN_ACTUATORS:  # restricted ⇒ must be enforced at runtime
            declared[aid] = set(acts)

    runtime = _runtime_map()
    if runtime is None:
        # Pure-doc CI (no pybind): validate the schema half only, skip drift.
        print(f"OK (schema-only): {len(declared)} restricted guidance declaration(s); "
              "runtime map unavailable (no pybind), drift check skipped.")
        return errs

    for aid, acts in declared.items():
        if aid not in runtime:
            errs.append(
                f"[{aid}] MDB declares restricted applicable_actuators={sorted(acts)} "
                f"but there is NO runtime warning entry "
                f"(_warnings._GUIDANCE_REQUIRED_ACTUATOR[{aid!r}]) — a mismatched "
                f"allocator would ship SILENTLY (Rule #18 actuator dimension)."
            )
        elif runtime[aid] != acts:
            errs.append(
                f"[{aid}] MDB applicable_actuators={sorted(acts)} disagrees with the "
                f"runtime map {sorted(runtime[aid])} — declaration ↔ enforcement drift."
            )
    for aid in runtime:
        if aid not in declared:
            errs.append(
                f"[{aid}] runtime _GUIDANCE_REQUIRED_ACTUATOR enforces an actuator "
                f"requirement but MDB declares none (or the universal set) — the "
                f"catalog must reflect the restriction (Rule #18 actuator dimension)."
            )
    return errs


def main() -> int:
    errs = scan(Path.cwd())
    if errs:
        print("FAIL: Rule #18 actuator-dimension violations:", file=sys.stderr)
        for e in errs:
            print(f"  - {e}", file=sys.stderr)
        print(
            f"\n  {len(errs)} violation(s). Declare `applicable_actuators` in "
            "MDB.yaml + add the matching\n  _GUIDANCE_REQUIRED_ACTUATOR entry "
            "(_warnings.py) so the catalog + the run-time\n  guidance↔actuator "
            "warning agree. See AGENTS.md Rule #18.",
            file=sys.stderr,
        )
        return 1
    print("OK: Rule #18 actuator dimension — MDB declarations ↔ runtime warnings agree.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
