"""J-R7.D1-NOISE-MULT — Wire-level (Rule #14: no schema mock for the
cross-language seam) for ``collect_multiplier_inert_warnings``.

Founded by the user's D1 "Schrödinger backend" audit (2026-06-05). The
unit-level matrix is in ``test_warnings_multiplier_inert.py``; here we
verify the LIVE FastAPI seam: the collector is wired into
``POST /api/runs``, the warning reaches ``RunResponse.warnings[]`` with
the correct rule id + severity, and ``strict_physics_check`` does NOT
escalate it (the cert pipeline must reject only `severity='error'` —
Rule #34 sandbox).

This is the cert-evidence side: the audit log + the operator-facing
warnings[] both pick up the row, so post-flight review can grep the
inert-multiplier history without re-running the simulation.

@req SR-DSN-SANDBOX-WARN-004 Rule #13 Rule #14 Rule #16 Rule #34 Rule #41
"""
from __future__ import annotations

from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


_RULE_NOISY = "rule-16-multiplier-inert-noisy"
_RULE_EKF = "rule-16-multiplier-inert-ekf"
_RULE_TRUTH = "rule-16-multiplier-inert-truth"
_ALL_RULES = (_RULE_NOISY, _RULE_EKF, _RULE_TRUTH)


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _payload(**overrides: Any) -> Dict[str, Any]:
    """Minimal run payload — short duration, deterministic preset, no
    aero/MC noise so the test is fast + bit-exact on every machine."""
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


def _find_multiplier_warning(response_json: Dict[str, Any]) -> Dict[str, Any] | None:
    for w in response_json.get("warnings", []):
        if w["rule"] in _ALL_RULES:
            return w
    return None


# =============================================================================
# Happy paths — every moved slider is consumed by the picked backend
# =============================================================================
class TestSilentWhenAllConsumed:
    def test_noisy_with_imu_consumed_silent(self, client: TestClient) -> None:
        r = client.post("/api/runs", json=_payload(
            navigation_backend="noisy",
            navigation_params={
                "sensor_noise_multipliers": {
                    "imu_accel": 3.0, "imu_gyro": 3.0,
                },
            },
        ))
        assert r.status_code == 200, r.text
        for rule in _ALL_RULES:
            assert rule not in _rules(r.json())

    def test_ekf15_with_baro_consumed_silent(self, client: TestClient) -> None:
        r = client.post("/api/runs", json=_payload(
            navigation_backend="ekf15",
            navigation_params={"sensor_noise_multipliers": {"baro": 5.0}},
        ))
        assert r.status_code == 200, r.text
        for rule in _ALL_RULES:
            assert rule not in _rules(r.json())

    def test_ekf15_with_imu_gps_consumed_silent(self, client: TestClient) -> None:
        r = client.post("/api/runs", json=_payload(
            navigation_backend="ekf15",
            navigation_params={"sensor_noise_multipliers": {
                "imu_accel": 3.0, "imu_gyro": 3.0,
                "gps_pos": 3.0, "gps_vel": 3.0,
            }},
        ))
        assert r.status_code == 200, r.text
        for rule in _ALL_RULES:
            assert rule not in _rules(r.json())

    def test_no_multipliers_silent(self, client: TestClient) -> None:
        r = client.post("/api/runs", json=_payload(navigation_backend="ekf15"))
        assert r.status_code == 200, r.text
        for rule in _ALL_RULES:
            assert rule not in _rules(r.json())


