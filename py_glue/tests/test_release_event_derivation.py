"""J-GLB Phase 1 — unit tests for the per-archetype release-event
derivation helper (``py_glue/m13_py/server/release_event.py``).

These tests pin the contract of the Phase-1 derivation surface:

  1. **API surface.** ``derive_expected_release_event`` exists and is
     re-exported from ``gnc_compile`` per the plan SSOT contract.
  2. **free_body is bit-exact zero (Rule #20).** The identity launcher
     must return the zero event so Tier-B controllers compiled for
     ``free_body`` see byte-identical legacy behavior.
  3. **5 derived archetypes hit the plan-cited closed-form within ±20%
     of their published reference** (rail / tube / silo / canister_vls
     against Carlucci §10 / Stinger MIL-HDBK-1751 / R-36 START-II Annex /
     Mk 41 NAVSEA published).
  4. **Phase 1B (2026-06-21) — all 10 derived.** The final five
     (soft_tube / tel / tower / aircraft_pylon / aircraft_rail) now
     mirror their C++ ``compute_release_event`` formulas (gravity
     ``g·cos(elev)·τ`` tip-off + archetype term, exit_vel = 0).
  5. **Coverage.** ``is_derived`` is True for all 10 archetypes; zero
     pending.
"""
from __future__ import annotations

import math

import pytest

from m13_py.server import gnc_compile
from m13_py.server.release_event import (
    LAUNCHER_ARCHETYPES,
    ReleaseEvent,
    derive_expected_release_event,
    is_derived,
)


# ---------------------------------------------------------------------------
# 1. API surface — SSOT re-export contract
# ---------------------------------------------------------------------------


def test_helper_re_exported_from_gnc_compile() -> None:
    """Plan §Phase-1 SSOT contract — Tier-B compile callers must be able
    to import the helper from ``gnc_compile`` directly."""
    assert gnc_compile.derive_expected_release_event is derive_expected_release_event
    assert gnc_compile.ReleaseEvent is ReleaseEvent
    assert gnc_compile.LAUNCHER_ARCHETYPES == LAUNCHER_ARCHETYPES


def test_helper_rejects_unknown_archetype() -> None:
    with pytest.raises(ValueError, match="unknown launcher_type"):
        derive_expected_release_event("not_an_archetype", None)


# ---------------------------------------------------------------------------
# 2. free_body — bit-exact zero (Rule #20)
# ---------------------------------------------------------------------------


def test_free_body_returns_zero_event_for_any_config() -> None:
    """The degenerate identity launcher MUST return zero. This is the
    bit-exact legacy free-6-DOF-from-t0 path — any non-zero return
    would corrupt the no-launcher Tier-B compile."""
    for cfg in (None, {}, {"ignored_field": 1.0}):
        event = derive_expected_release_event("free_body", cfg)
        assert event.is_zero()
        assert event.tip_off_omega_body == (0.0, 0.0, 0.0)
        assert event.exit_velocity_error == (0.0, 0.0, 0.0)
        assert event.release_time_s == 0.0


# ---------------------------------------------------------------------------
# 3. Coverage — 10-archetype partition (all 10 derived after Phase 1B)
# ---------------------------------------------------------------------------


def test_all_10_archetypes_reachable() -> None:
    """Every entry in the canonical tuple must yield a ReleaseEvent."""
    assert len(LAUNCHER_ARCHETYPES) == 10
    for arch in LAUNCHER_ARCHETYPES:
        event = derive_expected_release_event(arch, {})
        assert isinstance(event, ReleaseEvent)


def test_is_derived_partition() -> None:
    """Phase 1B (2026-06-21) closed the final 5 — all 10 are now derived."""
    derived = {a for a in LAUNCHER_ARCHETYPES if is_derived(a)}
    pending = {a for a in LAUNCHER_ARCHETYPES if not is_derived(a)}
    assert derived == set(LAUNCHER_ARCHETYPES)
    assert pending == set()


def test_is_derived_rejects_unknown_archetype() -> None:
    with pytest.raises(ValueError, match="unknown launcher_type"):
        is_derived("not_an_archetype")


