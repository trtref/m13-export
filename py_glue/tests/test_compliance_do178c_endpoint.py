"""J-R3.10.1 — DO-178C endpoint contract tests.

Locks the shape of the three DO-178C-related surfaces:

  1. ``/api/compliance/standards`` now lists DO-178C under
     ``available`` (was pending) with the ``dal_a_reviewer_required``
     flag set so the UI surfaces the gate.
  2. ``/api/compliance/do178c`` returns the harvested YAML verbatim
     (385 SRs + 15 objective rows).
  3. ``/api/compliance/do178c/summary`` returns the per-DAL +
     per-objective rollup that the dashboard heatmap consumes.

Classification anchors (locked here so a future threshold tighten
fails CI rather than silently re-colouring the heatmap):

  - DAL D bucket is ``closed`` today (12 SRs, 100 % component
    coverage, all test-verified).
  - DAL A bucket is ``partial`` today (46 SRs, 70 % component
    coverage, 2 % test-file link — MCDC always deferred).
  - DAL bucket ``test_verification_pct`` always equals
    ``verification_breakdown.test / sr_count``.

@req SR-CMP-DO178C-001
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
# /api/compliance/standards — DO-178C now lists as available
# ---------------------------------------------------------------------------


def test_standards_index_lists_do178c_as_available(client: TestClient) -> None:
    r = client.get("/api/compliance/standards")
    assert r.status_code == 200
    payload = r.json()
    names = {s["standard"] for s in payload["available"]}
    assert any("DO-178C" in n for n in names), (
        f"DO-178C not advertised as available: {names}"
    )


def test_standards_index_removes_do178c_from_pending(client: TestClient) -> None:
    """DO-178C was pending in J-R3.10.4; J-R3.10.1 moves it to
    available. The pending list must no longer include it.
    """
    r = client.get("/api/compliance/standards")
    pending_names = {s["standard"] for s in r.json()["pending"]}
    assert "DO-178C" not in pending_names
    # J-R3.10.2 (2026-05-11) moved MIL-STD-882E from pending → available.
    # J-R3.10.3 (2026-05-11) dropped SAE ARP4754A from the roadmap (out of scope).
    # J-R3.10.5 (2026-05-11) dropped ECSS-E-ST-40C from the roadmap (out of scope).
    # Pending list is now empty — all in-scope standards are available.
    assert pending_names == set()


def test_standards_index_do178c_carries_reviewer_flag(client: TestClient) -> None:
    r = client.get("/api/compliance/standards")
    do = next(
        s for s in r.json()["available"] if "DO-178C" in s["standard"]
    )
    assert do["dal_a_reviewer_required"] is True
    assert do["endpoint"] == "/api/compliance/do178c"
    assert do["summary_endpoint"] == "/api/compliance/do178c/summary"


# ---------------------------------------------------------------------------
# /api/compliance/do178c  (verbatim catalog)
# ---------------------------------------------------------------------------


def test_do178c_full_endpoint_returns_yaml_payload(client: TestClient) -> None:
    r = client.get("/api/compliance/do178c")
    assert r.status_code == 200
    payload = r.json()
    assert payload["schema"] == "jihad.standards.do178c"
    # The standard string varies (RTCA DO-178C / EUROCAE ED-12C); we
    # just assert DO-178C is somewhere in it.
    assert "DO-178C" in payload["standard"]
    # sr_count_total must match live SRS.yaml exactly — the freshness
    # test locks this, but we also assert a conservative lower bound
    # here so a drop in SR count fails this test fast.
    assert payload["sr_count_total"] >= 385


def test_do178c_full_endpoint_has_dependencies(client: TestClient) -> None:
    payload = client.get("/api/compliance/do178c").json()
    deps = payload["dependencies"]
    # AIAA G-077 is the V&V anchor; SRS.yaml is the requirements
    # source; manifest is the configuration-management anchor.
    assert "aiaa_g077_vv_evidence" in deps
    assert "srs_yaml" in deps
    assert "fleet_manifest" in deps


def test_do178c_full_endpoint_has_sr_records(client: TestClient) -> None:
    payload = client.get("/api/compliance/do178c").json()
    sr_records = payload["sr_records"]
    # sr_records must exactly match the total SR count — locked by
    # the freshness test, asserted here as a shape contract.
    assert len(sr_records) == payload["sr_count_total"]
    assert len(sr_records) >= 385
    sample = sr_records[0]
    for key in ("id", "dal", "category", "verification", "has_component"):
        assert key in sample


# ---------------------------------------------------------------------------
# /api/compliance/do178c/summary  (heatmap rollup)
# ---------------------------------------------------------------------------


def test_summary_emits_four_dal_rows_in_canonical_order(client: TestClient) -> None:
    payload = client.get("/api/compliance/do178c/summary").json()
    assert payload["dal_order"] == ["A", "B", "C", "D"]
    rows = payload["dal_rows"]
    assert [r["dal"] for r in rows] == ["A", "B", "C", "D"]


def test_summary_dal_counts_sum_to_total(client: TestClient) -> None:
    """A/B/C/D buckets must sum to sr_count_total minus unassigned."""
    payload = client.get("/api/compliance/do178c/summary").json()
    bucket_total = sum(r["sr_count"] for r in payload["dal_rows"])
    full_full = client.get("/api/compliance/do178c").json()
    unassigned = (full_full.get("unassigned_row") or {}).get("sr_count", 0)
    assert bucket_total + unassigned == payload["sr_count_total"]


def test_summary_dal_a_is_partial_with_mcdc_deferred(client: TestClient) -> None:
    """The DAL A bucket today is partial; MCDC is always deferred
    until gcov/llvm-cov lands.
    """
    payload = client.get("/api/compliance/do178c/summary").json()
    dal_a = next(r for r in payload["dal_rows"] if r["dal"] == "A")
    cls = dal_a["classification"]
    assert cls["status"] == "partial"
    assert "mcdc_dal_a_reviewer" in cls["deferred_claims"]


def test_summary_dal_d_is_closed(client: TestClient) -> None:
    """DAL D bucket has full component coverage + test verification
    today — should classify as closed.
    """
    payload = client.get("/api/compliance/do178c/summary").json()
    dal_d = next(r for r in payload["dal_rows"] if r["dal"] == "D")
    cls = dal_d["classification"]
    assert cls["status"] == "closed"
    # No MCDC requirement at DAL D.
    assert "mcdc_dal_a_reviewer" not in cls["deferred_claims"]


def test_summary_classification_pcts_match_row_counts(client: TestClient) -> None:
    """test_verification_pct must equal verification.test / sr_count
    (a regression-grade arithmetic anchor).
    """
    payload = client.get("/api/compliance/do178c/summary").json()
    for row in payload["dal_rows"]:
        expected_pct = round(
            (row["verification_breakdown"]["test"] / row["sr_count"]) * 100.0, 1,
        )
        assert row["classification"]["test_verification_pct"] == expected_pct


def test_summary_status_totals_sum_to_row_count(client: TestClient) -> None:
    payload = client.get("/api/compliance/do178c/summary").json()
    totals = payload["dal_status_totals"]
    assert sum(totals.values()) == len(payload["dal_rows"])


# ---------------------------------------------------------------------------
# Objectives (DO-178C Annex A)
# ---------------------------------------------------------------------------


def test_summary_objectives_have_canonical_status(client: TestClient) -> None:
    payload = client.get("/api/compliance/do178c/summary").json()
    objectives = payload["objectives"]
    assert len(objectives) >= 10, "DO-178C Annex A has ≥ 10 objectives"
    for obj in objectives:
        assert obj["status"] in {"closed", "partial", "deferred_dal_a_reviewer"}
        assert isinstance(obj["mandatory_dals"], list)
        for d in obj["mandatory_dals"]:
            assert d in {"A", "B", "C", "D"}


def test_summary_aiaa_g077_objective_is_closed(client: TestClient) -> None:
    """A-7.1 (Test procedures are correct) is satisfied by the AIAA
    G-077 V&V catalog from J-R3.10.4. Locking it here makes the
    cross-standard dependency visible.
    """
    payload = client.get("/api/compliance/do178c/summary").json()
    a71 = next(
        o for o in payload["objectives"] if o["objective_id"] == "A-7.1"
    )
    assert a71["status"] == "closed"
    assert "aiaa_g077" in a71["jihad_evidence_path"].lower()


def test_summary_a7_mcdc_objective_is_deferred(client: TestClient) -> None:
    """A-7.5 (MCDC coverage at DAL A) requires gcov/llvm-cov which
    has not landed yet. Locked as deferred.
    """
    payload = client.get("/api/compliance/do178c/summary").json()
    a75 = next(
        o for o in payload["objectives"] if o["objective_id"] == "A-7.5"
    )
    assert a75["status"] == "deferred_dal_a_reviewer"
    assert a75["mandatory_dals"] == ["A"]


# ---------------------------------------------------------------------------
# Freshness
# ---------------------------------------------------------------------------


def test_freshness_reports_age_days(client: TestClient) -> None:
    payload = client.get("/api/compliance/do178c/summary").json()
    fresh = payload["freshness"]
    assert isinstance(fresh["age_days"], (int, float))
    assert fresh["age_days"] >= 0
    assert fresh["stale"] is False


def test_inherited_test_inventory_carries_global_counts(client: TestClient) -> None:
    """The DO-178C catalog imports the AIAA G-077 test inventory so
    a reviewer reading do178c.yaml can answer "how many tests?"
    without opening the AIAA YAML.
    """
    payload = client.get("/api/compliance/do178c/summary").json()
    inv = payload["inherited_test_inventory"]
    # If the AIAA catalog is present, the four core counts are
    # there. Defence-in-depth: only assert presence, not value.
    if inv:
        for key in ("cpp_test_cases", "py_test_cases", "vitest_test_cases"):
            assert key in inv
