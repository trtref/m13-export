"""Rule #18 (J-R7.RULE18-STAB-B3) — controller ↔ airframe stability at the
run endpoint. A controller too weak for the rocket's DERIVED stability class
WARNS in sandbox (default) and 422s under strict_physics_check. Completes the
wizard grey-out (B2) at the API boundary.

J-RULE18-SEVERITY (2026-08-01) — the severity now follows the PHYSICS, not the
bucket name:

  * ``unstable`` (static margin < 0 ⇒ C_mα > 0 ⇒ right-half-plane pole) stays
    ``error`` — the airframe diverges unaided, so strict must reject it;
  * ``marginal`` (static margin ∈ [0, 1) caliber ⇒ C_mα ≤ 0 ⇒ left-half-plane
    pole) is ``warn`` — the restoring moment EXISTS, it is merely below the
    1-caliber UNGUIDED rule of thumb, and closed-loop adequacy is a measured
    question. It never blocks.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server._warnings import (
    collect_controller_compatibility_warnings,
    maybe_raise_on_strict,
)
from m13_py.server.rockets import rocket_stability_classification

try:
    from m13_py.server.app import create_app
    _HAVE_APP = True
except Exception:  # pragma: no cover
    _HAVE_APP = False


# ── Unit: the collector logic (fast, deterministic) ─────────────────────────
def test_collector_warns_pid_on_unstable():
    w = collect_controller_compatibility_warnings(
        control_backend="pid-cascade", classification="unstable")
    assert len(w) == 1
    assert w[0].rule == "rule-18-controller"
    assert w[0].severity == "error"
    assert w[0].details["classification"] == "unstable"
    assert w[0].details["blocking"] is True


def test_collector_warns_pid_on_marginal_but_not_three_loop():
    assert collect_controller_compatibility_warnings(
        control_backend="pid-cascade", classification="marginal")
    assert collect_controller_compatibility_warnings(
        control_backend="three-loop", classification="marginal") == []


def test_collector_marginal_is_advisory_not_blocking():
    """J-RULE18-SEVERITY — a POSITIVE sub-caliber margin advises, never blocks."""
    for backend in ("pid-cascade", "passthrough"):
        w = collect_controller_compatibility_warnings(
            control_backend=backend, classification="marginal")
        assert len(w) == 1, backend
        assert w[0].severity == "warn", backend
        assert w[0].details["blocking"] is False, backend


def test_marginal_never_escalates_under_strict():
    """The exact operator regression: a `marginal` catalog rocket flying its OWN
    recommended `pid-cascade` must survive the certification gate."""
    maybe_raise_on_strict(
        collect_controller_compatibility_warnings(
            control_backend="pid-cascade", classification="marginal"),
        strict=True,
    )  # must not raise


def test_unstable_still_escalates_under_strict():
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        maybe_raise_on_strict(
            collect_controller_compatibility_warnings(
                control_backend="pid-cascade", classification="unstable"),
            strict=True,
        )
    assert exc.value.status_code == 422


def test_collector_warns_three_loop_only_on_unstable():
    assert collect_controller_compatibility_warnings(
        control_backend="three-loop", classification="unstable")


def test_collector_silent_for_compatible_and_stable():
    assert collect_controller_compatibility_warnings(
        control_backend="lqr", classification="unstable") == []
    assert collect_controller_compatibility_warnings(
        control_backend="pid-cascade", classification="stable") == []


def test_collector_skips_when_unknown():
    assert collect_controller_compatibility_warnings(
        control_backend=None, classification="unstable") == []
    assert collect_controller_compatibility_warnings(
        control_backend="pid-cascade", classification=None) == []


# ── Unit: the catalog classification accessor ───────────────────────────────
def test_accessor_reads_derived_classification():
    # Qabthah1 (tail fins): the algorithm-v3 recompute (2026-07-31) derives CP
    # from the authored CN-α / CM-α slopes instead of the v1 geometry heuristic,
    # giving SM = +0.715 cal — statically STABLE, but under the 1-caliber bucket
    # boundary, hence `marginal`. The canard singles are unstable (B1).
    assert rocket_stability_classification("Qabthah1") == "marginal"
    assert rocket_stability_classification("rocket_canard_single_Sa_r") == "unstable"


def test_accessor_none_for_unknown_or_synthetic():
    assert rocket_stability_classification("single_stage_tactical") is None
    assert rocket_stability_classification("does_not_exist_xyz") is None
    assert rocket_stability_classification("") is None


# ── Wire-level: the run endpoint (FastAPI TestClient, not a mock) ───────────
_UNSTABLE = "rocket_canard_single_Sa_r"   # B1-derived class: unstable


@pytest.fixture(scope="module")
def client() -> TestClient:
    if not _HAVE_APP:
        pytest.skip("FastAPI app unavailable")
    return TestClient(create_app())


def _rule18_controller_warnings(body: dict) -> list:
    return [w for w in (body.get("warnings") or [])
            if w.get("rule") == "rule-18-controller"]


def test_pid_on_unstable_warns_in_sandbox(client: TestClient):
    r = client.post("/api/runs", json={
        "preset": _UNSTABLE, "dt": 0.01, "control_backend": "pid-cascade"})
    assert r.status_code == 200, r.text
    assert _rule18_controller_warnings(r.json()), \
        "expected a rule-18-controller warning for PID on an unstable airframe"


def test_pid_on_unstable_422_under_strict(client: TestClient):
    r = client.post("/api/runs", json={
        "preset": _UNSTABLE, "dt": 0.01, "control_backend": "pid-cascade",
        "strict_physics_check": True})
    assert r.status_code == 422, r.text


def test_lqr_on_unstable_no_controller_warning(client: TestClient):
    r = client.post("/api/runs", json={
        "preset": _UNSTABLE, "dt": 0.01, "control_backend": "lqr"})
    assert r.status_code == 200, r.text
    assert _rule18_controller_warnings(r.json()) == []
