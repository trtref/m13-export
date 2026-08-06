"""Rule #59 — unit tests for `tools/check_autothrottle_applicability.py`
(Rule #18 autothrottle dimension / J-ATH.4.1).

Speed-hold autothrottle is air-breathing-only (a rocket has no
continuous throttle to hold cruise speed). The gate locks the canonical
air-breathing set {turbofan, turbojet, ramjet, scramjet} across three
surfaces:
  1. `_AUTOTHROTTLE_AIR_BREATHING_KINDS` in `py_glue/.../_warnings.py`
  2. `PropulsionOverride.kind` (Pydantic Literal) in `.../schemas.py`,
     minus the rocket kinds {liquid, hybrid}
  3. The bare canonical constant `CANONICAL_AIR_BREATHING`

The 5 mandatory test cases per Rule #59:
 1. negative — the parsers detect a missing canonical kind in the
    warning set; an extra non-canonical kind in the override set; a
    warning ≠ override-air-breathing drift.
 2. positive — the parsers extract the canonical set from text that
    embeds the real production source lines.
 3. waiver / canonical fixture — the gate's `CANONICAL_AIR_BREATHING`
    constant matches the documented 4-element set verbatim, and the
    `ROCKET_KINDS` exclusion set is the documented {liquid, hybrid}.
 4. edge case — empty source strings; malformed regex targets; absent
    set in the source returns the empty set without raising.
 5. smoke — the gate's CLI runs on the live repo without crashing
    (currently exits 0 — the post-J-ATH.4.1 contract).
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_autothrottle_applicability.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location("check_autothrottle_applicability", GATE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


# ---------------------------------------------------------------------------
# Fixture helpers — synthesise minimal source snippets the parsers expect.
# ---------------------------------------------------------------------------


def _warnings_src(kinds: list[str]) -> str:
    """Mimic `_warnings.py::_AUTOTHROTTLE_AIR_BREATHING_KINDS`."""
    body = ", ".join(f'"{k}"' for k in kinds)
    return (
        "# (synthetic _warnings.py fixture)\n"
        f"_AUTOTHROTTLE_AIR_BREATHING_KINDS = frozenset({{{body}}})\n"
    )


def _schemas_src(kinds: list[str]) -> str:
    """Mimic `schemas.py::PropulsionOverride.kind` Literal union."""
    body = ", ".join(f'"{k}"' for k in kinds)
    return (
        "from typing import Literal\n"
        "class PropulsionOverride:\n"
        f"    kind: Literal[{body}]\n"
    )


# ---------------------------------------------------------------------------
# 1. Negative — drifts between the surfaces
# ---------------------------------------------------------------------------


def test_negative_warning_set_missing_kind(gate) -> None:
    """`_warning_set` parses {turbofan, turbojet, ramjet} only (no
    scramjet) — the canonical contract requires 4. The set returned
    must NOT equal `CANONICAL_AIR_BREATHING`."""
    parsed = gate._warning_set(_warnings_src(["turbofan", "turbojet", "ramjet"]))
    assert parsed == {"turbofan", "turbojet", "ramjet"}
    assert parsed != gate.CANONICAL_AIR_BREATHING


def test_negative_override_extra_non_canonical_kind(gate) -> None:
    """`_override_kinds` parses an override that adds a NON-canonical
    air-breathing entry (`pulsejet`). After excluding the rocket
    kinds, the remainder must not equal `CANONICAL_AIR_BREATHING`."""
    parsed = gate._override_kinds(
        _schemas_src(["liquid", "hybrid", "turbofan", "turbojet",
                      "ramjet", "scramjet", "pulsejet"])
    )
    air = parsed - gate.ROCKET_KINDS
    assert "pulsejet" in air
    assert air != gate.CANONICAL_AIR_BREATHING


def test_negative_warning_neq_override_drift(gate) -> None:
    """A warning set that is internally well-formed but differs from
    the override set still constitutes drift — the third comparison
    branch of `main()`."""
    warn = gate._warning_set(_warnings_src(["turbofan", "turbojet"]))
    override_air = gate._override_kinds(
        _schemas_src(["liquid", "hybrid", "turbofan", "turbojet", "ramjet", "scramjet"])
    ) - gate.ROCKET_KINDS
    assert warn != override_air


# ---------------------------------------------------------------------------
# 2. Positive — parsers extract the canonical set from production-like text
# ---------------------------------------------------------------------------


def test_positive_warning_set_extracts_canonical(gate) -> None:
    """Given the production wording, `_warning_set` returns the exact
    `CANONICAL_AIR_BREATHING` frozenset members."""
    parsed = gate._warning_set(_warnings_src(["turbofan", "turbojet", "ramjet", "scramjet"]))
    assert parsed == gate.CANONICAL_AIR_BREATHING


def test_positive_override_air_breathing_subset_equals_canonical(gate) -> None:
    """The override taxonomy minus rocket kinds equals the canonical
    air-breathing set — the J-ATH.4.1 invariant."""
    parsed = gate._override_kinds(
        _schemas_src(["liquid", "hybrid", "turbofan", "turbojet", "ramjet", "scramjet"])
    )
    assert parsed - gate.ROCKET_KINDS == gate.CANONICAL_AIR_BREATHING


# ---------------------------------------------------------------------------
# 3. Canonical fixture — the constants documented by the gate
# ---------------------------------------------------------------------------


def test_canonical_air_breathing_set_is_documented_four(gate) -> None:
    """The canonical set is exactly the four air-breathing engine
    families the C++ deck models (turbofan/turbojet/ramjet/scramjet).
    Adding a 5th here MUST come with a coordinated edit to the warning
    set, the override Literal, and the C++ deck enum."""
    assert gate.CANONICAL_AIR_BREATHING == {"turbofan", "turbojet", "ramjet", "scramjet"}


def test_canonical_rocket_kinds_excluded(gate) -> None:
    """The rocket-kind exclusion set is exactly {liquid, hybrid} — the
    two override kinds that are NOT air-breathing (solid is an own
    propulsion family handled elsewhere)."""
    assert gate.ROCKET_KINDS == {"liquid", "hybrid"}


# ---------------------------------------------------------------------------
# 4. Edge — empty / malformed source returns empty set without raising
# ---------------------------------------------------------------------------


def test_edge_empty_text_yields_empty_warning_set(gate) -> None:
    assert gate._warning_set("") == set()


def test_edge_empty_text_yields_empty_override_set(gate) -> None:
    assert gate._override_kinds("") == set()


def test_edge_source_without_pattern_returns_empty(gate) -> None:
    """A file that simply doesn't contain the marker (e.g. a comment-
    only or unrelated module) yields the empty set, never raises."""
    assert gate._warning_set("# nothing of interest here\n") == set()
    assert gate._override_kinds("class Foo: pass\n") == set()


# ---------------------------------------------------------------------------
# 5. Smoke — CLI on the live repo
# ---------------------------------------------------------------------------


def test_smoke_live_repo_run_succeeds() -> None:
    """The CLI on the production tree exits 0 — the three surfaces
    are in lock-step (post-J-ATH.4.1)."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH)],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=30,
    )
    assert result.returncode == 0, (
        f"check_autothrottle_applicability regressed:\n"
        f"--- STDOUT ---\n{result.stdout}\n"
        f"--- STDERR ---\n{result.stderr}"
    )
    assert "clean" in result.stdout or "OK" in result.stdout


def test_smoke_check_flag_accepted() -> None:
    """`--check` is the CI/blocking mode — accepted by the CLI parser
    even on a clean tree (where it returns 0 alongside the report mode)."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--check"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=30,
    )
    # 0 (clean) or 1 (drift) — never 2 (usage error).
    assert result.returncode in (0, 1)
