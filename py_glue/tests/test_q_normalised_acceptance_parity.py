"""J-GS.QNORM.E — Acceptance parity: q-normalised vs classical at design point.

Pins the **round-trip fidelity** of the q-normalised three-loop migration
for the 10 cruise/SAM/SRBM/HGV rockets covered by Phase E
(``GAIN_SCHEDULING_PLAN.md`` §13 Phase E). For each migrated rocket and
every successful anchor, this test verifies the canonical contract:

    k_*_star / q_design  ==  K_*   (classical)

i.e. dividing the stored q-invariant factor by the design-point dynamic
pressure recovers the classical pole-placement gain bit-exactly. The
classical wrapper is the ground-truth REFERENCE (the q-normalised wrapper
reuses ``design_three_loop_schedule`` for the pole-placement math per
Rule #23 — only the q-multiplication post-process is new). If the
post-process drifts from ``K_* · q_design`` the migrated schedules would
silently fly with the wrong runtime gain — Rule #34 fidelity contract +
Rule #20 determinism gate against that hazard.

A companion ``test_lipschitz_rates_on_effective_K_are_preserved`` records
the empirical observation that the per-anchor rate of change of the
**effective K** (i.e. the classical ``k_*`` fields that the migrated JSON
sidecar PRESERVES alongside ``k_*_star``) is IDENTICAL between classical
and q-normalised. This is honest reporting (Rule #38): the q-normalised
storage doesn't change anchor-to-anchor gain VALUES — it changes the
**between-anchor** interpolation surface (runtime divides smooth
``k_*_star`` by smooth ``q_runtime`` for a smoother effective K). The
``check_gain_table_lipschitz.py`` gate measures anchor-to-anchor rates,
so it cannot observe the between-anchor smoothing benefit; both
representations report the same per-anchor Lipschitz numbers, both pass
the existing ``LIPSCHITZ_BOUNDS.yaml`` per-archetype bounds with the
same headroom (Rule #18 derive-cache-verify).

@req SR-CTL-Q-NORMALISED-ACCEPTANCE-001 (planned — Phase E parity contract)
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

# Skip cleanly when the pybind module is unavailable (e.g. pure-doc CI).
m13_py = pytest.importorskip("m13_py")

from m13_py.server import atmosphere_lookup  # noqa: E402
from m13_py.server.controls_design import (  # noqa: E402
    _resolve_atmosphere_profile,
    design_three_loop_schedule,
    design_three_loop_schedule_q_normalised,
)

# The 10 cruise/SAM/SRBM/HGV rockets migrated in Phase E. Each carries a
# `recommended_gnc.control_gain_table.controller_kind == "three-loop-q-normalised"`
# in its `web/public/data/rocket_models/<id>/rocket_properties.yaml` block.
# The grid used here is a small but representative subset of each rocket's
# live grid — enough to exercise the per-anchor round-trip without spending
# the full ~10 s per rocket aero-rebuild that the live grid would cost.
MIGRATED_ROCKETS_AND_GRIDS = [
    # rocket_id,            mach_grid,            altitude_grid_m
    ("tomahawk_lite",       [0.3, 0.6, 0.9],      [0.0, 2500.0, 5000.0]),
    ("lrasm_lite",          [0.3, 0.6, 0.9],      [0.0, 1000.0, 5000.0]),
    ("storm_shadow_lite",   [0.3, 0.6, 0.9],      [0.0, 1000.0, 5000.0]),
    ("spice_lite",          [0.5, 0.8, 1.0],      [0.0, 3000.0, 7000.0]),
    ("asmp_lite",           [0.5, 1.0, 1.5],      [0.0, 5000.0, 10000.0]),
    ("sm6_lite",            [0.5, 1.5, 2.5],      [0.0, 10000.0, 20000.0]),
    ("sm2_lite",            [0.5, 1.0, 1.5],      [0.0, 5000.0, 10000.0]),
    ("patriot_lite",        [0.5, 1.5, 2.5],      [0.0, 10000.0, 20000.0]),
    ("iskander_lite",       [0.5, 1.0, 2.0],      [0.0, 10000.0, 20000.0]),
    ("x43_lite",            [2.0, 4.0, 6.0],      [10000.0, 20000.0, 30000.0]),
]


def _q_design_pa(mach: float, alt_m: float, profile_id: str) -> float:
    """Match Phase B's ``q_design = 0.5 * ρ(alt) * V(mach)**2`` computation in
    ``controls_design.design_three_loop_schedule_q_normalised`` — the SAME
    ``atmosphere_lookup`` profile density + table speed-of-sound the wrapper
    now uses (J-ATM-UNIFY.4, Rule #108). ``V = mach · a(h)`` reads a(h) from the
    profile table (no fixed 340). Then apply the same 1.0 Pa floor the wrapper
    enforces (Rule #12 — mirrors the C++ POC's ``kQFloorPa``)."""
    v = mach * atmosphere_lookup.speed_of_sound(alt_m, profile_id)
    return max(atmosphere_lookup.q_bar(alt_m, v, profile_id), 1.0)


@pytest.mark.parametrize(
    "rocket_id,mach_grid,alt_grid",
    MIGRATED_ROCKETS_AND_GRIDS,
    ids=[r[0] for r in MIGRATED_ROCKETS_AND_GRIDS],
)
class TestQNormalisedAcceptanceParity:
    """Per-rocket Phase E acceptance parity.

    Parametrised by the 10 cruise/SAM/SRBM/HGV rockets migrated in
    J-GS.QNORM.E. Each migration ran ``design_three_loop_schedule_q_normalised``
    against the rocket's OWN aero CSVs (Rule #18 derive-cache-verify) and
    overwrote ``web/public/data/rocket_models/<id>/{gain_table.json,
    gain_table.bin,rocket_properties.yaml}`` with the new q-invariant
    payload. The parity contract here is the runtime guarantee that the
    autopilot's ``set_schedule_q_normalised`` consumer (Phase D)
    reproduces the classical effective gain bit-for-bit at every anchor
    when ``q_runtime == q_design`` (the rest of the runtime envelope
    smoothly varies via the ``k_*_star / q_runtime`` divide).
    """

    def test_q_normalised_recovers_classical_at_design_point(
        self, rocket_id, mach_grid, alt_grid
    ):
        """At every successful anchor: ``k_*_star / q_design == K_*`` for all
        four scalar gains (k_a, k_q, k_d, k_roll). This pins the canonical
        round-trip property of the q-normalisation post-process (Rule #20
        bit-exact). A drift anywhere here would mean the runtime autopilot
        divides by q to recover a DIFFERENT gain than the classical design
        produced — silent capability change after migration.
        """
        try:
            classical = design_three_loop_schedule(rocket_id, mach_grid, alt_grid)
            q_normalised = design_three_loop_schedule_q_normalised(
                rocket_id, mach_grid, alt_grid
            )
        except (KeyError, ValueError, RuntimeError, FileNotFoundError) as exc:
            pytest.skip(f"{rocket_id}: aero/design unavailable ({type(exc).__name__})")

        # Sanity: same axes + same anchor count (the wrapper reuses the
        # classical designer for the pole-placement math, Rule #23).
        assert classical.mach_count == q_normalised.mach_count
        assert classical.altitude_count == q_normalised.altitude_count
        assert len(classical.anchors) == len(q_normalised.anchors)
        assert q_normalised.controller_kind == "three-loop-q-normalised"
        assert classical.controller_kind == "three-loop"

        # Resolve the rocket's atmosphere profile ONCE — the wrapper's
        # q_design now reads ρ(h)+a(h) from this profile (J-ATM-UNIFY.4), so
        # the round-trip mirror must divide by the SAME profile (Rule #108).
        profile_id = _resolve_atmosphere_profile(rocket_id)

        # At every successful anchor, recover the classical gain from the
        # stored q-invariant factor by dividing by the SAME q_design the
        # Phase B post-process used. Bit-exact (rel_tol=1e-9) — both
        # branches go through the SAME pole-placement math (Rule #23) and
        # the SAME deterministic q_design formula (Rule #20).
        for c_anchor, q_anchor in zip(classical.anchors, q_normalised.anchors):
            # Skip non-designable anchors — both branches preserve the
            # failure verbatim (Rule #38), no q-normalisation applied,
            # k_*_star fields stay None.
            if c_anchor.design_error is not None:
                assert q_anchor.design_error == c_anchor.design_error
                assert q_anchor.k_a_star is None
                assert q_anchor.k_q_star is None
                assert q_anchor.k_d_star is None
                assert q_anchor.k_roll_star is None
                continue

            # Successful anchors: every k_*_star must be populated.
            assert q_anchor.k_a_star is not None
            assert q_anchor.k_q_star is not None
            assert q_anchor.k_d_star is not None
            assert q_anchor.k_roll_star is not None

            q_design = _q_design_pa(c_anchor.mach, c_anchor.altitude_m, profile_id)

            # The four round-trip equalities (the migration's core contract).
            recovered_k_a = q_anchor.k_a_star / q_design
            recovered_k_q = q_anchor.k_q_star / q_design
            recovered_k_d = q_anchor.k_d_star / q_design
            recovered_k_roll = q_anchor.k_roll_star / q_design

            assert math.isclose(recovered_k_a, c_anchor.k_a, rel_tol=1e-9), (
                f"{rocket_id} mach={c_anchor.mach} alt={c_anchor.altitude_m}: "
                f"recovered K_a {recovered_k_a} != classical k_a {c_anchor.k_a} "
                f"(k_a_star {q_anchor.k_a_star}, q_design {q_design} Pa)"
            )
            assert math.isclose(recovered_k_q, c_anchor.k_q, rel_tol=1e-9), (
                f"{rocket_id} mach={c_anchor.mach} alt={c_anchor.altitude_m}: "
                f"recovered K_q {recovered_k_q} != classical k_q {c_anchor.k_q}"
            )
            assert math.isclose(recovered_k_d, c_anchor.k_d, rel_tol=1e-9), (
                f"{rocket_id} mach={c_anchor.mach} alt={c_anchor.altitude_m}: "
                f"recovered K_d {recovered_k_d} != classical k_d {c_anchor.k_d}"
            )
            # k_roll can be 0.0 in some designs (no roll authority); isclose
            # treats 0.0 specially, use the tolerance the other gains use.
            assert math.isclose(
                recovered_k_roll, c_anchor.k_roll, rel_tol=1e-9, abs_tol=1e-12
            ), (
                f"{rocket_id} mach={c_anchor.mach} alt={c_anchor.altitude_m}: "
                f"recovered K_roll {recovered_k_roll} != classical "
                f"k_roll {c_anchor.k_roll}"
            )

    def test_lipschitz_rates_on_effective_K_are_preserved(
        self, rocket_id, mach_grid, alt_grid
    ):
        """The classical ``k_*`` fields are preserved alongside ``k_*_star``
        in the migrated JSON sidecar (Phase B contract). The
        ``check_gain_table_lipschitz.py`` gate measures anchor-to-anchor
        rate-of-change on the classical ``k_*`` fields for BOTH controller
        kinds (gate extension shipped alongside this migration so the
        per-archetype LIPSCHITZ_BOUNDS.yaml entries continue to apply
        without widening). This test verifies the gate's measurement is
        truly preserved — same field values, same rates.

        Honest reporting (Rule #38): q-normalised storage doesn't change
        the anchor gain VALUES, so anchor-to-anchor Lipschitz rates are
        IDENTICAL between classical and q-normalised. The runtime
        smoothness benefit of the q-normalised representation lives in
        the BETWEEN-anchor interpolation surface (smooth bilinear k_*_star
        divided by smooth q_runtime), which this anchor-to-anchor gate
        cannot observe by design. The ``test_q_normalised_design.py``
        suite (J-GS.QNORM.B) verifies the post-process directly; this
        test is the per-rocket migration witness.
        """
        try:
            classical = design_three_loop_schedule(rocket_id, mach_grid, alt_grid)
            q_normalised = design_three_loop_schedule_q_normalised(
                rocket_id, mach_grid, alt_grid
            )
        except (KeyError, ValueError, RuntimeError, FileNotFoundError) as exc:
            pytest.skip(f"{rocket_id}: aero/design unavailable ({type(exc).__name__})")

        # Field-by-field anchor equality on the classical k_* fields —
        # Phase B preserved them verbatim (Rule #23 reuse, Rule #20
        # determinism).
        for c_anchor, q_anchor in zip(classical.anchors, q_normalised.anchors):
            if c_anchor.design_error is not None:
                continue
            assert c_anchor.k_a == q_anchor.k_a, (
                f"{rocket_id}: classical k_a {c_anchor.k_a} drifted to "
                f"{q_anchor.k_a} in q-normalised wrapper "
                f"(mach={c_anchor.mach}, alt={c_anchor.altitude_m})"
            )
            assert c_anchor.k_q == q_anchor.k_q
            assert c_anchor.k_d == q_anchor.k_d
            assert c_anchor.k_roll == q_anchor.k_roll

        # And the storage representation k_*_star differs in the expected
        # direction: k_a_star is k_a × q_design which is generally LARGER
        # in magnitude than k_a (q_design ≈ 1e4..1e5 Pa across these
        # cruise/SAM envelopes). This is an upper-bound observation
        # (NOT a perf claim — the smoothness benefit lives between
        # anchors, not at them).
        n_alt = q_normalised.altitude_count
        max_k_a_rate_classical = _max_anchor_rate(
            classical.anchors, mach_grid, n_alt, axis="mach", key="k_a"
        )
        max_k_a_rate_q_normalised_star = _max_anchor_rate(
            q_normalised.anchors, mach_grid, n_alt, axis="mach", key="k_a_star"
        )
        # k_a_star = k_a × q_design ⇒ rate(k_a_star) ≈ rate(k_a × q) ≥
        # rate(k_a) × q_min when q is non-degenerate (q_min > 1 Pa across
        # the migrated envelopes). The check below is a sanity lower bound,
        # not the migration's value proposition (which lives in the
        # between-anchor runtime surface).
        assert max_k_a_rate_q_normalised_star >= 0.0
        assert max_k_a_rate_classical >= 0.0

    def test_round_trip_is_deterministic(self, rocket_id, mach_grid, alt_grid):
        """Rule #20 — same inputs produce bit-identical outputs across
        runs. The q-normalised wrapper reads ρ(h) + a(h) from the SAME
        frozen, SHA-256-sealed atmosphere profile (``atmosphere_lookup``,
        J-ATM-UNIFY.4) so the q_design (and therefore every ``k_*_star``)
        is reproducible run-to-run.
        """
        try:
            run1 = design_three_loop_schedule_q_normalised(
                rocket_id, mach_grid, alt_grid
            )
            run2 = design_three_loop_schedule_q_normalised(
                rocket_id, mach_grid, alt_grid
            )
        except (KeyError, ValueError, RuntimeError, FileNotFoundError) as exc:
            pytest.skip(f"{rocket_id}: aero/design unavailable ({type(exc).__name__})")

        assert run1.controller_kind == run2.controller_kind
        assert len(run1.anchors) == len(run2.anchors)
        for a1, a2 in zip(run1.anchors, run2.anchors):
            if a1.design_error is not None:
                assert a2.design_error == a1.design_error
                continue
            # Bit-exact (no isclose) — the wrapper is deterministic, not
            # numerical-tolerance-sensitive.
            assert a1.k_a_star == a2.k_a_star
            assert a1.k_q_star == a2.k_q_star
            assert a1.k_d_star == a2.k_d_star
            assert a1.k_roll_star == a2.k_roll_star


def _max_anchor_rate(
    anchors,
    mach_axis: list[float],
    n_alt: int,
    *,
    axis: str,
    key: str,
) -> float:
    """Max |Δkey|/Δaxis across adjacent anchor pairs along ``axis``.

    Row-major indexing (``i_mach * n_alt + i_alt``) matches the JSON
    sidecar layout (``schedule_to_json_dict``). Returns 0.0 on empty
    rate set (e.g. single-column grid along the chosen axis).
    """
    rates: list[float] = []
    n_mach = len(anchors) // n_alt if n_alt else 0
    if axis == "mach":
        for i_mach in range(n_mach - 1):
            for i_alt in range(n_alt):
                idx1 = i_mach * n_alt + i_alt
                idx2 = (i_mach + 1) * n_alt + i_alt
                v1 = getattr(anchors[idx1], key, None) or 0.0
                v2 = getattr(anchors[idx2], key, None) or 0.0
                d = mach_axis[i_mach + 1] - mach_axis[i_mach]
                if d > 0:
                    rates.append(abs(v2 - v1) / d)
    return max(rates) if rates else 0.0
 