"""J-R7.RULE71.1 — Vehicle PATCH mutation-concurrency tests (Rule #71).

Rule #71 (Mutation Concurrency Discipline) — SG-7 closure: the
`PATCH /api/vehicles/{id}/draft` endpoint MUST:
  1. DEEP-merge the patch into the stored draft (preserve untouched
     nested keys instead of clobbering the whole parent object).
  2. Respect `If-Match: <version>` as an optimistic-concurrency guard
     — return HTTP 409 with the Rule #71 envelope if the caller's
     version lags the server (lost-update protection).

Complements:
  * `test_vehicles.py` — legacy CRUD + 5-item completeness gate.
  * `test_vehicles_provenance.py` — Rule #67 catalog snapshot.
  * `test_catalog_integrity.py` — Rule #68 source-of-truth integrity.
  * `test_vehicles_workflow_atomicity.py` — Rule #70 sign-time OCC.

Where #70 protects the SEAL action against stale state, #71 protects
the MUTATION action against concurrent writers. Together they make
"sign on bytes the operator never saw" impossible from both ends.
"""
from __future__ import annotations

import os

# Pin the audit signing key BEFORE importing server modules.
os.environ.setdefault(
    "JIHAD_AUTH_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)

from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth, vehicles  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


def _client() -> TestClient:
    vehicles._reset_for_tests()
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    os.environ.pop("JIHAD_USERS", None)
    auth._USERS, auth._ROLES = auth._seed_users()
    return TestClient(create_app())


def _login(c: TestClient) -> str:
    r = c.post("/api/auth/login", json={"username": "operator", "password": "operator"})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str, *, if_match: int | None = None) -> dict:
    h = {"Authorization": f"Bearer {token}"}
    if if_match is not None:
        h["If-Match"] = str(if_match)
    return h


def _draft_with_frame() -> dict:
    """Complete-enough draft with a populated nested `frame` object so
    deep-merge tests can target a single child key without re-stating
    the siblings."""
    return {
        "name": "MergeTest",
        "family": "single_stage_tactical",
        "source": "new",
        "missionClass": "single-stage",
        "frame": {
            "lengthM": 1.5,
            "diameterM": 0.155,
            "finenessRatio": 9.677,
            "wallThicknessMm": 3.0,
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
                    "propellant_mass_kg": 200.0,
                    "solid": {
                        "nominal_thrust_N": 5000.0,
                        "isp_s": 240.0,
                        "burn_time_s": 30.0,
                    },
                },
            }
        ],
    }


def _create(client: TestClient, token: str, draft: dict | None = None) -> dict:
    body = draft if draft is not None else _draft_with_frame()
    r = client.post("/api/vehicles", json=body, headers=_h(token))
    assert r.status_code == 201, r.text
    return r.json()


# ---------------------------------------------------------------------------
# Deep merge — the SG-7 lost-update fix at the MERGE layer
# ---------------------------------------------------------------------------
def test_partial_nested_patch_preserves_sibling_keys():
    """The SG-7 scenario at the merge level: a PATCH that touches one
    child key of `frame` MUST NOT drop the other frame keys. Pre-
    J-R7.RULE71.1 the shallow merge clobbered the whole `frame`
    object."""
    c = _client()
    token = _login(c)
    rec = _create(c, token)
    # Patch only the length — diameter / fineness / wall MUST survive.
    r = c.patch(
        f"/api/vehicles/{rec['id']}/draft",
        json={"frame": {"lengthM": 2.0}},
        headers=_h(token),
    )
    assert r.status_code == 200, r.text
    frame = r.json()["draft"]["frame"]
    assert frame["lengthM"] == 2.0, "the explicit patch should land"
    assert frame["diameterM"] == 0.155, "sibling key was lost (SG-7)"
    assert frame["wallThicknessMm"] == 3.0, "sibling key was lost (SG-7)"


