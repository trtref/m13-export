"""Rule #84 — Endpoint Dispatch Consistency (founding instance D4, 2026-06-05).

Wire-level tests that lock the pre-flight vs runtime dispatch agreement on
``/api/gnc-config/validate``, ``/api/gnc-config/compile-to-sim``, and the
``/api/runs`` runner. The Pydantic ``NavigationBackend`` / ``ControlBackend``
Literals are *catalog* enums — they accept ids whose C++ class exists but
whose factory (``gnc_factories.build_navigation_backend`` /
``build_autopilot_backend``) raises ValueError → HTTP 422 at /api/runs.

Without the Rule #84 check, the catastrophic scenario plays out:

    1. Engineer hand-writes a draft with ``navigation.backend = 'chain'``
       via curl / a notebook (bypasses the wizard which already greys it).
    2. POST /api/gnc-config/validate → ``valid: true`` + ``isReady: true``.
    3. Operator reviews + signs the draft (Page 3.7 ApprovalGate).
    4. POST /api/runs → HTTP 422 "WIP: composer recorded server-side".
    5. Schedule slips, trust in /validate's verdict erodes.

These tests pin the fix:

  * Catalogued-but-non-runnable navigation ids (``chain``, ``factor-graph``,
    ``mht``) surface as a structured error on /validate with
    ``type='dispatch_drift.navigation_backend_not_runnable'`` and the same
    non-runnable reason ``/api/runs`` would emit (Rule #23 single source —
    ``NAV_NON_RUNNABLE_REASON``).
  * Catalogued-but-non-runnable control ids (``adaptive``) surface the same
    way (``type='dispatch_drift.control_backend_not_runnable'``).
  * Runnable ids (``ekf15``, ``pid-cascade``, ...) continue to validate
    cleanly — zero regression on the happy path.
  * Readiness flips to ``isReady=false`` + the affected section appears in
    ``gaps`` so the Page 3.7 release-gate (Rule #50) refuses the sign.
  * ``/compile-to-sim`` is the committed path → it raises HTTP 422 with the
    Rule #84 envelope (matches the policy for /api/runs but stops earlier).
  * The full D4 catastrophic scenario reproduction: a draft that pre-fix
    would pass /validate now fails it with the SAME diagnostic ``/api/runs``
    would emit, so the operator sees the error inside the wizard instead of
    at sign time.

@req Rule #84  Endpoint Dispatch Consistency
@req Rule #16  Runtime reachability — every catalogued option must either
               be runnable or carry a documented non-runnable reason.
@req Rule #23  Reusability — same SSOT gates both endpoints.
@req Rule #59  Test-the-tester compliance (≥ 5 cases: negative + positive
               + envelope + readiness + D4 catastrophic reproduction).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

from m13_py.server.app import create_app  # noqa: E402
from m13_py.server.gnc_config import default_gnc_config  # noqa: E402
from m13_py.server.gnc_factories import (  # noqa: E402
    NAV_NON_RUNNABLE_REASON,
    RUNNABLE_NAVIGATION_BACKENDS,
)


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


def _ui_payload() -> dict:
    """The exact JSON shape the UI persists to localStorage."""
    return default_gnc_config().model_dump(by_alias=True)


# ---------------------------------------------------------------------------
# 1. /validate — catalogued-but-non-runnable navigation ids surface as
#    structured errors with the same reason /api/runs would emit.
# ---------------------------------------------------------------------------


# NOTE (J-GNC-STRUCT.1, 2026-06-29): ``chain`` GRADUATED to runnable. F-CPP-4
# registered chain → EstimatorChainNavigation in the C++ native registry AND
# added it to RUNNABLE_NAVIGATION_BACKENDS, but the Python run-wire ``_chain``
# factory used a non-existent ``ChainStageConfig(backend_id=…)`` kwargs ctor →
# TypeError → HTTP 500 at /api/runs (a Rule #84 drift WORSE than D4). The factory
# now constructs stages via field assignment (the only API the pybind binding
# exposes), so ``chain`` genuinely builds an EstimatorChainNavigation and IS
# runnable. The D4 regression below therefore exercises the still-non-runnable
# ``factor-graph`` (offline batch smoother) + ``mht`` (target tracker) — the
# remaining NAV_NON_RUNNABLE_REASON keys. ``chain``'s runnability is pinned by
# test_chain_navigation_is_runnable below.
@pytest.mark.parametrize(
    "non_runnable_id",
    [pytest.param(b, id=b) for b in ("factor-graph", "mht")],
)
def test_validate_surfaces_non_runnable_navigation_backend(
    client: TestClient, non_runnable_id: str
) -> None:
    """The catalog-but-not-runnable navigation ids must surface as a
    Rule #84 dispatch-drift error on /validate. Pre-fix: ``valid=true``."""
    payload = _ui_payload()
    payload["navigation"]["backend"] = non_runnable_id
    # Drop the Q/R diagonals so the Pydantic dimension check doesn't
    # mask the Rule #84 dispatch error (they only apply to ekf15-class).
    payload["navigation"]["q"] = []
    payload["navigation"]["r"] = []
    payload["navigation"]["chain"] = None

    r = client.post("/api/gnc-config/validate", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()

    assert body["valid"] is False, (
        f"non-runnable backend '{non_runnable_id}' must flip valid=False "
        f"(Rule #84); got body={body}"
    )
    # The error envelope MUST point at navigation.backend with the
    # canonical dispatch_drift type — UI styles errors by ``type``.
    nav_errors = [
        e for e in body["errors"]
        if e["loc"] == ["navigation", "backend"]
    ]
    assert len(nav_errors) == 1, (
        f"expected one navigation.backend dispatch_drift error; "
        f"got {body['errors']}"
    )
    err = nav_errors[0]
    assert err["type"] == "dispatch_drift.navigation_backend_not_runnable"
    # The msg MUST mention the non-runnable reason verbatim (Rule #23 —
    # same SSOT the runner uses) so the operator sees the SAME diagnostic
    # in the wizard that /api/runs would have shown later.
    expected_reason = NAV_NON_RUNNABLE_REASON[non_runnable_id]
    assert expected_reason in err["msg"], (
        f"error msg must include the runner's non-runnable reason; "
        f"expected '{expected_reason}' in '{err['msg']}'"
    )
    # Readiness reflects the gap — Page 3.7 release-gate refuses signing.
    assert body["readiness"]["isReady"] is False
    assert "navigation" in body["readiness"]["gaps"]


# ---------------------------------------------------------------------------
# 2. /validate — catalogued-but-non-runnable control ids (``adaptive``).
# ---------------------------------------------------------------------------


def test_validate_surfaces_non_runnable_control_backend(client: TestClient) -> None:
    """``adaptive`` is in the catalog (the C++ L1AdaptiveController exists)
    but ``build_autopilot_backend`` raises ValueError because it's a SISO
    design-time tool. Rule #84 surfaces this on /validate so the wizard
    catches it BEFORE the operator hits Run."""
    payload = _ui_payload()
    payload["control"]["backend"] = "adaptive"

    r = client.post("/api/gnc-config/validate", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()

    assert body["valid"] is False
    ctrl_errors = [
        e for e in body["errors"]
        if e["loc"] == ["control", "backend"]
    ]
    assert len(ctrl_errors) == 1, f"got {body['errors']}"
    err = ctrl_errors[0]
    assert err["type"] == "dispatch_drift.control_backend_not_runnable"
    assert "L1AdaptiveController" in err["msg"]
    assert "MOCK_DEBT::adaptive-mimo-wrapper-pending" in err["msg"]
    # Readiness flips for control too.
    assert body["readiness"]["isReady"] is False
    assert "control" in body["readiness"]["gaps"]


def test_run_endpoint_rejects_adaptive_with_same_runtime_reason(
    client: TestClient,
) -> None:
    """A caller bypassing Stage 3 still receives the canonical hard 422."""
    from m13_py.server.gnc_factories import CONTROL_NON_RUNNABLE_REASON

    response = client.post(
        "/api/runs",
        json={
            "preset": "Qabthah1",
            # This dispatch test uses local launch-frame inputs and therefore
            # opts out of the authoritative ECEF default, whose geodetic-origin
            # validation would otherwise (correctly) fail first.
            "integration_frame": "flat_ned",
            "duration": 0.1,
            "dt": 0.01,
            "control_backend": "adaptive",
        },
    )
    assert response.status_code == 422, response.text
    assert CONTROL_NON_RUNNABLE_REASON["adaptive"] in response.text


def test_validate_rejects_pn_biased_dynamic_inversion_contract(
    client: TestClient,
) -> None:
    """Stage-3 preflight must agree with the committed RunRequest boundary."""
    payload = _ui_payload()
    payload["control"]["backend"] = "dynamic-inversion"
    payload["guidance"]["program"] = [
        {"lawId": "pn-biased", "guard": "manual"}
    ]
    payload["guidance"]["perPhase"] = None

    response = client.post("/api/gnc-config/validate", json=payload)
    assert response.status_code == 200, response.text
    body = response.json()
    issues = [
        issue
        for issue in body["errors"]
        if issue["type"]
        == "dispatch_drift.guidance_control_domain_incompatible"
    ]
    assert len(issues) == 1, body["errors"]
    assert "angular_acceleration_body" in issues[0]["msg"]
    assert body["valid"] is False
    assert "guidance" in body["readiness"]["gaps"]


def test_validate_accepts_igc_dynamic_inversion_contract(
    client: TestClient,
) -> None:
    payload = _ui_payload()
    payload["control"]["backend"] = "dynamic-inversion"
    payload["guidance"]["program"] = [
        {"lawId": "igc", "guard": "manual"}
    ]
    payload["guidance"]["perPhase"] = None

    response = client.post("/api/gnc-config/validate", json=payload)
    assert response.status_code == 200, response.text
    issues = [
        issue
        for issue in response.json()["errors"]
        if issue["type"]
        == "dispatch_drift.guidance_control_domain_incompatible"
    ]
    assert issues == []


# ---------------------------------------------------------------------------
# 3. /validate — runnable ids continue to validate cleanly (no regression).
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "runnable_id",
    [pytest.param(b, id=b) for b in sorted(RUNNABLE_NAVIGATION_BACKENDS)],
)
def test_validate_accepts_runnable_navigation_backends(
    client: TestClient, runnable_id: str,
) -> None:
    """The 6 runnable nav ids continue to validate cleanly under Rule #84."""
    payload = _ui_payload()
    payload["navigation"]["backend"] = runnable_id
    # truth/noisy don't dimension-check Q/R, but ekf15 needs 15-elem etc.
    # The default payload is shaped for ekf15 (15/3); rewrite per backend
    # so the Pydantic shape check stays green and we isolate the Rule #84
    # behaviour (zero false positives on runnable ids).
    if runnable_id in ("truth", "noisy"):
        payload["navigation"]["q"] = []
        payload["navigation"]["r"] = []
    elif runnable_id == "ekf22":
        payload["navigation"]["q"] = [0.01] * 22
        payload["navigation"]["r"] = [0.1] * 4
    elif runnable_id in ("ekf15", "ukf15", "ckf15"):
        payload["navigation"]["q"] = [0.01] * 15
        payload["navigation"]["r"] = [0.1] * 3
    payload["navigation"]["chain"] = None

    r = client.post("/api/gnc-config/validate", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    # No dispatch_drift entries for navigation:
    drift = [
        e for e in body["errors"]
        if e.get("type", "").startswith("dispatch_drift")
        and e["loc"][:1] == ["navigation"]
    ]
    assert drift == [], (
        f"runnable backend '{runnable_id}' must NOT raise dispatch_drift; "
        f"got {drift}"
    )


# ---------------------------------------------------------------------------
# 4. /validate — pre-existing tests stay green (multi-issue aggregation).
# ---------------------------------------------------------------------------


def test_validate_aggregates_pydantic_and_dispatch_errors(client: TestClient) -> None:
    """When a draft has BOTH a Pydantic error AND a dispatch_drift in the
    same payload, the response surfaces both in one round-trip — the
    operator should see the full picture without a second submit."""
    payload = _ui_payload()
    # ``factor-graph`` is a still-non-runnable nav id (offline batch smoother);
    # ``chain`` graduated to runnable in J-GNC-STRUCT.1 (see note above).
    payload["navigation"]["backend"] = "factor-graph"
    payload["navigation"]["q"] = []
    payload["navigation"]["r"] = []
    payload["navigation"]["chain"] = None
    # Inject an UNRELATED Pydantic error (allocation.mixer for blended).
    payload["allocation"] = {"backend": "blended", "mixer": None}

    r = client.post("/api/gnc-config/validate", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["valid"] is False
    types = {e["type"] for e in body["errors"]}
    # Both classes of error coexist.
    assert "dispatch_drift.navigation_backend_not_runnable" in types
    # Pydantic's allocation_mixer validator surfaces under a value_error
    # type or similar; we just confirm at least one non-dispatch error
    # is present so the operator gets one round-trip view of every gap.
    non_dispatch = [
        e for e in body["errors"]
        if not e["type"].startswith("dispatch_drift")
    ]
    assert len(non_dispatch) >= 1, body["errors"]


# ---------------------------------------------------------------------------
# 5. /compile-to-sim — the committed path raises HTTP 422 with the Rule #84
#    envelope (mirrors the /api/runs policy but earlier in the pipeline).
# ---------------------------------------------------------------------------


def test_compile_to_sim_rejects_non_runnable_navigation_backend(
    client: TestClient,
) -> None:
    """The committed compile path must refuse a non-runnable backend with
    a structured 422 envelope identifying Rule #84 — the operator sees the
    error inside the wizard, not far away at /api/runs."""
    payload = _ui_payload()
    # ``factor-graph`` still non-runnable; ``chain`` graduated (J-GNC-STRUCT.1).
    payload["navigation"]["backend"] = "factor-graph"
    payload["navigation"]["q"] = []
    payload["navigation"]["r"] = []
    payload["navigation"]["chain"] = None
    r = client.post("/api/gnc-config/compile-to-sim", json=payload)
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail["rule"] == "Rule #84 — Endpoint Dispatch Consistency"
    assert any(
        i["type"] == "dispatch_drift.navigation_backend_not_runnable"
        for i in detail["issues"]
    )


def test_compile_to_sim_rejects_non_runnable_control_backend(
    client: TestClient,
) -> None:
    """Same policy on the control side: ``adaptive`` is caught here."""
    payload = _ui_payload()
    payload["control"]["backend"] = "adaptive"
    r = client.post("/api/gnc-config/compile-to-sim", json=payload)
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail["rule"] == "Rule #84 — Endpoint Dispatch Consistency"
    assert any(
        i["type"] == "dispatch_drift.control_backend_not_runnable"
        for i in detail["issues"]
    )


# ---------------------------------------------------------------------------
# 6. D4 catastrophic scenario reproduction — the full pre-fix vs post-fix
#    contrast: same draft, same caller, two endpoints, ONE consistent answer.
# ---------------------------------------------------------------------------


def test_d4_full_catastrophic_scenario_reproduction(client: TestClient) -> None:
    """The exact D4 scenario (using ``factor-graph`` — a still-non-runnable nav
    id — because ``chain`` graduated to runnable in J-GNC-STRUCT.1; see the note
    above test_validate_surfaces_non_runnable_navigation_backend):

      1. Engineer hand-writes a draft with ``navigation.backend='factor-graph'``
         via curl (bypasses the wizard's grey-out).
      2. Hits /api/gnc-config/validate. PRE-FIX: would return ``valid=true,
         isReady=true``. POST-FIX (Rule #84): returns ``valid=false`` with
         a structured dispatch_drift error.
      3. Hits /api/gnc-config/compile-to-sim. PRE-FIX: would return 200
         with a summary. POST-FIX: 422 with Rule #84 envelope.
      4. (Did NOT need to hit /api/runs to discover the gap.)

    Without Rule #84, steps 2 and 3 lied. With Rule #84, the dispatch
    inconsistency surfaces immediately in /validate — close to the operator
    instead of far away at run time."""
    payload = _ui_payload()
    payload["navigation"]["backend"] = "factor-graph"
    payload["navigation"]["q"] = []
    payload["navigation"]["r"] = []
    payload["navigation"]["chain"] = None

    # Step 1: /validate now refuses (pre-fix this was ``valid: true``).
    r = client.post("/api/gnc-config/validate", json=payload)
    assert r.status_code == 200
    body = r.json()
    assert body["valid"] is False, (
        "D4 regression — /validate must refuse a non-runnable nav backend"
    )
    assert body["readiness"]["isReady"] is False, "release-gate must close"

    # Step 2: /compile-to-sim also refuses with the Rule #84 envelope.
    r2 = client.post("/api/gnc-config/compile-to-sim", json=payload)
    assert r2.status_code == 422
    assert r2.json()["detail"]["rule"] == "Rule #84 — Endpoint Dispatch Consistency"

    # The error message includes the SAME non-runnable reason /api/runs
    # would emit — single source of truth (Rule #23) verifies that the
    # two endpoints can never drift again.
    err_msg = next(
        e["msg"] for e in body["errors"]
        if e["type"] == "dispatch_drift.navigation_backend_not_runnable"
    )
    assert NAV_NON_RUNNABLE_REASON["factor-graph"] in err_msg


# ---------------------------------------------------------------------------
# 7. Schema-consistency invariant — the runnable + non-runnable maps cover
#    the Pydantic enum exactly (no orphan ids in either direction).
# ---------------------------------------------------------------------------


def test_navigation_enum_partitions_into_runnable_or_non_runnable_reason() -> None:
    """Rule #84 invariant: every catalogued navigation id is either
    runnable OR has a documented non-runnable reason. No id can fall
    through the gap (which would 422 with the generic "unknown" message
    at run time instead of the Rule #84 diagnostic at /validate)."""
    from m13_py.server.enums.gnc_generated import NAVIGATION_BACKENDS

    catalog = set(NAVIGATION_BACKENDS)
    runnable = set(RUNNABLE_NAVIGATION_BACKENDS)
    documented_non_runnable = set(NAV_NON_RUNNABLE_REASON.keys())

    # Every catalog id is either runnable or documented as non-runnable.
    uncovered = catalog - runnable - documented_non_runnable
    assert uncovered == set(), (
        f"navigation ids in the enum but neither runnable nor documented "
        f"as non-runnable: {sorted(uncovered)} — they would surface a "
        f"generic 'not a runnable real-time navigation backend' message "
        f"instead of the specific reason the operator needs to resolve."
    )
    # And no id is BOTH runnable and listed as non-runnable (a malformed
    # state where the reason is misleading).
    contradictions = runnable & documented_non_runnable
    assert contradictions == set(), (
        f"navigation ids appear in BOTH runnable and non-runnable lists: "
        f"{sorted(contradictions)} — these are mutually exclusive."
    )


# ---------------------------------------------------------------------------
# 8. F-CPP-4 closure pin (J-GNC-STRUCT.1) — ``chain`` is GENUINELY runnable.
# ---------------------------------------------------------------------------


def test_chain_navigation_is_runnable() -> None:
    """``chain`` graduated to runnable: F-CPP-4 registered it →
    EstimatorChainNavigation in the C++ native registry, and J-GNC-STRUCT.1
    fixed the Python run-wire ``_chain`` factory (which used a non-existent
    ``ChainStageConfig(backend_id=…)`` kwargs ctor → TypeError → HTTP 500 at
    /api/runs, a dispatch drift WORSE than the original D4). This pins both:
    chain is in the runnable SSOT AND build_navigation_backend('chain')
    actually constructs a real EstimatorChainNavigation (no crash)."""
    from m13_py.server import gnc_factories as F

    assert "chain" in RUNNABLE_NAVIGATION_BACKENDS
    assert "chain" not in NAV_NON_RUNNABLE_REASON
    # The decisive regression: the run-wire factory must build without raising
    # (pre-J-GNC-STRUCT.1 this raised TypeError on the kwargs ctor).
    nav = F.build_navigation_backend("chain")
    assert type(nav).__name__ == "EstimatorChainNavigation"
    # Default stages (ekf15 boost + ukf15 coast) start at stage 0.
    assert nav.active_stage_index == 0


def test_chain_navigation_passes_validate(client: TestClient) -> None:
    """A draft picking ``chain`` must now VALIDATE (valid=True) — the operator's
    grey-out lifted because the backend genuinely runs. Pre-J-GNC-STRUCT.1 this
    /validate returned valid=False (chain was in NAV_NON_RUNNABLE_REASON)."""
    payload = _ui_payload()
    payload["navigation"]["backend"] = "chain"
    payload["navigation"]["chain"] = {
        "stages": [{"backend": "ekf15", "phase": "boost", "enabled": True}]
    }
    r = client.post("/api/gnc-config/validate", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    nav_dispatch_errors = [
        e for e in body["errors"]
        if e.get("type") == "dispatch_drift.navigation_backend_not_runnable"
    ]
    assert not nav_dispatch_errors, (
        f"chain is runnable now — must not surface a nav dispatch-drift error; "
        f"got {nav_dispatch_errors}"
    )
