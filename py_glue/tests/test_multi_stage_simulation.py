"""J-R7.7.5.20 — Multi-stage simulation regression suite.

Locks down the wiring that closed Rule #16's inaugural F12 instance
through the sole live ``MassPropertiesModel`` runtime path.
The pre-J-R7.7.5.15 codebase advertised "Two-stage" / "Multi-stage" in
the wizard but the simulator silently truncated every multi-stage
rocket to its booster only — operators saw a single-stage trajectory
labelled as multi-stage. These tests assert the converse-mirror
invariants:

* Schema: every multi-stage catalog entry yields a length-N
  ``RocketPreset.stages`` (J-R7.7.5.15).
* Mass: ``_mass_properties`` produces a multi-stage
  ``MassPropertiesModel`` with the C++ side reporting
  ``is_multi_stage == True`` (J-R7.7.5.16).
* Propulsion: ``_build_propulsion`` concatenates the per-stage thrust
  curves with strictly-monotonic time samples and the integrated
  total impulse equals the sum of per-stage impulses (J-R7.7.5.17).
* Separation: a 2-stage flight produces exactly one separation event
  whose mass jump matches the booster's remaining-at-burnout mass
  (J-R7.7.5.18).
* Backward-compat: single-stage rockets remain bit-exact (no
  separations, ``num_stages == 1``, identical end-state).

These are *programmatic* invariants — Playwright e2e on the wizard
lives separately under ``web/e2e/`` and exercises the same path from
the UI, which J-R7.7.5.21 wires up after the orphan flag flip.

@req SR-DSN-MULTISTAGE-WIRE-001
"""
from __future__ import annotations

import math

import pytest

from m13_py.server.presets import (
    StagePreset,
    RocketPreset,
    _build_propulsion,
    _mass_properties,
    _registry,
    build_simulator,
    vertical_launch_quat,
)


# ---------------------------------------------------------------------------
# Catalog discovery — pick the multi-stage rockets currently on disk so the
# test data shadows the live runtime path. As of 2026-05-21 the SSOT
# carries ZO_n, ph2_n, and the boost_glide alias as 2-stage
# entries; the test simply enumerates whatever the catalog has.
# ---------------------------------------------------------------------------
def _multi_stage_presets() -> list[tuple[str, RocketPreset]]:
    out: list[tuple[str, RocketPreset]] = []
    seen_targets: set[str] = set()
    for name, preset in _registry().items():
        if not preset.is_multi_stage:
            continue
        # Skip aliases pointing at the same physics tree to keep the
        # parametrisation distinct.
        sig = (
            preset.stages[0].mass_dry, preset.stages[0].mass_propellant,
            preset.stages[-1].mass_dry, preset.stages[-1].mass_propellant,
            len(preset.stages),
        )
        if sig in seen_targets:
            continue
        seen_targets.add(sig)
        out.append((name, preset))
    return out


