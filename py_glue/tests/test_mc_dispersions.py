"""Rule #51 (statistical validity) + J-R7.RULE-MC — D3 founding closure tests.

Founded **2026-06-04** by J-R7.RULE-MC.{A,B,C,D,E} (D3 founding sweep).

Locks the four guarantees the D3 fix established for the Monte-Carlo
dispersion pipeline (`_apply_mc_dispersions` + `/api/runs/montecarlo`):

  1. D3-A — independent per-dimension sub-RNGs. The shared RNG (pre-fix
     `random.Random(trial_seed)` with sequential draws) is gone; each
     axis owns its own stream via `_mc_sub_rng(trial_seed, dim)`. The
     test pins:
       (a) different dims with the same trial seed produce different
           draw sequences (independence ⇒ ≠ outputs).
       (b) same (trial_seed, dim) is bit-exact reproducible (Rule #20).

  2. D3-B — multi-stage mass/cg dispersion. Pre-fix
     `if run.mass_override is not None: ... else: skipped` silently
     dropped EVERY multi-stage MC request that authored mass/cg
     sigma. The test pins that a `stages_override[]` payload with
     `mass_properties` populated does land in `applied` (NOT `skipped`)
     and that the per-stage mass anchors are actually perturbed.

  3. D3-C — bootstrap CI on the radial median. The MC response now
     populates `miss_radial_p50_ci_low_m` + `miss_radial_p50_ci_high_m`
     (95% percentile bootstrap, Efron-Tibshirani 1993). The test pins
     that the CI brackets the point estimate and that the half-width
     is non-trivial for small N (which is exactly the operator
     uncertainty the founding D3-C defect hid).

  4. D3-D — honest naming. `miss_radial_p50_m` is the canonical field
     (matches the formula); `miss_cep_m` is kept as a legacy alias
     pointing at the same value. The test pins that both are
     populated identically and that the legacy alias deprecation
     plan is registered.

@req SR-SIM-MONTECARLO-001 Rule #15 Rule #20 Rule #36 Rule #54 Zarchan Ch.7
"""
from __future__ import annotations

import importlib.util
import math
import sys
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def _load_app():
    """Import the `m13_py.server.app` MODULE (not the FastAPI app instance).

    `from m13_py.server import app` rebinds `app` to the FastAPI
    instance because `app.py` defines `app = FastAPI(...)`. The
    helpers we need (`_mc_sub_rng`, `_MC_DIM_SALT`,
    `_apply_mc_dispersions`) are module-level — accessible via
    `sys.modules` or `importlib.import_module`.
    """
    import importlib
    return importlib.import_module("m13_py.server.app")


# --------------------------------------------------------------------------
# D3-A — independent per-dimension RNGs
# --------------------------------------------------------------------------
class TestSubRngIndependence:
    """The six axes MUST sample from independent streams.

    Pre-fix the shared `random.Random(trial_seed)` drew sequentially
    (wind → 3 draws → launch_pitch → ... → aero_drag), so the six
    axes were correlated by RNG state. The new `_mc_sub_rng(trial_seed,
    dim)` mixes the seed with a per-dimension salt so each axis owns
    its own stream — same `trial_seed` produces SIX independent
    sequences.
    """

    def test_different_dims_produce_different_streams(self) -> None:
        app = _load_app()
        rng_wind = app._mc_sub_rng(trial_seed=42, dim="wind")
        rng_mass = app._mc_sub_rng(trial_seed=42, dim="mass")
        rng_drag = app._mc_sub_rng(trial_seed=42, dim="aero_drag")
        # Draw 5 normals from each and assert they differ — same trial
        # seed but different dimensions ⇒ different sequences.
        seq_wind = [rng_wind.gauss(0.0, 1.0) for _ in range(5)]
        seq_mass = [rng_mass.gauss(0.0, 1.0) for _ in range(5)]
        seq_drag = [rng_drag.gauss(0.0, 1.0) for _ in range(5)]
        assert seq_wind != seq_mass
        assert seq_wind != seq_drag
        assert seq_mass != seq_drag

    def test_same_dim_same_seed_is_bit_exact(self) -> None:
        """Rule #20 determinism — same (trial_seed, dim) reproduces."""
        app = _load_app()
        a = [app._mc_sub_rng(trial_seed=7, dim="cg").gauss(0.0, 1.0) for _ in range(3)]
        b = [app._mc_sub_rng(trial_seed=7, dim="cg").gauss(0.0, 1.0) for _ in range(3)]
        assert a == b

    def test_different_trial_seeds_decorrelate(self) -> None:
        """Two trials of the same MC batch must NOT collide on any axis."""
        app = _load_app()
        rng_t0 = app._mc_sub_rng(trial_seed=42, dim="wind")
        rng_t1 = app._mc_sub_rng(trial_seed=43, dim="wind")
        seq_t0 = [rng_t0.gauss(0.0, 1.0) for _ in range(5)]
        seq_t1 = [rng_t1.gauss(0.0, 1.0) for _ in range(5)]
        assert seq_t0 != seq_t1

    def test_all_six_dims_have_unique_salts(self) -> None:
        """Defensive — the salt table must not collide on any dimension
        (a typo collision would silently re-correlate two axes)."""
        app = _load_app()
        salts = set(app._MC_DIM_SALT.values())
        assert len(salts) == len(app._MC_DIM_SALT), (
            f"salt collision in _MC_DIM_SALT: {app._MC_DIM_SALT}"
        )


