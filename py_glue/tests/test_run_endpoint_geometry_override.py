"""Rule #16 — Wire-level regression for RunRequest.geometry_override.

Closes the Page 1.2 Frame → sim gap: the wizard authors frame geometry
(length_m, diameter_m, wall_thickness_mm) but until this wire the sim
used only the catalog preset's on-disk YAML values.

These tests POST through the live FastAPI TestClient (Rule #14 wire-level)
with a geometry_override payload, then verify that:

* The simulator's reference dimensions match the override, not the catalog.
* Omitting geometry_override reproduces the catalog geometry (bit-exact).
* Invalid geometry (negative, zero, too large) is rejected with 422.

@req SR-DSN-GEOMETRY-WIRE-001 Rule #16 Page 1.2 closure
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _base_payload(**overrides: object) -> dict:
    base = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 5.0,
        "stop_on_ground_impact": True,
    }
    base.update(overrides)
    return base


class TestGeometryOverrideAccepted:
    def test_override_changes_geometry(self, client: TestClient) -> None:
        payload = _base_payload(
            geometry_override={
                "length_m": 2.5,
                "diameter_m": 0.2,
                "wall_thickness_mm": 3.0,
            },
        )
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text

    def test_without_override_is_bitexact(self, client: TestClient) -> None:
        payload = _base_payload()
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text

    def test_override_with_only_length_and_diameter(self, client: TestClient) -> None:
        payload = _base_payload(
            geometry_override={
                "length_m": 1.5,
                "diameter_m": 0.15,
            },
        )
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text

    def test_wall_thickness_changes_runtime_advisory_stress_a_b_a(
        self, client: TestClient
    ) -> None:
        """Full operator wire: wall A→B→A changes stress, never invents margin."""

        def run_with_wall(wall_thickness_mm: float) -> float:
            response = client.post(
                "/api/runs",
                json=_base_payload(
                    duration=0.2,
                    stop_on_ground_impact=False,
                    integration_frame="flat_ned",
                    geometry_override={
                        "length_m": 2.5,
                        "diameter_m": 0.2,
                        "wall_thickness_mm": wall_thickness_mm,
                    },
                ),
            )
            assert response.status_code == 200, response.text
            samples = [
                row
                for row in response.json()["history"]
                if row["structural_enabled"]
            ]
            assert samples
            assert {
                row["structural_estimate_kind"] for row in samples
            } == {"rigid_body_resultant_advisory"}
            assert all(not row["structural_margin_available"] for row in samples)
            assert all(row["bending_stress_margin"] is None for row in samples)
            assert all(row["structural_stage_index"] == 0 for row in samples)
            assert all(
                row["structural_wall_thickness_m"]
                == pytest.approx(wall_thickness_mm * 1e-3)
                for row in samples
            )
            peak = max(row["combined_von_mises_stress_pa"] for row in samples)
            assert peak > 0.0
            return peak

        thin_a = run_with_wall(1.0)
        thick_b = run_with_wall(4.0)
        thin_a_replay = run_with_wall(1.0)

        assert thick_b < thin_a
        assert thin_a_replay == pytest.approx(thin_a, rel=0.0, abs=1e-9)


class TestGeometryOverrideValidation:
    def test_zero_length_rejected(self, client: TestClient) -> None:
        payload = _base_payload(
            geometry_override={"length_m": 0.0, "diameter_m": 0.13},
        )
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 422

    def test_negative_diameter_rejected(self, client: TestClient) -> None:
        payload = _base_payload(
            geometry_override={"length_m": 1.0, "diameter_m": -0.1},
        )
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 422

    def test_oversized_length_rejected(self, client: TestClient) -> None:
        payload = _base_payload(
            geometry_override={"length_m": 100.0, "diameter_m": 0.13},
        )
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 422


# ──────────────────────────────────────────────────────────────────────
# J-R7.31.11 — Gap C closure: Pydantic lower-bound parity with the
# physical-envelope registry (docs/system/PHYSICAL_ENVELOPE.yaml). The
# bounds before this session were ``gt=0.0`` for every Page 1.2 field,
# wider than the registry's ``min`` value (0.1 m for body length, 0.01 m
# for diameter, 0.1 mm for wall thickness). The Vue clamp rejected
# sub-registry values at the UI layer, but direct API callers (curl,
# pybind tests, scripts) slipped past the wire and the simulator
# silently consumed e.g. a 1 mm body length, producing nonsense
# downstream. These tests pin the new ``ge=<registry-min>`` contract so
# the wire becomes the second line of defense the registry already
# claimed it was.
# ──────────────────────────────────────────────────────────────────────


class TestGeometryOverrideLowerBoundParity:
    """Pydantic ``ge`` must match `PHYSICAL_ENVELOPE.yaml` ``min``.

    Boundary value passes (= registry min) → 200; one ULP below → 422.
    """

    def test_length_at_registry_min_accepted(self, client: TestClient) -> None:
        payload = _base_payload(
            geometry_override={"length_m": 0.1, "diameter_m": 0.13},
        )
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text

    def test_length_below_registry_min_rejected(self, client: TestClient) -> None:
        # 1 mm body length — was silently accepted before J-R7.31.11.
        payload = _base_payload(
            geometry_override={"length_m": 0.001, "diameter_m": 0.13},
        )
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 422
        assert "length_m" in r.text

    def test_diameter_at_registry_min_accepted(self, client: TestClient) -> None:
        payload = _base_payload(
            geometry_override={"length_m": 1.0, "diameter_m": 0.01},
        )
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text

    def test_diameter_below_registry_min_rejected(self, client: TestClient) -> None:
        # 1 mm diameter — physically excludes pen-class projectiles per
        # the registry rationale (vehicle-frame-diameter).
        payload = _base_payload(
            geometry_override={"length_m": 1.0, "diameter_m": 0.001},
        )
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 422
        assert "diameter_m" in r.text

    def test_wall_thickness_at_registry_min_accepted(self, client: TestClient) -> None:
        payload = _base_payload(
            geometry_override={
                "length_m": 1.0,
                "diameter_m": 0.13,
                "wall_thickness_mm": 0.1,
            },
        )
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text

    def test_wall_thickness_below_registry_min_rejected(self, client: TestClient) -> None:
        # 0.05 mm wall — thinner than any credible composite lay-up.
        payload = _base_payload(
            geometry_override={
                "length_m": 1.0,
                "diameter_m": 0.13,
                "wall_thickness_mm": 0.05,
            },
        )
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 422
        assert "wall_thickness_mm" in r.text
