# SPDX-License-Identifier: Apache-2.0
"""Phase 19 Sensitivity Analysis endpoint wire tests (J-FAULT.19.x).

Verifies the /api/runs/sensitivity endpoint:
  - Builds + returns SensitivityReport
  - Filters active dims (σ > 0 only)
  - Caps total trials (Rule #13 fail-loud on overshoot)
  - Ranks dims by contribution_pct (largest first)
  - Discloses skipped dims honestly (Rule #36)
  - Deterministic per base_seed (Rule #20)

@req SR-SIM-SENSITIVITY-001 Rule #13 Rule #20 Rule #23 Rule #36
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server import create_app


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


def _base_run() -> dict:
    """A minimal RunRequest that produces a finite trajectory.

    Uses a real catalog rocket so Rule #68 catalog integrity verify passes.
    """
    return {
        "preset": "aim9_lite",
        "integration_frame": "flat_ned",
        "duration": 30.0,
        "dt": 0.01,
    }


# ────────────────────────────────────────────────────────────────────
# Rule #29 essentials: positive + negative + edge + smoke
# ────────────────────────────────────────────────────────────────────

def test_sensitivity_endpoint_returns_report_with_zero_active_dims(client: TestClient) -> None:
    """No σ > 0 ⇒ empty ranking + honest note (Rule #36)."""
    req = {
        "run": _base_run(),
        "dispersions": {},  # all defaults = 0
        "n_runs_per_dim": 10,
        "base_seed": 42,
        "max_total_trials": 100,
    }
    r = client.post("/api/runs/sensitivity", json=req)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["n_dims_tested"] == 0
    assert body["dimensions"] == []
    assert body["total_trials"] == 1  # just the baseline
    assert body["note"] is not None
    assert "no active dispersions" in body["note"].lower()


def test_sensitivity_endpoint_ranks_single_active_dim(client: TestClient) -> None:
    """1 active σ ⇒ 1 ranked dim with rank=1."""
    req = {
        "run": _base_run(),
        "dispersions": {"wind_sigma_mps": 5.0},
        "n_runs_per_dim": 5,
        "base_seed": 42,
        "max_total_trials": 100,
    }
    r = client.post("/api/runs/sensitivity", json=req)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["n_dims_tested"] == 1
    assert body["total_trials"] == 1 + 1 * 5
    assert len(body["dimensions"]) == 1
    d = body["dimensions"][0]
    assert d["dimension_name"] == "wind_sigma_mps"
    assert d["sigma_value"] == 5.0
    assert d["rank"] == 1


def test_sensitivity_endpoint_ranks_multiple_dims_by_contribution(client: TestClient) -> None:
    """3 active σ ⇒ 3 ranked dims sorted by contribution_pct desc."""
    req = {
        "run": _base_run(),
        "dispersions": {
            "wind_sigma_mps": 10.0,  # larger wind ⇒ probably bigger contribution
            "launch_pitch_sigma_deg": 0.5,
            "launch_heading_sigma_deg": 0.5,
        },
        "n_runs_per_dim": 5,
        "base_seed": 42,
        "max_total_trials": 100,
    }
    r = client.post("/api/runs/sensitivity", json=req)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["n_dims_tested"] == 3
    assert body["total_trials"] == 1 + 3 * 5
    assert len(body["dimensions"]) == 3
    # Ranks must be 1, 2, 3 in order
    assert [d["rank"] for d in body["dimensions"]] == [1, 2, 3]
    # contribution_pct must be sorted descending
    pcts = [d["contribution_pct"] for d in body["dimensions"]]
    assert pcts == sorted(pcts, reverse=True)


def test_sensitivity_endpoint_rejects_trial_count_overshoot(client: TestClient) -> None:
    """Rule #13 fail-loud: total_trials > max_total_trials ⇒ HTTP 422."""
    req = {
        "run": _base_run(),
        "dispersions": {
            "wind_sigma_mps": 5.0,
            "launch_pitch_sigma_deg": 0.5,
        },
        "n_runs_per_dim": 100,  # 1 + 2*100 = 201 > max 50
        "base_seed": 42,
        "max_total_trials": 50,
    }
    r = client.post("/api/runs/sensitivity", json=req)
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert detail["rule"].startswith("Rule #13")
    assert detail["total_trials"] == 201
    assert detail["max_total_trials"] == 50
    assert "lower n_runs_per_dim" in detail["message"].lower()


def test_sensitivity_endpoint_deterministic_across_runs(client: TestClient) -> None:
    """Rule #20: same base_seed ⇒ identical ranking."""
    req = {
        "run": _base_run(),
        "dispersions": {
            "wind_sigma_mps": 5.0,
            "launch_pitch_sigma_deg": 0.5,
        },
        "n_runs_per_dim": 5,
        "base_seed": 777,
        "max_total_trials": 100,
    }
    r1 = client.post("/api/runs/sensitivity", json=req)
    r2 = client.post("/api/runs/sensitivity", json=req)
    assert r1.status_code == 200
    assert r2.status_code == 200
    # Rankings + contributions must be bit-identical.
    d1 = r1.json()["dimensions"]
    d2 = r2.json()["dimensions"]
    assert len(d1) == len(d2)
    for a, b in zip(d1, d2):
        assert a["dimension_name"] == b["dimension_name"]
        assert a["rank"] == b["rank"]
        assert a["contribution_pct"] == pytest.approx(b["contribution_pct"], rel=1e-9)


def test_sensitivity_endpoint_filters_zero_sigmas_from_active_set(client: TestClient) -> None:
    """σ = 0 ⇒ dim NOT in ranking even if other dims set in same request."""
    req = {
        "run": _base_run(),
        "dispersions": {
            "wind_sigma_mps": 5.0,
            "launch_pitch_sigma_deg": 0.0,  # NOT active
            "launch_heading_sigma_deg": 0.0,  # NOT active
            "mass_sigma_pct": 3.0,
        },
        "n_runs_per_dim": 5,
        "base_seed": 42,
        "max_total_trials": 100,
    }
    r = client.post("/api/runs/sensitivity", json=req)
    assert r.status_code == 200
    body = r.json()
    names = {d["dimension_name"] for d in body["dimensions"]}
    assert "wind_sigma_mps" in names
    # mass_sigma_pct may be skipped if no mass_override — but it's
    # NOT filtered from the active set by σ value (only by σ > 0).
    # The skip is disclosed via note, not by exclusion from dims.
    assert "launch_pitch_sigma_deg" not in names
    assert "launch_heading_sigma_deg" not in names
    assert body["n_dims_tested"] == 2  # wind + mass


def test_sensitivity_endpoint_discloses_skipped_dims_in_note(client: TestClient) -> None:
    """Rule #36: mass σ without mass_override ⇒ disclosed in note, not silent."""
    req = {
        "run": _base_run(),  # no mass_override in base
        "dispersions": {"mass_sigma_pct": 5.0},
        "n_runs_per_dim": 5,  # min allowed
        "base_seed": 42,
        "max_total_trials": 50,
    }
    r = client.post("/api/runs/sensitivity", json=req)
    assert r.status_code == 200
    body = r.json()
    assert body["note"] is not None
    assert "skipped" in body["note"].lower() or "mass" in body["note"].lower()


def test_sensitivity_endpoint_schema_completeness(client: TestClient) -> None:
    """SensitivityReport must populate all advertised fields (Rule #36 traceability)."""
    req = {
        "run": _base_run(),
        "dispersions": {"wind_sigma_mps": 5.0},
        "n_runs_per_dim": 5,
        "base_seed": 42,
        "max_total_trials": 100,
    }
    r = client.post("/api/runs/sensitivity", json=req)
    assert r.status_code == 200
    body = r.json()
    # Top-level fields
    assert "baseline_miss_m" in body
    assert "n_dims_tested" in body
    assert "n_runs_per_dim" in body
    assert "total_trials" in body
    assert "dimensions" in body
    assert "note" in body
    assert "base_seed" in body
    assert body["base_seed"] == 42
    # Per-entry fields
    if body["dimensions"]:
        d = body["dimensions"][0]
        for field in (
            "dimension_name",
            "sigma_value",
            "cep_isolated_m",
            "cep_delta_m",
            "contribution_pct",
            "n_valid",
            "rank",
        ):
            assert field in d, f"Missing field {field} in SensitivityEntry"
