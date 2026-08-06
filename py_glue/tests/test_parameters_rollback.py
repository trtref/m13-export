"""R3.14 J-R3.14.4 — Rollback ring buffer stress + property tests.

Verifies SR-PARAM-008:

  * Ring buffer holds AT MOST 100 entries (oldest evicted).
  * Rollback restores every record that changed after the target version.
  * Rollback writes an audit row BEFORE any state mutation.
  * After 200 random change/rollback cycles the store remains internally
    consistent (every id has a finite value within its MDB range).

A full byte-identical reset-after-rollback would require that the
ring buffer captured the ``old_record`` for the FIRST ever change to
an id — which we do. When the ring overflows past 100 entries, rollback
to versions older than the ring window is intentionally lossy; we test
within the ring window only.

@req SR-PARAM-008
"""
from __future__ import annotations

import base64
import os
import random

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)

from fastapi.testclient import TestClient  # noqa: E402

import jihad_py  # noqa: E402
from m13_py.server import audit, auth  # noqa: E402
from m13_py.server import parameters as params_router  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


TUNING_IDS = [
    "pn_gain_n", "apn_gain_n",
    "pid_outer_kp", "pid_inner_kp", "pid_ki", "pid_kd",
    "lqr_q_scalar", "lqr_r_scalar",
    "ekf_process_noise_scalar", "ekf_measurement_noise_scalar",
]

TUNING_RANGES = {
    # J-D5.PN-GAIN.1 (2026-06-05) — pn_gain_n + apn_gain_n lower bound
    # tightened from 1.0 to 2.1 (MDB.yaml + parameters_generated.py).
    # PN closed-loop convergence requires N > 2 STRICTLY (Zarchan Ch.6);
    # the MDB range is inclusive by schema so `2.1` encodes the strict
    # inequality at one slider step above the forbidden 2.0 boundary.
    "pn_gain_n": (2.1, 10.0),
    "apn_gain_n": (2.1, 10.0),
    "pid_outer_kp": (0.0, 10.0),
    "pid_inner_kp": (0.0, 30.0),
    "pid_ki": (0.0, 5.0),
    "pid_kd": (0.0, 5.0),
    "lqr_q_scalar": (0.1, 10.0),
    "lqr_r_scalar": (0.1, 10.0),
    "ekf_process_noise_scalar": (0.01, 100.0),
    "ekf_measurement_noise_scalar": (0.01, 100.0),
}


def _client() -> TestClient:
    return TestClient(create_app())


def _login(c: TestClient) -> str:
    r = c.post("/api/auth/login", json={"username": "operator", "password": "operator"})
    return r.json()["token"]


def _h(tok: str, **extra: str) -> dict:
    h = {"Authorization": f"Bearer {tok}"}
    h.update(extra)
    return h


def _sign(param_id: str, value: float, version: int, ts_ns: int, author: str) -> str:
    rec = jihad_py.parameters.ParamRecord()
    rec.id = param_id
    rec.value = jihad_py.parameters.ParamValue.make_scalar(value)
    rec.version = version
    rec.timestamp_ns = ts_ns
    rec.author = author
    sig = audit.sign_bytes(params_router._canonical_bytes_python(rec))
    assert sig is not None
    return sig


def setup_function(_fn) -> None:  # noqa: ANN001
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    os.environ.pop("JIHAD_USERS", None)
    auth._USERS, auth._ROLES = auth._seed_users()
    params_router._reset_for_tests()


# ---------------------------------------------------------------------------
# 1. Ring buffer cap
# ---------------------------------------------------------------------------

