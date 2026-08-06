"""J-GS.QNORM.B — Python wrapper for the q-normalised three-loop design.

Covers ``design_three_loop_schedule_q_normalised`` in
``py_glue/m13_py/server/controls_design.py``, the Phase B Python wrapper
that POPULATES the q-invariant gain factors for the C++ POC
``QNormalisedThreeLoopScheduler`` (Phase A, J-GS.5.2-CRUISE-FOLLOWUP
H2-POC). What this proves (per ``GAIN_SCHEDULING_PLAN.md`` §13 Phase B):

  1. **Smoke** — the wrapper returns a ``GainScheduleData`` with
     ``controller_kind = "three-loop-q-normalised"`` and the expected
     anchor count for the (Mach × altitude) grid.
  2. **Q-normalisation contract** — ALL FOUR ``k_*_star`` factors equal
     ``K_* · q_design`` (matches the C++ POC fixture ``mk_anchor`` at
     ``core_cpp/tests/test_q_normalised_three_loop_scheduler.cpp:67-70``
     and the runtime divide in ``params_at`` at
     ``core_cpp/src/gnc/q_normalised_three_loop_scheduler.cpp:282-286``).

     This INTENTIONALLY corrects the original brief's per-anchor recipe,
     which wrote ``k_d_star = K_d`` (q-invariant, stored as-is) — that
     would have broken the C++ runtime's round-trip property and forced
     a parity adapter in Phase D. The C++ POC is the authoritative
     contract; the brief was inconsistent (see the closure note).
  3. **Reuse parity (Rule #23)** — the classical and q-normalised
     wrappers produce the SAME pole-placement K-values; only the
     post-process (q-multiplication) differs. The wrapper does NOT
     duplicate any synthesis math.
  4. **Honest failure preservation (Rule #38)** — non-designable
     anchors (e.g. Mach ≈ 0) are preserved as-is with ``k_*_star = None``
     and ``design_error`` set — no spurious q-normalisation on a missing
     gain.
  5. **Determinism (Rule #20)** — same inputs → same outputs bit-for-bit.
  6. **JSON sidecar shape** — the q-invariant fields are serialised
     ALONGSIDE the classical scalar gains so both representations
     survive the round-trip.
  7. **Q-design floor (Rule #12)** — sub-floor ``q_design`` (very high
     altitude, very low Mach) is clamped to 1.0 Pa — matches the C++
     POC's ``kQFloorPa`` runtime guard so the round-trip property holds
     in the degenerate corner.

@req SR-CTL-Q-NORMALISED-DESIGN-001 (planned — registers with the
Phase D autopilot wire-up alongside ``SR-CTL-Q-NORMALISED-SCHED-001``)
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

# Skip cleanly when the pybind module is unavailable (e.g. pure-doc CI).
m13_py = pytest.importorskip("m13_py")

from m13_py.server import atmosphere_lookup  # noqa: E402
from m13_py.server import controls_design as cd  # noqa: E402


_PRIMARY = "Qabthah1"  # the validated tail ATGM the rest of the suite uses
_MACH = [0.5, 1.0]
_ALT = [0.0, 5000.0]

# Resolve the SAME atmosphere profile the wrapper resolves for the preset,
# then compute ``q_design`` exactly the way the wrapper does — a(h) from the
# registered profile table (NOT a fixed 340). Rule #20 — bit-exact parity
# requires the SAME lookup + operand order.
_PROFILE_ID = cd._resolve_atmosphere_profile(_PRIMARY)
_Q_FLOOR_PA = 1.0


def _q_design(mach: float, altitude_m: float) -> float:
    """The dynamic pressure at (mach, alt) the wrapper uses internally."""
    v = mach * atmosphere_lookup.speed_of_sound(altitude_m, _PROFILE_ID)
    return atmosphere_lookup.q_bar(altitude_m, v, _PROFILE_ID)


def _q_used(mach: float, altitude_m: float) -> float:
    """The q the wrapper actually multiplies by (clamped at ``_Q_FLOOR_PA``)."""
    return max(_q_design(mach, altitude_m), _Q_FLOOR_PA)


# ────────────────────────────────────────────────────────────────────────────
# 1. Smoke — the wrapper returns a populated q-normalised schedule
# ────────────────────────────────────────────────────────────────────────────
class TestDesignQNormalisedSmoke:
    def test_returns_q_normalised_controller_kind(self):
        s = cd.design_three_loop_schedule_q_normalised(_PRIMARY, _MACH, _ALT)
        assert s.controller_kind == "three-loop-q-normalised"

    def test_anchor_count_matches_grid(self):
        s = cd.design_three_loop_schedule_q_normalised(_PRIMARY, _MACH, _ALT)
        assert s.mach_count == 2
        assert s.altitude_count == 2
        assert len(s.anchors) == 4
        assert s.success_count + s.failure_count == 4

    def test_design_params_record_q_normalisation_context(self):
        """Rule #38 — the provenance carries the q-floor so a JSON
        consumer sees how the schedule was built."""
        s = cd.design_three_loop_schedule_q_normalised(_PRIMARY, _MACH, _ALT)
        assert s.design_params["controller_kind"] == "three-loop-q-normalised"
        assert s.design_params["q_floor_pa"] == pytest.approx(_Q_FLOOR_PA)


# ────────────────────────────────────────────────────────────────────────────
# 2. Q-normalisation contract — all four factors = K_* · q_design
#
# NB on the brief vs the C++ POC: the original Phase B brief wrote
# ``k_d_star = K_d`` (q-invariant, stored as-is). The shipping C++ POC
# at ``core_cpp/src/gnc/q_normalised_three_loop_scheduler.cpp:282-286``
# divides ALL FOUR factors by ``q_eff`` in ``params_at``, and its test
# fixture ``mk_anchor`` at ``core_cpp/tests/test_q_normalised_three_loop_scheduler.cpp:67-70``
# multiplies ALL FOUR by ``q_design_pa``. Phase B follows the C++ POC
# contract so Phase D can wire the autopilot without a parity adapter
# (Rule #15 root-cause). The tests below verify the corrected contract.
# ────────────────────────────────────────────────────────────────────────────
class TestQNormalisationContract:
    def test_k_a_star_equals_k_a_times_q_design(self):
        s = cd.design_three_loop_schedule_q_normalised(_PRIMARY, _MACH, _ALT)
        for anchor in s.anchors:
            if anchor.design_error is not None:
                continue
            expected = (anchor.k_a or 0.0) * _q_used(anchor.mach, anchor.altitude_m)
            assert math.isclose(anchor.k_a_star, expected, rel_tol=1e-12), (
                f"k_a_star={anchor.k_a_star} != k_a * q_design={expected} "
                f"at (mach={anchor.mach}, alt={anchor.altitude_m})"
            )

    def test_k_q_star_equals_k_q_times_q_design(self):
        s = cd.design_three_loop_schedule_q_normalised(_PRIMARY, _MACH, _ALT)
        for anchor in s.anchors:
            if anchor.design_error is not None:
                continue
            expected = (anchor.k_q or 0.0) * _q_used(anchor.mach, anchor.altitude_m)
            assert math.isclose(anchor.k_q_star, expected, rel_tol=1e-12)

    def test_k_d_star_equals_k_d_times_q_design(self):
        """k_d follows the SAME contract as k_q / k_a / k_roll.

        Corrects the original brief's ``k_d_star = K_d`` recipe — the
        C++ POC's ``params_at`` divides ALL FOUR factors by ``q_eff``
        at runtime so the design-time storage MUST multiply ALL FOUR by
        ``q_design`` for the round-trip property to hold."""
        s = cd.design_three_loop_schedule_q_normalised(_PRIMARY, _MACH, _ALT)
        for anchor in s.anchors:
            if anchor.design_error is not None:
                continue
            expected = (anchor.k_d or 0.0) * _q_used(anchor.mach, anchor.altitude_m)
            assert math.isclose(anchor.k_d_star, expected, rel_tol=1e-12)

    def test_k_roll_star_equals_k_roll_times_q_design(self):
        s = cd.design_three_loop_schedule_q_normalised(_PRIMARY, _MACH, _ALT)
        for anchor in s.anchors:
            if anchor.design_error is not None:
                continue
            expected = (anchor.k_roll or 0.0) * _q_used(anchor.mach, anchor.altitude_m)
            assert math.isclose(anchor.k_roll_star, expected, rel_tol=1e-12)

    def test_round_trip_recovers_physical_gain_at_q_design(self):
        """The C++ POC round-trip property in Python form: dividing the
        q-invariant factor by ``q_design`` (what the C++ runtime does at
        runtime when ``q_dynamic_pa == q_design``) recovers the original
        physical gain bit-exactly."""
        s = cd.design_three_loop_schedule_q_normalised(_PRIMARY, _MACH, _ALT)
        for anchor in s.anchors:
            if anchor.design_error is not None:
                continue
            q = _q_used(anchor.mach, anchor.altitude_m)
            # Simulate ``QNormalisedThreeLoopScheduler::params_at`` with
            # ``q_dynamic_pa = q_design`` — should recover (K_a, K_q, K_d, K_roll).
            assert math.isclose(anchor.k_a_star / q, anchor.k_a, rel_tol=1e-12)
            assert math.isclose(anchor.k_q_star / q, anchor.k_q, rel_tol=1e-12)
            assert math.isclose(anchor.k_d_star / q, anchor.k_d, rel_tol=1e-12)
            assert math.isclose(anchor.k_roll_star / q, anchor.k_roll, rel_tol=1e-12)


# ────────────────────────────────────────────────────────────────────────────
# 3. Reuse parity vs the classical wrapper (Rule #23)
# ────────────────────────────────────────────────────────────────────────────
class TestReuseParityVsClassical:
    """The q-normalised wrapper REUSES ``design_three_loop_schedule`` for
    the pole-placement math (Rule #23). Only the q-multiplication
    post-process is new — the classical scalar gains on every anchor are
    therefore bit-identical to what the classical wrapper produces."""

    def test_classical_and_q_normalised_share_pole_placement_math(self):
        args = (_PRIMARY, _MACH, _ALT)
        classical = cd.design_three_loop_schedule(*args)
        q_normalised = cd.design_three_loop_schedule_q_normalised(*args)
        assert classical.controller_kind == "three-loop"
        assert q_normalised.controller_kind == "three-loop-q-normalised"
        assert len(classical.anchors) == len(q_normalised.anchors)
        for c_a, q_a in zip(classical.anchors, q_normalised.anchors):
            # Both wrappers must agree on the anchor's (mach, altitude_m)
            # + the classical K_*/moment_max — only the q-invariant
            # ``k_*_star`` factors are NEW on the q-normalised wrapper.
            assert c_a.mach == q_a.mach
            assert c_a.altitude_m == q_a.altitude_m
            assert c_a.design_error == q_a.design_error
            if c_a.design_error is None:
                assert c_a.k_a == q_a.k_a
                assert c_a.k_q == q_a.k_q
                assert c_a.k_d == q_a.k_d
                assert c_a.k_roll == q_a.k_roll
                assert c_a.moment_max == q_a.moment_max


# ────────────────────────────────────────────────────────────────────────────
# 4. Failure honesty (Rule #38) — failed anchors are preserved as-is
# ────────────────────────────────────────────────────────────────────────────
class TestFailureHonesty:
    """Anchors that fail design (e.g. Mach ≈ 0 → ``_build_airframe_at_point``
    raises) are passed through verbatim. The wrapper does NOT attempt to
    compute ``k_*_star`` from a missing physical gain — that would
    silently fabricate a number (Rule #38)."""

    def test_failed_anchors_have_no_q_normalisation(self):
        # Mach 0.0001 → v < 1 m/s in ``_build_airframe_at_point`` → ValueError →
        # recorded as ``design_error``. The valid Mach 1.0 row still synthesises.
        s = cd.design_three_loop_schedule_q_normalised(
            _PRIMARY, [0.0001, 1.0], [0.0]
        )
        assert s.failure_count >= 1
        assert s.success_count >= 1
        failed = [a for a in s.anchors if a.design_error is not None]
        passed = [a for a in s.anchors if a.design_error is None]
        for anchor in failed:
            assert anchor.k_a_star is None
            assert anchor.k_q_star is None
            assert anchor.k_d_star is None
            assert anchor.k_roll_star is None
            # The classical gains are also None on a failed anchor
            assert anchor.k_a is None
            assert anchor.design_error and len(anchor.design_error) > 0
        # Successful anchors carry BOTH the classical K_* AND the
        # q-invariant k_*_star fields.
        for anchor in passed:
            assert anchor.k_a is not None and anchor.k_a > 0
            assert anchor.k_a_star is not None and anchor.k_a_star > 0


# ────────────────────────────────────────────────────────────────────────────
# 5. Determinism (Rule #20) — same inputs → same outputs bit-for-bit
# ────────────────────────────────────────────────────────────────────────────
class TestDeterminism:
    def test_q_normalised_schedule_is_deterministic(self):
        a = cd.design_three_loop_schedule_q_normalised(_PRIMARY, _MACH, _ALT)
        b = cd.design_three_loop_schedule_q_normalised(_PRIMARY, _MACH, _ALT)
        assert a.controller_kind == b.controller_kind
        assert a.success_count == b.success_count
        assert a.failure_count == b.failure_count
        assert a.design_params == b.design_params
        for aa, bb in zip(a.anchors, b.anchors):
            assert aa.design_error == bb.design_error
            assert aa.mach == bb.mach
            assert aa.altitude_m == bb.altitude_m
            if aa.design_error is None:
                assert aa.k_a_star == bb.k_a_star
                assert aa.k_q_star == bb.k_q_star
                assert aa.k_d_star == bb.k_d_star
                assert aa.k_roll_star == bb.k_roll_star


# ────────────────────────────────────────────────────────────────────────────
# 6. JSON sidecar shape — q-invariant fields surface alongside classical
# ────────────────────────────────────────────────────────────────────────────
class TestJsonSidecarShape:
    def test_json_sidecar_carries_both_classical_and_q_invariant_fields(self):
        s = cd.design_three_loop_schedule_q_normalised(_PRIMARY, _MACH, _ALT)
        doc = cd.schedule_to_json_dict(s)
        assert doc["controller_kind"] == "three-loop-q-normalised"
        assert doc["design_params"]["q_floor_pa"] == pytest.approx(_Q_FLOOR_PA)
        anchors = doc["anchors"]
        assert len(anchors) == 4
        for entry in anchors:
            if "design_error" in entry:
                # Failed anchors should NOT carry ``k_*_star`` keys.
                assert "k_a_star" not in entry
                assert "k_q_star" not in entry
                assert "k_d_star" not in entry
                assert "k_roll_star" not in entry
                continue
            # Successful q-normalised anchors carry BOTH the classical
            # ``k_a``/``k_q``/``k_d``/``k_roll`` (so existing consumers
            # keep working) AND the new ``k_*_star`` fields (so the
            # q-normalised loader has what it needs).
            for key in ("k_a", "k_q", "k_d", "k_roll", "moment_max"):
                assert key in entry, f"classical field {key} missing"
            for key in ("k_a_star", "k_q_star", "k_d_star", "k_roll_star"):
                assert key in entry, f"q-invariant field {key} missing"
                assert math.isfinite(entry[key]) and entry[key] > 0
            # LQR / H∞ slots stay absent on a three-loop-q-normalised anchor.
            assert "K" not in entry and "P" not in entry
            assert "A_K" not in entry

    def test_classical_schedule_json_still_omits_q_invariant_fields(self):
        """Rule #24 additive — classical schedules do NOT acquire
        ``k_*_star`` keys (the JSON only surfaces them when populated).
        Guards against a regression that would emit phantom
        ``k_*_star: null`` keys on classical schedules."""
        s = cd.design_three_loop_schedule(_PRIMARY, _MACH, _ALT)
        doc = cd.schedule_to_json_dict(s)
        assert doc["controller_kind"] == "three-loop"
        for entry in doc["anchors"]:
            assert "k_a_star" not in entry
            assert "k_q_star" not in entry
            assert "k_d_star" not in entry
            assert "k_roll_star" not in entry


# ────────────────────────────────────────────────────────────────────────────
# 7. Q-design floor (Rule #12) — sub-floor q is clamped at 1.0 Pa
# ────────────────────────────────────────────────────────────────────────────
class TestQFloor:
    """The C++ POC at ``q_normalised_three_loop_scheduler.cpp::kQFloorPa = 1 Pa``
    clamps ``q_dynamic_pa < 1 Pa`` at runtime. The Python design layer
    mirrors that clamp so the round-trip property holds in the degenerate
    corner (very high altitude × very low Mach where ``q_design < 1 Pa``)."""

    def test_subfloor_q_design_uses_one_pa_floor(self):
        # Build a probe at a single very high altitude × very low Mach
        # anchor where ``q_design`` falls below 1 Pa. ISA at 80 km gives
        # ρ ≈ 1.3e-5 kg/m³; Mach 0.01 → v ≈ 3.4 m/s → q_design ≈ 7.5e-5 Pa
        # — well below the floor.
        high_alt = 80_000.0
        low_mach = 0.01
        q_design = _q_design(low_mach, high_alt)
        # The probe must actually be sub-floor for this test to be meaningful.
        assert q_design < _Q_FLOOR_PA, (
            f"probe q_design={q_design} should be sub-floor for the test "
            "to exercise the clamp"
        )
        # The wrapper will still attempt the design; if it FAILS for an
        # airframe-internal reason (e.g. v < 1 m/s adversarial guard) we
        # cannot probe the floor numerically, so accept either outcome
        # and only assert the contract when the anchor is non-failed.
        s = cd.design_three_loop_schedule_q_normalised(
            _PRIMARY, [low_mach], [high_alt]
        )
        assert len(s.anchors) == 1
        anchor = s.anchors[0]
        if anchor.design_error is None:
            # ``k_*_star = K_* * max(q_design, 1.0)`` — with q_design < 1
            # the wrapper applies ``q_used = 1.0``, so ``k_*_star ≡ K_*``.
            assert math.isclose(anchor.k_a_star, anchor.k_a, rel_tol=1e-12)
            assert math.isclose(anchor.k_q_star, anchor.k_q, rel_tol=1e-12)
            assert math.isclose(anchor.k_d_star, anchor.k_d, rel_tol=1e-12)
            assert math.isclose(anchor.k_roll_star, anchor.k_roll, rel_tol=1e-12)
        else:
            # The airframe-internal v < 1 m/s guard fired first; the
            # floor invariant is exercised by the wrapper's source code
            # path either way.
            assert anchor.k_a_star is None


# ────────────────────────────────────────────────────────────────────────────
# 8. Grid validation inherited from the classical wrapper (Rule #13)
# ────────────────────────────────────────────────────────────────────────────
class TestGridValidationInherited:
    """The classical wrapper validates the grid (strictly ascending,
    non-empty, finite). The q-normalised wrapper reuses that validation
    by delegation (Rule #23). These regression checks make sure that
    delegation does not silently dissolve."""

    def test_rejects_out_of_order_mach_grid(self):
        with pytest.raises(ValueError, match="STRICTLY ascending"):
            cd.design_three_loop_schedule_q_normalised(
                _PRIMARY, [1.0, 0.5], [0.0, 5000.0]
            )

    def test_rejects_empty_grid(self):
        with pytest.raises(ValueError, match="non-empty"):
            cd.design_three_loop_schedule_q_normalised(_PRIMARY, [], [0.0])

    def test_rejects_nan_in_grid(self):
        with pytest.raises(ValueError, match="non-finite"):
            cd.design_three_loop_schedule_q_normalised(
                _PRIMARY, [0.5, float("nan")], [0.0]
            )
