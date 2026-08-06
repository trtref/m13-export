#!/usr/bin/env python3
"""R3.15.6 — Tests for MDB algorithm catalog migration.

Verifies the algorithms_meta.py → MDB.yaml migration is complete and
behaviour-preserving:

* Schema validity (every algorithm has the required keys, valid kinds,
  valid availability — vaporware policy enforced)
* Catalog parity (every gnc.yaml enum value has an MDB algorithm)
* algorithms_meta endpoint behaves identically to pre-migration
* /api/mdb/algorithms endpoint exposes the catalog directly

@req SR-MDB-007 algorithm catalog moved to MDB.yaml
@req SR-UX-100  Every backend entry surfaces an explicit availability
@req SR-GNC-007 Backends advertised in the UI must be backed by C++
"""
from __future__ import annotations

import base64
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

# Auth env (some tests pull in app.py which expects these).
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

from m13_py.mdb import ALGORITHMS, AlgorithmMeta  # noqa: E402
from m13_py.server.algorithms_meta import (  # noqa: E402
    all_kinds,
    get_catalog,
)


VALID_KINDS = {"guidance", "control", "navigation", "allocation"}
VALID_AVAILABILITY_RUNTIME = {"available", "beta", "experimental", "deprecated"}
VALID_DAL = {"A", "B", "C", "D"}


# ===========================================================================
# Schema validity (codegen-frozen catalog)
# ===========================================================================

class TestSchemaValidity:
    def test_at_least_31_algorithms(self) -> None:
        # R3.15.6 baseline: 14 guidance + 8 control + 5 navigation + 4 allocation = 31
        assert len(ALGORITHMS) >= 31, f"Expected ≥31 algorithms, got {len(ALGORITHMS)}"

    @pytest.mark.parametrize("algo_id", sorted(ALGORITHMS.keys()))
    def test_algorithm_required_fields(self, algo_id: str) -> None:
        a = ALGORITHMS[algo_id]
        assert isinstance(a, AlgorithmMeta)
        assert a.id == algo_id
        assert a.kind in VALID_KINDS, f"{algo_id}: invalid kind {a.kind!r}"
        assert a.label, f"{algo_id}: empty label"
        assert a.availability in VALID_AVAILABILITY_RUNTIME, (
            f"{algo_id}: invalid availability {a.availability!r}"
        )
        assert a.dal in VALID_DAL, f"{algo_id}: invalid DAL {a.dal!r}"
        assert len(a.srs_refs) > 0, f"{algo_id}: empty srs_refs"
        assert a.description_en, f"{algo_id}: empty description_en"

    def test_no_unavailable_in_catalog(self) -> None:
        """Vaporware policy (.windsurfrules Rule #1, VAPORWARE_AUDIT §7).

        ``unavailable`` is BANNED at the codegen schema validator level,
        so any algorithm in the runtime catalog is guaranteed to have a
        live backend.
        """
        for algo_id, a in ALGORITHMS.items():
            assert a.availability != "unavailable", (
                f"{algo_id}: 'unavailable' must be removed, not shipped"
            )

    def test_guidance_phases_subset(self) -> None:
        """Guidance phases are drawn from a finite domain."""
        valid_phases = {"boost", "coast", "terminal"}
        for algo_id, a in ALGORITHMS.items():
            if a.kind == "guidance":
                # Empty list is permitted but discouraged.
                for ph in a.phases:
                    assert ph in valid_phases, (
                        f"{algo_id}: phase {ph!r} not in {sorted(valid_phases)}"
                    )

    def test_non_guidance_phases_empty(self) -> None:
        """control/navigation/allocation have no phase concept."""
        for algo_id, a in ALGORITHMS.items():
            if a.kind != "guidance":
                assert len(a.phases) == 0, (
                    f"{algo_id}: non-guidance algorithm must have empty phases"
                )


# ===========================================================================
# Migration parity — algorithms_meta.py adapter behaves like the old code
# ===========================================================================

class TestAlgorithmsMetaAdapter:
    def test_all_kinds_unchanged(self) -> None:
        assert set(all_kinds()) == VALID_KINDS

    def test_get_catalog_rejects_unknown(self) -> None:
        with pytest.raises(KeyError):
            get_catalog("not-a-kind")

    @pytest.mark.parametrize("kind", sorted(VALID_KINDS))
    def test_each_kind_has_entries(self, kind: str) -> None:
        cat = get_catalog(kind)
        assert len(cat) > 0, f"{kind} catalog must not be empty"
        # Every entry projects from MDB cleanly
        for entry in cat:
            assert entry.value
            assert entry.label
            assert entry.availability in VALID_AVAILABILITY_RUNTIME
            assert isinstance(entry.phases, list)

    def test_every_mdb_algorithm_in_correct_kind_catalog(self) -> None:
        """Every MDB algorithm appears in its kind's catalog (exact membership)."""
        catalogs = {kind: {e.value for e in get_catalog(kind)} for kind in VALID_KINDS}
        for algo_id, a in ALGORITHMS.items():
            assert algo_id in catalogs[a.kind], (
                f"MDB algorithm {algo_id!r} of kind {a.kind!r} missing "
                f"from get_catalog({a.kind!r})"
            )
        # And inversely, every catalog entry must come from MDB
        all_catalog_values: set[str] = set()
        for vs in catalogs.values():
            all_catalog_values.update(vs)
        assert all_catalog_values == set(ALGORITHMS.keys())

    def test_label_round_trip_exact(self) -> None:
        """label, availability, phases project verbatim from MDB."""
        for algo_id, a in ALGORITHMS.items():
            cat = get_catalog(a.kind)
            entry = next(e for e in cat if e.value == algo_id)
            assert entry.label == a.label
            assert entry.availability == a.availability
            assert entry.phases == list(a.phases)

    def test_no_lyapunov_or_kappa_in_guidance(self) -> None:
        """Vaporware tokens removed in J-R3.0.1 must not reappear."""
        guidance = {e.value for e in get_catalog("guidance")}
        for token in ("lyapunov", "kappa"):
            assert token not in guidance


