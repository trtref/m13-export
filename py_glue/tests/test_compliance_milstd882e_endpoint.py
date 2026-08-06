"""J-R3.10.2 — MIL-STD-882E endpoint contract tests.

Locks the shape of the three MIL-STD-882E-related surfaces:

  1. ``/api/compliance/standards`` now lists MIL-STD-882E under
     ``available`` (was pending) with the
     ``mil_std_safety_officer_required`` flag set so the UI surfaces
     the gate analogous to DO-178C's ``dal_a_reviewer_required``.
  2. ``/api/compliance/milstd882e`` returns the harvested YAML
     verbatim (44 hazards + 4 severity rows + risk rollup).
  3. ``/api/compliance/milstd882e/summary`` returns the per-severity
     rollup that the dashboard heatmap consumes.

Classification anchors (locked here so a future analyst re-rating
fails CI rather than silently re-colouring the heatmap):

  - Severity I bucket has 8 hazards today (see populator
    `_FAULT_SEVERITY` heuristic).
  - Severity II bucket has 23 hazards today.
  - Severity III bucket has 11 hazards.
  - Severity IV bucket has 2 hazards.
  - Every non-empty severity bucket is ``partial`` today (mitigations
    verified via FDIR test, probabilities deferred to safety officer).

@req SR-CMP-MILSTD882E-001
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
# /api/compliance/standards — MIL-STD-882E now lists as available
# ---------------------------------------------------------------------------


def test_standards_index_lists_milstd882e_as_available(client: TestClient) -> None:
    r = client.get("/api/compliance/standards")
    assert r.status_code == 200
    payload = r.json()
    names = {s["standard"] for s in payload["available"]}
    assert "MIL-STD-882E" in names, (
        f"MIL-STD-882E not advertised as available: {names}"
    )


def test_standards_index_removes_milstd882e_from_pending(client: TestClient) -> None:
    r = client.get("/api/compliance/standards")
    pending_names = {s["standard"] for s in r.json()["pending"]}
    assert "MIL-STD-882E" not in pending_names


def test_standards_index_milstd882e_carries_required_fields(client: TestClient) -> None:
    r = client.get("/api/compliance/standards")
    row = next(s for s in r.json()["available"] if s["standard"] == "MIL-STD-882E")
    assert row["status"] == "available"
    assert row["endpoint"] == "/api/compliance/milstd882e"
    assert row["summary_endpoint"] == "/api/compliance/milstd882e/summary"
    assert row.get("mil_std_safety_officer_required") is True
    assert row["hazard_count"] == 44
    assert isinstance(row["freshness"], dict)


# ---------------------------------------------------------------------------
# /api/compliance/milstd882e  (verbatim catalog)
# ---------------------------------------------------------------------------


def test_milstd882e_full_endpoint_returns_yaml_payload(client: TestClient) -> None:
    r = client.get("/api/compliance/milstd882e")
    assert r.status_code == 200
    payload = r.json()
    assert payload["schema"] == "jihad.standards.milstd882e"
    assert payload["standard"] == "MIL-STD-882E"
    assert payload["hazard_count_total"] == 44
    assert len(payload["hazard_records"]) == 44
    assert len(payload["severity_rows"]) == 4


def test_milstd882e_full_payload_records_have_required_fields(client: TestClient) -> None:
    r = client.get("/api/compliance/milstd882e")
    rec = r.json()["hazard_records"][0]
    for required in (
        "hazard_id", "fm_id", "fault", "category",
        "severity", "severity_name", "severity_rationale",
        "probability", "probability_status", "risk_level",
        "recovery_action", "detection_target_ms", "recovery_target_ms",
        "test_id", "test_id_present", "test_reference_resolved",
        "test_locations", "req_ids", "req_ids_present", "req_ids_missing",
        "mitigation_status", "verification_issues",
    ):
        assert required in rec, f"missing field {required!r} in hazard record"


def test_milstd882e_severity_categories_complete(client: TestClient) -> None:
    """All 4 MIL-STD-882E §4.3.3 categories present in severity_rows."""
    r = client.get("/api/compliance/milstd882e")
    rows = r.json()["severity_rows"]
    severities = {row["severity"] for row in rows}
    assert severities == {"I", "II", "III", "IV"}


def test_milstd882e_probabilities_all_deferred(client: TestClient) -> None:
    """No flight-history data yet → every probability is deferred."""
    r = client.get("/api/compliance/milstd882e")
    for rec in r.json()["hazard_records"]:
        assert rec["probability"] is None
        assert rec["probability_status"] == "deferred_milstd_safety_officer"


# ---------------------------------------------------------------------------
# /api/compliance/milstd882e/summary  (heatmap rollup)
# ---------------------------------------------------------------------------


def test_milstd882e_summary_has_4_severity_rows(client: TestClient) -> None:
    r = client.get("/api/compliance/milstd882e/summary")
    assert r.status_code == 200
    payload = r.json()
    assert payload["severity_order"] == ["I", "II", "III", "IV"]
    assert len(payload["severity_rows"]) == 4


def test_milstd882e_summary_hazard_counts_locked(client: TestClient) -> None:
    """Lock the populator's _FAULT_SEVERITY classification counts.

    A future re-rating by a safety analyst SHOULD update this test
    (and the populator) deliberately, not silently.
    """
    r = client.get("/api/compliance/milstd882e/summary")
    rows = {row["severity"]: row for row in r.json()["severity_rows"]}
    assert rows["I"]["hazard_count"] == 8       # Catastrophic
    assert rows["II"]["hazard_count"] == 23     # Critical
    assert rows["III"]["hazard_count"] == 11    # Marginal
    assert rows["IV"]["hazard_count"] == 2      # Negligible
    # Sanity: severity totals add up to the global count.
    assert sum(row["hazard_count"] for row in rows.values()) == 44


def test_milstd882e_summary_does_not_promote_symbolic_test_names(
    client: TestClient,
) -> None:
    r = client.get("/api/compliance/milstd882e/summary")
    for row in r.json()["severity_rows"]:
        if row["hazard_count"] > 0:
            assert row["mitigated_count"] == 0
            assert row["unmitigated_count"] == row["hazard_count"]


def test_milstd882e_summary_every_bucket_is_deferred_until_refs_resolve(
    client: TestClient,
) -> None:
    r = client.get("/api/compliance/milstd882e/summary")
    for row in r.json()["severity_rows"]:
        if row["hazard_count"] > 0:
            assert row["status"] == "deferred_milstd_safety_officer"
            assert "probability_rating_deferred_to_safety_officer" in row["deferred_claims"]


def test_milstd882e_summary_risk_rollup_conservative_default(client: TestClient) -> None:
    """Without probabilities, risk_rollup is the conservative-default:

    - Cat I → HIGH
    - Cat II → HIGH
    - Cat III → SERIOUS
    - Cat IV → MEDIUM

    HIGH count must therefore equal Cat I + Cat II hazards.
    """
    r = client.get("/api/compliance/milstd882e/summary")
    payload = r.json()
    rollup = payload["risk_rollup"]
    rows = {row["severity"]: row for row in payload["severity_rows"]}
    expected_high = rows["I"]["hazard_count"] + rows["II"]["hazard_count"]
    expected_serious = rows["III"]["hazard_count"]
    expected_medium = rows["IV"]["hazard_count"]
    assert rollup["high"] == expected_high
    assert rollup["serious"] == expected_serious
    assert rollup["medium"] == expected_medium
    assert rollup["low"] == 0


def test_milstd882e_summary_status_totals_aggregate_severity_statuses(client: TestClient) -> None:
    r = client.get("/api/compliance/milstd882e/summary")
    payload = r.json()
    totals = payload["severity_status_totals"]
    counted = sum(totals.values())
    assert counted == len(payload["severity_rows"])


def test_milstd882e_summary_freshness_chip_present(client: TestClient) -> None:
    r = client.get("/api/compliance/milstd882e/summary")
    fresh = r.json()["freshness"]
    assert "generated_utc" in fresh
    assert "age_days" in fresh
    assert isinstance(fresh.get("age_days"), (int, float)) or fresh.get("age_days") is None


# ---------------------------------------------------------------------------
# Categories sanity — every fault gets a non-uncategorized bucket
# ---------------------------------------------------------------------------


def test_milstd882e_categories_cover_all_hazards(client: TestClient) -> None:
    r = client.get("/api/compliance/milstd882e")
    payload = r.json()
    categories = {rec["category"] for rec in payload["hazard_records"]}
    # The populator's `_category_for` heuristic should cover all 44
    # fault names today.  If a new fault category lands without a
    # matching rule, the populator emits `uncategorized` and this
    # test fails — a deliberate gate so categorization stays in sync.
    assert "uncategorized" not in categories, (
        f"Some hazards landed in uncategorized: {categories}"
    )
    # Expected categories (a populator change updates this set):
    assert categories == {
        "sensor", "actuator", "power", "comms",
        "rt_scheduling", "safety_critical", "ota", "propulsion_dynamics",
    }
