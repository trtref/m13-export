"""Monte-Carlo sampling-default guard (Noise Analysis contradiction #3).

Reference (citation only — Rule #35: identifiers are concept-named): Zarchan,
"Tactical and Strategic Missile Guidance", Ch.4 (Noise Analysis) endorses
"50 runs sufficient in the tradeoff between running time and numerical
accuracy"; fewer than 20 samples give large standard-deviation errors; >100 are
needed for ≤5%. The Monte-Carlo dispersion ellipse and the fleet acceptance
harness defaulted to 32 and 25 respectively — both below the reference. This
guard pins the corrected defaults (50) so they cannot silently drift back, and
verifies the documented ±10% sampling-error claim is accurate at n=50 (it was an
over-claim at n=32: ±12.7%).

@req SR-IMP-CPP-001 SR-VER-011 Rule #15 Rule #34
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))                 # tools/
sys.path.insert(0, str(ROOT / "py_glue"))     # m13_py

from m13_py.server.mission_awareness import DispersionInputs  # noqa: E402
from tools import multi_target_harness as mth  # noqa: E402


# The reference's endorsed practical run count (see module docstring).
_REFERENCE_SUFFICIENT_N = 50


def _sampling_error_pct(n: int) -> float:
    """Scatter of the sample standard deviation (Noise Analysis ch.):
    SE(σ) ≈ σ / sqrt(2·(n-1)) → percent of σ."""
    return 100.0 / math.sqrt(2.0 * (n - 1))


# ---------------------------------------------------------------------------
# 1. Dispersion ellipse default (impact predictor / mission awareness)
# ---------------------------------------------------------------------------
class TestDispersionDefault:
    def test_default_is_reference_sufficient(self) -> None:
        assert DispersionInputs().n_samples == _REFERENCE_SUFFICIENT_N

    def test_default_meets_ten_percent_sampling_band(self) -> None:
        # The docstring claims ~±10% scatter — true at n=50, false at n=32.
        n = DispersionInputs().n_samples
        assert _sampling_error_pct(n) <= 10.5
        # And the old default would have violated the claim.
        assert _sampling_error_pct(32) > 12.0

    def test_default_above_large_error_floor(self) -> None:
        # Fewer than 20 samples ⇒ large σ errors (the reference's warning).
        assert DispersionInputs().n_samples >= 20

    def test_clamp_range_unchanged(self) -> None:
        # The default rose but the explicit-override envelope is preserved
        # (callers may still request a coarse/fine preview): ge=4, le=256.
        import pytest
        from pydantic import ValidationError

        assert DispersionInputs(n_samples=4).n_samples == 4
        assert DispersionInputs(n_samples=256).n_samples == 256
        with pytest.raises(ValidationError):
            DispersionInputs(n_samples=3)
        with pytest.raises(ValidationError):
            DispersionInputs(n_samples=257)


# ---------------------------------------------------------------------------
# 2. Fleet acceptance harness default (multi_target_harness)
# ---------------------------------------------------------------------------
class TestHarnessDefault:
    def test_config_default_is_reference_sufficient(self) -> None:
        assert mth.HarnessConfig().seeds == _REFERENCE_SUFFICIENT_N

    def test_cli_default_is_reference_sufficient(self) -> None:
        # The CLI --seeds default must match the dataclass default (single
        # operator-facing surface — a drift here would silently coarse-sample).
        ns = mth._build_cli().parse_args([])
        assert ns.seeds == _REFERENCE_SUFFICIENT_N


# ---------------------------------------------------------------------------
# 3. Batch-runs HTTP API default (POST /api/runs/batch)  [J-R7.48.1]
# ---------------------------------------------------------------------------
# The API-layer default OVERRIDES the harness default because
# `_request_to_harness_cfg` passes `req.seeds` explicitly into HarnessConfig —
# so THIS is the value that actually takes effect for an un-specified
# /api/runs/batch call. R7.48 fixed classes 1 + 2 but the guard never covered
# the API model, which is why the 25-default survived (Rule #15 converse).
class TestBatchApiDefault:
    def test_default_is_reference_sufficient(self) -> None:
        from m13_py.server.batch_runs import BatchRunRequest

        assert BatchRunRequest(rocket_ids=["x"]).seeds == _REFERENCE_SUFFICIENT_N

    def test_override_envelope_unchanged(self) -> None:
        # Explicit overrides still span the smoke→fine range (ge=1, le=2000).
        import pytest
        from pydantic import ValidationError

        from m13_py.server.batch_runs import BatchRunRequest

        assert BatchRunRequest(rocket_ids=["x"], seeds=1).seeds == 1
        assert BatchRunRequest(rocket_ids=["x"], seeds=2000).seeds == 2000
        with pytest.raises(ValidationError):
            BatchRunRequest(rocket_ids=["x"], seeds=0)
        with pytest.raises(ValidationError):
            BatchRunRequest(rocket_ids=["x"], seeds=2001)

    def test_api_default_reaches_harness_cfg(self) -> None:
        # Rule #16 reachability: the schema default is meaningless unless it
        # propagates into the HarnessConfig the worker actually runs.
        from m13_py.server.batch_runs import (
            BatchRunRequest,
            _request_to_harness_cfg,
        )

        cfg = _request_to_harness_cfg(BatchRunRequest(rocket_ids=["x"]))
        assert cfg.seeds == _REFERENCE_SUFFICIENT_N


def test_result_advisory_exposes_unreliable_tail_and_invalid_bivariate_regime() -> None:
    from m13_py.server._warnings import monte_carlo_result_advisory

    advisory = monte_carlo_result_advisory(
        n_runs=20,
        n_valid=18,
        raw_finite_miss_m=[80.0] * 18 + [175.0, 2586.0],
        n_unreliable=2,
        finite_impact_count=18,
        bivariate_cep_available=False,
    )

    assert advisory is not None
    assert "Excluded 2 of 20" in advisory
    assert "Catastrophic-tail" in advisory
    assert "miss_cep_bivariate_m is unavailable" in advisory
    assert "valid run count 18" in advisory
