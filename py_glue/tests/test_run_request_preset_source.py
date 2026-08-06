"""J-CLONESOURCE-SEMANTIC-SPLIT Workstream C Lane C3 (2026-06-22)
— pytest cases pinning the new `preset_source` provenance field
on `RunRequest` and its echo on `RunSnapshot`.

Pre-plan a `/api/runs` POST that arrived with `preset='Qabthah1'`
could not distinguish three causes:

  * the operator explicitly cloned Qabthah1 from the library
    (`physicsLineage.kind='library-clone'`); or
  * the operator clicked "Reset physics to family defaults" and
    the family representative happened to be Qabthah1
    (`physicsLineage.kind='family-default'`); or
  * the operator never opened the library and was on a scratch
    draft, but `useRocketStore` defaulted to Qabthah1.

Each of the three is a different operator intent. The bare `preset`
string lost the provenance. Post-plan the wizard tags the channel
that resolved the preset via `RunRequest.preset_source`, the server
echoes it back on `RunSnapshot.preset_source`, and the audit chain
gains a deterministic answer to "WHY this preset?" — closing the
§54 silent-data-leak the J-CLONESOURCE-SEMANTIC-SPLIT plan owns.

Cases pinned here:

  1. Default (None) — pre-plan callers (omitting the field) stay
     bit-exact (Rule #14 backward compat).
  2. Every Literal value (5) round-trips through `model_dump` /
     `model_validate`.
  3. Unknown enum value rejected (Pydantic 422).
  4. POST /api/runs echoes the value back on
     `RunResponse.run_snapshot.preset_source`.
  5. POST without the field echoes `null` on the snapshot
     (the snapshot NEVER manufactures a tag the request didn't
     carry — Rule #36 honest output provenance).
  6. `preset_source` participates in `request_hash` — two requests
     with identical preset but divergent `preset_source` produce
     different snapshot hashes (Rule #20 — the audit chain
     deterministically distinguishes the two channels).
  7. `preset_source` survives the canonical-JSON round-trip used
     by `request_hash` (sort_keys + tight separators).

@req SR-DSN-CLONESOURCE-AUDIT-001 Rule #14 Rule #20 Rule #36
     Rule #54 Rule #67
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError


@pytest.fixture
def client():
    from m13_py.server.app import create_app

    return TestClient(create_app())


def _base_payload(**extra: Any) -> Dict[str, Any]:
    body: Dict[str, Any] = {
        "preset": "single_stage_tactical",
        "dt": 0.01,
        "duration": 1.0,
        "stop_on_ground_impact": True,
    }
    body.update(extra)
    return body


# ---------------------------------------------------------------------------
# 1. Default None — backward compat
# ---------------------------------------------------------------------------
def test_preset_source_defaults_to_none() -> None:
    from m13_py.server.schemas import RunRequest

    req = RunRequest()
    assert req.preset_source is None, (
        "RunRequest default must keep `preset_source=None` so pre-plan "
        "callers stay Rule #14 backward compat."
    )


# ---------------------------------------------------------------------------
# 2. Every Literal round-trips
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "tag",
    [
        "operator-clone",
        "family-default",
        "rocket-store-explicit",
        "rocket-store-default",
        "hardcoded-fallback",
    ],
)
def test_preset_source_literal_round_trips(tag: str) -> None:
    from m13_py.server.schemas import RunRequest

    req = RunRequest(preset_source=tag)
    assert req.preset_source == tag
    dumped = req.model_dump(mode="json", exclude_none=True)
    assert dumped["preset_source"] == tag
    revived = RunRequest.model_validate(dumped)
    assert revived.preset_source == tag


# ---------------------------------------------------------------------------
# 3. Unknown enum rejected
# ---------------------------------------------------------------------------
def test_preset_source_unknown_value_rejected() -> None:
    from m13_py.server.schemas import RunRequest

    with pytest.raises(ValidationError) as excinfo:
        RunRequest(preset_source="bogus-channel")  # type: ignore[arg-type]
    # Pydantic v2 surfaces the offending field name in the error path.
    assert "preset_source" in str(excinfo.value)


# ---------------------------------------------------------------------------
# 4. /api/runs echoes preset_source on the snapshot
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "tag",
    [
        "operator-clone",
        "family-default",
        "rocket-store-explicit",
        "rocket-store-default",
        "hardcoded-fallback",
    ],
)
def test_run_endpoint_echoes_preset_source(client: TestClient, tag: str) -> None:
    resp = client.post(
        "/api/runs",
        json=_base_payload(preset_source=tag),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "run_snapshot" in body, body
    assert body["run_snapshot"]["preset_source"] == tag, (
        f"server must echo `preset_source` verbatim on the snapshot; "
        f"got {body['run_snapshot'].get('preset_source')!r}"
    )


# ---------------------------------------------------------------------------
# 5. Omitted preset_source produces snapshot.preset_source = null
# ---------------------------------------------------------------------------
def test_run_endpoint_omitted_preset_source_echoes_null(client: TestClient) -> None:
    resp = client.post("/api/runs", json=_base_payload())
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # Rule #36 honest output provenance — the snapshot NEVER manufactures
    # a tag the request didn't carry.
    assert body["run_snapshot"]["preset_source"] is None


# ---------------------------------------------------------------------------
# 6. preset_source participates in request_hash (Rule #20)
# ---------------------------------------------------------------------------
def test_preset_source_changes_request_hash(client: TestClient) -> None:
    """Two requests with identical preset but divergent `preset_source`
    must produce different `request_hash` values — the audit chain
    deterministically distinguishes the two channels."""
    r1 = client.post(
        "/api/runs",
        json=_base_payload(preset_source="operator-clone"),
    )
    r2 = client.post(
        "/api/runs",
        json=_base_payload(preset_source="family-default"),
    )
    assert r1.status_code == 200, r1.text
    assert r2.status_code == 200, r2.text
    h1 = r1.json()["run_snapshot"]["request_hash"]
    h2 = r2.json()["run_snapshot"]["request_hash"]
    assert h1 != h2, (
        "preset_source must fold into the canonical-JSON request_hash "
        "so library-clone and family-default produce distinguishable "
        "audit-chain rows (Rule #20)."
    )


# ---------------------------------------------------------------------------
# 7. Canonical-JSON determinism (Rule #20)
# ---------------------------------------------------------------------------
def test_preset_source_in_canonical_json() -> None:
    from m13_py.server.schemas import RunRequest

    req = RunRequest(
        preset="single_stage_tactical",
        preset_source="operator-clone",
        dt=0.01,
        duration=2.0,
    )
    canonical = json.dumps(
        req.model_dump(mode="json", by_alias=True, exclude_none=False),
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    # The field name must appear in the canonical bytes for any non-None
    # value, otherwise it would not contribute to `request_hash`.
    assert b'"preset_source":"operator-clone"' in canonical, canonical[:512]
    # And the hash must be deterministic across two independent runs.
    h_a = hashlib.sha256(canonical).hexdigest()
    h_b = hashlib.sha256(
        json.dumps(
            req.model_dump(mode="json", by_alias=True, exclude_none=False),
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    assert h_a == h_b
