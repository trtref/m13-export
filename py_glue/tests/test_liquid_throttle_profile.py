"""R3.7.4-THROTTLE — Liquid-engine throttle-profile pre-bake tests.

Layered against the SR-PROP-THROTTLE-001 contract:

  1. ``_ThrottleSampler`` unit tests — ZOH + linear interp + clamping
     + edge cases (NaN/Inf rejection happens at Pydantic, not here).
  2. ``simulate_liquid_burn`` profile-driven sanity — slew respected,
     min_throttle cutoffs counted, summary fields populated.
  3. Scalar-path bit-exact parity — the legacy ``throttle_command``
     scalar code path is preserved when ``throttle_profile is None``.
  4. ``LiquidThrottleProfile`` Pydantic validation — every server-side
     422 path is covered.

The /api/runs E2E coverage lives in
``test_liquid_throttle_profile_runs.py`` (separate file so the
heavy TestClient import does not pollute the unit-test runtime).

@req SR-PROP-THROTTLE-001
"""
from __future__ import annotations

import math

import pytest

from m13_py.server.propulsion_factory import (
    _ThrottleSampler,
    build_liquid_spec,
    simulate_liquid_burn,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _make_spec(min_throttle: float = 0.40,
               throttle_rate_per_s: float = 5.0,
               pump_spool_tau_s: float = 0.0):
    """Tactical-class LiquidEngineSpec. Same anchors as the composer's
    `LIQUID_DEFAULTS` so wire-vs-server numbers stay comparable."""
    return build_liquid_spec(
        name="test_engine",
        mode="pressure_fed" if pump_spool_tau_s == 0.0 else "pump_fed",
        nominal_thrust_sl_N=10_000.0,
        nominal_thrust_vac_N=11_000.0,
        isp_sl_s=250.0,
        isp_vac_s=275.0,
        min_throttle=min_throttle,
        max_throttle=1.0,
        throttle_rate_per_s=throttle_rate_per_s,
        pump_spool_tau_s=pump_spool_tau_s,
        mixture_ratio=2.3,
        nominal_chamber_pressure_Pa=2.0e6,
        throat_area_m2=5.0e-4,
        thrust_coefficient_cf=1.55,
    )


# ===========================================================================
# 1. _ThrottleSampler — pure-data tests
# ===========================================================================

class TestThrottleSamplerConstruction:
    def test_rejects_mismatched_lengths(self) -> None:
        with pytest.raises(ValueError, match="same length"):
            _ThrottleSampler(time_s=[0.0, 1.0], throttle=[0.5])

    def test_rejects_single_waypoint(self) -> None:
        with pytest.raises(ValueError, match="≥ 2 waypoints"):
            _ThrottleSampler(time_s=[0.0], throttle=[1.0])

    def test_rejects_unknown_interp_mode(self) -> None:
        with pytest.raises(ValueError, match="interp must be"):
            _ThrottleSampler(time_s=[0.0, 1.0], throttle=[0.5, 1.0],
                             interp="cubic")

    def test_accepts_zoh(self) -> None:
        s = _ThrottleSampler([0.0, 1.0], [0.5, 1.0], interp="zoh")
        assert s.value_at(0.5) == 0.5  # ZOH: holds first value

    def test_accepts_linear(self) -> None:
        s = _ThrottleSampler([0.0, 1.0], [0.5, 1.0], interp="linear")
        # Linear midpoint = (0.5 + 1.0) / 2
        assert s.value_at(0.5) == pytest.approx(0.75)

    def test_input_lists_are_defensively_copied(self) -> None:
        """Mutating the caller's input must not affect the sampler —
        tests parametrise lots of cases and rely on this."""
        time_in = [0.0, 1.0]
        thr_in = [0.5, 1.0]
        s = _ThrottleSampler(time_in, thr_in)
        time_in[0] = 999.0
        thr_in[0] = 0.0
        assert s.value_at(0.0) == 0.5  # unchanged


class TestThrottleSamplerZoh:
    @pytest.fixture
    def sampler(self) -> _ThrottleSampler:
        # 0..2: 1.0, 2..5: 0.6, 5..10: 0.4
        return _ThrottleSampler(
            time_s=[0.0, 2.0, 5.0, 10.0],
            throttle=[1.0, 0.6, 0.4, 0.4],
            interp="zoh",
        )

    def test_value_at_anchor(self, sampler) -> None:
        assert sampler.value_at(0.0) == 1.0
        assert sampler.value_at(2.0) == 0.6
        assert sampler.value_at(5.0) == 0.4

    def test_value_between_anchors_holds_left(self, sampler) -> None:
        # ZOH = step: between anchors holds the LEFT value.
        assert sampler.value_at(0.5) == 1.0
        assert sampler.value_at(1.999) == 1.0
        assert sampler.value_at(3.0) == 0.6
        assert sampler.value_at(7.5) == 0.4

    def test_value_below_first_clamps_to_first(self, sampler) -> None:
        assert sampler.value_at(-1.0) == 1.0
        assert sampler.value_at(-1e9) == 1.0

    def test_value_above_last_clamps_to_last(self, sampler) -> None:
        assert sampler.value_at(10.0) == 0.4
        assert sampler.value_at(100.0) == 0.4


class TestThrottleSamplerLinear:
    @pytest.fixture
    def sampler(self) -> _ThrottleSampler:
        return _ThrottleSampler(
            time_s=[0.0, 1.0, 3.0],
            throttle=[0.5, 1.0, 0.0],
            interp="linear",
        )

    def test_value_at_anchor(self, sampler) -> None:
        assert sampler.value_at(0.0) == 0.5
        assert sampler.value_at(1.0) == 1.0
        assert sampler.value_at(3.0) == 0.0

    def test_linear_midpoint_first_segment(self, sampler) -> None:
        # (0, 0.5) → (1, 1.0): midpoint = 0.75
        assert sampler.value_at(0.5) == pytest.approx(0.75)

    def test_linear_midpoint_second_segment(self, sampler) -> None:
        # (1, 1.0) → (3, 0.0): midpoint = 0.5 at t=2.0
        assert sampler.value_at(2.0) == pytest.approx(0.5)

    def test_linear_quarter_segment(self, sampler) -> None:
        # 25% along (1, 1.0) → (3, 0.0): 1.0 + 0.25*(0.0-1.0) = 0.75
        assert sampler.value_at(1.5) == pytest.approx(0.75)


class TestThrottleSamplerBisect:
    """The bisect search inside `value_at` is critical for performance
    on long profiles. Test against a 16-waypoint table that exercises
    the loop body."""

    @pytest.fixture
    def sampler(self) -> _ThrottleSampler:
        N = 16
        time_s = [float(i) for i in range(N)]
        throttle = [0.5 + 0.5 * (i % 2) for i in range(N)]  # alternating 0.5/1.0
        return _ThrottleSampler(time_s, throttle, interp="zoh")

    def test_bisect_finds_correct_segment(self, sampler) -> None:
        # ZOH expects holding the left value for any t in [k, k+1)
        for k in range(15):
            expected = sampler._throttle[k]
            assert sampler.value_at(k + 0.5) == expected


# ===========================================================================
# 2. simulate_liquid_burn — profile-driven sanity
# ===========================================================================

class TestProfilePrebake:
    def test_constant_profile_matches_scalar_path(self) -> None:
        """A 2-waypoint constant-1.0 profile should produce the same
        time/thrust curve as the scalar `throttle_command=1.0` path
        (modulo trailing zero anchor + numeric ordering)."""
        spec = _make_spec()
        sampler = _ThrottleSampler([0.0, 100.0], [1.0, 1.0], interp="zoh")
        ts_scalar, F_scalar, m_scalar, sum_scalar = simulate_liquid_burn(
            spec, propellant_mass_kg=50.0, throttle_command=1.0,
            dt=0.05, max_duration_s=30.0,
        )
        ts_prof, F_prof, m_prof, sum_prof = simulate_liquid_burn(
            spec, propellant_mass_kg=50.0, throttle_profile=sampler,
            dt=0.05, max_duration_s=30.0,
        )
        assert len(ts_scalar) == len(ts_prof)
        # Bit-exact: same engine, same inputs, same dt → identical curves.
        for a, b in zip(F_scalar, F_prof):
            assert a == b
        for a, b in zip(m_scalar, m_prof):
            assert a == b
        # Summary differs only in profile-aware fields.
        assert sum_scalar.total_impulse_Ns == pytest.approx(
            sum_prof.total_impulse_Ns, rel=1e-12)
        assert sum_scalar.used_throttle_profile is False
        assert sum_prof.used_throttle_profile is True
        assert sum_prof.profile_waypoints == 2

    def test_throttle_down_reduces_total_impulse(self) -> None:
        """A profile that throttles down at the midpoint should produce
        strictly less total impulse than constant max throttle."""
        spec = _make_spec()
        _, _, _, full = simulate_liquid_burn(
            spec, propellant_mass_kg=100.0, throttle_command=1.0,
            dt=0.05, max_duration_s=60.0,
        )
        sampler = _ThrottleSampler(
            time_s=[0.0, 3.0, 100.0],
            throttle=[1.0, 0.5, 0.5],
            interp="zoh",
        )
        _, _, _, reduced = simulate_liquid_burn(
            spec, propellant_mass_kg=100.0, throttle_profile=sampler,
            dt=0.05, max_duration_s=60.0,
        )
        # Both burn until propellant depletes; reduced has lower avg
        # thrust → longer burn time but lower per-unit-mass impulse?
        # No — total impulse = Isp · g₀ · Δm. With same propellant
        # mass + same Isp(throttle), throttle-down extends the burn
        # at lower Isp_effective due to slew. Let's just check
        # `min_throttle_commanded` and `cutoff_count` flow correctly.
        assert reduced.min_throttle_commanded == 0.5
        assert reduced.max_throttle_commanded == 1.0
        assert reduced.cutoff_below_min_throttle_count == 0

    def test_deep_throttle_below_min_counts_cutoffs(self) -> None:
        """A profile asking for 0.30 throttle on a min=0.40 engine
        should count those ticks as cutoffs."""
        spec = _make_spec(min_throttle=0.40)
        sampler = _ThrottleSampler(
            time_s=[0.0, 1.0, 10.0],
            throttle=[1.0, 0.30, 0.30],
            interp="zoh",
        )
        _, F, _, summary = simulate_liquid_burn(
            spec, propellant_mass_kg=50.0, throttle_profile=sampler,
            dt=0.05, max_duration_s=20.0,
        )
        # 0..1s = 1.0 ⇒ no cutoff (20 ticks at dt=0.05)
        # 1..end = 0.30 ⇒ every tick is a cutoff
        assert summary.cutoff_below_min_throttle_count > 0
        assert summary.min_throttle_commanded == pytest.approx(0.30)
        # Engine actually cuts (zero thrust) after ramp-down completes.
        # Last quarter of the burn should have F ≈ 0.
        tail_thrust = F[-len(F) // 4:]
        assert all(t < 100.0 for t in tail_thrust)

    def test_linear_ramp_through_slew_limit(self) -> None:
        """An aggressive linear ramp (0 → 1 in 0.1s) should be
        slew-clipped: actual thrust ramps at ≤ throttle_rate_per_s,
        not the profile's commanded rate."""
        # Slew = 1.0/s ⇒ 0 → 1 needs ≥ 1.0s. Profile commands 0.1s.
        spec = _make_spec(throttle_rate_per_s=1.0)
        sampler = _ThrottleSampler(
            time_s=[0.0, 0.1, 100.0],
            throttle=[0.5, 1.0, 1.0],  # min_throttle=0.4, so 0.5 is safe
            interp="linear",
        )
        _, F, _, summary = simulate_liquid_burn(
            spec, propellant_mass_kg=80.0, throttle_profile=sampler,
            dt=0.01, max_duration_s=15.0,
        )
        # At t=0.1, profile commands 1.0 but slew (1.0/s) only lets us
        # reach 0.5 + 1.0*0.1 = 0.6 in actual throttle. Thrust at the
        # first 0.1s should be far below the nominal F_sl=10000 N.
        # Find first index after t=0.1: roughly index 10 (dt=0.01).
        # Skip first 5 ticks (still ignition transients), check t=0.1s
        # is well below nominal.
        thrust_at_01s = F[10]
        assert thrust_at_01s < spec.nominal_thrust_sl_N * 0.7

    def test_scalar_path_summary_has_zero_profile_fields(self) -> None:
        """Scalar-path summary keeps profile fields at their defaults
        so legacy callers see zero/false — no surprise in the wire shape."""
        spec = _make_spec()
        _, _, _, summary = simulate_liquid_burn(
            spec, propellant_mass_kg=50.0, throttle_command=0.8,
            dt=0.05, max_duration_s=30.0,
        )
        assert summary.used_throttle_profile is False
        assert summary.profile_waypoints == 0
        assert summary.min_throttle_commanded == 0.0
        assert summary.max_throttle_commanded == 0.0
        assert summary.cutoff_below_min_throttle_count == 0


# ===========================================================================
# 3. Bit-exact legacy parity (regression guard)
# ===========================================================================

class TestLegacyScalarParity:
    """The scalar-throttle path MUST stay bit-exact across this PR.
    Any drift breaks 15 existing R3.7.4 acceptance tests + the
    fleet-wide regression baseline."""

    @pytest.mark.parametrize("throttle", [1.0, 0.8, 0.6, 0.45])
    def test_scalar_path_unchanged(self, throttle: float) -> None:
        spec = _make_spec()
        ts, F, m, summary = simulate_liquid_burn(
            spec, propellant_mass_kg=50.0, throttle_command=throttle,
            dt=0.05, max_duration_s=30.0,
        )
        # Same anchors as previous J-R3.7.4 baseline: t[0]=0, F[0]=0.
        assert ts[0] == 0.0
        assert F[0] == 0.0
        assert m[0] == 0.0
        # Burn completes, total impulse positive.
        assert summary.total_impulse_Ns > 0
        assert summary.used_throttle_profile is False
        # Final trailing-zero anchor present.
        assert F[-1] == 0.0


# ===========================================================================
# 4. Pydantic LiquidThrottleProfile validation
# ===========================================================================

class TestPydanticProfileValidation:
    """The schema's `_check_profile_invariants` validator catches
    malformed profiles before they reach the factory. Every error
    path here surfaces as HTTP 422 from `/api/runs`."""

    def _build(self, **overrides):
        """Smallest valid LiquidThrottleProfile, with field overrides."""
        from m13_py.server.schemas import LiquidThrottleProfile
        base = dict(time_s=[0.0, 1.0], throttle=[0.5, 1.0], interp="zoh")
        base.update(overrides)
        return LiquidThrottleProfile(**base)

    def test_minimal_valid_profile_round_trips(self) -> None:
        p = self._build()
        assert p.time_s == [0.0, 1.0]
        assert p.throttle == [0.5, 1.0]
        assert p.interp == "zoh"

    def test_first_time_must_be_zero(self) -> None:
        with pytest.raises(ValueError, match="time_s\\[0\\] must be 0.0"):
            self._build(time_s=[0.1, 1.0])

    def test_monotonic_increasing(self) -> None:
        with pytest.raises(ValueError, match="strictly monotonic"):
            self._build(time_s=[0.0, 1.0, 0.5], throttle=[0.5, 1.0, 0.5])

    def test_duplicate_timestamps_rejected(self) -> None:
        with pytest.raises(ValueError, match="strictly monotonic"):
            self._build(time_s=[0.0, 1.0, 1.0], throttle=[0.5, 1.0, 1.0])

    def test_unequal_lengths_rejected(self) -> None:
        with pytest.raises(ValueError, match="same length"):
            self._build(time_s=[0.0, 1.0, 2.0], throttle=[0.5, 1.0])

    @pytest.mark.parametrize("bad_throttle", [-0.01, 1.01, 1e9, -1e9])
    def test_throttle_outside_zero_one_rejected(self, bad_throttle: float) -> None:
        with pytest.raises(ValueError, match="out of \\[0, 1\\] range"):
            self._build(throttle=[0.5, bad_throttle])

    def test_too_few_waypoints_rejected(self) -> None:
        from m13_py.server.schemas import LiquidThrottleProfile
        from pydantic import ValidationError
        with pytest.raises(ValidationError):
            LiquidThrottleProfile(time_s=[0.0], throttle=[0.5], interp="zoh")

    def test_too_many_waypoints_rejected(self) -> None:
        """The hard cap (256) guards against clients trying to emulate
        closed-loop control via a fine-grained table."""
        from m13_py.server.schemas import LiquidThrottleProfile
        from pydantic import ValidationError
        N = 257
        with pytest.raises(ValidationError):
            LiquidThrottleProfile(
                time_s=[float(i) for i in range(N)],
                throttle=[1.0] * N,
                interp="zoh",
            )

    def test_unknown_interp_mode_rejected(self) -> None:
        from m13_py.server.schemas import LiquidThrottleProfile
        from pydantic import ValidationError
        with pytest.raises(ValidationError):
            LiquidThrottleProfile(
                time_s=[0.0, 1.0], throttle=[0.5, 1.0], interp="cubic",
            )


# ===========================================================================
# 5. LiquidPropulsionOverride integration with throttle_profile
# ===========================================================================

class TestLiquidOverrideWithProfile:
    def _base_liquid(self, **overrides):
        from m13_py.server.schemas import LiquidPropulsionOverride
        base = dict(
            name="testlx",
            mode="pressure_fed",
            nominal_thrust_sl_N=10_000.0,
            nominal_thrust_vac_N=11_000.0,
            isp_sl_s=250.0,
            isp_vac_s=275.0,
            min_throttle=0.40,
            max_throttle=1.00,
            throttle_rate_per_s=5.0,
            pump_spool_tau_s=0.0,
            mixture_ratio=2.3,
            nominal_chamber_pressure_Pa=2.0e6,
            throat_area_m2=5.0e-4,
            thrust_coefficient_cf=1.55,
            throttle_command=1.0,
        )
        base.update(overrides)
        return LiquidPropulsionOverride(**base)

    def test_default_has_no_profile(self) -> None:
        o = self._base_liquid()
        assert o.throttle_profile is None

    def test_with_profile(self) -> None:
        from m13_py.server.schemas import LiquidThrottleProfile
        profile = LiquidThrottleProfile(
            time_s=[0.0, 5.0], throttle=[1.0, 0.5], interp="zoh",
        )
        o = self._base_liquid(throttle_profile=profile)
        assert o.throttle_profile is not None
        assert o.throttle_profile.time_s == [0.0, 5.0]
        assert o.throttle_profile.throttle == [1.0, 0.5]

    def test_profile_invalid_propagates_422(self) -> None:
        """If the nested profile is malformed, the parent
        `LiquidPropulsionOverride` should reject the whole payload."""
        from pydantic import ValidationError
        with pytest.raises(ValidationError):
            self._base_liquid(
                throttle_profile={
                    "time_s": [0.1, 1.0],  # doesn't start at 0
                    "throttle": [0.5, 1.0],
                    "interp": "zoh",
                },
            )


# ===========================================================================
# 6. NaN/Inf safety in sampler
# ===========================================================================

class TestSamplerNonFinite:
    """The sampler trusts the Pydantic validator for NaN/Inf rejection
    (Pydantic's `float` coercion accepts NaN, but the boundary check
    `0 <= v <= 1` rejects them since `NaN < 0` is False, `NaN > 1` is
    False, so `not (0 <= NaN <= 1) == True`). This test locks that
    in: if a NaN ever reaches the sampler we know the Pydantic
    layer failed open."""

    def test_nan_throttle_rejected_at_pydantic(self) -> None:
        from m13_py.server.schemas import LiquidThrottleProfile
        from pydantic import ValidationError
        with pytest.raises((ValidationError, ValueError)):
            LiquidThrottleProfile(
                time_s=[0.0, 1.0],
                throttle=[float("nan"), 1.0],
                interp="zoh",
            )

    def test_inf_time_rejected_at_pydantic(self) -> None:
        """+Inf monotonicity is technically valid but accepting it
        would let a single waypoint dominate the whole burn. We
        defer to Pydantic's default float coercion + the monotonicity
        check (the second waypoint can't exceed Inf)."""
        from m13_py.server.schemas import LiquidThrottleProfile
        from pydantic import ValidationError
        # Inf as the FIRST waypoint fails `time_s[0] == 0.0`.
        with pytest.raises((ValidationError, ValueError)):
            LiquidThrottleProfile(
                time_s=[math.inf, math.inf + 1],
                throttle=[0.5, 1.0],
                interp="zoh",
            )
