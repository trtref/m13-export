"""J-R7.RULE73.1 — `RunResponse.run_snapshot` identity binding tests.

Rule #73 (Run-Result Identity Binding Discipline) — SG-9 closure: the
`POST /api/runs` endpoint MUST echo back enough identity for the wizard
to detect divergence between the snapshot the result was computed for
and the live draft state the operator is now viewing. Concretely:

  1. Every `RunResponse` carries a `run_snapshot` block with the
     server-computed SHA-256 hash of the canonical-JSON request body
     + echoed `vehicle_draft_version` (when the client supplied it)
     + a capture timestamp.
  2. Identical request bodies produce identical hashes (Rule #20
     determinism — the canonical-JSON serialisation is sort-stable).
  3. Different request bodies produce different hashes (sensitivity).
  4. The echoed `vehicle_draft_version` matches whatever the client
     sent.
  5. Pre-J-R7.RULE73.1 callers that omit `vehicle_draft_version`
     still get the hash; the version field is just `None`.

Complements: `test_vehicles_workflow_atomicity.py` (Rule #70),
`test_vehicles_mutation_concurrency.py` (Rule #71) — together they
form the read/write atomicity barrier:
  * #70 protects the SEAL action against stale state
  * #71 protects the MUTATION action against concurrent writers
  * #73 protects the RESULT DISPLAY against silent state-divergence
"""
from __future__ import annotations

import os

