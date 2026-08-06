"""J-R7-ENVELOPE-GAP1 — Wire-level regression for the run-pipeline launch-pitch
physical envelope (RunRequest.launch_pitch_deg + CompileToRunRequest).

Closes ENVELOPE-GAP 1: pre-fix ``RunRequest.launch_pitch_deg`` used
``Field(90.0, ge=-90.0, le=90.0)`` while the missions.LaunchSetupSpec draft
bound (``ge=1.0, le=90.0``) and the Page 2.3 UI ``clampElevationDeg`` [1, 90]
enforced the correct floor. A direct ``POST /api/runs`` could therefore send
``launch_pitch_deg=-30`` (nose into the ground) and the value reached
``app._quat_from_launch_angles`` unguarded — a launch attitude every other
layer rejected. The ``/compile-to-run`` door (``CompileToRunRequest``) was even
looser: ``launch_pitch_deg`` had NO bound at all.

Post-fix both run-pipeline schemas enforce ``[1, 90]`` — matching the new
``run-launch-pitch-deg`` Rule #32 registry entry, the draft-side
``LaunchSetupSpec.elevation_deg`` ([1, 90]), and the UI clamp.

Why no native C++ assertion test here (unlike test_run_endpoint_dt_envelope):
the raw launch angles never cross into C++ on the production path — only the
already-built quaternion does (``_quat_from_launch_angles`` is a Python helper).
This is the accepted-by-design decision recorded in
MOCK_DEBT::launch-geometry-cpp-assertion-pending. The Pydantic wire layer is the
canonical enforcement point for launch geometry, so these wire tests ARE the
complete defense.

@req SR-DSN-LAUNCH-PITCH-ENVELOPE-WIRE-001 Rule #14 Rule #32
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _payload(**overrides: object) -> dict:
    base = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 1.0,        # short — we only care about the envelope, not run quality
        "stop_on_ground_impact": True,
    }
    base.update(overrides)
    return base


# =============================================================================
# In-envelope: canonical launch elevations must succeed
# =============================================================================
class TestLaunchPitchInsideEnvelope:
    def test_default_vertical_90_accepted(self, client: TestClient) -> None:
        # Schema default — vertical TBM/SLV launch.
        r = client.post("/api/runs", json=_payload())
        assert r.status_code == 200, r.text

    def test_artillery_45_accepted(self, client: TestClient) -> None:
        r = client.post("/api/runs", json=_payload(launch_pitch_deg=45.0))
        assert r.status_code == 200, r.text

    def test_lower_boundary_1_accepted(self, client: TestClient) -> None:
        # Exact lower envelope — `ge=1.0` is inclusive (1° above horizontal).
        r = client.post("/api/runs", json=_payload(launch_pitch_deg=1.0))
        assert r.status_code == 200, r.text

    def test_upper_boundary_90_accepted(self, client: TestClient) -> None:
        # Exact upper envelope — `le=90.0` is inclusive.
        r = client.post("/api/runs", json=_payload(launch_pitch_deg=90.0))
        assert r.status_code == 200, r.text


# =============================================================================
# Below envelope: the ENVELOPE-GAP 1 attack vectors must be rejected (422)
# =============================================================================
class TestLaunchPitchBelowEnvelope:
    def test_negative_30_rejected(self, client: TestClient) -> None:
        # The exact gap named in the audit: nose 30° into the ground.
        r = client.post("/api/runs", json=_payload(launch_pitch_deg=-30.0))
        assert r.status_code == 422
        body = r.json()
        assert "detail" in body
        detail_str = str(body["detail"]).lower()
        assert "launch_pitch_deg" in detail_str or "1" in detail_str, body

    def test_zero_degenerate_horizontal_rejected(self, client: TestClient) -> None:
        # elevation 0 = perfectly horizontal ground launch — degenerate IC.
        r = client.post("/api/runs", json=_payload(launch_pitch_deg=0.0))
        assert r.status_code == 422

    def test_just_below_floor_rejected(self, client: TestClient) -> None:
        # Boundary nudge: 1 − epsilon must fail.
        r = client.post("/api/runs", json=_payload(launch_pitch_deg=0.99))
        assert r.status_code == 422

    def test_vertical_down_minus_90_rejected(self, client: TestClient) -> None:
        # The old floor — straight into the ground.
        r = client.post("/api/runs", json=_payload(launch_pitch_deg=-90.0))
        assert r.status_code == 422


# =============================================================================
# Above envelope: over-vertical must be rejected (422)
# =============================================================================
class TestLaunchPitchAboveEnvelope:
    def test_over_vertical_120_rejected(self, client: TestClient) -> None:
        r = client.post("/api/runs", json=_payload(launch_pitch_deg=120.0))
        assert r.status_code == 422

    def test_garbage_1e6_rejected(self, client: TestClient) -> None:
        # The Ariane-501 class: numerically finite, physically impossible.
        r = client.post("/api/runs", json=_payload(launch_pitch_deg=1e6))
        assert r.status_code == 422


# =============================================================================
# The /compile-to-run door (CompileToRunRequest) enforces the same envelope.
# Pre-fix this field had NO bound at all — the looser of the two doors.
#
# Validated at the Pydantic level (the field-level envelope is enforced before
# any GncConfig content is built), asserting the rejection names the
# launch_pitch_deg field — so the test isolates the launch-pitch bound rather
# than relying on the (separately-validated, required) gnc body.
# =============================================================================
class TestCompileToRunLaunchPitchEnvelope:
    @staticmethod
    def _rejects(pitch: float) -> bool:
        import pydantic

        from m13_py.server.gnc import CompileToRunRequest

        try:
            CompileToRunRequest(launch_pitch_deg=pitch)
        except pydantic.ValidationError as exc:
            return any(
                "launch_pitch_deg" in str(err.get("loc", ())) for err in exc.errors()
            )
        return False

    def test_negative_pitch_rejected(self) -> None:
        assert self._rejects(-30.0)

    def test_zero_pitch_rejected(self) -> None:
        assert self._rejects(0.0)

    def test_over_vertical_rejected(self) -> None:
        assert self._rejects(120.0)

    def test_valid_pitch_not_flagged(self) -> None:
        # 45° must NOT be flagged on the launch_pitch_deg field (a `gnc`
        # required-field error may still exist, but not for this field).
        assert not self._rejects(45.0)