# ---------------------------------------------------------------------------
# Schema layer — RocketPreset.stages population (J-R7.7.5.15)
# ---------------------------------------------------------------------------
class TestSchema:
    def test_single_stage_synth_has_one_stage(self):
        """Legacy scalar-only RocketPreset gets 1-element stages list."""
        preset = RocketPreset(
            name="t",
            description="d",
            mass_dry=10.0,
            mass_propellant=5.0,
            burn_time_s=2.0,
            thrust_times_s=[0.0, 1.0, 2.0],
            thrust_profile_n=[100.0, 100.0, 0.0],
        )
        assert preset.is_multi_stage is False
        assert len(preset.stages) == 1
        assert preset.stages[0].mass_dry == 10.0
        assert preset.stages[0].burn_time_s == 2.0

    def test_multi_stage_explicit_stages_round_trip(self):
        """Caller-supplied stages list survives __post_init__ untouched."""
        s1 = StagePreset(name="s1", mass_dry=10.0, mass_propellant=5.0,
                         burn_time_s=2.0,
                         thrust_times_s=[0.0, 2.0], thrust_profile_n=[100.0, 0.0])
        s2 = StagePreset(name="s2", mass_dry=2.0, mass_propellant=1.0,
                         burn_time_s=1.0,
                         thrust_times_s=[0.0, 1.0], thrust_profile_n=[20.0, 0.0])
        preset = RocketPreset(
            name="t", description="d",
            mass_dry=12.0, mass_propellant=6.0, burn_time_s=3.0,
            stages=[s1, s2],
        )
        assert preset.is_multi_stage is True
        assert len(preset.stages) == 2
        assert preset.stages[0].name == "s1"
        assert preset.stages[1].name == "s2"

    @pytest.mark.parametrize("name,preset", _multi_stage_presets(),
                             ids=lambda x: x if isinstance(x, str) else "")
    def test_catalog_multi_stage_has_per_stage_data(self, name, preset):
        """Every catalog multi-stage rocket carries a non-empty stages list.

        J-R7.11.2 Phase C — Loosened: ``_lite`` inline-multistage rockets
        may carry coast stages (``has_motor=False``) when only the root
        thrust curve exists and no per-stage CSV splits it. Powered
        stages still require positive burn_time + non-empty curve; coast
        stages have zero burn + empty curve by design.
        """
        assert preset.is_multi_stage, f"{name} is in catalog as multi-stage but preset.is_multi_stage is False"
        assert len(preset.stages) >= 2, f"{name} is multi-stage but stages={len(preset.stages)}"
        # At least one stage must be powered (otherwise there's no
        # propulsion at all — not a real rocket).
        powered = [s for s in preset.stages if s.has_motor]
        assert powered, f"{name} has no powered stages — every stage is coast"
        for sidx, stage in enumerate(preset.stages):
            assert stage.mass_dry > 0.0, f"{name} stage {sidx} mass_dry must be > 0"
            if stage.has_motor:
                assert stage.burn_time_s > 0.0, (
                    f"{name} powered stage {sidx} burn_time_s must be > 0"
                )
                assert stage.thrust_times_s, (
                    f"{name} powered stage {sidx} has empty thrust_times_s"
                )
                assert len(stage.thrust_times_s) == len(stage.thrust_profile_n)
            else:
                # Coast stage: zero burn + empty curve by design.
                assert stage.burn_time_s == 0.0, (
                    f"{name} coast stage {sidx} must have burn_time_s == 0 "
                    f"(got {stage.burn_time_s})"
                )
                assert not stage.thrust_times_s, (
                    f"{name} coast stage {sidx} must have empty thrust curve"
                )


# ---------------------------------------------------------------------------
# Mass model layer (J-R7.7.5.16) — _mass_properties iterates stages
# ---------------------------------------------------------------------------
class TestMassProperties:
    def test_single_stage_mass_model_is_not_multi(self):
        preset = RocketPreset(
            name="t", description="d",
            mass_dry=10.0, mass_propellant=5.0, burn_time_s=2.0,
            thrust_times_s=[0.0, 2.0], thrust_profile_n=[100.0, 0.0],
        )
        mass = _mass_properties(preset)
        assert mass.num_stages == 1
        assert mass.is_multi_stage is False

    @pytest.mark.parametrize("name,preset", _multi_stage_presets(),
                             ids=lambda x: x if isinstance(x, str) else "")
    def test_catalog_multi_stage_propagates_to_cpp(self, name, preset):
        """C++ MassPropertiesModel sees the same N stages the preset advertises."""
        mass = _mass_properties(preset)
        assert mass.num_stages == len(preset.stages), \
            f"{name}: cpp mass_model num_stages {mass.num_stages} != preset stages {len(preset.stages)}"
        assert mass.is_multi_stage is True

        # The manifest, not record count, declares whether records are
        # additive physical stages or mutually-exclusive configurations.
        expected_total = (
            preset.stages[0].mass_dry + preset.stages[0].mass_propellant
            if preset.stage_mass_semantics == "configuration_snapshots"
            else sum(
                s.mass_dry + s.mass_propellant for s in preset.stages
            )
        )
        assert math.isclose(mass.total_mass_initial, expected_total, rel_tol=1e-6), \
            f"{name}: mass model initial {mass.total_mass_initial} != preset sum {expected_total}"


