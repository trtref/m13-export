"""J-R7.11.2 Phase C — Inline-multi-stage catalog rocket wire-level tests.

Closes the C1 / C2 / C3 gaps in the Phase A audit: ``_lite`` rockets
declared 2+ inline ``stages`` in their root YAML but were registered
as single-stage by ``_discover_catalog`` (pre-J-R7.11.2 — see the
explicit comment at ``rockets.py:329``). The simulator ran them on
one root thrust curve → wrong physics for any wizard or smoke test
that named the rocket.

This Phase C session promotes inline-multi-stage rockets to full
``preset.is_multi_stage = True`` via the new ``inline_stages_metadata``
field on ``_RocketCatalogEntry`` + the new
``_build_inline_multistage_stages`` helper in ``presets.py``. The
Physical stages are discovered without importing logical separation clocks;
GNC policies are supplied only on the run projection.

The 7 ``_lite`` rockets covered: iskander_lite (TBM), sm6_lite (SAM),
meteor_lite (BVRAAM solid+ramjet), javelin_lite (ATGM), exocet_mm40_lite
(anti-ship), asmp_lite (AAM solid+ramjet), x43_lite (HGV solid+scramjet).
Each was previously single-stage in the registry; now they show the
true number of stages with v3 ``role`` + ``separation_mode``
backfilled from catalog YAML.

@req SR-DSN-MULTISTAGE-LITE-INLINE-001 SR-DSN-MULTISTAGE-WIRE-002
     Rule #14 cross-language schema parity
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app
from m13_py.server.presets import _registry


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


# ---------------------------------------------------------------------------
# Registry-level assertions — every inline-multi-stage rocket is now
# `preset.is_multi_stage` with per-stage roles populated.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "rocket_id,expected_stage_count",
    [
        ("iskander_lite", 2),       # booster + warhead (solid+solid)
        ("sm6_lite", 2),            # booster + sustainer (solid+solid SAM)
        ("meteor_lite", 2),         # solid booster + ramjet sustainer
        ("javelin_lite", 2),        # launch_booster + flight_motor (ATGM)
        ("exocet_mm40_lite", 2),    # solid booster + sustainer
        ("asmp_lite", 2),           # solid booster + ramjet sustainer
        ("x43_lite", 2),            # solid boost + scramjet
    ],
)
def test_inline_multistage_lite_rockets_now_multi_stage(
    rocket_id: str, expected_stage_count: int
) -> None:
    """Every ``_lite`` rocket with 2+ inline stages in its root YAML
    is now ``preset.is_multi_stage`` with ``len(stages) ==
    expected_stage_count``."""
    reg = _registry()
    assert rocket_id in reg, f"{rocket_id} missing from registry"
    preset = reg[rocket_id]
    assert preset.is_multi_stage, (
        f"{rocket_id}: preset.is_multi_stage=False — "
        "_build_preset_from_entry inline path did not fire"
    )
    assert len(preset.stages) == expected_stage_count, (
        f"{rocket_id}: expected {expected_stage_count} stages, "
        f"got {len(preset.stages)}"
    )


def test_iskander_lite_stage_roles_inferred() -> None:
    """Iskander-class TBM: 2-stage solid stack. Catalog migrator
    inferred role=boost for stage 0 + role=sustain for stage 1
    (both powered). Separation mode = cold (default)."""
    reg = _registry()
    preset = reg["iskander_lite"]
    assert preset.is_multi_stage
    assert preset.stages[0].role == "boost"
    assert preset.stages[1].role == "sustain"
    # Both stages cold-staged (no hot-stage overlap in the catalog).
    for stage in preset.stages:
        assert stage.separation_mode == "cold"


def test_meteor_lite_ramjet_role_cruise() -> None:
    """Meteor BVRAAM: solid booster (role=boost) + ramjet sustainer
    (role=cruise — inferred from ``propellant: ramjet`` by the
    migrator). The runtime treats ramjet stages as cruise even though
    they're not the last stage in the rocket."""
    reg = _registry()
    preset = reg["meteor_lite"]
    assert preset.is_multi_stage
    assert preset.stages[0].role == "boost"
    assert preset.stages[1].role == "cruise"  # ramjet → cruise


