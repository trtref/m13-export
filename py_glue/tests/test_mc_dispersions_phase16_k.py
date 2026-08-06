"""J-MC.15-PHASE16-K — Aero CN + CM multiplier dispersions (Tier 1).

Founded **2026-06-07** by J-MC.15-PHASE16-K — adds 2 new MC sigmas wired
through existing C++ AeroConfig.{CN,CM}_multiplier via 2 new RunRequest
fields cn_multiplier + cm_multiplier (defaults 1.0 ⇒ bit-exact baseline).

Phase 16 Tier 2 (cy_beta + cp_shift_m + Cl_p / Cm_q / Cn_r as a coupled
group + fin_effectiveness + magnus + base_drag) is deferred to
``MOCK_DEBT::mc-dispersion-aero-phase16-wider-sweep`` because those
need new C++ AeroConfig fields + apply paths beyond the existing
CN/CM multipliers.

Locks: envelope (Rule #32), any_active() arming, always-apply logic
(no override surface required — the multipliers are top-level RunRequest
fields with default 1.0), salt uniqueness (Rule #20 D3-A invariant),
and Pydantic acceptance of the new cn_multiplier / cm_multiplier fields.

@req SR-SIM-MONTECARLO-001 Rule #16 Rule #20 Rule #32 Rule #36
"""
from __future__ import annotations

import importlib

import pytest


def _load_app():
    return importlib.import_module("m13_py.server.app")


# ════════════════════════════════════════════════════════════════════════════
# RunRequest.cn_multiplier + cm_multiplier — new optional fields, default 1.0
# ════════════════════════════════════════════════════════════════════════════
class TestNewMultiplierFields:
    """The 2 new optional fields accept default 1.0 + clamp to envelope."""

    def test_run_request_accepts_default_one(self):
        from m13_py.server import schemas
        req = schemas.RunRequest.model_validate({
            "preset": "single_stage_tactical",
            "duration": 5.0,
        })
        assert req.cn_multiplier == 1.0
        assert req.cm_multiplier == 1.0

    def test_run_request_accepts_explicit_multipliers(self):
        from m13_py.server import schemas
        req = schemas.RunRequest.model_validate({
            "preset": "single_stage_tactical",
            "duration": 5.0,
            "cn_multiplier": 1.15,
            "cm_multiplier": 0.85,
        })
        assert req.cn_multiplier == 1.15
        assert req.cm_multiplier == 0.85

    @pytest.mark.parametrize("field,over", [
        ("cn_multiplier", 10.01),
        ("cn_multiplier", 0.099),
        ("cm_multiplier", 10.01),
        ("cm_multiplier", 0.099),
    ])
    def test_run_request_rejects_out_of_envelope(self, field, over):
        from m13_py.server import schemas
        from pydantic import ValidationError
        with pytest.raises(ValidationError):
            schemas.RunRequest.model_validate({
                "preset": "single_stage_tactical",
                "duration": 5.0,
                field: over,
            })


# ════════════════════════════════════════════════════════════════════════════
# MCDispersions — 2 new sigmas — envelope + any_active() + salt uniqueness
# ════════════════════════════════════════════════════════════════════════════
class TestEnvelopeValidation:
    @pytest.mark.parametrize("field,limit", [
        ("cn_alpha_sigma_pct", 30.0),
        ("cm_q_sigma_pct", 30.0),
    ])
    def test_accepts_at_upper_bound(self, field, limit):
        from m13_py.server.schemas import MCDispersions
        disp = MCDispersions(**{field: limit})
        assert getattr(disp, field) == limit

    @pytest.mark.parametrize("field,over", [
        ("cn_alpha_sigma_pct", 30.01),
        ("cm_q_sigma_pct", 30.01),
    ])
    def test_rejects_above_envelope(self, field, over):
        from m13_py.server.schemas import MCDispersions
        from pydantic import ValidationError
        with pytest.raises(ValidationError):
            MCDispersions(**{field: over})

    @pytest.mark.parametrize("field", [
        "cn_alpha_sigma_pct",
        "cm_q_sigma_pct",
    ])
    def test_rejects_negative(self, field):
        from m13_py.server.schemas import MCDispersions
        from pydantic import ValidationError
        with pytest.raises(ValidationError):
            MCDispersions(**{field: -0.001})

    @pytest.mark.parametrize("field,value", [
        ("cn_alpha_sigma_pct", 5.0),
        ("cm_q_sigma_pct", 5.0),
    ])
    def test_any_active_arms_holder(self, field, value):
        from m13_py.server.schemas import MCDispersions
        disp = MCDispersions(**{field: value})
        assert disp.any_active() is True


def test_phase16_k_dims_present_and_salts_unique():
    """Phase 16 K adds 2 dims (cn_alpha, cm_q). 13 + 4 + 2 = 19 total."""
    app = _load_app()
    phase16_k_dims = {"cn_alpha", "cm_q"}
    assert phase16_k_dims.issubset(set(app._MC_DIM_SALT.keys()))
    salts = list(app._MC_DIM_SALT.values())
    assert len(set(salts)) == len(salts), (
        f"salt collision: {app._MC_DIM_SALT}"
    )


