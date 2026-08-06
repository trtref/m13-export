"""J-R7.RULE71.MISSIONS — Mission PATCH mutation-concurrency tests (Rule #71).

Rule #71 (Mutation Concurrency Discipline) — F-MIS-2 closure mirrored
from J-R7.RULE71.1 (vehicles): the ``PATCH /api/design/simulation-scenarios/{id}/draft``
endpoint MUST:

  1. DEEP-merge the patch into the stored draft (preserve untouched
     nested keys instead of clobbering the whole parent object).
  2. Respect ``If-Match: <version>`` as an optimistic-concurrency guard
     — return HTTP 409 with the Rule #71 envelope if the caller's
     version lags the server (lost-update protection).

Complements:
  * :file:`test_missions.py` — legacy CRUD + 3-item completeness gate.
  * :file:`test_missions_chain.py` — signed design-evidence dependency pin.
  * :file:`test_missions_workflow_atomicity.py` — Rule #70 sign-time OCC
    (F-MIS-1 closure, sibling of this file).

Where #70 protects the SEAL action against stale state, #71 protects
the MUTATION action against concurrent writers. Together they make
"sign on bytes the operator never saw" impossible from both ends — same
contract as vehicles.

@req SR-RULE-71-MISSIONS-001 (Rule #71 PATCH-time OCC + deep merge,
missions surface)
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# Pin the audit signing key + a deterministic user list BEFORE importing
# any server modules — mirrors :file:`test_missions.py` setup.
os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)
_JIHAD_USERS_FOR_CONCURRENCY = (
    "alice:passa:engineer|approver|viewer,"
    "bob:passb:engineer|approver|viewer"
)
os.environ.setdefault("JIHAD_USERS", _JIHAD_USERS_FOR_CONCURRENCY)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth, missions  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures + helpers
# ---------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def _reset() -> None:
    os.environ["JIHAD_USERS"] = _JIHAD_USERS_FOR_CONCURRENCY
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


def _h(token: str, *, if_match: int | str | None = None) -> dict:
    """Build the request headers + (optional) If-Match version.

    The `if_match` arg accepts an int (passed as `str(int)`), a string
    (passed verbatim — useful for the quoted-value / malformed tests),
    or None (header omitted).
    """
    h = {"Authorization": f"Bearer {token}"}
    if if_match is not None:
        h["If-Match"] = str(if_match)
    return h


def _draft_with_nested() -> dict:
    """Complete-enough mission draft with a populated nested
    `launchSite` object so deep-merge tests can target a single child
    key without re-stating the siblings."""
    return {
        "missionType": "ballistic",
        "launchSite": {
            "country": "US",
            "siteName": "Test Range",
            "latDeg": 32.0,
            "lonDeg": -106.0,
            "altM": 1200.0,
        },
        "targetType": "stationary",
        "target": {
            "type": "stationary",
            "latDeg": 32.5,
            "lonDeg": -106.2,
            "altM": 1000.0,
            "facility": "AimPoint-A",
            "radiusM": 100.0,
            "cepM": 5.0,
            "totS": None,
        },
    }


def _create(client: TestClient, token: str, draft: dict | None = None) -> dict:
    body = draft if draft is not None else dict(_draft_with_nested())
    r = client.post("/api/design/simulation-scenarios", json=body, headers=_h(token))
    assert r.status_code == 201, r.text
    return r.json()


# ---------------------------------------------------------------------------
# Deep merge — the F-MIS-2 lost-update fix at the MERGE layer
# ---------------------------------------------------------------------------
def test_partial_nested_patch_preserves_sibling_keys(client: TestClient) -> None:
    """The F-MIS-2 scenario at the merge level: a PATCH that touches one
    child key of ``launchSite`` MUST NOT drop the other launchSite keys.
    Pre-J-R7.RULE71.MISSIONS the shallow merge clobbered the whole
    ``launchSite`` object (the headline F-MIS-2 case from the
    deep-inspection)."""
    token = _login(client)
    rec = _create(client, token)
    # Patch only the country — siteName / lat / lon / alt MUST survive.
    r = client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"launchSite": {"country": "EG"}},
        headers=_h(token),
    )
    assert r.status_code == 200, r.text
    site = r.json()["draft"]["launchSite"]
    assert site["country"] == "EG", "the explicit patch should land"
    assert site["siteName"] == "Test Range", "sibling key was lost (F-MIS-2)"
    assert site["latDeg"] == 32.0, "sibling key was lost (F-MIS-2)"
    assert site["lonDeg"] == -106.0, "sibling key was lost (F-MIS-2)"
    assert site["altM"] == 1200.0, "sibling key was lost (F-MIS-2)"


def test_explicit_null_in_patch_is_atomic_replace_not_skip(
    client: TestClient,
) -> None:
    """Deep merge MUST treat an explicit ``null`` value as "atomic
    replace" (the RFC 7396 contract), NOT as "skip / preserve". The
    Pydantic layer then accepts or rejects per the schema; the merge
    layer's job is just to forward the null down faithfully.

    We use the top-level ``trajectory`` field (Optional[Dict] in
    SimulationScenarioDraft) for this test — it's nullable in the schema, so a
    ``null`` patch survives Pydantic and we can observe the clear."""
    token = _login(client)
    rec = _create(client, token)
    # First set trajectory to something, then null it out — proves the
    # null is forwarded (would be ambiguous if trajectory was never set).
    client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"trajectory": {"shape": "ballistic"}},
        headers=_h(token),
    )
    r = client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"trajectory": None},
        headers=_h(token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["draft"]["trajectory"] is None
    # Deep merge didn't touch the sibling top-level keys.
    assert r.json()["draft"]["missionType"] == "ballistic"
    assert r.json()["draft"]["launchSite"]["siteName"] == "Test Range"


def test_list_or_scalar_in_patch_is_atomic_replace(client: TestClient) -> None:
    """Deep merge applies to DICTS only; lists and scalars are replaced
    atomically. For missions, the test uses the top-level ``missionType``
    (scalar) — a string value REPLACES whatever was there, not merged
    character-by-character."""
    token = _login(client)
    rec = _create(client, token)
    # Scalar replace at the top level.
    r = client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"missionType": "intercept"},
        headers=_h(token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["draft"]["missionType"] == "intercept"
    # Other keys untouched.
    assert r.json()["draft"]["launchSite"]["country"] == "US"
    assert r.json()["draft"]["targetType"] == "stationary"


# ---------------------------------------------------------------------------
# Optimistic concurrency — the F-MIS-2 lost-update fix at the WIRE layer
# ---------------------------------------------------------------------------
def test_patch_without_if_match_still_works(client: TestClient) -> None:
    """Backward compat: pre-J-R7.RULE71.MISSIONS callers (external API
    clients, scripts, the legacy frontend) don't send ``If-Match``. The
    server MUST keep accepting their PATCHes."""
    token = _login(client)
    rec = _create(client, token)
    r = client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"missionType": "intercept"},
        headers=_h(token),  # no If-Match
    )
    assert r.status_code == 200, r.text
    assert r.json()["draft"]["missionType"] == "intercept"


def test_patch_with_matching_if_match_succeeds(client: TestClient) -> None:
    """Canonical workflow: client GET'd version N → mutates → PATCHes
    with ``If-Match: N`` → server's version is still N → write lands."""
    token = _login(client)
    rec = _create(client, token)
    assert rec["version"] == 1
    r = client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"missionType": "intercept"},
        headers=_h(token, if_match=1),
    )
    assert r.status_code == 200, r.text
    assert r.json()["version"] == 2