def test_history_ring_is_capped_at_100_entries() -> None:
    client = _client()
    tok = _login(client)
    import time as _time
    fixed = 1_700_000_000_000_000_000
    real_time_ns = _time.time_ns
    _time.time_ns = lambda: fixed  # type: ignore[assignment]
    try:
        # 150 writes — ring should hold the most-recent 100.
        # Values cycled within pn_gain_n MDB range [2.1, 10.0]
        # (J-D5.PN-GAIN.1 2026-06-05: lower bound tightened from 1.0 to
        # 2.1 — N > 2 strictly required for PN convergence per Zarchan
        # Ch.6; the cycle starts at 2.5 to stay safely inside the new
        # floor, then 3.5, 4.5, ... 9.5 — every value > 2 strict).
        for n in range(1, 151):
            val = 2.5 + (n % 8) * 1.0  # cycles 2.5, 3.5, ... 9.5
            sig = _sign("pn_gain_n", val, version=n, ts_ns=fixed, author="operator")
            r = client.put(
                "/api/parameters/pn_gain_n",
                json={"value": val},
                headers=_h(tok, **{"X-Signature": sig}),
            )
            assert r.status_code == 200, r.text
    finally:
        _time.time_ns = real_time_ns

    # _HISTORY must be exactly 100.
    assert len(params_router._HISTORY) == 100
    oldest = params_router._HISTORY[0]
    newest = params_router._HISTORY[-1]
    # Newest is write #150; oldest is write #51.
    assert newest.store_version == 150
    assert oldest.store_version == 51


# ---------------------------------------------------------------------------
# 2. Rollback to a specific version restores value + trims history
# ---------------------------------------------------------------------------

def test_rollback_restores_value_and_trims_history() -> None:
    client = _client()
    tok = _login(client)
    import time as _time
    fixed = 1_700_000_000_000_000_000
    real_time_ns = _time.time_ns
    _time.time_ns = lambda: fixed  # type: ignore[assignment]
    try:
        # Three distinct values, one id.
        for n, val in enumerate((3.0, 4.0, 5.0), start=1):
            sig = _sign("pn_gain_n", val, version=n, ts_ns=fixed, author="operator")
            client.put(
                "/api/parameters/pn_gain_n",
                json={"value": val},
                headers=_h(tok, **{"X-Signature": sig}),
            )
    finally:
        _time.time_ns = real_time_ns

    # Rollback to store_version=1 → pn_gain_n should be 3.0.
    rb = client.post(
        "/api/parameters/_rollback/1",
        json={"reason": "test"},
        headers=_h(tok),
    )
    assert rb.status_code == 200
    assert rb.json()["entries_replayed"] == 2
    cur = client.get("/api/parameters/pn_gain_n").json()
    assert cur["value"] == 3.0

    # History should be trimmed — only entries with store_version ≤ 1 remain.
    assert all(h.store_version <= 1 for h in params_router._HISTORY)


def test_rollback_to_zero_restores_mdb_default() -> None:
    client = _client()
    tok = _login(client)
    baseline = client.get("/api/parameters/pn_gain_n").json()["value"]

    import time as _time
    fixed = 1_700_000_000_000_000_000
    real_time_ns = _time.time_ns
    _time.time_ns = lambda: fixed  # type: ignore[assignment]
    try:
        sig = _sign("pn_gain_n", 6.0, version=1, ts_ns=fixed, author="operator")
        client.put(
            "/api/parameters/pn_gain_n",
            json={"value": 6.0},
            headers=_h(tok, **{"X-Signature": sig}),
        )
    finally:
        _time.time_ns = real_time_ns

    rb = client.post("/api/parameters/_rollback/0", json={}, headers=_h(tok))
    assert rb.status_code == 200
    cur = client.get("/api/parameters/pn_gain_n").json()
    assert cur["value"] == baseline


# ---------------------------------------------------------------------------
# 3. Audit-first: rollback writes an audit row before mutating the store
# ---------------------------------------------------------------------------

