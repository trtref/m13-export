"""Rule #52 — C++ enum codegen tool unit tests + freshness gate tests.

Founded **2026-06-04** by J-R7.RULE52.1 (D2 founding instance closure).

Locks the four guarantees the tool provides:
  1. Every C++ FlightPhase value MUST be mapped to a UI category +
     human label (`assert_full_coverage` raises if any value is
     missing — pre-fix silent fallback to "coast" hid 11/17 phases).
  2. The category mapping itself MUST use only the canonical 6
     UI buckets (preflight/boost/coast/apogee/terminal/safe).
  3. The freshness gate (`tools/check_enum_codegen_freshness.py`)
     re-emits the mirrors AND compares byte-for-byte — drift
     fails the gate before merge.
  4. Cross-language parity: Python `flight_phase_generated.py` +
     TS `flight_phase.generated.ts` MUST share the same value set
     (canonical names + int codes).

These are the teeth that prevent the D2 founding defect from
regressing: a contributor who adds a new C++ FlightPhase value
without regenerating the mirrors trips this test suite + the CI
gate before the merge can land.

@req SR-DSN-ENUM-CODEGEN-CPP-001 Rule #52 Rule #14 Rule #20
"""
from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
TOOL = REPO_ROOT / "tools/cpp_enum_codegen.py"
FRESHNESS_GATE = REPO_ROOT / "tools/check_enum_codegen_freshness.py"
TS_OUT = REPO_ROOT / "web/src/types/enums/flight_phase.generated.ts"
PY_OUT = REPO_ROOT / "py_glue/m13_py/server/enums/flight_phase_generated.py"
CPP_HEADER = REPO_ROOT / "core_cpp/include/jihad/dynamics/flight_phase.hpp"


def _import_module(name: str, path: Path):
    """Load a Python file as a named module + register in sys.modules.

    Registration in `sys.modules` is required BEFORE `exec_module` runs
    because Python's dataclass introspection (`typing.get_type_hints`)
    looks up the class's `__module__` in `sys.modules` to resolve
    forward references — without this the dataclass field-init
    machinery raises `AttributeError: 'NoneType' object has no attribute
    '__dict__'` (a known stdlib gotcha for ad-hoc module loads).
    """
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _import_tool_module():
    """Load tools/cpp_enum_codegen.py as a module (not on sys.path)."""
    return _import_module("cpp_enum_codegen", TOOL)


@pytest.fixture(scope="module")
def tool():
    return _import_tool_module()


# --------------------------------------------------------------------------
# 1. Parser correctness — every C++ value lands with its int code intact.
# --------------------------------------------------------------------------
class TestParser:
    def test_parses_all_sixteen_flight_phases(self, tool) -> None:
        header = CPP_HEADER.read_text(encoding="utf-8")
        enum = tool.parse_cpp_enum(header, "FlightPhase")
        names = [v.name for v in enum.values]
        # Locked exactly to the 16 canonical C++ names — a regression
        # to a 4-bucket guess will trip this test immediately.
        assert names == [
            "SafeOnPad", "Preflight", "Armed", "Launch",
            "PoweredAscent", "Burnout", "CoastAscent", "NearSpaceAscent",
            "ExoatmCoast", "Apogee", "Midcourse", "Terminal",
            "ImpactPrep", "Impact", "MissionComplete", "SafeMode",
        ]

    def test_parses_canonical_int_codes_including_sentinels(self, tool) -> None:
        header = CPP_HEADER.read_text(encoding="utf-8")
        enum = tool.parse_cpp_enum(header, "FlightPhase")
        codes = {v.name: v.code for v in enum.values}
        # The 0..14 + 255 sentinel pattern. The parser MUST preserve
        # the full set including the SafeMode sentinel.
        assert codes["SafeOnPad"] == 0
        assert codes["Launch"] == 3
        assert codes["PoweredAscent"] == 4
        assert codes["Burnout"] == 5
        assert codes["Apogee"] == 9
        assert codes["Terminal"] == 11
        assert codes["SafeMode"] == 255

    def test_raises_on_unknown_enum_name(self, tool) -> None:
        with pytest.raises(ValueError, match="not found"):
            tool.parse_cpp_enum("// nothing here", "NonExistentEnum")