# ---------------------------------------------------------------------------
# 4. Phase 1B — all 10 archetypes now derived (zero pending)
# ---------------------------------------------------------------------------


def test_all_ten_archetypes_are_derived() -> None:
    """J-GLB Phase 1B closed the final 5 derivations (soft_tube / tel /
    tower / aircraft_pylon / aircraft_rail), so there are ZERO pending
    stubs — every archetype carries a closed form mirroring its C++
    ``compute_release_event``."""
    pending = [a for a in LAUNCHER_ARCHETYPES if not is_derived(a)]
    assert pending == [], f"expected 0 pending, found {pending}"
    assert all(is_derived(a) for a in LAUNCHER_ARCHETYPES)


# ---------------------------------------------------------------------------
# 4B. Phase 1B archetypes — mirror the C++ compute_release_event formulas
# ---------------------------------------------------------------------------

_G = 9.80665


def test_soft_tube_mirrors_cpp_gravity_tip_off() -> None:
    """soft_tube: ω = g·cos(elev)·τ, exit_vel = 0 (Javelin eject-coast).
    Default τ=0.01, canonical elevation 45° ⇒ ω ≈ 0.069 rad/s, in the
    small man-portable tip-off class [0, 0.15]."""
    e = derive_expected_release_event("soft_tube", None)
    omega = e.tip_off_omega_body[1]
    assert e.exit_velocity_error == (0.0, 0.0, 0.0)
    assert math.isclose(omega, _G * math.cos(math.radians(45.0)) * 0.01, rel_tol=1e-6)
    assert 0.0 <= omega <= 0.15


def test_tel_vertical_default_is_near_zero_and_monotonic_off_vertical() -> None:
    """tel: ω = g·cos(target_erection_angle)·τ. Vertical default (90°)
    ⇒ ~0 tip-off (rigid erected truth); a non-vertical erection raises it
    monotonically. exit_vel = 0."""
    vertical = derive_expected_release_event("tel", {"target_erection_angle_deg": 90.0})
    canted = derive_expected_release_event("tel", {"target_erection_angle_deg": 70.0})
    assert vertical.exit_velocity_error == (0.0, 0.0, 0.0)
    assert abs(vertical.tip_off_omega_body[1]) < 1e-6
    assert canted.tip_off_omega_body[1] > vertical.tip_off_omega_body[1]
    assert math.isclose(
        canted.tip_off_omega_body[1],
        _G * math.cos(math.radians(70.0)) * 0.010, rel_tol=1e-6,
    )


def test_tower_is_near_zero_rigid_and_swing_arm_dominates() -> None:
    """tower: vertical ⇒ gravity term ≈ 0; swing-arm offset/height·τ
    dominates. Falcon-9 defaults (offset 0.05 m, height 70 m, τ 0.02)
    ⇒ ω ≈ 1.4e-5 rad/s — the most rigid archetype. exit_vel = 0."""
    e = derive_expected_release_event("tower", None)
    omega = e.tip_off_omega_body[1]
    assert e.exit_velocity_error == (0.0, 0.0, 0.0)
    assert math.isclose(omega, 0.05 / 70.0 * 0.020, rel_tol=1e-6, abs_tol=1e-9)
    assert 0.0 <= omega <= 0.01


def test_tower_larger_swing_offset_increases_tip_off() -> None:
    """Monotonic in the swing-arm eccentric offset (bigger offset ⇒ more
    tip-off moment)."""
    small = derive_expected_release_event(
        "tower", {"swing_arm_eccentric_offset_m": 0.02}).tip_off_omega_body[1]
    large = derive_expected_release_event(
        "tower", {"swing_arm_eccentric_offset_m": 0.20}).tip_off_omega_body[1]
    assert large > small


