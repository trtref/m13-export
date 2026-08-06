#!/usr/bin/env python3
"""J-CINEMA.1.1-AERO-C — Wire-level tests for the WASM aero config endpoint.

Exercises ``GET /api/rockets/{rocket_id}/wasm-aero-config`` which closes
MOCK_DEBT::cinema-live-aero-from-default-factory-synthetic for SAVED
vehicles (Option C). The endpoint delivers catalog-truth aero + inertia
to the in-browser Cinema simulator so Cinema Live ↔ ``/api/runs`` KPIs
match (Rule #51 truth source + Rule #85 visual-physics coupling).

Test taxonomy (Rule #59):
  1. Happy path: aim9_lite — full schema + values cross-checked vs YAML
  2. Happy path: Qabthah1 — different rocket, different aero shape
  3. 404 on unknown rocket
  4. 422 on missing aero CSV (tmp catalog fixture, no aero file)
  5. 422 on malformed aero CSV (tmp catalog fixture, bad header)
  6. Aero grid dimensions cross-checked with the source CSV row count
  7. Inertia tensor values cross-checked vs YAML mass.inertia_{dry,full}
  8. Reference area S_ref = π·D²/4 industry convention
  9. CG migration: xcg_full uses cg_propellant_body_m when present
 10. Burn time resolved from booster solid.burn_time_s YAML block

The tests read the live filesystem under the canonical SSOT tree
(``web/public/data/rocket_models/``) in read-only mode for the catalog
checks; the failure-path tests use ``JIHAD_CATALOG_PATH`` to point at a
tmp catalog so they can poison the aero CSV without affecting other tests.

@req SR-CINEMA-AERO-001
"""
from __future__ import annotations

import math
import os
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import create_app  # noqa: E402
from m13_py.server import rockets as rockets_mod  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module", autouse=True)
def _flush_caches() -> None:
    """Drop catalog caches so tests see a freshly-walked tree."""
    rockets_mod._invalidate_cache()
    yield
    rockets_mod._invalidate_cache()


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


_AIM9_YAML = ROOT / "web" / "public" / "data" / "rocket_models" / "aim9_lite" / "rocket_properties.yaml"
_AIM9_AERO_CSV = ROOT / "web" / "public" / "data" / "rocket_models" / "aim9_lite" / "aero_coeffs.csv"
_QABTHAH_YAML = ROOT / "web" / "public" / "data" / "rocket_models" / "Qabthah1" / "rocket_properties.yaml"


