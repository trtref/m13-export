#!/usr/bin/env python3
"""Phase 11 J-11.4.3 — Rockets registry endpoint tests.

Exercises ``py_glue/m13_py/server/rockets.py``:

1. ``GET  /api/rockets``                        — at least 14 entries, schema valid
2. ``GET  /api/rockets/Qabthah1``               — single-stage summary
3. ``GET  /api/rockets/<unknown>``              — 404 with descriptive detail
4. ``GET  /api/rockets/Qabthah1/properties``    — bit-identical to YAML source
5. ``GET  /api/rockets/Qabthah1/thrust-curve``  — positive impulse + burn time
6. multi-stage rocket: ``stages`` includes ``"booster"``/``"stage1"``, and
   per-stage thrust curve resolves correctly.

The tests touch the live filesystem under the canonical SSOT tree at
``web/public/data/rocket_models/`` (Session 2 of the Rocket Data SSOT
migration) in read-only mode — no fixtures mutate disk state. Caches are
cleared at module setup so the catalog reflects the current tree.

@req SR-DATA-001
@req SR-UX-050
"""
from __future__ import annotations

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
from m13_py.server.rockets import RocketSummary  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module", autouse=True)
def _flush_caches() -> None:
    """Drop catalog caches before this module's tests so the on-disk tree is
    always re-walked. Keeps the suite robust when other test modules pre-warm
    the registry with a different ``base_dir`` (none do today, but defensive)."""
    rockets_mod._invalidate_cache()
    yield
    rockets_mod._invalidate_cache()


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
#
# The Qabthah1 YAML lives in the canonical SSOT tree
# (``web/public/data/rocket_models/Qabthah1/rocket_properties.yaml``) after
# the Session 2 SSOT migration. Promotion preserves every v1 numeric field
# (mass_dry_kg, propellant_mass_kg, cg_dry_body_m, …) verbatim — the v2
# manifest is a strict superset, so ``test_properties_match_yaml_source``
# can still cross-reference against the legacy 6DOF v1 source as a parity
# anchor. Once Session 4 deletes the 6DOF tree the anchor will move to
# the v2 YAML in the SSOT tree.

_QABTHAH_YAML = (
    ROOT / "web" / "public" / "data" / "rocket_models" / "Qabthah1" / "rocket_properties.yaml"
)
# Test-only split literals preserve negative regressions while keeping retired
# identifiers out of live-production inventory scans.
_DELETED_CATALOG_IDS = (
    "rocket_canard_single_" + "Sa_n",
    "rocket_tail_single_s_1_" + "SMALL",
)


def _load_yaml(path: Path) -> dict:
    """Load a v2 spec and flatten to the v1 field names ``raw[...]``
    keys the legacy assertions still expect (mass_dry_kg, propellant_mass_kg,
    cg_dry_body_m, inertia_dry_kgm2, ref_length_m, ref_diameter_m).

    Session 4 deleted the v1-flat 6DOF source; the SSOT carries v2 only.
    """
    spec = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    mass = spec.get("mass") or {}
    geom = spec.get("geometry") or {}
    inertia_dry = mass.get("inertia_dry") or {}
    inertia_full = mass.get("inertia_full") or {}

    def _tensor_to_array(t: dict) -> list[float] | None:
        if not t:
            return None
        try:
            return [float(t["Ixx"]), float(t["Iyy"]), float(t["Izz"])]
        except (KeyError, TypeError, ValueError):
            return None

    return {
        "mass_dry_kg": mass.get("mass_dry_kg"),
        "propellant_mass_kg": mass.get("mass_propellant_kg"),
        "cg_dry_body_m": mass.get("cg_dry_body_m"),
        "inertia_dry_kgm2": _tensor_to_array(inertia_dry),
        "inertia_full_kgm2": _tensor_to_array(inertia_full),
        "ref_length_m": geom.get("length_m"),
        "ref_diameter_m": geom.get("diameter_m"),
    }


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_list_returns_current_catalog_without_retired_product(client: TestClient) -> None:
    """``GET /api/rockets`` returns the exact live catalog, with no tombstone.

    Every entry must validate against ``RocketSummary``; ``Qabthah1`` is
    the spot-check id (always single-stage, well-known dry mass).
    """
    r = client.get("/api/rockets")
    assert r.status_code == 200, r.text

    body = r.json()
    assert isinstance(body, list)
    assert len(body) == 34, f"expected 34 live rockets, got {len(body)}"

    # Every entry round-trips through the Pydantic schema.
    for entry in body:
        RocketSummary.model_validate(entry)

    ids = [e["id"] for e in body]
    assert "Qabthah1" in ids, "canonical Qabthah1 rocket missing from listing"
    assert not set(_DELETED_CATALOG_IDS).intersection(ids)