# =============================================================================
# Inert paths — the 3 backend classes × the founding scenarios
# =============================================================================
class TestInertWarningWires:
    def test_noisy_with_baro_warns_inert(self, client: TestClient) -> None:
        r = client.post("/api/runs", json=_payload(
            navigation_backend="noisy",
            navigation_params={"sensor_noise_multipliers": {"baro": 5.0}},
        ))
        assert r.status_code == 200, r.text
        w = _find_multiplier_warning(r.json())
        assert w is not None
        assert w["rule"] == _RULE_NOISY
        assert w["severity"] == "warn"
        assert w["details"]["inert_sliders"] == ["baro"]
        # Recommended fix surfaced for the audit trail.
        assert "ekf15" in w["details"]["recommended_backends"]

    def test_ukf15_with_mag_warns_inert(self, client: TestClient) -> None:
        # UKF15 exposes no magnetometer fusion surface.
        r = client.post("/api/runs", json=_payload(
            navigation_backend="ukf15",
            navigation_params={"sensor_noise_multipliers": {"mag": 5.0}},
        ))
        assert r.status_code == 200, r.text
        w = _find_multiplier_warning(r.json())
        assert w is not None
        assert w["rule"] == _RULE_EKF
        assert w["severity"] == "warn"
        assert w["details"]["inert_sliders"] == ["mag"]
        assert w["details"]["recommended_backends"] == [
            "ekf15", "ekf22", "noisy",
        ]

    def test_ekf22_with_imu_gps_baro_silent(
        self, client: TestClient
    ) -> None:
        r = client.post("/api/runs", json=_payload(
            navigation_backend="ekf22",
            navigation_params={"sensor_noise_multipliers": {
                "imu_accel": 5.0, "imu_gyro": 5.0,
                "gps_pos": 5.0, "gps_vel": 5.0,
                "baro": 5.0,
            }},
        ))
        assert r.status_code == 200, r.text
        for rule in _ALL_RULES:
            assert rule not in _rules(r.json())

    def test_truth_with_anything_warns_all_inert(
        self, client: TestClient
    ) -> None:
        r = client.post("/api/runs", json=_payload(
            navigation_backend="truth",
            navigation_params={"sensor_noise_multipliers": {
                "imu_accel": 5.0, "baro": 5.0,
            }},
        ))
        assert r.status_code == 200, r.text
        w = _find_multiplier_warning(r.json())
        assert w is not None
        assert w["rule"] == _RULE_TRUTH
        assert w["severity"] == "warn"
        # Both sliders inert (truth has no noise model).
        assert "baro" in w["details"]["inert_sliders"]
        assert "imu" in w["details"]["inert_sliders"]

    @pytest.mark.parametrize("backend", ("ekf15", "ekf22", "ukf15", "ckf15"))
    def test_baro_plus_mag_partial_warn(
        self, client: TestClient, backend: str
    ) -> None:
        r = client.post("/api/runs", json=_payload(
            navigation_backend=backend,
            navigation_params={"sensor_noise_multipliers": {
                "baro": 5.0, "mag": 5.0,
            }},
        ))
        assert r.status_code == 200, r.text
        w = _find_multiplier_warning(r.json())
        if backend in {"ekf15", "ekf22"}:
            assert w is None
            for rule in _ALL_RULES:
                assert rule not in _rules(r.json())
        else:
            assert w is not None
            assert w["rule"] == _RULE_EKF
            assert w["details"]["inert_sliders"] == ["mag"]
            assert "baro" in w["details"]["consumed_wire_keys"]


# =============================================================================
# strict_physics_check NON-escalation — the warn severity must NOT 422
# =============================================================================
class TestStrictDoesNotEscalate:
    """Rule #34 sandbox + R7.34 philosophy: a tuning no-op is informational,
    NEVER a flight blocker. `maybe_raise_on_strict` only escalates
    `severity='error'`; this collector emits `warn` so strict mode must
    let the run proceed (and the warning still ships in `warnings[]`).
    """

    def test_strict_with_inert_warn_returns_200(
        self, client: TestClient
    ) -> None:
        r = client.post("/api/runs", json=_payload(
            navigation_backend="noisy",
            strict_physics_check=True,
            navigation_params={"sensor_noise_multipliers": {"baro": 5.0}},
        ))
        # 200 — NOT 422. The warning ships in `warnings[]` instead.
        assert r.status_code == 200, r.text
        body = r.json()
        w = _find_multiplier_warning(body)
        assert w is not None
        assert w["rule"] == _RULE_NOISY
        # The strict caller has the audit row to grep on, but the run did
        # not block (severity='warn' is informational).
        assert w["severity"] == "warn"


# =============================================================================
# Identity multipliers — the operator never moved the slider
# =============================================================================
class TestIdentityIsNoEvent:
    @pytest.mark.parametrize("backend", ("noisy", "ekf15", "truth"))
    def test_all_identity_multipliers_silent(
        self, client: TestClient, backend: str
    ) -> None:
        r = client.post("/api/runs", json=_payload(
            navigation_backend=backend,
            navigation_params={"sensor_noise_multipliers": {
                "imu_accel": 1.0, "imu_gyro": 1.0,
                "gps_pos": 1.0, "gps_vel": 1.0,
                "baro": 1.0, "mag": 1.0,
            }},
        ))
        assert r.status_code == 200, r.text
        for rule in _ALL_RULES:
            assert rule not in _rules(r.json())
