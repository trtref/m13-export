"""J-R7.31.27 — Wire-level tests for Rule #16 G4 closure (fin_count).

Locks the contract that:

1. Per-stage `fin_count != 4` from the wizard's Page 1.3 dropdown
   reaches `_warnings.py::collect_stage_fin_count_warnings` and
   produces a `rule-16-g4-fin-count-variable-mixing` informational
   warning describing the active mixing model (Y-tail / 60° / star).

2. `fin_count == 4` (the hard-coded Simulator dimension) emits NO
   warning — the happy path. Same for `fin_count is None` (default).

3. The warning surfaces in `RunResponse.warnings[]` end-to-end via
   FastAPI TestClient so the Stage 4 banner can render it.

Rule #29 essential coverage for this DAL D session:
    1. Adversarial      → test_collector_adversarial_inputs
    2. Baseline         → n/a (detection rule, no algorithm)
    3. 4-axis           → n/a (Python-only)
    4. Wire schema      → test_rest_endpoint_*_returns_200_with_warning
    5. Acceptance       → test_collector_fin_count_four_no_warning
    6. Fault-inject     → covered by adversarial (non-int, missing key)
    7. Journey          → covered by wire-level tests
    8. Physics          → asserted indirectly via aero_cn_scaling_factor
    9. Repro            → test_same_payload_twice_same_warnings

@req SR-DSN-SANDBOX-WARN-004 SR-DSN-MULTISTAGE-AERO-001 Rule #13 Rule #16 G4 Rule #34
"""
from __future__ import annotations

from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from m13_py.server._warnings import (
    RunWarning,
    collect_stage_fin_count_warnings,
)
from m13_py.server.app import create_app


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _base_payload(**overrides: Any) -> Dict[str, Any]:
    base: Dict[str, Any] = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 1.0,
        "stop_on_ground_impact": True,
    }
    base.update(overrides)
    return base


def _stage(name: str, fin_count: int, **extra: Any) -> Dict[str, Any]:
    """Build a minimal StageOverrideSpec dict."""
    out: Dict[str, Any] = {
        "name": name,
        "mass_dry_kg": 50.0,
        "mass_propellant_kg": 200.0,
        "burn_time_s": 6.0,
        "nominal_thrust_n": 9000.0,
        "isp_s": 240.0,
        "separation_trigger": "Burnout",
        "fin_count": fin_count,
        "fin_config": "X",
        "fin_location": "tail",
    }
    out.update(extra)
    return out


def _warnings_of_rule(
    warnings: List[Dict[str, Any]], rule_id: str,
) -> List[Dict[str, Any]]:
    return [w for w in warnings if w["rule"] == rule_id]


# ---------------------------------------------------------------------------
# Essential 1 — Adversarial
# ---------------------------------------------------------------------------


def test_collector_adversarial_inputs() -> None:
    """The collector must not crash on None / empty / malformed inputs.

    Documented behaviour:
      stages_override=None              → 0 warnings (catalog path)
      stages_override=[]                → 0 warnings
      stages_override=[non-dict]        → entry skipped silently
      stages_override=[no fin_count]    → entry skipped (default = 4)
      stages_override=[fin_count=None]  → entry skipped (default = 4)
      stages_override=[fin_count=str]   → entry skipped (Pydantic Literal
                                          catches at API boundary; defensive
                                          fallback for direct callers)
    """
    assert collect_stage_fin_count_warnings(stages_override=None) == []
    assert collect_stage_fin_count_warnings(stages_override=[]) == []
    assert collect_stage_fin_count_warnings(stages_override=["string"]) == []  # type: ignore[list-item]
    assert collect_stage_fin_count_warnings(
        stages_override=[{"name": "x"}],  # no fin_count
    ) == []
    assert collect_stage_fin_count_warnings(
        stages_override=[{"name": "x", "fin_count": None}],
    ) == []
    assert collect_stage_fin_count_warnings(
        stages_override=[{"name": "x", "fin_count": "abc"}],  # non-int
    ) == []


# ---------------------------------------------------------------------------
# The substantive rule — fin_count != 4 detection
# ---------------------------------------------------------------------------


def test_collector_fin_count_three_warns() -> None:
    """The flagship G4 case: fin_count=3 → warning with scaling=0.75."""
    out = collect_stage_fin_count_warnings(
        stages_override=[_stage("Booster", fin_count=3)],
    )
    assert len(out) == 1
    w = out[0]
    assert isinstance(w, RunWarning)
    assert w.rule == "rule-16-g4-fin-count-variable-mixing"
    assert w.severity == "warn"
    assert "Booster" in w.message
    assert "fin_count=3" in w.message
    assert w.details["reason"] == "fin_count_variable_mixing_active"
    assert w.details["declared_fin_count"] == 3
    assert w.details["aero_cn_scaling_factor"] == 0.75
    assert w.details["mixing_model"] == "Y-tail 120° spacing (3 actuators)"


def test_collector_fin_count_six_warns_with_scaling_1_5() -> None:
    """fin_count=6 → CN scaling factor 1.50."""
    out = collect_stage_fin_count_warnings(
        stages_override=[_stage("Sustainer", fin_count=6)],
    )
    assert len(out) == 1
    assert out[0].details["aero_cn_scaling_factor"] == 1.5


def test_collector_fin_count_eight_warns_with_scaling_2_0() -> None:
    """fin_count=8 → CN scaling factor 2.00."""
    out = collect_stage_fin_count_warnings(
        stages_override=[_stage("Warhead", fin_count=8)],
    )
    assert len(out) == 1
    assert out[0].details["aero_cn_scaling_factor"] == 2.0