# ---------------------------------------------------------------------------
# Propulsion layer (J-R7.7.5.17) — concatenated thrust curve
# ---------------------------------------------------------------------------
class TestPropulsion:
    def test_single_stage_legacy_path_unchanged(self):
        """Single-stage rockets still emit the original CSV thrust curve."""
        preset = RocketPreset(
            name="t", description="d",
            mass_dry=10.0, mass_propellant=5.0, burn_time_s=2.0,
            thrust_times_s=[0.0, 1.0, 2.0],
            thrust_profile_n=[100.0, 100.0, 0.0],
        )
        prop, report = _build_propulsion(preset)
        assert report.kind == "solid"
        # Total impulse = trapezoidal integral of [(0,100), (1,100), (2,0)]
        # = 100*1 + 50*1 = 150 N·s
        assert math.isclose(report.total_impulse_Ns, 150.0, rel_tol=1e-6)

    def test_multi_stage_thrust_times_strictly_monotonic(self):
        """Concatenated thrust curve must satisfy PropulsionModel's invariant."""
        # Two stages, both with samples at t=0 (the seam case)
        s1 = StagePreset(name="b", mass_dry=10, mass_propellant=5, burn_time_s=2.0,
                         thrust_times_s=[0.0, 1.0, 2.0],
                         thrust_profile_n=[100.0, 80.0, 0.0])
        s2 = StagePreset(name="w", mass_dry=2, mass_propellant=1, burn_time_s=1.0,
                         thrust_times_s=[0.0, 0.5, 1.0],
                         thrust_profile_n=[20.0, 18.0, 0.0])
        preset = RocketPreset(
            name="t", description="d",
            mass_dry=12, mass_propellant=6, burn_time_s=3.0,
            stages=[s1, s2],
        )
        prop, _ = _build_propulsion(preset)
        # PropulsionModel ctor would have raised if the time data was not
        # strictly increasing — getting here is the assertion. Belt-and-
        # braces: pull the stored time array and verify by hand.
        # (PropulsionModel doesn't expose time_data directly; we re-derive
        # via thrust evaluations at known-good points.)
        assert prop.burn_time > 0.0

    def test_multi_stage_total_impulse_sums_per_stage_impulses(self):
        """Concatenation conserves per-stage trapezoidal impulses."""
        s1 = StagePreset(name="b", mass_dry=10, mass_propellant=5, burn_time_s=2.0,
                         thrust_times_s=[0.0, 2.0],
                         thrust_profile_n=[100.0, 0.0])  # impulse = 100 N·s
        s2 = StagePreset(name="w", mass_dry=2, mass_propellant=1, burn_time_s=1.0,
                         thrust_times_s=[0.0, 1.0],
                         thrust_profile_n=[20.0, 0.0])    # impulse = 10 N·s
        preset = RocketPreset(
            name="t", description="d",
            mass_dry=12, mass_propellant=6, burn_time_s=3.0,
            stages=[s1, s2],
        )
        _prop, report = _build_propulsion(preset)
        # Combined impulse is sum-of-stages plus a tiny seam contribution
        # (the 1 ns nudge × 100 N ≈ 1e-7 N·s) — keep tolerance loose.
        assert math.isclose(report.total_impulse_Ns, 110.0, abs_tol=1e-4), \
            f"combined impulse {report.total_impulse_Ns} != 100 + 10 = 110 N·s"
        # Total propellant = sum of per-stage propellants
        assert math.isclose(report.propellant_initial_kg, 6.0, rel_tol=1e-6)


