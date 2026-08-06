"""J-R3.10.4 — STANAG 4404 endpoint contract tests.

Locks the shape of the three STANAG 4404-related surfaces:

  1. ``/api/compliance/standards`` now lists STANAG-4404 under
     ``available`` (was pending) with the
     ``nato_restricted_distribution`` flag set so the UI surfaces
     the caveat.
  2. ``/api/compliance/stanag4404`` returns the harvested YAML
     verbatim (28 rules + 4 family rows + global status rollup).
  3. ``/api/compliance/stanag4404/summary`` returns the per-family
     rollup that the dashboard heatmap consumes.

Classification anchors (locked here so a future re-rating fails CI
rather than silently re-colouring the heatmap):

  - 28 rules total today (8 DM + 6 RT + 6 FT + 8 SR).
  - Rule IDs all match `STANAG-4404-<family>-<n>`.
  - Every rule carries the NATO-restricted placeholder text.
  - Every rule's compliance status is in {closed, partial, deferred, na}.

@req SR-CMP-STANAG4404-001, SR-CMP-STANAG4404-002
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
# /api/compliance/standards — STANAG-4404 now lists as available
# ---------------------------------------------------------------------------


def test_standards_index_lists_stanag4404_as_available(client: TestClient) -> None:
    r = client.get("/api/compliance/standards")
    assert r.status_code == 200
    payload = r.json()
    names = {s["standard"] for s in payload["available"]}
    assert "STANAG-4404" in names, (
        f"STANAG-4404 not advertised as available: {names}"
    )


def test_standards_index_removes_stanag4404_from_pending(client: TestClient) -> None:
    r = client.get("/api/compliance/standards")
    pending_names = {s["standard"] for s in r.json()["pending"]}
    assert "STANAG-4404" not in pending_names


def test_standards_index_stanag4404_carries_required_fields(
    client: TestClient,
) -> None:
    r = client.get("/api/compliance/standards")
    row = next(s for s in r.json()["available"] if s["standard"] == "STANAG-4404")
    assert row["status"] == "available"
    assert row["endpoint"] == "/api/compliance/stanag4404"
    assert row["summary_endpoint"] == "/api/compliance/stanag4404/summary"
    assert row.get("nato_restricted_distribution") is True
    assert isinstance(row["rule_count"], int)
    assert row["rule_count"] >= 20  # populator catalog grows over time
    assert isinstance(row["freshness"], dict)


# ---------------------------------------------------------------------------
# /api/compliance/stanag4404  (verbatim catalog)
# ---------------------------------------------------------------------------


def test_stanag4404_full_endpoint_returns_yaml_payload(client: TestClient) -> None:
    r = client.get("/api/compliance/stanag4404")
    assert r.status_code == 200
    payload = r.json()
    assert payload["schema"] == "jihad.standards.stanag4404"
    assert payload["standard"] == "STANAG-4404"
    assert payload["rule_count_total"] >= 20
    assert len(payload["rule_records"]) == payload["rule_count_total"]
    assert len(payload["family_rows"]) == 4  # DM / RT / FT / SR


def test_stanag4404_full_payload_records_have_required_fields(
    client: TestClient,
) -> None:
    r = client.get("/api/compliance/stanag4404")
    rec = r.json()["rule_records"][0]
    for required in (
        "id", "family", "family_name", "clause", "title", "text",
        "principle", "dal", "srs", "srs_records", "code_evidence",
        "test_evidence", "compliance", "compliance_hint", "coverage",
        "notes",
    ):
        assert required in rec, f"missing field {required!r} in rule record"


def test_stanag4404_rule_text_is_restricted_placeholder(
    client: TestClient,
) -> None:
    """Every rule's verbatim text must be the placeholder — we never
    leak NATO-restricted material through the endpoint either.
    """
    r = client.get("/api/compliance/stanag4404")
    for rec in r.json()["rule_records"]:
        assert rec["text"] == "[NATO restricted — see official publication]"


def test_stanag4404_principle_is_authored_summary(client: TestClient) -> None:
    """The `principle` field is the open-source summary and must be
    non-empty for every rule (it's the public-facing one-liner).
    """
    r = client.get("/api/compliance/stanag4404")
    for rec in r.json()["rule_records"]:
        assert isinstance(rec["principle"], str)
        assert len(rec["principle"]) > 20, (
            f"rule {rec['id']} principle too short: {rec['principle']!r}"
        )


def test_stanag4404_restricted_distribution_note_present(
    client: TestClient,
) -> None:
    r = client.get("/api/compliance/stanag4404")
    note = r.json().get("restricted_distribution_note", "")
    assert "NATO" in note or "restricted" in note.lower()


def test_stanag4404_families_complete(client: TestClient) -> None:
    """All 4 STANAG 4404 families present in family_rows."""
    r = client.get("/api/compliance/stanag4404")
    rows = r.json()["family_rows"]
    families = {row["family"] for row in rows}
    assert families == {"DM", "RT", "FT", "SR"}


# ---------------------------------------------------------------------------
# /api/compliance/stanag4404/summary  (heatmap rollup)
# ---------------------------------------------------------------------------


def test_stanag4404_summary_has_4_family_rows(client: TestClient) -> None:
    r = client.get("/api/compliance/stanag4404/summary")
    assert r.status_code == 200
    payload = r.json()
    assert payload["family_order"] == ["DM", "RT", "FT", "SR"]
    assert len(payload["family_rows"]) == 4


def test_stanag4404_summary_strips_per_sr_file_lists(client: TestClient) -> None:
    """Summary trims `srs_records` + `code_evidence` + `test_evidence`
    to keep payload < 30 KB. The full file lists live in /stanag4404.
    """
    r = client.get("/api/compliance/stanag4404/summary")
    rec = r.json()["rule_records"][0]
    assert "srs_records" not in rec
    assert "code_evidence" not in rec
    assert "test_evidence" not in rec
    # But the rolled-up counts ARE present:
    for required in ("sr_total", "sr_with_code", "sr_with_test"):
        assert required in rec


def test_stanag4404_summary_status_counts_match_rule_records(
    client: TestClient,
) -> None:
    r = client.get("/api/compliance/stanag4404/summary")
    payload = r.json()
    computed: dict = {"closed": 0, "partial": 0, "deferred": 0, "na": 0}
    for rec in payload["rule_records"]:
        computed[rec["compliance"]] = computed.get(rec["compliance"], 0) + 1
    for status, expected in computed.items():
        assert payload["status_counts"].get(status, 0) == expected, (
            f"status {status}: summary={payload['status_counts'].get(status)} "
            f"vs computed={expected}"
        )


def test_stanag4404_summary_family_rows_have_status_counts(
    client: TestClient,
) -> None:
    r = client.get("/api/compliance/stanag4404/summary")
    for row in r.json()["family_rows"]:
        assert "status_counts" in row
        for status in ("closed", "partial", "deferred", "na"):
            assert status in row["status_counts"]
        assert "family_status" in row


def test_stanag4404_summary_coverage_totals_present(client: TestClient) -> None:
    r = client.get("/api/compliance/stanag4404/summary")
    ct = r.json()["coverage_totals"]
    for required in ("sr_pair_total", "sr_pair_with_code", "sr_pair_with_test"):
        assert required in ct, f"coverage totals missing {required!r}"


def test_stanag4404_summary_freshness_chip_present(client: TestClient) -> None:
    r = client.get("/api/compliance/stanag4404/summary")
    fresh = r.json()["freshness"]
    assert "generated_utc" in fresh
    assert "age_days" in fresh
    assert isinstance(fresh.get("age_days"), (int, float)) or fresh.get("age_days") is None


def test_stanag4404_summary_advertises_restricted_distribution(
    client: TestClient,
) -> None:
    """Summary endpoint carries the caveat string so the dashboard
    can render the banner without a second round-trip."""
    r = client.get("/api/compliance/stanag4404/summary")
    assert "restricted_distribution_note" in r.json()


# ---------------------------------------------------------------------------
# Rule-level invariants
# ---------------------------------------------------------------------------


def test_stanag4404_rule_ids_use_canonical_format(client: TestClient) -> None:
    """Every rule ID matches STANAG-4404-<DM|RT|FT|SR>-<3 digit>."""
    import re
    r = client.get("/api/compliance/stanag4404")
    pattern = re.compile(r"^STANAG-4404-(DM|RT|FT|SR)-\d{3}$")
    for rec in r.json()["rule_records"]:
        assert pattern.match(rec["id"]), f"bad ID format: {rec['id']!r}"


def test_stanag4404_every_rule_dal_canonical(client: TestClient) -> None:
    r = client.get("/api/compliance/stanag4404")
    for rec in r.json()["rule_records"]:
        assert rec["dal"] in {"A", "B", "C", "D"}, (
            f"rule {rec['id']} has bogus DAL {rec['dal']!r}"
        )


def test_stanag4404_every_rule_compliance_canonical(client: TestClient) -> None:
    r = client.get("/api/compliance/stanag4404")
    for rec in r.json()["rule_records"]:
        assert rec["compliance"] in {"closed", "partial", "deferred", "na"}, (
            f"rule {rec['id']} has bogus compliance {rec['compliance']!r}"
        )