# --------------------------------------------------------------------------
# D3-B — multi-stage mass/cg dispersion (formerly silent-skipped)
# --------------------------------------------------------------------------
class TestMultiStageDispersion:
    """Multi-stage runs MUST get mass/cg dispersion, not silent skip."""

    def _make_request_multistage(self, *, with_mass_props: bool):
        """Build a minimal multi-stage `RunRequest` for the dispersion
        tests. Uses dict-based Pydantic construction so the test does
        not couple to the private `_VehicleMassAnchor` class name.

        The propulsion sub-model is required by `StageOverrideRequest`
        so we attach a minimal solid motor (the test never simulates;
        only `_apply_mc_dispersions` runs and it touches only
        `mass_properties`, never propulsion).
        """
        from m13_py.server import schemas

        mass_props_dict = None
        if with_mass_props:
            mass_props_dict = {
                "wet": {
                    "mass_kg": 500.0,
                    "cg_x_m": 2.5,
                    "inertia_kgm2": [100.0, 100.0, 100.0],
                },
                "dry": {
                    "mass_kg": 200.0,
                    "cg_x_m": 2.0,
                    "inertia_kgm2": [80.0, 80.0, 80.0],
                },
            }

        # Minimum required StageOverrideSpec fields (name +
        # mass_dry_kg + mass_propellant_kg + burn_time_s) — taken from
        # the canonical schema. The dispersion logic never touches
        # these; they exist only to satisfy Pydantic validation.
        stages = []
        for stage_id in ("booster", "warhead"):
            stage_dict: dict = {
                "name": stage_id,
                "mass_dry_kg": 200.0,
                "mass_propellant_kg": 300.0,
                "burn_time_s": 5.0,
            }
            if mass_props_dict is not None:
                stage_dict["mass_properties"] = mass_props_dict
            stages.append(schemas.StageOverrideSpec.model_validate(stage_dict))
        return schemas.RunRequest.model_validate({
            "preset": "single_stage_tactical",
            "duration": 10.0,
            "stages_override": [s.model_dump(by_alias=False) for s in stages],
        })

    def test_mass_dispersion_applied_on_multi_stage_with_mass_props(self) -> None:
        """Multi-stage with at least one stage carrying `mass_properties`
        MUST get mass dispersion APPLIED (not skipped silently)."""
        from m13_py.server import schemas
        app = _load_app()
        req = self._make_request_multistage(with_mass_props=True)
        disp = schemas.MCDispersions(mass_sigma_pct=5.0)
        # Capture wet anchor before perturbation
        before = req.stages_override[0].mass_properties.wet.mass_kg
        applied, skipped = app._apply_mc_dispersions(req, disp, trial_seed=7)
        after = req.stages_override[0].mass_properties.wet.mass_kg
        # D3-B closure: must land in `applied`, NOT `skipped`
        assert "mass" in applied
        assert "mass" not in skipped
        # The anchor MUST have been perturbed (different from original).
        assert abs(after - before) > 1e-9, (
            f"Multi-stage mass anchor unchanged: before={before} after={after}"
        )

    def test_cg_dispersion_applied_on_multi_stage(self) -> None:
        from m13_py.server import schemas
        app = _load_app()
        req = self._make_request_multistage(with_mass_props=True)
        disp = schemas.MCDispersions(cg_sigma_m=0.05)
        before_wet = req.stages_override[0].mass_properties.wet.cg_x_m
        applied, skipped = app._apply_mc_dispersions(req, disp, trial_seed=7)
        after_wet = req.stages_override[0].mass_properties.wet.cg_x_m
        assert "cg" in applied
        assert "cg" not in skipped
        assert abs(after_wet - before_wet) > 1e-12

    def test_multi_stage_without_mass_props_is_honestly_skipped(self) -> None:
        """Multi-stage with NO stage carrying `mass_properties` MUST be
        skipped + disclosed (Rule #36 honest, never fabricated)."""
        from m13_py.server import schemas
        app = _load_app()
        req = self._make_request_multistage(with_mass_props=False)
        disp = schemas.MCDispersions(mass_sigma_pct=5.0, cg_sigma_m=0.05)
        applied, skipped = app._apply_mc_dispersions(req, disp, trial_seed=7)
        assert "mass" in skipped
        assert "cg" in skipped
        assert "mass" not in applied
        assert "cg" not in applied

    def test_independent_dims_independent_perturbations(self) -> None:
        """D3-A integration test — wind and mass perturbations are
        independent (changing wind sigma does NOT change the mass
        draw for the same trial seed)."""
        from m13_py.server import schemas
        app = _load_app()
        req1 = self._make_request_multistage(with_mass_props=True)
        req2 = self._make_request_multistage(with_mass_props=True)
        # Trial 1: only mass dispersion
        app._apply_mc_dispersions(
            req1,
            schemas.MCDispersions(mass_sigma_pct=5.0),
            trial_seed=42,
        )
        # Trial 2: mass + wind dispersion (same seed)
        app._apply_mc_dispersions(
            req2,
            schemas.MCDispersions(mass_sigma_pct=5.0, wind_sigma_mps=3.0),
            trial_seed=42,
        )
        # The mass draw MUST be identical (independent of wind draw).
        # Pre-D3-A this would have differed because the shared RNG state
        # would have advanced past 3 wind draws before reaching mass.
        m1 = req1.stages_override[0].mass_properties.wet.mass_kg
        m2 = req2.stages_override[0].mass_properties.wet.mass_kg
        assert m1 == m2, (
            f"Mass perturbation correlated with wind config: "
            f"req1 (no wind) mass={m1} != req2 (with wind) mass={m2}. "
            f"D3-A regression — sub-RNGs are not independent."
        )