def test_collector_fin_count_four_no_warning() -> None:
    """The happy path: fin_count=4 matches the Simulator dimension → 0 warnings."""
    out = collect_stage_fin_count_warnings(
        stages_override=[_stage("Booster", fin_count=4)],
    )
    assert out == []


def test_collector_multiple_offenders_emit_one_per_stage() -> None:
    """booster=3 + warhead=6 → 2 warnings, one per stage."""
    out = collect_stage_fin_count_warnings(
        stages_override=[
            _stage("Booster", fin_count=3),
            _stage("Warhead", fin_count=6),
        ],
    )
    assert len(out) == 2
    assert out[0].details["stage_index"] == 0
    assert out[0].details["declared_fin_count"] == 3
    assert out[1].details["stage_index"] == 1
    assert out[1].details["declared_fin_count"] == 6


def test_collector_mixed_compliant_and_offender() -> None:
    """booster=4 (compliant) + warhead=6 (offender) → 1 warning only."""
    out = collect_stage_fin_count_warnings(
        stages_override=[
            _stage("Booster", fin_count=4),
            _stage("Warhead", fin_count=6),
        ],
    )
    assert len(out) == 1
    assert out[0].details["stage_index"] == 1
    assert out[0].details["stage_name"] == "Warhead"


# ---------------------------------------------------------------------------
# Essential 4 — Wire-level (FastAPI TestClient round-trip)
# ---------------------------------------------------------------------------


def test_rest_endpoint_fin_count_three_returns_200_with_warning(
    client: TestClient,
) -> None:
    """Full Page 1.3 user-story end-to-end for fin_count=3:

      1. operator picks 3 fins on Page 1.3
      2. wizard serialises into stages_override[].fin_count
      3. POST /api/runs
      4. server returns 200 with rule-16-g4-fin-count-variable-mixing warning
      5. Stage 4 banner surfaces it for in-flow self-diagnosis
    """
    payload = _base_payload(
        stages_override=[_stage("Booster", fin_count=3)],
    )
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    g4_warns = _warnings_of_rule(
        body["warnings"], "rule-16-g4-fin-count-variable-mixing",
    )
    assert len(g4_warns) == 1
    w = g4_warns[0]
    assert w["severity"] == "warn"
    # `details` is Dict[str, Any] so its inner keys round-trip in snake_case
    # (NOT subject to the alias_generator — same as other G* warnings).
    assert w["details"]["stage_name"] == "Booster"
    assert w["details"]["declared_fin_count"] == 3
    assert w["details"]["aero_cn_scaling_factor"] == 0.75
    assert w["details"]["mixing_model"] == "Y-tail 120° spacing (3 actuators)"


def test_rest_endpoint_fin_count_four_no_warning(client: TestClient) -> None:
    """Happy-path: fin_count=4 produces NO rule-16-g4 warning."""
    payload = _base_payload(
        stages_override=[_stage("Booster", fin_count=4)],
    )
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 200, r.text
    g4_warns = [
        w for w in r.json()["warnings"] if w["rule"].startswith("rule-16-g4")
    ]
    assert g4_warns == []


def test_rest_endpoint_mixed_per_stage_emits_one_warning(
    client: TestClient,
) -> None:
    """booster=4 + warhead=6: only the warhead triggers G4."""
    payload = _base_payload(
        stages_override=[
            _stage("Booster", fin_count=4),
            _stage(
                "Warhead", fin_count=6,
                mass_dry_kg=30.0, mass_propellant_kg=50.0,
                burn_time_s=4.0, nominal_thrust_n=3500.0, isp_s=250.0,
            ),
        ],
    )
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 200, r.text
    g4_warns = _warnings_of_rule(
        r.json()["warnings"], "rule-16-g4-fin-count-variable-mixing",
    )
    assert len(g4_warns) == 1
    assert g4_warns[0]["details"]["stage_name"] == "Warhead"
    assert g4_warns[0]["details"]["declared_fin_count"] == 6


# ---------------------------------------------------------------------------
# Essential 9 — Reproducibility (Rule #20)
# ---------------------------------------------------------------------------


def test_same_payload_twice_same_warnings(client: TestClient) -> None:
    """Rule #20 — same inputs → same warnings, byte-identical."""
    payload = _base_payload(
        stages_override=[_stage("Booster", fin_count=3)],
    )
    r1 = client.post("/api/runs", json=payload)
    r2 = client.post("/api/runs", json=payload)
    assert r1.status_code == 200 and r2.status_code == 200
    w1 = _warnings_of_rule(
        r1.json()["warnings"], "rule-16-g4-fin-count-variable-mixing",
    )
    w2 = _warnings_of_rule(
        r2.json()["warnings"], "rule-16-g4-fin-count-variable-mixing",
    )
    assert w1 == w2


# ---------------------------------------------------------------------------
# Backward-compat
# ---------------------------------------------------------------------------


def test_catalog_path_no_stages_override_no_warning(client: TestClient) -> None:
    """Catalog path (no stages_override) → 0 G4 warnings (bit-exact pre-fix)."""
    payload = _base_payload()
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 200, r.text
    g4_warns = [
        w for w in r.json()["warnings"] if w["rule"].startswith("rule-16-g4")
    ]
    assert g4_warns == []


def test_implicit_fin_count_no_warning(client: TestClient) -> None:
    """Stage with no fin_count field (omitted) → no warning. Pydantic
    treats Optional[int] = None as the default; the collector skips."""
    s = _stage("Booster", fin_count=4)
    del s["fin_count"]
    payload = _base_payload(stages_override=[s])
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 200, r.text
    g4_warns = [
        w for w in r.json()["warnings"] if w["rule"].startswith("rule-16-g4")
    ]
    assert g4_warns == []
