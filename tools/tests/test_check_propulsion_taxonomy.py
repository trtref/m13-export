"""Rule #59 — unit tests for `tools/check_propulsion_taxonomy.py`
(Rule #14 + Rule #18 / J-PROP.C).

The gate keeps the propulsion-kind taxonomy in lock-step across the
TS↔Python↔C++ boundaries so a `turbofan` (or `turbojet`/`ramjet`/
`scramjet`/`liquid`/`hybrid`) authored in the wizard reaches the
backend + the C++ deck without a silent 422 (F10 cross-language drift):

  1. TS  `PropulsionOverrideRequest.kind` union  (web/src/api/sim.ts)
     ==  Python `PropulsionOverride.kind` Literal (server/schemas.py)
  2. TS  `PropulsionReport.kind` union
     ==  Python `PropulsionReport.kind` Literal
  3. The C++ `AirBreathingKind` enum members ⊇ `REQUIRED_AIRBREATHING`
     ({turbofan, turbojet}) AND the override taxonomy includes those
     same kinds (so the engine the deck models is selectable end-to-end).

The 5 mandatory test cases per Rule #59:
 1. negative — TS union missing a kind that Python declares is
    detected by `_ts_union`; Python literal missing a kind the TS
    declares is detected by `_py_literal`; the C++ enum without a
    required kind is detected by `_cpp_kinds`.
 2. positive — well-formed TS interface returns the documented kind
    set; well-formed Python class returns the documented kind set;
    well-formed C++ enum returns the documented kind set.
 3. canonical fixture — the `REQUIRED_AIRBREATHING` constant equals
    the documented {turbofan, turbojet} pair (the live deck models).
 4. edge case — empty source string yields empty set; non-matching
    interface/class names return None (the parser doesn't crash on
    irrelevant files).
 5. smoke — the gate's CLI runs against the live tree without
    crashing (currently exits 0 — TS == Python == C++).
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_propulsion_taxonomy.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location("check_propulsion_taxonomy", GATE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


# ---------------------------------------------------------------------------
# Fixture helpers — synthetic source snippets the parsers accept.
# ---------------------------------------------------------------------------


def _ts_iface(name: str, field: str, kinds: list[str]) -> str:
    """Mimic a TS interface block.

    `_ts_union` matches `interface NAME { ... \n}` — the closing brace
    must sit on its own line for the regex to terminate."""
    body = " | ".join(f'"{k}"' for k in kinds)
    return f"export interface {name} {{\n  {field}: {body};\n}}\n"


def _py_class(name: str, field: str, kinds: list[str]) -> str:
    """Mimic a Python Pydantic-style class block.

    `_py_literal` slices from `class NAME` up to the next `class` —
    we follow with a sentinel `class _End:` line so the slice
    terminates at a well-defined boundary."""
    body = ", ".join(f'"{k}"' for k in kinds)
    return (
        f"class {name}:\n"
        f"    {field}: Literal[{body}]\n"
        "\nclass _End:\n    pass\n"
    )


def _cpp_enum(members: list[str]) -> str:
    """Mimic the `enum class AirBreathingKind { ... }` declaration."""
    body = ", ".join(members)
    return f"namespace jihad {{ enum class AirBreathingKind {{ {body} }}; }}\n"


# ---------------------------------------------------------------------------
# 1. Negative — parsers detect omitted / wrong kinds
# ---------------------------------------------------------------------------


def test_negative_ts_union_missing_kind_detected(gate) -> None:
    """The TS-side parser returns the EXACT set on the wire; a missing
    `scramjet` in the union is visible to the caller as a missing
    member of the returned set."""
    ts = _ts_iface("PropulsionOverrideRequest", "kind",
                   ["liquid", "hybrid", "turbofan", "turbojet", "ramjet"])
    parsed = gate._ts_union(ts, "PropulsionOverrideRequest", "kind")
    assert parsed is not None
    assert "scramjet" not in parsed


def test_negative_py_literal_extra_kind_visible(gate) -> None:
    """If Python silently introduces a `pulsejet` not in the TS union,
    the parser exposes it — the comparison in `main()` will then
    detect the drift."""
    py = _py_class("PropulsionOverride", "kind",
                   ["liquid", "hybrid", "turbofan", "turbojet",
                    "ramjet", "scramjet", "pulsejet"])
    parsed = gate._py_literal(py, "PropulsionOverride", "kind")
    assert parsed is not None
    assert "pulsejet" in parsed


def test_negative_cpp_enum_missing_required_airbreathing(gate) -> None:
    """The C++ enum without `turbojet` would mean the deck doesn't
    model it — the parser surfaces the membership so the caller can
    diff against `REQUIRED_AIRBREATHING`."""
    cpp = _cpp_enum(["Turbofan"])
    parsed = gate._cpp_kinds(cpp)
    assert parsed == {"turbofan"}
    assert "turbojet" not in parsed


# ---------------------------------------------------------------------------
# 2. Positive — parsers return canonical sets on well-formed input
# ---------------------------------------------------------------------------


def test_positive_ts_union_canonical(gate) -> None:
    """The 6-kind canonical override union (liquid + hybrid + 4 air-
    breathing) is returned verbatim by `_ts_union`."""
    canonical = ["liquid", "hybrid", "turbofan", "turbojet", "ramjet", "scramjet"]
    ts = _ts_iface("PropulsionOverrideRequest", "kind", canonical)
    parsed = gate._ts_union(ts, "PropulsionOverrideRequest", "kind")
    assert parsed == set(canonical)


def test_positive_py_literal_canonical(gate) -> None:
    """Same canonical set on the Python Literal side."""
    canonical = ["liquid", "hybrid", "turbofan", "turbojet", "ramjet", "scramjet"]
    py = _py_class("PropulsionOverride", "kind", canonical)
    parsed = gate._py_literal(py, "PropulsionOverride", "kind")
    assert parsed == set(canonical)


def test_positive_cpp_enum_canonical(gate) -> None:
    """`enum class AirBreathingKind { Turbofan, Turbojet };` returns
    {turbofan, turbojet} (case-folded) — matches `REQUIRED_AIRBREATHING`."""
    cpp = _cpp_enum(["Turbofan", "Turbojet"])
    assert gate._cpp_kinds(cpp) == gate.REQUIRED_AIRBREATHING


# ---------------------------------------------------------------------------
# 3. Canonical fixture — REQUIRED_AIRBREATHING documented set
# ---------------------------------------------------------------------------


def test_required_airbreathing_constant(gate) -> None:
    """The C++ deck currently models turbofan + turbojet (ramjet and
    scramjet are valid override kinds but not yet C++-modelled — they
    use a synthetic thrust curve). The constant documents this gap."""
    assert gate.REQUIRED_AIRBREATHING == {"turbofan", "turbojet"}


# ---------------------------------------------------------------------------
# 4. Edge — empty / mismatched-name source
# ---------------------------------------------------------------------------


def test_edge_empty_text_returns_empty_or_none(gate) -> None:
    """Empty source: TS/Python parsers return None (no interface/class
    found); the C++ enum parser returns an empty set."""
    assert gate._ts_union("", "PropulsionOverrideRequest", "kind") is None
    assert gate._py_literal("", "PropulsionOverride", "kind") is None
    assert gate._cpp_kinds("") == set()


def test_edge_wrong_interface_name_returns_none(gate) -> None:
    """A TS file whose interfaces are named differently returns None —
    the gate skips it without crashing."""
    ts = _ts_iface("UnrelatedInterface", "kind", ["a", "b"])
    assert gate._ts_union(ts, "PropulsionOverrideRequest", "kind") is None


def test_edge_field_absent_returns_none(gate) -> None:
    """When the requested `field: Literal[...]` line is absent from the
    text entirely, `_py_literal` returns None. (Note: `_py_literal`
    falls back to the whole text when the class block is not found —
    a documented forgiving lookup — so the true None case is field
    absence.)"""
    py = "class Other:\n    name: str\n\nclass _End:\n    pass\n"
    assert gate._py_literal(py, "PropulsionOverride", "kind") is None


# ---------------------------------------------------------------------------
# 5. Smoke — the CLI on the live tree
# ---------------------------------------------------------------------------


def test_smoke_live_repo_run_succeeds() -> None:
    """The CLI on the production tree exits 0 — the three surfaces
    are in lock-step (post-J-PROP.C)."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH)],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=30,
    )
    assert result.returncode == 0, (
        f"check_propulsion_taxonomy regressed:\n"
        f"--- STDOUT ---\n{result.stdout}\n"
        f"--- STDERR ---\n{result.stderr}"
    )
    assert "clean" in result.stdout.lower() or "OK" in result.stdout


def test_smoke_check_flag_accepted() -> None:
    """`--check` is the CI/blocking mode — the CLI parses it and runs."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--check"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=30,
    )
    assert result.returncode in (0, 1)