def test_patch_with_stale_if_match_returns_409(client: TestClient) -> None:
    """The headline F-MIS-2 scenario: Tab A bumps the version to 2;
    Tab B (still on its old GET'd version 1) sends a PATCH with
    ``If-Match: 1`` → server returns 409 + the Rule #71 envelope."""
    token = _login(client)
    rec = _create(client, token)
    # Tab A bumps the version.
    client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"missionType": "intercept"},
        headers=_h(token, if_match=1),
    )
    # Tab B (stale) tries to patch with the old version.
    r = client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"launchSite": {"siteName": "Tab-B-Range"}},
        headers=_h(token, if_match=1),
    )
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["message"] == (
        "patch blocked: draft version mismatch (concurrent edit detected)"
    )
    assert "Rule #71" in detail["rule"]
    assert detail["stored_version"] == 2
    assert detail["expected_version"] == 1
    assert "refetch" in detail["reason"].lower()
    # Crucially: the server's state is UNCHANGED — Tab B's edit didn't
    # land, and Tab A's intercept survives.
    r_get = client.get(f"/api/design/simulation-scenarios/{rec['id']}", headers=_h(token))
    assert r_get.json()["draft"]["missionType"] == "intercept"
    assert r_get.json()["draft"]["launchSite"]["siteName"] == "Test Range"


def test_patch_409_envelope_carries_all_actionable_fields(
    client: TestClient,
) -> None:
    """The 409 detail MUST include every field a UI needs to walk the
    operator through recovery without a documentation lookup. Same wire
    shape as vehicles (Rule #23 — shared envelope so ``isStaleVersion``
    parses both with the same code path)."""
    token = _login(client)
    rec = _create(client, token)
    # Bump version twice so the stale gap is bigger than 1.
    client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"missionType": "intercept"},
        headers=_h(token, if_match=1),
    )
    client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"missionType": "glide"},
        headers=_h(token, if_match=2),
    )
    r = client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"missionType": "cruise"},
        headers=_h(token, if_match=1),
    )
    assert r.status_code == 409
    detail = r.json()["detail"]
    required = {"message", "reason", "rule", "stored_version", "expected_version"}
    assert required.issubset(detail.keys()), (
        f"missing fields: {required - detail.keys()}"
    )
    assert detail["stored_version"] == 3
    assert detail["expected_version"] == 1


