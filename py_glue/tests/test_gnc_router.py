"""Phase 12.6 J-12.6.2 — Tests for the GNC config FastAPI router.

Covers the three endpoints the wizard binds to:

  * POST /api/gnc-config/validate        — happy + sad + partial
  * POST /api/gnc-config/compile-to-sim  — summary + 422 on invalid
  * GET  /api/gnc-config/templates       — three vetted starts

All tests use ``TestClient`` against the real ``create_app()``; no
mocking, no fixtures beyond a per-test client. We deliberately do NOT
share state across tests — every endpoint here is referentially
transparent.

@req SR-GNC-001, SR-GNC-005
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

from m13_py.server.app import create_app  # noqa: E402
from m13_py.server.gnc_config import default_gnc_config  # noqa: E402


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


# ---------------------------------------------------------------------------
# 1. /validate — happy path + sad paths
# ---------------------------------------------------------------------------


def _ui_payload() -> dict:
    """The exact JSON shape the UI persists to localStorage."""
    return default_gnc_config().model_dump(by_alias=True)


def test_validate_happy_path(client: TestClient) -> None:
    r = client.post("/api/gnc-config/validate", json=_ui_payload())
    assert r.status_code == 200
    body = r.json()
    assert body["valid"] is True
    assert body["errors"] == []
    assert body["readiness"]["isReady"] is True
    assert body["readiness"]["gaps"] == []
    assert body["config"]["navigation"]["backend"] == "ekf15"


def test_validate_accepts_and_round_trips_guidance_reference_package(
    client: TestClient,
) -> None:
    payload = _ui_payload()
    binding = {
        "schema": "jih-m13-guidance-reference-package-binding.v1",
        "rocketId": "rocket_canard_warhead_raj",
        "caseId": "raj_v4_bl5t1",
        "artifactSha256": "e" * 64,
        "runtimeAcceptance": {
            "schema": "jih-m13-guidance-reference-runtime-acceptance.v1",
            "runtimeStatus": "accepted",
            "verificationScope": "software_sil",
            "hardwareValidationStatus": "hil_deferred",
        },
        "readyForGuidanceReplay": True,
        "readyForControlTuningReference": True,
        "appliedComponents": ["attitude_schedule"],
        "missingComponents": [],
    }
    payload["guidanceReferencePackage"] = binding

    response = client.post("/api/gnc-config/validate", json=payload)
    body = response.json()

    assert response.status_code == 200
    assert body["valid"] is True
    assert body["readiness"]["isReady"] is True
    assert body["config"]["guidanceReferencePackage"] == binding


def test_validate_empty_draft_is_unfinished_but_not_a_failure(client: TestClient) -> None:
    """An empty draft must validate (every section is optional) and
    surface every section as a readiness gap."""
    r = client.post("/api/gnc-config/validate", json={})
    assert r.status_code == 200
    body = r.json()
    assert body["valid"] is True
    assert body["errors"] == []
    assert body["readiness"]["isReady"] is False
    assert set(body["readiness"]["gaps"]) == {
        "sensors", "navigation", "guidance", "control", "allocation",
        "discrete_commands",
    }


def test_validate_returns_200_with_per_field_errors_on_invalid(client: TestClient) -> None:
    """The wizard wants 200 + structured errors, not 422 — so it can
    render inline highlights without parsing FastAPI's default envelope."""
    bad = _ui_payload()
    bad["navigation"]["q"] = [0.01] * 14  # ekf15 needs 15
    r = client.post("/api/gnc-config/validate", json=bad)
    assert r.status_code == 200
    body = r.json()
    assert body["valid"] is False
    # The error must point at navigation, not at a generic root path.
    locs = [e["loc"] for e in body["errors"]]
    assert any("navigation" in loc for loc in locs)
    # Sensors are still valid → readiness should reflect that.
    assert "sensors" not in body["readiness"]["gaps"]


def test_validate_partial_failure_keeps_other_sections(client: TestClient) -> None:
    """If only the navigation section is invalid, the partial reconstruct
    must still surface the other (valid) sections in ``config``."""
    bad = _ui_payload()
    bad["navigation"]["q"] = [-1.0] * 15  # negative diagonals → fails
    bad["guidanceReferencePackage"] = {
        "schema": "jih-m13-guidance-reference-package-binding.v1",
        "rocketId": "rocket_canard_warhead_raj",
        "caseId": "raj_v4_bl5t1",
        "artifactSha256": "e" * 64,
        "readyForGuidanceReplay": True,
        "readyForControlTuningReference": True,
        "appliedComponents": ["attitude_schedule"],
        "missingComponents": [],
    }
    r = client.post("/api/gnc-config/validate", json=bad)
    body = r.json()
    assert body["valid"] is False
    assert body["config"] is not None
    # Sensors / guidance / control / allocation must round-trip.
    assert body["config"]["sensors"] is not None
    assert body["config"]["guidance"]["pnGain"] == 4.0
    assert body["config"]["guidanceReferencePackage"]["caseId"] == "raj_v4_bl5t1"
    # Navigation was dropped from the partial.
    assert body["config"]["navigation"] is None


def test_validate_blocks_blended_without_mixer(client: TestClient) -> None:
    """SR-GNC-004 surfaces as a structured error, not a 500."""
    bad = _ui_payload()
    bad["allocation"] = {"backend": "blended", "mixer": None}
    r = client.post("/api/gnc-config/validate", json=bad)
    body = r.json()
    assert r.status_code == 200
    assert body["valid"] is False
    assert any("mixer" in e["msg"].lower() for e in body["errors"])


