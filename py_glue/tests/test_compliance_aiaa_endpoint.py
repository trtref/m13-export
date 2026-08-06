"""J-R3.10.6 — Compliance Dashboard endpoint contract tests.

Locks the shape of the three ``/api/compliance/*`` endpoints so the
``ComplianceDashboardView.vue`` heatmap can rely on the wire format
without reading the populator source.

Coverage:

  1. ``GET /api/compliance/standards`` lists AIAA-G-077 as available
     plus the remaining pending standards mapping slots.
  2. ``GET /api/compliance/aiaa_g077`` returns the verbatim YAML
     payload — same SHA-pinned data as the populator emitted.
  3. ``GET /api/compliance/aiaa_g077/summary`` returns the heatmap-
     shaped rollup: 4 block names, per-rocket classifications,
     block-status totals, freshness chip.
  4. Status classification is deterministic — every rocket's
     ``solution_verification`` block is ``closed`` (SHA pin
     guarantees it), every rocket's ``uncertainty_quantification``
     block is ``deferred`` (Monte Carlo deferred to R4.0).
  5. Freshness reports a number for ``age_days`` and the catalog is
     not stale.

@req SR-CMP-DASH-001
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


@pytest.fixture(scope="module")
def client() -> TestClient:
    app = create_app()
    return TestClient(app)


# ---------------------------------------------------------------------------
# /api/compliance/standards
# ---------------------------------------------------------------------------


def test_standards_index_lists_aiaa_as_available(client: TestClient) -> None:
    r = client.get("/api/compliance/standards")
    assert r.status_code == 200
    payload = r.json()
    standards = {s["standard"] for s in payload["available"]}
    assert "AIAA G-077-1998" in standards
    aiaa = next(s for s in payload["available"] if s["standard"] == "AIAA G-077-1998")
    assert aiaa["status"] == "available"
    assert aiaa["endpoint"] == "/api/compliance/aiaa_g077"
    assert aiaa["summary_endpoint"] == "/api/compliance/aiaa_g077/summary"
    assert aiaa["fleet_count"] == 11  # falcon9 removed + asmp_lite + x43_lite added J-R7.7.5.23


def test_standards_index_advertises_pending_slots(client: TestClient) -> None:
    r = client.get("/api/compliance/standards")
    pending = {p["standard"] for p in r.json()["pending"]}
    # J-R3.10.1 (2026-05-11) moved DO-178C from pending → available.
    # J-R3.10.2 (2026-05-11) moved MIL-STD-882E from pending → available.
    # J-R3.10.3 (2026-05-11) SAE ARP4754A dropped from the roadmap (JIHAD is
    #   tactical-aerospace with a DoD/FAA path; civil-airworthiness
    #   system-level ARP is out of scope).
    # J-R3.10.5 (2026-05-11) ECSS-E-ST-40C dropped from the roadmap (JIHAD
    #   is tactical-aerospace, not space-launch; ESA export is not in scope).
    # Pending list is now empty — all 3 in-scope standards are available.
    assert pending == set()


# ---------------------------------------------------------------------------
# /api/compliance/aiaa_g077  (verbatim catalog)
# ---------------------------------------------------------------------------


def test_aiaa_full_endpoint_returns_yaml_payload(client: TestClient) -> None:
    r = client.get("/api/compliance/aiaa_g077")
    assert r.status_code == 200
    payload = r.json()
    assert payload["schema"] == "jihad.standards.aiaa_g077"
    assert payload["standard"] == "AIAA G-077-1998"
    assert payload["fleet_count"] == 11  # J-R7.7.5.23: falcon9 removed + asmp_lite + x43_lite added
    assert len(payload["evidence_records"]) == 11  # J-R7.7.5.23: falcon9 removed + asmp_lite + x43_lite added


def test_aiaa_full_endpoint_includes_global_inventory(client: TestClient) -> None:
    payload = client.get("/api/compliance/aiaa_g077").json()
    inv = payload["global_inventory"]
    # The populator harvests these four counts; positive integers prove
    # the harvest worked.
    for key in ("cpp_test_cases", "py_test_cases", "vitest_test_cases", "playwright_e2e_files"):
        assert isinstance(inv[key], int)
        assert inv[key] > 0


# ---------------------------------------------------------------------------
# /api/compliance/aiaa_g077/summary  (heatmap rollup)
# ---------------------------------------------------------------------------


def test_summary_shape_has_block_names_in_canonical_order(client: TestClient) -> None:
    r = client.get("/api/compliance/aiaa_g077/summary")
    assert r.status_code == 200
    payload = r.json()
    assert payload["block_names"] == [
        "code_verification",
        "solution_verification",
        "validation",
        "uncertainty_quantification",
    ]


def test_summary_carries_environment_models(client: TestClient) -> None:
    """J-ENV-MSIS Phase 5G — the summary surfaces the atmosphere-empirical-
    model evidence entry with per-profile Rule #95 validation-level badges
    (climatology_msis for MSIS columns, standard_isa for the US-Standard
    reference), each pinned by its SHA-256 seal.

    @req SR-ENV-ATM-MSIS-001
    """
    payload = client.get("/api/compliance/aiaa_g077/summary").json()
    models = payload["environment_models"]
    assert isinstance(models, list) and len(models) >= 1
    atm = next(m for m in models if m["id"] == "atmosphere-empirical-model")
    assert atm["group"] == "Environment Models"
    assert "SR-ENV-ATM-MSIS-001" in atm["sr_ids"]
    assert atm["profile_count"] == len(atm["profiles"]) >= 6
    levels = {p["physical_validation_level"] for p in atm["profiles"]}
    assert levels == {"climatology_msis", "standard_isa"}
    for p in atm["profiles"]:
        assert len(p["sha256"]) == 64  # full SHA-256 seal, never truncated


def test_summary_has_one_record_per_fleet_rocket(client: TestClient) -> None:
    payload = client.get("/api/compliance/aiaa_g077/summary").json()
    rockets = {s["rocket_id"] for s in payload["summaries"]}
    expected = {
        # falcon9_s1_lite REMOVED J-R7.7.5.23 (launch_vehicle out of scope).
        # asmp_lite + x43_lite added J-R7.7.5.23 (were in manifest, now in VV evidence).
        "agm88_lite",
        "aim9_lite",
        "asmp_lite",
        "bm21_lite",
        "dart_lite",
        "iskander_lite",
        "meteor_lite",
        "patriot_lite",
        "sm6_lite",
        "tow_lite",
        "x43_lite",
    }
    assert rockets == expected


def test_summary_each_record_has_four_classified_blocks(client: TestClient) -> None:
    payload = client.get("/api/compliance/aiaa_g077/summary").json()
    for rec in payload["summaries"]:
        assert set(rec["blocks"].keys()) == {
            "code_verification",
            "solution_verification",
            "validation",
            "uncertainty_quantification",
        }
        for block_name, classification in rec["blocks"].items():
            assert classification["status"] in {"closed", "partial", "deferred"}
            assert isinstance(classification["closed_claims"], list)
            assert isinstance(classification["deferred_claims"], list)


def test_solution_verification_always_closed(client: TestClient) -> None:
    """The deterministic SHA pin in the manifest is the convergence
    anchor — every rocket's solution_verification block must be at
    least partially closed (closed_claims is non-empty). Today the
    only deferred sub-claim is Richardson order → ``partial``.
    """
    payload = client.get("/api/compliance/aiaa_g077/summary").json()
    for rec in payload["summaries"]:
        sv = rec["blocks"]["solution_verification"]
        assert "deterministic_sha256" in sv["closed_claims"], (
            f"{rec['rocket_id']}.solution_verification missing SHA closed-claim"
        )
        # Richardson order is the only deferred sub-claim today.
        assert sv["deferred_claims"] == ["richardson_order"]
        assert sv["status"] == "partial"


def test_uncertainty_block_is_deferred_today(client: TestClient) -> None:
    """Monte Carlo CEP lives in R4.0 → every rocket's UQ block is
    partial (synthetic dispersion test cited) with monte_carlo_n
    deferred."""
    payload = client.get("/api/compliance/aiaa_g077/summary").json()
    for rec in payload["summaries"]:
        uq = rec["blocks"]["uncertainty_quantification"]
        assert "synthetic_dispersion_test" in uq["closed_claims"]
        assert "monte_carlo_n" in uq["deferred_claims"]
        assert uq["status"] == "partial"


def test_validation_snapshot_carries_drift_columns(client: TestClient) -> None:
    payload = client.get("/api/compliance/aiaa_g077/summary").json()
    for rec in payload["summaries"]:
        snap = rec["validation_snapshot"]
        for key in (
            "reference_cep_m",
            "reference_source",
            "achieved_apogee_km",
            "achieved_range_km",
            "apogee_drift_pct",
            "range_drift_pct",
        ):
            assert key in snap, (
                f"{rec['rocket_id']}.validation_snapshot missing {key}"
            )


def test_block_status_totals_sum_to_records_times_four(client: TestClient) -> None:
    payload = client.get("/api/compliance/aiaa_g077/summary").json()
    totals = payload["block_status_totals"]
    n_records = payload["fleet_count"]
    assert sum(totals.values()) == n_records * 4


def test_freshness_reports_age_days(client: TestClient) -> None:
    payload = client.get("/api/compliance/aiaa_g077/summary").json()
    fresh = payload["freshness"]
    assert isinstance(fresh["age_days"], (int, float))
    assert fresh["age_days"] >= 0
    # Right after population, the catalog should not be stale.
    assert fresh["stale"] is False
    assert fresh["stale_hard"] is False
