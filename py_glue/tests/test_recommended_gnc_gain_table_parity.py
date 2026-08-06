#!/usr/bin/env python3
"""J-GS.2.1 + J-GS.2.2 — ``RecommendedGnc.control_gain_table`` schema parity.

Locks the Rule #14 cross-language contract for the additive
``control_gain_table`` block on ``RecommendedGnc``:

1. Backward compat — an old payload that carries no ``control_gain_table``
   still validates and round-trips (Rule #24 — pre-J-GS rockets stay
   bit-exact through the API).
2. ``GainTableRef`` minimum payload — the two required scalars
   (``controller_kind`` + ``path``) suffice; the rest take their schema
   defaults.
3. ``GainTableRef`` full payload — every field round-trips losslessly
   (snake_case wire shape matches the TS interface in
   ``web/src/types/gnc.ts`` field-for-field — the Rule #14 parity anchor).
4. ``RecommendedGnc`` with a fully-specified gain table — the parent
   model honours the additive optional field.
5. Loader (``_build_gain_table_ref``) parses the nested YAML block and is
   permissive on garbage (mirrors ``_build_stability`` /
   ``_build_recommended_gnc``).
6. Loader (``_build_recommended_gnc``) populates ``control_gain_table``
   from the YAML so the SSOT path agrees with ``model_validate``
   (Rule #16 — the field reaches its consumer).
7. ``GET /api/rockets/{id}/recommended-gnc`` serves the block end-to-end
   (FastAPI TestClient — NO mock; the contract that crosses the wire
   on the live route).
8. Honesty surface (Rule #38) — ``success_count`` / ``failure_count`` are
   never hidden when the block reports failed anchors.

@req SR-GNC-RECOMMEND-SCHEMA-001 SR-GS-GAIN-TABLE-SCHEMA-001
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
from m13_py.server import rockets as rockets_mod  # noqa: E402
from m13_py.server.rockets import (  # noqa: E402
    GainTableDesignParams,
    GainTableRef,
    RecommendedGnc,
    _build_gain_table_design_params,
    _build_gain_table_ref,
    _build_recommended_gnc,
)


# Canonical snake_case wire contract for ``GainTableRef`` — MUST stay
# identical to the TS interface ``GainTableRef`` in
# ``web/src/types/gnc.ts`` (Rule #14 parity anchor).
_EXPECTED_GAIN_TABLE_FIELDS = {
    "schema_version",
    "controller_kind",
    "path",
    "json_sidecar_path",
    "mach_axis",
    "altitude_axis_m",
    "mach_count",
    "altitude_count",
    "anchor_count",
    "success_count",
    "failure_count",
    "runtime_default",
    "runtime_default_reason",
    "design_params",
    "sha256",
    "derived",
    "derived_at",
    "derived_by",
    "derived_from",
}

# Canonical snake_case wire contract for ``RecommendedGnc`` — extended in
# J-GS.2.1 with the ``control_gain_table`` field (additive Rule #24). MUST
# stay identical to the TS interface field-for-field.
_EXPECTED_RECOMMENDED_GNC_FIELDS = {
    "derived",
    "derived_at",
    "derived_by",
    "status",
    "navigation",
    "control",
    "allocation",
    "guidance",
    "engagement",
    "acceptance",
    "navigation_tuning",
    "guidance_tuning",
    "control_gain_table",
    "actuator_model",
    "control_tuning",
    "control_tuning_contract",
}

_FULL_GAIN_TABLE_BLOCK = {
    "schema_version": 1,
    "controller_kind": "lqr",
    "path": "gain_table.bin",
    "json_sidecar_path": "gain_table.json",
    "mach_axis": [0.5, 1.0, 2.0],
    "altitude_axis_m": [0.0, 10000.0],
    "mach_count": 3,
    "altitude_count": 2,
    "anchor_count": 6,
    "success_count": 6,
    "failure_count": 0,
    "runtime_default": "static",
    "runtime_default_reason": "acceptance verified on static gains",
    "design_params": {
        "q_attitude": 2.0,
        "q_rate": 0.1,
        "r_scale": 1.0,
        "dt": 0.005,
        "delta_max_deg": 15.0,
        "include_aero_stiffness": True,
    },
    "sha256": "abc123def456",
    "derived": True,
    "derived_at": "2026-06-02T00:00:00Z",
    "derived_by": "tools/build_gain_schedule.py",
    "derived_from": [
        "web/public/data/rocket_models/Qabthah1/aero_coeffs.csv",
        "web/public/data/rocket_models/Qabthah1/thrust_curve.csv",
    ],
}


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module", autouse=True)
def _flush_caches() -> None:
    rockets_mod._invalidate_cache()
    yield
    rockets_mod._invalidate_cache()


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


# ---------------------------------------------------------------------------
# 1. Backward compatibility — Rule #24 additive
# ---------------------------------------------------------------------------

def test_recommended_gnc_backward_compat_without_gain_table() -> None:
    """Old payloads (no ``control_gain_table``) still validate.

    Rule #24 — the J-GS.2.1 extension is purely additive; every pre-J-GS
    catalog rocket that lacks the block must continue to round-trip with
    ``control_gain_table is None``.
    """
    payload = {
        "derived": True,
        "control": "three-loop",
        "status": "pass",
    }
    rec = RecommendedGnc.model_validate(payload)
    assert rec.control == "three-loop"
    assert rec.status == "pass"
    assert rec.control_gain_table is None

    # And the wire-shape contract still carries the new key (as null) so the
    # TS side sees a stable schema (Rule #14 — no key disappears under us).
    dumped = rec.model_dump()
    assert set(dumped.keys()) == _EXPECTED_RECOMMENDED_GNC_FIELDS
    assert dumped["control_gain_table"] is None


# ---------------------------------------------------------------------------
# 2 + 3. GainTableRef shape — minimum + full round-trip
# ---------------------------------------------------------------------------

def test_gain_table_ref_minimum_payload() -> None:
    """The two required scalars (``controller_kind`` + ``path``) suffice."""
    ref = GainTableRef.model_validate(
        {"controller_kind": "lqr", "path": "gain_table.bin"}
    )
    assert ref.controller_kind == "lqr"
    assert ref.path == "gain_table.bin"
    # Schema defaults are stable + honest (no fabricated counts).
    assert ref.schema_version == 1
    assert ref.mach_axis == []
    assert ref.altitude_axis_m == []
    assert ref.mach_count == 0
    assert ref.altitude_count == 0
    assert ref.anchor_count == 0
    assert ref.success_count == 0
    assert ref.failure_count == 0
    assert ref.design_params is None
    assert ref.sha256 is None
    assert ref.derived is False
    assert ref.derived_at is None
    assert ref.derived_by is None
    assert ref.derived_from == []


def test_gain_table_ref_full_round_trip() -> None:
    """Every field of a fully-specified block round-trips losslessly."""
    ref = GainTableRef.model_validate(_FULL_GAIN_TABLE_BLOCK)

    # Top-level scalars.
    assert ref.schema_version == 1
    assert ref.controller_kind == "lqr"
    assert ref.path == "gain_table.bin"
    assert ref.json_sidecar_path == "gain_table.json"
    assert ref.mach_axis == [0.5, 1.0, 2.0]
    assert ref.altitude_axis_m == [0.0, 10000.0]
    assert ref.mach_count == 3
    assert ref.altitude_count == 2
    assert ref.anchor_count == 6
    # Honesty (Rule #38): both counts surfaced.
    assert ref.success_count == 6
    assert ref.failure_count == 0
    assert ref.runtime_default == "static"
    assert ref.runtime_default_reason == "acceptance verified on static gains"
    # Nested design parameters parsed into the typed model.
    assert isinstance(ref.design_params, GainTableDesignParams)
    assert ref.design_params.q_attitude == pytest.approx(2.0)
    assert ref.design_params.q_rate == pytest.approx(0.1)
    assert ref.design_params.include_aero_stiffness is True
    # Provenance (Rule #18 / #20).
    assert ref.sha256 == "abc123def456"
    assert ref.derived is True
    assert ref.derived_at == "2026-06-02T00:00:00Z"
    assert ref.derived_by == "tools/build_gain_schedule.py"
    assert ref.derived_from == [
        "web/public/data/rocket_models/Qabthah1/aero_coeffs.csv",
        "web/public/data/rocket_models/Qabthah1/thrust_curve.csv",
    ]

    # Round-trip: dump → re-validate → structurally equal.
    dumped = ref.model_dump(mode="json", exclude_none=False)
    again = GainTableRef.model_validate(dumped)
    assert again == ref

    # Wire contract: the on-the-wire field names are pure snake_case + match
    # the TS interface field-for-field (Rule #14 parity anchor).
    assert set(dumped.keys()) == _EXPECTED_GAIN_TABLE_FIELDS


def test_gain_table_ref_honesty_surfaces_failures() -> None:
    """``success_count`` + ``failure_count`` are never hidden (Rule #38).

    A table that ships with 4/6 anchors failing is NOT silently demoted to
    "absent" — the ref carries both numbers so the wizard / Verify-stage
    badge can warn the operator explicitly.
    """
    ref = GainTableRef.model_validate(
        {
            "controller_kind": "lqr",
            "path": "gain_table.bin",
            "anchor_count": 6,
            "success_count": 2,
            "failure_count": 4,
        }
    )
    assert ref.success_count == 2
    assert ref.failure_count == 4
    assert ref.runtime_default is None
    assert ref.success_count + ref.failure_count == ref.anchor_count


# ---------------------------------------------------------------------------
# 4. RecommendedGnc with a full gain table block
# ---------------------------------------------------------------------------

def test_recommended_gnc_with_gain_table_full() -> None:
    """The parent model honours the additive optional field."""
    payload = {
        "derived": True,
        "control": "lqr",
        "control_gain_table": _FULL_GAIN_TABLE_BLOCK,
    }
    rec = RecommendedGnc.model_validate(payload)
    assert rec.control_gain_table is not None
    assert isinstance(rec.control_gain_table, GainTableRef)
    assert rec.control_gain_table.controller_kind == "lqr"
    assert rec.control_gain_table.mach_count == 3

    # Round-trip preserves the block.
    again = RecommendedGnc.model_validate(rec.model_dump())
    assert again == rec
    assert again.control_gain_table is not None
    assert again.control_gain_table.derived is True


# ---------------------------------------------------------------------------
# 5. Loader — _build_gain_table_ref permissiveness
# ---------------------------------------------------------------------------

def test_build_gain_table_ref_parses_full_block() -> None:
    """The loader builds the full nested model from a dict."""
    ref = _build_gain_table_ref(_FULL_GAIN_TABLE_BLOCK)
    assert ref is not None
    assert ref.controller_kind == "lqr"
    assert ref.path == "gain_table.bin"
    assert ref.mach_count == 3
    assert ref.runtime_default == "static"
    assert ref.design_params is not None
    assert ref.design_params.q_attitude == pytest.approx(2.0)
    assert ref.derived is True
    assert ref.derived_from == [
        "web/public/data/rocket_models/Qabthah1/aero_coeffs.csv",
        "web/public/data/rocket_models/Qabthah1/thrust_curve.csv",
    ]


def test_build_gain_table_ref_permissive_on_garbage() -> None:
    """Absent / malformed input drops to ``None`` (mirrors ``_build_stability``).

    Rule #36 — the loader emits an HONEST absence rather than a half-built
    GainTableRef the UI would render as "ready" with empty fields.
    """
    # Non-mapping inputs → None.
    assert _build_gain_table_ref(None) is None
    assert _build_gain_table_ref("not-a-dict") is None
    assert _build_gain_table_ref([1, 2, 3]) is None

    # Missing the two required scalars (controller_kind + path) → None,
    # NOT a half-built ref with empty strings.
    assert _build_gain_table_ref({"mach_axis": [0.5]}) is None
    assert _build_gain_table_ref({"controller_kind": "lqr"}) is None
    assert _build_gain_table_ref({"path": "gain_table.bin"}) is None

    # A malformed design_params sub-block drops to None rather than raising;
    # the rest of the manifest still parses.
    ref = _build_gain_table_ref(
        {
            "controller_kind": "lqr",
            "path": "gain_table.bin",
            "design_params": "garbage",
        }
    )
    assert ref is not None
    assert ref.design_params is None

    # derived_from mixed with non-string garbage drops the non-strings.
    ref2 = _build_gain_table_ref(
        {
            "controller_kind": "lqr",
            "path": "gain_table.bin",
            "derived_from": ["aero.csv", 42, None, "thrust.csv", ""],
        }
    )
    assert ref2 is not None
    assert ref2.derived_from == ["aero.csv", "thrust.csv"]


def test_build_gain_table_design_params_permissive_on_garbage() -> None:
    """``_build_gain_table_design_params`` mirrors the same defensive policy."""
    assert _build_gain_table_design_params(None) is None
    assert _build_gain_table_design_params("garbage") is None
    # Non-numeric scalars drop to None per-field; the model still builds.
    params = _build_gain_table_design_params(
        {"q_attitude": "not-a-number", "q_rate": 0.1}
    )
    assert params is not None
    assert params.q_attitude is None
    assert params.q_rate == pytest.approx(0.1)


# ---------------------------------------------------------------------------
# 6. Loader — _build_recommended_gnc populates control_gain_table
# ---------------------------------------------------------------------------

def test_build_recommended_gnc_populates_gain_table() -> None:
    """The SSOT loader path agrees with ``model_validate``.

    Rule #16 — the YAML→model path must populate ``control_gain_table``;
    otherwise a tool that writes the block to disk would have its data
    silently dropped by the API loader (a runtime-reach gap that ``model_validate``
    alone would not catch).
    """
    rec = _build_recommended_gnc(
        {
            "derived": True,
            "control": "lqr",
            "control_gain_table": _FULL_GAIN_TABLE_BLOCK,
        }
    )
    assert rec is not None
    assert rec.control_gain_table is not None
    assert rec.control_gain_table.controller_kind == "lqr"
    assert rec.control_gain_table.mach_count == 3


def test_build_recommended_gnc_without_gain_table_block() -> None:
    """A pre-J-GS YAML (no block) yields ``control_gain_table is None``."""
    rec = _build_recommended_gnc(
        {
            "derived": True,
            "control": "three-loop",
        }
    )
    assert rec is not None
    assert rec.control_gain_table is None


# ---------------------------------------------------------------------------
# 7. End-to-end — GET /api/rockets/{id}/recommended-gnc
# ---------------------------------------------------------------------------

def test_endpoint_serves_gain_table_block_end_to_end(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Wire-level: the catalog GET surface returns the block snake_case.

    FastAPI TestClient — NO mock. The route ``GET /api/rockets/{id}
    /recommended-gnc`` is the contract the Vue wizard consumes; the catalog
    YAML for ``Qabthah1`` is monkeypatched to carry the test block (no
    rocket ships J-GS.2.1 data yet — Rule #29 wire-level test pattern that
    proves the loader is reached without mutating disk).
    """
    real_load = rockets_mod._load_meta_block

    def _fake_load(yaml_path: Path) -> dict:
        data = dict(real_load(yaml_path))
        if "Qabthah1" in str(yaml_path):
            existing = data.get("recommended_gnc") or {}
            patched = dict(existing) if isinstance(existing, dict) else {}
            patched.setdefault("derived", True)
            patched.setdefault("control", "lqr")
            patched["control_gain_table"] = _FULL_GAIN_TABLE_BLOCK
            data["recommended_gnc"] = patched
        return data

    monkeypatch.setattr(rockets_mod, "_load_meta_block", _fake_load)

    r = client.get("/api/rockets/Qabthah1/recommended-gnc")
    assert r.status_code == 200, r.text
    body = r.json()

    # Wire contract: the extended schema reaches the client.
    assert set(body.keys()) == _EXPECTED_RECOMMENDED_GNC_FIELDS

    # The gain table block round-trips through the live route.
    gt = body["control_gain_table"]
    assert gt is not None
    assert set(gt.keys()) == _EXPECTED_GAIN_TABLE_FIELDS
    assert gt["controller_kind"] == "lqr"
    assert gt["mach_axis"] == [0.5, 1.0, 2.0]
    assert gt["altitude_axis_m"] == [0.0, 10000.0]
    assert gt["derived"] is True
    assert gt["derived_at"] == "2026-06-02T00:00:00Z"

    # And re-validates back through the model (server contract == client contract).
    RecommendedGnc.model_validate(body)


def test_endpoint_omits_gain_table_when_block_absent(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pre-J-GS rockets serve ``control_gain_table: null`` over the wire.

    Rule #24 — the additive field defaults to ``null`` for every rocket
    that has no schedule yet; the TS side sees a stable key (never an
    undefined / missing field that would break ``Object.keys`` consumers).
    """
    real_load = rockets_mod._load_meta_block

    def _fake_load(yaml_path: Path) -> dict:
        data = dict(real_load(yaml_path))
        if "Qabthah1" in str(yaml_path):
            data["recommended_gnc"] = {
                "derived": True,
                "control": "three-loop",
            }
        return data

    monkeypatch.setattr(rockets_mod, "_load_meta_block", _fake_load)

    r = client.get("/api/rockets/Qabthah1/recommended-gnc")
    assert r.status_code == 200, r.text
    body = r.json()
    assert "control_gain_table" in body
    assert body["control_gain_table"] is None