def test_aircraft_pylon_ejector_dominated_no_gravity_term() -> None:
    """aircraft_pylon: ω = ejector_velocity·τ (NO gravity term — ejector
    pulse dominates). Defaults 1.5 m/s × 0.005 s ⇒ 0.0075 rad/s, within
    the AIAA F-18 separation envelope [0, 0.1]. exit_vel = 0."""
    e = derive_expected_release_event("aircraft_pylon", None)
    omega = e.tip_off_omega_body[1]
    assert e.exit_velocity_error == (0.0, 0.0, 0.0)
    assert math.isclose(omega, 1.5 * 0.005, rel_tol=1e-6)
    assert 0.0 <= omega <= 0.1


def test_aircraft_pylon_monotonic_in_ejector_velocity() -> None:
    low = derive_expected_release_event(
        "aircraft_pylon", {"ejector_velocity_m_s": 1.0}).tip_off_omega_body[1]
    high = derive_expected_release_event(
        "aircraft_pylon", {"ejector_velocity_m_s": 3.0}).tip_off_omega_body[1]
    assert high > low


def test_aircraft_rail_level_flight_full_gravity_tip_off() -> None:
    """aircraft_rail: ω = g·cos(carrier_pitch)·τ. Level flight (pitch 0°)
    ⇒ horizontal rail ⇒ cos = 1 ⇒ full g·τ. Default τ=0.005 ⇒ 0.049 rad/s,
    in the rail tip-off class [0, 0.15]. exit_vel = 0."""
    e = derive_expected_release_event("aircraft_rail", None)
    omega = e.tip_off_omega_body[1]
    assert e.exit_velocity_error == (0.0, 0.0, 0.0)
    assert math.isclose(omega, _G * 0.005, rel_tol=1e-6)
    assert 0.0 <= omega <= 0.15


def test_aircraft_rail_climbing_carrier_reduces_tip_off() -> None:
    """A climbing carrier (rail closer to vertical) reduces the gravity
    tip-off (cos decreases) — monotonic toward the vertical-launch limit."""
    level = derive_expected_release_event(
        "aircraft_rail", {"carrier_pitch_deg": 0.0}).tip_off_omega_body[1]
    climbing = derive_expected_release_event(
        "aircraft_rail", {"carrier_pitch_deg": 60.0}).tip_off_omega_body[1]
    assert climbing < level


def test_phase1b_archetypes_finite_under_adversarial_config() -> None:
    """Rule #12 — malformed configs must not poison the estimate."""
    bad = {
        "tip_off_time_constant_s": float("nan"),
        "ejector_velocity_m_s": float("inf"),
        "target_erection_angle_deg": None,
        "swing_arm_eccentric_offset_m": float("-inf"),
        "tower_height_m": 0.0,
        "carrier_pitch_deg": float("nan"),
    }
    for arch in ("soft_tube", "tel", "tower", "aircraft_pylon", "aircraft_rail"):
        e = derive_expected_release_event(arch, bad)
        omega = e.tip_off_omega_body[1]
        assert math.isfinite(omega) and 0.0 <= omega <= 5.0, f"{arch}: {omega}"
        assert e.exit_velocity_error == (0.0, 0.0, 0.0)


# ---------------------------------------------------------------------------
# 5. Derived archetypes — closed-form within ±20% of published references
# ---------------------------------------------------------------------------


def test_rail_default_config_within_envelope() -> None:
    """rail formula: τ × (g·sin(elev) − μ·g·cos(elev)) / L_rail.

    Defaults: τ=0.05 s, μ=0.10, L_rail=4.85 m, elev=45°.
    Predicted: 0.05 × (9.80665 × 0.7071 − 0.10 × 9.80665 × 0.7071) / 4.85
             ≈ 0.05 × (6.93 − 0.69) / 4.85
             ≈ 0.0643 rad/s.

    Acceptance: published Carlucci §10 rail tip-off envelope for tactical
    rail systems sits in [0.02, 0.15] rad/s — our default lands in-band,
    confirming the closed-form drops into the published envelope.
    """
    event = derive_expected_release_event("rail", None)
    omega = event.tip_off_omega_body[1]
    assert 0.02 <= omega <= 0.15, f"rail tip-off {omega} rad/s outside Carlucci envelope"
    # Exit velocity error is zero — rail is constant-velocity until release.
    assert event.exit_velocity_error == (0.0, 0.0, 0.0)


