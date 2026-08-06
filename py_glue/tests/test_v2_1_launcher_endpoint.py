#!/usr/bin/env python3
"""J-R7.21.14 — Wire-level integration tests for the v2.1 launcher endpoints.

Covers the cross-language schema-parity surface introduced by the J-R7.21.13
schema bump and the J-R7.21.14 Pydantic + TS extensions:

* ``GET  /api/schema/v2``                    — back-compat (returns v2.0).
* ``GET  /api/schema/v2_1_launcher``         — new (returns v2.1).
* ``POST /api/rockets/validate``             — accepts v2.1 docs (launcher_type).
* ``GET  /api/rockets/{id}/properties``      — surfaces launcher_type in LaunchSpec.

The tests exercise the FULL request → server → Pydantic → schema_loader →
JSON Schema validation pipeline (no mocks). Where a test asserts a 422 or
``valid: false`` envelope, it checks that the structured ``error.path``
points to the correct JSON Pointer so the wizard's UI can branch on it.

Locked invariants
-----------------
* The 10-archetype enum is byte-identical across:
    1. The C++ registry order in ``launcher_registrations.cpp``.
    2. The migration tool (``LAUNCHER_ARCHETYPES`` in
       ``tools/migrate_universal_spec_v2_to_v2_1_launcher.py``).
    3. ``schema_loader.LAUNCHER_ARCHETYPES`` (Python SSOT).
    4. ``shared/schemas/universal_spec_v2_1_launcher.json``
       (``launch.launcher_type.enum``).
    5. The Pydantic ``Literal[...]`` in ``rockets.py.LaunchSpec``.
    6. The Pydantic ``Literal[...]`` in ``schemas.py.LaunchModeSpec``.
* v2.0 documents (no launcher_type) still validate cleanly under v2.1.
* Operator-authored unknown launcher_type values are rejected at the
  validate endpoint with an actionable error.path.
* The catalog GET endpoint surfaces the migrated launcher_type for every
  catalog rocket without 500-ing on legacy rockets.

@req SR-LAUNCH-SCHEMA-001 SR-LAUNCH-WIRE-001 SR-LAUNCH-TAX-001
@req Rule #14 (cross-language schema parity)
"""
from __future__ import annotations

import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import create_app  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


# Fixed list of 10 archetypes — frozen here so a typo in the production
# enum is caught by this test (cross-language SSOT guard).
_TEN_ARCHETYPES = (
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
)


def _minimal_valid_v2_1() -> dict:
    """Smallest valid UniversalSpec v2.1 body with a launcher_type."""
    return {
        "schema_version": {"major": 2, "minor": 1},
        "meta": {
            "id": "wire_test_v2_1",
            "display_name": "Wire test v2.1",
            "family": "anti_tank_atgm",
        },
        "geometry": {"length_m": 1.0, "diameter_m": 0.127},
        "stages": [
            {
                "stage_id": "main",
                "propellant": "solid",
                "mass": {"mass_dry_kg": 50.0, "mass_propellant_kg": 30.0},
                "solid": {
                    "thrust_curve_csv": "thrust_curve.csv",
                    "burn_time_s": 5.0,
                    "isp_vacuum_s": 240.0,
                },
            }
        ],
        "launch": {
            "mode": "ground",
            "launcher_type": "soft_tube",
        },
    }


# ---------------------------------------------------------------------------
# 1. GET /api/schema/v2 (back-compat) — still returns v2.0 verbatim.
# ---------------------------------------------------------------------------

class TestSchemaV2BackCompat:
    def test_returns_v2_schema_unchanged(self, client: TestClient) -> None:
        r = client.get("/api/schema/v2")
        assert r.status_code == 200
        body = r.json()
        # The legacy URL must keep returning the strict v2.0 grammar.
        assert body["$id"].endswith("universal_spec_v2.json")
        # v2.0's launch block does NOT define launcher_type.
        launch_props = body["properties"]["launch"]["properties"]
        assert "launcher_type" not in launch_props
        assert "launcher_config" not in launch_props


# ---------------------------------------------------------------------------
# 2. GET /api/schema/v2_1_launcher — new endpoint returns v2.1 with the
#    10-archetype enum + launcher_config bag.
# ---------------------------------------------------------------------------