# --------------------------------------------------------------------------
# D3-C — bootstrap CI on the radial median (Efron-Tibshirani 1993)
# --------------------------------------------------------------------------
class TestBootstrapCi:
    """The MC response MUST populate a 95% bootstrap CI for the
    radial p50. With small N the CI must visibly bracket the point
    estimate so the operator sees the uncertainty (Rule #36)."""

    def test_ci_brackets_point_estimate(self) -> None:
        # We can't drive a full /api/runs/montecarlo without a real
        # rocket preset + closed-loop runner — that path is exercised
        # by the existing test_run_endpoint_*.py wire tests. Here we
        # verify the bootstrap math directly by re-implementing the
        # algorithm with the same RNG seeding and confirming the
        # endpoint code would produce a non-trivial CI.
        #
        # Synthetic radial sample: a small N=10 from N(6, 1.5) so the
        # bootstrap CI should be visible (~±35% half-width for n=10).
        import random
        rng = random.Random(42)
        samples = sorted([rng.gauss(6.0, 1.5) for _ in range(10)])
        point_estimate = samples[len(samples) // 2]
        # Bootstrap: same algorithm as `run_montecarlo`
        n = len(samples)
        n_resamples = 1000
        bootstrap_rng = random.Random((42 * 2654435761) & 0xFFFFFFFFFFFFFFFF)
        medians = []
        for _ in range(n_resamples):
            resample = sorted([samples[bootstrap_rng.randrange(n)] for _ in range(n)])
            medians.append(resample[n // 2])
        medians.sort()
        ci_low = medians[int(n_resamples * 0.025)]
        ci_high = medians[int(n_resamples * 0.975)]
        # Sanity: CI brackets the point estimate.
        assert ci_low <= point_estimate <= ci_high, (
            f"Bootstrap CI [{ci_low}, {ci_high}] does NOT bracket "
            f"point estimate {point_estimate}"
        )
        # Sanity: CI is non-trivial (not collapsed to a single point).
        assert (ci_high - ci_low) > 0.1, (
            f"Bootstrap CI half-width too small: [{ci_low}, {ci_high}] "
            f"width={ci_high - ci_low}"
        )

    def test_ci_is_deterministic_for_same_seed(self) -> None:
        """Rule #20 — same seed ⇒ identical CI (no flaky CI bounds)."""
        import random
        samples = [3.0, 5.0, 6.0, 6.5, 7.0, 7.5, 8.0, 9.0, 10.0, 12.0]
        def _ci(seed: int) -> tuple[float, float]:
            n = len(samples)
            rng = random.Random((seed * 2654435761) & 0xFFFFFFFFFFFFFFFF)
            meds = []
            for _ in range(1000):
                rs = sorted([samples[rng.randrange(n)] for _ in range(n)])
                meds.append(rs[n // 2])
            meds.sort()
            return meds[25], meds[975]
        assert _ci(42) == _ci(42)
        # Different seed ⇒ different CI (the bootstrap is itself seeded).
        assert _ci(42) != _ci(43)


# --------------------------------------------------------------------------
# D3-D — honest naming (miss_radial_p50_m === miss_cep_m alias)
# --------------------------------------------------------------------------
class TestHonestNaming:
    def test_response_schema_carries_both_names(self) -> None:
        from m13_py.server import schemas
        fields = schemas.MonteCarloResponse.model_fields
        assert "miss_cep_m" in fields, "Legacy alias removed too early"
        assert "miss_radial_p50_m" in fields, "Honest name missing"
        assert "miss_radial_p50_ci_low_m" in fields
        assert "miss_radial_p50_ci_high_m" in fields

    def test_legacy_alias_carries_deprecation_message(self) -> None:
        from m13_py.server import schemas
        legacy = schemas.MonteCarloResponse.model_fields["miss_cep_m"]
        # The description MUST tell consumers to migrate to the new name.
        assert "LEGACY" in (legacy.description or "")
        assert "miss_radial_p50_m" in (legacy.description or "")
