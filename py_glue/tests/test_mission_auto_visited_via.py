"""J-NCS.B3 — Tests for ``SimulationScenarioDraft.auto_visited_via`` template provenance.

The B3 contract:

* ``SimulationScenarioDraft.auto_visited_via`` is ``Optional[str]`` — operator-
  authored drafts leave it ``None``; templates set it explicitly
  (the J-NCS.B1 ballistic-baseline template sets it to
  ``"ballistic-baseline"``).
* ``_build_completion_ratio`` forwards it into
  ``CompletionRatio.auto_visited_via`` verbatim.
* ``SimulationScenarioSignManifest.completion_ratio.auto_visited_via`` rides
  through the signed_hash (Rule #67 tampering protection).
* The audit row notes carry it after the existing completion + skipped
  + acknowledged fields, so the certification reviewer can distinguish
  "operator skipped pages by accident" from "operator accepted a vetted
  baseline" by grep alone.
* Backward compat — pre-B3 stored drafts (no ``autoVisitedVia`` in the
  JSON) load with ``None``, the sign still works, the audit row omits
  the tag, the signed_hash matches the pre-B3 algorithm.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import pytest

from m13_py.server import audit, missions, scenarios, vehicles
from m13_py.server.missions import SimulationScenarioDraft, _build_completion_ratio
from m13_py.server.scenarios import BALLISTIC_BASELINE_TEMPLATE_ID


# ---------------------------------------------------------------------------
# Pydantic model — operator-authored vs template-authored
# ---------------------------------------------------------------------------


def test_mission_draft_auto_visited_via_default_none() -> None:
    """Operator-authored draft leaves the field ``None``."""
    d = SimulationScenarioDraft()
    assert d.auto_visited_via is None


def test_mission_draft_auto_visited_via_accepts_template_id() -> None:
    d = SimulationScenarioDraft(auto_visited_via=BALLISTIC_BASELINE_TEMPLATE_ID)
    assert d.auto_visited_via == "ballistic-baseline"


def test_mission_draft_auto_visited_via_rejects_oversize() -> None:
    """Rule #14 envelope guard — 128 chars max (room for future namespaced ids)."""
    with pytest.raises(ValueError):
        SimulationScenarioDraft(auto_visited_via="x" * 200)


def test_mission_draft_auto_visited_via_camel_alias() -> None:
    """Rule #14 — camelCase wire alias resolves to snake_case Python field."""
    d = SimulationScenarioDraft.model_validate(
        {"autoVisitedVia": BALLISTIC_BASELINE_TEMPLATE_ID}
    )
    assert d.auto_visited_via == "ballistic-baseline"


def test_mission_draft_auto_visited_via_round_trip_camel_alias() -> None:
    d = SimulationScenarioDraft(auto_visited_via=BALLISTIC_BASELINE_TEMPLATE_ID)
    wire = d.model_dump(mode="json", by_alias=True)
    assert wire["autoVisitedVia"] == "ballistic-baseline"


# ---------------------------------------------------------------------------
# _build_completion_ratio — forwards verbatim into CompletionRatio
# ---------------------------------------------------------------------------


def test_completion_ratio_carries_auto_visited_via() -> None:
    d = SimulationScenarioDraft(auto_visited_via=BALLISTIC_BASELINE_TEMPLATE_ID)
    ratio = _build_completion_ratio(d)
    assert ratio.auto_visited_via == "ballistic-baseline"


def test_completion_ratio_omits_auto_visited_via_when_none() -> None:
    """Operator-authored draft → ratio.auto_visited_via is None."""
    d = SimulationScenarioDraft()
    ratio = _build_completion_ratio(d)
    assert ratio.auto_visited_via is None


def test_completion_ratio_auto_visited_via_does_not_affect_pages() -> None:
    """The provenance tag is metadata — it must NOT inflate visited/total."""
    d = SimulationScenarioDraft(
        visited_pages=["mission-type"],
        auto_visited_via=BALLISTIC_BASELINE_TEMPLATE_ID,
    )
    ratio = _build_completion_ratio(d)
    assert ratio.visited_pages == ["mission-type"]
    assert ratio.total_pages == 9
    assert len(ratio.skipped_pages) == 8
    assert ratio.ratio == pytest.approx(1 / 9)


# ---------------------------------------------------------------------------
# Backward compat — pre-B3 stored drafts load cleanly with None
# ---------------------------------------------------------------------------


def test_mission_draft_legacy_json_loads_with_none_auto_visited_via() -> None:
    """Pre-B3 stored draft has no ``autoVisitedVia`` key; loads with ``None``."""
    legacy_json = {
        "missionType": "ballistic",
        "visitedPages": ["mission-type"],
        # NB: no autoVisitedVia field
    }
    d = SimulationScenarioDraft.model_validate(legacy_json)
    assert d.auto_visited_via is None
    ratio = _build_completion_ratio(d)
    assert ratio.auto_visited_via is None