# --------------------------------------------------------------------------
# 2. Category + label coverage — every C++ value MUST be mapped.
# --------------------------------------------------------------------------
class TestCoverage:
    def test_every_flight_phase_has_a_category(self, tool) -> None:
        header = CPP_HEADER.read_text(encoding="utf-8")
        enum = tool.parse_cpp_enum(header, "FlightPhase")
        # `assert_full_coverage` is the teeth — it raises if any C++
        # value is missing from `FLIGHT_PHASE_CATEGORY` (pre-fix the
        # frontend's silent "coast" fallback bypassed this and lied
        # for 11/17 phases — Rule #15 root cause).
        tool.assert_full_coverage(enum)

    def test_every_category_value_is_canonical_bucket(self, tool) -> None:
        # The 6-bucket categorisation is the canonical UI grouping.
        # Adding a 7th category here without updating ALL_CATEGORIES
        # MUST fail (the gate enforces the closed set).
        for cat in tool.FLIGHT_PHASE_CATEGORY.values():
            assert cat in tool.ALL_CATEGORIES, (
                f"Category {cat!r} is not in ALL_CATEGORIES — "
                "update tool first"
            )

    def test_safe_mode_is_not_silent_coast(self, tool) -> None:
        assert tool.FLIGHT_PHASE_CATEGORY["SafeMode"] == "safe"

    def test_powered_ascent_is_boost_not_terminal(self, tool) -> None:
        # Pre-fix `PoweredAscent` (4) mapped to "terminal" — the
        # most operator-misleading reversal in the D2 sweep
        # (the engine was firing while the HUD said "terminal").
        assert tool.FLIGHT_PHASE_CATEGORY["PoweredAscent"] == "boost"

    def test_launch_is_boost_not_apogee(self, tool) -> None:
        # Pre-fix `Launch` (3) mapped to "apogee" — the second
        # most misleading reversal. Launch is the first ignition
        # moment (motor LIT), NOT the peak of flight.
        assert tool.FLIGHT_PHASE_CATEGORY["Launch"] == "boost"


# --------------------------------------------------------------------------
# 3. Generated TS file — emitter shape.
# --------------------------------------------------------------------------
class TestTsEmitter:
    def test_emitted_ts_contains_all_16_int_codes(self) -> None:
        ts_text = TS_OUT.read_text(encoding="utf-8")
        for code in [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 255]:
            # Each int code MUST appear as a `Record<FlightPhaseId, ...>`
            # key in the FLIGHT_PHASE_CATEGORY object.
            assert f"  {code}: '" in ts_text, (
                f"Generated TS missing category for code {code}"
            )

    def test_emitted_ts_contains_all_16_canonical_names(self) -> None:
        ts_text = TS_OUT.read_text(encoding="utf-8")
        for name in [
            "SafeOnPad", "Preflight", "Armed", "Launch",
            "PoweredAscent", "Burnout", "CoastAscent", "NearSpaceAscent",
            "ExoatmCoast", "Apogee", "Midcourse", "Terminal",
            "ImpactPrep", "Impact", "MissionComplete", "SafeMode",
        ]:
            assert name in ts_text, f"Generated TS missing name {name}"

    def test_emitted_ts_marks_file_as_generated(self) -> None:
        ts_text = TS_OUT.read_text(encoding="utf-8")
        assert "AUTO-GENERATED FILE — DO NOT EDIT BY HAND" in ts_text


# --------------------------------------------------------------------------
# 4. Generated Python file — emitter shape.
# --------------------------------------------------------------------------
class TestPythonEmitter:
    def test_emitted_python_imports_clean(self) -> None:
        # The Python mirror MUST import as a real module (no syntax /
        # collision errors). Stricter than just reading the text.
        mod = _import_module("flight_phase_generated", PY_OUT)
        assert hasattr(mod, "FlightPhase")
        assert hasattr(mod, "FLIGHT_PHASE_CATEGORY")
        assert hasattr(mod, "flight_phase_category")

    def test_python_integer_codes_match_cpp(self, tool) -> None:
        mod = _import_module("flight_phase_generated", PY_OUT)
        header = CPP_HEADER.read_text(encoding="utf-8")
        enum = tool.parse_cpp_enum(header, "FlightPhase")
        for v in enum.values:
            py_value = getattr(mod.FlightPhase, v.name)
            assert int(py_value) == v.code, (
                f"Python {v.name} = {int(py_value)} != C++ {v.code}"
            )

    def test_python_category_for_safe_mode_is_not_coast(self) -> None:
        mod = _import_module("flight_phase_generated", PY_OUT)
        assert mod.flight_phase_category(255) == "safe"
        assert mod.flight_phase_category(999) == "safe"  # out-of-range default

    def test_python_label_for_powered_ascent_is_correct(self) -> None:
        mod = _import_module("flight_phase_generated", PY_OUT)
        assert mod.flight_phase_label(4) == "Powered ascent"


# --------------------------------------------------------------------------
# 5. Freshness gate — the CI teeth.
# --------------------------------------------------------------------------
class TestFreshnessGate:
    def test_freshness_gate_passes_on_repo_state(self) -> None:
        # Run the gate exactly the way CI does — exit 0 means the
        # on-disk mirrors are bit-for-bit what the generator emits.
        rc = subprocess.call(
            [sys.executable, str(FRESHNESS_GATE)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        assert rc == 0, (
            "Freshness gate FAILED — mirrors are out of date. Run "
            "`python3 tools/check_enum_codegen_freshness.py --autofix`"
        )

    def test_check_flag_is_idempotent(self, tool) -> None:
        # The generator's --check mode MUST be a pure read; running
        # it twice MUST not modify the on-disk files.
        sig_before = (TS_OUT.read_bytes(), PY_OUT.read_bytes())
        rc = tool.regenerate(check_only=True)
        sig_after = (TS_OUT.read_bytes(), PY_OUT.read_bytes())
        assert rc == 0
        assert sig_before == sig_after, (
            "tools/cpp_enum_codegen.py --check modified files (it MUST be read-only)"
        )
