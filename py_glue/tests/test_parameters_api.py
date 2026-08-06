"""R3.14 J-R3.14.2 — Live Parameter API tests.

@req SR-PARAM-002 SR-PARAM-003 SR-PARAM-004

Covers SR-PARAM-001..010:

  * happy path PUT (with signature), GET, list
  * negative paths: bad signature, unknown param, non-tunable, range, type
  * audit-first invariant — every PUT writes audit row BEFORE state mutation
  * two-person rule (FLIGHT_MODE) for DAL-A params
  * rollback ring buffer
  * SSE stream surface

Test note: we share the same Ed25519 key between the audit module and the
operator-signing layer. Real deployments use one key per actor — but the
behaviour we want to verify (canonical bytes ↔ signature ↔ audit row) is
identical, and one-key tests isolate the contract from key-management
plumbing.
"""
from __future__ import annotations

import base64
import os

# Pin audit signing key BEFORE any server module imports (the module
# caches the key at first import).
os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)

from fastapi.testclient import TestClient  # noqa: E402
from starlette.routing import Match  # noqa: E402

import jihad_py  # noqa: E402
from m13_py.server import audit, auth  # noqa: E402
from m13_py.server import parameters as params_router  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402

# ---------------------------------------------------------------------------
# Fixtures + helpers
# ---------------------------------------------------------------------------

def _client() -> TestClient:
    app = create_app()
    return TestClient(app)


def _login(client: TestClient, user: str = "operator", pwd: str = "operator") -> str:
    r = client.post("/api/auth/login", json={"username": user, "password": pwd})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str, **extra: str) -> dict:
    h = {"Authorization": f"Bearer {token}"}
    h.update(extra)
    return h


def _sign_for(param_id: str, value: object, version: int, ts_ns: int,
               author: str) -> str:
    """Build the canonical bytes for a candidate record and sign them
    with the audit-module's loaded Ed25519 key. Returns base64."""
    rec = jihad_py.parameters.ParamRecord()
    rec.id = param_id
    if isinstance(value, bool):  # bool subtype of int — check first
        rec.value = jihad_py.parameters.ParamValue.make_bool(value)
    elif isinstance(value, int):
        rec.value = jihad_py.parameters.ParamValue.make_int(value)
    elif isinstance(value, float):
        rec.value = jihad_py.parameters.ParamValue.make_scalar(value)
    elif isinstance(value, str):
        rec.value = jihad_py.parameters.ParamValue.make_string(value)
    else:
        raise ValueError(f"unsupported test value type {type(value).__name__}")
    rec.version = version
    rec.timestamp_ns = ts_ns
    rec.author = author
    canonical = params_router._canonical_bytes_python(rec)
    sig = audit.sign_bytes(canonical)
    assert sig is not None, "audit signing key not configured for tests"
    return sig


def setup_function(_fn) -> None:  # noqa: ANN001 — pytest hook
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    os.environ.pop("JIHAD_USERS", None)
    auth._USERS, auth._ROLES = auth._seed_users()
    params_router._reset_for_tests()
    # Ensure FLIGHT_MODE is off for the bulk of tests; the two-person test
    # flips it on locally.
    os.environ.pop("JIHAD_PARAMETERS_FLIGHT_MODE", None)
    # Reload module-level FLIGHT_MODE flag.
    params_router.FLIGHT_MODE = False


# ---------------------------------------------------------------------------
# 1. Read-only surface
# ---------------------------------------------------------------------------

def test_info_endpoint_works_without_auth() -> None:
    client = _client()
    r = client.get("/api/parameters/info")
    assert r.status_code == 200
    body = r.json()
    assert body["record_count"] == 15
    assert body["store_version"] >= 0
    assert body["flight_mode"] is False


def test_list_returns_only_tuning_category() -> None:
    client = _client()
    r = client.get("/api/parameters/")
    assert r.status_code == 200
    rows = r.json()
    assert len(rows) >= 8
    ids = {row["id"] for row in rows}
    # Tuning entries we know are in MDB.yaml.
    assert "pn_gain_n" in ids
    assert "pid_outer_kp" in ids
    assert {
        "scheduler.nav_rate_hz",
        "scheduler.control_rate_hz",
        "scheduler.guidance_rate_hz",
        "scheduler.telemetry_rate_hz",
        "scheduler.health_rate_hz",
    }.issubset(ids)
    # Non-tuning MDB ids stay out.
    assert "mass_dry_kg" not in ids
    assert "flight_phase" not in ids