# ---------------------------------------------------------------------------
# Template factory — _baseline_mission_draft populates the tag
# ---------------------------------------------------------------------------


def test_baseline_mission_draft_carries_template_id() -> None:
    """The J-NCS.B1 template factory must set auto_visited_via."""
    base = scenarios._baseline_mission_draft()
    assert base["autoVisitedVia"] == BALLISTIC_BASELINE_TEMPLATE_ID


def test_ballistic_baseline_scenario_mission_draft_has_template_id() -> None:
    """End-to-end — the full scenario's mission draft carries the tag."""
    scen = scenarios._build_ballistic_baseline_scenario()
    assert scen.mission_draft["autoVisitedVia"] == "ballistic-baseline"


def test_ballistic_baseline_scenario_mission_draft_includes_provenance() -> None:
    """The template's mission_draft dict carries `autoVisitedVia`.

    NB: the full dict has scenario-wrapper fields (`missionClass`,
    `regime`) that aren't part of SimulationScenarioDraft proper — those live in
    the scenarios envelope, not the mission. So we don't validate the
    whole dict; we just confirm the new provenance key is wired through
    (the wizard's loadTemplate path will Object.assign only the
    SimulationScenarioDraft-shaped subset).
    """
    scen = scenarios._build_ballistic_baseline_scenario()
    assert "autoVisitedVia" in scen.mission_draft
    assert scen.mission_draft["autoVisitedVia"] == "ballistic-baseline"


# ---------------------------------------------------------------------------
# Sign-time wire path — audit row notes carry the provenance
# ---------------------------------------------------------------------------


_VEHICLE_DRAFT_SHAPE = {
    "name": "TestRocket",
    "family": "single_stage_tactical",
    "source": "clone",
    "cloneSource": "Qabthah1",
    "missionClass": "single-stage",
    "frame": {
        "lengthM": 1.5,
        "diameterM": 0.13,
        "finenessRatio": 11.5,
        "wallThicknessMm": 2.0,
    },
    "stages": [
        {
            "index": 1,
            "name": "Booster",
            "finConfig": "X",
            "finCount": 4,
        }
    ],
}


@pytest.fixture
def signed_vehicle(monkeypatch, tmp_path):
    """Fresh persistence + a signed vehicle dependency for Rule #75 chain."""
    # Vehicle persistence isolation
    monkeypatch.setattr(vehicles, "_DB_PATH", tmp_path / "vehicles.sqlite")
    vehicles._simulate_restart_for_tests()
    # Mission persistence isolation
    monkeypatch.setattr(missions, "_DB_PATH", tmp_path / "missions.sqlite")
    missions._simulate_restart_for_tests()
    # Audit isolation
    monkeypatch.setattr(audit, "_DB_PATH", tmp_path / "audit.sqlite")
    audit._simulate_restart_for_tests()
    # Create + sign a vehicle so the Rule #75 pin resolves
    draft = vehicles.VehicleDraft.model_validate(_VEHICLE_DRAFT_SHAPE)
    v = vehicles.create_vehicle(draft, actor="test")
    vehicles.sign_vehicle(
        v.id,
        vehicles.SignRequest(summary="t", acknowledgePartial=True),
        actor="test",
    )
    # The sign mutates the in-memory record but `vehicles.sign_vehicle`
    # returns the freshly signed record; re-fetch to get the signed_hash.
    return vehicles.get_vehicle(v.id)


_COMPLETE_MISSION_DRAFT = {
    "missionType": "ballistic",
    "launchSite": {
        "country": "SA",
        "siteName": "T1",
        "latDeg": 24.0,
        "lonDeg": 45.0,
        "altM": 600.0,
    },
    "launchSetup": {
        "elevationDeg": 5.0,
        "azimuthDeg": 90.0,
        "windowStart": None,
        "windowEnd": None,
    },
    "targetType": "stationary",
    "target": {
        "type": "stationary",
        "latDeg": 26.0,
        "lonDeg": 46.0,
        "altM": 0.0,
        "radiusM": 100.0,
        "cepM": 50.0,
    },
}


