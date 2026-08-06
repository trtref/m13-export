"""J-D5.PN-GAIN.1 — Strict-floor regression suite for the PN/APN gain bound.

The pre-fix state (founded D5 by the operator's audit, 2026-06-05):

    # Floor 2.0: PN convergence requires N′ > 2 ...
    pn_gain: float = Field(default=4.0, ge=2.0, le=10.0, ...)
                                        ^^^^^^^
                                        comment says STRICT > 2, but
                                        ge=2.0 admits the boundary value

The comment was the math (Zarchan Ch.6 — the homing-loop characteristic
polynomial gains a positive real root at N = 2 exactly, so the loop
oscillates and never converges to the target). The constraint operator
was inclusive (`ge`), so an operator hand-writing a draft via curl /
notebook (bypassing the wizard's slider clamp) could set ``pn_gain = 2.0``
exactly and the schema would accept it — producing huge miss distance at
run time with no upstream gate to catch the non-convergent value.

The fix (J-D5.PN-GAIN.1) tightened 4 places to mirror the math:

  1. ``schemas.GuidanceParams.pn_gain``  : ``ge=2.0`` → ``gt=2.0``    (run-wire)
  2. ``gnc_config.GuidanceConfig.pn_gain``: ``ge=2.0`` → ``gt=2.0``    (persist)
  3. ``gnc_config.TuningConfig.pn_gain``  : ``ge=2.0`` → ``gt=2.0``    (tuning page)
  4. ``MDB.yaml::{pn,apn}_gain_n.range``  : ``[1.0, 10.0]`` → ``[2.1, 10.0]``
                                            (parameter store / hot-reload)

Plus the frontend pair (locked by the vitest sweep, not by Python):

  5. ``Page36Tuning.vue`` slider          : ``min: 1`` → ``min: 2.1``
  6. ``Page33Guidance.vue::setPnGain``    : ``Math.max(2, ...)`` → ``Math.max(2.1, ...)``

Provenance update (J-D2.TUNING-DELETE, 2026-06-19): items 3 and 5 above
were SUBSEQUENTLY DELETED. ``TuningConfig`` was a dead parallel
representation of the PN gain (its only live tie was a cross-section
consistency validator forcing ``guidance.pn_gain == tuning.pn_gain``) and
``Page36Tuning.vue`` was retired into the Live Lab cards (J-GNC-LIVE-LAB.
FLIGHT-PARAMS, 2026-06-16) with its duplicate gain sliders dropped. The
strict ``gt=2.0`` floor now lives in the TWO surviving Python schemas
(items 1 + 2) — this suite's cross-schema test therefore asserts agreement
across those two, not three.

This file locks the 4 Python tightenings symmetrically (sibling per-schema
``test_pn_gain_equal_two_rejected*`` lives next to each schema's existing
bounds tests, e.g. ``test_gnc_param_schemas.py`` + ``test_gnc_config.py``;
this file is the cross-schema regression suite that proves the fix lands
in EVERY schema, not just one — Rule #14 invariant).

@req SR-RULE14-001  Cross-language / cross-schema bound parity.
@req SR-RULE32-001  Physical-envelope discipline (matches the math).
@req J-D5.PN-GAIN.1 (2026-06-05) — D5 catastrophic scenario closure.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

from m13_py.mdb.parameters_generated import PARAMETERS  # noqa: E402
from m13_py.server.gnc_config import GuidanceConfig  # noqa: E402
from m13_py.server.gnc_config import default_guidance  # noqa: E402
from m13_py.server.schemas import GuidanceParams  # noqa: E402


# ---------------------------------------------------------------------------
# 1. Run-wire schema — GuidanceParams.pn_gain (the schema the simulator
#    consumes; the operator's payload to /api/runs).
# ---------------------------------------------------------------------------


def test_guidance_params_pn_gain_rejects_two_exact_d5_regression() -> None:
    """N = 2.0 exactly is the Zarchan Ch.6 forbidden boundary — pre-fix
    accepted, post-fix rejected. The strict floor is `gt=2.0`."""
    with pytest.raises(ValidationError):
        GuidanceParams(pn_gain=2.0)


def test_guidance_params_pn_gain_accepts_two_point_one() -> None:
    """The first sane value above the strict floor (matches the slider
    step=0.1 grid). 2.1 > 2.0 so `gt=2.0` admits it."""
    p = GuidanceParams(pn_gain=2.1)
    assert p.pn_gain == pytest.approx(2.1)


def test_guidance_params_pn_gain_rejects_below_two() -> None:
    """A safety belt: every value strictly below 2 stays rejected."""
    for n in (1.0, 1.5, 1.9, 1.99):
        with pytest.raises(ValidationError):
            GuidanceParams(pn_gain=n)


# ---------------------------------------------------------------------------
# 2. Persist schema — GuidanceConfig.pn_gain (the wizard's persist payload;
#    the bytes that get Ed25519-signed at sign-off).
# ---------------------------------------------------------------------------


def test_guidance_config_pn_gain_rejects_two_exact_d5_regression() -> None:
    """Mirror of the run-wire reject — Rule #14 invariant: the persist
    schema must NEVER accept a value the run-wire rejects."""
    with pytest.raises(ValidationError):
        GuidanceConfig(per_phase=default_guidance().per_phase, pn_gain=2.0)


def test_guidance_config_pn_gain_accepts_two_point_one() -> None:
    cfg = GuidanceConfig(per_phase=default_guidance().per_phase, pn_gain=2.1)
    assert cfg.pn_gain == pytest.approx(2.1)


# ---------------------------------------------------------------------------
# 3. Tuning schema — REMOVED (J-D2.TUNING-DELETE). `TuningConfig.pn_gain` was
#    a redundant third mirror; the schema was deleted root-and-branch. The
#    strict floor now lives solely on the run-wire + persist schemas below.
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# 4. MDB parameter store — pn_gain_n + apn_gain_n.range (the parameter
#    hot-reload pipeline; the bound the wizard's Page 3.6 slider mirrors).
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("param_id", ["pn_gain_n", "apn_gain_n"])
def test_mdb_pn_apn_lower_bound_is_strict_above_two(param_id: str) -> None:
    """The MDB range is inclusive by schema, so the strict inequality
    `N > 2` is encoded as `range = (2.1, 10.0)` — one slider step above
    the forbidden boundary. Locks the inclusive→strict transition."""
    meta = PARAMETERS[param_id]
    assert meta.range is not None, f"{param_id} must declare a range"
    low, high = meta.range
    assert low > 2.0, (
        f"{param_id} lower bound {low} must be > 2.0 strictly (Zarchan "
        f"Ch.6: PN/APN convergence requires N > 2). Pre-J-D5.PN-GAIN.1 "
        f"the bound was 1.0 — the parameter store admitted non-convergent "
        f"values the wizard's Stage 3.6 slider could dial in. Fix: bumped "
        f"to 2.1 in MDB.yaml + regenerated."
    )
    assert high == pytest.approx(10.0), (
        f"{param_id} upper bound stays at 10 (Zarchan: practical airframe "
        f"saturation; ceiling unchanged by D5)"
    )


# ---------------------------------------------------------------------------
# 5. Cross-schema symmetry — the 2 Pydantic schemas must agree on the floor
#    exactly. Drift between them was the pre-J-R7.RULE84 dispatch hazard.
#    (Was 3 schemas; `TuningConfig` removed in J-D2.TUNING-DELETE.)
# ---------------------------------------------------------------------------


def test_pn_gain_schemas_agree_on_strict_floor_two() -> None:
    """Rule #14 / Rule #84 sibling — the run-wire (`GuidanceParams`) and the
    persist (`GuidanceConfig`) must share the same strict floor. Trip wire
    for any future schema that gets added with an inconsistent bound."""
    # Each schema rejects 2.0 exactly.
    with pytest.raises(ValidationError):
        GuidanceParams(pn_gain=2.0)
    with pytest.raises(ValidationError):
        GuidanceConfig(per_phase=default_guidance().per_phase, pn_gain=2.0)

    # Each schema accepts 2.1.
    assert GuidanceParams(pn_gain=2.1).pn_gain == pytest.approx(2.1)
    assert GuidanceConfig(
        per_phase=default_guidance().per_phase, pn_gain=2.1
    ).pn_gain == pytest.approx(2.1)


# ---------------------------------------------------------------------------
# 6. Default safety — every schema's default (4.0) lands inside the new
#    strict floor with comfortable margin (Zarchan Ch.6 sweet spot 3-5).
# ---------------------------------------------------------------------------


def test_pn_gain_defaults_are_safely_above_strict_floor() -> None:
    """The legacy default of 4.0 stays valid post-D5 (4.0 > 2.0 by a
    healthy margin). If anyone bumps the default, this test forces them
    to consciously land it inside the new strict floor."""
    gp = GuidanceParams()
    assert gp.pn_gain is None  # default is None (factory uses C++ default)

    gc = GuidanceConfig(per_phase=default_guidance().per_phase)
    assert gc.pn_gain == pytest.approx(4.0)
    assert gc.pn_gain > 2.0  # strict floor


def test_mdb_pn_apn_lower_bounds_match_strict_floor_exactly() -> None:
    """The MDB schema is inclusive by design (no `gt` flag) — the strict
    inequality `N > 2` is encoded as `range[0] = 2.1` (one slider step
    above the forbidden boundary). Pins the encoding so future regen
    work that bumps the MDB lower bound back to 2.0 / 1.5 / 1.0 fails."""
    for param_id in ("pn_gain_n", "apn_gain_n"):
        meta = PARAMETERS[param_id]
        assert meta.range is not None
        low, _high = meta.range
        assert low == pytest.approx(2.1), (
            f"{param_id} lower bound must be exactly 2.1 (one slider step "
            f"above the strict `N > 2` floor); got {low}. See "
            f"docs/system/MDB.yaml + the J-D5.PN-GAIN.1 closure note for "
            f"the encoding rationale."
        )
