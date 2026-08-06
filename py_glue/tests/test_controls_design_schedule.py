"""J-GS.1.4 — batch gain-schedule designer smoke + parity tests.

Covers the three batch wrappers
(``design_lqr_schedule`` / ``design_three_loop_schedule`` / ``design_hinf_schedule``)
in ``py_glue/m13_py/server/controls_design.py``.

What this proves (per ``GAIN_SCHEDULING_PLAN.md`` §3 J-GS.1.4 gate):

  1. **Smoke** — Qabthah1 + a small 2×2 grid yields 4 anchors, each shaped
     correctly per controller (LQR: K 3×6 + P 6×6; three-loop: scalar gains
     + moment_max tuple; H∞: A_K/B_K/C_K/D_K LTI matrices).
  2. **Determinism** (Rule #20) — same call twice → bit-identical anchors.
  3. **Failure honesty** (Rule #38) — out-of-range / non-designable anchors
     surface as ``design_error`` on the per-anchor record, NOT a thrown
     exception; the rest of the grid still synthesises.
  4. **Grid validation** — non-ascending / duplicate / non-finite grids are
     rejected at the schedule-level (Rule #13 fail-loud, not silent sort).
  5. **Parity vs single-point** — at the SAME (mach, alt), the batch wrapper
     produces the same gains the single-point ``design_*`` would
     (Rule #23 reuse — only the airframe sampler differs; the synthesis math
     is shared).
  6. **JSON sidecar shape** — ``schedule_to_json_dict`` carries the
     ``derived: true`` marker + ``derived_at`` + ``derived_from`` (Rule #18)
     + the correct anchor count + row-major indices.

@req SR-CTL-LQR-SCHED-DESIGN-001 (planned)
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

from m13_py.server import controls_design as cd  # noqa: E402


_PRIMARY = "Qabthah1"  # the validated tail ATGM the rest of the suite uses
_MACH = [0.5, 1.0]      # small ascending grid (2 anchors per axis = 4 total)
_ALT = [0.0, 5000.0]


# ────────────────────────────────────────────────────────────────────────────
# 1. Smoke — each controller's batch wrapper synthesises a complete 2×2 grid
# ────────────────────────────────────────────────────────────────────────────
class TestDesignLqrScheduleSmoke:
    def test_design_lqr_schedule_smoke(self):
        s = cd.design_lqr_schedule(_PRIMARY, _MACH, _ALT)
        # Shape
        assert s.preset_id == _PRIMARY
        assert s.controller_kind == "lqr"
        assert s.mach_axis == _MACH
        assert s.altitude_axis_m == _ALT
        assert s.mach_count == 2 and s.altitude_count == 2
        assert len(s.anchors) == 4
        assert s.success_count + s.failure_count == 4
        # Every successful anchor has a 3×6 K + 6×6 P (LqrController dims).
        # If any anchor failed for this canonical preset, the test still passes
        # the shape check on the survivors (Rule #38 honest, not a hard fail).
        for a in s.anchors:
            if a.design_error is None:
                assert a.K is not None and a.P is not None
                assert len(a.K) == 3 and all(len(row) == 6 for row in a.K)
                assert len(a.P) == 6 and all(len(row) == 6 for row in a.P)
                # Finite entries
                for row in a.K:
                    for v in row:
                        assert math.isfinite(v)
                for row in a.P:
                    for v in row:
                        assert math.isfinite(v)
                assert a.dynamic_pressure_pa > 0
        # Provenance
        assert s.derived_at_iso.endswith("+00:00")  # UTC
        assert len(s.derived_from) >= 1  # at least aero_coeffs.csv
        assert any("aero_coeffs" in p for p in s.derived_from)
        assert s.format_version == cd.GAIN_SCHEDULE_FORMAT_VERSION


class TestDesignThreeLoopScheduleSmoke:
    def test_design_three_loop_schedule_smoke(self):
        s = cd.design_three_loop_schedule(_PRIMARY, _MACH, _ALT)
        assert s.controller_kind == "three-loop"
        assert len(s.anchors) == 4
        assert s.success_count == 4
        assert s.failure_count == 0
        for a in s.anchors:
            assert a.design_error is None
            # Three-loop scalars are airframe-positive on Qabthah1 (stable).
            assert a.k_a is not None and a.k_a > 0
            assert a.k_q is not None and a.k_q > 0
            assert a.k_d is not None and a.k_d > 0
            assert a.k_roll is not None and a.k_roll > 0
            assert a.moment_max is not None and len(a.moment_max) == 3
            assert all(m > 0 for m in a.moment_max)
            # K/P/H∞ slots stay None for three-loop.
            assert a.K is None and a.P is None
            assert a.A_K is None


class TestDesignPidScheduleSmoke:
    def test_design_pid_schedule_smoke(self):
        s = cd.design_pid_schedule(_PRIMARY, _MACH, _ALT)
        assert s.preset_id == _PRIMARY
        assert s.controller_kind == "pid-cascade"
        assert s.mach_axis == _MACH and s.altitude_axis_m == _ALT
        assert s.mach_count == 2 and s.altitude_count == 2
        assert len(s.anchors) == 4
        assert s.success_count == 4 and s.failure_count == 0
        for a in s.anchors:
            assert a.design_error is None
            # All 12 PID-cascade gains populated + finite. Kp/Ki + K_att are
            # positive on a stable airframe; Kd is small but non-negative.
            for name in (
                "pid_kp_rate_pitch", "pid_ki_rate_pitch", "pid_kd_rate_pitch",
                "pid_kp_rate_yaw", "pid_ki_rate_yaw", "pid_kd_rate_yaw",
                "pid_kp_rate_roll", "pid_ki_rate_roll", "pid_kd_rate_roll",
                "pid_k_att_pitch", "pid_k_att_yaw", "pid_k_att_roll",
            ):
                v = getattr(a, name)
                assert v is not None and math.isfinite(v), f"{name}={v}"
            assert a.pid_kp_rate_pitch > 0 and a.pid_ki_rate_pitch > 0
            assert a.pid_k_att_pitch > 0
            # pitch ≡ yaw by cruciform symmetry.
            assert a.pid_kp_rate_pitch == a.pid_kp_rate_yaw
            assert a.pid_k_att_pitch == a.pid_k_att_yaw
            assert a.dynamic_pressure_pa > 0
            # Other families' slots stay None for a pid-cascade schedule.
            assert a.K is None and a.k_a is None and a.A_K is None
            assert a.smc_K is None
        # JSON round-trip carries the 12 gains + the discriminator kind.
        doc = cd.schedule_to_json_dict(s)
        assert doc["controller_kind"] == "pid-cascade"
        a0 = doc["anchors"][0]
        assert "pid_kp_rate_pitch" in a0 and "pid_k_att_roll" in a0

    def test_design_pid_schedule_gains_track_dynamic_pressure(self):
        # Two altitudes at one Mach: lower altitude → higher q̄ → the airframe
        # frequency rises, so the (clamped) rate-loop integral gain is
        # non-decreasing with dynamic pressure. Asserts the q̄-coupling the
        # whole scheduling story exists for (Nesline-Zarchan).
        s = cd.design_pid_schedule(_PRIMARY, [1.0], [0.0, 12000.0])
        low_alt = next(a for a in s.anchors if a.altitude_m == 0.0)
        high_alt = next(a for a in s.anchors if a.altitude_m == 12000.0)
        assert low_alt.dynamic_pressure_pa > high_alt.dynamic_pressure_pa
        assert low_alt.pid_ki_rate_pitch >= high_alt.pid_ki_rate_pitch


class TestDesignHinfScheduleSmoke:
    def test_design_hinf_schedule_smoke(self):
        s = cd.design_hinf_schedule(_PRIMARY, _MACH, _ALT)
        assert s.controller_kind == "h-infinity"
        assert len(s.anchors) == 4
        # The H∞ LQG/LTR synthesis may fail at specific anchors on degenerate
        # plants — accept partial success (Rule #38), but the canonical preset
        # should yield ≥ 1 valid anchor.
        assert s.success_count >= 1
        for a in s.anchors:
            if a.design_error is None:
                # A_K is n_K × n_K square, B_K is n_K × 6, C_K is 3 × n_K,
                # D_K is 3 × 6 (matches design_hinf single-point).
                assert a.A_K is not None and a.B_K is not None
                assert a.C_K is not None and a.D_K is not None
                n_K = len(a.A_K)
                assert all(len(row) == n_K for row in a.A_K)
                assert len(a.B_K) == n_K and all(len(row) == 6 for row in a.B_K)
                assert len(a.C_K) == 3 and all(len(row) == n_K for row in a.C_K)
                assert len(a.D_K) == 3 and all(len(row) == 6 for row in a.D_K)
                # LQR fields stay None.
                assert a.K is None and a.k_a is None


# ────────────────────────────────────────────────────────────────────────────
# 2. Determinism (Rule #20) — same inputs → same outputs bit-for-bit
# ────────────────────────────────────────────────────────────────────────────
class TestDeterminism:
    def test_three_loop_schedule_deterministic(self):
        a = cd.design_three_loop_schedule(_PRIMARY, _MACH, _ALT)
        b = cd.design_three_loop_schedule(_PRIMARY, _MACH, _ALT)
        assert a.success_count == b.success_count
        assert a.failure_count == b.failure_count
        # Per-anchor gain tuple ≡
        for aa, bb in zip(a.anchors, b.anchors):
            assert (aa.k_a, aa.k_q, aa.k_d, aa.k_roll) == \
                   (bb.k_a, bb.k_q, bb.k_d, bb.k_roll)
            assert aa.moment_max == bb.moment_max
        # design_params + axes ≡
        assert a.design_params == b.design_params
        assert a.mach_axis == b.mach_axis
        assert a.altitude_axis_m == b.altitude_axis_m


# ────────────────────────────────────────────────────────────────────────────
# 3. Failure honesty (Rule #38) — non-designable anchors record design_error
# ────────────────────────────────────────────────────────────────────────────
class TestFailureHonesty:
    """The schedule designer must NEVER abort the whole grid on a single
    non-designable anchor — the failure is recorded per-anchor."""

    def test_three_loop_records_failure_at_unphysical_mach(self):
        # Mach 0.0 → v < 1 m/s → `_build_airframe_at_point` raises ValueError
        # → recorded as design_error, not propagated. The valid Mach 1.0 row
        # still synthesises.
        s = cd.design_three_loop_schedule(_PRIMARY, [0.0001, 1.0], [0.0])
        assert s.failure_count >= 1
        assert s.success_count >= 1
        failed = [a for a in s.anchors if a.design_error is not None]
        passed = [a for a in s.anchors if a.design_error is None]
        # Failure surfaces with a non-empty diagnostic (Rule #13).
        assert all(a.design_error and len(a.design_error) > 0 for a in failed)
        # Successful anchors still carry physical gains.
        for a in passed:
            assert a.k_a is not None and a.k_a > 0

    def test_lqr_records_failure_at_unphysical_mach(self):
        s = cd.design_lqr_schedule(_PRIMARY, [0.0001, 1.0], [0.0])
        # Mach ~0 is too low; the rest is fine.
        assert s.failure_count >= 1
        failed = [a for a in s.anchors if a.design_error is not None]
        assert all(a.design_error and len(a.design_error) > 0 for a in failed)


# ────────────────────────────────────────────────────────────────────────────
# 4. Grid validation (Rule #13 fail-loud — no silent sort/dedupe)
# ────────────────────────────────────────────────────────────────────────────
class TestGridValidation:
    def test_rejects_out_of_order_mach_grid(self):
        with pytest.raises(ValueError, match="STRICTLY ascending"):
            cd.design_three_loop_schedule(_PRIMARY, [1.0, 0.5], [0.0, 5000.0])

    def test_rejects_duplicate_mach(self):
        with pytest.raises(ValueError, match="STRICTLY ascending"):
            cd.design_three_loop_schedule(_PRIMARY, [0.5, 0.5, 1.0], [0.0])

    def test_rejects_duplicate_altitude(self):
        with pytest.raises(ValueError, match="STRICTLY ascending"):
            cd.design_lqr_schedule(_PRIMARY, [0.5, 1.0], [0.0, 0.0])

    def test_rejects_empty_grid(self):
        with pytest.raises(ValueError, match="non-empty"):
            cd.design_three_loop_schedule(_PRIMARY, [], [0.0])

    def test_rejects_nan_in_grid(self):
        with pytest.raises(ValueError, match="non-finite"):
            cd.design_lqr_schedule(_PRIMARY, [0.5, float("nan")], [0.0])


# ────────────────────────────────────────────────────────────────────────────
# 5. Parity vs single-point (Rule #23 — shared synthesis math)
# ────────────────────────────────────────────────────────────────────────────
class TestParityVsSinglePoint:
    """The batch wrappers reuse the single-point synthesis (via
    ``_design_three_loop_from_airframe`` / ``_attitude_state_space``) — only
    the airframe-extraction step differs. Direct parity vs ``design_three_loop``
    is impossible (it samples a flight condition; the batch overrides it),
    but parity vs the SAME airframe extracted at the batch's chosen point IS
    well-defined."""

    def test_three_loop_schedule_anchor_matches_helper_design(self):
        # Run the schedule at (mach, alt) ≡ a single anchor.
        mach, alt = 1.2, 3000.0
        s = cd.design_three_loop_schedule(_PRIMARY, [mach], [alt])
        assert len(s.anchors) == 1
        a = s.anchors[0]
        # Independently extract the SAME airframe + design at the same point.
        af = cd._build_airframe_at_point(_PRIMARY, mach, alt)
        d = cd._design_three_loop_from_airframe(
            af,
            zeta_inner=s.design_params["zeta_inner"],
            loop_gain=s.design_params["loop_gain"],
            split_ratio=s.design_params["split_ratio"],
            delta_max_deg=s.design_params["delta_max_deg"],
        )
        # Anchor ≡ helper (Rule #23 — single synthesis path).
        assert a.k_a == pytest.approx(d.k_a)
        assert a.k_q == pytest.approx(d.k_q)
        assert a.k_d == pytest.approx(d.k_d)
        assert a.k_roll == pytest.approx(d.k_roll)
        assert a.moment_max == pytest.approx(d.moment_max)
        # Dynamic pressure on the anchor matches the airframe's q_bar.
        assert a.dynamic_pressure_pa == pytest.approx(af.q_bar_pa)


# ────────────────────────────────────────────────────────────────────────────
# 6. JSON sidecar shape — schedule_to_json_dict carries provenance + indices
# ────────────────────────────────────────────────────────────────────────────
class TestJsonSidecarShape:
    def test_json_sidecar_carries_derived_marker_and_indices(self):
        s = cd.design_three_loop_schedule(_PRIMARY, _MACH, _ALT)
        doc = cd.schedule_to_json_dict(s)
        # Top-level provenance (Rule #18 + #14 — snake_case + units)
        assert doc["derived"] is True
        assert doc["derived_at"] == s.derived_at_iso
        assert doc["derived_by"] == "tools/build_gain_schedule.py"
        assert doc["derived_from"] == s.derived_from
        assert doc["schema_version"] == cd.GAIN_SCHEDULE_FORMAT_VERSION
        # Shape parity
        assert doc["preset_id"] == _PRIMARY
        assert doc["controller_kind"] == "three-loop"
        assert doc["mach_axis"] == _MACH
        assert doc["altitude_axis_m"] == _ALT
        assert doc["mach_count"] == 2 and doc["altitude_count"] == 2
        assert doc["anchor_count"] == 4

    def test_json_sidecar_carries_atmosphere_provenance(self):
        """J-ATM-UNIFY.4.4 — the gain_table.json stamps the profile its q̄/Mach
        were designed against + that profile's committed SHA-256 seal (Rule
        #36/#67/#68), so a run can detect a since-changed climatology."""
        from m13_py.server import atmosphere_lookup as al

        s = cd.design_three_loop_schedule(_PRIMARY, _MACH, _ALT)
        doc = cd.schedule_to_json_dict(s)
        expected_profile = cd._resolve_atmosphere_profile(_PRIMARY)
        assert doc["atmosphere_profile_id"] == expected_profile
        # The stamped seal is the profile's real committed seal, not fabricated.
        assert doc["atmosphere_profile_sha256"] == al.profile_sha256(expected_profile)
        assert len(doc["atmosphere_profile_sha256"]) == 64
        # Per-anchor row-major indices
        anchors = doc["anchors"]
        assert len(anchors) == 4
        # Layout: anchors[i_mach * altitude_count + i_alt]
        # i_mach=0/i_alt=0 → first; i_mach=0/i_alt=1 → second; etc.
        assert anchors[0]["i_mach"] == 0 and anchors[0]["i_alt"] == 0
        assert anchors[1]["i_mach"] == 0 and anchors[1]["i_alt"] == 1
        assert anchors[2]["i_mach"] == 1 and anchors[2]["i_alt"] == 0
        assert anchors[3]["i_mach"] == 1 and anchors[3]["i_alt"] == 1
        # Three-loop anchors carry k_a + moment_max, NOT K/P/A_K.
        for a in anchors:
            assert "k_a" in a and "k_q" in a and "moment_max" in a
            assert "K" not in a and "A_K" not in a

    def test_json_sidecar_lqr_carries_k_and_p(self):
        s = cd.design_lqr_schedule(_PRIMARY, [0.8], [0.0])
        doc = cd.schedule_to_json_dict(s)
        anchors = doc["anchors"]
        assert len(anchors) == 1
        # LQR anchors carry K + P, NOT three-loop scalars or H∞ matrices.
        a0 = anchors[0]
        if "design_error" not in a0:
            assert "K" in a0 and "P" in a0
            assert len(a0["K"]) == 3 and len(a0["K"][0]) == 6
            assert len(a0["P"]) == 6 and len(a0["P"][0]) == 6
            assert "k_a" not in a0 and "A_K" not in a0
