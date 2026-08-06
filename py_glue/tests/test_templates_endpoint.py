#!/usr/bin/env python3
"""J-R3.1.5 — Tests for templates registry + ``from_template`` endpoint.

Covers:

* Catalog discovery and shape (``GET /api/templates``)
* Each on-disk template instantiates cleanly with no overrides
  (parametrised — fails the moment any template falls out of v2 sync)
* Override application via deep-merge (incl. nested + list replacement)
* Reject paths: unknown template, override that breaks validation, 404
* ``deep_merge`` unit semantics

@req SR-SCHEMA-001 @req SR-SCHEMA-002 @req SR-SCHEMA-003 @req SR-SCHEMA-004
@req SR-SCHEMA-005 @req SR-SCHEMA-006 @req SR-SCHEMA-007
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import create_app  # noqa: E402
from m13_py.server import templates_registry as tr  # noqa: E402

TEMPLATES_DIR = ROOT / "data" / "templates"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


@pytest.fixture(autouse=True)
def _clear_catalog_cache() -> None:
    # Ensure the catalog reflects the on-disk tree at the start of each test.
    tr._invalidate_catalog_cache()
    yield
    tr._invalidate_catalog_cache()


# ---------------------------------------------------------------------------
# GET /api/templates
# ---------------------------------------------------------------------------

class TestListTemplates:
    def test_returns_all_disk_templates(self, client: TestClient) -> None:
        r = client.get("/api/templates")
        assert r.status_code == 200
        body = r.json()
        assert "templates" in body
        ids = sorted(t["template_id"] for t in body["templates"])
        # Every YAML in data/templates/ (excluding leading-underscore files)
        # must show up.
        on_disk = sorted(
            p.stem for p in TEMPLATES_DIR.glob("*.yaml")
            if not p.name.startswith("_")
        )
        assert ids == on_disk

    def test_each_entry_has_required_fields(self, client: TestClient) -> None:
        body = client.get("/api/templates").json()
        for entry in body["templates"]:
            assert entry["template_id"]
            assert entry["display_name"]
            assert entry["family"]
            # description may be empty but must be a string.
            assert isinstance(entry["description"], str)

    def test_known_template_present(self, client: TestClient) -> None:
        body = client.get("/api/templates").json()
        ids = {t["template_id"] for t in body["templates"]}
        # Sanity: at least one of the stock templates we shipped in R3.1.5.
        assert "single_solid" in ids


# ---------------------------------------------------------------------------
# POST /api/rockets/from_template — happy path
# ---------------------------------------------------------------------------

class TestFromTemplateHappyPath:
    @pytest.mark.parametrize(
        "template_id",
        sorted(p.stem for p in TEMPLATES_DIR.glob("*.yaml")
               if not p.name.startswith("_")),
    )
    def test_each_template_instantiates_cleanly(
        self, client: TestClient, template_id: str
    ) -> None:
        # No overrides → must be a valid v2 spec out of the box.
        r = client.post(
            "/api/rockets/from_template",
            json={"template": template_id},
        )
        assert r.status_code == 200, (
            f"{template_id}: status={r.status_code} body={r.text}"
        )
        body = r.json()
        assert body["valid"] is True, (
            f"{template_id}: valid=False, errors={body['errors']}"
        )
        assert body["spec"] is not None
        assert body["spec"]["schema_version"]["major"] == 2

    def test_override_renames_meta_id(self, client: TestClient) -> None:
        r = client.post(
            "/api/rockets/from_template",
            json={
                "template": "single_solid",
                "overrides": {"meta": {"id": "my_custom_rocket"}},
            },
        )
        assert r.status_code == 200
        spec = r.json()["spec"]
        assert spec["meta"]["id"] == "my_custom_rocket"
        # Other meta fields must be preserved (deep-merge, not replace).
        assert spec["meta"]["display_name"] == "Single-Stage Solid (Generic)"

    def test_override_replaces_lists_atomically(self, client: TestClient) -> None:
        # Overriding `stages` REPLACES the whole list (matches deep_merge spec).
        new_stage = {
            "stage_id": "main",
            "propellant": "solid",
            "mass": {"mass_dry_kg": 5.0, "mass_propellant_kg": 2.0},
            "solid": {"thrust_curve_csv": "thrust_curve.csv", "burn_time_s": 1.0},
        }
        r = client.post(
            "/api/rockets/from_template",
            json={
                "template": "single_solid",
                "overrides": {"stages": [new_stage]},
            },
        )
        assert r.status_code == 200
        body = r.json()
        assert body["valid"] is True
        spec = body["spec"]
        assert len(spec["stages"]) == 1
        assert spec["stages"][0]["mass"]["mass_dry_kg"] == 5.0


# ---------------------------------------------------------------------------
# POST /api/rockets/from_template — reject paths
# ---------------------------------------------------------------------------

class TestFromTemplateRejects:
    def test_unknown_template_returns_404(self, client: TestClient) -> None:
        r = client.post(
            "/api/rockets/from_template",
            json={"template": "no_such_template"},
        )
        assert r.status_code == 404
        assert "no_such_template" in r.json()["detail"]

    def test_override_breaking_validation_yields_structured_error(
        self, client: TestClient
    ) -> None:
        # Override the schema version major to an invalid value.
        r = client.post(
            "/api/rockets/from_template",
            json={
                "template": "single_solid",
                "overrides": {"schema_version": {"major": 1}},
            },
        )
        assert r.status_code == 200
        body = r.json()
        assert body["valid"] is False
        assert body["error_count"] == 1
        assert body["errors"][0]["error_class"] == "SchemaVersionError"

    def test_override_breaking_geometry_yields_jsonschema_error(
        self, client: TestClient
    ) -> None:
        r = client.post(
            "/api/rockets/from_template",
            json={
                "template": "single_solid",
                "overrides": {"geometry": {"diameter_m": -0.5}},  # negative
            },
        )
        body = r.json()
        assert body["valid"] is False
        assert body["errors"][0]["error_class"] == "JsonSchemaError"

    def test_missing_template_field_returns_422(
        self, client: TestClient
    ) -> None:
        # Pydantic auto-rejects missing required field.
        r = client.post("/api/rockets/from_template", json={})
        assert r.status_code == 422


# ---------------------------------------------------------------------------
# deep_merge unit semantics
# ---------------------------------------------------------------------------

class TestDeepMerge:
    def test_dict_recursive_merge(self) -> None:
        base = {"a": {"x": 1, "y": 2}, "b": 3}
        out = tr.deep_merge(base, {"a": {"y": 99}})
        assert out == {"a": {"x": 1, "y": 99}, "b": 3}

    def test_list_replacement_atomic(self) -> None:
        base = {"items": [1, 2, 3]}
        out = tr.deep_merge(base, {"items": [9]})
        assert out == {"items": [9]}

    def test_scalar_replacement(self) -> None:
        base = {"k": "old"}
        out = tr.deep_merge(base, {"k": "new"})
        assert out["k"] == "new"

    def test_does_not_mutate_inputs(self) -> None:
        base = {"a": {"x": 1}}
        overrides = {"a": {"y": 2}}
        tr.deep_merge(base, overrides)
        assert base == {"a": {"x": 1}}, "deep_merge mutated base"
        assert overrides == {"a": {"y": 2}}, "deep_merge mutated overrides"

    def test_override_wins_on_type_change(self) -> None:
        # If override is a different type than base, override replaces.
        base = {"k": [1, 2, 3]}
        out = tr.deep_merge(base, {"k": "string-now"})
        assert out["k"] == "string-now"


# ---------------------------------------------------------------------------
# Health smoke (regression guard)
# ---------------------------------------------------------------------------

def test_health_still_works_with_templates_router(client: TestClient) -> None:
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
