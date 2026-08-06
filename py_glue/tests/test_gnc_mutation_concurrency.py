"""J-R7.RULE71.GNC — GNC PATCH mutation-concurrency tests (Rule #71).

Rule #71 (Mutation Concurrency Discipline) — the
`PATCH /api/gnc-config/drafts/{id}` endpoint MUST:
  1. DEEP-merge the patch into the stored draft (preserve untouched
     nested keys instead of clobbering the whole parent object).
  2. Respect `If-Match: <version>` as an optimistic-concurrency guard
     — return HTTP 409 with the Rule #71 envelope if the caller's
     version lags the server (lost-update protection).
  3. Refuse to PATCH a signed draft (409).

Complements:
  * `test_gnc_workflow_atomicity.py` — Rule #70 sign-time OCC.

Where #70 protects the SEAL action against stale state, #71 protects
the MUTATION action against concurrent writers.
"""
from __future__ import annotations

import os

# Pin the audit signing key BEFORE importing server modules.
os.environ.setdefault(
    "JIHAD_AUTH_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)

from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth, gnc  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


def _qualification_context() -> dict:
    return {
        "qualified_envelope": {
            "altitude_m_min": 0,
            "altitude_m_max": 100_000,
            "speed_m_s_min": 0,
            "speed_m_s_max": 3_000,
            "mach_min": 0,
            "mach_max": 10,
            "qbar_pa_min": 0,
            "qbar_pa_max": 200_000,
            "mass_kg_min": 10,
            "mass_kg_max": 1_000,
            "max_target_range_m": 200_000,
            "max_waypoints": 8,
            "allowed_launch_modes": ["ground"],
        },
        "derived_runtime_models": [],
    }


def _client() -> TestClient:
    gnc._reset_gnc_store_for_tests()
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


def _create(c: TestClient, token: str, draft: dict | None = None) -> dict:
    body = draft if draft is not None else {"navigation": {"backend": "ekf15"}}
    body = {
        **body,
        "discreteCommands": {
            "schemaVersion": "m13.gnc-discrete-commands.v2",
            "transitions": [],
        },
        "flightPackageQualification": _qualification_context(),
    }
    r = c.post("/api/gnc-config/drafts", json=body, headers=_h(token))
    assert r.status_code == 201, r.text
    return r.json()


# ---------------------------------------------------------------------------
# Deep merge — preserves sibling keys
# ---------------------------------------------------------------------------
def test_partial_nested_patch_preserves_sibling_keys():
    """A PATCH that touches one child key of `navigation` MUST NOT drop
    the other navigation keys."""
    c = _client()
    token = _login(c)
    rec = _create(c, token, {"navigation": {"backend": "ekf15", "q": [1, 2, 3]}})
    r = c.patch(
        f"/api/gnc-config/drafts/{rec['id']}",
        json={"navigation": {"backend": "ekf15"}},
        headers=_h(token),
    )
    assert r.status_code == 200, r.text
    nav = r.json()["draft"]["navigation"]
    assert nav["backend"] == "ekf15"
    assert nav["q"] == [1, 2, 3]  # sibling preserved


# ---------------------------------------------------------------------------
# If-Match OCC guard
# ---------------------------------------------------------------------------
def test_patch_with_matching_if_match_succeeds():
    c = _client()
    token = _login(c)
    rec = _create(c, token)
    r = c.patch(
        f"/api/gnc-config/drafts/{rec['id']}",
        json={"guidance": {"backend": "pn"}},
        headers=_h(token, if_match=rec["version"]),
    )
    assert r.status_code == 200, r.text
    assert r.json()["version"] == rec["version"] + 1


def test_patch_with_stale_if_match_returns_409():
    c = _client()
    token = _login(c)
    rec = _create(c, token)
    # Bump the version once.
    c.patch(
        f"/api/gnc-config/drafts/{rec['id']}",
        json={"guidance": {"backend": "pn"}},
        headers=_h(token),
    )
    # Now patch with the stale version → 409.
    r = c.patch(
        f"/api/gnc-config/drafts/{rec['id']}",
        json={"control": {"backend": "lqr"}},
        headers=_h(token, if_match=rec["version"]),
    )
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert "Rule #71" in detail["rule"]
    assert detail["stored_version"] == rec["version"] + 1
    assert detail["expected_version"] == rec["version"]


def test_patch_without_if_match_always_succeeds():
    """Omitting If-Match = no concurrency check (pre-OCC compat)."""
    c = _client()
    token = _login(c)
    rec = _create(c, token)
    # Bump version once.
    c.patch(
        f"/api/gnc-config/drafts/{rec['id']}",
        json={"guidance": {"backend": "pn"}},
        headers=_h(token),
    )
    # Patch without If-Match — should succeed even though version is stale.
    r = c.patch(
        f"/api/gnc-config/drafts/{rec['id']}",
        json={"control": {"backend": "lqr"}},
        headers=_h(token),
    )
    assert r.status_code == 200, r.text


def test_patch_signed_draft_returns_409():
    """A signed draft is frozen — PATCH must return 409."""
    c = _client()
    token = _login(c)
    rec = _create(c, token)
    # Sign the draft.
    r = c.post(
        f"/api/gnc-config/drafts/{rec['id']}/sign",
        json={"summary": "test", "expectedVersion": rec["version"]},
        headers=_h(token),
    )
    assert r.status_code == 200, r.text
    # Now try to PATCH — should 409.
    r = c.patch(
        f"/api/gnc-config/drafts/{rec['id']}",
        json={"control": {"backend": "lqr"}},
        headers=_h(token),
    )
    assert r.status_code == 409, r.text
    assert "signed" in r.json()["detail"].lower()


def test_patch_nonexistent_draft_returns_404():
    c = _client()
    token = _login(c)
    r = c.patch(
        "/api/gnc-config/drafts/nonexistent-id",
        json={"control": {"backend": "lqr"}},
        headers=_h(token),
    )
    assert r.status_code == 404, r.text


def test_patch_empty_body_returns_400():
    c = _client()
    token = _login(c)
    rec = _create(c, token)
    r = c.patch(
        f"/api/gnc-config/drafts/{rec['id']}",
        json={},
        headers=_h(token),
    )
    assert r.status_code == 400, r.text