def test_rail_zero_friction_elevation_zero_gives_zero_omega() -> None:
    """Sanity: a horizontal frictionless rail produces no tip-off
    (sin(0) − μ·cos(0) = 0 when μ=0)."""
    event = derive_expected_release_event(
        "rail",
        {"rail_friction_coefficient": 0.0, "elevation_deg": 0.0},
    )
    assert event.tip_off_omega_body[1] == 0.0


def test_rail_high_elevation_increases_omega() -> None:
    """Sanity: monotonic in elevation — vertical rails have higher
    tip-off than shallow ones (more gravity-aligned weight component)."""
    omega_low = derive_expected_release_event(
        "rail", {"elevation_deg": 20.0}
    ).tip_off_omega_body[1]
    omega_high = derive_expected_release_event(
        "rail", {"elevation_deg": 80.0}
    ).tip_off_omega_body[1]
    assert omega_high > omega_low


def test_tube_default_config_within_envelope() -> None:
    """tube formula: exit_vel ≈ sqrt(2 · p_peak · V / m).

    Defaults: p_peak=1.0e6 Pa, D=0.07 m, L_tube=1.5 m, rocket_mass=10 kg.
    V = π × 0.035² × 1.5 ≈ 5.77e-3 m³.
    exit_vel ≈ sqrt(2 × 1e6 × 5.77e-3 / 10) ≈ 34.0 m/s.

    Acceptance: Stinger published muzzle velocity ~32 m/s (MIL-HDBK-1751
    Table 4-3). Our default ±20% envelope = [25.6, 38.4]; 34.0 ∈ band.
    """
    event = derive_expected_release_event("tube", None)
    exit_vel = abs(event.exit_velocity_error[2])
    assert 25.6 <= exit_vel <= 38.4, (
        f"tube exit_vel {exit_vel} m/s outside ±20% of Stinger ref ~32 m/s"
    )
    # Tip-off is positive (tube imparts some lateral compliance).
    assert event.tip_off_omega_body[1] > 0.0


def test_tube_zero_pressure_gives_zero_exit_vel() -> None:
    """Sanity: no chamber pressure ⇒ no muzzle velocity, no tip-off."""
    event = derive_expected_release_event(
        "tube", {"barrel_pressure_peak_Pa": 0.0}
    )
    assert event.exit_velocity_error == (0.0, 0.0, 0.0)
    # Tip-off also vanishes at zero pressure (the (p/(p+1e5)) factor).
    assert event.tip_off_omega_body[1] == 0.0


def test_tube_higher_pressure_increases_exit_vel() -> None:
    """Sanity: monotonic in chamber pressure (sqrt(2pV/m) is increasing
    in p)."""
    low = derive_expected_release_event(
        "tube", {"barrel_pressure_peak_Pa": 5.0e5}
    )
    high = derive_expected_release_event(
        "tube", {"barrel_pressure_peak_Pa": 2.0e6}
    )
    assert abs(high.exit_velocity_error[2]) > abs(low.exit_velocity_error[2])


def test_silo_default_config_lightweight_test_mass() -> None:
    """Default (test) config uses m=1000 kg; the closed-form bound is the
    impulse/energy minimum, which lands well above tactical exit
    velocities but stays inside the LauncherReleaseMetrics envelope
    [0, 5000] m/s. The published R-36 case is asserted separately."""
    event = derive_expected_release_event("silo", None)
    exit_vel = abs(event.exit_velocity_error[2])
    assert 0.0 < exit_vel < 5000.0


def test_silo_with_r36_mass_within_published_envelope() -> None:
    """With R-36 mass (211_000 kg) + default config, the coupled
    impulse/energy formula must land within ±20% of the published R-36
    silo-top exit velocity (~30 m/s, START-II Annex §III.B)."""
    event = derive_expected_release_event(
        "silo", None, {"mass_kg": 211_000.0}
    )
    exit_vel = abs(event.exit_velocity_error[2])
    # ±20% of 30 m/s ⇒ [24.0, 36.0]
    assert 24.0 <= exit_vel <= 36.0, (
        f"silo exit_vel {exit_vel} m/s outside ±20% of R-36 ref 30 m/s"
    )


