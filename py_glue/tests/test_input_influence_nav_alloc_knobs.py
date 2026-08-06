#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Rule #99 differential tests for three GNC operator knobs that the
coverage ratchet (``check_input_influence.py --coverage``) flagged as
uncovered frozen-debt:

  * ``NavigationParams.sensor_noise_multipliers`` — per-sensor noise scale.
  * ``AllocationParams.blender_q_high_pa`` — upper q switch of the blended
    fins↔TVC/RCS allocator.
  * ``AllocationParams.blender_q_low_pa`` — lower q switch of the same.

Each is an ``audience("operator")`` field, so Rule #99 demands a differential
test proving that perturbing it moves a trajectory observable measurably (the
registry threshold is 2 %). A field that moves the wire but not the trajectory
is a silent backdoor (F99) — it lies to the operator, the certifier, and the
system itself. These tests pin each knob's behavioural effect end-to-end
through ``POST /api/runs``.

Why these specific regimes (found by /tmp probe before writing the test):

  * ``sensor_noise_multipliers`` bites only on a NOISE-CONSUMING estimator —
    ``truth`` ignores sensor noise entirely, and ``ekf15``/``ekf22`` are tuned
    tightly enough that even a 100× scale rejects to < 0.05 % on this homing
    run. The unscented filter ``ukf15`` propagates the inflated injection noise
    into a measurably degraded state estimate, so the three-loop autopilot
    chases a noisier LOS and the lateral (east) excursion shifts ~27 %. The
    relationship is non-monotonic (a noisy estimator feeding a homing loop) but
    fully DETERMINISTIC: the EKF/UKF wrappers seed their noise RNG from a FIXED
    canonical default (``EKF15NavConfig::seed = nullopt`` ⇒ canonical, Rule #20,
    NOT the wall clock), so the same multipliers yield a bit-exact trajectory.
    The "determinism" guard is therefore the same-seed ⇒ same-output check.

  * ``blender_q_{low,high}_pa`` bite only with ``allocation_backend="blended"``
    on a vehicle with a LIVE fin table (lrasm_lite — the run pipeline wires the
    airframe-matched ``FinAeroMatch`` so the fin leg actually steers). The
    blended allocator scales the fin moment by ``w_fin``, a function of dynamic
    pressure q = ½ρv² versus the [q_low, q_high] band
    (``allocation.cpp::BlendedAllocator::allocate``):
        q ≥ q_high → w_fin = 1 (full fins) ;  q ≤ q_low → w_fin = 0 (no fins) ;
        else w_fin = (q − q_low)/(q_high − q_low).
    The lrasm_lite homing run flies at ~345 m/s ⇒ q ≈ 73 kPa, so with the
    default band (100/1000 Pa) w_fin ≈ 1 (full aerodynamic authority). Raising
    q_high above the flight q drops w_fin → the fins lose authority → the
    trajectory measurably changes; raising q_low above the flight q drives
    w_fin → 0 → fin authority is handed off entirely → the controlled apogee
    collapses ~18 %.