def test_get_one_parameter_includes_metadata() -> None:
    client = _client()
    r = client.get("/api/parameters/pn_gain_n")
    assert r.status_code == 200
    body = r.json()
    assert body["id"] == "pn_gain_n"
    assert body["dal"] == "B"
    # J-D5.PN-GAIN.1 (2026-06-05) — lower bound tightened from 1.0 to 2.1
    # (Zarchan Ch.6: PN closed-loop convergence requires N > 2 strictly;
    # the MDB range is inclusive by schema so 2.1 encodes the strict
    # inequality one slider step above the forbidden boundary).
    assert body["range"] == [2.1, 10.0]
    assert body["unit"] == "dimensionless"
    assert body["reload"] == "hot"
    # Default MDB seed is 4.0 — but if MDB.yaml ever changes we just check shape.
    assert isinstance(body["value"], (int, float))


def test_scheduler_rows_expose_typed_mdb_contract_and_defaults() -> None:
    client = _client()
    rows = {
        row["id"]: row
        for row in client.get("/api/parameters/").json()
        if row["id"].startswith("scheduler.")
    }
    expected = {
        "scheduler.nav_rate_hz": (1000, [1000.0, 1000.0]),
        "scheduler.control_rate_hz": (250, [250.0, 250.0]),
        "scheduler.guidance_rate_hz": (100, [10.0, 200.0]),
        "scheduler.telemetry_rate_hz": (50, [1.0, 200.0]),
        "scheduler.health_rate_hz": (10, [1.0, 100.0]),
    }
    assert set(rows) == set(expected)
    for parameter_id, (default, bounds) in expected.items():
        row = rows[parameter_id]
        assert row["kind"] == "int"
        assert row["value"] == default
        assert row["range"] == bounds
        assert row["unit"] == "Hz"
        assert row["reload"] == "warm"


def test_get_unknown_parameter_returns_404() -> None:
    client = _client()
    r = client.get("/api/parameters/does_not_exist")
    assert r.status_code == 404


def test_stream_endpoint_route_is_not_captured_as_param_id() -> None:
    app = create_app()
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/parameters/_stream",
        "root_path": "",
        "headers": [],
        "query_string": b"",
        "scheme": "http",
        "server": ("testserver", 80),
        "client": ("testclient", 50000),
        "path_params": {},
    }
    for route in app.router.routes:
        match, _child_scope = route.matches(scope)  # type: ignore[attr-defined]
        if match == Match.FULL:
            assert route.endpoint.__name__ == "stream"  # type: ignore[attr-defined]
            return
    raise AssertionError("GET /api/parameters/_stream matched no route")


# ---------------------------------------------------------------------------
# 2. Happy-path PUT
# ---------------------------------------------------------------------------

def test_put_happy_path_updates_value_and_writes_audit() -> None:
    client = _client()
    tok = _login(client)
    sig = _sign_for("pn_gain_n", 4.0, version=1, ts_ns=0, author="operator")
    # We don't know the exact ts_ns the server will pick. Instead, we sign
    # version=1 + ts_ns=0 and skip ts in the signature canonicalization.
    # That doesn't match the server's check though — so re-sign properly:

    # Helper signs with ts_ns=0; the server uses time.time_ns(). For test
    # determinism, monkey-patch time.time_ns inside the parameters module.
    import time as _time
    fixed = 1_700_000_000_000_000_000
    real_time_ns = _time.time_ns
    _time.time_ns = lambda: fixed  # type: ignore[assignment]
    try:
        sig = _sign_for("pn_gain_n", 4.0, version=1, ts_ns=fixed, author="operator")
        r = client.put(
            "/api/parameters/pn_gain_n",
            json={"value": 4.0, "reason": "test bump"},
            headers=_h(tok, **{"X-Signature": sig}),
        )
    finally:
        _time.time_ns = real_time_ns
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["record"]["value"] == 4.0
    assert body["record"]["author"] == "operator"
    assert body["audit_id"].startswith("audit-")

    # Audit ledger: one EDIT row exists for this PUT.
    audit_rows = client.get("/api/audit", headers=_h(tok)).json()
    edits = [a for a in audit_rows if a["action"] == "edit"]
    assert any("param=pn_gain_n" in a["summary"] for a in edits)


