"""J-R7.62 — Rule #16/#13: NavigationParams.ekf_q_diag / ekf_r_diag are now
CONSUMED by the EKF/UKF/CKF/EKF22 backends (process-noise densities →
dt-safe Q=diag(density²)·dt; per-sensor variances → measurement R).

``collect_ekf_tuning_warnings`` now fires ONLY when the diagonals are set on a
NON-Kalman backend (truth / noisy / passthrough), which has no Q/R to tune —
so the operator is not silently ignored (Rule #13). On a Kalman backend the
diagonals are applied (no warning); a wrong length is a 422 from the factory.

Covers the collector unit logic + the live FastAPI wire (Rule #14 — no mock
for the schema seam) + determinism (Rule #20).

@req SR-NAV-WIRE-PARAMS-001 SR-DSN-SANDBOX-WARN-004 Rule #13 Rule #16 Rule #34
"""
from __future__ import annotations

from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from m13_py.server._warnings import collect_ekf_tuning_warnings
from m13_py.server.app import create_app


_RULE = "rule-16-ekf-qr-diag-no-filter"
_FILTER_BACKENDS = ("ekf15", "ekf22", "ukf15", "ckf15")
_NON_FILTER_BACKENDS = ("truth", "noisy", "passthrough", None)


# =============================================================================
# Unit — the collector logic in isolation
# =============================================================================
class TestCollectorLogic:
    def _rules(self, ws: List[Any]) -> List[str]:
        return [w.rule for w in ws]

    @pytest.mark.parametrize("backend", _FILTER_BACKENDS)
    def test_filter_backend_consumes_no_warn(self, backend: str) -> None:
        # Kalman backends consume the diagonals (J-R7.62) → no warning.
        assert collect_ekf_tuning_warnings(
            navigation_backend=backend,
            ekf_q_diag_present=True,
            ekf_r_diag_present=True,
        ) == []

    @pytest.mark.parametrize("backend", _NON_FILTER_BACKENDS)
    def test_non_filter_backend_with_q_warns(self, backend: Any) -> None:
        ws = collect_ekf_tuning_warnings(
            navigation_backend=backend,
            ekf_q_diag_present=True,
            ekf_r_diag_present=False,
        )
        assert len(ws) == 1
        assert ws[0].rule == _RULE
        assert ws[0].severity == "warn"
        assert ws[0].details["reason"] == "ekf_qr_diag_no_filter_backend"
        assert ws[0].details["fields"] == ["ekf_q_diag"]
        assert ws[0].details["navigation_backend"] == backend

    def test_non_filter_both_fields_listed(self) -> None:
        ws = collect_ekf_tuning_warnings(
            navigation_backend="truth",
            ekf_q_diag_present=True,
            ekf_r_diag_present=True,
        )
        assert self._rules(ws) == [_RULE]
        assert ws[0].details["fields"] == ["ekf_q_diag", "ekf_r_diag"]

    def test_neither_set_silent(self) -> None:
        assert collect_ekf_tuning_warnings(
            navigation_backend="truth",
            ekf_q_diag_present=False,
            ekf_r_diag_present=False,
        ) == []

    def test_case_insensitive_filter_backend(self) -> None:
        # EKF15 (upper) still recognised as a filter ⇒ no warning.
        assert collect_ekf_tuning_warnings(
            navigation_backend="EKF15",
            ekf_q_diag_present=True,
            ekf_r_diag_present=False,
        ) == []

    def test_determinism(self) -> None:
        kw = dict(navigation_backend="truth",
                  ekf_q_diag_present=True, ekf_r_diag_present=True)
        a = collect_ekf_tuning_warnings(**kw)
        b = collect_ekf_tuning_warnings(**kw)
        assert [w.model_dump() for w in a] == [w.model_dump() for w in b]


# =============================================================================
# Wire-level — through the live FastAPI TestClient (Rule #14, no schema mock)
# =============================================================================
@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


# Valid 15-state layout: 4 process-noise densities + 3 per-sensor variances.
_Q15 = [0.05, 0.005, 5e-4, 1e-5]
_R15 = [1.0, 0.01, 1.0]


def _payload(**overrides: Any) -> Dict[str, Any]:
    base: Dict[str, Any] = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 1.0,
        "stop_on_ground_impact": True,
        "navigation_backend": "ekf15",
    }
    base.update(overrides)
    return base


def _rules(response_json: Dict[str, Any]) -> List[str]:
    return [w["rule"] for w in response_json.get("warnings", [])]


class TestWireLevel:
    def test_ekf15_valid_q_consumed_no_warn(self, client: TestClient) -> None:
        r = client.post("/api/runs", json=_payload(
            navigation_params={"ekf_q_diag": _Q15, "ekf_r_diag": _R15}))
        assert r.status_code == 200, r.text
        assert _RULE not in _rules(r.json())

    def test_truth_with_q_warns_no_filter(self, client: TestClient) -> None:
        r = client.post("/api/runs", json=_payload(
            navigation_backend="truth",
            navigation_params={"ekf_q_diag": _Q15}))
        assert r.status_code == 200, r.text
        assert _RULE in _rules(r.json())

    def test_ekf15_wrong_q_length_is_422(self, client: TestClient) -> None:
        # 15 entries is the OLD (per-state) layout — now ekf15 wants 4.
        r = client.post("/api/runs", json=_payload(
            navigation_params={"ekf_q_diag": [1e-3] * 15}))
        assert r.status_code == 422, r.text
        assert "ekf_q_diag" in r.text

    def test_ekf22_valid_7q_4r_consumed(self, client: TestClient) -> None:
        r = client.post("/api/runs", json=_payload(
            navigation_backend="ekf22",
            navigation_params={
                # schema requires strictly-positive entries (Rule #12); use a
                # negligible mag_earth_random_walk rather than exactly 0.
                "ekf_q_diag": [0.05, 0.005, 5e-4, 1e-5, 1e-9, 1e-3, 0.01],
                "ekf_r_diag": [1.0, 0.01, 1.0, 10000.0],
            }))
        assert r.status_code == 200, r.text
        assert _RULE not in _rules(r.json())

    def test_no_nav_params_no_warn(self, client: TestClient) -> None:
        r = client.post("/api/runs", json=_payload())
        assert r.status_code == 200, r.text
        assert _RULE not in _rules(r.json())