# ════════════════════════════════════════════════════════════════════════════
# Apply logic — always-apply (no override surface required)
# ════════════════════════════════════════════════════════════════════════════
class TestApplyLogic:
    def _make_minimal_request(self):
        from m13_py.server import schemas
        return schemas.RunRequest.model_validate({
            "preset": "single_stage_tactical",
            "duration": 5.0,
        })

    def test_cn_alpha_perturbation_applies_always(self):
        from m13_py.server import schemas
        app = _load_app()
        req = self._make_minimal_request()
        before = req.cn_multiplier
        applied, _ = app._apply_mc_dispersions(
            req, schemas.MCDispersions(cn_alpha_sigma_pct=15.0), trial_seed=42
        )
        after = req.cn_multiplier
        assert "cn_alpha" in applied
        assert abs(after - before) > 1e-12

    def test_cm_q_perturbation_applies_always(self):
        from m13_py.server import schemas
        app = _load_app()
        req = self._make_minimal_request()
        before = req.cm_multiplier
        applied, _ = app._apply_mc_dispersions(
            req, schemas.MCDispersions(cm_q_sigma_pct=15.0), trial_seed=42
        )
        after = req.cm_multiplier
        assert "cm_q" in applied
        assert abs(after - before) > 1e-12

    def test_cn_alpha_perturbation_clamps_to_envelope(self):
        from m13_py.server import schemas
        app = _load_app()
        # Extreme sigma — perturbation factor clamped to ±50%, result
        # clamped to schema envelope [0.1, 10.0].
        for seed in range(30):
            req = self._make_minimal_request()
            app._apply_mc_dispersions(
                req, schemas.MCDispersions(cn_alpha_sigma_pct=30.0), trial_seed=seed
            )
            assert 0.1 <= req.cn_multiplier <= 10.0
            # Per-trial factor clamp ⇒ result stays within nominal±50%.
            assert 0.5 <= req.cn_multiplier <= 1.5

    def test_cm_q_perturbation_clamps_to_envelope(self):
        from m13_py.server import schemas
        app = _load_app()
        for seed in range(30):
            req = self._make_minimal_request()
            app._apply_mc_dispersions(
                req, schemas.MCDispersions(cm_q_sigma_pct=30.0), trial_seed=seed
            )
            assert 0.1 <= req.cm_multiplier <= 10.0
            assert 0.5 <= req.cm_multiplier <= 1.5

    def test_compounds_on_operator_authored_nominal(self):
        """If operator sets cn_multiplier=1.2 + MC perturbs, result compounds."""
        from m13_py.server import schemas
        app = _load_app()
        req = schemas.RunRequest.model_validate({
            "preset": "single_stage_tactical",
            "duration": 5.0,
            "cn_multiplier": 1.2,
        })
        before = req.cn_multiplier
        assert before == 1.2
        app._apply_mc_dispersions(
            req, schemas.MCDispersions(cn_alpha_sigma_pct=10.0), trial_seed=42
        )
        # Compound: 1.2 × (1 + N(0, 0.10)) → still around 1.2 but perturbed.
        after = req.cn_multiplier
        assert after != 1.2
        # Per-trial factor clamp ⇒ result in [1.2 × 0.5, 1.2 × 1.5] = [0.6, 1.8].
        assert 0.6 <= after <= 1.8


# ════════════════════════════════════════════════════════════════════════════
# Determinism + cross-correlation independence (Rule #20 D3-A)
# ════════════════════════════════════════════════════════════════════════════
class TestDeterminism:
    def test_same_seed_same_perturbation(self):
        from m13_py.server import schemas
        app = _load_app()
        disp = schemas.MCDispersions(
            cn_alpha_sigma_pct=15.0,
            cm_q_sigma_pct=15.0,
        )

        def _build():
            return schemas.RunRequest.model_validate({
                "preset": "single_stage_tactical",
                "duration": 5.0,
            })

        a, b = _build(), _build()
        app._apply_mc_dispersions(a, disp, trial_seed=777)
        app._apply_mc_dispersions(b, disp, trial_seed=777)
        assert a.cn_multiplier == b.cn_multiplier
        assert a.cm_multiplier == b.cm_multiplier

    def test_phase16_k_independent_of_phase15_phase17_ln(self):
        """Adding a Phase 16 K sigma must NOT alter wind sub-RNG output."""
        from m13_py.server import schemas
        app = _load_app()
        req1 = schemas.RunRequest.model_validate({
            "preset": "single_stage_tactical", "duration": 5.0,
        })
        app._apply_mc_dispersions(
            req1, schemas.MCDispersions(wind_sigma_mps=3.0), trial_seed=42
        )
        wind_only = list(req1.wind_ned)

        req2 = schemas.RunRequest.model_validate({
            "preset": "single_stage_tactical", "duration": 5.0,
        })
        app._apply_mc_dispersions(
            req2,
            schemas.MCDispersions(
                wind_sigma_mps=3.0,
                cn_alpha_sigma_pct=15.0,
                cm_q_sigma_pct=15.0,
            ),
            trial_seed=42,
        )
        assert wind_only == list(req2.wind_ned)