def _read_yaml(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def _count_csv_data_rows(path: Path) -> int:
    """Return the number of non-comment, non-blank rows AFTER the header."""
    with path.open("r", encoding="utf-8") as f:
        lines = [
            ln.strip() for ln in f
            if ln.strip() and not ln.lstrip().startswith("#")
        ]
    # First non-comment line is the header.
    return max(0, len(lines) - 1)


# ---------------------------------------------------------------------------
# Tests — happy paths (real catalog rockets)
# ---------------------------------------------------------------------------

def test_aim9_lite_returns_full_config(client: TestClient) -> None:
    """aim9_lite returns 200 + every required field populated.

    Cross-checks every primary scalar against the YAML source so a future
    change to ``_load_yaml`` extraction surfaces here (Rule #20 byte parity
    with the REST run path).
    """
    r = client.get("/api/rockets/aim9_lite/wasm-aero-config")
    assert r.status_code == 200, r.text
    cfg = r.json()

    assert cfg["rocket_id"] == "aim9_lite"
    assert cfg["display_name"] == "AIM-9X Sidewinder (lite)"

    spec = _read_yaml(_AIM9_YAML)
    mass = spec["mass"]
    geom = spec["geometry"]

    # Scalars — straight YAML cross-reference
    assert cfg["mass_dry_kg"] == pytest.approx(float(mass["mass_dry_kg"]))
    assert cfg["mass_propellant_kg"] == pytest.approx(float(mass["mass_propellant_kg"]))
    assert cfg["d_body_m"] == pytest.approx(float(geom["diameter_m"]))
    assert cfg["l_ref_m"] == pytest.approx(float(geom["diameter_m"]))  # caliber convention

    # Reference area — industry-standard π·D²/4
    expected_s_ref = math.pi * (float(geom["diameter_m"]) ** 2) / 4.0
    assert cfg["s_ref_m2"] == pytest.approx(expected_s_ref, rel=1e-9)

    # Burn time — from solid.burn_time_s on the booster stage
    booster = spec["stages"][0]
    assert cfg["burn_time_s"] == pytest.approx(float(booster["solid"]["burn_time_s"]))

    # Inertia tensor — straight YAML cross-reference
    inertia = cfg["inertia"]
    assert inertia["iyy_full_kg_m2"] == pytest.approx(float(mass["inertia_full"]["Iyy"]))
    assert inertia["izz_full_kg_m2"] == pytest.approx(float(mass["inertia_full"]["Izz"]))
    assert inertia["ixx_full_kg_m2"] == pytest.approx(float(mass["inertia_full"]["Ixx"]))
    assert inertia["iyy_empty_kg_m2"] == pytest.approx(float(mass["inertia_dry"]["Iyy"]))
    assert inertia["izz_empty_kg_m2"] == pytest.approx(float(mass["inertia_dry"]["Izz"]))
    assert inertia["ixx_empty_kg_m2"] == pytest.approx(float(mass["inertia_dry"]["Ixx"]))


def test_aim9_lite_cg_migration_uses_propellant_block(client: TestClient) -> None:
    """xcg_full uses cg_propellant_body_m when distinct from cg_dry_body_m.

    aim9_lite declares both blocks separately (cg_dry = 1.5 m, cg_full =
    1.8 m), so the endpoint must surface BOTH values — a future bug that
    silently collapses to dry CG only would surface here. The C++
    MassPropertiesModel needs both endpoints to interpolate CG migration
    as propellant burns (Rule #51 cross-source parity).
    """
    r = client.get("/api/rockets/aim9_lite/wasm-aero-config")
    assert r.status_code == 200

    spec = _read_yaml(_AIM9_YAML)
    cg_dry = float(spec["mass"]["cg_dry_body_m"][0])
    cg_prop = float(spec["mass"]["cg_propellant_body_m"][0])

    inertia = r.json()["inertia"]
    assert inertia["xcg_empty_m"] == pytest.approx(cg_dry)
    assert inertia["xcg_full_m"] == pytest.approx(cg_prop)
    # And the two are distinct for this rocket (sanity check that the
    # fixture itself still discriminates).
    assert cg_dry != cg_prop


def test_aim9_lite_aero_grid_dimensions_match_csv(client: TestClient) -> None:
    """The Mach × alpha grid shape matches the source aero_coeffs.csv.

    The csv has N data rows = len(mach_axis) * len(alpha_axis). If the
    server's grid-parsing diverges from the row layout this catches it.
    """
    r = client.get("/api/rockets/aim9_lite/wasm-aero-config")
    assert r.status_code == 200
    aero = r.json()["aero"]

    n_mach = len(aero["mach_axis"])
    n_alpha = len(aero["alpha_axis_deg"])
    expected_cells = n_mach * n_alpha

    assert len(aero["ca_grid"]) == expected_cells
    assert len(aero["cn_grid"]) == expected_cells
    assert len(aero["cm_grid"]) == expected_cells

    # Cross-check against the live CSV row count.
    csv_rows = _count_csv_data_rows(_AIM9_AERO_CSV)
    assert csv_rows == expected_cells, (
        f"aero grid cells ({expected_cells}) != CSV data rows ({csv_rows}) — "
        f"the grid extractor must consume every row exactly once"
    )

    # Source label — fail-loud if anything other than the catalog path won.
    assert aero["source"] == "catalog_csv"


def test_qabthah1_returns_valid_config(client: TestClient) -> None:
    """A second rocket (Qabthah1) returns 200 + non-degenerate shape.

    Sanity check that the endpoint isn't aim9_lite-specific — different
    geometry, different mass, different aero grid all flow through cleanly.
    """
    r = client.get("/api/rockets/Qabthah1/wasm-aero-config")
    assert r.status_code == 200, r.text
    cfg = r.json()

    assert cfg["rocket_id"] == "Qabthah1"
    assert cfg["d_body_m"] > 0.0
    assert cfg["s_ref_m2"] > 0.0
    assert cfg["mass_dry_kg"] > 0.0
    assert cfg["burn_time_s"] > 0.0

    aero = cfg["aero"]
    assert len(aero["mach_axis"]) >= 2
    assert len(aero["alpha_axis_deg"]) >= 2
    assert len(aero["ca_grid"]) == len(aero["mach_axis"]) * len(aero["alpha_axis_deg"])

    inertia = cfg["inertia"]
    # Iyy/Izz typically dominate over Ixx for tactical rockets (slender bodies)
    assert inertia["iyy_full_kg_m2"] > 0.0
    assert inertia["izz_full_kg_m2"] > 0.0


# ---------------------------------------------------------------------------
# Tests — fail-loud paths (Rule #13)
# ---------------------------------------------------------------------------

def test_unknown_rocket_returns_404(client: TestClient) -> None:
    """An unregistered rocket id surfaces 404, not 500 — matches the
    rocket registry's existing 404 contract on ``/properties``."""
    r = client.get("/api/rockets/no_such_rocket_42/wasm-aero-config")
    assert r.status_code == 404
    body = r.json()
    assert "unknown rocket" in body["detail"].lower()


def test_missing_aero_csv_returns_422_with_rule13_envelope(tmp_path: Path) -> None:
    """A rocket folder without aero_coeffs.csv surfaces 422 with the
    Rule #13 envelope (rule + remediation + filename), NOT a silent
    fall-back to synthetic — that would defeat the endpoint's purpose."""
    # Build a tmp catalog: rocket_properties.yaml + thrust_curve.csv only.
    catalog = tmp_path / "rocket_models"
    rocket = catalog / "test_no_aero"
    rocket.mkdir(parents=True)
    (rocket / "rocket_properties.yaml").write_text(
        "schema_version:\n"
        "  major: 2\n"
        "  minor: 0\n"
        "meta:\n"
        "  id: test_no_aero\n"
        "  display_name: TestRocket\n"
        "  family: anti_tank\n"
        "geometry:\n"
        "  length_m: 1.0\n"
        "  diameter_m: 0.1\n"
        "  fin_count: 4\n"
        "  fin_config_type: X\n"
        "  fin_location_kind: tail\n"
        "mass:\n"
        "  mass_dry_kg: 10.0\n"
        "  mass_propellant_kg: 5.0\n"
        "  cg_dry_body_m: [0.5, 0, 0]\n"
        "  cg_propellant_body_m: [0.6, 0, 0]\n"
        "  inertia_dry:\n"
        "    Ixx: 0.01\n"
        "    Iyy: 1.0\n"
        "    Izz: 1.0\n"
        "  inertia_full:\n"
        "    Ixx: 0.02\n"
        "    Iyy: 1.5\n"
        "    Izz: 1.5\n"
        "stages:\n"
        "- stage_id: main\n"
        "  propellant: solid\n"
        "  mass:\n"
        "    mass_dry_kg: 10.0\n"
        "    mass_propellant_kg: 5.0\n"
        "  solid:\n"
        "    thrust_curve_csv: thrust_curve.csv\n"
        "    burn_time_s: 3.0\n"
        "  role: boost\n"
        "  separation_mode: cold\n",
        encoding="utf-8",
    )
    (rocket / "thrust_curve.csv").write_text(
        "t_s,thrust_N,mdot_kg_s\n"
        "0.0,1000.0,2.0\n"
        "1.0,1000.0,2.0\n"
        "3.0,0.0,0.0\n",
        encoding="utf-8",
    )
    # NOTE: no aero_coeffs.csv on purpose.

    monkeypatch_env_and_invalidate(catalog)
    try:
        client = TestClient(create_app())
        r = client.get("/api/rockets/test_no_aero/wasm-aero-config")
        assert r.status_code == 422
        body = r.json()
        # Rule #13 envelope contract
        detail = body["detail"]
        assert detail["rule"].startswith("Rule #13")
        assert "aero_coeffs.csv" in detail["reason"]
        assert "missing" in detail["message"].lower()
        assert "remediation" in detail
    finally:
        restore_catalog_env()


def test_malformed_aero_csv_returns_422_with_parser_detail(tmp_path: Path) -> None:
    """A malformed aero_coeffs.csv surfaces the parser's diagnostic via
    the Rule #13 envelope — operator sees the exact reason (wrong header,
    bad row, etc.) rather than a 500."""
    catalog = tmp_path / "rocket_models"
    rocket = catalog / "test_bad_aero"
    rocket.mkdir(parents=True)
    (rocket / "rocket_properties.yaml").write_text(
        "schema_version:\n"
        "  major: 2\n"
        "  minor: 0\n"
        "meta:\n"
        "  id: test_bad_aero\n"
        "  display_name: BadRocket\n"
        "  family: anti_tank\n"
        "geometry:\n"
        "  length_m: 1.0\n"
        "  diameter_m: 0.1\n"
        "  fin_count: 4\n"
        "  fin_config_type: X\n"
        "  fin_location_kind: tail\n"
        "mass:\n"
        "  mass_dry_kg: 10.0\n"
        "  mass_propellant_kg: 5.0\n"
        "  cg_dry_body_m: [0.5, 0, 0]\n"
        "  cg_propellant_body_m: [0.6, 0, 0]\n"
        "  inertia_dry:\n"
        "    Ixx: 0.01\n"
        "    Iyy: 1.0\n"
        "    Izz: 1.0\n"
        "  inertia_full:\n"
        "    Ixx: 0.02\n"
        "    Iyy: 1.5\n"
        "    Izz: 1.5\n"
        "stages:\n"
        "- stage_id: main\n"
        "  propellant: solid\n"
        "  mass:\n"
        "    mass_dry_kg: 10.0\n"
        "    mass_propellant_kg: 5.0\n"
        "  solid:\n"
        "    thrust_curve_csv: thrust_curve.csv\n"
        "    burn_time_s: 3.0\n"
        "  role: boost\n"
        "  separation_mode: cold\n"
        "aero:\n"
        "  aero_coeffs_csv: aero_coeffs.csv\n",
        encoding="utf-8",
    )
    (rocket / "thrust_curve.csv").write_text(
        "t_s,thrust_N,mdot_kg_s\n"
        "0.0,1000.0,2.0\n"
        "1.0,1000.0,2.0\n"
        "3.0,0.0,0.0\n",
        encoding="utf-8",
    )
    # Aero CSV with a clearly malformed header (wrong column names).
    (rocket / "aero_coeffs.csv").write_text(
        "completely,wrong,header,format,here\n"
        "0.5,0,0.3,0.1,-0.05\n",
        encoding="utf-8",
    )

    monkeypatch_env_and_invalidate(catalog)
    try:
        client = TestClient(create_app())
        r = client.get("/api/rockets/test_bad_aero/wasm-aero-config")
        assert r.status_code == 422
        body = r.json()
        detail = body["detail"]
        assert detail["rule"].startswith("Rule #13")
        assert "malformed" in detail["message"].lower()
        # The parser's structured detail must propagate up.
        assert detail["reason"], "reason field must surface the parser's diagnostic"
    finally:
        restore_catalog_env()


# ---------------------------------------------------------------------------
# Tests — schema parity scaffolding
# ---------------------------------------------------------------------------

def test_response_field_names_use_snake_case(client: TestClient) -> None:
    """Every wire-level field name uses snake_case to match the existing
    rockets endpoints (``RocketProperties``, ``ThrustCurve``, etc.). The TS
    interface MUST mirror these names verbatim (Rule #14 schema parity).

    A future Pydantic alias generator that flips this to camelCase would
    silently break the TS client; this test catches the regression at the
    rockets endpoint boundary.
    """
    r = client.get("/api/rockets/aim9_lite/wasm-aero-config")
    assert r.status_code == 200
    body = r.json()

    expected_top_keys = {
        "rocket_id", "display_name", "aero", "s_ref_m2", "l_ref_m",
        "d_body_m", "mass_dry_kg", "mass_propellant_kg", "burn_time_s",
        "inertia",
    }
    assert set(body.keys()) == expected_top_keys

    expected_aero_keys = {
        "mach_axis", "alpha_axis_deg", "ca_grid", "cn_grid", "cm_grid",
        "source",
    }
    assert set(body["aero"].keys()) == expected_aero_keys

    expected_inertia_keys = {
        "ixx_full_kg_m2", "iyy_full_kg_m2", "izz_full_kg_m2",
        "ixx_empty_kg_m2", "iyy_empty_kg_m2", "izz_empty_kg_m2",
        "xcg_full_m", "xcg_empty_m",
    }
    assert set(body["inertia"].keys()) == expected_inertia_keys


def test_audience_tags_present_on_every_field() -> None:
    """Every Pydantic Field on WasmAeroConfig + WasmAeroGrid +
    WasmInertiaTensor declares an audience tag (Rule #47). Without this
    `check_param_audience.py` will reject the schema at the next CI run.
    """
    from m13_py.server.rockets import (  # noqa: PLC0415
        WasmAeroConfig,
        WasmAeroGrid,
        WasmInertiaTensor,
    )

    for model in (WasmAeroConfig, WasmAeroGrid, WasmInertiaTensor):
        for field_name, field_info in model.model_fields.items():
            extra = field_info.json_schema_extra or {}
            if callable(extra):
                # Pydantic may store extra as a callable; resolve it.
                tmp: dict = {}
                extra(tmp)
                extra = tmp
            assert "audience" in extra, (
                f"{model.__name__}.{field_name} missing audience tag (Rule #47)"
            )


# ---------------------------------------------------------------------------
# Helpers for catalog env override (fail-loud tests need a clean catalog)
# ---------------------------------------------------------------------------

_SAVED_CATALOG_STATE: dict[str, object] = {}


def monkeypatch_env_and_invalidate(catalog_root: Path) -> None:
    """Point BOTH the rockets module and the catalog_integrity helper at a
    tmp catalog.

    ``rockets._discover_catalog`` binds its default ``base_dir`` argument
    at function-definition time, so the module-level
    ``_DEFAULT_ROCKET_BASE`` constant has no live tie to subsequent
    rebinding. We patch the function's ``__defaults__`` tuple in-place
    so the next ``_discover_catalog()`` call (via ``_catalog()``) walks
    the tmp tree.

    catalog_integrity responds to ``JIHAD_CATALOG_PATH`` directly. Tmp
    catalogs have no manifest, so we also clear the strict-mode env vars
    so the manifest-missing branch is a no-op (else every test trips a
    Rule #92 503 before reaching the aero-CSV-missing branch).
    """
    _SAVED_CATALOG_STATE.clear()
    _SAVED_CATALOG_STATE["_DEFAULT_ROCKET_BASE"] = rockets_mod._DEFAULT_ROCKET_BASE
    _SAVED_CATALOG_STATE["_discover_catalog_defaults"] = (
        rockets_mod._discover_catalog.__defaults__
    )
    for var in ("JIHAD_CATALOG_PATH", "JIHAD_CATALOG_RUNTIME_STRICT",
                "JIHAD_CATALOG_STRICT"):
        _SAVED_CATALOG_STATE[var] = os.environ.get(var)

    rockets_mod._DEFAULT_ROCKET_BASE = catalog_root
    # Re-bind the default argument so the next _discover_catalog() walks tmp.
    rockets_mod._discover_catalog.__defaults__ = (catalog_root,)
    os.environ["JIHAD_CATALOG_PATH"] = str(catalog_root)
    os.environ.pop("JIHAD_CATALOG_RUNTIME_STRICT", None)
    os.environ.pop("JIHAD_CATALOG_STRICT", None)

    rockets_mod._invalidate_cache()
    from m13_py.server import catalog_integrity  # noqa: PLC0415
    catalog_integrity.reset_runtime_verifier_for_tests()


def restore_catalog_env() -> None:
    saved_base = _SAVED_CATALOG_STATE.get("_DEFAULT_ROCKET_BASE")
    if isinstance(saved_base, Path):
        rockets_mod._DEFAULT_ROCKET_BASE = saved_base

    saved_defaults = _SAVED_CATALOG_STATE.get("_discover_catalog_defaults")
    if isinstance(saved_defaults, tuple):
        rockets_mod._discover_catalog.__defaults__ = saved_defaults

    for var in ("JIHAD_CATALOG_PATH", "JIHAD_CATALOG_RUNTIME_STRICT",
                "JIHAD_CATALOG_STRICT"):
        value = _SAVED_CATALOG_STATE.get(var)
        if value is None:
            os.environ.pop(var, None)
        elif isinstance(value, str):
            os.environ[var] = value

    rockets_mod._invalidate_cache()
    from m13_py.server import catalog_integrity  # noqa: PLC0415
    catalog_integrity.reset_runtime_verifier_for_tests()