def test_put_persists_in_subsequent_get() -> None:
    client = _client()
    tok = _login(client)

    import time as _time
    fixed = 1_700_000_000_000_000_000
    real_time_ns = _time.time_ns
    _time.time_ns = lambda: fixed  # type: ignore[assignment]
    try:
        sig = _sign_for("pn_gain_n", 5.5, version=1, ts_ns=fixed, author="operator")
        client.put(
            "/api/parameters/pn_gain_n",
            json={"value": 5.5},
            headers=_h(tok, **{"X-Signature": sig}),
        )
    finally:
        _time.time_ns = real_time_ns

    r = client.get("/api/parameters/pn_gain_n")
    assert r.status_code == 200
    assert r.json()["value"] == 5.5
    assert r.json()["version"] >= 1


def test_scheduler_put_persists_integer_value_in_subsequent_get() -> None:
    client = _client()
    tok = _login(client)

    import time as _time
    fixed = 1_700_000_000_000_000_000
    real_time_ns = _time.time_ns
    _time.time_ns = lambda: fixed  # type: ignore[assignment]
    try:
        sig = _sign_for(
            "scheduler.guidance_rate_hz",
            150,
            version=1,
            ts_ns=fixed,
            author="operator",
        )
        response = client.put(
            "/api/parameters/scheduler.guidance_rate_hz",
            json={"value": 150, "reason": "scheduler contract test"},
            headers=_h(tok, **{"X-Signature": sig}),
        )
    finally:
        _time.time_ns = real_time_ns

    assert response.status_code == 200, response.text
    body = client.get(
        "/api/parameters/scheduler.guidance_rate_hz"
    ).json()
    assert body["kind"] == "int"
    assert body["value"] == 150
    assert body["version"] == 1


# ---------------------------------------------------------------------------
# 3. Negative paths
# ---------------------------------------------------------------------------

def test_put_without_token_returns_401() -> None:
    client = _client()
    r = client.put(
        "/api/parameters/pn_gain_n",
        json={"value": 4.0},
        headers={"X-Signature": base64.b64encode(b"\x00" * 64).decode()},
    )
    assert r.status_code == 401


def test_put_without_signature_header_returns_422() -> None:
    client = _client()
    tok = _login(client)
    r = client.put(
        "/api/parameters/pn_gain_n",
        json={"value": 4.0},
        headers=_h(tok),
    )
    # FastAPI raises 422 for missing required headers.
    assert r.status_code == 422


def test_put_with_bad_signature_returns_401_and_writes_reject_audit() -> None:
    client = _client()
    tok = _login(client)
    bad_sig = base64.b64encode(b"\x00" * 64).decode()
    r = client.put(
        "/api/parameters/pn_gain_n",
        json={"value": 4.0},
        headers=_h(tok, **{"X-Signature": bad_sig}),
    )
    assert r.status_code == 401
    audit_rows = client.get("/api/audit", headers=_h(tok)).json()
    rejects = [a for a in audit_rows if a["action"] == "reject"]
    assert any("bad_signature" in a["summary"] for a in rejects)


def test_put_unknown_param_returns_404_and_audits() -> None:
    client = _client()
    tok = _login(client)
    sig = base64.b64encode(b"\x11" * 64).decode()
    r = client.put(
        "/api/parameters/not_a_param",
        json={"value": 1.0},
        headers=_h(tok, **{"X-Signature": sig}),
    )
    assert r.status_code == 404
    rejects = [a for a in client.get("/api/audit", headers=_h(tok)).json()
               if a["action"] == "reject"]
    assert any("not_tunable" in a["summary"] for a in rejects)


def test_put_non_tunable_returns_404_and_audits() -> None:
    """mass_dry_kg is in MDB but category=vehicle, NOT tunable."""
    client = _client()
    tok = _login(client)
    sig = base64.b64encode(b"\x11" * 64).decode()
    r = client.put(
        "/api/parameters/mass_dry_kg",
        json={"value": 50.0},
        headers=_h(tok, **{"X-Signature": sig}),
    )
    assert r.status_code == 404
    rejects = [a for a in client.get("/api/audit", headers=_h(tok)).json()
               if a["action"] == "reject"]
    assert any("not_tunable" in a["summary"] for a in rejects)


def test_put_out_of_range_value_rejected() -> None:
    client = _client()
    tok = _login(client)
    # pn_gain_n range = [1.0, 10.0]; sending -5 must be 400.
    import time as _time
    fixed = 1_700_000_000_000_000_000
    real_time_ns = _time.time_ns
    _time.time_ns = lambda: fixed  # type: ignore[assignment]
    try:
        sig = _sign_for("pn_gain_n", -5.0, version=1, ts_ns=fixed, author="operator")
        r = client.put(
            "/api/parameters/pn_gain_n",
            json={"value": -5.0},
            headers=_h(tok, **{"X-Signature": sig}),
        )
    finally:
        _time.time_ns = real_time_ns
    assert r.status_code == 400
    rejects = [a for a in client.get("/api/audit", headers=_h(tok)).json()
               if a["action"] == "reject"]
    assert any("mdb_validation" in a["summary"] for a in rejects)