class TestSchemaV2_1Launcher:
    def test_returns_v2_1_schema(self, client: TestClient) -> None:
        r = client.get("/api/schema/v2_1_launcher")
        assert r.status_code == 200
        body = r.json()
        assert body["$id"].endswith("universal_spec_v2_1_launcher.json")
        assert "v2.1" in body["title"]

    def test_launcher_type_enum_matches_ten_archetypes(
        self, client: TestClient
    ) -> None:
        r = client.get("/api/schema/v2_1_launcher")
        body = r.json()
        enum = tuple(
            body["properties"]["launch"]["properties"]["launcher_type"]["enum"]
        )
        assert enum == _TEN_ARCHETYPES, (
            f"v2.1 schema's launcher_type enum drifted from canonical SSOT. "
            f"Got {enum}, expected {_TEN_ARCHETYPES}."
        )

    def test_launcher_config_is_open_object(self, client: TestClient) -> None:
        r = client.get("/api/schema/v2_1_launcher")
        body = r.json()
        cfg = body["properties"]["launch"]["properties"]["launcher_config"]
        assert cfg["type"] == "object"
        assert cfg["additionalProperties"] is True

    def test_minor_accepts_zero_or_one(self, client: TestClient) -> None:
        r = client.get("/api/schema/v2_1_launcher")
        body = r.json()
        sv = body["properties"]["schema_version"]["properties"]
        assert sv["major"]["const"] == 2
        assert sv["minor"]["minimum"] == 0
        assert sv["minor"]["maximum"] == 1

    def test_response_advertises_cache_control(self, client: TestClient) -> None:
        r = client.get("/api/schema/v2_1_launcher")
        cache = r.headers.get("cache-control", "").lower()
        assert "max-age" in cache


# ---------------------------------------------------------------------------
# 3. POST /api/rockets/validate — every archetype is accepted; unknown
#    archetypes are rejected with an actionable structured error.
# ---------------------------------------------------------------------------

class TestValidateAcceptsArchetypes:
    @pytest.mark.parametrize("archetype", _TEN_ARCHETYPES)
    def test_each_archetype_validates(
        self, client: TestClient, archetype: str
    ) -> None:
        body = _minimal_valid_v2_1()
        body["launch"]["launcher_type"] = archetype
        # J-R7.63 — the validate endpoint now enforces Rule #18 launcher↔family
        # compatibility (derived from meta.family when no explicit list). This
        # test checks SCHEMA acceptance of each archetype, so declare it
        # explicitly applicable (the per-vehicle override) to isolate schema
        # validation from the compat guard — the guard has its own coverage in
        # TestRule18EndpointGuard + test_launcher_applicability.py.
        body["meta"]["applicable_launcher_types"] = [archetype]
        r = client.post("/api/rockets/validate", json=body)
        assert r.status_code == 200, r.text
        envelope = r.json()
        assert envelope["valid"] is True, envelope
        assert envelope["error_count"] == 0
        # Server echoes the post-derived spec so the UI doesn't re-derive.
        assert envelope["spec"]["launch"]["launcher_type"] == archetype

    def test_v2_0_doc_without_launcher_type_still_validates(
        self, client: TestClient
    ) -> None:
        """v2.0 documents pre-dating the migration must still be accepted."""
        body = _minimal_valid_v2_1()
        body["schema_version"]["minor"] = 0
        body["launch"].pop("launcher_type", None)
        r = client.post("/api/rockets/validate", json=body)
        assert r.status_code == 200, r.text
        envelope = r.json()
        assert envelope["valid"] is True
        # Backwards compat — the absent field stays absent.
        assert envelope["spec"]["launch"].get("launcher_type") is None

    def test_launcher_config_open_bag_accepted(
        self, client: TestClient
    ) -> None:
        """Per-archetype launcher_config is a free-form bag (`additionalProperties: true`)."""
        body = _minimal_valid_v2_1()
        body["launch"]["launcher_type"] = "aircraft_rail"
        # J-R7.63 — declare aircraft_rail applicable so the Rule #18 compat
        # guard (now derived from meta.family) doesn't reject this
        # launcher_config-shape test (anti_tank_atgm ≠ aircraft_rail).
        body["meta"]["applicable_launcher_types"] = ["aircraft_rail"]
        body["launch"]["launcher_config"] = {
            # AIM-9 from F-16 LAU-7 — exact field shape doesn't matter to
            # the static schema; the runtime registry validates these.
            "carrier_velocity_m_s": 250.0,
            "rail_length_m": 1.0,
            "bore_diameter_m": 0.127,
            "chamber_pressure_peak_Pa": 1.0e7,
        }
        r = client.post("/api/rockets/validate", json=body)
        assert r.status_code == 200, r.text
        envelope = r.json()
        assert envelope["valid"] is True

    def test_empty_launcher_config_accepted(self, client: TestClient) -> None:
        """Empty bag is acceptable (the runtime registry gets defaults)."""
        body = _minimal_valid_v2_1()
        body["launch"]["launcher_type"] = "free_body"
        body["launch"]["launcher_config"] = {}
        r = client.post("/api/rockets/validate", json=body)
        assert r.status_code == 200
        assert r.json()["valid"] is True


