"""GEODETIC_TARGET_ECEF_MASTER_PLAN §5.1 / Phase 2 — integration-frame field.

The mission draft carries an operator-selected Earth model
``integration_frame ∈ {flat_ned, ecef}`` (no ``auto``). Phase 2 is a PURE
operator choice with no range policy (§5.2) and is DRAFT-LEVEL ONLY (user
DECISION 2026-06-19): authored + persisted on the draft / scenario record but
NOT plumbed into the run payload until the Phase-3 ECEF core lands. These pins
assert that contract:

  * the field defaults to ``None`` and is OMITTED from the draft hash when
    unset, so already-signed missions verify bit-identically (Rule #20 / #67 /
    #78 — the documented ``exclude_none=True`` safety in ``_hash_stability``);
  * an explicit frame round-trips schema → record (camelCase ``integrationFrame``);
  * ``auto`` (and any non-member) is rejected — there is no auto resolution;
  * PHASE 3 — the field IS now a ``RunRequest`` field (snake_case wire) and the
    run-builder forwards it onto the payload so 'ecef' reaches the propagator;
    its None default still drops out of exclude_none dumps (legacy bit-exact);
  * acceptance A4 — no ``FLAT_NED_RANGE_LIMIT_M`` constant exists; building the
    run from a frame-bearing mission emits no range-limit / curvature warning.

@req SR-DSN-SCENARIO-PERSIST-006 Rule #14 Rule #16 Rule #20
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)
os.environ.setdefault(
    "JIHAD_USERS",
    "alice:passa:engineer|approver|viewer,bob:passb:engineer|approver|viewer",
)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from m13_py.server import missions, scenario_run_builder  # noqa: E402
from m13_py.server._run_request_resolution import resolve_run_request  # noqa: E402
from m13_py.server.missions import SimulationScenarioDraft, SimulationScenarioRecord  # noqa: E402
from m13_py.server.schemas import RunRequest  # noqa: E402


def _stationary_draft(**extra) -> SimulationScenarioDraft:
    return SimulationScenarioDraft(
        mission_type="ballistic",
        target_type="stationary",
        target={
            "type": "stationary",
            "lat_deg": 15.396,
            "lon_deg": 44.191,
            "alt_m": 0.0,
            "facility": "",
            "radius_m": 100.0,
            "cep_m": 10.0,
            "tot_s": None,
        },
        **extra,
    )


def test_default_frame_is_none() -> None:
    # The wire default is None (the legacy/unset sentinel), NOT "flat_ned".
    # The UI seeds the explicit "flat_ned" default; the server treats None and
    # "flat_ned" identically (both ⇒ the flat-NED integrator).
    assert SimulationScenarioDraft().integration_frame is None
    assert _stationary_draft().integration_frame is None


def test_none_frame_is_omitted_from_draft_hash() -> None:
    # Rule #67/#78 backward-compat: a draft that never set integration_frame
    # must hash exactly as it did before the field existed. The draft-hash
    # recipe uses exclude_none=True, so an unset (None) field drops out of the
    # canonical dump entirely — already-signed missions keep verifying.
    d = _stationary_draft()
    dump = d.model_dump(by_alias=True, mode="json", exclude_none=True)
    assert "integrationFrame" not in dump

    # The hash of the unset draft equals the hash of the same draft with the
    # field EXPLICITLY None — proving "absent" and "None" are indistinguishable
    # on the wire (the legacy-record load path).
    d_explicit_none = _stationary_draft(integration_frame=None)
    assert missions._draft_hash(d) == missions._draft_hash(d_explicit_none)


def test_authored_flat_ned_enters_the_draft_hash() -> None:
    # Positive direction (the other side of the Rule #20 boundary): an AUTHORED
    # 'flat_ned' is a REAL, hashed authoring choice — distinct from the legacy
    # None/unset draft. This confirms the wizard's freshMissionDraft 'flat_ned'
    # seed is bound into the signed hash (so a new mission's frame choice is
    # tamper-protected, Rule #67), NOT silently collapsed to the None default.
    d_none = _stationary_draft()
    d_flat = _stationary_draft(integration_frame="flat_ned")
    assert missions._draft_hash(d_none) != missions._draft_hash(d_flat)
    # ...and an explicit 'ecef' hashes differently again (no value aliasing).
    d_ecef = _stationary_draft(integration_frame="ecef")
    assert missions._draft_hash(d_flat) != missions._draft_hash(d_ecef)


def test_explicit_frame_round_trips_schema_to_record() -> None:
    # Both members are valid in the SCHEMA (the ecef UI gate is presentation-
    # only); the field persists through SimulationScenarioDraft and SimulationScenarioRecord using the
    # camelCase `integrationFrame` alias.
    for frame in ("flat_ned", "ecef"):
        draft = _stationary_draft(integration_frame=frame)
        wire = draft.model_dump(by_alias=True, mode="json")
        assert wire["integrationFrame"] == frame

        # Re-validate from the camelCase wire dict (the PATCH path).
        reloaded = SimulationScenarioDraft.model_validate(wire)
        assert reloaded.integration_frame == frame

        # And through the scenario record envelope (schema → record).
        rec = SimulationScenarioRecord(id="m1", owner_actor="alice", draft=draft)
        rec_wire = rec.model_dump(by_alias=True, mode="json")
        assert rec_wire["draft"]["integrationFrame"] == frame
        assert (
            SimulationScenarioRecord.model_validate(rec_wire).draft.integration_frame == frame
        )


def test_no_auto_member_and_garbage_rejected() -> None:
    # There is deliberately NO `auto` resolution (§5.1) and the enum is closed.
    for bad in ("auto", "round_earth", "FLAT_NED", "ned", ""):
        with pytest.raises(ValidationError):
            SimulationScenarioDraft(integration_frame=bad)


def test_run_request_system_default_is_ecef() -> None:
    # PHASE 3 REVERSAL (was test_integration_frame_is_not_a_run_request_field):
    # the field is now plumbed onto the run payload so 'ecef' reaches the
    # propagator. It exists on RunRequest under the snake_case wire name (the
    # RunRequest model is snake_case, unlike the camelCase SimulationScenarioDraft), with a
    # system-owned ECEF value for newly-authored clients. The shared execution
    # resolver still recognizes true wire omission/null as a legacy request and
    # converts it to flat-NED before hashing or simulator construction.
    f = RunRequest.model_fields.get("integration_frame")
    assert f is not None
    assert f.default == "ecef"
    origin = {"launch_latitude_deg": 15.3694, "launch_longitude_deg": 44.191}
    dump = RunRequest(preset="x", **origin).model_dump(
        by_alias=True, exclude_none=True
    )
    assert dump["integration_frame"] == "ecef"
    assert dump["round_earth_gravity_model"] == "firing_frame_j2"
    assert (
        RunRequest(preset="x", integration_frame=None, **origin).integration_frame
        == "ecef"
    )
    # both members validate; 'auto' / garbage are rejected (closed enum, §5.1).
    assert (
        RunRequest(preset="x", integration_frame="ecef", **origin).integration_frame
        == "ecef"
    )
    flat = RunRequest(preset="x", integration_frame="flat_ned", **origin)
    assert flat.integration_frame == "flat_ned"
    assert flat.round_earth_gravity_model is None
    assert (
        RunRequest(
            preset="x",
            integration_frame="ecef",
            round_earth_gravity_model="wgs84_j2",
            **origin,
        ).round_earth_gravity_model
        == "wgs84_j2"
    )
    with pytest.raises(ValidationError):
        RunRequest(
            preset="x",
            integration_frame="flat_ned",
            round_earth_gravity_model="firing_frame_j2",
            **origin,
        )
    with pytest.raises(ValidationError):
        RunRequest(preset="x", integration_frame="auto", **origin)


def test_legacy_omitted_or_null_run_frame_resolves_to_flat_ned() -> None:
    """Old wire requests remain executable without inventing a launch origin."""

    for payload in (
        {"preset": "x"},
        {"preset": "x", "integration_frame": None},
    ):
        submitted = RunRequest.model_validate(payload)
        # The model-level authoring default remains ECEF so schema/UI discovery
        # has one current default. Omission is retained separately.
        assert submitted.integration_frame == "ecef"
        assert "integration_frame" not in submitted.model_fields_set

        resolved = resolve_run_request(submitted).request
        assert resolved.integration_frame == "flat_ned"
        assert resolved.round_earth_gravity_model is None

    # Explicit ECEF is not a compatibility request and remains fail-closed.
    with pytest.raises(ValidationError, match="launch_latitude_deg"):
        RunRequest(preset="x", integration_frame="ecef")


def test_apply_mission_draft_emits_frame_but_no_range_limit() -> None:
    # PHASE 3 (was test_apply_mission_draft_never_emits_frame_or_range_limit):
    # building the run payload from a frame-bearing mission now COPIES
    # integration_frame onto the payload under the snake_case RunRequest wire
    # name, so 'ecef' reaches the propagator. But A4 still holds: NO range-limit
    # / curvature key is ever emitted, even at 4000 km (no range policy, §5.2).
    mission = {
        "missionType": "ballistic",
        "integrationFrame": "ecef",
        "targetType": "stationary",
        "targetRelative": {"range_m": 4_000_000.0, "cross_m": 0.0, "altitude_m": 0.0},
        "launchSite": {
            "siteName": "Sanaa",
            "latDeg": 15.3694,
            "lonDeg": 44.191,
            "altM": 2250.0,
        },
    }
    payload: dict = {}
    scenario_run_builder._apply_mission_draft(payload, mission)

    # The frame IS forwarded now (snake_case wire name), value preserved.
    assert payload.get("integration_frame") == "ecef"
    # ...but no range-policy / curvature key is ever emitted, at any range (A4).
    forbidden = {"flat_ned_range_limit_m", "curvature_warning", "integrationFrame"}
    assert forbidden.isdisjoint(payload), (
        f"run payload leaked a range-policy / camelCase key: "
        f"{forbidden.intersection(payload)}"
    )

    # A draft with no authored frame receives the system-owned ECEF policy;
    # this does not come from the rocket catalog.
    default_payload: dict = {}
    scenario_run_builder._apply_mission_draft(
        default_payload, {"missionType": "ballistic"}
    )
    assert default_payload["integration_frame"] == "ecef"


def test_no_flat_ned_range_limit_constant_exists() -> None:
    # A4 — the FLAT_NED_RANGE_LIMIT_M constant does not exist (no range gate).
    from m13_py.server import presets, schemas

    for module in (scenario_run_builder, presets, schemas, missions):
        assert not hasattr(module, "FLAT_NED_RANGE_LIMIT_M"), module.__name__