os.environ.setdefault(
    "JIHAD_AUTH_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)
# Rule #92 (Runtime Catalog Integrity) test escape hatch —
# `presets.build_simulator_with_aero_report` verifies the catalog folder
# exists + matches the sealed manifest before every run. The synthetic
# preset `single_stage_tactical` this file uses is a META-preset (not a
# 1:1 catalog folder), so the runtime check trips
# `CatalogTamperedError`. The bypass is the canonical opt-out for
# tests that don't exercise the catalog integrity surface — documented
# in `presets.py:4193-4195`.
os.environ.setdefault("JIHAD_CATALOG_RUNTIME_BYPASS", "1")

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


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _minimal_run(extra: dict | None = None) -> dict:
    body: dict = {"preset": "single_stage_tactical", "duration": 3.0}
    if extra:
        body.update(extra)
    return body


# ---------------------------------------------------------------------------
# Test 1 — every RunResponse carries the snapshot block (REQUIRED side of
# the contract — the server populates it even when the client opts out).
# ---------------------------------------------------------------------------
def test_run_response_always_carries_run_snapshot():
    c = _client()
    token = _login(c)
    r = c.post("/api/runs", json=_minimal_run(), headers=_h(token))
    assert r.status_code == 200, r.text
    body = r.json()
    snap = body.get("run_snapshot")
    assert snap is not None, "run_snapshot missing — Rule #73 contract broken"
    required_snapshot_keys = {
        "request_hash",
        "vehicle_draft_version",
        "mission_draft_version",
        "captured_at",
        # J-FIX-WIZARD-BACKEND-IDENTITY (2026-06-04) — Rule #80 echo.
        # Always present (server populates from req.vehicle_id or None);
        # the legacy path (no client-supplied vehicle_id) gets None.
        "vehicle_id",
        "preset_source",
        # J-G12.LAUNCHER-PROVENANCE (2026-06-05) — launcher choice echo.
        # Always present (server populates from req.launch_mode or
        # None); the legacy ground-launch path (no client-supplied
        # launch_mode) gets None.
        "launch_mode_at_run",
        # J-PIPELINE.E2E.13.3 — scheduler-rate provenance echo. Always
        # present; legacy callers that omit scheduler_rates get None.
        "scheduler_rates",
        # J-WIND.PROVENANCE.1 (2026-07-17) — steady wind is a physical
        # trajectory input, so it must be pinned with the run identity.
        "wind_ned",
        "operator_choices",
        "gnc_execution",
    }
    assert required_snapshot_keys.issubset(snap.keys())
    assert len(snap["request_hash"]) == 64  # SHA-256 hex
    assert int(snap["request_hash"], 16) >= 0  # valid hex
    # No client-supplied version → echoed as null (legacy compat).
    assert snap["vehicle_draft_version"] is None
    # No client-supplied vehicle_id → echoed as null (Rule #80 legacy compat).
    assert snap["vehicle_id"] is None
    assert snap["mission_draft_version"] is None
    # No client-supplied launch_mode → echoed as null (G12 legacy compat).
    assert snap["launch_mode_at_run"] is None
    # No client-supplied scheduler_rates → echoed as null (13.3 legacy compat).
    assert snap["scheduler_rates"] is None
    # No client-supplied steady wind → echoed as null (wind provenance legacy compat).
    assert snap["wind_ned"] is None
    # captured_at is an ISO-8601 timestamp ending in Z.
    assert snap["captured_at"].endswith("Z")
    # Reasonable timestamp shape (YYYY-MM-DDTHH:MM:SS...).
    assert "T" in snap["captured_at"]
    assert snap["gnc_execution"] == {
        "closed_loop": False,
        "mode": "open_loop",
        "derived_from_mission_type": False,
        "navigation_backend": None,
        "navigation_chain_stages": None,
        "guidance_source": "none",
        "guidance_laws": [],
            "control_backend": None,
            "allocation_backend": None,
            "actuator_realization": {
                "status": "not_applicable",
                "configured_channels": [],
                "plant_backed_channels": [],
                "unbacked_channels": [],
                "reason": "open-loop run has no allocator",
            },
        }
    assert snap["operator_choices"]["preset"] == "single_stage_tactical"
    assert snap["operator_choices"]["navigation_backend"] is None


def test_gnc_execution_identity_chain_a_b_a_round_trip():
    c = _client()
    token = _login(c)
    chain = {
        "navigation_backend": "chain",
        "navigation_params": {
            "chain": {
                "stages": [
                    {"backend": "ekf15", "phase": "boost", "enabled": True},
                    {"backend": "ukf15", "phase": "coast", "enabled": True},
                ]
            }
        },
        "duration": 0.02,
        "dt": 0.01,
    }
    b = {
        "navigation_backend": "ekf15",
        "duration": 0.02,
        "dt": 0.01,
    }

    snapshots = []
    for payload in (chain, b, chain):
        response = c.post(
            "/api/runs",
            json=_minimal_run(payload),
            headers=_h(token),
        )
        assert response.status_code == 200, response.text
        snapshots.append(response.json()["run_snapshot"])

    a1, middle, a2 = snapshots
    assert a1["gnc_execution"] == a2["gnc_execution"]
    assert a1["operator_choices"]["navigation_backend"] == "chain"
    assert a1["operator_choices"]["navigation_params"]["chain"]["stages"] == (
        chain["navigation_params"]["chain"]["stages"]
    )
    assert a1["gnc_execution"]["navigation_backend"] == "chain"
    assert a1["gnc_execution"]["navigation_chain_stages"] == (
        chain["navigation_params"]["chain"]["stages"]
    )
    assert middle["gnc_execution"]["navigation_backend"] == "ekf15"
    assert middle["gnc_execution"]["navigation_chain_stages"] is None


# ---------------------------------------------------------------------------
# Test 2 — determinism (Rule #20): same body → same hash.
# ---------------------------------------------------------------------------
def test_identical_request_bodies_produce_identical_hashes():
    c = _client()
    token = _login(c)
    body = _minimal_run({"vehicle_draft_version": 5})
    r1 = c.post("/api/runs", json=body, headers=_h(token))
    r2 = c.post("/api/runs", json=body, headers=_h(token))
    assert r1.status_code == 200
    assert r2.status_code == 200
    h1 = r1.json()["run_snapshot"]["request_hash"]
    h2 = r2.json()["run_snapshot"]["request_hash"]
    assert h1 == h2, "deterministic hash contract broken (Rule #20)"
    # captured_at differs (it's a wall-clock — Rule #20 audit exception)
    assert r1.json()["run_snapshot"]["captured_at"] != r2.json()["run_snapshot"]["captured_at"]


# ---------------------------------------------------------------------------
# Test 3 — sensitivity: different bodies → different hashes.
# ---------------------------------------------------------------------------
def test_different_request_bodies_produce_different_hashes():
    c = _client()
    token = _login(c)
    # The endpoint intentionally floors too-short durations to the effective
    # catalog-safe horizon before hashing the computed-run snapshot. Use two
    # values above that floor so this test measures sensitivity to a real
    # run-input change, not two raw requests normalised to the same run.
    r1 = c.post("/api/runs", json=_minimal_run({"duration": 30.0}), headers=_h(token))
    r2 = c.post("/api/runs", json=_minimal_run({"duration": 31.0}), headers=_h(token))
    assert r1.status_code == 200
    assert r2.status_code == 200
    h1 = r1.json()["run_snapshot"]["request_hash"]
    h2 = r2.json()["run_snapshot"]["request_hash"]
    assert h1 != h2, "hash sensitivity broken — different bodies must hash differently"


# ---------------------------------------------------------------------------
# Test 4 — the echoed vehicle_draft_version matches the request.
# ---------------------------------------------------------------------------
def test_vehicle_draft_version_is_echoed_back():
    c = _client()
    token = _login(c)
    r = c.post(
        "/api/runs",
        json=_minimal_run({"vehicle_draft_version": 7}),
        headers=_h(token),
    )
    assert r.status_code == 200
    snap = r.json()["run_snapshot"]
    assert snap["vehicle_draft_version"] == 7
    # Mission still None because client didn't supply it.
    assert snap["mission_draft_version"] is None


def test_mission_draft_version_is_echoed_back():
    c = _client()
    token = _login(c)
    r = c.post(
        "/api/runs",
        json=_minimal_run({"mission_draft_version": 12}),
        headers=_h(token),
    )
    assert r.status_code == 200
    snap = r.json()["run_snapshot"]
    assert snap["mission_draft_version"] == 12
    assert snap["vehicle_draft_version"] is None


def test_scheduler_rates_are_echoed_back_in_run_snapshot():
    """J-PIPELINE.E2E.13.3 — KPI provenance must include cadence.

    A non-default scheduler-rate block affects the sampled closed-loop
    pipeline (13.2), so the result display needs the exact five-rate
    block pinned in `run_snapshot` rather than relying on the live wizard
    controls the operator may edit after the run.
    """
    c = _client()
    token = _login(c)
    rates = {
        "nav_rate_hz": 1000,
        "guidance_rate_hz": 150,
        "control_rate_hz": 250,
        "telemetry_rate_hz": 50,
        "health_rate_hz": 10,
    }
    r = c.post(
        "/api/runs",
        json=_minimal_run(
            {
                "duration": 0.02,
                # 3000 Hz base tick divides all rates above and keeps the
                # test short while exercising a non-default guidance cadence.
                "dt": 1.0 / 3000.0,
                "scheduler_rates": rates,
            }
        ),
        headers=_h(token),
    )
    assert r.status_code == 200, r.text
    snap = r.json()["run_snapshot"]
    assert snap["scheduler_rates"] == rates


def test_steady_wind_is_echoed_back_in_run_snapshot():
    """J-WIND.PROVENANCE.1 — wind is a physical input, not hidden state.

    A steady `wind_ned` vector can substantially change miss and impact
    geometry. The result snapshot therefore pins the exact vector that reached
    the run endpoint, so reports and replay can explain the changed trajectory.
    """
    c = _client()
    token = _login(c)
    r = c.post(
        "/api/runs",
        json=_minimal_run({"wind_ned": [0.0, 10.0, 0.0]}),
        headers=_h(token),
    )
    assert r.status_code == 200, r.text
    snap = r.json()["run_snapshot"]
    assert snap["wind_ned"] == [0.0, 10.0, 0.0]


# ---------------------------------------------------------------------------
# Test 5 — backward compat: legacy callers (no version fields) work.
# ---------------------------------------------------------------------------
def test_legacy_caller_without_version_fields_still_works():
    """Pre-J-R7.RULE73.1 RunRequest didn't have version fields — the
    wizard simply omitted them. The server MUST keep accepting that
    shape (Rule #14 backward compat) and produce a snapshot with
    null version fields."""
    c = _client()
    token = _login(c)
    # No vehicle_draft_version, no mission_draft_version — pre-J-R7.RULE73.1
    # request shape.
    r = c.post("/api/runs", json=_minimal_run(), headers=_h(token))
    assert r.status_code == 200
    snap = r.json()["run_snapshot"]
    assert snap["vehicle_draft_version"] is None
    assert snap["mission_draft_version"] is None
    # Hash still present.
    assert len(snap["request_hash"]) == 64


# ---------------------------------------------------------------------------
# Test 6 — the SG-9 reproduction (end-to-end at the wire layer).
# ---------------------------------------------------------------------------
def test_sg9_scenario_two_runs_at_different_versions_have_different_snapshots():
    """SG-9 end-to-end at the API level:

      Run #1 carries vehicle_draft_version=3 (the snapshot Tab A is
      working from). The response's run_snapshot.vehicle_draft_version
      MUST equal 3.

      Run #2, immediately after a hypothetical operator edit, carries
      vehicle_draft_version=4. The response's snapshot MUST equal 4 +
      the request_hash MUST differ from Run #1 (since the body differs).

      The wizard reads these and compares to `useVehicleStore.serverVersion`
      to detect divergence between POSTed snapshot and live state.
    """
    c = _client()
    token = _login(c)
    r1 = c.post(
        "/api/runs",
        json=_minimal_run({"vehicle_draft_version": 3}),
        headers=_h(token),
    )
    r2 = c.post(
        "/api/runs",
        json=_minimal_run({"vehicle_draft_version": 4}),
        headers=_h(token),
    )
    assert r1.status_code == 200
    assert r2.status_code == 200
    s1 = r1.json()["run_snapshot"]
    s2 = r2.json()["run_snapshot"]
    # The wizard reads these to drive the banner.
    assert s1["vehicle_draft_version"] == 3
    assert s2["vehicle_draft_version"] == 4
    # And the hashes differ because the request bodies differ
    # (vehicle_draft_version is part of the canonical-JSON input).
    assert s1["request_hash"] != s2["request_hash"]


# ---------------------------------------------------------------------------
# Test 7 — Pydantic rejects vehicle_draft_version < 1 (structural).
# ---------------------------------------------------------------------------
def test_pydantic_rejects_zero_or_negative_version():
    c = _client()
    token = _login(c)
    for bad in (0, -1):
        r = c.post(
            "/api/runs",
            json=_minimal_run({"vehicle_draft_version": bad}),
            headers=_h(token),
        )
        assert r.status_code == 422, (bad, r.text)


# ===========================================================================
# G12 — Rule #80 expansion to the launcher choice
#
# Tests 8-11 verify the `launch_mode_at_run` echo. The contract mirrors
# `vehicle_id` (Rule #80): the server populates the snapshot field from
# `req.launch_mode` (or None for legacy callers), the wizard reads the
# echo + compares to live `mission.draft.launchMode` to detect post-Run
# launcher edits the operator might otherwise sign without noticing.
# ===========================================================================


def test_g12_launch_mode_echoes_back_full_payload():
    """G12 founding contract: the server MUST echo `launch_mode` back
    in `run_snapshot.launch_mode_at_run` so the frontend banner can
    render WHICH launcher the result represents + compare to the live
    `mission.draft.launchMode` to detect post-Run edits.

    The echo carries BOTH the archetype (`launcher_type`) AND the
    per-archetype config (`launcher_config`) + mode (`mode`) so the
    banner can flag drift on any of the three (e.g. operator tunes
    `tube_inner_diameter_m` post-Run without changing the archetype).
    """
    c = _client()
    token = _login(c)
    launch_mode = {
        "mode": "ground",
        "launcher_type": "silo",
        # Per `missions_launcher_inner_types.SiloLauncherConfig` (Rule #79
        # typed inner schema): `silo_depth_m` ∈ [5.0, 40.0] +
        # `silo_inner_diameter_m` ≥ 1.0. Using the canonical keys keeps
        # this test honest with the live wire contract.
        "launcher_config": {
            "silo_depth_m": 12.0,
            "silo_inner_diameter_m": 2.5,
        },
    }
    r = c.post(
        "/api/runs",
        json=_minimal_run({"launch_mode": launch_mode}),
        headers=_h(token),
    )
    assert r.status_code == 200, r.text
    snap = r.json()["run_snapshot"]
    echoed = snap["launch_mode_at_run"]
    assert echoed is not None, "G12: launch_mode_at_run MUST be populated"
    # Archetype + config + mode all round-tripped (Rule #14 wire fidelity).
    assert echoed["launcher_type"] == "silo"
    assert echoed["mode"] == "ground"
    assert echoed["launcher_config"] == {
        "silo_depth_m": 12.0,
        "silo_inner_diameter_m": 2.5,
    }


def test_g12_legacy_caller_without_launch_mode_gets_null_echo():
    """Backward compat (Rule #14): clients that omit `launch_mode`
    (pre-J-R7.21.x callers) still produce a valid snapshot — the
    `launch_mode_at_run` field is None, not missing."""
    c = _client()
    token = _login(c)
    # No launch_mode in the request — the pre-J-R7.21.x shape.
    r = c.post("/api/runs", json=_minimal_run(), headers=_h(token))
    assert r.status_code == 200, r.text
    snap = r.json()["run_snapshot"]
    # Field present, value None — same contract as `vehicle_id`.
    assert "launch_mode_at_run" in snap
    assert snap["launch_mode_at_run"] is None


def test_g12_launcher_type_change_changes_the_request_hash():
    """Sensitivity (Rule #20): a different `launcher_type` produces
    a different `request_hash`. This is the Rule #73 staleness
    detection's data-layer foundation — if the operator changes
    `launcher_type` and Re-runs, the new hash MUST differ so the
    wizard can prove the new run wasn't cached.
    """
    c = _client()
    token = _login(c)
    r1 = c.post(
        "/api/runs",
        json=_minimal_run({"launch_mode": {"mode": "ground", "launcher_type": "rail"}}),
        headers=_h(token),
    )
    r2 = c.post(
        "/api/runs",
        json=_minimal_run({"launch_mode": {"mode": "ground", "launcher_type": "silo"}}),
        headers=_h(token),
    )
    assert r1.status_code == 200
    assert r2.status_code == 200
    s1 = r1.json()["run_snapshot"]
    s2 = r2.json()["run_snapshot"]
    # Hashes differ — the launcher choice IS part of the request body.
    assert s1["request_hash"] != s2["request_hash"]
    # And the echo correctly identifies which launcher each run was for.
    assert s1["launch_mode_at_run"]["launcher_type"] == "rail"
    assert s2["launch_mode_at_run"]["launcher_type"] == "silo"


def test_g12_g12_catastrophic_scenario_reproduction():
    """G12 catastrophic SG-12 scenario at the wire level:

    1. Operator picks `silo` → Run #1. Snapshot: launcher_type='silo'.
    2. Operator switches to `free_body` in another tab + Re-runs → Run #2.
       Snapshot: launcher_type='free_body'.
    3. Operator views Page 4.5. The banner reads
       `run_snapshot.launch_mode_at_run.launcher_type` (which is
       `'free_body'`) — NOT what the operator REMEMBERS picking.

    Pre-G12 the snapshot didn't carry the launcher choice — the banner
    only showed the vehicle, leaving the operator to mentally track
    WHICH launcher each historic Run was for. Post-G12 the snapshot
    pins it, the banner displays it, and the operator-recollection
    failure mode is closed.
    """
    c = _client()
    token = _login(c)
    # Run #1 — silo (uses canonical SiloLauncherConfig keys — Rule #79).
    r1 = c.post(
        "/api/runs",
        json=_minimal_run({
            "launch_mode": {
                "mode": "ground",
                "launcher_type": "silo",
                "launcher_config": {"silo_depth_m": 12.0},
            },
        }),
        headers=_h(token),
    )
    # Run #2 — operator switched to free_body
    r2 = c.post(
        "/api/runs",
        json=_minimal_run({
            "launch_mode": {
                "mode": "ground",
                "launcher_type": "free_body",
            },
        }),
        headers=_h(token),
    )
    assert r1.status_code == 200, r1.text
    assert r2.status_code == 200, r2.text
    s1 = r1.json()["run_snapshot"]["launch_mode_at_run"]
    s2 = r2.json()["run_snapshot"]["launch_mode_at_run"]
    # Each snapshot pins exactly the launcher its run was computed for.
    assert s1["launcher_type"] == "silo"
    assert s2["launcher_type"] == "free_body"
    # And `launcher_config` is preserved on s1, absent on s2 (since the
    # second request didn't carry it).
    assert s1["launcher_config"] == {"silo_depth_m": 12.0}
    assert s2.get("launcher_config") is None