class TestValidateRejectsBadArchetypes:
    def test_unknown_archetype_rejected(self, client: TestClient) -> None:
        body = _minimal_valid_v2_1()
        body["launch"]["launcher_type"] = "warp_drive"
        r = client.post("/api/rockets/validate", json=body)
        assert r.status_code == 200
        envelope = r.json()
        assert envelope["valid"] is False
        assert envelope["error_count"] == 1
        err = envelope["errors"][0]
        # Path tells the UI which field to highlight.
        assert "launch" in err["path"]
        assert "launcher_type" in err["path"]
        # And the message names the rejected value (so the UI can echo it).
        assert "warp_drive" in err["message"]

    def test_minor_two_rejected(self, client: TestClient) -> None:
        """``schema_version.minor: 2`` is beyond the v2.1 grammar."""
        body = _minimal_valid_v2_1()
        body["schema_version"]["minor"] = 2
        r = client.post("/api/rockets/validate", json=body)
        assert r.status_code == 200
        envelope = r.json()
        assert envelope["valid"] is False, envelope

    def test_launcher_config_must_be_object_not_array(
        self, client: TestClient
    ) -> None:
        body = _minimal_valid_v2_1()
        body["launch"]["launcher_config"] = ["not", "an", "object"]
        r = client.post("/api/rockets/validate", json=body)
        assert r.status_code == 200
        envelope = r.json()
        assert envelope["valid"] is False
        assert "launcher_config" in envelope["errors"][0]["path"]


# ---------------------------------------------------------------------------
# 4. Rocket-properties endpoint — every catalog rocket surfaces a valid
#    launcher_type after the J-R7.21.13 migration.
# ---------------------------------------------------------------------------

class TestRocketPropertiesSurfacesLauncherType:
    @pytest.mark.parametrize(
        ("rocket_id", "expected_archetype"),
        [
            # Five published baselines — the same five that anchor the
            # migration tool's smoke tests in
            # `test_migrate_universal_spec_v2_to_v2_1_launcher.py`.
            ("aim9_lite",      "aircraft_rail"),
            ("iskander_lite",  "tel"),
            ("javelin_lite",   "soft_tube"),
            ("patriot_lite",   "canister_vls"),
            ("Qabthah1",       "free_body"),
        ],
    )
    def test_published_baselines_surface_correct_archetype(
        self,
        client: TestClient,
        rocket_id: str,
        expected_archetype: str,
    ) -> None:
        r = client.get(f"/api/rockets/{rocket_id}/properties")
        assert r.status_code == 200, r.text
        body = r.json()
        launch = body.get("launch")
        assert launch is not None, f"{rocket_id} missing launch block"
        assert launch.get("launcher_type") == expected_archetype, (
            f"{rocket_id}: expected {expected_archetype!r}, "
            f"got {launch.get('launcher_type')!r}"
        )

    def test_every_catalog_rocket_has_canonical_archetype(
        self, client: TestClient
    ) -> None:
        """No catalog rocket surfaces a non-canonical launcher_type."""
        r = client.get("/api/rockets")
        assert r.status_code == 200
        catalog = r.json()
        # Catalog has 38 top-level rockets after the J-R7.21.13 migration.
        assert len(catalog) >= 38, len(catalog)
        non_canonical: list[tuple[str, object]] = []
        for entry in catalog:
            rid = entry["id"]
            props = client.get(f"/api/rockets/{rid}/properties")
            assert props.status_code == 200, rid
            launch = props.json().get("launch") or {}
            archetype = launch.get("launcher_type")
            if archetype is not None and archetype not in _TEN_ARCHETYPES:
                non_canonical.append((rid, archetype))
        assert non_canonical == [], non_canonical


