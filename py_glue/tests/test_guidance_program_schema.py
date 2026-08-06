"""J-GNC-PROGRAM — Pydantic schema validation for the user-authored guidance
program (the guidance *state machine*).

This is the **schema half** of J-GNC-PROGRAM (mirrors the split in
``test_gnc_param_schemas.py``). It locks the validators on the new
``RunRequest.guidance_program`` field + its ``GuidancePhaseSpec`` element, and
runs on ANY host (pure pydantic — no compiled ``jihad_py.so`` needed). The
**wiring half** (``build_guidance_program`` mutates a ``GuidanceProgramGuidance``
that drives the C++ ``ClosedLoopRunner``) lives in the wire-level run test and
requires the rebuilt pybind extension.

Invariants pinned here:
  * a valid ordered program is accepted (state machine authored end-to-end);
  * a threshold guard with no ``guard_value`` is rejected (no silent no-op);
  * ``range_to_go_below`` accepts a finite non-negative slant-range threshold;
  * the LAST segment must end on a terminal guard (immediate/manual) — it has
    no next segment to advance to;
  * a program longer than the SSOT cap (16) is rejected (no silent truncation);
  * extra keys on a segment are forbidden (Rule #14 strict wire).

@req SR-MIS-012 SR-GUI-WIRE-001 Rule #14 Rule #16 Rule #24 Rule #94
"""
from __future__ import annotations

import importlib.util
import sys
import types as _types
from pathlib import Path

import pytest

# Prefer the canonical module when the native package is available. The former
# bootstrap always replaced ``sys.modules['m13_py.server.schemas']`` during
# collection, even after ``app.py`` had imported the canonical class objects.
# That split Pydantic model identity and made later endpoint tests reject a
# perfectly valid ``TargetPose`` instance. The source-only fallback remains for
# hosts without the compiled extension, but it is reached only there.
_SERVER_DIR = Path(__file__).resolve().parents[1] / "m13_py" / "server"
try:
    from m13_py.server import schemas as _schemas
except ImportError:
    _aliasing_spec = importlib.util.spec_from_file_location(
        "m13_py.server._aliasing", _SERVER_DIR / "_aliasing.py",
        submodule_search_locations=[],
    )
    assert _aliasing_spec is not None and _aliasing_spec.loader is not None
    _aliasing_mod = importlib.util.module_from_spec(_aliasing_spec)
    sys.modules["m13_py.server._aliasing"] = _aliasing_mod
    _aliasing_spec.loader.exec_module(_aliasing_mod)

    sys.modules.setdefault("m13_py", _types.ModuleType("m13_py"))
    _stub = _types.ModuleType("m13_py.server")
    _stub.__path__ = [str(_SERVER_DIR)]
    sys.modules.setdefault("m13_py.server", _stub)
    _server_pkg = sys.modules["m13_py.server"]
    if not hasattr(_server_pkg, "__path__"):
        _server_pkg.__path__ = [str(_SERVER_DIR)]
    _server_pkg._aliasing = _aliasing_mod  # type: ignore[attr-defined]

    _spec = importlib.util.spec_from_file_location(
        "m13_py.server.schemas", _SERVER_DIR / "schemas.py",
        submodule_search_locations=[],
    )
    assert _spec is not None and _spec.loader is not None
    _schemas = importlib.util.module_from_spec(_spec)
    sys.modules["m13_py.server.schemas"] = _schemas
    _spec.loader.exec_module(_schemas)

from pydantic import ValidationError  # noqa: E402

GuidancePhaseSpec = _schemas.GuidancePhaseSpec
RunRequest = _schemas.RunRequest
MAX = _schemas._MAX_GUIDANCE_SEGMENTS


def _seg(law_id="pn", guard="immediate", guard_value=None):
    d = {"law_id": law_id, "guard": guard}
    if guard_value is not None:
        d["guard_value"] = guard_value
    return d


def _target():
    return {"position_ned": [1000.0, 0.0, -100.0]}


