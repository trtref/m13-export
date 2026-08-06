"""J-NCS.B1 — Wire-level tests for the ballistic-baseline template
scenario + the `Scenario.kind` taxonomy extension.

Coverage:

* `POST /api/scenarios/templates/ballistic-baseline` returns 201 with a
  fresh Scenario instance + `kind: "template"`.
* Each load yields a NEW UUID (the canonical template id stays reserved
  for the factory).
* The instantiated scenario picks Qabthah1 (stable tail-fin — verified
  in `rocket_properties.yaml::stability.classification`) so the Rule #18
  guard doesn't hide the passthrough chain.
* The gnc_draft uses the J-NCS.A1 surfaces (passthrough × 2 +
  ballistic-passthrough) — proves the A-phase work flowed all the way
  to B1.
* Unknown template ids return 404 with `available_templates` so the
  wizard can render an actionable error.
* `Scenario.kind` is `Optional` with default `"user-saved"` — pre-Rev 3
  POST /api/scenarios calls (no kind field) deserialize successfully
  AND echo `kind: "user-saved"` back on GET (Rule #20 bit-exact
  backward compat).
* Rule #62 taxonomy: `kind` rejects invalid values with 422.

@req Rule #14 (TS↔Py parity) Rule #20 (bit-exact backward compat)
@req Rule #62 (registry taxonomy) Rule #82 (completion-ratio spirit)
@req J-NCS.B1 founding session
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import create_app  # noqa: E402
from m13_py.server import scenarios as scenarios_module  # noqa: E402


@pytest.fixture
def client(monkeypatch) -> TestClient:
    # Isolate each test from the in-memory scenario store so they don't
    # pollute each other (the store is module-global).
    scenarios_module._reset_for_tests()
    return TestClient(create_app())


# ── Template loader endpoint ────────────────────────────────────────────


def test_template_endpoint_returns_201(client):
    """`POST /api/scenarios/templates/ballistic-baseline` returns 201 +
    a Scenario shape with the template metadata."""
    r = client.post("/api/scenarios/templates/ballistic-baseline")
    assert r.status_code == 201, r.text
    body = r.json()
    # UUID-shaped (hex) instance id, NOT the canonical template id.
    assert body["id"] != "ballistic-baseline", (
        f"template loader didn't re-id — operator's edits would land "
        f"in the canonical template slot. Got id={body['id']!r}"
    )
    assert len(body["id"]) == 32, f"expected hex UUID, got {body['id']!r}"
    # Provenance tag — Rev 3 J-NCS.B1
    assert body.get("kind") == "template", body
    assert "Ballistic Baseline" in body["name"]


def test_template_loaded_instance_has_kind_template(client):
    """The loaded instance MUST carry `kind: "template"` so the
    certification reviewer sees explicitly this was a template-sign
    (Rule #82 spirit preservation — the operator skipped wizard pages by
    accepting a vetted baseline, AND that fact is recorded)."""
    r = client.post("/api/scenarios/templates/ballistic-baseline")
    assert r.status_code == 201, r.text
    instance_id = r.json()["id"]

    # Re-fetch — the kind survives a GET round-trip.
    r2 = client.get(f"/api/scenarios/{instance_id}")
    assert r2.status_code == 200, r2.text
    assert r2.json().get("kind") == "template"


def test_template_uses_stable_rocket(client):
    """The baseline picks Qabthah1 (classification: stable). Without
    this, Rule #18 would HIDE `passthrough` in the wizard picker on the
    next operator edit + sandbox-warn the run."""
    r = client.post("/api/scenarios/templates/ballistic-baseline")
    assert r.status_code == 201, r.text
    body = r.json()
    vd = body["vehicleDraft"]
    assert vd.get("cloneSource") == "Qabthah1", vd


def test_template_gnc_draft_uses_passthrough_chain(client):
    """Proves the J-NCS.A1 surfaces (passthrough control +
    ballistic-passthrough allocation) flowed all the way to the
    template factory — a single-source check that the no-control
    chain is reachable end-to-end."""
    r = client.post("/api/scenarios/templates/ballistic-baseline")
    assert r.status_code == 201, r.text
    gd = r.json()["gncDraft"]
    assert gd["navigation"]["backend"] == "truth", gd
    # J-GNC session 6 — guidance is an explicit program now (the removed
    # legacy perPhase map would 422 on the run wire). The no-control baseline
    # flies a single passthrough segment to end-of-flight (guard `manual`).
    program = gd["guidance"]["program"]
    assert program == [
        {"lawId": "passthrough", "guard": "manual", "guardValue": None}
    ], gd
    assert gd["control"]["backend"] == "passthrough", gd
    assert gd["allocation"]["backend"] == "ballistic-passthrough", gd


def test_template_unknown_id_returns_404_with_available_list(client):
    """Rule #13 fail-loud — the operator gets an actionable error."""
    r = client.post("/api/scenarios/templates/does-not-exist")
    assert r.status_code == 404, r.text
    detail = r.json()["detail"]
    assert detail.get("reason") == "template_not_found", detail
    available = detail.get("available_templates") or []
    assert "ballistic-baseline" in available, available


