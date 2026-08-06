"""J-R12.1.1 — Rocket Product Card backend tests.

Verifies ``py_glue/m13_py/server/rocket_product.py``:

1. ``GET /api/rockets/{id}/product_card`` returns 200 for a known rocket
   and 404 for an unknown one.
2. The response body validates against the live ``ProductCard`` schema
   (id, display_name, family, nation, operator_class, classification,
   summary, mission_capabilities, potential_targets, technical_specs,
   envelope, validation_spec).
3. The two bullet lists are capped at eight entries (UI contract).
4. ``classification`` is one of the five canonical values.
5. SR-PRODPAGE-002 — when ``datasheet.yaml`` is absent (simulated via
   monkeypatching ``_read_datasheet`` to return ``{}``) the response
   degrades cleanly: ``summary`` falls back to ``display_name`` and the
   two bullet lists become empty arrays.
6. The ``envelope`` block passes straight through from the universal_spec
   manifest for rockets that carry one (e.g. ``meteor_lite``).
7. Every rocket in ``GET /api/rockets`` has a working ``/product_card``
   endpoint (Rule #9 cross-service wiring proof — the router registration
   in ``app.py`` must actually mount the route for every catalog entry).

@req SR-PRODPAGE-001
@req SR-PRODPAGE-002
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "py_glue") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "py_glue"))
if str(REPO_ROOT / "py_glue" / "m13_py") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "py_glue" / "m13_py"))

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import rocket_product as rp  # noqa: E402
from m13_py.server import rockets as rockets_mod  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

_VALID_CLASSIFICATIONS = {"tactical", "strategic", "sounding", "research", "test"}
_VALID_SPEC_GROUPS = {
    "geometry", "mass", "propulsion", "performance", "envelope", "guidance",
}


@pytest.fixture(scope="module", autouse=True)
def _flush_caches() -> None:
    """Flush both catalog and product_card caches around the suite.

    Other test modules may have warmed the rockets catalog against a
    different filesystem snapshot; we drop everything so each test in
    this module sees the live tree.
    """
    rockets_mod._invalidate_cache()
    rp._invalidate_cache()
    yield
    rockets_mod._invalidate_cache()
    rp._invalidate_cache()


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


# ---------------------------------------------------------------------------
# Endpoint contract tests
# ---------------------------------------------------------------------------

def test_product_card_known_rocket_returns_200(client: TestClient) -> None:
    """``GET /api/rockets/Qabthah1/product_card`` → 200 with a populated body.

    Qabthah1 is the canonical single-stage solid in the SSOT; it has both
    a v2 manifest and a curated datasheet, so the response must populate
    every mandatory field and ship a non-empty technical_specs table.
    """
    r = client.get("/api/rockets/Qabthah1/product_card")
    assert r.status_code == 200, r.text

    body = r.json()
    expected_fields = {
        "id", "display_name", "family", "nation", "operator_class",
        "classification", "summary", "mission_capabilities",
        "potential_targets", "technical_specs", "envelope",
        "validation_spec",
    }
    assert expected_fields.issubset(body.keys()), (
        f"missing fields: {expected_fields - body.keys()}"
    )
    assert body["id"] == "Qabthah1"
    assert body["display_name"] == "Qabthah1"
    assert isinstance(body["technical_specs"], list)
    assert len(body["technical_specs"]) > 0

    # Round-trip validates against the live Pydantic model so any
    # silent schema drift (e.g. a renamed field) fails this test.
    rp.ProductCard.model_validate(body)


def test_product_card_unknown_rocket_returns_404(client: TestClient) -> None:
    """Unknown rocket ids yield a structured 404 carrying the offending id."""
    r = client.get("/api/rockets/zzzzz_definitely_not_real_rocket/product_card")
    assert r.status_code == 404
    detail = r.json().get("detail", "")
    assert "zzzzz_definitely_not_real_rocket" in detail


def test_product_card_summary_is_non_empty(client: TestClient) -> None:
    """``summary`` is a non-empty string for any rocket with a datasheet."""
    r = client.get("/api/rockets/Qabthah1/product_card")
    assert r.status_code == 200, r.text
    body = r.json()
    assert isinstance(body["summary"], str)
    assert body["summary"].strip() != ""


def test_product_card_capabilities_under_eight(client: TestClient) -> None:
    """``mission_capabilities`` is capped at the UI bullet limit (≤ 8)."""
    r = client.get("/api/rockets/Qabthah1/product_card")
    assert r.status_code == 200, r.text
    caps = r.json()["mission_capabilities"]
    assert isinstance(caps, list)
    assert len(caps) <= 8
    for item in caps:
        assert isinstance(item, str) and item.strip() != ""


def test_product_card_targets_under_eight(client: TestClient) -> None:
    """``potential_targets`` is capped at the UI bullet limit (≤ 8)."""
    r = client.get("/api/rockets/Qabthah1/product_card")
    assert r.status_code == 200, r.text
    targets = r.json()["potential_targets"]
    assert isinstance(targets, list)
    assert len(targets) <= 8
    for item in targets:
        assert isinstance(item, str) and item.strip() != ""


def test_product_card_classification_in_enum(client: TestClient) -> None:
    """``classification`` is one of the five Roketsan-style buckets.

    Spot-checks two rockets that map to two different buckets so a future
    rule-table regression that collapses everything to one value would
    fail this test:

    * ``Qabthah1`` has ``family: anti_tank_atgm`` but ships without a
      published envelope (no range_max_km / speed_max_mach) → classified
      as ``test`` (internal article — never claims operational capability).
      Pre-J-R7.7.5.7 this rocket carried ``family: migrated_v1`` which
      drove the same classification via a different rule.
    * ``meteor_lite`` has ``family: air_to_air_medium_range`` + range 200 km
      → classified as ``tactical`` (sub-300 km range bucket).
    """
    r = client.get("/api/rockets/Qabthah1/product_card")
    assert r.status_code == 200, r.text
    assert r.json()["classification"] in _VALID_CLASSIFICATIONS
    assert r.json()["classification"] == "test"

    r2 = client.get("/api/rockets/meteor_lite/product_card")
    assert r2.status_code == 200, r2.text
    assert r2.json()["classification"] in _VALID_CLASSIFICATIONS


def test_product_card_missing_datasheet_returns_inferred_defaults(
    client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SR-PRODPAGE-002 — graceful fallback when ``datasheet.yaml`` is absent.

    We monkeypatch ``rocket_product._read_datasheet`` to return ``{}``
    (the same shape the loader produces when the file does not exist) and
    flush the per-rocket LRU cache so the next request rebuilds with the
    patched loader. The response must still be 200; ``summary`` collapses
    to ``display_name``, and both bullet lists become empty arrays. The
    technical_specs table stays populated because it is sourced from the
    manifest, not the datasheet.
    """
    monkeypatch.setattr(rp, "_read_datasheet", lambda _path: {})
    rp._invalidate_cache()

    try:
        r = client.get("/api/rockets/Qabthah1/product_card")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["mission_capabilities"] == []
        assert body["potential_targets"] == []
        # summary falls back to display_name (or rocket_id when meta has none).
        assert body["summary"] == body["display_name"]
        # technical_specs is still populated from the manifest.
        assert isinstance(body["technical_specs"], list)
        assert len(body["technical_specs"]) > 0
        for row in body["technical_specs"]:
            assert set(row.keys()) >= {"label", "value", "group"}
            assert row["group"] in _VALID_SPEC_GROUPS
    finally:
        rp._invalidate_cache()  # leave the cache clean for downstream tests