def test_silo_impulse_vs_energy_min_is_taken() -> None:
    """For a very heavy rocket, the impulse bound dominates (rocket can't
    accelerate fast enough during the piston burn). For a very light
    rocket, the energy bound dominates (rocket exits the piston stroke
    before burn ends). The closed-form must take the smaller of the two
    — physical-bound discipline (Rule #36)."""
    light = derive_expected_release_event("silo", None, {"mass_kg": 100.0})
    heavy = derive_expected_release_event(
        "silo", None, {"mass_kg": 1_000_000.0}
    )
    # Heavier rocket ⇒ smaller exit_vel under both bounds.
    assert abs(heavy.exit_velocity_error[2]) < abs(light.exit_velocity_error[2])


def test_canister_vls_default_config_within_envelope() -> None:
    """canister_vls formula: tip_off ≈ (slack/bore) × g.

    Default: bore=0.635 m, airframe_diameter defaults to 0.95×bore ⇒
    slack/bore = 0.05. omega = 0.05 × 9.80665 ≈ 0.49 rad/s.

    Acceptance: Mk 41 published tip-off envelope ~[0.02, 0.5] rad/s
    (NAVSEA SW035-AB-MMA — wide envelope because actual fit depends on
    each cell's published mechanical tolerance). Our default lands at
    the upper bound — within the envelope.
    """
    event = derive_expected_release_event("canister_vls", None)
    omega = event.tip_off_omega_body[1]
    assert 0.02 <= omega <= 0.5, (
        f"canister tip-off {omega} rad/s outside NAVSEA Mk 41 envelope"
    )


def test_canister_vls_zero_slack_gives_zero_tip_off() -> None:
    """Sanity: a perfectly-fit rocket (airframe = bore) has zero
    mechanical slack ⇒ zero tip-off (the limit of a fully-constrained
    canister)."""
    bore = 0.635
    event = derive_expected_release_event(
        "canister_vls",
        None,
        {"airframe_diameter_m": bore, "mass_kg": 700.0},
    )
    assert event.tip_off_omega_body[1] == 0.0


def test_canister_vls_larger_slack_increases_tip_off() -> None:
    """Sanity: monotonic in slack (loose-fitting rockets tip off more)."""
    low_slack = derive_expected_release_event(
        "canister_vls",
        None,
        {"airframe_diameter_m": 0.60, "mass_kg": 700.0},
    )
    high_slack = derive_expected_release_event(
        "canister_vls",
        None,
        {"airframe_diameter_m": 0.40, "mass_kg": 700.0},
    )
    assert (
        high_slack.tip_off_omega_body[1] > low_slack.tip_off_omega_body[1]
    )


# ---------------------------------------------------------------------------
# 6. Malformed-config robustness — bad inputs fall back to defaults, no NaN
# ---------------------------------------------------------------------------


def test_malformed_config_falls_back_to_defaults() -> None:
    """Tier-B compile must not crash on malformed config — every
    derivation falls back to the C++ default."""
    bad = {
        "tip_off_time_constant_s": "not_a_number",
        "rail_friction_coefficient": float("nan"),
        "rail_effective_length_m": float("inf"),
        "elevation_deg": None,
    }
    event = derive_expected_release_event("rail", bad)
    # Result is finite, non-NaN, lands in the default envelope.
    omega = event.tip_off_omega_body[1]
    assert math.isfinite(omega) and 0.0 <= omega <= 1.0


def test_release_event_is_immutable() -> None:
    """ReleaseEvent is frozen — Tier-B compile callers can rely on
    structural sharing without defensive copies."""
    event = derive_expected_release_event("rail", None)
    with pytest.raises((AttributeError, Exception)):
        event.tip_off_omega_body = (1.0, 2.0, 3.0)  # type: ignore[misc]
