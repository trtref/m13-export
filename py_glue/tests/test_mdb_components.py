#!/usr/bin/env python3
"""R3.15.7 — Tests for MDB component catalog (SR-MDB-008).

Verifies the components: section migration is complete and the catalog
behaves as the single source of truth for board hardware slot identities.

Sections:

  * Schema validity   — every entry has required keys, valid kind / DAL,
                        no component cadence, non-empty srs_refs.
  * Codegen parity    — Python COMPONENTS mirrors MDB.yaml byte-by-byte.
  * Codegen artifacts — ComponentMeta dataclass present in generated module.
  * FastAPI endpoints — list / filter / lookup / 404 / 422 surfaces.
  * Catalog coverage  — ≥ 16 components, every twin.py kind covered.

@req SR-MDB-008 components catalog single source of truth
"""
from __future__ import annotations

import base64
import importlib.util
import os
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))
CODEGEN = ROOT / "tools" / "mdb_codegen.py"

# Auth env (server fixtures pull in app.py).
os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    base64.b64encode(bytes(range(32))).decode("ascii"),
)
os.environ.setdefault(
    "JIHAD_USERS",
    "engineer:engineer:engineer|approver|viewer,"
    "fd:fd:flight_director|approver|engineer|viewer,"
    "viewer:viewer:viewer",
)

from m13_py.mdb import COMPONENTS, ComponentMeta  # noqa: E402


VALID_KINDS = {
    # "fts" REMOVED 2026-05-12 — fire-and-forget tactical scope, no RF
    # uplink (HARDWARE_MASTER_PLAN.md v1.15). Mirror of `tools/mdb_codegen.py
    # ::VALID_COMPONENT_KINDS`.
    "fc", "imu", "gps", "baro", "mag", "pitot",
    "seeker",
    "servo", "pyro",
    "power", "battery", "comms", "storage",
}
VALID_DAL = {"A", "B", "C", "D"}


# ===========================================================================
# Schema validity (codegen-frozen catalog)
# ===========================================================================

class TestSchemaValidity:
    def test_at_least_15_components(self) -> None:
        """R3.15.7 baseline: 15 slot identities.

        The current catalog contains 15 hardware slot identities.
        """
        assert len(COMPONENTS) >= 15, (
            f"Expected ≥15 components, got {len(COMPONENTS)}"
        )

    @pytest.mark.parametrize("comp_id", sorted(COMPONENTS.keys()))
    def test_component_required_fields(self, comp_id: str) -> None:
        c = COMPONENTS[comp_id]
        assert isinstance(c, ComponentMeta)
        assert c.id == comp_id, f"{comp_id}: id mismatch"
        assert c.kind in VALID_KINDS, f"{comp_id}: invalid kind {c.kind!r}"
        assert c.label, f"{comp_id}: empty label"
        assert c.dal in VALID_DAL, f"{comp_id}: invalid DAL {c.dal!r}"
        assert not hasattr(c, "rate_hz"), (
            f"{comp_id}: components.*.rate_hz was retired by "
            "J-PIPELINE.E2E.12.2"
        )
        assert len(c.srs_refs) > 0, f"{comp_id}: empty srs_refs"
        assert c.description_en, f"{comp_id}: empty description_en"
        assert c.description_ar, f"{comp_id}: empty description_ar"

    def test_dal_a_components_include_safety_critical(self) -> None:
        """fc, imu_*, servo, pyro must be DAL A (safety-of-flight)."""
        dal_a = {cid for cid, c in COMPONENTS.items() if c.dal == "A"}
        # Sanity: at least the canonical DAL-A set is present.
        required = {"fc", "imu_primary", "imu_redundant_0", "imu_redundant_1",
                    "servo", "pyro"}
        missing = required - dal_a
        assert not missing, f"DAL A components missing from catalog: {missing}"
        # Negative regression: legacy "fts" MDB component must stay deleted.
        assert "fts" not in COMPONENTS, (
            "`fts` MDB component must remain removed — fire-and-forget tactical, "
            "see HARDWARE_MASTER_PLAN.md v1.15."
        )

    def test_one_component_per_unique_id(self) -> None:
        """Defensive: dataclass is hashable, ensure no key collisions slipped."""
        seen = set()
        for cid, c in COMPONENTS.items():
            assert c.id == cid
            assert c.id not in seen, f"duplicate component id {c.id!r}"
            seen.add(c.id)


# ===========================================================================
# Codegen parity — Python catalog vs MDB.yaml
# ===========================================================================

class TestCodegenParity:
    @pytest.fixture(scope="class")
    def yaml_components(self) -> dict:
        path = ROOT / "docs" / "system" / "MDB.yaml"
        with path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        return data.get("components") or {}

    def test_keys_match(self, yaml_components: dict) -> None:
        assert set(COMPONENTS.keys()) == set(yaml_components.keys())

    @pytest.mark.parametrize("comp_id", sorted(COMPONENTS.keys()))
    def test_per_component_parity(
        self, yaml_components: dict, comp_id: str
    ) -> None:
        py = COMPONENTS[comp_id]
        ym = yaml_components[comp_id]
        assert "rate_hz" not in ym, (
            f"{comp_id}: components.*.rate_hz must stay retired; "
            "use SCHEDULER_RATES.yaml or driver/runtime metadata"
        )
        assert py.kind == ym["kind"]
        assert py.label == ym["label"]
        assert py.dal == ym["dal"]
        assert list(py.srs_refs) == list(ym["srs_refs"])
        assert py.description_en == ym["description_en"]
        assert py.description_ar == ym["description_ar"]

    def test_codegen_rejects_component_rate_hz(self, yaml_components: dict) -> None:
        spec = importlib.util.spec_from_file_location("mdb_codegen", CODEGEN)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)

        data_path = ROOT / "docs" / "system" / "MDB.yaml"
        with data_path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        first_id = sorted(yaml_components.keys())[0]
        data["components"][first_id]["rate_hz"] = 1.0

        with pytest.raises(module.MdbSchemaError, match="must not declare rate_hz"):
            module.validate_mdb(data)


