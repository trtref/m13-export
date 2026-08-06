"""J-ATM-UNIFY.0b — analytic-oracle accuracy test for the shipped isa_standard
profile.

The frozen ``isa_standard`` CSV is sampled on a 1 km geometric grid from 0 to
86 km (87 rows). AtmosphereModel then linearly interpolates *between* those
grid nodes at any altitude the flight code queries. This test proves that the
interpolated values stay within the accuracy budget the APPROXIMATION_REGISTRY
declares — using the analytic US-Std-1976 formula as the independent oracle,
NOT any value already inside the CSV.

Budget (matches ``docs/system/APPROXIMATION_REGISTRY.yaml`` — the single
declared bar):

  * density  ≤ 1.0 %   for h_geo <  50 km
  * density  ≤ 2.0 %   for h_geo ≥  50 km
  * speed_of_sound ≤ 0.5 %  everywhere in [0, 86 km]

Sampling density: every 250 m across [0, 86 000] m (345 samples). This lands
inside every 1 km interval at both edges + centre, so the true interpolation
worst-case (near cell midpoints) is exercised.

Why Rule #109 (``budget_validation_test``) needs THIS test: without an
analytic oracle the CSV can drift silently — the loader still parses, the SHA
still matches, and the "parity" test happily reproduces every node value the
CSV shipped. Only comparing to the model the CSV *claims* to represent
(US-Std-1976) catches a bad table.

@req SR-ENV-ATM-MSIS-002
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

import m13_py
from m13_py.server import presets as P

# The generator IS the oracle — its analytic ``_us_std_1976_state`` is the
# closed-form US-Std-1976 SSOT that also produced the CSV. Reusing it here is
# NOT circular: the CSV was written on a 1 km grid, this test samples at
# 250 m and compares the *interpolated* CSV value to the closed-form value —
# the interpolation error is what we are budgeting.
_REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO_ROOT / "tools" / "msis_atmosphere_generator"))
import generate as _isa  # noqa: E402  — after sys.path mutation


_ISA_TOP_M: float = 86000.0
_SAMPLE_STEP_M: float = 250.0

# Budgets — MUST match APPROXIMATION_REGISTRY entry `isa-standard-*` exactly.
_RHO_BUDGET_BELOW_50KM: float = 0.01   # 1.0 %
_RHO_BUDGET_ABOVE_50KM: float = 0.02   # 2.0 %
_SPEED_OF_SOUND_BUDGET: float = 0.005  # 0.5 %


def _relative_error(actual: float, oracle: float) -> float:
    """Symmetric relative error |a-o|/|o| — used because both quantities are
    strictly positive across the whole [0, 86 km] range."""
    return abs(actual - oracle) / abs(oracle)


def _iterate_sample_altitudes():
    """250 m grid from 0 to 86 000 m inclusive. Deterministic + fail-loud on
    empty output so a regression that shrinks the profile is caught here."""
    step = _SAMPLE_STEP_M
    n = int(round(_ISA_TOP_M / step))
    assert n >= 340, f"sample grid unexpectedly small: n={n}"
    for i in range(n + 1):
        yield float(i) * step


@pytest.fixture(scope="module")
def isa_model() -> "m13_py.atmosphere.AtmosphereModel":
    return P._atmosphere_from_profile("isa_standard")


def test_density_interpolation_within_registry_budget(isa_model):
    """Density on the shipped table ≤ 1 % (<50 km) / ≤ 2 % (≥50 km) vs
    analytic US-Std-1976 at any queried altitude."""
    worst_below = (0.0, 0.0)  # (h, rel_err)
    worst_above = (0.0, 0.0)
    for h in _iterate_sample_altitudes():
        table_rho = isa_model.get_properties(h).density
        _, _, oracle_rho, _ = _isa._us_std_1976_state(h)
        rel_err = _relative_error(table_rho, oracle_rho)
        if h < 50_000.0:
            if rel_err > worst_below[1]:
                worst_below = (h, rel_err)
        else:
            if rel_err > worst_above[1]:
                worst_above = (h, rel_err)

    assert worst_below[1] <= _RHO_BUDGET_BELOW_50KM, (
        f"ρ interpolation error {worst_below[1]:.4%} at h={worst_below[0]} m "
        f"exceeds budget {_RHO_BUDGET_BELOW_50KM:.2%} (<50 km band). "
        "APPROXIMATION_REGISTRY::isa-standard-density-below-50km is stale, "
        "OR the CSV grid was thinned below the accuracy budget."
    )
    assert worst_above[1] <= _RHO_BUDGET_ABOVE_50KM, (
        f"ρ interpolation error {worst_above[1]:.4%} at h={worst_above[0]} m "
        f"exceeds budget {_RHO_BUDGET_ABOVE_50KM:.2%} (≥50 km band)."
    )


def test_speed_of_sound_interpolation_within_registry_budget(isa_model):
    """Speed of sound on the shipped table ≤ 0.5 % vs analytic US-Std-1976."""
    worst = (0.0, 0.0)
    for h in _iterate_sample_altitudes():
        table_a = isa_model.get_properties(h).speed_of_sound
        _, _, _, oracle_a = _isa._us_std_1976_state(h)
        rel_err = _relative_error(table_a, oracle_a)
        if rel_err > worst[1]:
            worst = (h, rel_err)

    assert worst[1] <= _SPEED_OF_SOUND_BUDGET, (
        f"a interpolation error {worst[1]:.4%} at h={worst[0]} m exceeds "
        f"budget {_SPEED_OF_SOUND_BUDGET:.2%}."
    )


def test_grid_nodes_reproduce_analytic_within_float_noise(isa_model):
    """At every 1 km CSV node the interpolation collapses to the stored row,
    which was itself analytic-derived — so the residual is only the CSV
    round-trip float precision (< 1e-6 relative). This guards against the
    generator getting swapped for a different formula while the interpolation
    test still passes by luck."""
    NODE_TOLERANCE = 1.0e-6
    for h_km in range(0, 87):
        h = float(h_km * 1000)
        p = isa_model.get_properties(h)
        p_pa, t_k, rho, a_ms = _isa._us_std_1976_state(h)
        assert _relative_error(p.density, rho) < NODE_TOLERANCE, (
            f"node ρ mismatch at h={h} m: table={p.density} oracle={rho}"
        )
        assert _relative_error(p.speed_of_sound, a_ms) < NODE_TOLERANCE, (
            f"node a mismatch at h={h} m: table={p.speed_of_sound} "
            f"oracle={a_ms}"
        )
        assert _relative_error(p.temperature, t_k) < NODE_TOLERANCE, (
            f"node T mismatch at h={h} m: table={p.temperature} oracle={t_k}"
        )


# ---------------------------------------------------------------------------
# Loader hardening (0b.5) — reject '_'-prefixed profile IDs.
# The profile tree reserves the leading underscore for non-profile siblings
# (schema definitions under ``_schema/``, historical scratch profiles like
# ``_tmp_*``). The regenerate_atmosphere_index tool already excludes those from
# the sealed index (Rule #67); the loader now mirrors that exclusion so a
# caller cannot bypass the index by naming the folder directly.
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "bad_id",
    ["_schema", "_tmp_something", "_", "_isa_standard"],
)
def test_underscore_prefixed_profile_id_rejected(bad_id: str):
    from m13_py.server import presets as P

    with pytest.raises(P.AtmosphereProfileError, match="invalid"):
        P._atmosphere_from_profile(bad_id)
