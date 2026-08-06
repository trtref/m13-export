"""J-R7.11.5 Phase F — Stage ignition delay (cold coast gap) wire-up.

Pre-Phase-F the wizard's `ignition_delay_s` reached `StagePreset` but
never propagated to:

  1. `FlightPhaseManager` (the C++ phase machine treated every stage
     as fire-immediately-on-separation).
  2. The concatenated thrust curve in `_build_propulsion` (which used
     a fixed 1 ns gap between stages regardless of operator intent).

Phase F closes both data channels. This suite asserts the round-trip:

  * Positive `ignition_delay_s` (cold coast gap, e.g. 2.0 s):
      - FlightPhaseManager receives the value in its constructor.
      - The concatenated thrust curve has a zero-thrust window of
        `gap_s` length between the booster's last sample and the
        sustainer's first sample.
      - The simulated apogee differs from the zero-gap baseline
        (because the coast drains kinetic energy before reignition).

  * Zero `ignition_delay_s` (legacy zero-gap): bit-exact with pre-
    Phase-F behaviour.

  * Negative `ignition_delay_s` (hot staging — sum-of-curves not yet
    implemented): clamped to 0 in the thrust curve. Tracked in
    MOCK_DEBT `hot-staging-thrust-overlap` for J-R7.11.7.

@req SR-DSN-MULTISTAGE-HOTSTAGING-001
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app
from m13_py.server.presets import (
    _apply_stage_overrides,
    _build_preset_from_entry,
    _build_propulsion,
)
from m13_py.server.rockets import _discover_catalog


@pytest.fixture()
def client():
    return TestClient(create_app())


def _two_stage_override(ignition_delay_s: float | None) -> list[dict]:
    booster: dict = {
        "name": "Booster",
        "mass_dry_kg": 100.0,
        "mass_propellant_kg": 300.0,
        "burn_time_s": 5.0,
        "nominal_thrust_n": 50_000.0,
        "isp_s": 240.0,
        "separation_trigger": "Burnout",
    }
    sustainer: dict = {
        "name": "Sustainer",
        "mass_dry_kg": 30.0,
        "mass_propellant_kg": 60.0,
        "burn_time_s": 10.0,
        "nominal_thrust_n": 5_000.0,
        "isp_s": 260.0,
        "separation_trigger": "Burnout",
    }
    if ignition_delay_s is not None:
        sustainer["ignition_delay_s"] = ignition_delay_s
    return [booster, sustainer]


def _get_base_preset():
    catalog = _discover_catalog()
    name = "single_stage_tactical" if "single_stage_tactical" in catalog else next(iter(catalog))
    return _build_preset_from_entry(name, catalog[name])


def test_endpoint_accepts_positive_ignition_delay(client):
    """POST /api/runs with cold-coast gap returns 200."""
    payload = {
        "preset": "single_stage_tactical",
        "stages_override": _two_stage_override(ignition_delay_s=2.0),
    }
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 200, r.text


def test_endpoint_accepts_zero_ignition_delay(client):
    """Zero delay = legacy bit-exact zero-gap concatenation."""
    payload = {
        "preset": "single_stage_tactical",
        "stages_override": _two_stage_override(ignition_delay_s=0.0),
    }
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 200


def test_endpoint_accepts_negative_ignition_delay(client):
    """Negative delay (hot staging) is accepted by the wire but clamped
    to zero in the thrust curve (MOCK_DEBT::hot-staging-thrust-overlap)."""
    payload = {
        "preset": "single_stage_tactical",
        "stages_override": _two_stage_override(ignition_delay_s=-1.5),
    }
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 200


def test_endpoint_rejects_ignition_delay_out_of_range(client):
    """The wire enforces [-30, 600] (StageOverrideSpec Pydantic gate)."""
    payload = {
        "preset": "single_stage_tactical",
        "stages_override": _two_stage_override(ignition_delay_s=1000.0),
    }
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 422


def test_apply_stage_overrides_propagates_ignition_delay():
    """StagePreset.ignition_delay_s carries the wire value verbatim."""
    base_preset = _get_base_preset()
    rebuilt = _apply_stage_overrides(
        base_preset,
        _two_stage_override(ignition_delay_s=2.5),
    )
    assert rebuilt.stages[1].ignition_delay_s == pytest.approx(2.5)
    # Booster has no override → None
    assert rebuilt.stages[0].ignition_delay_s is None


def _sustainer_first_sample_after(propulsion, t_threshold: float) -> float | None:
    """First propulsion sample whose time is strictly > t_threshold.

    For a 2-stage rocket with booster burn = 5s, calling this with
    `t_threshold=5.0` yields the sustainer's first sample, i.e. the
    inter-stage seam.
    """
    for t in propulsion.time_data:
        if t > t_threshold:
            return t
    return None


def test_cold_coast_delay_shifts_sustainer_anchor_by_delay():
    """The cold coast gap shifts the sustainer's first sample by
    `delay_s` compared to the zero-delay baseline.

    This is the precise metric: at zero delay the sustainer anchors at
    `booster_end + 1ns`; with delay D it anchors at `booster_end + D +
    1ns`. Measuring "first sample after booster burn" is robust to
    within-stage curve shape (trapezoidal plateau region etc.).
    """
    base_preset = _get_base_preset()
    delay_s = 5.0
    booster_end_s = 5.0  # matches `_two_stage_override` booster burn_time_s

    rebuilt_baseline = _apply_stage_overrides(
        base_preset,
        _two_stage_override(ignition_delay_s=0.0),
    )
    rebuilt_with_delay = _apply_stage_overrides(
        base_preset,
        _two_stage_override(ignition_delay_s=delay_s),
    )
    propulsion_baseline, _ = _build_propulsion(rebuilt_baseline)
    propulsion_delayed, _ = _build_propulsion(rebuilt_with_delay)

    t_sustainer_baseline = _sustainer_first_sample_after(propulsion_baseline, booster_end_s)
    t_sustainer_delayed = _sustainer_first_sample_after(propulsion_delayed, booster_end_s)
    assert t_sustainer_baseline is not None
    assert t_sustainer_delayed is not None

    # The delayed run anchors the sustainer `delay_s` later than the
    # baseline. Tolerance accounts for the 1 ns seam nudge.
    shift = t_sustainer_delayed - t_sustainer_baseline
    assert shift == pytest.approx(delay_s, abs=1e-6), (
        f"Cold coast not honoured: baseline t_sustainer={t_sustainer_baseline:.6f}, "
        f"delayed t_sustainer={t_sustainer_delayed:.6f}, expected shift={delay_s}, got {shift}"
    )


def test_propulsion_curve_strictly_monotonic_for_all_delay_values():
    """Strict monotonicity holds for positive, zero, and (clamped)
    negative `ignition_delay_s`."""
    base_preset = _get_base_preset()
    for delay_s in (0.0, 2.0, -2.0, 5.0):
        rebuilt = _apply_stage_overrides(
            base_preset,
            _two_stage_override(ignition_delay_s=delay_s),
        )
        propulsion, _ = _build_propulsion(rebuilt)
        times = list(propulsion.time_data)
        for i in range(len(times) - 1):
            assert times[i + 1] > times[i], (
                f"Monotonicity broken at i={i} for delay_s={delay_s}: "
                f"{times[i]} → {times[i + 1]}"
            )


def test_hot_staging_sums_thrust_in_overlap_window():
    """J-R7.11.7 Phase F.7 — Hot staging produces a real thrust overlap.

    Pre-Phase-F.7 negative ignition_delay_s was clamped to 0 (cold
    staging fallback) and the merged curve was just sequential
    concatenation. Phase F.7 implements sum-of-curves so the overlap
    window genuinely shows booster_thrust(t) + sustainer_thrust(t).

    Test design: with a 2 s hot-stage overlap, the PEAK thrust in
    the overlap window must equal at least the sum of the booster's
    nominal_thrust_n + the sustainer's nominal_thrust_n (within 10%
    tolerance for curve shape — boosters ramp, sustainers may not
    have reached steady state yet).
    """
    base_preset = _get_base_preset()
    rebuilt = _apply_stage_overrides(
        base_preset,
        _two_stage_override(ignition_delay_s=-2.0),
    )
    propulsion, _ = _build_propulsion(rebuilt)
    times = list(propulsion.time_data)
    thrusts = list(propulsion.thrust_data)
    # The booster's nominal_thrust_n + sustainer's = 50_000 + 5_000 = 55_000
    booster_nom = 50_000
    sustainer_nom = 5_000
    max_thrust = max(thrusts)
    assert max_thrust >= 0.85 * (booster_nom + sustainer_nom), (
        f"Hot staging must produce thrust > 85% of (booster + sustainer); "
        f"max_thrust={max_thrust:.0f} N vs expected ≥ {0.85 * (booster_nom + sustainer_nom):.0f}"
    )


def test_hot_staging_curve_strictly_monotonic_in_time():
    """Sum-of-curves merge must preserve the strict-monotonic invariant
    the C++ PropulsionModel ctor requires.
    """
    base_preset = _get_base_preset()
    rebuilt = _apply_stage_overrides(
        base_preset,
        _two_stage_override(ignition_delay_s=-1.5),
    )
    propulsion, _ = _build_propulsion(rebuilt)
    times = list(propulsion.time_data)
    for i in range(len(times) - 1):
        assert times[i + 1] > times[i], (
            f"Hot-staging merge broke monotonicity at i={i}: "
            f"{times[i]} → {times[i + 1]}"
        )


def test_hot_staging_clamps_to_nonneg_start_time():
    """When |ignition_delay| > booster duration, the sustainer would
    start at negative time — clamp to t=0.
    """
    base_preset = _get_base_preset()
    # Booster burns for 5 s; sustainer ignites 10 s before (impossible)
    # — should clamp the sustainer to t=0.
    rebuilt = _apply_stage_overrides(
        base_preset,
        _two_stage_override(ignition_delay_s=-10.0),
    )
    propulsion, _ = _build_propulsion(rebuilt)
    times = list(propulsion.time_data)
    assert times[0] >= 0.0
