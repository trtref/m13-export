"""J-R7.11.10 Phase F.10 — Strap-on parallel booster runtime.

Atlas V / Delta IV Heavy / Falcon Heavy pattern: 2+ strap-on boosters
ignite alongside their owning core, all firing simultaneously, then burn
out and separate while that core continues. The owner normally starts at
t=0, but the same contract also holds when a serial lower stage precedes it.

Phase F.10 leverages the Phase F.7 sum-of-curves infrastructure:
when a stage has `separation_mode='parallel'`, its thrust curve is shifted
to the start time of the nearest preceding non-parallel core and SUMMED
with the existing accumulator. The merged curve shows the Atlas-class
boost-phase thrust spike (~core + N × strap-on) and the drop back
to core-only thrust after strap-on burnout.

This suite locks the propulsion and mass-event contract:

  * Strap-on summed at t=0, not concatenated past core's seam
  * Peak thrust in [0, strap_on_burn] ≥ core_thrust + strap_on_thrust
  * After strap_on_burn, thrust drops back to core-only
  * Curve stays strictly monotonic in time
  * Strap-on owns its burnout event while the core cursor stays active
  * Mass, CG, and inertia all change at the same jettison event

@req SR-DSN-MULTISTAGE-STRAPON-001
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


@pytest.fixture()
def client():
    return TestClient(create_app())


def _atlas_v_style_override() -> list[dict]:
    """Atlas-V-style: 1 core + 1 strap-on (simplified for test speed).

    * Core (stage 0): long burn, 30 kN, 60 s
    * Strap-on (stage 1): short burn, 50 kN, 8 s, separation_mode='parallel'
    """
    return [
        {
            "name": "Core",
            "mass_dry_kg": 200.0,
            "mass_propellant_kg": 400.0,
            "burn_time_s": 60.0,
            "nominal_thrust_n": 30_000.0,
            "isp_s": 280.0,
            "separation_trigger": "Burnout",
        },
        {
            "name": "Strap-on",
            "mass_dry_kg": 50.0,
            "mass_propellant_kg": 150.0,
            "burn_time_s": 8.0,
            "nominal_thrust_n": 50_000.0,
            "isp_s": 240.0,
            "separation_trigger": "Burnout",
            "separation_mode": "parallel",
        },
    ]


def _serial_then_parallel_override(*, include_strap: bool = True) -> list[dict]:
    stages = [
        {
            "name": "Lower serial booster",
            "mass_dry_kg": 80.0,
            "mass_propellant_kg": 120.0,
            "burn_time_s": 6.0,
            "nominal_thrust_n": 12_000.0,
            "isp_s": 240.0,
            "separation_trigger": "Burnout",
        },
        {
            "name": "Parallel owner core",
            "mass_dry_kg": 100.0,
            "mass_propellant_kg": 180.0,
            "burn_time_s": 20.0,
            "nominal_thrust_n": 30_000.0,
            "isp_s": 270.0,
            "separation_trigger": "Burnout",
        },
    ]
    if include_strap:
        stages.append(
            {
                "name": "Delayed-group strap-on",
                "mass_dry_kg": 25.0,
                "mass_propellant_kg": 45.0,
                "burn_time_s": 4.0,
                "nominal_thrust_n": 50_000.0,
                "isp_s": 230.0,
                "separation_trigger": "Burnout",
                "separation_mode": "parallel",
            }
        )
    stages.append(
        {
            "name": "Upper",
            "mass_dry_kg": 30.0,
            "mass_propellant_kg": 20.0,
            "burn_time_s": 3.0,
            "nominal_thrust_n": 8_000.0,
            "isp_s": 250.0,
            "separation_trigger": "Burnout",
        }
    )
    return stages


def test_endpoint_accepts_strap_on_parallel(client):
    r = client.post(
        "/api/runs",
        json={
            "preset": "single_stage_tactical",
            "stages_override": _atlas_v_style_override(),
        },
    )
    assert r.status_code == 200, r.text


@pytest.mark.parametrize(
    ("stages", "semantics", "message"),
    [
        (
            list(reversed(_atlas_v_style_override())),
            "component_stack",
            "must follow a non-parallel core",
        ),
        (
            _atlas_v_style_override(),
            "configuration_snapshots",
            "require component_stack",
        ),
    ],
)
def test_invalid_parallel_ownership_contract_is_rejected(
    client, stages, semantics, message
):
    response = client.post(
        "/api/runs",
        json={
            "preset": "single_stage_tactical",
            "stages_override": stages,
            "stage_mass_semantics": semantics,
        },
    )
    assert response.status_code == 422
    assert message in response.text


def test_parallel_child_rejects_a_delayed_or_hot_owner_clock(client):
    stages = _serial_then_parallel_override()
    stages[1]["ignition_delay_s"] = -0.5
    response = client.post(
        "/api/runs",
        json={
            "preset": "single_stage_tactical",
            "stages_override": stages,
        },
    )
    assert response.status_code == 422
    assert "owning core" in response.text
    assert "zero ignition delay" in response.text


def test_strap_on_curve_starts_at_t_zero_not_after_core_seam():
    """The strap-on's first sample lands at t≈0 (parallel), not at
    the end of the core's curve (sequential).
    """
    from m13_py.server.presets import (
        _apply_stage_overrides,
        _build_preset_from_entry,
        _build_propulsion,
    )
    from m13_py.server.rockets import _discover_catalog

    catalog = _discover_catalog()
    name = "single_stage_tactical" if "single_stage_tactical" in catalog else next(iter(catalog))
    base = _build_preset_from_entry(name, catalog[name])
    rebuilt = _apply_stage_overrides(base, _atlas_v_style_override())
    propulsion, _ = _build_propulsion(rebuilt)
    times = list(propulsion.time_data)
    # First sample at t≈0
    assert times[0] == pytest.approx(0.0, abs=1e-6)
    # Total duration ≈ core's burn duration (60s, not 60+8 sequential).
    # We allow some slack for trapezoidal curve tail-off (samples extend
    # a few seconds past nominal burn_time_s in the catalog format).
    assert times[-1] <= 70.0, (
        f"Strap-on parallel should NOT extend total duration much past "
        f"core's burn; got {times[-1]:.2f}s"
    )


def test_strap_on_peak_thrust_sums_core_plus_strapon():
    """Peak thrust during [0, strap_on_burn] ≥ 85% of (core + strap-on)."""
    from m13_py.server.presets import (
        _apply_stage_overrides,
        _build_preset_from_entry,
        _build_propulsion,
    )
    from m13_py.server.rockets import _discover_catalog

    catalog = _discover_catalog()
    name = "single_stage_tactical" if "single_stage_tactical" in catalog else next(iter(catalog))
    base = _build_preset_from_entry(name, catalog[name])
    rebuilt = _apply_stage_overrides(base, _atlas_v_style_override())
    propulsion, _ = _build_propulsion(rebuilt)
    thrusts = list(propulsion.thrust_data)
    max_thrust = max(thrusts)
    # core + strap-on = 30k + 50k = 80k N. Allow 15% tolerance for
    # ramp-up shaping at t=0.
    expected_sum = 30_000 + 50_000
    assert max_thrust >= 0.85 * expected_sum, (
        f"Strap-on parallel peak thrust must be ≥ {0.85 * expected_sum:.0f}N "
        f"(core + strap-on summed); got {max_thrust:.0f}"
    )


def test_strap_on_curve_strictly_monotonic_in_time():
    """Sum-of-curves merge must preserve the strict-monotonic invariant
    the C++ PropulsionModel ctor requires.
    """
    from m13_py.server.presets import (
        _apply_stage_overrides,
        _build_preset_from_entry,
        _build_propulsion,
    )
    from m13_py.server.rockets import _discover_catalog

    catalog = _discover_catalog()
    name = "single_stage_tactical" if "single_stage_tactical" in catalog else next(iter(catalog))
    base = _build_preset_from_entry(name, catalog[name])
    rebuilt = _apply_stage_overrides(base, _atlas_v_style_override())
    propulsion, _ = _build_propulsion(rebuilt)
    times = list(propulsion.time_data)
    for i in range(len(times) - 1):
        assert times[i + 1] > times[i], (
            f"Strap-on merge broke monotonicity at i={i}: "
            f"{times[i]} → {times[i + 1]}"
        )


def test_strap_on_post_separation_thrust_drops_to_core_only():
    """After the strap-on's burnout (t > ~8s), the merged thrust
    interpolates to approximately the core's nominal thrust (30 kN).

    The trapezoidal piecewise-linear curve has sparse anchors, so we
    use the C++ PropulsionModel's linear_interp directly to sample
    the curve at t=25s (deep in the core-only window).
    """
    from m13_py.server.presets import (
        _apply_stage_overrides,
        _build_preset_from_entry,
        _build_propulsion,
        _linear_interp,
    )
    from m13_py.server.rockets import _discover_catalog

    catalog = _discover_catalog()
    name = "single_stage_tactical" if "single_stage_tactical" in catalog else next(iter(catalog))
    base = _build_preset_from_entry(name, catalog[name])
    rebuilt = _apply_stage_overrides(base, _atlas_v_style_override())
    propulsion, _ = _build_propulsion(rebuilt)
    times = list(propulsion.time_data)
    thrusts = list(propulsion.thrust_data)
    # Sample the curve at t=25s (post-strap-on, well within core burn).
    thrust_at_25 = _linear_interp(times, thrusts, 25.0)
    # Core nominal = 30 kN. After strap-on drops, thrust ≈ 30 kN.
    # Allow some shaping headroom.
    assert thrust_at_25 < 0.6 * (30_000 + 50_000), (
        f"Post-strap-on thrust at t=25s should be ≤ core-only-ish (<48kN); "
        f"got {thrust_at_25:.0f}N"
    )
    assert thrust_at_25 > 0.5 * 30_000, (
        f"Post-strap-on thrust at t=25s should be > 0.5×core (>15kN); "
        f"got {thrust_at_25:.0f}N"
    )


def test_parallel_thrust_and_mass_clock_follow_the_owning_core_start():
    """A strap-on after a serial stage must not fire at vehicle launch."""
    from m13_py.server.presets import (
        _apply_stage_overrides,
        _build_preset_from_entry,
        _build_propulsion,
        _linear_interp,
        _mass_properties,
    )
    from m13_py.server.rockets import _discover_catalog

    catalog = _discover_catalog()
    name = (
        "single_stage_tactical"
        if "single_stage_tactical" in catalog
        else next(iter(catalog))
    )
    base = _build_preset_from_entry(name, catalog[name])
    with_strap = _apply_stage_overrides(
        base, _serial_then_parallel_override()
    )
    without_strap = _apply_stage_overrides(
        base, _serial_then_parallel_override(include_strap=False)
    )
    propulsion, _ = _build_propulsion(with_strap)
    baseline, _ = _build_propulsion(without_strap)
    times = list(propulsion.time_data)
    thrust = list(propulsion.thrust_data)
    baseline_times = list(baseline.time_data)
    baseline_thrust = list(baseline.thrust_data)

    # Before the lower serial stage separates, the later strap-on contributes
    # exactly zero thrust.
    assert _linear_interp(times, thrust, 1.0) == pytest.approx(
        _linear_interp(baseline_times, baseline_thrust, 1.0), abs=1e-9
    )
    owner_start_s = with_strap.stages[0].thrust_times_s[-1] + 1e-9
    sample_s = owner_start_s + 2.0
    assert _linear_interp(times, thrust, sample_s) > _linear_interp(
        baseline_times, baseline_thrust, sample_s
    ) + 10_000.0

    mass = _mass_properties(with_strap)
    assert mass.pending_separation_stage_index(owner_start_s - 2e-9) == -1
    assert mass.pending_separation_stage_index(owner_start_s) == 0
    assert mass.execute_separation(owner_start_s)
    assert mass.current_stage_idx == 1
    assert mass.get_stage_local_time(owner_start_s) == pytest.approx(0.0)
    strap_event_s = owner_start_s + with_strap.stages[2].thrust_times_s[-1]
    assert mass.pending_separation_stage_index(strap_event_s - 1e-6) == -1
    assert mass.pending_separation_stage_index(strap_event_s) == 2


def test_strap_on_mass_event_is_owned_by_child_and_keeps_core_active():
    """Production core→strap ordering must work without fixture reversal."""
    from m13_py.server.presets import (
        _apply_stage_overrides,
        _build_preset_from_entry,
        _mass_properties,
    )
    from m13_py.server.rockets import _discover_catalog

    catalog = _discover_catalog()
    name = (
        "single_stage_tactical"
        if "single_stage_tactical" in catalog
        else next(iter(catalog))
    )
    base = _build_preset_from_entry(name, catalog[name])
    rebuilt = _apply_stage_overrides(base, _atlas_v_style_override())
    mass = _mass_properties(rebuilt)
    strap_event_s = rebuilt.stages[1].thrust_times_s[-1]

    assert mass.current_stage_idx == 0
    assert mass.pending_separation_stage_index(strap_event_s - 1e-6) == -1
    assert mass.pending_separation_stage_index(strap_event_s) == 1

    mass_before = mass.get_mass(strap_event_s - 1e-6)
    cg_before = mass.get_cg_location(strap_event_s - 1e-6)
    inertia_before = mass.get_inertia_matrix(strap_event_s - 1e-6)
    assert mass.execute_separation(strap_event_s)
    mass_after = mass.get_mass(strap_event_s)
    cg_after = mass.get_cg_location(strap_event_s)
    inertia_after = mass.get_inertia_matrix(strap_event_s)

    assert mass.current_stage_idx == 0
    assert mass_before - mass_after == pytest.approx(50.0, abs=0.1)
    assert cg_after != pytest.approx(cg_before)
    assert inertia_after.trace() < inertia_before.trace()

    core_event_s = rebuilt.stages[0].thrust_times_s[-1]
    assert not mass.check_separation(core_event_s)
    assert not mass.execute_separation(core_event_s)
    assert mass.current_stage_idx == 0