def test_sign_mission_audit_row_carries_auto_visited_via(
    signed_vehicle, monkeypatch
) -> None:
    """End-to-end: load template → sign → audit row contains the tag."""
    # Build a mission draft with template provenance + the vehicle pin.
    # The completeness gate (Rule #82 founding pre-check) requires
    # launchSite + targetType — the template ALSO meets these by
    # construction, but `auto_visited_via` is orthogonal.
    payload = dict(_COMPLETE_MISSION_DRAFT)
    payload["vehicleId"] = signed_vehicle.id
    payload["visitedPages"] = []  # Operator skipped every page
    payload["autoVisitedVia"] = BALLISTIC_BASELINE_TEMPLATE_ID
    d = SimulationScenarioDraft.model_validate(payload)
    rec = missions.create_simulation_scenario(d, actor="test")

    # Sign with acknowledge_partial=True (Rule #82 — 0/9 partial accepted)
    signed = missions.sign_simulation_scenario(
        rec.id,
        missions.SignRequest(summary="template signed", acknowledge_partial=True),
        actor="test",
    )

    # The manifest's completion_ratio carries the tag
    assert signed.signed_manifest is not None
    assert signed.signed_manifest.completion_ratio is not None
    assert (
        signed.signed_manifest.completion_ratio.auto_visited_via
        == "ballistic-baseline"
    )

    # Verify the audit row's notes field contains the tag.
    # NB: read `_ENTRIES` directly — `audit.list_entries()` is a FastAPI
    # route handler that expects `limit` to be resolved by the framework
    # to a `Query` instance, not callable as a plain function.
    found = False
    for entry in audit._ENTRIES:
        if entry.action == "approve" and entry.stageId == "mission":
            if "auto_visited_via=ballistic-baseline" in (entry.notes or ""):
                found = True
                break
    assert found, "audit row notes must contain 'auto_visited_via=ballistic-baseline'"


def test_sign_mission_audit_row_omits_auto_visited_via_for_operator_drafts(
    signed_vehicle, monkeypatch
) -> None:
    """Operator-authored draft → audit row note does NOT mention auto_visited_via."""
    payload = dict(_COMPLETE_MISSION_DRAFT)
    payload["vehicleId"] = signed_vehicle.id
    payload["visitedPages"] = sorted(missions.SIMULATION_SCENARIO_AUTHORING_PAGES)
    # NB: no autoVisitedVia
    d = SimulationScenarioDraft.model_validate(payload)
    rec = missions.create_simulation_scenario(d, actor="test")
    signed = missions.sign_simulation_scenario(
        rec.id,
        missions.SignRequest(summary="operator signed"),
        actor="test",
    )

    # Manifest carries None
    assert signed.signed_manifest is not None
    assert signed.signed_manifest.completion_ratio is not None
    assert signed.signed_manifest.completion_ratio.auto_visited_via is None

    # Audit row must NOT contain auto_visited_via
    for entry in audit._ENTRIES:
        if (
            entry.action == "approve"
            and entry.stageId == "mission"
            and entry.artifactHash == signed.signed_hash
        ):
            assert "auto_visited_via" not in (entry.notes or "")
            return
    pytest.fail("could not locate the mission sign audit row")


# ---------------------------------------------------------------------------
# Rule #67 — signed_hash binds the auto_visited_via (tampering protection)
# ---------------------------------------------------------------------------


def test_signed_hash_changes_when_auto_visited_via_changes(
    signed_vehicle, monkeypatch
) -> None:
    """Rule #67 — tampering with auto_visited_via post-sign must move the hash."""
    payload_with = dict(_COMPLETE_MISSION_DRAFT)
    payload_with["vehicleId"] = signed_vehicle.id
    payload_with["visitedPages"] = []
    payload_with["autoVisitedVia"] = BALLISTIC_BASELINE_TEMPLATE_ID
    d_with_tag = SimulationScenarioDraft.model_validate(payload_with)

    payload_without = dict(_COMPLETE_MISSION_DRAFT)
    payload_without["vehicleId"] = signed_vehicle.id
    payload_without["visitedPages"] = []
    # No autoVisitedVia
    d_without_tag = SimulationScenarioDraft.model_validate(payload_without)

    from m13_py.server.missions import (
        _build_simulation_scenario_sign_manifest,
        _manifest_hash,
    )

    ratio_with = _build_completion_ratio(d_with_tag)
    ratio_without = _build_completion_ratio(d_without_tag)

    m_with = _build_simulation_scenario_sign_manifest(
        d_with_tag,
        vehicle_signed_hash=signed_vehicle.signed_hash,
        completion_ratio=ratio_with,
    )
    m_without = _build_simulation_scenario_sign_manifest(
        d_without_tag,
        vehicle_signed_hash=signed_vehicle.signed_hash,
        completion_ratio=ratio_without,
    )

    hash_with = _manifest_hash(m_with)
    hash_without = _manifest_hash(m_without)
    assert hash_with != hash_without, (
        "auto_visited_via must enter the signed_hash so post-sign tampering "
        "moves the hash (Rule #67)"
    )
