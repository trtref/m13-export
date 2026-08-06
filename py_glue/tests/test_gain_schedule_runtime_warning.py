"""Rule #46 / #36 — catalog gain schedule runtime disclosure.

The gain schedule affects controller behaviour, so the operator must see
whether it came from catalog data and whether it is active in the current run.

J-GNC-GAIN-SCHEDULING-MASTER Session 1 update (2026-07-14): the tri-state
"Auto" mode is RETIRED. ``gain_schedule_enabled=None`` now resolves to STATIC
unless the sidecar declares ``runtime_default: schedule``. Qabthah1's on-disk
sidecar is ``controller_kind: pid-cascade`` with NO runtime_default (None) —
so the collector emits the "static (retired-Auto default)" disclosure. The
old three-loop + runtime_default=static tests are updated to pid-cascade +
None (the honest post-Rule-#104 catalog state).
"""

from fastapi.testclient import TestClient

from m13_py.server.app import app
from m13_py.server._warnings import collect_gain_schedule_runtime_warnings


def _rules(body: dict, rule: str) -> list[dict]:
    return [w for w in body.get("warnings", []) if w.get("rule") == rule]


def test_catalog_static_default_discloses_schedule_is_reference_data() -> None:
    """Qabthah1 pid-cascade + None → static (retired-Auto default)."""
    out = collect_gain_schedule_runtime_warnings(
        rocket_id="Qabthah1",
        control_backend="pid-cascade",
        gain_schedule_enabled=None,
    )

    assert len(out) == 1
    warning = out[0]
    assert warning.rule == "rule-46-gain-schedule-static"
    assert warning.severity == "info"
    assert warning.details["mode"] == "static"
    assert warning.details["mach_count"] == 10
    assert "static" in warning.message.lower()


def test_explicit_schedule_mode_warns_with_provenance() -> None:
    """Qabthah1 pid-cascade + True → schedule active."""
    out = collect_gain_schedule_runtime_warnings(
        rocket_id="Qabthah1",
        control_backend="pid-cascade",
        gain_schedule_enabled=True,
    )

    assert len(out) == 1
    warning = out[0]
    assert warning.rule == "rule-46-gain-schedule-active"
    assert warning.severity == "warn"
    assert warning.details["mode"] == "scheduled"
    assert "can change trajectory performance" in warning.message


def test_static_mode_discloses_catalog_schedule_is_skipped() -> None:
    """Qabthah1 pid-cascade + False → static (explicit)."""
    out = collect_gain_schedule_runtime_warnings(
        rocket_id="Qabthah1",
        control_backend="pid-cascade",
        gain_schedule_enabled=False,
    )

    assert len(out) == 1
    warning = out[0]
    assert warning.rule == "rule-46-gain-schedule-static"
    assert warning.severity == "info"
    assert warning.details["mode"] == "static"


def test_mismatched_controller_discloses_schedule_not_applied() -> None:
    """Qabthah1 lqr (mismatch vs on-disk pid-cascade) → not-applied."""
    out = collect_gain_schedule_runtime_warnings(
        rocket_id="Qabthah1",
        control_backend="lqr",
        gain_schedule_enabled=None,
    )

    assert len(out) == 1
    warning = out[0]
    assert warning.rule == "rule-46-gain-schedule-not-applied"
    assert warning.severity == "info"
    assert warning.details["schedule_controller"] == "pid-cascade"


def test_unknown_rocket_without_sidecar_is_silent() -> None:
    assert collect_gain_schedule_runtime_warnings(
        rocket_id="not-a-real-rocket",
        control_backend="three-loop",
        gain_schedule_enabled=None,
    ) == []


def test_run_response_carries_catalog_static_gain_schedule_info() -> None:
    """Full-endpoint: pid-cascade + omitted gain_schedule_enabled → static info."""
    client = TestClient(app)
    response = client.post(
        "/api/runs",
        json={
            "preset": "Qabthah1",
            "duration": 0.05,
            "dt": 0.01,
            "history_min_dt": 0.01,
            "control_backend": "pid-cascade",
        },
    )

    assert response.status_code == 200, response.text
    warnings = _rules(response.json(), "rule-46-gain-schedule-static")
    assert len(warnings) == 1
    assert warnings[0]["details"]["mode"] == "static"


def test_run_response_carries_active_warning_when_schedule_is_explicit() -> None:
    """Full-endpoint: pid-cascade + gain_schedule_enabled=True → active warn."""
    client = TestClient(app)
    response = client.post(
        "/api/runs",
        json={
            "preset": "Qabthah1",
            "duration": 0.05,
            "dt": 0.01,
            "history_min_dt": 0.01,
            "control_backend": "pid-cascade",
            "gain_schedule_enabled": True,
        },
    )

    assert response.status_code == 200, response.text
    warnings = _rules(response.json(), "rule-46-gain-schedule-active")
    assert len(warnings) == 1
    assert warnings[0]["details"]["mode"] == "scheduled"