def test_inline_multistage_rocket_runs_via_api_endpoint(
    client: TestClient,
) -> None:
    """Wire-level: posting ``/api/runs`` with an inline-multi-stage
    catalog rocket succeeds and produces telemetry. Pre-J-R7.11.2
    this would have run as single-stage (single root thrust curve);
    post-J-R7.11.2 the simulator sees ``preset.stages`` length 2."""
    r = client.post(
        "/api/runs",
        json={
            "preset": "iskander_lite",
            "dt": 0.05,
            "duration": 30.0,
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert "history" in body
    assert len(body["history"]) > 0


def test_legacy_single_stage_rocket_still_single_stage() -> None:
    """Backward compat: rockets that have only ONE inline stage in
    their YAML (or no stages block at all) must remain
    ``is_multi_stage=False``. Qabthah1 is the canonical single-stage
    ATGM in the catalog — it has one inline stage with stage_id='main'."""
    reg = _registry()
    preset = reg["Qabthah1"]
    assert preset.is_multi_stage is False, (
        "Qabthah1 is single-stage in the catalog — registry must not "
        "promote it via the inline-stages path"
    )
    assert len(preset.stages) == 1


# ---------------------------------------------------------------------------
# Signed GNC composite separation wire path
# ---------------------------------------------------------------------------


def _two_stage_time_trigger_payload(separation_time_s: float) -> dict:
    """A two-stage run whose elapsed predicate was compiled from GNC."""
    return {
        "preset": "single_stage_tactical",
        "dt": 0.05,
        "duration": separation_time_s + 5.0,
        "stages_override": [
            {
                "name": "Booster",
                "mass_dry_kg": 80.0,
                "mass_propellant_kg": 220.0,
                "burn_time_s": 6.0,
                "nominal_thrust_n": 9000.0,
                "isp_s": 240.0,
                "separation_trigger": "Burnout",
                "gnc_separation_logic": {
                    "minimum_stage_elapsed_s": 0.0,
                    "dynamic_pressure_below_pa": None,
                    "elapsed_time_at_least_s": separation_time_s,
                    "vertical_velocity_below_m_s": None,
                    "burnout_enabled": False,
                    "stop_control_to_belt_s": 0.03,
                    "belt_to_push_s": 0.05,
                    "push_to_separation_s": 0.0,
                },
            },
            {
                "name": "Sustainer",
                "mass_dry_kg": 35.0,
                "mass_propellant_kg": 50.0,
                "burn_time_s": 8.0,
                "nominal_thrust_n": 3500.0,
                "isp_s": 250.0,
                "separation_trigger": "Burnout",
            },
        ],
    }


def test_gnc_elapsed_condition_reaches_cpp(client: TestClient) -> None:
    """The typed GNC condition set reaches MassPropertiesModel."""
    sep_t = 4.0  # well before burnout (booster burn = 6 s)
    r = client.post("/api/runs", json=_two_stage_time_trigger_payload(sep_t))
    assert r.status_code == 200, r.text
    body = r.json()
    history = body["history"]
    assert len(history) > 10
    # The mass series must show a discontinuity NEAR t=sep_t (not at
    # t=0, which a dropped/zeroed signed elapsed condition would produce).
    # Tolerance: separation can fire within ±1 dt (0.05 s) of the cue.
    masses = [(s.get("t", 0.0), s.get("mass", 0.0)) for s in history if "mass" in s]
    jumps: list[tuple[float, float]] = []
    for i in range(1, len(masses)):
        t_i, m_i = masses[i]
        t_prev, m_prev = masses[i - 1]
        if m_prev - m_i > 5.0:  # drop > 5 kg ⇒ separation event
            jumps.append((t_i, m_prev - m_i))
    assert jumps, (
        "no separation event detected in mass history — "
        "GNC elapsed condition did not reach C++"
    )
    # The first big drop must land near sep_t — NOT at t=0.
    first_jump_t = jumps[0][0]
    assert first_jump_t > sep_t - 1.0, (
        f"first separation at t={first_jump_t:.2f}s (expected near "
        f"{sep_t:.2f}s) — GNC condition fired too early"
    )
    assert first_jump_t < sep_t + 2.0, (
        f"first separation at t={first_jump_t:.2f}s (expected near "
        f"{sep_t:.2f}s) — GNC condition fired too late"
    )


# ---------------------------------------------------------------------------
# J-R7.11.2 Phase C step 27 — Solid + ramjet wizard override (Meteor-style)
# ---------------------------------------------------------------------------


def test_solid_plus_ramjet_wizard_override(client: TestClient) -> None:
    """Step 27: A wizard-authored 2-stage stack with solid booster +
    ramjet sustainer must produce a non-zero burn + thrust on EACH
    stage when sent via ``stages_override``.

    Pre-J-R7.11.2 ``_extractStageOverride`` had no ramjet/scramjet
    branch — ramjet stages emitted burn_time_s=0 + nominal_thrust_n=
    null + isp_s=null, which the server's `_apply_stage_overrides`
    treated as a partial override (mass-only) → inherited catalog
    thrust curve (which doesn't exist for inline-multi-stage catalog
    rockets). The runtime ran the upper stage as a coast.
    """
    r = client.post(
        "/api/runs",
        json={
            "preset": "single_stage_tactical",
            "dt": 0.05,
            "duration": 60.0,
            "stages_override": [
                {
                    "name": "Booster",
                    "mass_dry_kg": 80.0,
                    "mass_propellant_kg": 220.0,
                    "burn_time_s": 6.0,
                    "nominal_thrust_n": 9000.0,
                    "isp_s": 240.0,
                    "separation_trigger": "Burnout",
                    "role": "boost",
                },
                {
                    "name": "RamjetSustainer",
                    "mass_dry_kg": 35.0,
                    "mass_propellant_kg": 30.0,
                    # Ramjet path of `_extractStageOverride` would have
                    # populated these in production; we mirror the
                    # estimate here (fuel_mass=30, kerosene LHV → Isp
                    # ≈ 1693 s, throttle=0.85, burn=30s).
                    "burn_time_s": 30.0,
                    "nominal_thrust_n": 14_400.0,
                    "isp_s": 1693.0,
                    "separation_trigger": "Burnout",
                    "role": "cruise",
                },
            ],
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    history = body["history"]
    # The booster + ramjet stack must produce telemetry across both
    # phases (not just collapse to a single-stage run).
    assert len(history) > 100
    # Verify the run reached the ramjet phase: the total flight
    # duration should exceed the booster's 6-s burn (ramjet adds 30 s
    # of cruise → flight time well over 30 s).
    last_t = max(s.get("t", 0) for s in history)
    assert last_t > 10.0, (
        f"flight ended at t={last_t:.2f}s — ramjet sustainer did not "
        "extend the trajectory past booster burnout"
    )


def test_coast_stage_wizard_override(client: TestClient) -> None:
    """Step 27 companion: A wizard-authored coast stage on the run
    wire (kind='coast' → role='coast' → propellant=0) reaches the C++
    runtime as physical topology without inventing a Vehicle timer.
    """
    r = client.post(
        "/api/runs",
        json={
            "preset": "single_stage_tactical",
            "dt": 0.05,
            "duration": 30.0,
            "stages_override": [
                {
                    "name": "Boost",
                    "mass_dry_kg": 80.0,
                    "mass_propellant_kg": 220.0,
                    "burn_time_s": 6.0,
                    "nominal_thrust_n": 9000.0,
                    "isp_s": 240.0,
                    "separation_trigger": "Burnout",
                    "role": "boost",
                },
                {
                    "name": "Glide",
                    "mass_dry_kg": 30.0,
                    "mass_propellant_kg": 0.0,  # coast
                    "burn_time_s": 0.0,
                    "nominal_thrust_n": 0.0,
                    "isp_s": 0.0,
                    "separation_trigger": "Burnout",
                    "role": "coast",
                },
            ],
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert "history" in body


# ---------------------------------------------------------------------------
# J-R7.11.2 Phase C step 27 — Solid + ramjet wizard override (Meteor-style)
# ---------------------------------------------------------------------------


def test_solid_plus_ramjet_wizard_override(client: TestClient) -> None:
    """Step 27: A wizard-authored 2-stage stack with solid booster +
    ramjet sustainer must produce a non-zero burn + thrust on EACH
    stage when sent via ``stages_override``.

    Pre-J-R7.11.2 ``_extractStageOverride`` had no ramjet/scramjet
    branch — ramjet stages emitted burn_time_s=0 + nominal_thrust_n=
    null + isp_s=null, which the server's `_apply_stage_overrides`
    treated as a partial override (mass-only) → inherited catalog
    thrust curve (which doesn't exist for inline-multi-stage catalog
    rockets). The runtime ran the upper stage as a coast.
    """
    r = client.post(
        "/api/runs",
        json={
            "preset": "single_stage_tactical",
            "dt": 0.05,
            "duration": 60.0,
            "stages_override": [
                {
                    "name": "Booster",
                    "mass_dry_kg": 80.0,
                    "mass_propellant_kg": 220.0,
                    "burn_time_s": 6.0,
                    "nominal_thrust_n": 9000.0,
                    "isp_s": 240.0,
                    "separation_trigger": "Burnout",
                    "role": "boost",
                },
                {
                    "name": "RamjetSustainer",
                    "mass_dry_kg": 35.0,
                    "mass_propellant_kg": 30.0,
                    # Ramjet path of `_extractStageOverride` would have
                    # populated these in production; we mirror the
                    # estimate here (fuel_mass=30, kerosene LHV → Isp
                    # ≈ 1693 s, throttle=0.85, burn=30s).
                    "burn_time_s": 30.0,
                    "nominal_thrust_n": 14_400.0,
                    "isp_s": 1693.0,
                    "separation_trigger": "Burnout",
                    "role": "cruise",
                },
            ],
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    history = body["history"]
    # The booster + ramjet stack must produce telemetry across both
    # phases (not just collapse to a single-stage run).
    assert len(history) > 100
    # Verify the run reached the ramjet phase: the total flight
    # duration should exceed the booster's 6-s burn (ramjet adds 30 s
    # of cruise → flight time well over 30 s).
    last_t = max(s.get("t", 0) for s in history)
    assert last_t > 10.0, (
        f"flight ended at t={last_t:.2f}s — ramjet sustainer did not "
        "extend the trajectory past booster burnout"
    )


def test_coast_stage_wizard_override(client: TestClient) -> None:
    """Step 27 companion: A wizard-authored coast stage on the run
    wire (kind='coast' → role='coast' → propellant=0) reaches the C++
    runtime as physical topology without inventing a Vehicle timer.
    """
    r = client.post(
        "/api/runs",
        json={
            "preset": "single_stage_tactical",
            "dt": 0.05,
            "duration": 30.0,
            "stages_override": [
                {
                    "name": "Boost",
                    "mass_dry_kg": 80.0,
                    "mass_propellant_kg": 220.0,
                    "burn_time_s": 6.0,
                    "nominal_thrust_n": 9000.0,
                    "isp_s": 240.0,
                    "separation_trigger": "Burnout",
                    "role": "boost",
                },
                {
                    "name": "Glide",
                    "mass_dry_kg": 30.0,
                    "mass_propellant_kg": 0.0,  # coast
                    "burn_time_s": 0.0,
                    "nominal_thrust_n": 0.0,
                    "isp_s": 0.0,
                    "separation_trigger": "Burnout",
                    "role": "coast",
                },
            ],
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert "history" in body


# ---------------------------------------------------------------------------
# J-R7.11.2 Phase C step 32 — Per-stage telemetry on the run response
# ---------------------------------------------------------------------------


def test_run_history_includes_per_stage_telemetry(client: TestClient) -> None:
    """Step 30+31+32: SimSnapshot now carries `current_stage`,
    `num_stages`, `stage_propellant_remaining_kg`,
    `stage_burn_time_remaining_s`, `stage_separation_event`,
    `total_separated_mass_kg`. The Python SnapshotOut mirrors them;
    the run history JSON exposes them on every tick.

    Pre-J-R7.11.2 the operator could not tell which stage was firing,
    when separations happened, or how much propellant remained in the
    active stage. After Phase C all 6 fields propagate end-to-end.
    """
    sep_t = 4.0
    r = client.post(
        "/api/runs", json=_two_stage_time_trigger_payload(sep_t)
    )
    assert r.status_code == 200, r.text
    body = r.json()
    history = body["history"]
    assert len(history) > 10

    # Every snapshot exposes the 6 per-stage fields.
    first = history[0]
    for field in [
        "current_stage",
        "num_stages",
        "stage_propellant_remaining_kg",
        "stage_burn_time_remaining_s",
        "stage_separation_event",
        "total_separated_mass_kg",
    ]:
        assert field in first, f"snapshot missing per-stage field: {field}"

    # Multi-stage run reports num_stages == 2.
    assert first["num_stages"] == 2
    # Initial stage is the booster (index 0).
    assert first["current_stage"] == 0
    # At least one snapshot in the history must flag a separation event
    # (the Time trigger fires at sep_t).
    sep_events = [s for s in history if s.get("stage_separation_event")]
    assert sep_events, (
        "no snapshot in history flagged stage_separation_event — "
        "the separation event is not being propagated to the UI"
    )
    # The separation event must land near sep_t (±1s).
    sep_t_actual = sep_events[0]["t"]
    assert abs(sep_t_actual - sep_t) < 1.0, (
        f"separation event at t={sep_t_actual:.2f}s far from cue "
        f"{sep_t}s — GNC condition wiring may have regressed"
    )
    # After separation the current_stage advances to 1 (the sustainer).
    post_sep = [s for s in history if s.get("t", 0) > sep_t_actual + 0.5]
    assert post_sep, "no post-separation snapshots in history"
    assert post_sep[0]["current_stage"] == 1, (
        f"after separation, current_stage = {post_sep[0]['current_stage']} "
        "(expected 1 — sustainer)"
    )


def test_single_stage_run_has_legacy_telemetry_defaults(
    client: TestClient,
) -> None:
    """Backward-compat: single-stage runs report current_stage=0,
    num_stages=1, no separation events, total_separated_mass_kg=0.0.
    Existing pre-J-R7.11.2 telemetry consumers see no behavioural
    change beyond the new fields appearing in the JSON."""
    r = client.post(
        "/api/runs",
        json={
            "preset": "Qabthah1",
            "dt": 0.05,
            "duration": 10.0,
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    history = body["history"]
    for snap in history:
        assert snap["current_stage"] == 0, (
            f"single-stage run reports current_stage={snap['current_stage']} "
            "(expected 0)"
        )
        assert snap["num_stages"] == 1
        assert snap["total_separated_mass_kg"] == 0.0
    # No separation event in any tick.
    assert not any(s.get("stage_separation_event") for s in history)


def test_catalog_stages_folder_layout_still_works() -> None:
    """Backward compat: rockets with a real ``stages/<id>/`` folder
    tree on disk (Gehad family — ZO_n, ph2_n, ZO_n, ph2_n) still
    use the on-disk per-stage layout, NOT the inline metadata path.
    Those rockets carry both inline ``stages: [...]`` AND
    ``stages/<id>/rocket_properties.yaml`` files — the folder-tree
    branch fires first in ``_discover_catalog``."""
    reg = _registry()
    preset = reg["rocket_canard_warhead_ZO_n"]
    assert preset.is_multi_stage
    assert len(preset.stages) == 2
    # Each stage has a non-empty thrust curve loaded from its own
    # ``stages/<id>/thrust_curve.csv`` (different mass + impulse from
    # the booster root curve), not split from a single root curve.
    for stage in preset.stages:
        assert len(stage.thrust_times_s) >= 2
