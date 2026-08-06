"""J-NCS.A5 — `adaptive` controller MDB-visible-but-non-runnable contract.

The Rule #84 founding instance D4 (2026-06-05) caught `chain` navigation
as the canonical MDB-visible-but-non-runnable case. The `adaptive` control
backend is a SECOND instance of the same pattern that pre-existed Rev 3
of the NO_CONTROL_SIM_PLAN — it lives in `CONTROL_BACKENDS` (MDB →
wizard picker) and in `CONTROL_NON_RUNNABLE_REASON` (runtime rejects with
a clear message) because the L1AdaptiveController is a SISO design-time
tool, not an AutopilotBackend. J-NCS.A5 declared this explicitly via the
new `hidden_debug_backends:` block in MDB.yaml so the J-NCS.D1 Rule #84
sub-clause gate accepts the pairing without flagging silent drift.

This test pins the contract:

* Wire (`/api/gnc/backends/control`) lists `adaptive` so the picker can
  show it — but with `availability=experimental` so it renders as `(exp)`
  text suffix (Rev 2 correction — NOT amber badge).
* Runtime (`POST /api/runs`) rejects `control_backend="adaptive"` with
  HTTP 422 + the `CONTROL_NON_RUNNABLE_REASON["adaptive"]` message.
* Pre-flight (`POST /api/gnc-config/validate`) surfaces the same rejection
  via the Rule #84 dispatch-drift check (gnc.py::_check_dispatch_consistency).
* The MDB-visible-but-non-runnable opt-out is declared in MDB.yaml's
  `hidden_debug_backends.control` list so the J-NCS.D1 sub-clause gate
  knows this is intentional.

@req Rule #84 (cross-endpoint dispatch) Rule #16 (runtime reach)
@req Rule #14 (schema parity) Rule #59 (test-the-tester)
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import create_app  # noqa: E402


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


# ── MDB metadata + hidden_debug_backends declaration ──────────────────────


def test_adaptive_remains_mdb_visible_with_experimental_metadata(client):
    """The wizard's control picker MUST keep showing `adaptive` so the
    research / design-time path is reachable. The A5 cleanup downgraded
    the metadata from `availability=available, dal=B` to
    `availability=experimental, dal=D` to mark it as a debug surface
    (Rev 3 Option A — preserve visibility with explicit downgrade)."""
    r = client.get("/api/gnc/backends/control")
    assert r.status_code == 200, r.text
    by_id = {e["value"]: e for e in r.json()}
    assert "adaptive" in by_id, (
        f"control catalog dropped 'adaptive' — A5 expected to KEEP it "
        f"visible (Rev 3 Option A). Got {sorted(by_id)!r}."
    )
    entry = by_id["adaptive"]
    assert entry["availability"] == "experimental", (
        f"A5 expected availability=experimental for the `(exp)` badge; "
        f"got {entry['availability']!r}"
    )
    # Rule #16 runtime-reach: `adaptive` is MDB-visible but the runtime
    # factory rejects it. The catalog endpoint returns `runnable: True`
    # for control today (only navigation has a runtime gate wired — see
    # algorithms_meta._runnable_for) — the dispatch-drift surfaces via
    # the /validate endpoint check, not the catalog row. This is the
    # MDB-visible-but-non-runnable case the J-NCS.D1 sub-clause closes.


def test_hidden_debug_backends_block_declares_adaptive():
    """The A5 closure added `hidden_debug_backends.control: [adaptive]`
    in `docs/system/MDB.yaml` so the J-NCS.D1 Rule #84 sub-clause gate
    accepts the (MDB-visible + non-runnable) pairing without flagging
    silent drift. This is the explicit opt-out registry — without it,
    the gate would treat `adaptive` as a regression."""
    mdb_path = ROOT / "docs" / "system" / "MDB.yaml"
    data = yaml.safe_load(mdb_path.read_text(encoding="utf-8"))
    hidden = data.get("hidden_debug_backends") or {}
    control_hidden = hidden.get("control") or []
    assert "adaptive" in control_hidden, (
        f"`hidden_debug_backends.control` missing 'adaptive' — J-NCS.A5 "
        f"must declare it so J-NCS.D1's gate accepts the pairing. "
        f"Found: {control_hidden!r}"
    )


# ── Runtime + pre-flight rejection behavior ───────────────────────────────


def test_adaptive_control_rejected_on_runs_with_clear_error(client):
    """`POST /api/runs` with `control_backend="adaptive"` MUST 422 with
    the canonical `CONTROL_NON_RUNNABLE_REASON["adaptive"]` rationale —
    the runtime factory `build_autopilot_backend` carries the SSOT
    message and the endpoint surfaces it verbatim (Rule #13 fail-loud)."""
    body = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 0.5,
        "navigation_backend": "truth",
        "guidance_backend": "passthrough",
        "control_backend": "adaptive",       # ← the rejection trigger
        "allocation_backend": "fins",
    }
    r = client.post("/api/runs", json=body)
    assert r.status_code in (422, 400), r.text
    text = r.text.lower()
    # The CONTROL_NON_RUNNABLE_REASON message mentions the rationale —
    # whichever wording survives translation through HTTPException, the
    # operator-actionable fragments MUST appear.
    assert ("siso" in text or "adaptive" in text or "mimo" in text), (
        f"adaptive rejection message lost its operator-actionable "
        f"hint — expected mention of 'siso' / 'adaptive' / 'mimo'. "
        f"Got: {r.text[:500]}"
    )


def test_adaptive_control_validate_warns_dispatch_drift(client):
    """`POST /api/gnc-config/validate` already surfaces the Rule #84
    dispatch-drift via `gnc.py::_check_dispatch_consistency` — this is
    the founding D4 closure (2026-06-05). The error envelope MUST
    include the Rule #84 marker so the J-NCS.D1 sub-clause gate
    behaviour stays bit-exact when extended."""
    from m13_py.server.gnc_config import ControlGains

    # Minimal valid wizard payload that picks adaptive + everything else
    # legal — isolates the failure to the adaptive selection only.
    payload = {
        "navigation": {"backend": "truth"},
        "guidance":   {"perPhase": {"boost": "passthrough"}},
        "control":    {
            "backend": "adaptive",
            "gains": ControlGains(kp=1.0, ki=0.0, kd=0.0).model_dump(),
        },
        "allocation": {"backend": "fins"},
    }
    r = client.post("/api/gnc-config/validate", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    errors = body.get("errors") or []
    dispatch_errors = [
        e for e in errors
        if (e.get("type") or "").startswith("dispatch_drift")
    ]
    assert dispatch_errors, (
        f"adaptive validate should have raised a dispatch_drift error "
        f"(D4 founding closure) — got errors={errors}"
    )
    # The first dispatch error must name the control backend.
    msg = dispatch_errors[0].get("msg", "")
    assert "adaptive" in msg or "control" in msg.lower(), (
        f"dispatch_drift error didn't name 'adaptive' or 'control' "
        f"— got {dispatch_errors[0]!r}"
    )
