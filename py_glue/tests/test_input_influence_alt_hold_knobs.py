#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Rule #99 differential proofs for the altitude-hold run-wire knobs.

Each case changes exactly one operator-authored field, executes the production
``POST /api/runs`` path, and proves both measurable trajectory influence and
A→B→A determinism.  The control cases exercise the relocated altitude PID in
``PIDCascadeAutopilot``; the guidance cases exercise the same shared PID core
through ``BoostAltHoldGuidance``.  ``control_start_delay_s`` is measured at its
actual consumer, the closed-loop runner tick gate.
"""
from __future__ import annotations

from dataclasses import dataclass, field as dataclass_field
import hashlib
import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


MIN_RELATIVE_ALTITUDE_DELTA = 0.02


@dataclass(frozen=True)
class KnobCase:
    name: str
    baseline: float | bool
    perturbed: float | bool
    common_overrides: dict[str, float | bool] = dataclass_field(
        default_factory=dict
    )


CONTROL_CASES = (
    KnobCase("alt_hold_kp_per_qbar", 0.02, 0.6),
    KnobCase("alt_hold_ki", 0.0, 0.3),
    KnobCase("alt_hold_kd", 0.0, 1.5),
    KnobCase("alt_hold_err_norm_scale", 0.3, 4.0),
    KnobCase(
        "alt_hold_integral_clamp",
        0.0,
        5.0,
        {"alt_hold_ki": 0.3},
    ),
    KnobCase(
        "alt_hold_p_term_clamp_rad",
        0.01,
        0.6,
        {"alt_hold_kp_per_qbar": 0.6},
    ),
    KnobCase(
        "alt_hold_d_term_clamp_rad",
        0.01,
        0.8,
        {"alt_hold_kd": 1.5},
    ),
    KnobCase("alt_hold_k_rate_damp", 0.0, 0.8),
    KnobCase(
        "alt_hold_rate_filter_beta",
        0.0,
        0.98,
        {"alt_hold_k_rate_damp": 0.8},
    ),
    KnobCase(
        "alt_hold_cmd_limit_rad",
        0.02,
        0.8,
        {"alt_hold_kp_per_qbar": 0.6},
    ),
    KnobCase("alt_hold_direct_fin_output", False, True),
)

GUIDANCE_CASES = (
    KnobCase("boost_alt_hold_kp", 0.02, 0.6),
    KnobCase("boost_alt_hold_ki", 0.0, 0.3),
    KnobCase("boost_alt_hold_kd", 0.0, 1.5),
    KnobCase(
        "boost_alt_hold_cmd_limit_rad",
        0.02,
        0.8,
        {"boost_alt_hold_kp": 0.6},
    ),
    KnobCase("boost_alt_hold_k_rate_damp", 0.0, 0.8),
)

CONTROL_COMMON: dict[str, float | bool] = {
    "alt_hold_kp_per_qbar": 0.2,
    "alt_hold_ki": 0.034,
    "alt_hold_kd": 0.25,
    "alt_hold_err_norm_scale": 1.8,
    "alt_hold_integral_clamp": 1.5,
    "alt_hold_p_term_clamp_rad": 0.15,
    "alt_hold_d_term_clamp_rad": 0.3,
    "alt_hold_k_rate_damp": 0.05,
    "alt_hold_rate_filter_beta": 0.7,
    "alt_hold_cmd_limit_rad": 0.174533,
    "alt_hold_direct_fin_output": True,
}

GUIDANCE_COMMON: dict[str, float | bool] = {
    "boost_alt_hold_altitude_m": 800.0,
    "boost_alt_hold_direct_fin_output": True,
    "boost_alt_hold_kp": 0.15075,
    "boost_alt_hold_ki": 0.034,
    "boost_alt_hold_kd": 0.25,
    "boost_alt_hold_cmd_limit_rad": 0.174533,
    "boost_alt_hold_k_rate_damp": 0.05,
}


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app(), raise_server_exceptions=False)


def _payload(
    *,
    control_params: dict[str, float | bool],
    guidance_params: dict[str, float | bool],
) -> dict[str, Any]:
    return {
        "preset": "Qabthah1",
        "duration": 30.0,
        "dt": 0.02,
        "navigation_backend": "truth",
        "control_backend": "pid-cascade",
        "allocation_backend": "fins",
        "launch_pitch_deg": 70.0,
        "guidance_program": [
            {"law_id": "boost-alt-hold", "guard": "manual"}
        ],
        "guidance_params": guidance_params,
        "control_params": control_params,
        "history_min_dt": 0.1,
    }


def _run(
    client: TestClient,
    *,
    control_params: dict[str, float | bool],
    guidance_params: dict[str, float | bool],
    token: str,
) -> tuple[float, str]:
    response = client.post(
        "/api/runs",
        json=_payload(
            control_params=control_params,
            guidance_params=guidance_params,
        ),
    )
    assert response.status_code == 200, f"{token}: {response.text[:400]}"
    body = response.json()
    history = body.get("history") or []
    assert history, f"{token}: run returned no trajectory history"
    maximum_altitude_m = float(body["max_altitude"])
    assert maximum_altitude_m > 0.0
    fingerprint = hashlib.sha256(
        json.dumps(
            history,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    ).hexdigest()
    return maximum_altitude_m, fingerprint


def _assert_a_b_a(
    client: TestClient,
    *,
    token: str,
    baseline_control: dict[str, float | bool],
    perturbed_control: dict[str, float | bool],
    baseline_guidance: dict[str, float | bool],
    perturbed_guidance: dict[str, float | bool],
) -> None:
    altitude_a, fingerprint_a = _run(
        client,
        control_params=baseline_control,
        guidance_params=baseline_guidance,
        token=f"{token} baseline",
    )
    altitude_b, fingerprint_b = _run(
        client,
        control_params=perturbed_control,
        guidance_params=perturbed_guidance,
        token=f"{token} perturbed",
    )
    altitude_reset, fingerprint_reset = _run(
        client,
        control_params=baseline_control,
        guidance_params=baseline_guidance,
        token=f"{token} reset",
    )

    relative_max_altitude_delta = abs(altitude_b - altitude_a) / max(
        abs(altitude_a), 1.0
    )
    observable_unit = "dimensionless"
    observable_frame = "not_applicable"
    assert observable_unit == "dimensionless"
    assert observable_frame == "not_applicable"
    assert relative_max_altitude_delta > MIN_RELATIVE_ALTITUDE_DELTA, (
        f"Rule #99 violation: {token} moved max_altitude_m by only "
        f"{relative_max_altitude_delta:.3%} ({altitude_a:.6f} → {altitude_b:.6f}); "
        f"required > {MIN_RELATIVE_ALTITUDE_DELTA:.1%}"
    )
    assert fingerprint_b != fingerprint_a, (
        f"Rule #99 violation: {token} left the trajectory bit-identical"
    )
    assert altitude_reset == altitude_a
    assert fingerprint_reset == fingerprint_a


@pytest.mark.parametrize(
    "case",
    CONTROL_CASES,
    ids=[case.name for case in CONTROL_CASES],
)
def test_control_alt_hold_knob_influences_trajectory(
    client: TestClient,
    case: KnobCase,
) -> None:
    common = {**CONTROL_COMMON, **case.common_overrides}
    baseline = {**common, case.name: case.baseline}
    perturbed = {**common, case.name: case.perturbed}
    guidance = {
        "boost_alt_hold_altitude_m": 800.0,
        "boost_alt_hold_direct_fin_output": False,
    }
    _assert_a_b_a(
        client,
        token=case.name,
        baseline_control=baseline,
        perturbed_control=perturbed,
        baseline_guidance=guidance,
        perturbed_guidance=guidance,
    )


@pytest.mark.parametrize(
    "case",
    GUIDANCE_CASES,
    ids=[case.name for case in GUIDANCE_CASES],
)
def test_guidance_alt_hold_knob_influences_trajectory(
    client: TestClient,
    case: KnobCase,
) -> None:
    common = {**GUIDANCE_COMMON, **case.common_overrides}
    baseline = {**common, case.name: case.baseline}
    perturbed = {**common, case.name: case.perturbed}
    _assert_a_b_a(
        client,
        token=case.name,
        baseline_control={},
        perturbed_control={},
        baseline_guidance=baseline,
        perturbed_guidance=perturbed,
    )


def test_control_start_delay_s_influences_trajectory(client: TestClient) -> None:
    baseline = {**CONTROL_COMMON, "control_start_delay_s": 0.0}
    perturbed = {**CONTROL_COMMON, "control_start_delay_s": 2.0}
    guidance = {
        "boost_alt_hold_altitude_m": 800.0,
        "boost_alt_hold_direct_fin_output": False,
    }
    _assert_a_b_a(
        client,
        token="control_start_delay_s",
        baseline_control=baseline,
        perturbed_control=perturbed,
        baseline_guidance=guidance,
        perturbed_guidance=guidance,
    )