Rule #59 ≥ 5 cases PER knob: (1) wire-accept, (2) baseline sanity,
(3) influence claim (the differential), (4) same-value determinism guard
(false-positive guard / Rule #20), (5) out-of-envelope rejection (Rule #32 /
#13 — no silent swallow).

Mirrors the templates ``test_input_influence_pn_gain.py`` /
``test_input_influence_glide_accel.py``. Registered centrally in
``docs/system/INPUT_INFLUENCE_REGISTRY.yaml`` by the harness owner.
"""
from __future__ import annotations

from typing import Any, Optional

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


# Mirrors the registry threshold for every entry registered from this file.
DELTA_THRESHOLD_REL = 0.02  # 2 % relative change in the observable


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app(), raise_server_exceptions=False)


# --------------------------------------------------------------------------- #
# Shared engagement + observable extraction.
# --------------------------------------------------------------------------- #
def _common_body(**overrides: Any) -> dict:
    """An air-launched lrasm_lite homing run under the DEFAULT three-loop
    autopilot, PN-guiding to a CROSS-RANGE target (40 km down-range, 12 km
    east). The 12 km east offset forces a sustained lateral pull, so the
    lateral (east) excursion is sensitive to anything that degrades the
    estimate (the nav knob) or the fin authority (the blender knobs).
    The high cruise speed (~345 m/s ⇒ q ≈ 73 kPa) is what lets the blender
    band cross the flight q."""
    body = {
        "preset": "lrasm_lite",
        "dt": 0.02,
        "duration": 120.0,
        "launch_mode": {
            "mode": "air",
            "carrier_altitude_m": 8000.0,
            "carrier_speed_mps": 240.0,
            "carrier_pitch_deg": 0.0,
        },
        "control_backend": "three-loop",
        "guidance_program": [{"law_id": "pn", "guard": "manual"}],
        "target_pose": {"position_ned": [40000.0, 12000.0, -100.0]},
        "stop_on_ground_impact": True,
        "history_min_dt": 0.2,
    }
    body.update(overrides)
    return body


def _pos(sample: dict) -> list:
    return sample.get("pos_ned", sample.get("position_ned", [0.0, 0.0, 0.0]))


def _peak_east_m(history: list) -> float:
    """Peak lateral (east) excursion magnitude — the PN steering observable.
    Degrading the estimate (nav noise) or the fin authority (blender band)
    changes how hard the missile turns toward the offset target."""
    if not history:
        return float("nan")
    return max(abs(float(_pos(s)[1])) for s in history)


def _apogee_m(history: list) -> float:
    """Peak altitude (NED down is negative). Robust scalar for the q_low knob:
    when q_low is driven above the flight q the fins hand off entirely and the
    controlled apogee collapses."""
    if not history:
        return float("nan")
    return max(-float(_pos(s)[2]) for s in history)


def _post(client: TestClient, body: dict):
    return client.post("/api/runs", json=body)


def _rel_delta(base: float, pert: float) -> float:
    return abs(pert - base) / max(abs(base), 1.0)


# ========================================================================== #
# KNOB 1 — NavigationParams.sensor_noise_multipliers  (backend: ukf15)
# ========================================================================== #
_NOM_MULT = {"gps_pos": 1.0, "gps_vel": 1.0, "imu_accel": 1.0, "imu_gyro": 1.0}
_HOT_MULT = {"gps_pos": 300.0, "gps_vel": 300.0, "imu_accel": 300.0, "imu_gyro": 300.0}


def _nav_run(client: TestClient, *, multipliers: Optional[dict] = None):
    """Homing run on the UKF15 estimator (a noise-CONSUMING backend). The
    multipliers scale the wrapper's injected IMU/GPS sigmas
    (``gnc_factories._apply_ekf_wire_sigmas``), so a hotter scale degrades the
    estimate the autopilot steers on. Fins allocator so the estimate actually
    reaches the airframe."""
    nav_params: dict = {}
    if multipliers is not None:
        nav_params["sensor_noise_multipliers"] = multipliers
    body = _common_body(navigation_backend="ukf15", allocation_backend="fins")
    if nav_params:
        body["navigation_params"] = nav_params
    return _post(client, body)


@pytest.mark.essential
def test_sensor_noise_multipliers_field_accepted_by_wire(client: TestClient) -> None:
    r = _nav_run(client, multipliers=_NOM_MULT)
    assert r.status_code == 200, r.text
    assert (r.json().get("history") or []), "ukf15 nav run produced no history"


def test_nav_baseline_runs(client: TestClient) -> None:
    r = _nav_run(client, multipliers=_NOM_MULT)
    assert r.status_code == 200, r.text
    east = _peak_east_m(r.json().get("history") or [])
    assert 0.0 < east < 5_000.0, f"baseline peak east {east} out of range"


def test_sensor_noise_multipliers_influence_under_ukf15(client: TestClient) -> None:
    """Perturbing every sensor multiplier 1.0 → 300.0 must move the peak
    lateral excursion by more than the registered threshold. The UKF15
    propagates the inflated injection noise into a degraded state estimate, so
    the three-loop autopilot chases a noisier LOS (~27 % observed). A field
    that scales the wire but not the trajectory would be a silent backdoor."""
    r_base = _nav_run(client, multipliers=_NOM_MULT)
    r_pert = _nav_run(client, multipliers=_HOT_MULT)
    assert r_base.status_code == 200 and r_pert.status_code == 200

    e_base = _peak_east_m(r_base.json().get("history") or [])
    e_pert = _peak_east_m(r_pert.json().get("history") or [])
    rel = _rel_delta(e_base, e_pert)
    assert rel > DELTA_THRESHOLD_REL, (
        f"Rule #99 violation: sensor_noise_multipliers swap (1.0 → 300.0) "
        f"produced only {rel * 100:.3f}% delta in peak_east_m "
        f"({e_base:.2f} → {e_pert:.2f}; threshold {DELTA_THRESHOLD_REL * 100:.1f}%). "
        f"The UKF15 is insensitive to sensor noise scaling — the multiplier is "
        f"a silent backdoor."
    )


def test_sensor_noise_multipliers_same_value_yields_zero_delta(client: TestClient) -> None:
    """Rule #20 determinism: the EKF/UKF wrappers seed their noise RNG from a
    FIXED canonical default, so the SAME multipliers must yield a bit-exact
    trajectory. (For a stochastic estimator the determinism guard is
    same-seed ⇒ same-output; here the seed is the fixed canonical default.)"""
    r1 = _nav_run(client, multipliers=_HOT_MULT)
    r2 = _nav_run(client, multipliers=_HOT_MULT)
    e1 = _peak_east_m(r1.json().get("history") or [])
    e2 = _peak_east_m(r2.json().get("history") or [])
    assert abs(e1 - e2) < 1e-9, (
        f"determinism broken: same sensor_noise_multipliers produced different "
        f"peak_east_m ({e1} vs {e2}) — the noise seed is not pinned (Rule #20)."
    )


def test_sensor_noise_multipliers_negative_rejected(client: TestClient) -> None:
    """Rule #32 / #13: a negative multiplier is physically meaningless and must
    be rejected by the schema, not silently swallowed."""
    r = _nav_run(client, multipliers={"gps_pos": -1.0})
    assert r.status_code == 422, (
        f"negative sensor_noise_multipliers must be rejected (Rule #32); "
        f"got {r.status_code}"
    )


# ========================================================================== #
# KNOB 2 — AllocationParams.blender_q_high_pa  (backend: blended)
# ========================================================================== #
def _blended_run(
    client: TestClient,
    *,
    q_low_pa: Optional[float] = None,
    q_high_pa: Optional[float] = None,
):
    """Same homing engagement but with the BLENDED allocator and TRUTH nav (so
    the estimate is perfect and the only variable is the q-blend band). The run
    pipeline wires the airframe-matched fin coefficients (``FinAeroMatch``), so
    the fin leg of the blend actually produces a control moment."""
    alloc_params: dict = {}
    if q_low_pa is not None:
        alloc_params["blender_q_low_pa"] = q_low_pa
    if q_high_pa is not None:
        alloc_params["blender_q_high_pa"] = q_high_pa
    body = _common_body(navigation_backend="truth", allocation_backend="blended")
    if alloc_params:
        body["allocation_params"] = alloc_params
    return _post(client, body)


@pytest.mark.essential
def test_blender_q_fields_accepted_by_wire(client: TestClient) -> None:
    r = _blended_run(client, q_low_pa=100.0, q_high_pa=1000.0)
    assert r.status_code == 200, r.text
    assert (r.json().get("history") or []), "blended run produced no history"


def test_blended_baseline_runs(client: TestClient) -> None:
    r = _blended_run(client, q_low_pa=100.0, q_high_pa=1000.0)
    assert r.status_code == 200, r.text
    east = _peak_east_m(r.json().get("history") or [])
    assert 0.0 < east < 5_000.0, f"baseline peak east {east} out of range"


def test_blender_q_high_pa_influence(client: TestClient) -> None:
    """Perturbing blender_q_high_pa 1000 → 250000 Pa (above the flight q ≈
    73 kPa) drops w_fin from ~1 toward ~0.29, cutting the fin authority. The
    lateral excursion moves > 80 %. q_low held at 100 Pa so the only variable
    is the upper switch."""
    r_base = _blended_run(client, q_low_pa=100.0, q_high_pa=1000.0)
    r_pert = _blended_run(client, q_low_pa=100.0, q_high_pa=250000.0)
    assert r_base.status_code == 200 and r_pert.status_code == 200

    e_base = _peak_east_m(r_base.json().get("history") or [])
    e_pert = _peak_east_m(r_pert.json().get("history") or [])
    rel = _rel_delta(e_base, e_pert)
    assert rel > DELTA_THRESHOLD_REL, (
        f"Rule #99 violation: blender_q_high_pa swap (1000 → 250000) produced "
        f"only {rel * 100:.3f}% delta in peak_east_m ({e_base:.2f} → {e_pert:.2f}; "
        f"threshold {DELTA_THRESHOLD_REL * 100:.1f}%). The upper q switch does "
        f"not move fin authority — silent backdoor."
    )


def test_blender_q_high_pa_same_value_yields_zero_delta(client: TestClient) -> None:
    r1 = _blended_run(client, q_low_pa=100.0, q_high_pa=250000.0)
    r2 = _blended_run(client, q_low_pa=100.0, q_high_pa=250000.0)
    e1 = _peak_east_m(r1.json().get("history") or [])
    e2 = _peak_east_m(r2.json().get("history") or [])
    assert abs(e1 - e2) < 1e-9, (
        f"determinism broken: same blender_q_high_pa produced different "
        f"peak_east_m ({e1} vs {e2})"
    )


def test_blender_q_high_pa_zero_rejected(client: TestClient) -> None:
    """gt=0.0: q_high must be strictly positive (Rule #32)."""
    r = _blended_run(client, q_high_pa=0.0)
    assert r.status_code == 422, (
        f"blender_q_high_pa == 0 must be rejected (gt=0.0); got {r.status_code}"
    )


def test_blender_q_high_pa_over_envelope_rejected(client: TestClient) -> None:
    """le=1e6: q_high above the envelope ceiling must be rejected (Rule #32)."""
    r = _blended_run(client, q_high_pa=2_000_000.0)
    assert r.status_code == 422, (
        f"blender_q_high_pa above envelope must be rejected (le=1e6); "
        f"got {r.status_code}"
    )


# ========================================================================== #
# KNOB 3 — AllocationParams.blender_q_low_pa  (backend: blended)
# ========================================================================== #
def test_blender_q_low_pa_influence(client: TestClient) -> None:
    """Perturbing blender_q_low_pa 100 → 80000 Pa (above the flight q ≈ 73 kPa)
    drives w_fin → 0: the fins hand authority off entirely. q_high held at
    300000 Pa so the only variable is the lower switch. The controlled apogee
    collapses ~18 % (an uncontrolled airframe reaches a lower apogee), a robust
    scalar observable (it saturates once w_fin hits 0)."""
    r_base = _blended_run(client, q_low_pa=100.0, q_high_pa=300000.0)
    r_pert = _blended_run(client, q_low_pa=80000.0, q_high_pa=300000.0)
    assert r_base.status_code == 200 and r_pert.status_code == 200

    a_base = _apogee_m(r_base.json().get("history") or [])
    a_pert = _apogee_m(r_pert.json().get("history") or [])
    rel = _rel_delta(a_base, a_pert)
    assert rel > DELTA_THRESHOLD_REL, (
        f"Rule #99 violation: blender_q_low_pa swap (100 → 80000) produced only "
        f"{rel * 100:.3f}% delta in apogee_m ({a_base:.1f} → {a_pert:.1f}; "
        f"threshold {DELTA_THRESHOLD_REL * 100:.1f}%). The lower q switch does "
        f"not move the fin↔low-q handoff — silent backdoor."
    )


def test_blender_q_low_pa_same_value_yields_zero_delta(client: TestClient) -> None:
    r1 = _blended_run(client, q_low_pa=80000.0, q_high_pa=300000.0)
    r2 = _blended_run(client, q_low_pa=80000.0, q_high_pa=300000.0)
    a1 = _apogee_m(r1.json().get("history") or [])
    a2 = _apogee_m(r2.json().get("history") or [])
    assert abs(a1 - a2) < 1e-9, (
        f"determinism broken: same blender_q_low_pa produced different "
        f"apogee_m ({a1} vs {a2})"
    )


def test_blender_q_low_pa_negative_rejected(client: TestClient) -> None:
    """gt=0.0: q_low must be strictly positive (Rule #32)."""
    r = _blended_run(client, q_low_pa=-1.0, q_high_pa=300000.0)
    assert r.status_code == 422, (
        f"negative blender_q_low_pa must be rejected (gt=0.0); got {r.status_code}"
    )


def test_blender_q_low_pa_above_q_high_rejected(client: TestClient) -> None:
    """The cross-field invariant (Rule #74): blender_q_low_pa must be strictly
    less than blender_q_high_pa, else the band is inverted (Rule #13 — fail
    loud, not a silent NaN handoff)."""
    r = _blended_run(client, q_low_pa=500.0, q_high_pa=400.0)
    assert r.status_code == 422, (
        f"blender_q_low_pa >= blender_q_high_pa must be rejected (Rule #74); "
        f"got {r.status_code}"
    )
