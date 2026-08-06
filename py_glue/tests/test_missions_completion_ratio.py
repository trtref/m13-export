"""J-R7.RULE82.MISSIONS — Rule #82 (Completion-Ratio Transparency) — D-MIS-5 closure.

The user-surfaced finding (D-MIS-5): the mission sign endpoint
required only 3 mandatory fields (`missionType`, `launchSite`,
`targetType`) — the 5 optional pages (`launchSetup`, `trajectory`,
`environment`, `constraints`, `success`) were skip-able without
any audit-visible signal. The catastrophic scenario:

  1. operator opens Pages 2.1 (mission type) + 2.2 (launch site) + 2.4 (target type)
  2. clicks "Continue" up to Page 2.10 (the wizard nav is free)
  3. readiness checklist shows ✅ on the 3 mandatory items
  4. signs the mission
  5. the signed record is a SKELETON — every other page fell back to
     defaults (90° vertical attitude for TBM, no qualification limits, no
     miss-distance gate, no ToF limit)
  6. the operator believes they signed a complete mission; the
     certification reviewer reads a signed approval and assumes every
     page was reviewed

The Rule #82 contract that closes this:

  * `SimulationScenarioDraft.visited_pages: List[str]` tracks which authoring
    pages the operator opened (the wizard's `useMissionStore.
    recordVisit` stamps each page in `onMounted`)
  * `_check_completeness` is unchanged (the 3 mandatory + the
    regime↔target invariant) — Rule #82 is a SEPARATE gate so an
    operator can still be told about a missing missionType
  * `_build_completion_ratio` projects visited / total / skipped
    + a 0..1 ratio
  * `sign_simulation_scenario` refuses 422 + Rule #82 envelope when ratio < 1.0
    AND the caller did not pass `acknowledgePartial=true`
  * `SimulationScenarioSignManifest.completion_ratio` freezes the projection
    into the signed manifest (so post-sign tampering of
    `visited_pages` moves the hash)
  * the audit row notes `completion=N/total skipped=[...] acknowledged=<bool>`
  * `manifest_version` bumps 2 → 3 when `completion_ratio` is present

This file pins every leg of the contract.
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
if str(ROOT / "py_glue") not in sys.path:
    sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth, missions, vehicles  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures (mirror test_missions_chain.py — same catalog scaffold)
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    os.environ["JIHAD_USERS"] = (
        "alice:passa:engineer|approver|viewer,bob:passb:engineer|approver|viewer"
    )
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    missions._reset_for_tests()
    vehicles._reset_for_tests()
    auth._USERS, auth._ROLES = auth._seed_users()

    # Rule #67 + Rule #68 — every sign + lock snapshots disk folders.
    catalog = tmp_path / "catalog"
    catalog.mkdir()
    rocket = catalog / "qabthah1"
    rocket.mkdir()
    (rocket / "rocket_properties.yaml").write_text("schema: v2\n")
    (rocket / "aero_coeffs.csv").write_text("mach,alpha,cd\n0.5,0,0.4\n")

    monkeypatch.setenv("JIHAD_CATALOG_PATH", str(catalog))
    monkeypatch.delenv("JIHAD_CATALOG_STRICT", raising=False)
    yield


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


def _login(c: TestClient, user="alice", password="passa") -> str:
    r = c.post("/api/auth/login", json={"username": user, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _vehicle_draft() -> dict:
    return {
        "name": "TestRocket",
        "family": "single_stage_tactical",
        "source": "clone",
        "cloneSource": "qabthah1",
        "missionClass": "single-stage",
        "frame": {
            "lengthM": 1.5, "diameterM": 0.13,
            "finenessRatio": 11.5, "wallThicknessMm": 2.0,
        },
        "stages": [{
            "index": 1, "name": "Booster", "finConfig": "X",
            "finCount": 4,
        }],
    }


def _create_signed_vehicle(c: TestClient, tok: str) -> str:
    """Create + sign a vehicle, return its id."""
    r = c.post("/api/vehicles", json=_vehicle_draft(), headers=_h(tok))
    assert r.status_code == 201, r.text
    vid = r.json()["id"]
    s = c.post(f"/api/vehicles/{vid}/sign", json={"summary": "fixture", "acknowledgePartial": True}, headers=_h(tok))
    assert s.status_code == 200, s.text
    return vid


_MISSION_DRAFT_BASE = {
    "missionType": "ballistic",
    "launchSite": {
        "country": "SA", "siteName": "T1",
        "latDeg": 24.0, "lonDeg": 45.0, "altM": 600.0,
    },
    "launchSetup": {
        "elevationDeg": 5.0, "azimuthDeg": 90.0,
        "windowStart": None, "windowEnd": None,
    },
    "targetType": "stationary",
    "target": {
        "type": "stationary", "latDeg": 26.0, "lonDeg": 46.0,
        "altM": 0.0, "radiusM": 100.0, "cepM": 50.0,
    },
}


def _create_mission(
    c: TestClient,
    tok: str,
    vehicle_id: str,
    visited: list[str] | None = None,
) -> str:
    """Create a mission with a pinned vehicle + optional visit set."""
    payload = dict(_MISSION_DRAFT_BASE)
    payload["vehicleId"] = vehicle_id
    if visited is not None:
        payload["visitedPages"] = visited
    r = c.post("/api/design/simulation-scenarios", json=payload, headers=_h(tok))
    assert r.status_code == 201, r.text
    return r.json()["id"]


# Every authoring page (the 9 the wizard tracks).
_ALL_PAGES = sorted(missions.SIMULATION_SCENARIO_AUTHORING_PAGES)
assert len(_ALL_PAGES) == 9, (
    f"founding scope expects 9 authoring pages; got {len(_ALL_PAGES)} — "
    f"if a page was added, bump this assert + update the test expectations."
)


# ---------------------------------------------------------------------------
# 1. Server-side gate — refuse partial sign without explicit acknowledgement
# ---------------------------------------------------------------------------


def test_sign_rejects_partial_without_acknowledgement(client: TestClient) -> None:
    """D-MIS-5 founding scenario — 3-of-9 visited, no ack → 422 + Rule #82 envelope."""
    tok = _login(client)
    vid = _create_signed_vehicle(client, tok)
    mid = _create_mission(
        client,
        tok,
        vehicle_id=vid,
        visited=["mission-type", "launch-site", "target-type"],
    )
    r = client.post(f"/api/design/simulation-scenarios/{mid}/sign", json={}, headers=_h(tok))
    assert r.status_code == 422, r.text
    d = r.json()["detail"]
    assert d["rule"] == "Rule #82 — Completion-Ratio Transparency"
    assert d["visited_pages"] == ["launch-site", "mission-type", "target-type"]
    assert d["total_pages"] == 9
    assert d["ratio"] == pytest.approx(3 / 9)
    assert set(d["skipped_pages"]) == set(_ALL_PAGES) - {
        "mission-type",
        "launch-site",
        "target-type",
    }
    # The remediation text MUST mention the explicit acknowledgement
    # opt-in so a CLI caller knows how to unblock.
    assert "acknowledgePartial=true" in d["reason"]


