"""J-R7.RULE74.1 — Cross-field invariant tests (Rule #74).

Rule #74 (Cross-Field Invariant Discipline) — SG-10 closure: the
`VehicleDraft` and its nested models MUST reject drafts whose
PAIRS of fields violate physical invariants, not just whose
individual fields exceed per-quantity bounds (Rule #32).

The 4 founding invariants tested here:
  1. CG within frame: mass_properties.{wet,dry}.cg_x_m ≤ frame.length_m
  2. Wall under radius: wall_thickness_mm < (diameter_m × 500) — mm vs m
  3. Payload within wet mass: payload_mass_kg ≤ wet.mass_kg
  4. Propellant ↔ kind: propellant_mass_kg > 0 ⇔ kind ∈ powered

Each invariant has:
  * One negative test (violation → HTTP 422 / Pydantic ValidationError)
  * One positive test (valid pair → 201 created)

The 7 remaining SG-10 invariants are tracked-debt in
`CROSS_FIELD_INVARIANTS.yaml` with `status: deferred` and
`remove_by_session: J-R7.RULE74.2`.
"""
from __future__ import annotations

import os

os.environ.setdefault(
    "JIHAD_AUTH_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)

import copy

import pytest  # noqa: F401  (test framework)
from fastapi.testclient import TestClient

from m13_py.server import audit, auth, vehicles
from m13_py.server.app import create_app


def _client() -> TestClient:
    vehicles._reset_for_tests()
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    os.environ.pop("JIHAD_USERS", None)
    auth._USERS, auth._ROLES = auth._seed_users()
    return TestClient(create_app())


def _login(c: TestClient) -> str:
    r = c.post(
        "/api/auth/login", json={"username": "operator", "password": "operator"}
    )
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _valid_draft() -> dict:
    """A 1-stage draft that satisfies all 4 founding invariants. Each
    test mutates a copy of this baseline so the negative cases differ
    in ONE field-pair from a known-good shape."""
    return {
        "name": "Invariant",
        "family": "single_stage_tactical",
        "source": "new",
        "missionClass": "single-stage",
        "frame": {
            "lengthM": 2.0,
            "diameterM": 0.155,
            "finenessRatio": 12.9,
            "wallThicknessMm": 3.0,  # 3 mm wall, radius = 77.5 mm → OK
        },
        "stages": [
            {
                "index": 1,
                "name": "Booster",
                "finConfig": "X",
                "finCount": 4,
                "propulsion": {
                    "name": "Booster",
                    "kind": "solid",
                    "dry_mass_kg": 50.0,
                    "propellant_mass_kg": 200.0,  # > 0 for kind='solid' → OK
                    "solid": {
                        "nominal_thrust_N": 5000.0,
                        "isp_s": 240.0,
                        "burn_time_s": 30.0,
                    },
                },
            }
        ],
        "massProperties": {
            "wet": {
                "massKg": 250.0,
                "cgXM": 1.2,  # within [0, 2.0]
                "inertiaKgm2": [10.0, 100.0, 100.0],
            },
            "dry": {
                "massKg": 50.0,
                "cgXM": 1.0,  # within [0, 2.0]
                "inertiaKgm2": [5.0, 50.0, 50.0],
            },
        },
        "payloadMassKg": 10.0,  # within wet=250
    }


def _create(client: TestClient, token: str, draft: dict) -> "any":
    return client.post("/api/vehicles", json=draft, headers=_h(token))


# ---------------------------------------------------------------------------
# Sanity: the baseline is valid.
# ---------------------------------------------------------------------------
def test_baseline_draft_is_accepted():
    c = _client()
    token = _login(c)
    r = _create(c, token, _valid_draft())
    assert r.status_code == 201, r.text


# ---------------------------------------------------------------------------
# Invariant #1 — CG within frame.
# ---------------------------------------------------------------------------
def test_cg_outside_frame_rejected_422():
    """The headline SG-10 #1 scenario: cg_x_m = 10 on a length_m = 2
    rocket. Each scalar passes per-field bounds but the pair is
    geometrically impossible."""
    c = _client()
    token = _login(c)
    draft = _valid_draft()
    draft["massProperties"]["wet"]["cgXM"] = 10.0  # ← 10 m on 2 m body
    r = _create(c, token, draft)
    assert r.status_code == 422, r.text
    body = r.json()
    msg = str(body).lower()
    assert "rule #74" in msg or "cg_within_frame" in msg
    assert "cg_x_m" in msg or "outside the body" in msg


def test_cg_at_frame_boundary_accepted():
    """Edge case: cg_x_m at 90% of frame.length_m is admitted (the
    J-R7.RULE74.2 invariant #10 boundary). Pre-Rule74.2 the boundary
    was at 100% (the tail); the wider sweep tightened it to 90% so
    the static-margin computation doesn't degenerate."""
    c = _client()
    token = _login(c)
    draft = _valid_draft()
    draft["massProperties"]["wet"]["cgXM"] = 1.8  # ← 90% of 2.0 m
    draft["massProperties"]["dry"]["cgXM"] = 1.8
    r = _create(c, token, draft)
    assert r.status_code == 201, r.text


# ---------------------------------------------------------------------------
# Invariant #2 — Wall under radius.
# ---------------------------------------------------------------------------
def test_wall_equal_to_radius_rejected_422():
    """SG-10 #6 + structural_model.cpp:73 off-by-one closure: wall ==
    radius means the wall consumes the entire body, leaving zero inner
    cavity. Pre-J-R7.RULE74.1 the C++ admitted equality; the Pydantic
    boundary now rejects strictly."""
    c = _client()
    token = _login(c)
    draft = _valid_draft()
    # diameter = 155 mm → radius = 77.5 mm. Set wall = 77.5 mm.
    draft["frame"]["wallThicknessMm"] = 50.0  # max per Rule #32 bound
    draft["frame"]["diameterM"] = 0.10  # diameter 100mm → radius 50mm
    # wall=50 mm, radius=50 mm → equal → REJECT.
    r = _create(c, token, draft)
    assert r.status_code == 422, r.text
    msg = str(r.json()).lower()
    assert "wall" in msg
    assert "cavity" in msg or "less than" in msg or "radius" in msg


def test_wall_strictly_under_radius_accepted():
    c = _client()
    token = _login(c)
    draft = _valid_draft()
    # Default: 3 mm wall on 155 mm diameter (77.5 mm radius). Well below.
    r = _create(c, token, draft)
    assert r.status_code == 201, r.text


# ---------------------------------------------------------------------------
# Invariant #3 — Payload within wet mass.
# ---------------------------------------------------------------------------
def test_payload_exceeds_wet_mass_rejected_422():
    """SG-10 #8: payload 100,000 kg on a 12.5 kg rocket. Each scalar is
    in its envelope (payload ≤ 100,000 cap; wet > 0); the pair is
    impossible."""
    c = _client()
    token = _login(c)
    draft = _valid_draft()
    draft["payloadMassKg"] = 1000.0  # 1000 kg on wet=250 kg
    r = _create(c, token, draft)
    assert r.status_code == 422, r.text
    msg = str(r.json()).lower()
    assert "payload" in msg
    assert "wet" in msg or "exceed" in msg


def test_payload_at_wet_mass_accepted():
    """Equality: payload == wet (1-kg payload on 1-kg vehicle with zero
    propellant is weird but not impossible — Rule #74 allows it)."""
    c = _client()
    token = _login(c)
    draft = _valid_draft()
    draft["payloadMassKg"] = draft["massProperties"]["wet"]["massKg"]
    r = _create(c, token, draft)
    assert r.status_code == 201, r.text


# ---------------------------------------------------------------------------
# Invariant #4 — Propellant ↔ kind consistency.
# ---------------------------------------------------------------------------
def test_powered_kind_with_zero_propellant_rejected_422():
    """SG-10 #4 (the powered direction): kind='solid' but
    propellant_mass_kg = 0 → silent catalog drift, simulator burns
    nothing."""
    c = _client()
    token = _login(c)
    draft = _valid_draft()
    draft["stages"][0]["propulsion"]["propellant_mass_kg"] = 0.0
    r = _create(c, token, draft)
    assert r.status_code == 422, r.text
    msg = str(r.json()).lower()
    assert "powered" in msg
    assert "propellant" in msg


def test_powered_kind_with_positive_propellant_accepted():
    c = _client()
    token = _login(c)
    draft = _valid_draft()
    # Default: kind='solid' + propellant=200 → valid.
    r = _create(c, token, draft)
    assert r.status_code == 201, r.text


# ---------------------------------------------------------------------------
# Sanity: multiple invariants violated → all 4 surface in the error.
# ---------------------------------------------------------------------------
def test_multiple_violations_aggregated_in_vehicle_validator():
    """When a draft trips several VehicleDraft-level invariants at
    once, the error body must enumerate them so the operator gets a
    single round-trip diagnosis (no whack-a-mole). The stage-level
    `StagePreviewInput` validator is defense-in-depth and fires
    first when stage propulsion is malformed — this test exercises
    only the invariants that live on the VehicleDraft validator
    (#1 cg_within_frame + #3 payload_within_wet_mass)."""
    c = _client()
    token = _login(c)
    draft = _valid_draft()
    draft["massProperties"]["wet"]["cgXM"] = 99.0   # invariant #1
    draft["payloadMassKg"] = 9999.0                  # invariant #3
    r = _create(c, token, draft)
    assert r.status_code == 422
    msg = str(r.json()).lower()
    # Both VehicleDraft-level invariants should appear in the
    # aggregated `collect_violations` message.
    assert "rule #74 cg_within_frame" in msg
    assert "rule #74 payload_within_wet_mass" in msg


# ---------------------------------------------------------------------------
# SG-10 full reproduction — the catalog drift the user surfaced.
# ---------------------------------------------------------------------------
def test_sg10_scenario_garbage_catalog_rejected():
    """End-to-end: the 'CG=10m on 1m rocket' + 'payload=100k on 12.5kg
    rocket' combination from the SG-10 finding. Pre-J-R7.RULE74.1 every
    one of these flowed through to the simulator and produced a
    'pass'-status run on garbage physics. Now the boundary rejects."""
    c = _client()
    token = _login(c)
    draft = _valid_draft()
    draft["frame"]["lengthM"] = 1.0
    draft["frame"]["diameterM"] = 0.05  # 50 mm body
    draft["frame"]["wallThicknessMm"] = 1.0
    draft["massProperties"]["wet"]["massKg"] = 12.5
    draft["massProperties"]["wet"]["cgXM"] = 10.0     # invariant #1
    draft["massProperties"]["dry"]["massKg"] = 5.0
    draft["massProperties"]["dry"]["cgXM"] = 9.5
    draft["payloadMassKg"] = 100000.0                  # invariant #3
    r = _create(c, token, draft)
    assert r.status_code == 422, r.text


# ---------------------------------------------------------------------------
# Invariant #7 — Multi-stage requires non-boost role (J-GAP1B).
#
# Root-cause regression: picking "Two-stage" in the wizard seeds two
# stages with `role: null` (Implicit — "runtime infers from position").
# Pre-J-GAP1B the invariant conflated Implicit with an explicit `boost`
# role, so merely selecting the mission class produced an immediate 422.
# The invariant must only reject when EVERY stage is EXPLICITLY `boost`.
# ---------------------------------------------------------------------------
from m13_py.server._invariants import multistage_requires_non_boost_role


def test_invariant7_predicate_null_roles_pass():
    """[None, None] — exactly what `makeFreshStage` seeds after picking
    Two-stage. Implicit roles defer to runtime inference → coherent."""
    assert multistage_requires_non_boost_role([None, None]) is True


def test_invariant7_predicate_empty_string_roles_pass():
    """Empty-string roles are the Implicit sentinel too (the wizard
    dropdown's `<option value="">`) — must be treated like None."""
    assert multistage_requires_non_boost_role(["", ""]) is True


def test_invariant7_predicate_explicit_booster_plus_implicit_pass():
    """Stage 1 explicit boost, stage 2 Implicit → upper stage inferred
    as sustainer → coherent."""
    assert multistage_requires_non_boost_role(["boost", None]) is True


def test_invariant7_predicate_booster_sustainer_pass():
    assert multistage_requires_non_boost_role(["boost", "sustain"]) is True


def test_invariant7_predicate_all_explicit_boost_fails():
    """The genuine mission-incoherence the invariant guards against:
    every stage EXPLICITLY marked boost (no warhead / payload)."""
    assert multistage_requires_non_boost_role(["boost", "boost"]) is False


def test_invariant7_predicate_single_stage_always_passes():
    assert multistage_requires_non_boost_role([None]) is True
    assert multistage_requires_non_boost_role(["boost"]) is True


def _valid_two_stage_draft() -> dict:
    """A 2-stage draft that satisfies every VehicleDraft invariant.
    Both stages leave `role` unset (Implicit) — mirroring the wizard's
    `makeFreshStage` output after the operator picks "Two-stage"."""
    return {
        "name": "TwoStage",
        "family": "single_stage_tactical",
        "source": "new",
        "missionClass": "two-stage",
        "frame": {
            "lengthM": 4.0,
            "diameterM": 0.30,
            "finenessRatio": 13.3,
            "wallThicknessMm": 3.0,
        },
        "stages": [
            {
                "index": 1,
                "name": "Booster",
                "finConfig": "X",
                "finCount": 4,
                # role omitted → Implicit
                "propulsion": {
                    "name": "Booster",
                    "kind": "solid",
                    "dry_mass_kg": 50.0,
                    "propellant_mass_kg": 200.0,
                    "solid": {
                        "nominal_thrust_N": 5000.0,
                        "isp_s": 240.0,
                        "burn_time_s": 30.0,
                    },
                },
            },
            {
                "index": 2,
                "name": "Sustainer",
                "finConfig": "X",
                "finCount": 4,
                # role omitted → Implicit (runtime infers sustain)
                "propulsion": {
                    "name": "Sustainer",
                    "kind": "solid",
                    "dry_mass_kg": 30.0,
                    "propellant_mass_kg": 100.0,
                    "solid": {
                        "nominal_thrust_N": 3000.0,
                        "isp_s": 240.0,
                        "burn_time_s": 40.0,
                    },
                },
            },
        ],
        "massProperties": {
            "wet": {
                "massKg": 400.0,
                "cgXM": 2.2,  # ≤ 0.9 × 4.0 = 3.6, ≥ dry
                "inertiaKgm2": [10.0, 100.0, 100.0],
            },
            "dry": {
                "massKg": 110.0,
                "cgXM": 2.0,  # wet ≥ dry (forward shift after burn)
                "inertiaKgm2": [5.0, 50.0, 50.0],
            },
        },
        "payloadMassKg": 10.0,
    }


def test_gap1b_two_stage_implicit_roles_accepted_201():
    """The GAP 1/1b regression: a two-stage draft with both roles unset
    (Implicit) — the exact shape the wizard POSTs after picking
    "Two-stage" — must be ACCEPTED, not 422'd. Pre-fix this returned
    422 "all are 'boost'"."""
    c = _client()
    token = _login(c)
    r = _create(c, token, _valid_two_stage_draft())
    assert r.status_code == 201, r.text


def test_gap1b_two_stage_all_explicit_boost_still_rejected_422():
    """The invariant still catches genuine incoherence: both stages
    EXPLICITLY marked boost (no warhead/payload) → 422."""
    c = _client()
    token = _login(c)
    draft = _valid_two_stage_draft()
    draft["stages"][0]["role"] = "boost"
    draft["stages"][1]["role"] = "boost"
    r = _create(c, token, draft)
    assert r.status_code == 422, r.text
    msg = str(r.json()).lower()
    assert "boost" in msg
    assert "non-boost" in msg or "sustain" in msg


def test_gap1b_two_stage_booster_sustainer_accepted_201():
    """Explicit booster + sustainer roles → coherent → accepted."""
    c = _client()
    token = _login(c)
    draft = _valid_two_stage_draft()
    draft["stages"][0]["role"] = "boost"
    draft["stages"][1]["role"] = "sustain"
    r = _create(c, token, draft)
    assert r.status_code == 201, r.text
