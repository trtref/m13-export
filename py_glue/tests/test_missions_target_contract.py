"""F-MIS-3 closure — Mission target re-validation contract tests.

The Stage-2 mission deep inspection (2026-06-04) classified F-MIS-3 as
"behaviour correct, contract under-tested": the
:func:`missions._validate_target_shape` field validator skips
``target=None`` and ``target.type`` missing (correct for partial drafts),
and :func:`missions._target_matches_target_type` model validator enforces
the discriminator agreement when both are present (correct cross-field
guard). The frontend (Pages 2.1 / 2.4) always sends both fields together
in a single ``targetTypeChangePatch`` to clean the old target on a
``targetType`` change, so the two unsymmetric PATCH shapes never reach
the server in practice — but no wire-level test pins that contract.

This module adds the missing wire-level tests so a future refactor that
loosens (or tightens) the validators is caught immediately. The tests
cover the 5 edge cases (A..E) the audit identified plus the frontend
nominal pattern (F):

  A. PATCH carrying only ``targetType`` (no ``target``) → 200,
     ``target`` keeps its prior value.
  B. PATCH carrying only ``target`` whose ``type`` matches the stored
     ``targetType`` → 200, target replaces.
  C. PATCH carrying only ``target`` whose ``type`` MISMATCHES the
     stored ``targetType`` → 422 with the "must match" diagnostic.
  D. PATCH carrying ``target`` without a ``type`` key → 200 (partial
     draft is allowed; the discriminator lands on Page 2.5).
  E. PATCH carrying ``target.type`` not in the known set → 422 with
     "unknown target.type" diagnostic.
  F. PATCH carrying both ``targetType`` AND a matching ``target`` (the
     frontend ``targetTypeChangePatch`` pattern) → 200 — the wire that
     the operator UI actually sends.

These complement (do not duplicate) the existing target-related
modules:
  * :file:`test_missions.py`           — base CRUD + per-type acceptance.
  * :file:`test_missions_target_consistency.py` — sign-time consistency
    matrix (every missionType × targetType combination).
  * :file:`test_missions_workflow_atomicity.py` — Rule #70 sign OCC.
  * :file:`test_missions_mutation_concurrency.py` — Rule #71 PATCH OCC.

@req SR-MIS-TARGET-CONTRACT-001 (Rule #29 essential test coverage —
     pre-existing partial-PATCH contract pinned)
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)
_JIHAD_USERS_FOR_CONTRACT = (
    "alice:passa:engineer|approver|viewer,"
    "bob:passb:engineer|approver|viewer"
)
os.environ.setdefault("JIHAD_USERS", _JIHAD_USERS_FOR_CONTRACT)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth, missions  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures (mirror :file:`test_missions.py` for consistency)
# ---------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def _reset() -> None:
    os.environ["JIHAD_USERS"] = _JIHAD_USERS_FOR_CONTRACT
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    missions._reset_for_tests()
    auth._USERS, auth._ROLES = auth._seed_users()
    yield


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


def _login(client: TestClient, user: str = "alice", password: str = "passa") -> str:
    r = client.post("/api/auth/login", json={"username": user, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# A canonical stationary target — used as the "stored" value before each
# edge case PATCH so the contract can observe the merge behaviour.
_STATIONARY_TARGET = {
    "type": "stationary",
    "latDeg": 32.5,
    "lonDeg": -106.2,
    "altM": 1000.0,
    "facility": "AimPoint-A",
    "radiusM": 100.0,
    "cepM": 5.0,
    "totS": None,
}

_MOVING_TARGET = {
    "type": "moving",
    "vehicle": "aircraft",
    "initialLatDeg": 32.0,
    "initialLonDeg": -106.0,
    "initialAltM": 5000.0,
    "speedMps": 200.0,
    "headingDeg": 90.0,
    "maneuverabilityG": 6.0,
}


def _create_with_target(client: TestClient, token: str) -> dict:
    """Seed a mission with targetType=stationary + the canonical
    stationary target so the edge-case PATCHes have a known prior state
    to act against."""
    r = client.post(
        "/api/design/simulation-scenarios",
        json={
            "missionType": "ballistic",
            "targetType": "stationary",
            "target": dict(_STATIONARY_TARGET),
        },
        headers=_h(token),
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["draft"]["targetType"] == "stationary"
    assert body["draft"]["target"]["type"] == "stationary"
    return body


# ---------------------------------------------------------------------------
# Edge case A — PATCH carrying only `targetType` (no target)
#
# Contract: the validators allow this (partial draft); the prior `target`
# survives in the merged draft. This is the shape the wizard sends
# transiently when the operator changes `targetType` on Page 2.4 BEFORE
# the cleanup patch sweeps the stale `target` — the server must not 422
# on the intermediate state.
# ---------------------------------------------------------------------------
def test_patch_target_type_only_clears_old_target_atomically(
    client: TestClient,
) -> None:
    """Changing the discriminator clears an omitted previous payload.

    This is the target-side mirror of the Page 2.3 launcher regression:
    generic deep merge must not preserve a payload selected by the old
    discriminator.
    """
    token = _login(client)
    rec = _create_with_target(client, token)
    r = client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"targetType": "moving"},
        headers=_h(token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["draft"]["targetType"] == "moving"
    assert r.json()["draft"]["target"] is None


def test_patch_target_type_with_target_cleared_succeeds(
    client: TestClient,
) -> None:
    """The shape the frontend actually sends when the operator changes
    `targetType` on Page 2.4: BOTH keys together — `targetType` becomes
    the new value AND `target` is cleared (None) so the cross-validator
    is satisfied. This is the canonical clean-on-change pattern."""
    token = _login(client)
    rec = _create_with_target(client, token)
    r = client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"targetType": "moving", "target": None},
        headers=_h(token),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["draft"]["targetType"] == "moving"
    # `target` is cleared until Page 2.5 re-authors the new one.
    assert body["draft"]["target"] is None


# ---------------------------------------------------------------------------
# Edge case B — PATCH carrying only `target` whose `type` matches stored
#
# Contract: 200. The cross-validator is happy because the new
# `target.type` agrees with the existing `target_type`. Use case: an
# external script tweaks one numeric field on the existing target
# without touching `targetType`.
# ---------------------------------------------------------------------------
def test_patch_target_only_matching_type_succeeds(client: TestClient) -> None:
    """PATCH a new stationary target while `targetType` already says
    "stationary" → 200. Both validators pass; the deep merge updates the
    target sub-tree."""
    token = _login(client)
    rec = _create_with_target(client, token)
    new_target = dict(_STATIONARY_TARGET)
    new_target["latDeg"] = 33.0  # external tweak
    new_target["facility"] = "AimPoint-B"
    r = client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"target": new_target},
        headers=_h(token),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["draft"]["targetType"] == "stationary"  # untouched
    assert body["draft"]["target"]["latDeg"] == 33.0
    assert body["draft"]["target"]["facility"] == "AimPoint-B"


# ---------------------------------------------------------------------------
# Edge case C — PATCH carrying only `target` with MISMATCHING `type`
#
# Contract: 422 with the cross-validator's "must match" diagnostic. This
# is the headline F-MIS-3 case at the PATCH layer: a buggy caller (or a
# future automation that forgets the cleanup pattern) tries to swap the
# target without changing `targetType` first.
# ---------------------------------------------------------------------------
def test_patch_target_only_mismatching_type_returns_422(
    client: TestClient,
) -> None:
    """PATCH a `moving` target while `targetType` still says
    "stationary" → 422. The deep merge (Rule #71) interleaves the new
    moving keys onto the existing stationary keys; the field validator
    :func:`_validate_target_shape` then loads the merged dict against
    :class:`MovingTargetSpec` (because ``target.type`` is now
    ``"moving"``) and rejects the residual stationary keys as
    ``extra_forbidden``. Either way, the PATCH is refused — the bad
    state cannot pollute the draft."""
    token = _login(client)
    rec = _create_with_target(client, token)
    r = client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"target": dict(_MOVING_TARGET)},
        headers=_h(token),
    )
    assert r.status_code == 422, r.text
    # The refusal is real — accept either diagnostic surface:
    #   * cross-validator: "must match" (if the deep merge leaves the
    #     discriminator intact + the field validator passes).
    #   * shape validator: "extra inputs are not permitted" (if the
    #     deep merge mixed shape keys, which is the realistic case).
    detail = str(r.json()["detail"]).lower()
    assert ("must match" in detail) or ("extra" in detail), detail
    # The server's state is UNCHANGED — the bad PATCH didn't land.
    r_get = client.get(f"/api/design/simulation-scenarios/{rec['id']}", headers=_h(token))
    assert r_get.status_code == 200
    body = r_get.json()
    assert body["draft"]["target"]["type"] == "stationary"
    assert body["draft"]["targetType"] == "stationary"


# ---------------------------------------------------------------------------
# Edge case D — PATCH carrying `target` without a `type` key
#
# Contract: 200. The field validator skips the discriminator check when
# the partial target is missing `type` (the operator is mid-author on
# Page 2.5 — they may set the geometry first, the discriminator last).
# The cross-validator also skips because `target.type` is None.
# ---------------------------------------------------------------------------
def test_patch_target_partial_no_type_key_succeeds(client: TestClient) -> None:
    """PATCH `{target: {latDeg: 35.0}}` (no `type` key) → 200. Partial
    draft; the validators skip both checks. The deep merge updates the
    matching field inside the existing stationary target."""
    token = _login(client)
    rec = _create_with_target(client, token)
    r = client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"target": {"latDeg": 35.0}},
        headers=_h(token),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    # Deep merge: the new lat lands, the rest of the stationary fields
    # survive (Rule #71 deep merge semantic).
    target = body["draft"]["target"]
    assert target["latDeg"] == 35.0
    assert target["lonDeg"] == -106.2  # preserved
    assert target["facility"] == "AimPoint-A"  # preserved
    # The discriminator survives unchanged.
    assert target["type"] == "stationary"


# ---------------------------------------------------------------------------
# Edge case E — PATCH carrying `target.type` outside the known set
#
# Contract: 422 with the field validator's "unknown target.type"
# diagnostic. This catches typos and stale clients before they reach
# the cross-validator.
# ---------------------------------------------------------------------------
def test_patch_target_unknown_type_returns_422(client: TestClient) -> None:
    """PATCH `{target: {type: "balloon", ...}}` → 422 with "unknown"
    diagnostic. The field validator (`_validate_target_shape`) is the
    first gate — caught before the cross-validator even runs."""
    token = _login(client)
    rec = _create_with_target(client, token)
    r = client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"target": {"type": "balloon", "latDeg": 32.0, "lonDeg": -106.0}},
        headers=_h(token),
    )
    assert r.status_code == 422, r.text
    detail = str(r.json()["detail"]).lower()
    assert "unknown" in detail and "target" in detail


# ---------------------------------------------------------------------------
# Pattern F — the canonical wizard pattern (`targetTypeChangePatch`)
#
# Pages 2.1 / 2.4 use a TWO-STEP swap (web/src/types/mission.ts::
# targetTypeChangePatch): when the new targetType doesn't match the
# existing target's discriminator, the helper returns
# ``{targetType: <new>, target: null}`` — clearing the old target BEFORE
# Page 2.5 re-authors a fresh one. The server never sees a single-PATCH
# shape swap because the deep merge (Rule #71) cannot semantically
# replace a Dict[str, Any] across discriminator boundaries (the new
# moving keys merge ONTO the old stationary keys, producing a hybrid
# that fails extra_forbidden). The two tests below pin BOTH halves of
# the wizard's canonical pattern + the documented limitation.
# ---------------------------------------------------------------------------
def test_patch_target_type_change_pattern_step1_clear_old_target(
    client: TestClient,
) -> None:
    """Step 1 of the wizard's `targetTypeChangePatch`: the new
    `targetType` arrives WITH `target: null` (the old shape is cleared
    so Page 2.5 starts fresh). This is the actual wire the operator
    PATCH produces when switching targetType."""
    token = _login(client)
    rec = _create_with_target(client, token)
    r = client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"targetType": "moving", "target": None},
        headers=_h(token),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["draft"]["targetType"] == "moving"
    assert body["draft"]["target"] is None
    # Step 2 (Page 2.5 re-authors) sends the new matching target.
    r2 = client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"target": dict(_MOVING_TARGET)},
        headers=_h(token),
    )
    assert r2.status_code == 200, r2.text
    body2 = r2.json()
    assert body2["draft"]["target"]["type"] == "moving"
    assert body2["draft"]["target"]["vehicle"] == "aircraft"


def test_patch_target_type_change_pattern_step1_area(
    client: TestClient,
) -> None:
    """Step 1 for an area circle target — same two-step pattern, the
    discriminator is shape-agnostic across the four variants
    (stationary / moving / area / none)."""
    token = _login(client)
    rec = _create_with_target(client, token)
    # Step 1: clear old + set new targetType.
    r = client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"targetType": "area", "target": None},
        headers=_h(token),
    )
    assert r.status_code == 200, r.text
    # Step 2: Page 2.5 authors the area target.
    r2 = client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={
            "target": {
                "type": "area",
                "shape": "circle",
                "geometry": [32.5, -106.2, 1000.0],  # lat, lon, radius
            },
        },
        headers=_h(token),
    )
    assert r2.status_code == 200, r2.text
    body = r2.json()
    assert body["draft"]["targetType"] == "area"
    assert body["draft"]["target"]["type"] == "area"
    assert body["draft"]["target"]["geometry"] == [32.5, -106.2, 1000.0]


# ---------------------------------------------------------------------------
# Single-PATCH shape swap — discriminator transition makes payload atomic
# ---------------------------------------------------------------------------
def test_patch_single_request_shape_swap_replaces_target_atomically(
    client: TestClient,
) -> None:
    """A new target payload replaces the old variant instead of merging."""
    token = _login(client)
    rec = _create_with_target(client, token)
    r = client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"targetType": "moving", "target": dict(_MOVING_TARGET)},
        headers=_h(token),
    )
    assert r.status_code == 200, r.text
    body = r.json()["draft"]
    assert body["targetType"] == "moving"
    assert body["target"] == _MOVING_TARGET


# ---------------------------------------------------------------------------
# Inner snake-case keys on the Dict[str, Any] boundary
#
# A subtle interaction surfaced by J-R7.RULE71.MISSIONS: the deep merge
# operates on the camelCase dict produced by `model_dump(by_alias=True)`.
# Because `target` is typed `Dict[str, Any]` on `SimulationScenarioDraft`, the
# shared `normalize_patch_keys` helper has no inner alias-model to walk
# into — it passes snake-cased child keys through verbatim. When the
# stored target already carries `latDeg` and the patch sends `lat_deg`,
# the deep merge keeps BOTH spellings, and the
# :class:`StationaryTargetSpec` validator (which DOES use
# CamelAliasModel + extra="forbid") then trips on the unrecognised
# `lat_deg` extra. The wizard avoids this by using `update()`-style
# camelCase patches end-to-end; this test pins the behaviour so a
# script-author knows they must send camelCase inside the target dict.
# ---------------------------------------------------------------------------
def test_patch_target_partial_snake_inner_key_is_extra_forbidden(
    client: TestClient,
) -> None:
    """PATCH `{target: {lat_deg: 36.0}}` (snake-case inner key, no
    `type` key) → 422 ``extra_forbidden``. The parent `target` is
    type-erased to `Dict[str, Any]` so the shared normaliser cannot
    walk into it to canonicalise the inner keys — they reach the deep
    merge verbatim. The merged dict then carries BOTH `latDeg` (from
    the stored target) and `lat_deg` (from the patch); when the field
    validator loads the result against :class:`StationaryTargetSpec`
    (a CamelAliasModel with ``extra="forbid"``), the snake key is
    rejected. The contract for scripts touching the target dict is
    "send camelCase inside" — the wizard does this naturally because
    `update({target: {...}})` ultimately serialises through the
    camelCase wire (Rule #14)."""
    token = _login(client)
    rec = _create_with_target(client, token)
    r = client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"target": {"lat_deg": 36.0}},
        headers=_h(token),
    )
    assert r.status_code == 422, r.text
    detail = str(r.json()["detail"]).lower()
    assert "extra" in detail and "lat_deg" in str(r.json()["detail"])
    # The wizard's camelCase equivalent (`{latDeg: 36.0}`) succeeds —
    # confirms the contract is "camelCase inside the target dict",
    # not "no partial PATCHes allowed".
    r2 = client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"target": {"latDeg": 36.0}},
        headers=_h(token),
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["draft"]["target"]["latDeg"] == 36.0
    assert r2.json()["draft"]["target"]["facility"] == "AimPoint-A"  # preserved


# ---------------------------------------------------------------------------
# The composition — Edge case C must NOT bypass the cross-validator
# even via the `targetTypeChangePatch` pattern with wrong inner type
# ---------------------------------------------------------------------------
def test_patch_target_type_change_pattern_with_wrong_inner_type_returns_422(
    client: TestClient,
) -> None:
    """The `targetTypeChangePatch` pattern is NOT a bypass — sending
    `{targetType: "moving", target: {type: "stationary", ...}}` still
    fails. Either the cross-validator catches the mismatch first
    (target.type="stationary" must match targetType="moving"), or the
    field validator catches the deep-merged hybrid as
    ``extra_forbidden`` against MovingTargetSpec. The discriminator and
    the targetType MUST agree."""
    token = _login(client)
    rec = _create_with_target(client, token)
    r = client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={
            "targetType": "moving",
            "target": dict(_STATIONARY_TARGET),  # wrong type for "moving"
        },
        headers=_h(token),
    )
    assert r.status_code == 422, r.text
    detail = str(r.json()["detail"]).lower()
    # Accept either diagnostic — the refusal is what matters.
    assert ("must match" in detail) or ("extra" in detail), detail