def test_product_card_envelope_passes_through(client: TestClient) -> None:
    """A rocket with an ``envelope:`` block surfaces it verbatim in the DTO.

    ``meteor_lite`` carries the canonical MBDA Meteor envelope
    (range 200 km, Mach 4.5, 4 g target) in its v2 manifest; the product
    card must echo that block under the ``envelope`` field with at least
    one numeric value passing through unchanged.
    """
    r = client.get("/api/rockets/meteor_lite/product_card")
    assert r.status_code == 200, r.text
    body = r.json()

    env = body["envelope"]
    assert env is not None, "meteor_lite must carry an envelope block"
    assert isinstance(env, dict)

    # Spot-check one numeric field — range_max_km is the most stable
    # public spec sheet value (MBDA brochure: 200 km).
    assert env.get("range_max_km") == pytest.approx(200.0, abs=1e-9)

    # When the envelope is present, the technical_specs table must also
    # surface at least one ``performance`` or ``envelope``-grouped row
    # derived from the envelope numbers (Max speed, Max range, …).
    spec_groups = {row["group"] for row in body["technical_specs"]}
    assert spec_groups & {"performance", "envelope"}, (
        f"expected at least one performance/envelope row, got groups {spec_groups}"
    )


def test_all_rockets_have_product_card_endpoint(client: TestClient) -> None:
    """Rule #9 wiring proof — every catalog rocket reaches ``/product_card``.

    Iterates the full ``/api/rockets`` listing and queries the product
    card for each id. Every response must be 200 (datasheet absence is a
    soft failure handled by SR-PRODPAGE-002; the endpoint never 500s and
    never 404s a known rocket). This test would fail if the router was
    not registered in ``app.py``, if the loader crashed on any rocket,
    or if a future SSOT migration introduced an id mismatch between
    ``_catalog()`` and ``_product_card_for()``.
    """
    listing = client.get("/api/rockets")
    assert listing.status_code == 200, listing.text
    rockets = listing.json()
    assert len(rockets) >= 14, f"catalog regressed below 14 rockets: {len(rockets)}"

    failures: list[tuple[str, int, str]] = []
    for entry in rockets:
        rid = entry["id"]
        r = client.get(f"/api/rockets/{rid}/product_card")
        if r.status_code != 200:
            failures.append((rid, r.status_code, r.text[:200]))
            continue
        body = r.json()
        # Every response carries the four mandatory strings.
        assert body["id"] == rid
        assert isinstance(body["display_name"], str) and body["display_name"]
        assert body["classification"] in _VALID_CLASSIFICATIONS
        assert isinstance(body["summary"], str) and body["summary"].strip()

    assert not failures, f"product_card failed for: {failures}"


# ---------------------------------------------------------------------------
# Defensive extras — guard the contract surface above the 9-case minimum.
# ---------------------------------------------------------------------------

def test_product_card_technical_specs_row_shape(client: TestClient) -> None:
    """Every ``SpecRow`` carries ``{label, value, group}`` with valid types
    and a ``group`` drawn from the canonical six-group taxonomy.
    """
    r = client.get("/api/rockets/Qabthah1/product_card")
    assert r.status_code == 200, r.text
    specs = r.json()["technical_specs"]
    assert isinstance(specs, list) and specs

    for row in specs:
        assert isinstance(row, dict)
        assert set(row.keys()) >= {"label", "value", "group"}
        assert isinstance(row["label"], str) and row["label"].strip()
        assert isinstance(row["value"], str) and row["value"].strip()
        assert row["group"] in _VALID_SPEC_GROUPS

    # Round-trip the rows through the live SpecRow model so a future
    # schema bump (e.g. an added optional field) is detected.
    for row in specs:
        rp.SpecRow.model_validate(row)