# ===========================================================================
# Enum parity — gnc.yaml ↔ MDB algorithms
# ===========================================================================

class TestEnumParity:
    """gnc.yaml is the canonical id source. MDB must mirror it.

    If a new backend is added to gnc.yaml, ``mdb_codegen.py --check`` must
    fail until the corresponding MDB entry is added — that prevents drift.
    """

    def _ids_for_kind(self, kind: str) -> set[str]:
        from typing import get_args

        from m13_py.server.gnc_config import (
            AllocationBackend,
            ControlBackend,
            GuidanceBackend,
            NavigationBackend,
        )

        mapping = {
            "guidance": GuidanceBackend,
            "control": ControlBackend,
            "navigation": NavigationBackend,
            "allocation": AllocationBackend,
        }
        return set(get_args(mapping[kind]))

    @pytest.mark.parametrize("kind", sorted(VALID_KINDS))
    def test_mdb_matches_enum_for_kind(self, kind: str) -> None:
        enum_ids = self._ids_for_kind(kind)
        mdb_ids = {aid for aid, a in ALGORITHMS.items() if a.kind == kind}
        assert mdb_ids == enum_ids, (
            f"{kind} drift:\n"
            f"  only-in-MDB={mdb_ids - enum_ids}\n"
            f"  only-in-enum={enum_ids - mdb_ids}"
        )


# ===========================================================================
# FastAPI endpoint tests
# ===========================================================================

@pytest.fixture(scope="module")
def client():
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from m13_py.server.app import create_app

    return TestClient(create_app())


class TestAlgorithmEndpoints:
    def test_health_includes_algorithm_count(self, client) -> None:
        r = client.get("/api/mdb/health")
        assert r.status_code == 200
        body = r.json()
        assert body["algorithm_count"] == len(ALGORITHMS)

    def test_list_algorithms_no_filter(self, client) -> None:
        r = client.get("/api/mdb/algorithms")
        assert r.status_code == 200
        body = r.json()
        assert len(body) == len(ALGORITHMS)
        ids = {a["id"] for a in body}
        assert ids == set(ALGORITHMS.keys())

    @pytest.mark.parametrize("kind", sorted(VALID_KINDS))
    def test_filter_by_kind(self, client, kind: str) -> None:
        r = client.get(f"/api/mdb/algorithms?kind={kind}")
        assert r.status_code == 200
        body = r.json()
        for a in body:
            assert a["kind"] == kind
        # Cross-check count
        expected = sum(1 for x in ALGORITHMS.values() if x.kind == kind)
        assert len(body) == expected

    def test_filter_by_dal(self, client) -> None:
        r = client.get("/api/mdb/algorithms?dal=B")
        assert r.status_code == 200
        body = r.json()
        for a in body:
            assert a["dal"] == "B"

    def test_filter_by_availability(self, client) -> None:
        r = client.get("/api/mdb/algorithms?availability=beta")
        assert r.status_code == 200
        body = r.json()
        for a in body:
            assert a["availability"] == "beta"

    def test_get_algorithm_ok(self, client) -> None:
        r = client.get("/api/mdb/algorithm/ekf15")
        assert r.status_code == 200
        body = r.json()
        assert body["id"] == "ekf15"
        assert body["kind"] == "navigation"
        assert body["dal"] == "B"

    def test_get_algorithm_404(self, client) -> None:
        r = client.get("/api/mdb/algorithm/no_such_thing")
        assert r.status_code == 404

    def test_filter_invalid_kind_rejected(self, client) -> None:
        r = client.get("/api/mdb/algorithms?kind=nope")
        assert r.status_code == 422  # FastAPI pattern validation

    def test_legacy_endpoint_still_works(self, client) -> None:
        """The pre-migration ``/api/gnc/backends/{kind}`` endpoint stays alive."""
        for kind in VALID_KINDS:
            r = client.get(f"/api/gnc/backends/{kind}")
            assert r.status_code == 200
            assert len(r.json()) > 0