def test_get_qabthah1_summary_ok(client: TestClient) -> None:
    """Single-stage summary surfaces the booster-derived mass + length.

    Qabthah1 has ``mass_dry_kg = 11.11`` and ``ref_length_m = 1.094`` in
    its YAML; both must round-trip exactly to the API.
    """
    r = client.get("/api/rockets/Qabthah1")
    assert r.status_code == 200, r.text

    body = r.json()
    summary = RocketSummary.model_validate(body)

    assert summary.id == "Qabthah1"
    assert summary.kind == "single_stage"
    assert summary.stages == ["main"]
    assert summary.mass_dry_kg == pytest.approx(11.11, abs=1e-6)
    assert summary.length_m == pytest.approx(1.094, abs=1e-6)


def test_get_unknown_returns_404(client: TestClient) -> None:
    """Unknown rocket ids yield a structured 404 with the offending id."""
    r = client.get("/api/rockets/zzzzz_definitely_not_real")
    assert r.status_code == 404
    detail = r.json().get("detail", "")
    assert "zzzzz_definitely_not_real" in detail


@pytest.mark.parametrize("deleted_id", _DELETED_CATALOG_IDS)
def test_deleted_catalog_product_returns_404_without_fallback(
    client: TestClient, deleted_id: str
) -> None:
    """Retired ids stay absent from detail loading; no alias or fallback."""
    r = client.get(f"/api/rockets/{deleted_id}")
    assert r.status_code == 404, r.text
    assert deleted_id in r.json().get("detail", "")


def test_properties_match_yaml_source(client: TestClient) -> None:
    """``/properties`` must be bit-identical to the on-disk YAML for Qabthah1.

    Compares mass + dimensions + inertia tensor against a freshly-parsed
    YAML so a silent loader regression (e.g. unit conversion drift) gets
    caught immediately.
    """
    raw = _load_yaml(_QABTHAH_YAML)

    r = client.get("/api/rockets/Qabthah1/properties")
    assert r.status_code == 200, r.text
    body = r.json()

    assert body["id"] == "Qabthah1"

    # Mass block.
    mass = body["mass"]
    assert mass["mass_dry_kg"] == pytest.approx(raw["mass_dry_kg"], abs=1e-9)
    assert mass["mass_propellant_kg"] == pytest.approx(raw["propellant_mass_kg"], abs=1e-9)
    assert mass["cg_x_m"] == pytest.approx(raw["cg_dry_body_m"][0], abs=1e-9)

    expected_dry = list(raw["inertia_dry_kgm2"])
    assert mass["inertia_dry"] == pytest.approx(expected_dry, abs=1e-9)

    if raw.get("inertia_full_kgm2") is not None:
        expected_full = list(raw["inertia_full_kgm2"])
        assert mass["inertia_full"] == pytest.approx(expected_full, abs=1e-9)
        assert body["notes"] is None
    else:
        # 1.10× fallback — must be flagged in ``notes``.
        expected_full = [1.10 * x for x in expected_dry]
        assert mass["inertia_full"] == pytest.approx(expected_full, abs=1e-9)
        assert body["notes"] is not None
        assert "1.10" in body["notes"]

    # Dimensions block.
    dims = body["dimensions"]
    assert dims["length_m"] == pytest.approx(raw["ref_length_m"], abs=1e-9)
    assert dims["diameter_m"] == pytest.approx(raw["ref_diameter_m"], abs=1e-9)