class TestGuidancePhaseSpec:
    def test_valid_threshold_segment(self):
        s = GuidancePhaseSpec(law_id="pn", guard="altitude_below", guard_value=5000.0)
        assert s.guard == "altitude_below" and s.guard_value == 5000.0

    def test_no_value_guard_omits_value(self):
        s = GuidancePhaseSpec(law_id="ballistic", guard="burnout")
        assert s.guard_value is None

    def test_threshold_guard_requires_value(self):
        with pytest.raises(ValidationError):
            GuidancePhaseSpec(law_id="pn", guard="altitude_above")

    def test_range_guard_accepts_nonnegative_finite_threshold(self):
        s = GuidancePhaseSpec(
            law_id="pn", guard="range_to_go_below", guard_value=1000.0)
        assert s.guard_value == 1000.0

    @pytest.mark.parametrize("value", [-1.0, float("nan"), float("inf")])
    def test_range_guard_rejects_invalid_threshold(self, value):
        with pytest.raises(ValidationError):
            GuidancePhaseSpec(
                law_id="pn", guard="range_to_go_below", guard_value=value)

    def test_extra_key_forbidden(self):
        with pytest.raises(ValidationError):
            GuidancePhaseSpec(law_id="pn", guard="immediate", bogus=1)

    def test_pn_biased_accepts_explicit_authority_entry_lifecycle(self):
        s = GuidancePhaseSpec(
            law_id="pn-biased", guard="immediate",
            reference_epoch="segment_entry",
            preactivation_policy="none",
            reset_policy="segment_entry",
            handoff_type="crossfade", handoff_duration_s=0.5,
            handoff_slew_rate_mps3=200.0,
        )
        assert s.reference_epoch == "segment_entry"
        assert s.preactivation_policy == "none"

    def test_pn_biased_rejects_unapplied_launch_shadow_evolution(self):
        with pytest.raises(ValidationError, match="reference_epoch"):
            GuidancePhaseSpec(
                law_id="pn-biased", guard="immediate",
                reference_epoch="launch")

    def test_crossfade_requires_positive_duration(self):
        with pytest.raises(ValidationError, match="handoff_duration_s"):
            GuidancePhaseSpec(
                law_id="pn", guard="immediate", handoff_type="crossfade")


class TestRunRequestGuidanceProgram:
    @pytest.mark.parametrize(
        "guard", ["time_since_start", "time_since_ignition", "velocity_above", "velocity_below"]
    )
    def test_negative_time_and_speed_thresholds_rejected(self, guard):
        with pytest.raises(ValidationError, match="non-negative"):
            RunRequest(
                guidance_program=[
                    _seg("ballistic", guard, -1.0),
                    _seg("pn", "manual"),
                ]
            )

    def test_signed_altitude_threshold_remains_valid(self):
        req = RunRequest(
            guidance_program=[
                _seg("ballistic", "altitude_below", -10.0),
                _seg("passthrough", "manual"),
            ]
        )
        assert req.guidance_program[0].guard_value == -10.0

    def test_none_program_ok(self):
        assert RunRequest().guidance_program is None

    def test_valid_program_accepted(self):
        prog = [
            _seg("pitch-program", "burnout"),
            _seg("ballistic", "flight_phase_reached", 11),
            _seg("apn", "immediate"),
        ]
        r = RunRequest(guidance_program=prog, target_pose=_target())
        assert len(r.guidance_program) == 3
        assert r.guidance_program[0].guard == "burnout"

    def test_last_segment_must_be_terminal_guard(self):
        prog = [
            _seg("pitch-program", "burnout"),
            _seg("pn", "flight_phase_reached", 11),  # non-terminal LAST → reject
        ]
        with pytest.raises(ValidationError):
            RunRequest(guidance_program=prog)

    def test_manual_is_a_valid_terminal_guard(self):
        r = RunRequest(
            guidance_program=[_seg("pn", "manual")], target_pose=_target()
        )
        assert r.guidance_program[-1].guard == "manual"

    @pytest.mark.parametrize("guard", ["immediate", "manual"])
    def test_terminal_guard_is_rejected_before_final_segment(self, guard):
        with pytest.raises(ValidationError, match="before the final segment"):
            RunRequest(
                guidance_program=[
                    _seg("pitch-program", guard),
                    _seg("pn", "manual"),
                ]
            )

    def test_overflow_rejected(self):
        prog = [_seg("pn", "immediate")] * (MAX + 1)
        with pytest.raises(ValidationError):
            RunRequest(guidance_program=prog)

    def test_exactly_max_segments_ok(self):
        # MAX-1 immediate-guarded would terminate early; build a valid MAX-length
        # program: (MAX-1) threshold segments + 1 terminal segment.
        prog = [_seg("pn", "time_since_start", float(i + 1)) for i in range(MAX - 1)]
        prog.append(_seg("apn", "immediate"))
        r = RunRequest(guidance_program=prog, target_pose=_target())
        assert len(r.guidance_program) == MAX
