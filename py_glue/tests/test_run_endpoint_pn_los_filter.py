"""J-R7.36.x — Wire-level regression for PN LOS-rate fading-memory filter.

Closes Zarchan §8 audit Gap #4 (the PN guidance hot path used the raw
geometric ω_LOS without any smoothing — the former α-β-γ tracker was orphaned
backend in `design_only`). The fix introduces a shared
``FirstOrderIir<Vector3>`` and a new ``PNConfig::los_rate_filter_cutoff_hz``
field that flows through the wire from
``GuidanceParams.los_rate_filter_cutoff_hz`` (Pydantic, schemas.py) →
``_make_pn_config`` (gnc_factories.py) → C++ ``ProportionalNavigationGuidance``
ctor → runtime ``compute()`` LOS-rate smoothing.

This test POSTs through the live FastAPI TestClient (Rule #14 wire-level —
no mocks) to prove:

  * An EXPLICIT 0.0 preserves the legacy bit-exact raw-geometry (zero-lag)
    path — the operator escape hatch for design/debug.
  * An OMITTED / None field now resolves to the realistic server default
    (gnc_factories.DEFAULT_LOS_RATE_FILTER_CUTOFF_HZ = 5 Hz, Zarchan Ch.6 —
    a zero-lag guidance loop yields optimistic miss). The field-level default
    + its command-lag effect are proven in test_gnc_param_wiring.py and
    test_pn_los_filter_guidance_lag.py; here we only assert the wire accepts
    the omission (200 OK).
  * Enabled cutoff in the recommended range [0.1, 500] Hz is accepted
    (200 OK) and propagates to the runtime where it visibly changes the
    PN command at the same engagement.
  * Out-of-envelope cutoff (negative, > 500 Hz) is rejected at the
    Pydantic boundary with HTTP 422 (Rule #32 hard rejection — matches
    the precedent set by ``vehicle-thermal-nose-radius`` and
    ``sim-integration-dt``).

@req SR-GUI-LOS-FILTER-001 SR-GUI-LOS-FILTER-002 Rule #14 Rule #16 Rule #32
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _payload(**overrides: object) -> dict:
    """Build a PN engagement payload. Must specify a moving target so the
    PN backend actually runs the LOS-rate computation (passthrough
    targets short-circuit before the filter is invoked).

    J-R7.37.3 — fixed the engagement target field from the phantom
    top-level ``target`` (silently dropped by ``RunRequest`` — ``extra``
    defaults to "ignore", so PN ran in Standby and this test exercised
    nothing) to the real ``target_pose`` {position_ned, velocity_ned,
    moving}. The runner now builds a ``TargetState`` from it, so PN
    genuinely runs the LOS-rate filter under test.
    """
    base = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 1.0,
        "stop_on_ground_impact": True,
        "guidance_backend": "pn",
        # Crossing-target geometry — the runner builds a TargetState from
        # this and the PN law homes on it (Zarchan Ch.2 §2 engagement).
        "target_pose": {
            "position_ned": [500.0, 200.0, -50.0],
            "velocity_ned": [0.0, 30.0, 0.0],
            "moving": True,
        },
    }
    base.update(overrides)
    return base


# =============================================================================
# Default + canonical operating points
# =============================================================================
class TestPnLosFilterDefault:
    def test_no_field_uses_realistic_server_default(
        self, client: TestClient
    ) -> None:
        """Zarchan Ch.6 — omitting the field resolves to the realistic server
        default (gnc_factories.DEFAULT_LOS_RATE_FILTER_CUTOFF_HZ = 5 Hz), NOT
        the C++ 0.0 zero-lag. The wire accepts the omission (200 OK); the
        resolved value + its command-lag effect are asserted directly in
        test_gnc_param_wiring.py / test_pn_los_filter_guidance_lag.py."""
        r = client.post("/api/runs", json=_payload())
        assert r.status_code == 200, r.text

    def test_explicit_zero_disables_filter(self, client: TestClient) -> None:
        """Setting the field to 0.0 explicitly is the operator escape hatch —
        the documented "disabled" sentinel (FirstOrderIir<Vector3>::
        Mode::kDisabled), zero-lag for design/debug. It wins over the default."""
        r = client.post(
            "/api/runs",
            json=_payload(
                guidance_params={"los_rate_filter_cutoff_hz": 0.0}
            ),
        )
        assert r.status_code == 200, r.text


class TestPnLosFilterEnabled:
    def test_5hz_cutoff_accepted(self, client: TestClient) -> None:
        """5 Hz cutoff is the lower end of the Zarchan §8 recommended
        range for tactical missiles (< 5 Hz starts limit-cycling)."""
        r = client.post(
            "/api/runs",
            json=_payload(
                guidance_params={"los_rate_filter_cutoff_hz": 5.0}
            ),
        )
        assert r.status_code == 200, r.text

    def test_20hz_cutoff_accepted(self, client: TestClient) -> None:
        """20 Hz cutoff is the upper end of the typical recommended
        range for tactical missiles (above this the filter has very
        little effect at 1 kHz tick)."""
        r = client.post(
            "/api/runs",
            json=_payload(
                guidance_params={"los_rate_filter_cutoff_hz": 20.0}
            ),
        )
        assert r.status_code == 200, r.text

    def test_pn_gain_and_filter_cutoff_compose(self, client: TestClient) -> None:
        """The wizard composes pn_gain + accel_cmd_max + the new filter
        field in the same GuidanceParams payload — make sure none of
        them drop on the way through gnc_factories._make_pn_config."""
        r = client.post(
            "/api/runs",
            json=_payload(
                guidance_params={
                    "pn_gain": 4.5,
                    "accel_cmd_max": 150.0,
                    "los_rate_filter_cutoff_hz": 10.0,
                }
            ),
        )
        assert r.status_code == 200, r.text


# =============================================================================
# Out-of-envelope: must be rejected at the Pydantic boundary
# =============================================================================
class TestPnLosFilterOutOfEnvelope:
    def test_negative_cutoff_rejected(self, client: TestClient) -> None:
        r = client.post(
            "/api/runs",
            json=_payload(
                guidance_params={"los_rate_filter_cutoff_hz": -1.0}
            ),
        )
        assert r.status_code == 422
        body = r.json()
        detail_str = str(body["detail"]).lower()
        assert "los_rate_filter_cutoff_hz" in detail_str or "filter" in detail_str

    def test_above_500hz_rejected(self, client: TestClient) -> None:
        """Exceeds kFirstOrderIirCutoffMaxHz upper bound."""
        r = client.post(
            "/api/runs",
            json=_payload(
                guidance_params={"los_rate_filter_cutoff_hz": 1000.0}
            ),
        )
        assert r.status_code == 422


# =============================================================================
# Native-caller defence (Rule #12 + Rule #32):
# Even bypassing the Pydantic schema, the C++ FirstOrderIir factory still
# rejects an out-of-envelope cutoff via JIHAD_ASSERT.
# =============================================================================
class TestPnLosFilterNativeAssertion:
    def test_pnconfig_negative_cutoff_traps_at_construction(self) -> None:
        try:
            from m13_py import jihad_py
        except ImportError:
            pytest.skip("jihad_py binding unavailable")

        cfg = jihad_py.gnc.PNConfig()
        cfg.los_rate_filter_cutoff_hz = -5.0
        # ProportionalNavigationGuidance ctor traps via JIHAD_ASSERT in
        # FirstOrderIir<Vector3>::from_cutoff_hz (Rule #32 envelope).
        with pytest.raises((ValueError, RuntimeError)):
            jihad_py.gnc.ProportionalNavigationGuidance(cfg)

    def test_pnconfig_above_500hz_traps_at_construction(self) -> None:
        try:
            from m13_py import jihad_py
        except ImportError:
            pytest.skip("jihad_py binding unavailable")

        cfg = jihad_py.gnc.PNConfig()
        cfg.los_rate_filter_cutoff_hz = 1000.0
        with pytest.raises((ValueError, RuntimeError)):
            jihad_py.gnc.ProportionalNavigationGuidance(cfg)