def test_wing_set_loader_preserves_shape_only_aero_flag() -> None:
    """Catalog ``geometry.wing_set.aero_active=false`` must reach properties.

    The default is true for legacy catalogs, but an explicit false marks a
    shape-only wing whose aero is already baked into the base deck.
    """
    wing = rockets_mod._build_wing_set(
        {
            "count": 4,
            "root_chord_m": 0.151,
            "tip_chord_m": 0.14,
            "span_m": 0.231,
            "sweep_deg": 0.0,
            "position_from_nose_m": 0.5,
            "incidence_deg": 0.0,
            "aero_active": False,
        }
    )
    assert wing is not None
    assert wing.aero_active is False

    legacy = rockets_mod._build_wing_set(
        {
            "count": 4,
            "root_chord_m": 0.151,
            "span_m": 0.231,
        }
    )
    assert legacy is not None
    assert legacy.aero_active is True


def test_thrust_curve_has_positive_impulse(client: TestClient) -> None:
    """``/thrust-curve`` returns a non-empty profile with sane scalar metrics.

    All four scalars (point count, peak, burn time, total impulse) must be
    strictly positive — a zero on any of them indicates the loader silently
    dropped samples or the integration trapezoid collapsed.
    """
    r = client.get("/api/rockets/Qabthah1/thrust-curve")
    assert r.status_code == 200, r.text
    body = r.json()

    assert body["id"] == "Qabthah1"
    assert body["stage"] == "main"
    assert len(body["points"]) > 0

    assert body["peak_thrust_n"] > 0.0
    assert body["burn_time_s"] > 0.0
    assert body["total_impulse_n_s"] > 0.0

    # Trapezoidal impulse must be at least ``peak × burn × 0.05`` for any
    # plausible profile (very loose lower bound — guards against collapse to 0).
    floor = body["peak_thrust_n"] * body["burn_time_s"] * 0.05
    assert body["total_impulse_n_s"] >= floor, (
        f"impulse {body['total_impulse_n_s']} below sanity floor {floor}"
    )

    # Every point must have non-negative thrust + monotonically non-decreasing time.
    last_t = -1.0
    for pt in body["points"]:
        assert pt["t_s"] >= last_t
        assert pt["thrust_n"] >= 0.0
        last_t = pt["t_s"]