def test_patch_tolerates_client_version_ahead_of_server(
    client: TestClient,
) -> None:
    """If the client's ``If-Match`` is HIGHER than the server's version,
    this can only happen via a buggy client (or a misconfigured replay).
    The server MUST tolerate it rather than block an otherwise-valid
    patch — the contract is "refuse a STALE client", not "refuse any
    mismatch in either direction"."""
    token = _login(client)
    rec = _create(client, token)  # version=1
    r = client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"missionType": "intercept"},
        headers=_h(token, if_match=99),  # impossibly ahead
    )
    # Either 200 (tolerated, patched) — server is forgiving.
    # NOT 409 — that would lock out a recoverable client.
    assert r.status_code == 200, r.text


def test_patch_rejects_malformed_if_match(client: TestClient) -> None:
    """Garbage in the header MUST yield a clear 400, not a silent
    fallback to "no OCC check" (would defeat the purpose)."""
    token = _login(client)
    rec = _create(client, token)
    r = client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"missionType": "intercept"},
        headers=_h(token, if_match="not-a-number"),
    )
    assert r.status_code == 400, r.text
    assert "If-Match" in r.json()["detail"]


def test_patch_accepts_quoted_if_match_value(client: TestClient) -> None:
    """RFC 7232 ETags are quoted strings (``"3"``). The server MUST
    accept both quoted and bare integers for ergonomic clients."""
    token = _login(client)
    rec = _create(client, token)
    r = client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"missionType": "intercept"},
        headers=_h(token, if_match='"1"'),  # quoted, per RFC
    )
    assert r.status_code == 200, r.text


def test_patch_rejects_zero_or_negative_if_match(client: TestClient) -> None:
    """Versions start at 1 on creation; 0 / negative are structurally
    invalid. The server MUST reject with 400, distinct from a stale 409
    (different recovery path — refetch vs replay-after-refetch)."""
    token = _login(client)
    rec = _create(client, token)
    for bad in ("0", "-1"):
        r = client.patch(
            f"/api/design/simulation-scenarios/{rec['id']}/draft",
            json={"missionType": "intercept"},
            headers=_h(token, if_match=bad),
        )
        assert r.status_code == 400, (bad, r.text)


# ---------------------------------------------------------------------------
# The F-MIS-2 end-to-end story — both protections compose
# ---------------------------------------------------------------------------
def test_f_mis_2_two_tab_scenario_reproduced_and_blocked(
    client: TestClient,
) -> None:
    """End-to-end of the exact F-MIS-2 finding (sibling of SG-7 on
    vehicles, now mirrored on missions):

      Tab A: GET → version 1 → mutates launchSite.country → PATCH(
             If-Match=1) → version 2.
      Tab B: GET earlier → version 1 (cached locally) → mutates ONE
             nested field (launchSite.siteName) → PATCH(If-Match=1) →
             409.

    Pre-J-R7.RULE71.MISSIONS Tab B's shallow-merge PATCH would have
    clobbered Tab A's launchSite.country AND succeeded silently
    (lost-update + version drift on a top-level signed artifact root).
    Post-fix Tab B is refused; Tab A's edit survives intact."""
    token = _login(client)
    rec = _create(client, token)
    assert rec["version"] == 1
    assert rec["draft"]["launchSite"]["country"] == "US"
    assert rec["draft"]["launchSite"]["siteName"] == "Test Range"

    # Tab A bumps launchSite.country to EG.
    r_a = client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"launchSite": {"country": "EG"}},
        headers=_h(token, if_match=1),
    )
    assert r_a.status_code == 200, r_a.text
    assert r_a.json()["version"] == 2
    assert r_a.json()["draft"]["launchSite"]["country"] == "EG"
    assert r_a.json()["draft"]["launchSite"]["siteName"] == "Test Range"

    # Tab B (still on version 1) tries to rename the site, unaware of
    # Tab A's bump.
    r_b = client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"launchSite": {"siteName": "TabB-Range"}},
        headers=_h(token, if_match=1),
    )
    assert r_b.status_code == 409, (
        f"F-MIS-2 not blocked! Got {r_b.status_code}: {r_b.text}"
    )

    # The server's authoritative state retains Tab A's country AND
    # the original siteName (because Tab B's clobbering PATCH was
    # refused). The deep-merge guarantee + OCC together preserve every
    # surviving edit.
    r_view = client.get(f"/api/design/simulation-scenarios/{rec['id']}", headers=_h(token))
    assert r_view.json()["version"] == 2
    assert r_view.json()["draft"]["launchSite"]["country"] == "EG"
    assert r_view.json()["draft"]["launchSite"]["siteName"] == "Test Range"

    # Tab B refetches, re-applies its intent on top of the new state,
    # PATCHes with the correct version.
    r_b_retry = client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"launchSite": {"siteName": "TabB-Range"}},
        headers=_h(token, if_match=2),
    )
    assert r_b_retry.status_code == 200, r_b_retry.text
    assert r_b_retry.json()["version"] == 3
    # Both intents preserved.
    assert r_b_retry.json()["draft"]["launchSite"]["country"] == "EG"
    assert r_b_retry.json()["draft"]["launchSite"]["siteName"] == "TabB-Range"