# ===========================================================================
# C++ artifact — header carries the kComponents array
# ===========================================================================

class TestCppHeader:
    @pytest.fixture(scope="class")
    def header_text(self) -> str:
        path = ROOT / "core_cpp" / "include" / "jihad" / "mdb" / "parameters_generated.hpp"
        return path.read_text(encoding="utf-8")

    def test_struct_definition_present(self, header_text: str) -> None:
        assert "struct ComponentMeta {" in header_text

    def test_kcomponents_array_present(self, header_text: str) -> None:
        assert "kComponents" in header_text
        assert f"kComponentCount = {len(COMPONENTS)};" in header_text

    @pytest.mark.parametrize("comp_id", sorted(COMPONENTS.keys()))
    def test_every_id_appears(self, header_text: str, comp_id: str) -> None:
        # The id is emitted as a string literal: "imu_primary",
        assert f'"{comp_id}",' in header_text


# ===========================================================================
# FastAPI endpoint tests
# ===========================================================================

@pytest.fixture(scope="module")
def client():
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from m13_py.server.app import create_app

    return TestClient(create_app())


class TestComponentEndpoints:
    def test_health_includes_component_count(self, client) -> None:
        r = client.get("/api/mdb/health")
        assert r.status_code == 200
        body = r.json()
        assert body["component_count"] == len(COMPONENTS)

    def test_list_components_no_filter(self, client) -> None:
        r = client.get("/api/mdb/components")
        assert r.status_code == 200
        body = r.json()
        assert len(body) == len(COMPONENTS)
        ids = {c["id"] for c in body}
        assert ids == set(COMPONENTS.keys())

    def test_list_components_sorted(self, client) -> None:
        r = client.get("/api/mdb/components")
        assert r.status_code == 200
        ids = [c["id"] for c in r.json()]
        assert ids == sorted(ids), "components endpoint must return sorted ids"

    @pytest.mark.parametrize("kind", sorted(VALID_KINDS))
    def test_filter_by_kind(self, client, kind: str) -> None:
        r = client.get(f"/api/mdb/components?kind={kind}")
        assert r.status_code == 200
        body = r.json()
        expected = sum(1 for c in COMPONENTS.values() if c.kind == kind)
        assert len(body) == expected
        for c in body:
            assert c["kind"] == kind

    def test_filter_by_dal_a(self, client) -> None:
        r = client.get("/api/mdb/components?dal=A")
        assert r.status_code == 200
        body = r.json()
        # fc, 3 IMUs, servo, pyro at minimum (fts REMOVED v1.15).
        assert len(body) >= 6
        for c in body:
            assert c["dal"] == "A"

    def test_filter_by_kind_and_dal(self, client) -> None:
        r = client.get("/api/mdb/components?kind=imu&dal=A")
        assert r.status_code == 200
        body = r.json()
        # 3 IMUs (primary + 2 redundant), all DAL A.
        assert len(body) == 3
        for c in body:
            assert c["kind"] == "imu" and c["dal"] == "A"

    def test_get_component_ok(self, client) -> None:
        r = client.get("/api/mdb/component/imu_primary")
        assert r.status_code == 200
        body = r.json()
        assert body["id"] == "imu_primary"
        assert body["kind"] == "imu"
        assert body["dal"] == "A"
        assert "rate_hz" not in body
        assert "SR-MDB-008" in body["srs_refs"]

    def test_get_component_404(self, client) -> None:
        r = client.get("/api/mdb/component/no_such_slot")
        assert r.status_code == 404
        assert "no_such_slot" in r.json()["detail"]

    def test_filter_invalid_kind_rejected(self, client) -> None:
        r = client.get("/api/mdb/components?kind=alien")
        assert r.status_code == 422  # FastAPI pattern validation

    def test_filter_invalid_dal_rejected(self, client) -> None:
        r = client.get("/api/mdb/components?dal=Z")
        assert r.status_code == 422


# ===========================================================================
# Catalog coverage — every kind that twin.py uses is in the catalog
# ===========================================================================

class TestTwinKindCoverage:
    """The R5.0 hardware twin (`bench/twin.py`) maps driver names to a
    fixed `ComponentKind` enum. Every kind value (except the catch-all
    UNKNOWN + the BUS pseudo-kind) MUST be represented in MDB so the
    twin can eventually source kinds from MDB instead of string-matching.
    """

    @pytest.mark.parametrize("kind", sorted(VALID_KINDS))
    def test_kind_has_at_least_one_component(self, kind: str) -> None:
        present = [cid for cid, c in COMPONENTS.items() if c.kind == kind]
        assert present, f"no component with kind={kind!r} in MDB"
