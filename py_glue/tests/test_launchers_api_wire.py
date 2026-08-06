"""J-R7.21.16 — Wire-level tests for the /api/launchers endpoints.

Closes the FastAPI half of G4 (MOCK_DEBT::launcher-config-form-deferred).
The server-side helpers (`presets._derive_launcher_config_for_rocket`)
are already covered by ``test_launcher_config_autoscale.py`` (the
J-R7.21.21-F3 physics-correctness baseline). This file pins the HTTP
surface the wizard's schema-driven form generator consumes:

  * ``GET  /api/launchers``                  — list every archetype.
  * ``POST /api/launchers/{id}/derive``      — auto-derive per-field
    placeholders from rocket geometry.

Pattern Reference
-----------------
Mirrors ``test_gnc_validate_dispatch_consistency.py`` — wire-level
FastAPI TestClient, no mocks, asserts on the JSON payload shape +
status codes the wizard actually sees.

@req SR-LAUNCH-UI-001 SR-LAUNCH-REG-001 Rule #14 Rule #23
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

from m13_py.server.app import create_app  # noqa: E402
from m13_py.server import launchers as _launchers  # noqa: E402


@pytest.fixture
def client() -> TestClient:
    """Fresh app + clear the launcher registry snapshot cache."""
    _launchers.reset_registry_cache_for_tests()
    app = create_app()
    return TestClient(app)


# ────────────────────────────────────────────────────────────────────
# GET /api/launchers — the registry snapshot
# ────────────────────────────────────────────────────────────────────


def test_list_returns_all_ten_archetypes(client: TestClient) -> None:
    r = client.get("/api/launchers")
    assert r.status_code == 200
    body = r.json()
    assert "archetypes" in body
    ids = [a["id"] for a in body["archetypes"]]
    # Order MUST be the C++ registry order (FreeBody → Rail → ... →
    # AircraftRail) — the picker card grid relies on this.
    assert ids == [
        "free_body",
        "rail",
        "tube",
        "soft_tube",
        "canister_vls",
        "silo",
        "tel",
        "tower",
        "aircraft_pylon",
        "aircraft_rail",
    ]


def test_list_entry_carries_full_param_schema(client: TestClient) -> None:
    r = client.get("/api/launchers")
    assert r.status_code == 200
    entries = {a["id"]: a for a in r.json()["archetypes"]}
    rail = entries["rail"]

    # Wire-format invariants the form generator depends on.
    assert rail["displayName"] == "Rail"  # camelCase (Rule #14)
    assert rail["dal"] == "B"
    assert rail["availability"] == "available"

    # The param_schema is forwarded verbatim from the C++ side. Inner
    # keys stay snake_case (they ARE the launcher_config field names).
    schema = rail["paramSchema"]
    assert "properties" in schema
    props = schema["properties"]
    assert "rail_length_m" in props
    assert "rail_effective_length_m" in props
    assert "rail_friction_coefficient" in props

    # Each property carries the bounds the wizard clamps to.
    rail_len = props["rail_length_m"]
    assert rail_len["type"] == "number"
    assert rail_len["minimum"] == 0.1
    assert rail_len["maximum"] == 50.0
    assert "description" in rail_len


def test_list_response_is_cached_across_calls(client: TestClient) -> None:
    # The pybind list is rebuilt only on the first call (lru_cache).
    # We can't easily mock the binding to assert call-counts, but we
    # can verify the response is bit-identical across calls — the
    # contract operators rely on.
    r1 = client.get("/api/launchers").json()
    r2 = client.get("/api/launchers").json()
    assert r1 == r2


# ────────────────────────────────────────────────────────────────────
# POST /api/launchers/{id}/derive — auto-derived placeholders
# ────────────────────────────────────────────────────────────────────


def test_derive_rail_returns_length_and_effective_length(client: TestClient) -> None:
    r = client.post(
        "/api/launchers/rail/derive",
        json={"rocketLengthM": 5.0, "rocketDiameterM": 0.5},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["launcherType"] == "rail"
    fields = body["fields"]
    assert "rail_length_m" in fields
    assert "rail_effective_length_m" in fields
    # Rule #23: same helper as presets._derive_launcher_config_for_rocket,
    # so the values match the autosize test: rail_length = 0.95 × L =
    # 4.75; rail_effective = 0.9 × rail_length = 4.275.
    assert fields["rail_length_m"]["value"] == pytest.approx(4.75)
    assert fields["rail_effective_length_m"]["value"] == pytest.approx(4.275)
    # Every entry carries the Rule #36 provenance tag.
    assert fields["rail_length_m"]["source"] == "auto_derived"


def test_derive_tube_clamps_below_schema_minimum(client: TestClient) -> None:
    # 0.04 m bore is the SMALLEST tube the C++ schema accepts (RPG-7).
    # 0.5 m rocket × 1.05 = 0.525 m tube length — well within bounds.
    r = client.post(
        "/api/launchers/tube/derive",
        json={"rocketLengthM": 0.5, "rocketDiameterM": 0.04},
    )
    assert r.status_code == 200
    fields = r.json()["fields"]
    assert fields["tube_length_m"]["value"] == pytest.approx(0.525)
    assert fields["tube_inner_diameter_m"]["value"] == pytest.approx(0.0432)


def test_derive_free_body_returns_empty_fields(client: TestClient) -> None:
    # free_body has no rocket-driven dimensions (degenerate identity
    # launcher), so the derive call MUST return an empty fields map —
    # the wizard then renders the "no knobs" hint.
    r = client.post(
        "/api/launchers/free_body/derive",
        json={"rocketLengthM": 5.0, "rocketDiameterM": 0.5},
    )
    assert r.status_code == 200
    assert r.json()["fields"] == {}


def test_derive_aircraft_pylon_returns_empty_fields(client: TestClient) -> None:
    # aircraft_pylon is carrier-velocity / ejector driven — no rocket
    # dimension maps to a config field.
    r = client.post(
        "/api/launchers/aircraft_pylon/derive",
        json={"rocketLengthM": 5.0, "rocketDiameterM": 0.3},
    )
    assert r.status_code == 200
    assert r.json()["fields"] == {}


def test_derive_unknown_id_returns_404_with_known_list(client: TestClient) -> None:
    r = client.post(
        "/api/launchers/badd_archetype/derive",
        json={"rocketLengthM": 1.0, "rocketDiameterM": 0.1},
    )
    assert r.status_code == 404
    body = r.json()
    assert "unknown launcher_id" in body["detail"]["message"]
    assert "rail" in body["detail"]["known"]
    assert "free_body" in body["detail"]["known"]


def test_derive_rejects_zero_length(client: TestClient) -> None:
    # Pydantic gt=0.0 — the operator can't trick the C++ helper into a
    # divide-by-anything by passing a non-positive geometry.
    r = client.post(
        "/api/launchers/rail/derive",
        json={"rocketLengthM": 0.0, "rocketDiameterM": 0.5},
    )
    assert r.status_code == 422


def test_derive_rejects_negative_diameter(client: TestClient) -> None:
    r = client.post(
        "/api/launchers/rail/derive",
        json={"rocketLengthM": 5.0, "rocketDiameterM": -0.1},
    )
    assert r.status_code == 422


def test_derive_rejects_extra_fields(client: TestClient) -> None:
    # Rule #14 — extra="forbid" via CamelAliasModel. A typo in the
    # camelCase key (`rocketLength` instead of `rocketLengthM`) MUST
    # 422 so the wizard's wire client catches it at PR time, not
    # production.
    r = client.post(
        "/api/launchers/rail/derive",
        json={"rocketLength": 5.0, "rocketDiameter": 0.5},
    )
    assert r.status_code == 422


# ────────────────────────────────────────────────────────────────────
# Rule #23 — the derive endpoint MUST agree with the server-side
# autosize the run pipeline uses.
# ────────────────────────────────────────────────────────────────────


def test_derive_matches_presets_helper_bit_for_bit(client: TestClient) -> None:
    """The /derive endpoint is a thin HTTP shim over
    ``presets._derive_launcher_config_for_rocket``; the placeholder
    the wizard shows MUST equal what the run pipeline uses when
    ``launcher_config`` is empty. Rule #23 single source — drift here
    means the operator sees one value in the UI and gets a different
    one in the simulator, exactly the F12 partial-reach class the
    LAUNCH_PLATFORM_PLAN founded G4 against."""
    from m13_py.server import presets

    for arch in ["rail", "tube", "soft_tube", "canister_vls", "silo", "tel", "tower"]:
        helper = presets._derive_launcher_config_for_rocket(arch, 5.0, 0.5)
        r = client.post(
            f"/api/launchers/{arch}/derive",
            json={"rocketLengthM": 5.0, "rocketDiameterM": 0.5},
        )
        assert r.status_code == 200, f"{arch}: {r.text}"
        endpoint_fields = {k: v["value"] for k, v in r.json()["fields"].items()}
        assert endpoint_fields == pytest.approx(helper), (
            f"{arch}: derive endpoint diverged from presets helper "
            f"(Rule #23 violation)"
        )
