# SPDX-License-Identifier: Apache-2.0
"""J-CAT-BROWSE (2026-06-21) — Wire-level tests for the catalog CSV
row-browser endpoint.

Closes the wizard gap where `CatalogDataStatusPanel.vue` only said "LOADED":
the new `GET /api/rockets/{id}/catalog-csv/{kind}` endpoint returns the
header + parsed rows + Rule #68 SHA-256 + Rule #92 manifest pin so the
operator can BROWSE the actual values backing a cloned rocket.

Three families of tests:

  1. **Schema parity** — the response shape matches the TS
     `web/src/api/rockets.ts::CatalogCsvPayload` interface byte-for-byte
     (Rule #14).
  2. **Per-kind happy path** — Qabthah1 aero / damping / roll / thrust
     each return non-empty rows with the expected column header. Plus the
     SHA-256 is the per-file digest from `catalog_integrity.hash_file`
     (Rule #68 chain).
  3. **Fail-loud edges** — unknown rocket (404), undeclared kind (404),
     `max_rows` truncation flag, and the catalog_root_sha256 pin.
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
from m13_py.server import catalog_integrity  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module", autouse=True)
def _flush_caches() -> None:
    rockets_mod._invalidate_cache()
    catalog_integrity.reset_runtime_verifier_for_tests()
    yield
    rockets_mod._invalidate_cache()
    catalog_integrity.reset_runtime_verifier_for_tests()


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


# ---------------------------------------------------------------------------
# Schema parity (Rule #14)
# ---------------------------------------------------------------------------


_REQUIRED_TOP_KEYS = {
    "rocket_id",
    "stage_id",
    "stage_index",
    "kind",
    "filename",
    "header",
    "rows",
    "total_rows",
    "truncated",
    "sha256",
    "catalog_root_sha256",
    "coefficient_rate_units",
    "coefficient_rate_units_source",
}


def test_payload_shape_matches_ts_interface(client: TestClient) -> None:
    """The 9 keys of `CatalogCsvPayload` MUST be present, no extras.

    Mirrors the TS `web/src/api/rockets.ts::CatalogCsvPayload` interface so
    a wire-shape drift either side breaks this gate (Rule #14).
    """
    res = client.get("/api/rockets/Qabthah1/catalog-csv/aero_coeffs")
    assert res.status_code == 200, res.text
    payload = res.json()
    assert set(payload.keys()) == _REQUIRED_TOP_KEYS, (
        f"top-level key set drifted from TS interface: got {set(payload.keys())}, "
        f"expected {_REQUIRED_TOP_KEYS}"
    )


# ---------------------------------------------------------------------------
# Per-kind happy path — Qabthah1 ships a full catalog set
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "kind,expected_header_prefix,min_rows",
    [
        ("aero_coeffs", ("Mach", "alpha_deg"), 8),
        ("damping_coeffs", ("Mach", "alpha_deg"), 8),
        ("roll_aero", ("Mach",), 1),
        # thrust_curve headers vary across catalog authors — some ship
        # `t_s,thrust_N,mdot_kg_s`, others (Qabthah1) ship the unit-bracketed
        # form `Time [second], Thrust [N], mdot [kg/s]`. Match on substring
        # so both pass without forcing the catalogs to converge.
        ("thrust_curve", ("time", "thrust"), 1),
    ],
)
def test_qabthah1_csv_kinds_return_real_rows(
    client: TestClient,
    kind: str,
    expected_header_prefix: tuple[str, ...],
    min_rows: int,
) -> None:
    """Each declared CSV kind returns a non-empty header + rows."""
    res = client.get(f"/api/rockets/Qabthah1/catalog-csv/{kind}")
    assert res.status_code == 200, res.text
    payload = res.json()
    assert payload["rocket_id"] == "Qabthah1"
    assert payload["kind"] == kind
    assert payload["filename"]
    assert isinstance(payload["header"], list) and payload["header"], (
        f"header empty for {kind}"
    )
    header_lower = [h.lower() for h in payload["header"]]
    for col in expected_header_prefix:
        assert any(col.lower() in h for h in header_lower), (
            f"expected substring '{col}' in {kind} header, got {payload['header']}"
        )
    assert isinstance(payload["rows"], list)
    assert len(payload["rows"]) >= min_rows, (
        f"{kind}: expected >= {min_rows} rows, got {len(payload['rows'])}"
    )
    # First numeric row matches header length.
    first = payload["rows"][0]
    assert len(first) == len(payload["header"]), (
        f"{kind}: row width {len(first)} != header width {len(payload['header'])}"
    )
    # SHA-256 is 64 hex chars.
    assert isinstance(payload["sha256"], str) and len(payload["sha256"]) == 64


def test_sha256_matches_catalog_integrity_hash(client: TestClient) -> None:
    """The `sha256` field is the SAME Rule #68 digest the manifest pins.

    Prevents a future maintainer from quietly swapping in a different hash
    algorithm here — the manifest gate would still pass but the browser
    receipt would lie.
    """
    res = client.get("/api/rockets/Qabthah1/catalog-csv/aero_coeffs")
    assert res.status_code == 200
    payload = res.json()
    rocket_dir = catalog_integrity.catalog_root() / "Qabthah1"
    expected_sha, _ = catalog_integrity.hash_file(rocket_dir / payload["filename"])
    assert payload["sha256"] == expected_sha


def test_catalog_root_sha256_pin_present_when_manifest_exists(
    client: TestClient,
) -> None:
    """`catalog_root_sha256` mirrors the loaded manifest's global root."""
    res = client.get("/api/rockets/Qabthah1/catalog-csv/aero_coeffs")
    assert res.status_code == 200
    payload = res.json()
    try:
        manifest = catalog_integrity.load_manifest()
    except catalog_integrity.CatalogManifestMissingError:
        # Dev shell — no manifest on disk, honest null is correct.
        assert payload["catalog_root_sha256"] is None
        return
    assert payload["catalog_root_sha256"] == manifest.catalog_root_sha256


def test_raj_stage_query_returns_selected_stage_cad_and_fin_data(
    client: TestClient,
) -> None:
    booster = client.get(
        "/api/rockets/rocket_canard_warhead_raj/catalog-csv/fin_deflection_drag",
        params={"stage_index": 0, "max_rows": 3},
    )
    warhead = client.get(
        "/api/rockets/rocket_canard_warhead_raj/catalog-csv/fin_deflection_drag",
        params={"stage_index": 1, "max_rows": 3},
    )
    assert booster.status_code == warhead.status_code == 200
    b = booster.json()
    w = warhead.json()
    assert (b["stage_id"], b["stage_index"]) == ("booster", 0)
    assert (w["stage_id"], w["stage_index"]) == ("warhead", 1)
    assert b["kind"] == w["kind"] == "fin_deflection_drag"
    # Same axes, different CAD values: proves no booster-only collapse.
    assert b["rows"][1][:2] == w["rows"][1][:2]
    assert b["rows"][1][2] != w["rows"][1][2]


def test_raj_launcher_support_caa_is_browsable_from_declaring_stage(
    client: TestClient,
) -> None:
    response = client.get(
        "/api/rockets/rocket_canard_warhead_raj/"
        "catalog-csv/launcher_support_caa",
        params={"stage_index": 0, "max_rows": 64},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["stage_id"] == "booster"
    assert payload["kind"] == "launcher_support_caa"
    assert payload["filename"] == "launcher_support_caa.csv"
    assert payload["header"] == ["Mach", "Reynolds_per_m", "CAA"]
    assert payload["total_rows"] == 50
    assert payload["rows"][0] == pytest.approx([0.3, 1.0e5, 0.436])
    assert payload["rows"][-1] == pytest.approx([8.0, 6.0e7, 0.182])
    assert len(payload["sha256"]) == 64


def test_raj_selected_stage_damping_payload_discloses_legacy_basis(
    client: TestClient,
) -> None:
    for stage_index, stage_id in ((0, "booster"), (1, "warhead")):
        response = client.get(
            "/api/rockets/rocket_canard_warhead_raj/catalog-csv/damping_coeffs",
            params={"stage_index": stage_index, "max_rows": 4096},
        )
        assert response.status_code == 200, response.text
        payload = response.json()
        assert (payload["stage_index"], payload["stage_id"]) == (
            stage_index,
            stage_id,
        )
        assert payload["coefficient_rate_units"] == "per_degree"
        assert payload["coefficient_rate_units_source"] == "catalog"


def test_non_damping_payload_has_no_rate_basis(client: TestClient) -> None:
    response = client.get("/api/rockets/Qabthah1/catalog-csv/aero_coeffs")
    assert response.status_code == 200
    payload = response.json()
    assert payload["coefficient_rate_units"] is None
    assert payload["coefficient_rate_units_source"] is None


# ---------------------------------------------------------------------------
# Pagination / truncation
# ---------------------------------------------------------------------------


def test_max_rows_truncates_and_sets_flag(client: TestClient) -> None:
    """`max_rows=5` clips the view; `truncated` flips true; `total_rows`
    still reports the on-disk count so the operator knows what was hidden.
    """
    res = client.get(
        "/api/rockets/Qabthah1/catalog-csv/aero_coeffs",
        params={"max_rows": 5},
    )
    assert res.status_code == 200
    payload = res.json()
    assert len(payload["rows"]) == 5
    assert payload["total_rows"] > 5
    assert payload["truncated"] is True


def test_unlimited_view_clears_truncated_flag(client: TestClient) -> None:
    """A `max_rows` above `total_rows` returns the whole file, flag false."""
    res = client.get(
        "/api/rockets/Qabthah1/catalog-csv/aero_coeffs",
        params={"max_rows": 4096},
    )
    assert res.status_code == 200
    payload = res.json()
    assert len(payload["rows"]) == payload["total_rows"]
    assert payload["truncated"] is False


# ---------------------------------------------------------------------------
# Fail-loud edges (Rule #13)
# ---------------------------------------------------------------------------


def test_unknown_rocket_returns_404(client: TestClient) -> None:
    res = client.get("/api/rockets/no-such-rocket/catalog-csv/aero_coeffs")
    assert res.status_code == 404


def test_invalid_kind_returns_422(client: TestClient) -> None:
    """FastAPI validates the path-param against the Literal — 422, not 404."""
    res = client.get("/api/rockets/Qabthah1/catalog-csv/not_a_real_kind")
    assert res.status_code == 422


def test_max_rows_zero_rejected(client: TestClient) -> None:
    """`max_rows=0` is below the `ge=1` floor — FastAPI 422."""
    res = client.get(
        "/api/rockets/Qabthah1/catalog-csv/aero_coeffs",
        params={"max_rows": 0},
    )
    assert res.status_code == 422


def test_max_rows_above_ceiling_rejected(client: TestClient) -> None:
    """`max_rows=10000` exceeds the 4096 ceiling — FastAPI 422.

    The browser is a viewer, not a bulk export — the ceiling is intentional.
    """
    res = client.get(
        "/api/rockets/Qabthah1/catalog-csv/aero_coeffs",
        params={"max_rows": 10000},
    )
    assert res.status_code == 422