def test_put_wrong_type_value_rejected() -> None:
    """pn_gain_n is a double; sending a string is a 400."""
    client = _client()
    tok = _login(client)
    sig = base64.b64encode(b"\x11" * 64).decode()
    r = client.put(
        "/api/parameters/pn_gain_n",
        json={"value": "four"},
        headers=_h(tok, **{"X-Signature": sig}),
    )
    assert r.status_code == 400


def test_scheduler_fractional_and_out_of_range_values_are_rejected() -> None:
    client = _client()
    tok = _login(client)
    bad_sig = base64.b64encode(b"\x11" * 64).decode()
    for value in (150.5, 201):
        response = client.put(
            "/api/parameters/scheduler.guidance_rate_hz",
            json={"value": value},
            headers=_h(tok, **{"X-Signature": bad_sig}),
        )
        assert response.status_code == 400


# ---------------------------------------------------------------------------
# 4. Audit-first invariant (SR-PARAM-002 / DAL A)
# ---------------------------------------------------------------------------

def test_audit_row_appears_even_if_apply_fails_due_to_stale_version() -> None:
    """Force a CAS conflict and verify the audit ledger captures the attempt."""
    client = _client()
    tok = _login(client)

    import time as _time
    fixed = 1_700_000_000_000_000_000
    real_time_ns = _time.time_ns
    _time.time_ns = lambda: fixed  # type: ignore[assignment]
    try:
        sig = _sign_for("pn_gain_n", 4.0, version=1, ts_ns=fixed, author="operator")
        # First apply succeeds.
        client.put(
            "/api/parameters/pn_gain_n",
            json={"value": 4.0},
            headers=_h(tok, **{"X-Signature": sig}),
        )
        # Second apply with bogus expected_version triggers StaleVersion.
        sig2 = _sign_for("pn_gain_n", 4.5, version=2, ts_ns=fixed, author="operator")
        r = client.put(
            "/api/parameters/pn_gain_n",
            json={"value": 4.5, "expected_version": 999},
            headers=_h(tok, **{"X-Signature": sig2}),
        )
    finally:
        _time.time_ns = real_time_ns
    assert r.status_code == 409

    # Both an EDIT row (from the audit-first append) AND a REJECT row (from
    # the apply-failed follow-up) must be present.
    rows = client.get("/api/audit", headers=_h(tok)).json()
    edits = [a for a in rows if a["action"] == "edit"]
    rejects = [a for a in rows if a["action"] == "reject"]
    assert len(edits) == 2  # both PUT attempts wrote an EDIT first
    assert any("apply_failed" in a["summary"] for a in rejects)


# ---------------------------------------------------------------------------
# 5. Two-person rule (SR-PARAM-003)
# ---------------------------------------------------------------------------

def test_two_person_rule_required_in_flight_mode_for_dal_a_param(monkeypatch) -> None:
    """All R3.14 tuning params are DAL B today, so we synthesize a DAL-A
    parameter at the metadata layer to exercise the path."""
    from m13_py.server import parameters as pmod
    from m13_py.mdb import PARAMETERS, ParameterMeta

    # Patch module-level FLIGHT_MODE so the request goes through the gate.
    monkeypatch.setattr(pmod, "FLIGHT_MODE", True)

    # Inject a DAL-A clone of pn_gain_n into the MDB dict for the duration
    # of this test. The server reads PARAMETERS at request time.
    fake = ParameterMeta(
        name="pn_gain_n",
        type="double",
        unit="dimensionless",
        range=(1.0, 10.0),
        dal="A",  # ← key change
        category="tuning",
        rate_hz=0.0,
        srs_refs=("SR-PARAM-001",),
        description_en="DAL-A test clone",
        description_ar="نُسخَة DAL-A لِلاختِبار",
    )
    monkeypatch.setitem(PARAMETERS, "pn_gain_n", fake)

    client = _client()
    tok = _login(client)
    import time as _time
    fixed = 1_700_000_000_000_000_000
    real_time_ns = _time.time_ns
    _time.time_ns = lambda: fixed  # type: ignore[assignment]
    try:
        sig = _sign_for("pn_gain_n", 4.0, version=1, ts_ns=fixed, author="operator")
        # Without approver headers → 403.
        r = client.put(
            "/api/parameters/pn_gain_n",
            json={"value": 4.0},
            headers=_h(tok, **{"X-Signature": sig}),
        )
    finally:
        _time.time_ns = real_time_ns
    assert r.status_code == 403


