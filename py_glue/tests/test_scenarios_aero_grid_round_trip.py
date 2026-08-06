"""J-CAT-SAVE (2026-06-21) — Aero override grid round-trip through scenarios.

Closes Layer 3 of the original 4-layer catalog-override scope:
``browse / edit / SAVE / sim-consume``.

The wizard's "Save edited grid as scenario" trigger on Page 1.5 sends
the current ``vehicle.draft`` (which carries an edited
``aerodynamics.csvGrid`` + ``csvFilename`` after J-CAT-EDIT) through
``POST /api/scenarios``. This test pins the round-trip contract:

  1. POST a ScenarioCreate body whose ``vehicleDraft.aerodynamics``
     carries ``preset='custom-csv'`` + a real ``csvGrid`` (machAxis,
     alphaAxisDeg, ca, cn, cm) + a provenance ``csvFilename`` of
     ``<source>.csv.edited``.
  2. GET the resulting scenario by id and assert the aerodynamics
     block is byte-equal to what we sent — every axis, every cell,
     every name + preset. A regression that DROPS unknown
     aerodynamics keys on the server (e.g. a stricter Pydantic model
     that does not know about `csvGrid`) would silently lose the
     edits and the next ``Open scenario`` would render an empty
     editor while claiming success.
  3. LIST the scenario as a meta entry and confirm the operator sees
     the right name in the library.

The scenarios store (`scenarios._SCENARIOS`) treats ``vehicle_draft`` /
``mission_draft`` / ``gnc_draft`` as opaque pass-through dicts so the
round-trip should preserve any wizard-authored field verbatim — this
test pins that contract for the aero override path specifically.

@req SR-CAT-SAVE-001 Rule #14 Rule #36 Rule #68
"""
from __future__ import annotations

from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app
from m13_py.server import scenarios


@pytest.fixture(autouse=True)
def _reset_scenarios_db():
    scenarios._reset_for_tests()
    yield
    scenarios._reset_for_tests()


@pytest.fixture()
def client() -> TestClient:
    with TestClient(create_app()) as c:
        yield c


def _edited_aero_grid() -> Dict[str, Any]:
    """A 2×2 Mach×α ParsedAeroGrid representing a typical operator edit.

    CN values are intentionally non-default so a round-trip that strips
    or zeroes them surfaces obviously in the assertion message. Shape
    matches `web/src/types/vehicle.ts::ParsedAeroGrid` (camelCase).
    """
    return {
        "machAxis": [0.5, 0.8],
        "alphaAxisDeg": [0.0, 4.0],
        "ca": [[0.30, 0.32], [0.28, 0.31]],
        "cn": [[0.10, 0.99], [0.12, 0.47]],
        "cm": [[-0.05, -0.30], [-0.06, -0.32]],
    }


def _vehicle_draft_with_edited_grid() -> Dict[str, Any]:
    return {
        "name": "Qabthah1 (edited CN)",
        "family": "single_stage_tactical",
        "source": "clone",
        "cloneSource": "Qabthah1",
        "missionClass": "single-stage",
        "frame": {
            "length_m": 1.5,
            "diameter_m": 0.13,
            "finenessRatio": 11.5,
            "wallThicknessMm": 2.0,
        },
        "stages": [
            {
                "index": 1,
                "name": "Booster",
                "finConfig": "X",
                "finCount": 4,
            }
        ],
        "aerodynamics": {
            "preset": "custom-csv",
            "csvFilename": "aero_coeffs.csv.edited",
            "csvGrid": _edited_aero_grid(),
        },
    }


def _scenario_body() -> Dict[str, Any]:
    return {
        "name": "Qabthah1 — aero_coeffs.csv.edited",
        "notes": "J-CAT-SAVE round-trip test",
        "vehicleDraft": _vehicle_draft_with_edited_grid(),
        "missionDraft": {
            "missionType": "ballistic",
            "launchSite": {
                "country": "US",
                "siteName": "Test Range",
                "lat_deg": 32.0,
                "lon_deg": -106.0,
                "alt_m": 1200.0,
            },
            "targetType": "stationary",
            "target": {
                "type": "stationary",
                "lat_deg": 32.5,
                "lon_deg": -106.2,
                "alt_m": 1000.0,
                "facility": "AimPoint-A",
                "radius_m": 100.0,
                "cep_m": 5.0,
                "tot_s": None,
            },
        },
        "gncDraft": {},
    }


class TestEditedGridRoundTrip:
    """POST → GET preserves every cell of the edited aero grid."""

    def test_post_returns_201_with_aero_block_intact(self, client: TestClient):
        r = client.post("/api/scenarios", json=_scenario_body())
        assert r.status_code == 201, r.text
        created = r.json()
        aero = created["vehicleDraft"]["aerodynamics"]
        assert aero["preset"] == "custom-csv"
        assert aero["csvFilename"] == "aero_coeffs.csv.edited"
        # Grid keys + values bit-equal what we sent.
        assert aero["csvGrid"]["machAxis"] == [0.5, 0.8]
        assert aero["csvGrid"]["alphaAxisDeg"] == [0.0, 4.0]
        assert aero["csvGrid"]["cn"][0][1] == pytest.approx(0.99)

    def test_get_by_id_returns_byte_identical_aero_block(self, client: TestClient):
        sid = client.post("/api/scenarios", json=_scenario_body()).json()["id"]
        r = client.get(f"/api/scenarios/{sid}")
        assert r.status_code == 200, r.text
        aero = r.json()["vehicleDraft"]["aerodynamics"]
        original = _vehicle_draft_with_edited_grid()["aerodynamics"]
        assert aero == original, (
            "Aero override block was mutated by the scenarios store — "
            "the next 'Open scenario' would render a different override "
            "than the operator saved (§54 silent-data-loss). "
            f"Expected: {original}; got: {aero}"
        )

    def test_listing_carries_the_operator_name(self, client: TestClient):
        client.post("/api/scenarios", json=_scenario_body())
        listing = client.get("/api/scenarios").json()
        assert any(
            entry["name"] == "Qabthah1 — aero_coeffs.csv.edited"
            for entry in listing
        ), (
            "Saved scenario did not surface in the list with its operator-"
            "authored name — the library card would be useless for finding "
            "the catalog edit."
        )

    def test_two_independent_edits_persist_side_by_side(self, client: TestClient):
        """The operator can save multiple variants of the same catalog
        rocket (e.g. one with CN×2 for stress-test, another with CN×0.5
        for sandbox). Each must persist independently — no
        cross-contamination between scenarios in the store."""
        body_a = _scenario_body()
        body_a["name"] = "Qabthah1 — CN×2"
        body_a["vehicleDraft"]["aerodynamics"]["csvGrid"]["cn"][0][1] = 1.98

        body_b = _scenario_body()
        body_b["name"] = "Qabthah1 — CN×0.5"
        body_b["vehicleDraft"]["aerodynamics"]["csvGrid"]["cn"][0][1] = 0.495

        sid_a = client.post("/api/scenarios", json=body_a).json()["id"]
        sid_b = client.post("/api/scenarios", json=body_b).json()["id"]
        assert sid_a != sid_b

        got_a = client.get(f"/api/scenarios/{sid_a}").json()
        got_b = client.get(f"/api/scenarios/{sid_b}").json()
        cn_a = got_a["vehicleDraft"]["aerodynamics"]["csvGrid"]["cn"][0][1]
        cn_b = got_b["vehicleDraft"]["aerodynamics"]["csvGrid"]["cn"][0][1]
        assert cn_a == pytest.approx(1.98)
        assert cn_b == pytest.approx(0.495)