def test_template_each_load_yields_distinct_instance(client):
    """The canonical template id is reserved for the factory; each
    load yields a fresh UUID. Two loads MUST not collide."""
    r1 = client.post("/api/scenarios/templates/ballistic-baseline")
    r2 = client.post("/api/scenarios/templates/ballistic-baseline")
    assert r1.status_code == 201
    assert r2.status_code == 201
    assert r1.json()["id"] != r2.json()["id"]
    # Both visible in the list.
    listing = client.get("/api/scenarios").json()
    ids = {entry["id"] for entry in listing}
    assert r1.json()["id"] in ids
    assert r2.json()["id"] in ids


# ── Scenario.kind taxonomy + backward compatibility ────────────────────


def test_user_saved_scenarios_default_to_user_saved_kind(client):
    """Pre-Rev 3 callers (no `kind` field in POST body) MUST receive
    `kind: "user-saved"` on the response — the default keeps Rule #20
    bit-exact backward compat (existing clients continue working)."""
    payload = {
        "name": "test scenario",
        "notes": "",
        "vehicleDraft": {"cloneSource": "Qabthah1"},
        "missionDraft": {"missionType": "ballistic"},
        "gncDraft": {},
    }
    r = client.post("/api/scenarios", json=payload)
    assert r.status_code == 201, r.text
    assert r.json().get("kind") == "user-saved"


def test_existing_scenario_without_kind_deserializes_with_default():
    """Pydantic load path — a serialized pre-Rev 3 scenario (no `kind`
    field on disk) deserializes successfully + receives the default.
    Tests Rule #20 bit-exact backward compat at the Pydantic level
    (not via the endpoint), which is the path used when scenarios.py
    eventually moves to SQLite persistence (J-SCENARIOS-SQLITE).
    """
    from datetime import datetime, timezone
    from m13_py.server.scenarios import Scenario

    # Simulate a pre-Rev 3 dict that has no `kind` field.
    pre_rev3 = {
        "id": "legacy-uuid",
        "name": "pre-rev3 scenario",
        "notes": "",
        "createdAt": datetime.now(timezone.utc).isoformat(),
        "updatedAt": datetime.now(timezone.utc).isoformat(),
        "lastRunId": None,
        "vehicleDraft": {},
        "missionDraft": {},
        "gncDraft": {},
        # No `kind` field — pre-Rev 3 shape
    }
    s = Scenario.model_validate(pre_rev3)
    assert s.kind == "user-saved"


def test_scenario_kind_enum_validation_rejects_invalid(client):
    """Rule #62 taxonomy — `kind: "invalid"` is rejected by Pydantic
    Literal validation. The wire MUST refuse a typo so the registry +
    the runtime stay in lockstep."""
    payload = {
        "name": "x",
        "notes": "",
        "vehicleDraft": {},
        "missionDraft": {},
        "gncDraft": {},
        "kind": "made-up-kind",  # ← not in ScenarioKind Literal
    }
    r = client.post("/api/scenarios", json=payload)
    # ScenarioCreate doesn't have `kind` (it's server-stamped on Scenario
    # but not authorable in the create body). Extra fields are forbidden
    # by `extra='forbid'` on `_AliasModel`, so this should 422.
    assert r.status_code in (400, 422), r.text