# ---------------------------------------------------------------------------
# 6. Rollback (SR-PARAM-008)
# ---------------------------------------------------------------------------

def test_rollback_restores_previous_value() -> None:
    client = _client()
    tok = _login(client)

    import time as _time
    real_time_ns = _time.time_ns
    fixed = 1_700_000_000_000_000_000
    _time.time_ns = lambda: fixed  # type: ignore[assignment]

    try:
        # Read default, then write twice.
        v0 = client.get("/api/parameters/pn_gain_n").json()["value"]
        sig1 = _sign_for("pn_gain_n", 4.0, version=1, ts_ns=fixed, author="operator")
        r1 = client.put(
            "/api/parameters/pn_gain_n",
            json={"value": 4.0},
            headers=_h(tok, **{"X-Signature": sig1}),
        )
        assert r1.status_code == 200
        version_after_first = r1.json()["store_version"]

        sig2 = _sign_for("pn_gain_n", 6.0, version=2, ts_ns=fixed, author="operator")
        r2 = client.put(
            "/api/parameters/pn_gain_n",
            json={"value": 6.0},
            headers=_h(tok, **{"X-Signature": sig2}),
        )
        assert r2.status_code == 200

        # Rollback to the version after first write — second write should be undone.
        rb = client.post(
            f"/api/parameters/_rollback/{version_after_first}",
            json={"reason": "test"},
            headers=_h(tok),
        )
        assert rb.status_code == 200, rb.text
        v_now = client.get("/api/parameters/pn_gain_n").json()["value"]
        assert v_now == 4.0, f"expected rollback to 4.0 but got {v_now}"
    finally:
        _time.time_ns = real_time_ns


def test_history_endpoint_lists_recent_entries() -> None:
    client = _client()
    tok = _login(client)
    import time as _time
    fixed = 1_700_000_000_000_000_000
    real_time_ns = _time.time_ns
    _time.time_ns = lambda: fixed  # type: ignore[assignment]
    try:
        # Each successful PUT bumps the record's version by 1 (starting
        # at 0). The signed version must match the *post-apply* version,
        # i.e. the n-th call signs version=n.
        for n, v in enumerate((3.0, 4.0, 5.0), start=1):
            sig = _sign_for("pn_gain_n", v, version=n, ts_ns=fixed,
                            author="operator")
            r = client.put(
                "/api/parameters/pn_gain_n",
                json={"value": v},
                headers=_h(tok, **{"X-Signature": sig}),
            )
            assert r.status_code == 200, r.text
    finally:
        _time.time_ns = real_time_ns
    r = client.get("/api/parameters/_history/list", headers=_h(tok))
    assert r.status_code == 200
    rows = r.json()
    assert len(rows) >= 3
    # Newest first; first entry is the v=5.0 write.
    assert rows[0]["new_value"] == 5.0


# ---------------------------------------------------------------------------
# 7. Reset hook is exposed
# ---------------------------------------------------------------------------

def test_module_level_state_resets_between_runs() -> None:
    client = _client()
    tok = _login(client)
    import time as _time
    fixed = 1_700_000_000_000_000_000
    real_time_ns = _time.time_ns
    _time.time_ns = lambda: fixed  # type: ignore[assignment]
    try:
        sig = _sign_for("pn_gain_n", 7.0, version=1, ts_ns=fixed, author="operator")
        client.put(
            "/api/parameters/pn_gain_n",
            json={"value": 7.0},
            headers=_h(tok, **{"X-Signature": sig}),
        )
    finally:
        _time.time_ns = real_time_ns
    assert client.get("/api/parameters/pn_gain_n").json()["value"] == 7.0
    params_router._reset_for_tests()
    # After reset, value is back to MDB default mid-range.
    body = client.get("/api/parameters/pn_gain_n").json()
    assert body["value"] != 7.0
    assert body["version"] == 0


# ---------------------------------------------------------------------------
# 8. Listing pagination + parameter count
# ---------------------------------------------------------------------------

def test_param_count_matches_mdb_tuning_category() -> None:
    from m13_py.mdb import PARAMETERS
    expected = {n for n, p in PARAMETERS.items() if p.category == "tuning"}
    client = _client()
    rows = client.get("/api/parameters/").json()
    actual = {r["id"] for r in rows}
    assert actual == expected, f"missing: {expected - actual}, extra: {actual - expected}"