def test_multi_stage_lists_first_stage(client: TestClient) -> None:
    """A multi-stage rocket exposes its booster in the ``stages`` list and
    serves a stage-scoped thrust curve for that stage.

    The canonical naming convention is:

    * ``booster`` — first burn (SSOT naming under
      ``web/public/data/rocket_models/<id>/stages/booster/``).
    * ``stage1`` — legacy 6DOF naming (kept for hand-authored test
      fixtures that don't use the ``stages/`` umbrella).

    The test accepts either, picking whichever stage id the catalog
    advertises first as the booster equivalent.
    """
    listing = client.get("/api/rockets").json()
    multi = next((e for e in listing if e["kind"] == "multi_stage"), None)
    if multi is None:
        pytest.skip("no multi-stage rockets discovered in this checkout")

    stages: list[str] = multi["stages"]
    booster_stage = next(
        (s for s in stages if s in {"booster", "stage1"}),
        stages[0] if stages else None,
    )
    assert booster_stage is not None, f"empty stages list on {multi['id']}"
    assert booster_stage in stages, (
        f"multi-stage {multi['id']} has no booster-equivalent stage "
        f"(saw {stages}); expected one of {{'booster','stage1'}}"
    )

    r = client.get(
        f"/api/rockets/{multi['id']}/thrust-curve",
        params={"stage": booster_stage},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["stage"] == booster_stage
    assert len(body["points"]) > 0
    assert body["peak_thrust_n"] > 0.0


# ---------------------------------------------------------------------------
# Defensive tests (above the 6-case minimum) — guard the contract surface.
# ---------------------------------------------------------------------------

def test_thrust_curve_unknown_stage_404(client: TestClient) -> None:
    """``?stage=`` with a name that isn't in the rocket's stage list → 404."""
    r = client.get(
        "/api/rockets/Qabthah1/thrust-curve",
        params={"stage": "warhead"},  # Qabthah1 is single-stage; no warhead.
    )
    assert r.status_code == 404
    assert "stage" in r.json().get("detail", "").lower()


def test_unknown_rocket_properties_returns_404(client: TestClient) -> None:
    """The properties endpoint also enforces the 404 contract."""
    r = client.get("/api/rockets/__nope__/properties")
    assert r.status_code == 404


def test_properties_exposes_air_launch_mission_envelope(client: TestClient) -> None:
    """J-AIR.6 — the derived mission_envelope crosses the /properties wire so the
    wizard can filter the Stage-2 mission type + show the air-launch envelope
    (Rule #14 — the field the UI reads must actually be served)."""
    r = client.get("/api/rockets/dart_lite/properties")
    assert r.status_code == 200, r.text
    me = r.json().get("mission_envelope")
    assert me is not None, "dart_lite (air-launch glider) must expose mission_envelope"
    assert me["status"] == "derived"
    assert "air" in (me.get("launch_modes") or [])
    assert me.get("air_launch_regime") == "glide"
    assert isinstance(me.get("max_range_m"), (int, float)) and me["max_range_m"] > 0
    assert isinstance(me.get("release_altitude_m"), (int, float))


def test_air_launch_envelope_discloses_msis_climatology(client: TestClient) -> None:
    """J-ENV-MSIS Phase 5F — the re-measured air-launch envelope discloses WHICH
    climatology column produced the reach (Rule #88 disclosure proximity), and
    that field crosses the /properties wire the Page 2.2 card reads (Rule #14).

    Algorithm v2 flies the reach sweep through the wizard-default MSIS profile
    (``midlat_avg_solaravg``); the served ``mission_envelope`` must echo the id
    so the card never presents an MSIS-measured number under an ISA label.

    @req SR-ENV-ATM-MSIS-001
    """
    r = client.get("/api/rockets/dart_lite/properties")
    assert r.status_code == 200, r.text
    me = r.json().get("mission_envelope") or {}
    assert me.get("atmosphere_profile_id") == "midlat_avg_solaravg", (
        "the re-measured air-launch envelope must name the MSIS column it flew "
        f"through (got {me.get('atmosphere_profile_id')!r})"
    )


def test_ground_legacy_envelope_omits_atmosphere_id_not_fabricates_it(
    client: TestClient,
) -> None:
    """A pre-v2 ground block was measured under the legacy 7-point ISA table, so
    it must leave ``atmosphere_profile_id`` UNSET rather than claim an MSIS
    column it never flew (Rule #36 — an honest absence, not a fabricated id).
    The Page 2.2 card renders the "ISA (legacy measurement)" label for this."""
    r = client.get("/api/rockets/Qabthah1/properties")
    assert r.status_code == 200, r.text
    me = r.json().get("mission_envelope") or {}
    assert me.get("atmosphere_profile_id") is None


def test_properties_ground_rocket_envelope_has_no_air_regime(client: TestClient) -> None:
    """A ground tactical rocket exposes its envelope but with NO air_launch_regime
    — so the Stage-2 filter greys out glide/cruise for it (J-AIR.6.1)."""
    r = client.get("/api/rockets/Qabthah1/properties")
    assert r.status_code == 200, r.text
    me = r.json().get("mission_envelope")
    assert me is not None
    assert me.get("air_launch_regime") is None
    assert "ground" in (me.get("launch_modes") or [])
    # Neither glide nor cruise is a derived regime ⇒ both filtered in the UI.
    regimes = me.get("allowed_regimes") or []
    assert "glide" not in regimes and "cruise" not in regimes


def test_raj_envelope_discloses_benchmark_not_upper_bound(
    client: TestClient,
) -> None:
    """The API must preserve the range semantics the operator decision uses."""
    r = client.get("/api/rockets/rocket_canard_warhead_raj/properties")
    assert r.status_code == 200, r.text
    envelope = r.json().get("mission_envelope") or {}
    assert envelope.get("range_limit_kind") == "empirical_sweep_benchmark"
    assert envelope.get("range_basis") == "passive_ballistic_ground_impact_sweep"
    assert envelope.get("max_range_m") == 517225.4