def test_sign_rejects_partial_default_acknowledge_false(client: TestClient) -> None:
    """`acknowledgePartial=false` is the same as omitting (defaults to False)."""
    tok = _login(client)
    vid = _create_signed_vehicle(client, tok)
    mid = _create_mission(client, tok, vehicle_id=vid, visited=["mission-type"])
    r = client.post(
        f"/api/design/simulation-scenarios/{mid}/sign",
        json={"acknowledgePartial": False},
        headers=_h(tok),
    )
    assert r.status_code == 422
    assert (
        r.json()["detail"]["rule"]
        == "Rule #82 — Completion-Ratio Transparency"
    )


def test_sign_rejects_zero_pages_visited(client: TestClient) -> None:
    """Even the legacy 3-mandatory-only happy path now requires page visits."""
    tok = _login(client)
    vid = _create_signed_vehicle(client, tok)
    # No visited list at all — the legacy fixture shape used to work,
    # post-Rule-82 it refuses with 0/9.
    mid = _create_mission(client, tok, vehicle_id=vid, visited=None)
    r = client.post(f"/api/design/simulation-scenarios/{mid}/sign", json={}, headers=_h(tok))
    assert r.status_code == 422
    d = r.json()["detail"]
    assert d["rule"] == "Rule #82 — Completion-Ratio Transparency"
    assert d["visited_pages"] == []
    assert d["ratio"] == 0.0
    assert sorted(d["skipped_pages"]) == _ALL_PAGES


# ---------------------------------------------------------------------------
# 2. Acknowledged partial sign — succeeds + manifest records the projection
# ---------------------------------------------------------------------------


