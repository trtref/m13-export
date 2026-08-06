"""J-R7.63 — Zarchan Ch.4 Monte-Carlo sampling-error advisory (non-blocking).

Ch.4: "fewer than 20 samples ⇒ large σ errors"; "50 sufficient"; ">100 for
≤5%". The defaults are 50 (J-R7.48), but the override floors (dispersion
n_samples ≥ 4, batch/harness seeds ≥ 1) are permissive for fast smoke
previews (R7.34 sandbox). This guard verifies the low override is no longer
SILENT: the σ/CEP estimate carries a Zarchan advisory the operator sees.

@req SR-IMP-CPP-001 SR-VER-011 Rule #13 Rule #34
"""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))                  # tools/
sys.path.insert(0, str(ROOT / "py_glue"))      # m13_py

import m13_py  # noqa: E402,F401 — bootstrap the binding before server import
from m13_py.mc_runner import MCConfig, RunResult  # noqa: E402
from m13_py.server import batch_runs as br_mod  # noqa: E402
from m13_py.server._warnings import (  # noqa: E402
    MC_LARGE_ERROR_FLOOR,
    monte_carlo_sampling_advisory,
)
from m13_py.server.app import create_app  # noqa: E402
from m13_py.server.mission_awareness import (  # noqa: E402
    DispersionInputs,
    ImpactRequest,
    StateSnapshot,
    Vector3,
    predict_impact,
)
from tools import multi_target_harness as mth  # noqa: E402


# ---------------------------------------------------------------------------
# 1. The shared helper
# ---------------------------------------------------------------------------
class TestAdvisoryHelper:
    def test_fires_below_floor(self) -> None:
        for n in (1, 4, 10, MC_LARGE_ERROR_FLOOR - 1):
            msg = monte_carlo_sampling_advisory(n)
            assert msg is not None
            assert str(n) in msg
            assert "Zarchan" in msg

    def test_silent_at_or_above_floor(self) -> None:
        for n in (MC_LARGE_ERROR_FLOOR, 50, 100, 1000):
            assert monte_carlo_sampling_advisory(n) is None

    def test_quantity_label(self) -> None:
        assert "seed" in monte_carlo_sampling_advisory(1, quantity="seed")
        assert "dispersion sample" in monte_carlo_sampling_advisory(
            4, quantity="dispersion sample")

    def test_scatter_pct_monotonic(self) -> None:
        # Smaller n ⇒ larger advertised scatter (the message includes the %).
        import re

        def pct(n: int) -> float:
            m = re.search(r"±(\d+)%", monte_carlo_sampling_advisory(n))
            return float(m.group(1))
        assert pct(4) > pct(19)


# ---------------------------------------------------------------------------
# 2. Dispersion (impact predictor) — predict_impact carries the advisory
# ---------------------------------------------------------------------------
def _impact_req(*, enabled: bool, n_samples: int) -> ImpactRequest:
    return ImpactRequest(
        state=StateSnapshot(
            pos_ned_m=Vector3(x=0.0, y=0.0, z=-10_000.0),
            vel_ned_mps=Vector3(x=200.0, y=0.0, z=-50.0),
            altitude_m=10_000.0, mach=0.6, speed_mps=206.0,
            accel_body_g=0.0, mass_kg=50.0, fuel_remaining_pct=100.0,
        ),
        drag_coeff=0.3,
        dispersion=DispersionInputs(
            enabled=enabled, seed=42, n_samples=n_samples),
    )


class TestDispersionAdvisory:
    def test_low_n_samples_sets_advisory(self) -> None:
        out = predict_impact(_impact_req(enabled=True, n_samples=4))
        assert out.sampling_advisory is not None
        assert "4" in out.sampling_advisory

    def test_sufficient_n_samples_no_advisory(self) -> None:
        out = predict_impact(_impact_req(enabled=True, n_samples=50))
        assert out.sampling_advisory is None

    def test_dispersion_disabled_no_advisory(self) -> None:
        # n_samples is irrelevant when no MC runs ⇒ never advise.
        out = predict_impact(_impact_req(enabled=False, n_samples=4))
        assert out.sampling_advisory is None


# ---------------------------------------------------------------------------
# 3. Batch API — POST /api/runs/batch create response carries the advisory
# ---------------------------------------------------------------------------
@pytest.fixture
def client():
    br_mod.set_registry(br_mod._JobRegistry())
    app = create_app()
    with TestClient(app) as c:
        yield c
    br_mod.set_registry(br_mod._JobRegistry())


def _stub():
    def _s(run_id: int, seed: int, cfg: MCConfig) -> RunResult:
        return RunResult(
            run_id=run_id, seed=seed, max_altitude_m=1e4, max_speed_mps=400.0,
            max_q_pa=4e4, max_g=40.0, impact_range_m=2600.0, impact_cross_m=0.0,
            flight_time_s=20.0, success=True)
    return _s


class TestBatchAdvisory:
    def test_low_seeds_sets_advisory(self, client: TestClient) -> None:
        with patch.object(mth, "_mc_run_single", _stub()):
            res = client.post("/api/runs/batch", json={
                "rocket_ids": ["A"], "modes": ["BALLISTIC"], "seeds": 1})
        assert res.status_code == 202, res.text
        body = res.json()
        assert body["sampling_advisory"] is not None
        assert "seed" in body["sampling_advisory"]

    def test_sufficient_seeds_no_advisory(self, client: TestClient) -> None:
        with patch.object(mth, "_mc_run_single", _stub()):
            res = client.post("/api/runs/batch", json={
                "rocket_ids": ["A"], "modes": ["BALLISTIC"], "seeds": 50})
        assert res.status_code == 202, res.text
        assert res.json()["sampling_advisory"] is None