def test_explicit_null_in_patch_is_atomic_replace_not_skip():
    """Deep merge MUST treat an explicit `null` value as "atomic
    replace" (the RFC 7396 contract), NOT as "skip / preserve". The
    Pydantic layer then accepts or rejects per the schema; the merge
    layer's job is just to forward the null down faithfully.

    We use the top-level `family` field (Optional[VehicleFamily]) for
    this test — it's nullable in the schema, so a `null` patch survives
    Pydantic and we can observe the clear.
    """
    c = _client()
    token = _login(c)
    rec = _create(c, token)
    assert rec["draft"]["family"] == "single_stage_tactical"
    # Patch with explicit null at the top level — should clear.
    r = c.patch(
        f"/api/vehicles/{rec['id']}/draft",
        json={"family": None},
        headers=_h(token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["draft"]["family"] is None
    # The deep merge didn't touch the sibling top-level keys.
    assert r.json()["draft"]["name"] == "MergeTest"
    assert r.json()["draft"]["frame"]["lengthM"] == 1.5


def test_list_field_in_patch_is_atomic_replace():
    """Deep merge applies to DICTS only; lists are replaced atomically.
    This is intentional — element-wise list merge is ambiguous (insert?
    append? replace-by-index?), so callers must send the full new list
    when they want to modify it."""
    c = _client()
    token = _login(c)
    rec = _create(c, token)
    # Send a 1-stage list (same content as before) — the merge should
    # replace `stages` wholesale, not attempt to merge per-index.
    new_stages = [
        {
            "index": 1,
            "name": "RenamedBooster",
            "finConfig": "X",
            "finCount": 4,
            "propulsion": _draft_with_frame()["stages"][0]["propulsion"],
        }
    ]
    r = c.patch(
        f"/api/vehicles/{rec['id']}/draft",
        json={"stages": new_stages},
        headers=_h(token),
    )
    assert r.status_code == 200, r.text
    assert len(r.json()["draft"]["stages"]) == 1
    assert r.json()["draft"]["stages"][0]["name"] == "RenamedBooster"


# ---------------------------------------------------------------------------
# Optimistic concurrency — the SG-7 lost-update fix at the WIRE layer
# ---------------------------------------------------------------------------
def test_patch_without_if_match_still_works():
    """Backward compat: pre-Rule-#71 callers (external API clients,
    scripts, the legacy frontend before J-R7.RULE71.1) don't send
    `If-Match`. The server MUST keep accepting their PATCHes."""
    c = _client()
    token = _login(c)
    rec = _create(c, token)
    r = c.patch(
        f"/api/vehicles/{rec['id']}/draft",
        json={"name": "no-if-match"},
        headers=_h(token),  # no If-Match
    )
    assert r.status_code == 200, r.text
    assert r.json()["draft"]["name"] == "no-if-match"


def test_patch_with_matching_if_match_succeeds():
    """Canonical workflow: client GET'd version N → mutates → PATCHes
    with If-Match: N → server's version is still N → write lands."""
    c = _client()
    token = _login(c)
    rec = _create(c, token)
    assert rec["version"] == 1
    r = c.patch(
        f"/api/vehicles/{rec['id']}/draft",
        json={"name": "fresh"},
        headers=_h(token, if_match=1),
    )
    assert r.status_code == 200, r.text
    assert r.json()["version"] == 2


def test_patch_with_stale_if_match_returns_409():
    """The headline SG-7 scenario: Tab A bumps the version to 2; Tab B
    (still on its old GET'd version 1) sends a PATCH with If-Match: 1
    → server returns 409 + the Rule #71 envelope."""
    c = _client()
    token = _login(c)
    rec = _create(c, token)
    # Tab A bumps the version.
    c.patch(
        f"/api/vehicles/{rec['id']}/draft",
        json={"name": "from-tab-A"},
        headers=_h(token, if_match=1),
    )
    # Tab B (stale) tries to patch with the old version.
    r = c.patch(
        f"/api/vehicles/{rec['id']}/draft",
        json={"frame": {"lengthM": 999.0}},  # nonsense that MUST be refused
        headers=_h(token, if_match=1),
    )
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["message"] == (
        "patch blocked: draft version mismatch (concurrent edit detected)"
    )
    assert detail["code"] == "version_conflict"
    assert "Rule #71" in detail["rule"]
    assert detail["stored_version"] == 2
    assert detail["expected_version"] == 1
    assert "refetch" in detail["reason"].lower()
    # Crucially: the server's state is UNCHANGED — Tab B's nonsense
    # didn't land.
    r_get = c.get(f"/api/vehicles/{rec['id']}", headers=_h(token))
    assert r_get.json()["draft"]["frame"]["lengthM"] == 1.5
    assert r_get.json()["draft"]["name"] == "from-tab-A"


def test_patch_409_envelope_carries_all_actionable_fields():
    """The 409 detail MUST include every field a UI needs to walk the
    operator through recovery without a documentation lookup."""
    c = _client()
    token = _login(c)
    rec = _create(c, token)
    # Bump version twice so the stale gap is bigger than 1.
    c.patch(
        f"/api/vehicles/{rec['id']}/draft",
        json={"name": "v2"},
        headers=_h(token, if_match=1),
    )
    c.patch(
        f"/api/vehicles/{rec['id']}/draft",
        json={"name": "v3"},
        headers=_h(token, if_match=2),
    )
    r = c.patch(
        f"/api/vehicles/{rec['id']}/draft",
        json={"name": "stale"},
        headers=_h(token, if_match=1),
    )
    assert r.status_code == 409
    detail = r.json()["detail"]
    required = {
        "code",
        "message",
        "reason",
        "rule",
        "stored_version",
        "expected_version",
    }
    assert required.issubset(detail.keys()), (
        f"missing fields: {required - detail.keys()}"
    )
    assert detail["stored_version"] == 3
    assert detail["expected_version"] == 1


def test_patch_tolerates_client_version_ahead_of_server():
    """If the client's `If-Match` is HIGHER than the server's version,
    this can only happen via a buggy client (or a misconfigured replay).
    The server MUST tolerate it rather than block an otherwise-valid
    patch — the contract is "refuse a STALE client", not "refuse any
    mismatch in either direction"."""
    c = _client()
    token = _login(c)
    rec = _create(c, token)  # version=1
    r = c.patch(
        f"/api/vehicles/{rec['id']}/draft",
        json={"name": "ahead"},
        headers=_h(token, if_match=99),  # impossibly ahead
    )
    # Either 200 (tolerated, patched) — server is forgiving.
    # NOT 409 — that would lock out a recoverable client.
    assert r.status_code == 200, r.text


def test_patch_rejects_malformed_if_match():
    """Garbage in the header MUST yield a clear 400, not a silent
    fallback to "no OCC check" (would defeat the purpose)."""
    c = _client()
    token = _login(c)
    rec = _create(c, token)
    h = _h(token)
    h["If-Match"] = "not-a-number"
    r = c.patch(
        f"/api/vehicles/{rec['id']}/draft",
        json={"name": "x"},
        headers=h,
    )
    assert r.status_code == 400, r.text
    assert "If-Match" in r.json()["detail"]


def test_patch_accepts_quoted_if_match_value():
    """RFC 7232 ETags are quoted strings (`"3"`). The server MUST accept
    both quoted and bare integers for ergonomic clients."""
    c = _client()
    token = _login(c)
    rec = _create(c, token)
    h = _h(token)
    h["If-Match"] = '"1"'  # quoted, per RFC
    r = c.patch(
        f"/api/vehicles/{rec['id']}/draft",
        json={"name": "quoted-version"},
        headers=h,
    )
    assert r.status_code == 200, r.text


def test_patch_rejects_zero_or_negative_if_match():
    """Versions start at 1 on creation; 0 / negative are structurally
    invalid. The server MUST reject with 400, distinct from a stale
    409 (different recovery path)."""
    c = _client()
    token = _login(c)
    rec = _create(c, token)
    for bad in ("0", "-1"):
        h = _h(token)
        h["If-Match"] = bad
        r = c.patch(
            f"/api/vehicles/{rec['id']}/draft",
            json={"name": "bad"},
            headers=h,
        )
        assert r.status_code == 400, (bad, r.text)


# ---------------------------------------------------------------------------
# The SG-7 end-to-end story — both protections compose
# ---------------------------------------------------------------------------
def test_sg7_two_tab_scenario_reproduced_and_blocked():
    """End-to-end of the exact SG-7 finding:

      Tab A: GET → version 1 → mutates → PATCH(If-Match=1) → version 2.
      Tab B: GET earlier → version 1 (cached locally) → mutates ONE
             nested field (frame.diameterM) → PATCH(If-Match=1) → 409.

    Pre-J-R7.RULE71.1 Tab B's shallow-merge PATCH would have clobbered
    Tab A's frame.lengthM AND succeeded silently. Post-fix Tab B is
    refused; Tab A's edit survives intact.
    """
    c = _client()
    token = _login(c)
    rec = _create(c, token)
    assert rec["version"] == 1
    assert rec["draft"]["frame"]["lengthM"] == 1.5
    assert rec["draft"]["frame"]["diameterM"] == 0.155

    # Tab A bumps frame.lengthM to 2.0.
    r_a = c.patch(
        f"/api/vehicles/{rec['id']}/draft",
        json={"frame": {"lengthM": 2.0}},
        headers=_h(token, if_match=1),
    )
    assert r_a.status_code == 200
    assert r_a.json()["version"] == 2
    # Sanity: deep merge preserved diameter.
    assert r_a.json()["draft"]["frame"]["diameterM"] == 0.155

    # Tab B (stale) tries to bump diameter, still believing version is 1.
    r_b = c.patch(
        f"/api/vehicles/{rec['id']}/draft",
        json={"frame": {"diameterM": 0.2}},
        headers=_h(token, if_match=1),
    )
    assert r_b.status_code == 409, "SG-7 not blocked!"

    # Final server state: Tab A's edit intact, no silent clobber.
    r_final = c.get(f"/api/vehicles/{rec['id']}", headers=_h(token))
    assert r_final.json()["version"] == 2
    assert r_final.json()["draft"]["frame"]["lengthM"] == 2.0  # Tab A survived
    assert r_final.json()["draft"]["frame"]["diameterM"] == 0.155  # Tab B refused

    # Recovery path: Tab B refetches, sees length=2.0, re-applies its
    # diameter edit on top with the fresh If-Match=2.
    r_recover = c.patch(
        f"/api/vehicles/{rec['id']}/draft",
        json={"frame": {"diameterM": 0.2}},
        headers=_h(token, if_match=2),
    )
    assert r_recover.status_code == 200
    assert r_recover.json()["draft"]["frame"]["lengthM"] == 2.0  # preserved
    assert r_recover.json()["draft"]["frame"]["diameterM"] == 0.2  # applied