def test_validate_blocks_pn_in_boost_phase(client: TestClient) -> None:
    """SR-GNC-003 — PN guidance is a terminal-phase law."""
    bad = _ui_payload()
    bad["guidance"]["perPhase"]["boost"] = "pn"
    r = client.post("/api/gnc-config/validate", json=bad)
    body = r.json()
    assert body["valid"] is False
    assert any("not valid in phase" in e["msg"] for e in body["errors"])


# ---------------------------------------------------------------------------
# 2. /compile-to-sim — summary + 422 on invalid
# ---------------------------------------------------------------------------


def test_compile_returns_summary_for_valid_draft(client: TestClient) -> None:
    payload = _ui_payload()
    payload["guidanceReferencePackage"] = {
        "schema": "jih-m13-guidance-reference-package-binding.v1",
        "rocketId": "rocket_canard_warhead_raj",
        "caseId": "raj_v4_bl5t1",
        "artifactSha256": "e" * 64,
        "readyForGuidanceReplay": True,
        "readyForControlTuningReference": True,
        "appliedComponents": ["attitude_schedule"],
        "missingComponents": [],
    }
    r = client.post("/api/gnc-config/compile-to-sim", json=payload)
    assert r.status_code == 200
    body = r.json()
    assert isinstance(body["summary"], list) and len(body["summary"]) > 0
    # Compiled blob is keyed canonically — no camelCase here.
    assert body["compiled"]["navigation.backend"] == "ekf15"
    assert body["compiled"]["control.backend"] == "pid-cascade"
    assert body["compiled"]["allocation.backend"] == "fins"
    # PN gain serialised as a fixed-precision string.
    assert body["compiled"]["guidance.pn_gain"] == "4.000"
    assert body["compiled"]["guidance.reference.rocket_id"] == (
        "rocket_canard_warhead_raj"
    )
    assert body["compiled"]["guidance.reference.case_id"] == "raj_v4_bl5t1"
    assert body["compiled"]["guidance.reference.artifact_sha256"] == "e" * 64
    assert body["compiled"]["guidance.reference.replay_ready"] == "true"


def test_compile_returns_422_on_invalid_draft(client: TestClient) -> None:
    """Unlike /validate, /compile-to-sim is the *committed* path —
    invalid drafts must be rejected hard so a downstream sim run can
    never silently consume a bad config."""
    bad = _ui_payload()
    bad["navigation"]["q"] = [0.01] * 5  # ekf15 needs 15
    r = client.post("/api/gnc-config/compile-to-sim", json=bad)
    assert r.status_code == 422


def test_compile_summary_mentions_each_section(client: TestClient) -> None:
    r = client.post("/api/gnc-config/compile-to-sim", json=_ui_payload())
    body = r.json()
    joined = "\n".join(body["summary"])
    assert "Nav:" in joined
    assert "Guid:" in joined
    assert "Ctrl:" in joined
    assert "Alloc:" in joined
    assert "Sensors:" in joined


# ---------------------------------------------------------------------------
# 3. /templates — sanctioned starting points
# ---------------------------------------------------------------------------


def test_templates_returns_sanctioned_set(client: TestClient) -> None:
    # The "sounding" template was REMOVED 2026-05-21 (J-R7.7.5.23, out of
    # scope); _build_templates() now ships exactly the two surviving regimes.
    # This assertion tracks the code (Rule #15) instead of the stale 3-name set.
    r = client.get("/api/gnc-config/templates")
    assert r.status_code == 200
    body = r.json()
    names = {t["name"] for t in body["templates"]}
    assert names == {"single_stage_tactical", "boost_glide"}


def test_every_template_is_release_ready(client: TestClient) -> None:
    """Each template must pass ``is_ready()`` straight out of the box —
    the wizard guarantees that loading a template lands a complete draft.
    """
    body = client.get("/api/gnc-config/templates").json()
    for t in body["templates"]:
        cfg = t["config"]
        # All five required sections present.
        for key in ("sensors", "navigation", "guidance", "control", "allocation"):
            assert cfg[key] is not None, f"{t['name']} missing {key}"


def test_boost_glide_template_uses_blended_with_mixer(client: TestClient) -> None:
    """Smoke-test that the templates exercise the cross-validator
    (a regression guard against silently dropping the mixer field)."""
    body = client.get("/api/gnc-config/templates").json()
    bg = next(t for t in body["templates"] if t["name"] == "boost_glide")
    assert bg["config"]["allocation"]["backend"] == "blended"
    assert bg["config"]["allocation"]["mixer"]


def test_template_round_trips_through_validate(client: TestClient) -> None:
    """Every template must be accepted by /validate without errors —
    the templates are *the* sanctioned starting points, so this is the
    canonical contract."""
    templates = client.get("/api/gnc-config/templates").json()["templates"]
    for t in templates:
        r = client.post("/api/gnc-config/validate", json=t["config"])
        body = r.json()
        assert body["valid"] is True, f"{t['name']} failed validate: {body['errors']}"
        assert body["readiness"]["isReady"] is True


def test_template_round_trips_through_compile(client: TestClient) -> None:
    templates = client.get("/api/gnc-config/templates").json()["templates"]
    for t in templates:
        r = client.post("/api/gnc-config/compile-to-sim", json=t["config"])
        assert r.status_code == 200, f"{t['name']} failed compile"
        assert "navigation.backend" in r.json()["compiled"]