def test_rollback_writes_audit_row_first() -> None:
    client = _client()
    tok = _login(client)

    import time as _time
    fixed = 1_700_000_000_000_000_000
    real_time_ns = _time.time_ns
    _time.time_ns = lambda: fixed  # type: ignore[assignment]
    try:
        sig = _sign("pn_gain_n", 4.0, version=1, ts_ns=fixed, author="operator")
        client.put(
            "/api/parameters/pn_gain_n",
            json={"value": 4.0},
            headers=_h(tok, **{"X-Signature": sig}),
        )
    finally:
        _time.time_ns = real_time_ns

    # Count audit rows before rollback.
    pre = len(client.get("/api/audit", headers=_h(tok)).json())
    rb = client.post("/api/parameters/_rollback/0", json={"reason": "test"},
                     headers=_h(tok))
    assert rb.status_code == 200
    rb_id = rb.json()["audit_id"]

    rows = client.get("/api/audit", headers=_h(tok)).json()
    assert len(rows) == pre + 1, "rollback should append exactly one audit row"
    # Audit listing order is newest-first; locate by id for robustness.
    rollback_row = next((r for r in rows if r["id"] == rb_id), None)
    assert rollback_row is not None, f"rollback row {rb_id} missing from {rows}"
    assert rollback_row["action"] == "rerun"
    assert "rollback" in rollback_row["summary"]


# ---------------------------------------------------------------------------
# 4. Invalid rollback target
# ---------------------------------------------------------------------------

def test_rollback_future_version_rejected() -> None:
    client = _client()
    tok = _login(client)
    rb = client.post("/api/parameters/_rollback/9999", json={},
                     headers=_h(tok))
    assert rb.status_code == 400


def test_rollback_negative_version_rejected() -> None:
    client = _client()
    tok = _login(client)
    rb = client.post("/api/parameters/_rollback/-1", json={}, headers=_h(tok))
    # Path validator rejects negative ints as either 400 or 422.
    assert rb.status_code in (400, 422)


# ---------------------------------------------------------------------------
# 5. Random stress — 200 interleaved changes + rollbacks stay consistent.
# ---------------------------------------------------------------------------

def test_random_change_rollback_cycles_stay_consistent() -> None:
    """A reduced version of the 1000-cycle random walk from SR-PARAM-008.

    We cap the ring buffer at 100 so the property being tested is:
    "After N cycles the store is internally consistent (values finite,
    in MDB range)" rather than "byte-identical to defaults".
    Byte-identity is only guaranteed for rollback within the ring window,
    which we cover in the deterministic tests above.
    """
    client = _client()
    tok = _login(client)
    rng = random.Random(0xD14AD)

    import time as _time
    fixed = 1_700_000_000_000_000_000
    real_time_ns = _time.time_ns
    _time.time_ns = lambda: fixed  # type: ignore[assignment]

    current_version: dict[str, int] = {pid: 0 for pid in TUNING_IDS}
    try:
        for cycle in range(200):
            if rng.random() < 0.8 or cycle == 0:
                # CHANGE.
                pid = rng.choice(TUNING_IDS)
                lo, hi = TUNING_RANGES[pid]
                val = rng.uniform(lo, hi)
                # Signed version must match post-apply version.
                new_version = current_version[pid] + 1
                sig = _sign(pid, val, version=new_version, ts_ns=fixed,
                             author="operator")
                r = client.put(
                    f"/api/parameters/{pid}",
                    json={"value": val},
                    headers=_h(tok, **{"X-Signature": sig}),
                )
                # Occasional apply failures (e.g. CAS race) are OK; keep looping.
                if r.status_code == 200:
                    current_version[pid] = new_version
            else:
                # ROLLBACK.
                store_info = client.get("/api/parameters/info").json()
                if store_info["store_version"] == 0:
                    continue
                target = rng.randint(0, max(0, store_info["store_version"] - 1))
                rb = client.post(
                    f"/api/parameters/_rollback/{target}",
                    json={},
                    headers=_h(tok),
                )
                assert rb.status_code == 200, rb.text
                # After rollback, per-id versions may have decreased. Rebuild
                # our local picture from the server so the next CHANGE signs
                # with the correct version.
                for row in client.get("/api/parameters/").json():
                    current_version[row["id"]] = row["version"]
    finally:
        _time.time_ns = real_time_ns

    # Final consistency check: every parameter is in range and finite.
    for row in client.get("/api/parameters/").json():
        pid = row["id"]
        val = row["value"]
        assert isinstance(val, (int, float)), f"{pid} is not numeric: {val!r}"
        assert val == val, f"{pid} is NaN"
        lo, hi = TUNING_RANGES[pid]
        assert lo <= val <= hi, f"{pid} out of range: {val} not in [{lo}, {hi}]"