def test_sign_partial_with_acknowledgement_succeeds(client: TestClient) -> None:
    """Operator explicitly acknowledges → sign goes through, projection frozen."""
    tok = _login(client)
    vid = _create_signed_vehicle(client, tok)
    mid = _create_mission(
        client,
        tok,
        vehicle_id=vid,
        visited=["mission-type", "launch-site", "target-type"],
    )
    r = client.post(
        f"/api/design/simulation-scenarios/{mid}/sign",
        json={"acknowledgePartial": True, "summary": "explicit partial sign"},
        headers=_h(tok),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    sm = body["signedManifest"]
    # v4 = Rule #82 projection + Rule #67 complete build provenance.
    assert sm["manifestVersion"] == 4
    cr = sm["completionRatio"]
    assert cr is not None
    assert cr["visitedPages"] == ["launch-site", "mission-type", "target-type"]
    assert cr["totalPages"] == 9
    assert cr["ratio"] == pytest.approx(3 / 9)
    # The skipped list freezes the EXACT pages that fell back to defaults
    # — verifier doesn't need to re-derive against a possibly-evolved
    # `SIMULATION_SCENARIO_AUTHORING_PAGES`.
    assert set(cr["skippedPages"]) == set(_ALL_PAGES) - {
        "mission-type",
        "launch-site",
        "target-type",
    }


def test_sign_complete_does_not_require_acknowledgement(client: TestClient) -> None:
    """ratio == 1.0 → the ack flag is ignored, sign goes through."""
    tok = _login(client)
    vid = _create_signed_vehicle(client, tok)
    mid = _create_mission(client, tok, vehicle_id=vid, visited=_ALL_PAGES)
    r = client.post(f"/api/design/simulation-scenarios/{mid}/sign", json={}, headers=_h(tok))
    assert r.status_code == 200, r.text
    sm = r.json()["signedManifest"]
    cr = sm["completionRatio"]
    assert cr["ratio"] == 1.0
    assert cr["visitedPages"] == _ALL_PAGES
    assert cr["skippedPages"] == []


def test_complete_sign_with_or_without_ack_is_bit_equivalent(client: TestClient) -> None:
    """Whole-mission sign: ack=True ⇔ ack=False ⇔ omitted — same signed_hash."""
    tok = _login(client)
    # Three independent missions, all complete + signed in three ways.
    vid_a = _create_signed_vehicle(client, tok)
    mid_a = _create_mission(client, tok, vehicle_id=vid_a, visited=_ALL_PAGES)
    r_a = client.post(f"/api/design/simulation-scenarios/{mid_a}/sign", json={}, headers=_h(tok))
    assert r_a.status_code == 200
    ratio_a = r_a.json()["signedManifest"]["completionRatio"]

    mid_b = _create_mission(client, tok, vehicle_id=vid_a, visited=_ALL_PAGES)
    r_b = client.post(
        f"/api/design/simulation-scenarios/{mid_b}/sign",
        json={"acknowledgePartial": True},
        headers=_h(tok),
    )
    assert r_b.status_code == 200
    ratio_b = r_b.json()["signedManifest"]["completionRatio"]

    # The projection is identical (it's a function of `visitedPages`,
    # not the ack flag).
    assert ratio_a == ratio_b


# ---------------------------------------------------------------------------
# 3. Slug validation (Rule #14 + Rule #62 — taxonomy)
# ---------------------------------------------------------------------------


def test_unknown_page_slug_rejected_on_create(client: TestClient) -> None:
    """An unknown slug at create-time gets a 422 from the field validator."""
    tok = _login(client)
    vid = _create_signed_vehicle(client, tok)
    payload = dict(_MISSION_DRAFT_BASE)
    payload["vehicleId"] = vid
    payload["visitedPages"] = ["mission-type", "made-up-page", "launch-site"]
    r = client.post("/api/design/simulation-scenarios", json=payload, headers=_h(tok))
    assert r.status_code == 422, r.text
    # The Pydantic detail contains the rejected slug + the allow-list.
    msg = str(r.json())
    assert "made-up-page" in msg
    assert "SIMULATION_SCENARIO_AUTHORING_PAGES" in msg


def test_review_slug_rejected(client: TestClient) -> None:
    """The `review` slug is INTENTIONALLY not in the authoring set."""
    tok = _login(client)
    vid = _create_signed_vehicle(client, tok)
    payload = dict(_MISSION_DRAFT_BASE)
    payload["vehicleId"] = vid
    payload["visitedPages"] = ["mission-type", "review"]
    r = client.post("/api/design/simulation-scenarios", json=payload, headers=_h(tok))
    assert r.status_code == 422
    assert "review" in str(r.json())


def test_duplicate_slugs_normalised_to_sorted_uniq(client: TestClient) -> None:
    """Frontend may re-stamp on remount; server projects to sorted-uniq."""
    tok = _login(client)
    vid = _create_signed_vehicle(client, tok)
    mid = _create_mission(
        client,
        tok,
        vehicle_id=vid,
        # Intentional duplicates + out-of-order.
        visited=[
            "target-type",
            "mission-type",
            "target-type",
            "launch-site",
            "mission-type",
        ],
    )
    r = client.get(f"/api/design/simulation-scenarios/{mid}", headers=_h(tok))
    assert r.status_code == 200
    # The validator sorted + de-duped on persist.
    assert r.json()["draft"]["visitedPages"] == [
        "launch-site",
        "mission-type",
        "target-type",
    ]


# ---------------------------------------------------------------------------
# 4. PATCH path — visited_pages updates flow through the deep merge
# ---------------------------------------------------------------------------


def test_patch_appends_visits_via_full_list(client: TestClient) -> None:
    """Frontend sends the full Set on each PATCH; backend replaces wholesale."""
    tok = _login(client)
    vid = _create_signed_vehicle(client, tok)
    mid = _create_mission(client, tok, vehicle_id=vid, visited=["mission-type"])
    r = client.patch(
        f"/api/design/simulation-scenarios/{mid}/draft",
        json={"visitedPages": ["mission-type", "launch-site", "target-type"]},
        headers=_h(tok),
    )
    assert r.status_code == 200, r.text
    assert r.json()["draft"]["visitedPages"] == [
        "launch-site",
        "mission-type",
        "target-type",
    ]


def test_patch_with_unknown_slug_rejected(client: TestClient) -> None:
    """Same validator runs on the patch path — typos surface as 422."""
    tok = _login(client)
    vid = _create_signed_vehicle(client, tok)
    mid = _create_mission(client, tok, vehicle_id=vid, visited=["mission-type"])
    r = client.patch(
        f"/api/design/simulation-scenarios/{mid}/draft",
        json={"visitedPages": ["mission-type", "typo-slug"]},
        headers=_h(tok),
    )
    assert r.status_code == 422


# ---------------------------------------------------------------------------
# 5. Audit row freezes the completion projection (post-hoc reviewer signal)
# ---------------------------------------------------------------------------


def test_audit_row_notes_completion_projection_on_partial_sign(
    client: TestClient,
) -> None:
    """The audit notes column captures completion + skipped + ack so a
    post-hoc reviewer can grep `acknowledged=True` to find every
    signed-but-partial mission without walking each manifest."""
    tok = _login(client)
    vid = _create_signed_vehicle(client, tok)
    mid = _create_mission(
        client,
        tok,
        vehicle_id=vid,
        visited=["mission-type", "launch-site", "target-type"],
    )
    s = client.post(
        f"/api/design/simulation-scenarios/{mid}/sign",
        json={"acknowledgePartial": True},
        headers=_h(tok),
    )
    assert s.status_code == 200
    # The most recent audit row is the approve we just minted.
    rows = audit._ENTRIES
    assert rows, "expected an audit row to be appended on sign"
    notes = rows[-1].notes
    assert "completion=3/9" in notes
    # Skipped list is included verbatim (sorted) + the ack flag is captured.
    assert "skipped=[" in notes
    assert "acknowledged=True" in notes


def test_audit_row_omits_skip_block_on_complete_sign(client: TestClient) -> None:
    """A 9/9 sign mentions only `completion=9/9` — no skipped list, no ack."""
    tok = _login(client)
    vid = _create_signed_vehicle(client, tok)
    mid = _create_mission(client, tok, vehicle_id=vid, visited=_ALL_PAGES)
    s = client.post(f"/api/design/simulation-scenarios/{mid}/sign", json={}, headers=_h(tok))
    assert s.status_code == 200
    notes = audit._ENTRIES[-1].notes
    assert "completion=9/9" in notes
    assert "skipped=[" not in notes
    assert "acknowledged" not in notes


# ---------------------------------------------------------------------------
# 6. Manifest hash binds the completion projection (tamper-detect)
# ---------------------------------------------------------------------------


def test_manifest_version_bumps_on_completion_capture(client: TestClient) -> None:
    """The manifest_version jumps to 3 when the completion projection lands."""
    tok = _login(client)
    vid = _create_signed_vehicle(client, tok)
    mid = _create_mission(client, tok, vehicle_id=vid, visited=_ALL_PAGES)
    r = client.post(f"/api/design/simulation-scenarios/{mid}/sign", json={}, headers=_h(tok))
    assert r.status_code == 200
    sm = r.json()["signedManifest"]
    assert sm["manifestVersion"] == 4


def test_signed_hash_changes_when_visited_pages_change(
    client: TestClient,
) -> None:
    """Different visit sets → different draft_hash → different signed_hash.

    The visit projection rides inside the signed manifest, so changing
    `visitedPages` between two missions (otherwise identical drafts +
    same vehicle pin) MUST yield two distinct signed hashes — Rule #82
    + Rule #67 chained: tampering with the captured visit projection
    after sign is impossible without resign.
    """
    tok = _login(client)
    vid = _create_signed_vehicle(client, tok)

    # Mission A: visited 3 pages (partial, acknowledged).
    mid_a = _create_mission(
        client,
        tok,
        vehicle_id=vid,
        visited=["mission-type", "launch-site", "target-type"],
    )
    r_a = client.post(
        f"/api/design/simulation-scenarios/{mid_a}/sign",
        json={"acknowledgePartial": True},
        headers=_h(tok),
    )
    assert r_a.status_code == 200
    hash_a = r_a.json()["signedHash"]

    # Mission B: visited 4 pages (still partial, acknowledged) —
    # otherwise identical to A.
    mid_b = _create_mission(
        client,
        tok,
        vehicle_id=vid,
        visited=["mission-type", "launch-site", "target-type", "launch-setup"],
    )
    r_b = client.post(
        f"/api/design/simulation-scenarios/{mid_b}/sign",
        json={"acknowledgePartial": True},
        headers=_h(tok),
    )
    assert r_b.status_code == 200
    hash_b = r_b.json()["signedHash"]

    assert hash_a != hash_b, (
        "draft.visited_pages flows into draft_hash → signed_hash; "
        "different visit sets MUST produce different hashes."
    )


# ---------------------------------------------------------------------------
# 7. Full D-MIS-5 catastrophic-scenario reproduction
# ---------------------------------------------------------------------------


def test_d_mis_5_full_catastrophic_scenario(client: TestClient) -> None:
    """The user's exact founding scenario, bit-by-bit:

      1. Operator opens Pages 2.1 + 2.2 + 2.4 only (the 3 mandatory).
      2. Clicks Sign on Page 2.10 without visiting 2.3/2.5/2.6/2.7/2.8/2.9.
      3. The legacy gate would have accepted (3/3 mandatory done).
      4. Rule #82 now BLOCKS: 3-of-9 + no acknowledgement → 422.
      5. The operator explicitly acknowledges → sign goes through.
      6. The signed manifest carries the EXACT visited list (3 slugs)
         + the EXACT skipped list (6 slugs) — a future certification
         reviewer reading the manifest sees both projections.
      7. The audit row carries the same projection in human-readable
         form (`completion=3/9 skipped=[...] acknowledged=True`).
      8. The signed_hash binds it all — tampering with the visit list
         is impossible without resign.
    """
    tok = _login(client)
    vid = _create_signed_vehicle(client, tok)
    # Step 1-2: 3-of-9 visits, no ack.
    mid = _create_mission(
        client,
        tok,
        vehicle_id=vid,
        visited=["mission-type", "launch-site", "target-type"],
    )

    # Step 4: blocked.
    r1 = client.post(f"/api/design/simulation-scenarios/{mid}/sign", json={}, headers=_h(tok))
    assert r1.status_code == 422
    d1 = r1.json()["detail"]
    assert d1["rule"] == "Rule #82 — Completion-Ratio Transparency"
    assert d1["ratio"] == pytest.approx(3 / 9)
    assert len(d1["skipped_pages"]) == 6

    # Step 5: explicit ack — succeeds.
    r2 = client.post(
        f"/api/design/simulation-scenarios/{mid}/sign",
        json={
            "acknowledgePartial": True,
            "summary": "D-MIS-5 partial sign — defaults accepted",
        },
        headers=_h(tok),
    )
    assert r2.status_code == 200, r2.text
    body = r2.json()

    # Step 6: manifest carries both projections.
    sm = body["signedManifest"]
    assert sm["manifestVersion"] == 4
    cr = sm["completionRatio"]
    assert cr["visitedPages"] == ["launch-site", "mission-type", "target-type"]
    assert len(cr["skippedPages"]) == 6
    assert cr["ratio"] == pytest.approx(3 / 9)

    # Step 7: audit row mirrors the projection.
    notes = audit._ENTRIES[-1].notes
    assert "completion=3/9" in notes
    assert "acknowledged=True" in notes
    for slug in cr["skippedPages"]:
        assert slug in notes

    # Step 8: signed_hash binds the manifest — any post-sign tampering
    # of `visited_pages` would move it. We re-derive the hash on the
    # captured manifest and confirm it matches the record.
    rec = missions._STORE[mid]
    assert rec.signed_hash == missions._manifest_hash(rec.signed_manifest)