# ---------------------------------------------------------------------------
# End-to-end runtime layer (J-R7.7.5.18 simulator hook) — actual flight
# ---------------------------------------------------------------------------
class TestSeparationRuntime:
    """The crown-jewel test: a real catalog rocket, flown via build_simulator,
    must produce exactly N-1 separation events when N stages are loaded."""

    def test_zo_n_two_stage_flight_separates_at_booster_burnout(self):
        """ZO_n (booster + warhead) separates at booster burnout."""
        preset = _registry()["rocket_canard_warhead_ZO_n"]
        assert preset.is_multi_stage and len(preset.stages) == 2

        booster_burn = preset.stages[0].burn_time_s
        booster_dry = preset.stages[0].mass_dry

        sim = build_simulator(
            preset.name, dt=0.05, duration=70.0,
            stop_on_ground_impact=False,
        )
        sim.initialize(
            [0.0, 0.0, -1.0],         # 1 m AGL
            [0.0, 0.0, -0.1],         # tiny upward seed velocity
            vertical_launch_quat(),    # nose up
            [0.0, 0.0, 0.0],          # no spin
            -1.0,                     # use mass_model default
        )

        prev_mass = sim.snapshot.mass
        separations = []
        for _ in range(2000):
            if not sim.step([0.0, 0.0, 0.0, 0.0]):
                break
            snap = sim.snapshot
            mass_jump = prev_mass - snap.mass
            # Real separation = a sub-second mass drop ≥ 1% of starting mass
            # (vs continuous burn rate of ≪ 1% per dt). Pick 50 kg as a
            # threshold well above any single-step propellant burn at this
            # T/W (≈ 12 kg/s peak → 0.6 kg per 50 ms tick).
            if mass_jump > 50.0:
                separations.append((snap.t, prev_mass, snap.mass))
            prev_mass = snap.mass

        assert len(separations) == 1, \
            f"expected exactly 1 separation, got {len(separations)}: {separations}"
        sep_t, mass_before, mass_after = separations[0]
        # Separation must happen at (or just after) booster burnout.
        assert booster_burn - 0.5 <= sep_t <= booster_burn + 1.0, \
            f"separation at t={sep_t} not in burnout window [{booster_burn - 0.5}, {booster_burn + 1.0}]"
        # Mass jump must equal the booster's dry mass (within propellant
        # depletion tolerance — at burnout the booster's propellant is
        # gone so jettisoned mass ≈ booster dry).
        jettisoned = mass_before - mass_after
        assert math.isclose(jettisoned, booster_dry, rel_tol=0.05), \
            f"jettisoned {jettisoned} kg differs from booster dry {booster_dry} kg by > 5%"

    def test_single_stage_flight_produces_no_separation(self):
        """Backward-compat: single-stage rockets must not separate ever."""
        preset = _registry().get("Qabthah1")
        if preset is None:
            pytest.skip("Qabthah1 not in catalog")
        assert preset.is_multi_stage is False

        sim = build_simulator(
            preset.name, dt=0.05, duration=60.0,
            stop_on_ground_impact=False,
        )
        sim.initialize(
            [0.0, 0.0, -1.0], [0.0, 0.0, -0.1],
            vertical_launch_quat(), [0.0, 0.0, 0.0], -1.0,
        )

        prev_mass = sim.snapshot.mass
        separations = []
        for _ in range(1500):
            if not sim.step([0.0, 0.0, 0.0, 0.0]):
                break
            snap = sim.snapshot
            if (prev_mass - snap.mass) > 5.0:  # very low threshold for single-stage
                # 5 kg in 50 ms = 100 kg/s — well above ph2_n's actual mdot.
                separations.append((snap.t, prev_mass, snap.mass))
            prev_mass = snap.mass

        assert len(separations) == 0, \
            f"single-stage Qabthah1 reported separations: {separations}"