# ---------------------------------------------------------------------------
# 5. Cross-language SSOT — the Python LAUNCHER_ARCHETYPES tuple, the JSON
#    schema enum (served by the endpoint), and the migration tool's table
#    are byte-identical.
# ---------------------------------------------------------------------------

class TestCrossLanguageSSOTParity:
    def test_python_constant_matches_endpoint(
        self, client: TestClient
    ) -> None:
        from m13_py.server.schema_loader import LAUNCHER_ARCHETYPES as PY_TUPLE
        r = client.get("/api/schema/v2_1_launcher")
        body = r.json()
        endpoint_enum = tuple(
            body["properties"]["launch"]["properties"]["launcher_type"]["enum"]
        )
        assert tuple(PY_TUPLE) == endpoint_enum == _TEN_ARCHETYPES

    def test_python_constant_matches_migration_tool(self) -> None:
        import importlib.util
        tool_path = (
            ROOT / "tools" / "migrate_universal_spec_v2_to_v2_1_launcher.py"
        )
        spec = importlib.util.spec_from_file_location(
            "_v2_1_migrate_tool", tool_path
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        from m13_py.server.schema_loader import LAUNCHER_ARCHETYPES as PY_TUPLE
        assert tuple(PY_TUPLE) == tuple(module.LAUNCHER_ARCHETYPES)

    def test_pydantic_literal_includes_all_archetypes(self) -> None:
        """The Pydantic LaunchSpec.launcher_type Literal mirrors the SSOT."""
        from m13_py.server.rockets import LaunchSpec
        # In Pydantic v2, model_fields[name].annotation is the runtime type.
        ann = LaunchSpec.model_fields["launcher_type"].annotation
        # Optional[Literal[...10...]] → unwrap Optional + Literal.
        from typing import get_args, get_origin
        import types
        # Optional[X] ≡ Union[X, None] → strip the None.
        origin = get_origin(ann)
        assert origin is not None
        args = [a for a in get_args(ann) if a is not type(None)]
        assert len(args) == 1, args
        literal_type = args[0]
        # get_args on Literal returns the value tuple.
        archetypes_in_literal = get_args(literal_type)
        assert tuple(archetypes_in_literal) == _TEN_ARCHETYPES


# ---------------------------------------------------------------------------
# 6. J-R7.21.19 — Rule #18 endpoint guard
# ---------------------------------------------------------------------------

class TestRule18EndpointGuard:
    """`_validate_launcher_compatibility` cross-field invariant tests.

    Locked invariants:
      * Compatible (launcher_type ∈ applicable) → valid=True.
      * Incompatible → valid=False with `LauncherCompatibilityError`
        and `path = "launch.launcher_type"`.
      * Missing applicable list → no-op (backwards compat for v2.0).
      * Missing launcher_type → no-op (backwards compat for v2.0).
    """

    def _doc(self, launcher_type: str, applicable: list[str] | None) -> dict:
        meta: dict = {
            "id": "wire_test",
            "display_name": "W",
            "family": "air_to_air_short_range",
        }
        if applicable is not None:
            meta["applicable_launcher_types"] = applicable
        return {
            "schema_version": {"major": 2, "minor": 1},
            "meta": meta,
            "geometry": {"length_m": 3.0, "diameter_m": 0.127},
            "stages": [
                {
                    "stage_id": "main",
                    "propellant": "solid",
                    "mass": {"mass_dry_kg": 50.0, "mass_propellant_kg": 30.0},
                    "solid": {
                        "thrust_curve_csv": "thrust_curve.csv",
                        "burn_time_s": 5.0,
                        "isp_vacuum_s": 240.0,
                    },
                }
            ],
            "launch": {
                "mode": "air",
                "altitude_m": 6000,
                "carrier_speed_mps": 250,
                "launcher_type": launcher_type,
            },
        }

    def test_compatible_validates(self, client: TestClient) -> None:
        body = self._doc("aircraft_rail", ["aircraft_rail", "aircraft_pylon"])
        r = client.post("/api/rockets/validate", json=body)
        envelope = r.json()
        assert envelope["valid"] is True, envelope

    def test_incompatible_rejected_with_structured_path(self, client: TestClient) -> None:
        body = self._doc("tower", ["aircraft_rail", "aircraft_pylon"])
        r = client.post("/api/rockets/validate", json=body)
        envelope = r.json()
        assert envelope["valid"] is False
        err = envelope["errors"][0]
        assert err["error_class"] == "LauncherCompatibilityError"
        assert err["path"] == "launch.launcher_type"
        assert "tower" in err["message"]
        # Message names the applicable list so the wizard can echo it.
        assert "aircraft_rail" in err["message"]

    def test_missing_applicable_list_derives_from_family(self, client: TestClient) -> None:
        """J-R7.63 — no explicit applicable list → DERIVE from meta.family.

        Pre-J-R7.63 a missing list skipped the guard entirely (permissive).
        Now the guard derives the applicable set from the family taxonomy SSOT,
        so a family-compatible launcher passes and a family-incompatible one is
        rejected — even without a per-vehicle `applicable_launcher_types`.
        Family here is air_to_air_short_range → {free_body, aircraft_rail,
        aircraft_pylon}.
        """
        # Compatible with the derived family set → valid.
        ok = self._doc("aircraft_rail", None)
        assert client.post("/api/rockets/validate", json=ok).json()["valid"] is True
        # Incompatible with the derived family set → now rejected (the closure).
        bad = self._doc("tower", None)
        envelope = client.post("/api/rockets/validate", json=bad).json()
        assert envelope["valid"] is False
        assert envelope["errors"][0]["error_class"] == "LauncherCompatibilityError"

    def test_missing_launcher_type_skips_guard(self, client: TestClient) -> None:
        body = self._doc("aircraft_rail", ["aircraft_rail"])
        body["launch"].pop("launcher_type")
        r = client.post("/api/rockets/validate", json=body)
        assert r.json()["valid"] is True

    @pytest.mark.parametrize(
        ("chosen", "applicable", "expected_valid"),
        [
            ("aircraft_rail", ["aircraft_rail"], True),
            ("aircraft_rail", ["aircraft_pylon"], False),
            ("aircraft_rail", ["aircraft_rail", "aircraft_pylon"], True),
            ("tower",         ["aircraft_rail", "aircraft_pylon"], False),
            ("free_body",     ["free_body"], True),
        ],
    )
    def test_rule18_truth_table(
        self,
        client: TestClient,
        chosen: str,
        applicable: list[str],
        expected_valid: bool,
    ) -> None:
        body = self._doc(chosen, applicable)
        r = client.post("/api/rockets/validate", json=body)
        assert r.json()["valid"] is expected_valid


# ---------------------------------------------------------------------------
# 7. J-R7.21.19 — Catalog GET surfaces applicable_launcher_types
# ---------------------------------------------------------------------------

class TestCatalogSurfacesApplicableLauncherTypes:
    @pytest.mark.parametrize(
        ("rocket_id", "expected_archetype_in_list"),
        [
            ("aim9_lite",      "aircraft_rail"),
            ("iskander_lite",  "tel"),
            ("javelin_lite",   "soft_tube"),
            ("patriot_lite",   "canister_vls"),
        ],
    )
    def test_each_published_rocket_lists_its_primary(
        self,
        client: TestClient,
        rocket_id: str,
        expected_archetype_in_list: str,
    ) -> None:
        r = client.get(f"/api/rockets/{rocket_id}/properties")
        body = r.json()
        apps = body.get("applicable_launcher_types")
        assert isinstance(apps, list) and len(apps) >= 1, (
            f"{rocket_id} missing applicable_launcher_types"
        )
        assert expected_archetype_in_list in apps


# ---------------------------------------------------------------------------
# 8. Health — the new endpoint plays nicely with the rest of the API.
# ---------------------------------------------------------------------------

def test_health_still_works(client: TestClient) -> None:
    r = client.get("/api/health")
    assert r.status_code == 200
