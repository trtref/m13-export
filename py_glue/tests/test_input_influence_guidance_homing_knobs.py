#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Rule #99 physical influence tests for terminal-guidance parameters.

The former tests graded every law with ``peak_east / 2 %`` in a Patriot
engagement that missed the target by kilometres and frequently saturated the
controller.  That proved neither the field's intended equation nor a usable
vehicle response.  These tests instead fly the catalog's intercepting
Qabthah1 mission and inspect each law's authoritative runtime diagnostics:

* Optimal-PN / IGC N: raw acceleration scaling, CPA miss, and path separation.
* Impact angle: angle error plus the separate PN and angle-correction terms.
* Sliding mode: surface, boundary-layer occupancy, switching, and raw command.
* LOS filter: raw-vs-filtered LOS-rate lag and the resulting command/path.
* Acceleration/angular-acceleration caps: raw-vs-limited commands first, then
  controller/allocator/actuator and trajectory response.

``navigation_backend="truth"`` isolates the causal chain.  Rule #59 coverage
remains wire + baseline + influence + determinism + both envelope boundaries.
"""
from __future__ import annotations

import json
import math
from typing import Any

import pytest
from fastapi.testclient import TestClient

from _knob_influence_helpers import (
    INFLUENCE_TURBOFAN,
    physical_six_axis_rcs_override,
)
from m13_py.server import scenario_run_builder
from m13_py.server.app import create_app
from m13_py.server.catalog_scenarios import (
    CatalogScenarioCreate,
    build_catalog_scenario,
)


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app(), raise_server_exceptions=False)


_RUN_CACHE: dict[str, Any] = {}


def _norm(values: list[float]) -> float:
    return math.sqrt(sum(float(value) ** 2 for value in values))


def _homing_run(
    client: TestClient,
    *,
    law: str,
    gp: dict,
    **_legacy_arguments: Any,
):
    """Fly the production catalog intercept, changing only the terminal law.

    Keeping boost-alt-hold as the first segment preserves the launch/energy
    state that is known to hit.  ``law_default`` prevents the replaced second
    law from inheriting PN-biased's segment-entry state contract.
    """
    request = scenario_run_builder.build_run_request(
        build_catalog_scenario(
            "Qabthah1", CatalogScenarioCreate(mode="customize")
        )
    )
    payload = request.model_dump(by_alias=True, exclude_none=True)
    payload["navigation_backend"] = "truth"
    payload["history_min_dt"] = payload["dt"]
    payload["guidance_program"][1].update(
        {
            "lawId": law,
            "referenceEpoch": "law_default",
            "preactivationPolicy": "law_default",
            "resetPolicy": "law_default",
        }
    )
    payload.setdefault("guidance_params", {}).update(gp)
    key = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    if key not in _RUN_CACHE:
        _RUN_CACHE[key] = client.post("/api/runs", json=payload)
    return _RUN_CACHE[key]


def _terminal_rows(response: Any, diagnostic_flag: str | None = None) -> list[dict]:
    assert response.status_code == 200, response.text
    rows = []
    for row in response.json().get("gnc_trace") or []:
        guidance = row["guidance"]
        if not row["guidance_fired"] or guidance["program_active_index"] != 1:
            continue
        if diagnostic_flag is not None and not guidance[diagnostic_flag]:
            continue
        rows.append(row)
    assert rows, f"terminal law exposed no '{diagnostic_flag}' diagnostics"
    return rows


def _assert_catalog_hit(response: Any) -> float:
    assert response.status_code == 200, response.text
    miss = response.json().get("miss") or {}
    assert miss.get("intercepted") is True, miss
    assert miss.get("hit") is True, miss
    value = float(miss["min_range_m"])
    assert value <= float(miss["success_radius_m"])
    return value


def _max_position_delta_m(response_a: Any, response_b: Any) -> float:
    """Maximum 3-D separation at common integration instants.

    CPA termination makes valid intercept runs slightly different lengths, so
    equality-by-list-index would compare different physical instants.
    """
    history_a = {
        round(float(row["t"]), 9): row for row in response_a.json()["history"]
    }
    history_b = {
        round(float(row["t"]), 9): row for row in response_b.json()["history"]
    }
    common = history_a.keys() & history_b.keys()
    assert common
    return max(
        _norm(
            [
                float(history_a[t]["pos_ned"][axis])
                - float(history_b[t]["pos_ned"][axis])
                for axis in range(3)
            ]
        )
        for t in common
    )


def _assert_determinism(
    client: TestClient,
    *,
    law: str,
    key: str,
    value: float,
    extra: dict | None = None,
    **_legacy_arguments: Any,
) -> None:
    gp = dict(extra or {})
    gp[key] = value
    # Bypass the cache for the second execution: this is a real replay proof.
    first = _homing_run(client, law=law, gp=gp)
    key_to_remove = next(
        cache_key
        for cache_key, cached_response in _RUN_CACHE.items()
        if cached_response is first
    )
    del _RUN_CACHE[key_to_remove]
    second = _homing_run(client, law=law, gp=gp)
    assert first.status_code == second.status_code == 200
    assert first.json()["history"] == second.json()["history"]
    assert first.json()["miss"] == second.json()["miss"]
    assert [row["guidance"] for row in first.json()["gnc_trace"]] == [
        row["guidance"] for row in second.json()["gnc_trace"]
    ]


# =========================================================================== #
# optimal_pn_n_prime  (law optimal-pn)                                         #
# =========================================================================== #
@pytest.mark.essential
def test_optimal_pn_n_prime_wire_accept(client: TestClient) -> None:
    r = _homing_run(client, law="optimal-pn", gp={"optimal_pn_n_prime": 4.0})
    assert r.status_code == 200, r.text
    assert (r.json().get("history") or []), "optimal-pn run produced no history"


def test_optimal_pn_n_prime_baseline(client: TestClient) -> None:
    r = _homing_run(client, law="optimal-pn", gp={"optimal_pn_n_prime": 4.0})
    _assert_catalog_hit(r)
    rows = _terminal_rows(r, "has_opn_diagnostics")
    assert all(row["guidance"]["diagnostic_kind"] == 2 for row in rows)


def test_optimal_pn_n_prime_influence(client: TestClient) -> None:
    low = _homing_run(
        client, law="optimal-pn", gp={"optimal_pn_n_prime": 2.5}
    )
    high = _homing_run(
        client, law="optimal-pn", gp={"optimal_pn_n_prime": 9.5}
    )
    low_miss = _assert_catalog_hit(low)
    high_miss = _assert_catalog_hit(high)
    low_g = _terminal_rows(low, "has_opn_diagnostics")[0]["guidance"]
    high_g = _terminal_rows(high, "has_opn_diagnostics")[0]["guidance"]
    assert low_g["accel_cmd_limited"] is False
    assert high_g["accel_cmd_limited"] is False
    assert _norm(high_g["accel_cmd_raw_ned"]) / _norm(
        low_g["accel_cmd_raw_ned"]
    ) == pytest.approx(9.5 / 2.5, rel=1e-10)
    assert high_g["opn_zem"] == pytest.approx(low_g["opn_zem"], rel=1e-12)
    assert high_miss < low_miss
    assert _max_position_delta_m(low, high) > 10.0


def test_optimal_pn_n_prime_determinism(client: TestClient) -> None:
    _assert_determinism(client, law="optimal-pn", key="optimal_pn_n_prime", value=4.0,
                        target=(16000.0, -5000.0, -1800.0), target_vel=(0.0, 300.0, 0.0))


def test_optimal_pn_n_prime_envelope_low(client: TestClient) -> None:
    r = _homing_run(client, law="optimal-pn", gp={"optimal_pn_n_prime": 1.0})
    assert r.status_code == 422, f"below-floor optimal_pn_n_prime must 422; got {r.status_code}"


def test_optimal_pn_n_prime_envelope_high(client: TestClient) -> None:
    r = _homing_run(client, law="optimal-pn", gp={"optimal_pn_n_prime": 11.0})
    assert r.status_code == 422, f"over-ceiling optimal_pn_n_prime must 422; got {r.status_code}"


# =========================================================================== #
# impact_angle_n1 / impact_angle_n2 / impact_angle_gamma_deg  (law impact-angle)#
# =========================================================================== #
@pytest.mark.essential
def test_impact_angle_wire_accept(client: TestClient) -> None:
    r = _homing_run(client, law="impact-angle",
                    gp={"impact_angle_n1": 4.0, "impact_angle_n2": 4.0, "impact_angle_gamma_deg": -45.0})
    assert r.status_code == 200, r.text
    assert (r.json().get("history") or []), "impact-angle run produced no history"


def test_impact_angle_n1_influence(client: TestClient) -> None:
    common = {"impact_angle_n2": 4.0, "impact_angle_gamma_deg": -45.0}
    low = _homing_run(
        client, law="impact-angle", gp={**common, "impact_angle_n1": 3.0}
    )
    high = _homing_run(
        client, law="impact-angle", gp={**common, "impact_angle_n1": 8.0}
    )
    low_g = _terminal_rows(low, "has_impact_angle_diagnostics")[0]["guidance"]
    high_g = _terminal_rows(high, "has_impact_angle_diagnostics")[0]["guidance"]
    assert _norm(high_g["impact_pn_accel_ned"]) / _norm(
        low_g["impact_pn_accel_ned"]
    ) == pytest.approx(8.0 / 3.0, rel=1e-10)
    assert high_g["impact_correction_accel_ned"] == pytest.approx(
        low_g["impact_correction_accel_ned"], rel=1e-12
    )
    assert _assert_catalog_hit(high) < _assert_catalog_hit(low)
    assert _max_position_delta_m(low, high) > 1.0


def test_impact_angle_n1_determinism(client: TestClient) -> None:
    _assert_determinism(client, law="impact-angle", key="impact_angle_n1", value=4.0,
                        extra={"impact_angle_gamma_deg": -45.0})


def test_impact_angle_n1_envelope(client: TestClient) -> None:
    lo = _homing_run(client, law="impact-angle", gp={"impact_angle_n1": 1.0})
    hi = _homing_run(client, law="impact-angle", gp={"impact_angle_n1": 11.0})
    assert lo.status_code == 422 and hi.status_code == 422, (lo.status_code, hi.status_code)


def test_impact_angle_n2_influence(client: TestClient) -> None:
    common = {"impact_angle_n1": 4.0, "impact_angle_gamma_deg": -45.0}
    low = _homing_run(
        client, law="impact-angle", gp={**common, "impact_angle_n2": 3.0}
    )
    high = _homing_run(
        client, law="impact-angle", gp={**common, "impact_angle_n2": 8.0}
    )
    low_g = _terminal_rows(low, "has_impact_angle_diagnostics")[0]["guidance"]
    high_g = _terminal_rows(high, "has_impact_angle_diagnostics")[0]["guidance"]
    assert high_g["impact_pn_accel_ned"] == pytest.approx(
        low_g["impact_pn_accel_ned"], rel=1e-12
    )
    assert _norm(high_g["impact_correction_accel_ned"]) / _norm(
        low_g["impact_correction_accel_ned"]
    ) == pytest.approx(8.0 / 3.0, rel=1e-10)
    assert _assert_catalog_hit(high) < _assert_catalog_hit(low)
    assert _max_position_delta_m(low, high) > 2.0


def test_impact_angle_n2_determinism(client: TestClient) -> None:
    _assert_determinism(client, law="impact-angle", key="impact_angle_n2", value=4.0,
                        extra={"impact_angle_gamma_deg": -45.0})


def test_impact_angle_n2_envelope(client: TestClient) -> None:
    lo = _homing_run(client, law="impact-angle", gp={"impact_angle_n2": 1.0})
    hi = _homing_run(client, law="impact-angle", gp={"impact_angle_n2": 11.0})
    assert lo.status_code == 422 and hi.status_code == 422, (lo.status_code, hi.status_code)


def test_impact_angle_gamma_deg_influence(client: TestClient) -> None:
    shallow = _homing_run(
        client, law="impact-angle", gp={"impact_angle_gamma_deg": -20.0}
    )
    steep = _homing_run(
        client, law="impact-angle", gp={"impact_angle_gamma_deg": -85.0}
    )
    shallow_g = _terminal_rows(
        shallow, "has_impact_angle_diagnostics"
    )[0]["guidance"]
    steep_g = _terminal_rows(steep, "has_impact_angle_diagnostics")[0][
        "guidance"
    ]
    assert shallow_g["impact_gamma_desired_rad"] == pytest.approx(
        math.radians(-20.0)
    )
    assert steep_g["impact_gamma_desired_rad"] == pytest.approx(
        math.radians(-85.0)
    )
    assert steep_g["impact_gamma_rad"] == pytest.approx(
        shallow_g["impact_gamma_rad"], rel=1e-12
    )
    expected_ratio = abs(steep_g["impact_gamma_error_rad"]) / abs(
        shallow_g["impact_gamma_error_rad"]
    )
    assert _norm(steep_g["impact_correction_accel_ned"]) / _norm(
        shallow_g["impact_correction_accel_ned"]
    ) == pytest.approx(expected_ratio, rel=1e-10)
    assert _assert_catalog_hit(steep) < _assert_catalog_hit(shallow)
    assert _max_position_delta_m(shallow, steep) > 10.0


def test_impact_angle_gamma_deg_determinism(client: TestClient) -> None:
    _assert_determinism(client, law="impact-angle", key="impact_angle_gamma_deg", value=-45.0)


def test_impact_angle_gamma_deg_envelope(client: TestClient) -> None:
    lo = _homing_run(client, law="impact-angle", gp={"impact_angle_gamma_deg": -91.0})
    hi = _homing_run(client, law="impact-angle", gp={"impact_angle_gamma_deg": 91.0})
    assert lo.status_code == 422 and hi.status_code == 422, (lo.status_code, hi.status_code)


# =========================================================================== #
# smc_k / smc_phi  (law sliding-mode-guidance)                                 #
# =========================================================================== #
@pytest.mark.essential
def test_smc_guidance_wire_accept(client: TestClient) -> None:
    r = _homing_run(client, law="sliding-mode-guidance", gp={"smc_k": 50.0, "smc_phi": 1.0})
    assert r.status_code == 200, r.text
    assert (r.json().get("history") or []), "SMC-guidance run produced no history"


def test_smc_k_influence(client: TestClient) -> None:
    low = _homing_run(
        client,
        law="sliding-mode-guidance",
        gp={"smc_k": 10.0, "smc_phi": 0.01},
    )
    high = _homing_run(
        client,
        law="sliding-mode-guidance",
        gp={"smc_k": 80.0, "smc_phi": 0.01},
    )
    low_g = _terminal_rows(low, "has_smc_guidance_diagnostics")[0]["guidance"]
    high_g = _terminal_rows(high, "has_smc_guidance_diagnostics")[0][
        "guidance"
    ]
    assert low_g["smc_sliding_surface"] == pytest.approx(
        high_g["smc_sliding_surface"], rel=1e-12
    )
    assert low_g["smc_boundary_output"] == pytest.approx(
        high_g["smc_boundary_output"], rel=1e-12
    )
    assert _norm(high_g["accel_cmd_raw_ned"]) / _norm(
        low_g["accel_cmd_raw_ned"]
    ) == pytest.approx(8.0, rel=1e-10)
    assert low_g["accel_cmd_limited"] is False
    assert high_g["accel_cmd_limited"] is False
    assert _assert_catalog_hit(high) < _assert_catalog_hit(low)
    assert _max_position_delta_m(low, high) > 10.0


def test_smc_k_determinism(client: TestClient) -> None:
    _assert_determinism(client, law="sliding-mode-guidance", key="smc_k", value=50.0)


def test_smc_k_envelope(client: TestClient) -> None:
    lo = _homing_run(client, law="sliding-mode-guidance", gp={"smc_k": 0.0})
    hi = _homing_run(client, law="sliding-mode-guidance", gp={"smc_k": 501.0})
    assert lo.status_code == 422 and hi.status_code == 422, (lo.status_code, hi.status_code)


def test_smc_phi_influence(client: TestClient) -> None:
    narrow = _homing_run(
        client,
        law="sliding-mode-guidance",
        gp={"smc_k": 30.0, "smc_phi": 0.001},
    )
    wide = _homing_run(
        client,
        law="sliding-mode-guidance",
        gp={"smc_k": 30.0, "smc_phi": 0.1},
    )
    narrow_rows = _terminal_rows(narrow, "has_smc_guidance_diagnostics")
    wide_rows = _terminal_rows(wide, "has_smc_guidance_diagnostics")
    narrow_g = narrow_rows[0]["guidance"]
    wide_g = wide_rows[0]["guidance"]
    assert narrow_g["smc_sliding_surface"] == pytest.approx(
        wide_g["smc_sliding_surface"], rel=1e-12
    )
    assert narrow_g["smc_outside_boundary_layer"] is True
    assert wide_g["smc_outside_boundary_layer"] is False
    assert _norm(narrow_g["smc_boundary_output"]) > _norm(
        wide_g["smc_boundary_output"]
    )
    assert sum(
        row["guidance"]["smc_outside_boundary_layer"] for row in narrow_rows
    ) > sum(row["guidance"]["smc_outside_boundary_layer"] for row in wide_rows)

    def switch_count(rows: list[dict]) -> int:
        switches = 0
        for axis in range(3):
            signs = [
                1 if row["guidance"]["smc_boundary_output"][axis] > 0 else -1
                if row["guidance"]["smc_boundary_output"][axis] < 0 else 0
                for row in rows
            ]
            switches += sum(
                left != 0 and right != 0 and left != right
                for left, right in zip(signs, signs[1:])
            )
        return switches

    assert switch_count(wide_rows) < switch_count(narrow_rows)
    assert _assert_catalog_hit(narrow) < 100.0
    assert _assert_catalog_hit(wide) < 100.0
    assert _max_position_delta_m(narrow, wide) > 1.0


def test_smc_phi_determinism(client: TestClient) -> None:
    _assert_determinism(client, law="sliding-mode-guidance", key="smc_phi", value=1.0)


def test_smc_phi_envelope(client: TestClient) -> None:
    lo = _homing_run(client, law="sliding-mode-guidance", gp={"smc_phi": 0.0})
    hi = _homing_run(client, law="sliding-mode-guidance", gp={"smc_phi": 11.0})
    assert lo.status_code == 422 and hi.status_code == 422, (lo.status_code, hi.status_code)


# =========================================================================== #
# accel_cmd_max (bounded SMC command: low cap clips, high cap provably does not)#
# =========================================================================== #
@pytest.mark.essential
def test_accel_cmd_max_wire_accept(client: TestClient) -> None:
    r = _homing_run(
        client,
        law="sliding-mode-guidance",
        gp={"smc_k": 30.0, "smc_phi": 0.01, "accel_cmd_max": 100.0},
    )
    assert r.status_code == 200, r.text
    assert (r.json().get("history") or []), "accel-cap run produced no history"


def test_accel_cmd_max_influence(client: TestClient) -> None:
    common = {"smc_k": 30.0, "smc_phi": 0.01}
    low = _homing_run(
        client,
        law="sliding-mode-guidance",
        gp={**common, "accel_cmd_max": 5.0},
    )
    high = _homing_run(
        client,
        law="sliding-mode-guidance",
        gp={**common, "accel_cmd_max": 500.0},
    )
    low_rows = _terminal_rows(low, "has_smc_guidance_diagnostics")
    high_rows = _terminal_rows(high, "has_smc_guidance_diagnostics")
    assert all(row["guidance"]["accel_cmd_limited"] for row in low_rows)
    assert not any(row["guidance"]["accel_cmd_limited"] for row in high_rows)
    assert max(_norm(row["guidance"]["accel_cmd_ned"]) for row in low_rows) \
        <= 5.0 + 1e-9
    assert max(
        _norm(row["guidance"]["accel_cmd_raw_ned"]) for row in high_rows
    ) < 500.0
    assert not any(row["control"]["saturated"] for row in low_rows + high_rows)
    assert not any(row["allocator_saturated"] for row in low_rows + high_rows)
    assert not any(row["actual"]["any_saturated"] for row in low_rows + high_rows)
    _assert_catalog_hit(low)
    _assert_catalog_hit(high)
    assert _max_position_delta_m(low, high) > 5.0


def test_accel_cmd_max_determinism(client: TestClient) -> None:
    _assert_determinism(
        client,
        law="sliding-mode-guidance",
        key="accel_cmd_max",
        value=100.0,
        extra={"smc_k": 30.0, "smc_phi": 0.01},
    )


def test_accel_cmd_max_envelope(client: TestClient) -> None:
    lo = _homing_run(
        client, law="sliding-mode-guidance", gp={"accel_cmd_max": 0.0}
    )
    hi = _homing_run(
        client, law="sliding-mode-guidance", gp={"accel_cmd_max": 501.0}
    )
    assert lo.status_code == 422 and hi.status_code == 422, (lo.status_code, hi.status_code)


# =========================================================================== #
# los_rate_filter_cutoff_hz  (law pn — fading-memory smoothing of omega_LOS)   #
# Consumer is the PN-family config (resolve_los_rate_filter_cutoff_hz); a fast #
# crossing target maximises the LOS-rate transient the filter shapes.         #
# =========================================================================== #
@pytest.mark.essential
def test_los_rate_filter_wire_accept(client: TestClient) -> None:
    r = _homing_run(client, law="pn", gp={"los_rate_filter_cutoff_hz": 10.0},
                    target_vel=(0.0, 450.0, 0.0))
    assert r.status_code == 200, r.text
    assert (r.json().get("history") or []), "pn los-filter run produced no history"


def test_los_rate_filter_cutoff_hz_influence(client: TestClient) -> None:
    slow = _homing_run(
        client, law="pn", gp={"los_rate_filter_cutoff_hz": 0.2}
    )
    fast = _homing_run(
        client, law="pn", gp={"los_rate_filter_cutoff_hz": 80.0}
    )
    slow_rows = _terminal_rows(slow, "has_los_rate_diagnostics")
    fast_rows = _terminal_rows(fast, "has_los_rate_diagnostics")
    slow_first = slow_rows[0]["guidance"]
    fast_first = fast_rows[0]["guidance"]
    assert slow_first["los_rate_raw_ned"] == pytest.approx(
        fast_first["los_rate_raw_ned"], rel=1e-12
    )
    assert slow_first["los_rate_filter_cutoff_hz"] == pytest.approx(0.2)
    assert fast_first["los_rate_filter_cutoff_hz"] == pytest.approx(80.0)

    def cumulative_filter_lag(rows: list[dict]) -> float:
        return sum(
            _norm(
                [
                    float(row["guidance"]["los_rate_raw_ned"][axis])
                    - float(row["guidance"]["los_rate_filtered_ned"][axis])
                    for axis in range(3)
                ]
            )
            for row in rows
        )

    assert cumulative_filter_lag(slow_rows) > 100.0 * cumulative_filter_lag(
        fast_rows
    )
    assert _assert_catalog_hit(slow) < 100.0
    assert _assert_catalog_hit(fast) < 100.0
    assert _max_position_delta_m(slow, fast) > 1.0


def test_los_rate_filter_cutoff_hz_determinism(client: TestClient) -> None:
    _assert_determinism(client, law="pn", key="los_rate_filter_cutoff_hz", value=10.0,
                        target_vel=(0.0, 450.0, 0.0))


def test_los_rate_filter_cutoff_hz_envelope(client: TestClient) -> None:
    lo = _homing_run(client, law="pn", gp={"los_rate_filter_cutoff_hz": -1.0})
    hi = _homing_run(client, law="pn", gp={"los_rate_filter_cutoff_hz": 501.0})
    assert lo.status_code == 422 and hi.status_code == 422, (lo.status_code, hi.status_code)


# =========================================================================== #
# accel_cmd_max reaches the PREVIOUSLY-INERT laws (J-ACCELCAP-MIXMATRIX)        #
#                                                                             #
# Pre-fix the universal cap only reached PN + optimal-PN; impact-angle / SMC / #
# CLOS / IGC / pure-pursuit ran on the bare C++ default (100 m/s²). These      #
# assert the ONE slider now measurably reshapes the trajectory under a         #
# non-PN homing law — the Rule #99 closure of the "inert for 6/12" gap.        #
# =========================================================================== #
@pytest.mark.parametrize("law", ["impact-angle", "sliding-mode-guidance"])
def test_accel_cmd_max_influence_reaches_newly_wired_laws(
    client: TestClient, law: str
) -> None:
    low = _homing_run(client, law=law, gp={"accel_cmd_max": 15.0})
    high = _homing_run(client, law=law, gp={"accel_cmd_max": 300.0})
    low_rows = _terminal_rows(low)
    high_rows = _terminal_rows(high)
    assert any(row["guidance"]["accel_cmd_limited"] for row in low_rows)
    assert sum(row["guidance"]["accel_cmd_limited"] for row in low_rows) > sum(
        row["guidance"]["accel_cmd_limited"] for row in high_rows
    )
    _assert_catalog_hit(low)
    _assert_catalog_hit(high)
    assert _max_position_delta_m(low, high) > 1.0



# =========================================================================== #
# igc_angular_accel_max_rad_s2 — IGC → INDI → physical six-thruster RCS       #
# =========================================================================== #
_IGC_RCS_THRUST_N = 10.0
_IGC_RCS_ARM_M = 0.03
_IGC_RCS_MOMENT_NM = _IGC_RCS_THRUST_N * _IGC_RCS_ARM_M


def _igc_angular_run(client: TestClient, value: float, *, replay: bool = False):
    payload = {
        "preset": "lrasm_lite",
        "mission_type": "cruise",
        "dt": 0.01,
        "duration": 10.0,
        "strict_physics_check": True,
        "launch_mode": {
            "mode": "air",
            "carrier_altitude_m": 6000.0,
            "carrier_speed_mps": 220.0,
            "carrier_pitch_deg": 0.0,
        },
        "propulsion_override": INFLUENCE_TURBOFAN,
        "navigation_backend": "truth",
        "control_backend": "dynamic-inversion",
        # Keep controller caps above the measured command so the guidance cap,
        # not a downstream limiter, owns this differential.
        "control_params": {
            "indi_moment_max_roll": 1000.0,
            "indi_moment_max_pitch": 1000.0,
            "indi_moment_max_yaw": 1000.0,
        },
        "allocation_backend": "rcs",
        "allocation_params": {
            "rcs_moment_per_thruster_nm": _IGC_RCS_MOMENT_NM,
            "rcs_deadband_nm": 0.0,
        },
        "guidance_program": [
            {
                "law_id": "igc",
                "guard": "manual",
                "force_phase_override": True,
            }
        ],
        "guidance_params": {
            "igc_n": 4.0,
            "igc_angular_accel_max_rad_s2": value,
            "accel_cmd_max": 100.0,
        },
        "target_pose": {"position_ned": [5000.0, 100.0, -6000.0]},
        "rcs_override": physical_six_axis_rcs_override(
            thrust_n=_IGC_RCS_THRUST_N, arm_m=_IGC_RCS_ARM_M
        ),
        "stop_on_ground_impact": False,
        "history_min_dt": 0.02,
    }
    key = "igc-angular:" + json.dumps(
        payload, sort_keys=True, separators=(",", ":")
    )
    if replay or key not in _RUN_CACHE:
        response = client.post("/api/runs", json=payload)
        if not replay:
            _RUN_CACHE[key] = response
        return response
    return _RUN_CACHE[key]


def _igc_angular_rows(response: Any) -> list[dict]:
    assert response.status_code == 200, response.text
    rows = [
        row
        for row in response.json().get("gnc_trace") or []
        if row["guidance_fired"]
        and row["guidance"]["has_igc_diagnostics"]
        and row["guidance"]["has_angular_accel_cmd_raw"]
    ]
    assert rows
    return rows


@pytest.mark.essential
def test_igc_angular_accel_max_wire_accept(client: TestClient) -> None:
    r = _igc_angular_run(client, 10.0)
    assert r.status_code == 200, r.text
    assert (r.json().get("history") or []), "igc run produced no history"


def test_igc_angular_accel_max_rad_s2_influence(client: TestClient) -> None:
    low = _igc_angular_run(client, 0.001)
    high = _igc_angular_run(client, 0.1)
    low_rows = _igc_angular_rows(low)
    high_rows = _igc_angular_rows(high)
    assert all(row["guidance"]["angular_accel_cmd_limited"] for row in low_rows)
    assert not any(
        row["guidance"]["angular_accel_cmd_limited"] for row in high_rows
    )
    assert max(
        _norm(row["guidance"]["angular_accel_cmd_body"]) for row in low_rows
    ) <= 0.001 + 1e-12
    assert max(
        _norm(row["guidance"]["angular_accel_cmd_body"]) for row in high_rows
    ) > 0.001
    assert not any(row["control"]["saturated"] for row in low_rows + high_rows)
    assert not any(row["allocator_saturated"] for row in low_rows + high_rows)
    assert not any(row["actual"]["any_saturated"] for row in low_rows + high_rows)
    low_pulse = sum(row["actuator"]["rcs_pulse_l1"] for row in low_rows)
    high_pulse = sum(row["actuator"]["rcs_pulse_l1"] for row in high_rows)
    assert high_pulse > low_pulse
    assert max(_norm(row["nav"]["omega_body"]) for row in high_rows) > max(
        _norm(row["nav"]["omega_body"]) for row in low_rows
    )
    assert _max_position_delta_m(low, high) > 1.0


def test_igc_angular_accel_max_rad_s2_determinism(client: TestClient) -> None:
    first = _igc_angular_run(client, 10.0)
    second = _igc_angular_run(client, 10.0, replay=True)
    assert first.status_code == second.status_code == 200
    assert first.json()["history"] == second.json()["history"]
    assert [row["guidance"] for row in first.json()["gnc_trace"]] == [
        row["guidance"] for row in second.json()["gnc_trace"]
    ]


def test_igc_angular_accel_max_rad_s2_envelope(client: TestClient) -> None:
    lo = _igc_angular_run(client, 0.0)
    hi = _igc_angular_run(client, 101.0)
    assert lo.status_code == 422 and hi.status_code == 422, (lo.status_code, hi.status_code)


# =========================================================================== #
# igc_n — IGC acceleration realization selected by Qabthah1's PID controller  #
# =========================================================================== #
@pytest.mark.essential
def test_igc_n_wire_accept(client: TestClient) -> None:
    r = _homing_run(client, law="igc", gp={"igc_n": 4.0})
    assert r.status_code == 200, r.text
    assert (r.json().get("history") or []), "igc run produced no history"


def test_igc_n_influence(client: TestClient) -> None:
    low = _homing_run(
        client,
        law="igc",
        gp={"igc_n": 2.5, "igc_angular_accel_max_rad_s2": 50.0},
    )
    high = _homing_run(
        client,
        law="igc",
        gp={"igc_n": 9.5, "igc_angular_accel_max_rad_s2": 50.0},
    )
    low_g = _terminal_rows(low, "has_igc_diagnostics")[0]["guidance"]
    high_g = _terminal_rows(high, "has_igc_diagnostics")[0]["guidance"]
    assert low_g["accel_cmd_limited"] is False
    assert high_g["accel_cmd_limited"] is False
    assert low_g["igc_predicted_miss_ned"] == pytest.approx(
        high_g["igc_predicted_miss_ned"], rel=1e-12
    )
    assert _norm(high_g["accel_cmd_raw_ned"]) / _norm(
        low_g["accel_cmd_raw_ned"]
    ) == pytest.approx(9.5 / 2.5, rel=1e-10)
    assert _assert_catalog_hit(high) < _assert_catalog_hit(low)
    assert _max_position_delta_m(low, high) > 10.0


def test_igc_n_determinism(client: TestClient) -> None:
    _assert_determinism(
        client,
        law="igc",
        key="igc_n",
        value=4.0,
        extra={"igc_angular_accel_max_rad_s2": 50.0},
    )


def test_igc_n_envelope(client: TestClient) -> None:
    lo = _homing_run(client, law="igc", gp={"igc_n": 1.0})
    hi = _homing_run(client, law="igc", gp={"igc_n": 11.0})
    assert lo.status_code == 422 and hi.status_code == 422, (lo.status_code, hi.status_code)
