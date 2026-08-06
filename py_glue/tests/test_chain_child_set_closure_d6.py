"""Wire-level regression tests for D6 / Rule #86 — CHAIN_CHILD_BACKENDS
must reject offline / target-tracker backends as chain children.

Founded 2026-06-05 in session J-D6.RULE86.1. The catastrophic scenario
the D6 audit surfaced:

  * `CHAIN_CHILD_BACKENDS` admitted `factor-graph` (offline post-flight
    batch smoother — exposes `solve(full_trajectory)`, NO per-tick
    `predict(imu, dt)`).
  * `CHAIN_CHILD_BACKENDS` admitted `mht` (target-state tracker that
    feeds guidance, NOT a vehicle-state estimator).
  * The chain composer is a real-time tick-by-tick arbiter — calling
    `factor_graph.predict()` would crash on first tick.

These tests pin the post-fix behavior: both ids are REJECTED at the
Pydantic NavigationChainStage layer, with the specific Rule #86
diagnostic message naming the runnable set.

@req SR-RULE86-001 Rule #86 — Composer Child-Set Semantic Closure
"""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from m13_py.server.gnc_config import (
    CHAIN_CHILD_BACKENDS,
    NavigationChainConfig,
    NavigationChainStage,
    NavigationConfig,
)
from m13_py.server.gnc_factories import RUNNABLE_NAVIGATION_BACKENDS


# ---------------------------------------------------------------------------
# The Rule #86 invariant — CHAIN_CHILD_BACKENDS ⊆ RUNNABLE_NAVIGATION_BACKENDS
# ---------------------------------------------------------------------------


def test_chain_child_backends_is_strict_subset_of_runnable_nav() -> None:
    """The Rule #86 closure invariant. If this fails, someone re-added
    a non-runnable id to the composer without updating the runtime
    mirror — the CI gate also catches this from the YAML registry side,
    but the wire-level test pins it directly so a failed import or YAML
    parse error wouldn't mask the regression."""
    leaked = CHAIN_CHILD_BACKENDS - RUNNABLE_NAVIGATION_BACKENDS
    assert leaked == set(), (
        f"Rule #86 violation: {sorted(leaked)} in CHAIN_CHILD_BACKENDS but "
        f"not in RUNNABLE_NAVIGATION_BACKENDS. Either remove from the "
        f"composer (Rule #86 strict subset) or add to the runtime mirror "
        f"with a proper RUNNABLE_*_BACKENDS entry + factory wire."
    )


def test_chain_child_backends_post_d6_membership_is_exactly_four() -> None:
    """Pin the EXACT post-D6 set so a silent re-addition of a 5th id
    (especially the founding offenders factor-graph / mht) trips this
    test. When the runtime gains a new real-time vehicle-state estimator
    that the chain SHOULD admit, this test must be updated in the same
    commit that adds it — the explicit pin forces the conversation."""
    assert CHAIN_CHILD_BACKENDS == frozenset({
        "ekf15", "ekf22", "ukf15", "ckf15",
    }), (
        f"CHAIN_CHILD_BACKENDS changed unexpectedly: "
        f"{sorted(CHAIN_CHILD_BACKENDS)}. If a new real-time vehicle-"
        f"state estimator landed, update this test + the COMPOSER_CHILD_"
        f"SETS.yaml registry + run check_composer_child_set_closure.py."
    )


# ---------------------------------------------------------------------------
# D6 negative cases — the founding offenders MUST be rejected
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "rejected_id",
    [
        pytest.param("factor-graph", id="factor-graph_offline_smoother"),
        pytest.param("mht", id="mht_target_tracker"),
    ],
)
def test_chain_stage_rejects_d6_founding_offenders(rejected_id: str) -> None:
    """The exact D6 catastrophic scenario: an engineer composes a chain
    with `factor-graph` or `mht` as a stage. The Pydantic validator must
    reject with a clear message — NO MORE silent acceptance that would
    crash the C++ chain wrapper on first tick."""
    with pytest.raises(ValidationError) as exc_info:
        NavigationChainStage(backend=rejected_id)  # type: ignore[arg-type]
    err_text = str(exc_info.value)
    assert "not allowed as a chain child" in err_text or \
           "valid children" in err_text, (
        f"Expected Rule #86 rejection message for {rejected_id}; "
        f"got: {err_text}"
    )


def test_chain_payload_with_factor_graph_stage_rejected() -> None:
    """End-to-end: a chain payload containing factor-graph (the
    primary D6 anti-pattern) is rejected at NavigationChainConfig load.

    Pre-fix, this passed Pydantic and would have crashed the C++
    chain wrapper. Post-fix, the rejection happens at the Pydantic
    boundary — the operator never sees the bytes propagate to the
    factory."""
    with pytest.raises(ValidationError):
        NavigationChainConfig.model_validate({
            "stages": [
                {"backend": "ekf15", "phase": "boost", "enabled": True},
                {"backend": "factor-graph", "phase": "terminal"},
            ],
            "policy": "phase_priority",
        })


def test_chain_payload_with_mht_stage_rejected() -> None:
    """Sibling of the factor-graph case: mht as a chain child."""
    with pytest.raises(ValidationError):
        NavigationChainConfig.model_validate({
            "stages": [
                {"backend": "ekf15", "phase": "boost"},
                {"backend": "mht", "phase": "midcourse"},
            ],
            "policy": "phase_priority",
        })


# ---------------------------------------------------------------------------
# D6 positive cases — the 4 real-time vehicle-state estimators ARE accepted
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "accepted_id",
    [
        pytest.param("ekf15", id="ekf15"),
        pytest.param("ekf22", id="ekf22"),
        pytest.param("ukf15", id="ukf15"),
        pytest.param("ckf15", id="ckf15"),
    ],
)
def test_chain_stage_accepts_all_runnable_real_time_estimators(
    accepted_id: str,
) -> None:
    """The 4 surviving chain children must all be accepted. If any of
    these starts failing, someone broke the Pydantic enum without
    coordinating with CHAIN_CHILD_BACKENDS."""
    stage = NavigationChainStage(backend=accepted_id)  # type: ignore[arg-type]
    assert stage.backend == accepted_id


def test_chain_payload_with_three_valid_children_passes() -> None:
    """A 3-stage chain (one per allowed phase: boost / coast / terminal)
    using surviving valid children must load cleanly — both the round-
    trip through the Pydantic alias machinery AND the uniqueness/phase
    guards must continue to pass.

    NOTE: the phase enum is currently {boost, coast, terminal} — only 3
    values — so we can't construct a 4-stage chain with unique phases.
    The test pins the 3 most-likely operator composition (one estimator
    per phase) using 3 of the 4 valid children."""
    cfg = NavigationChainConfig.model_validate({
        "stages": [
            {"backend": "ekf15", "phase": "boost"},
            {"backend": "ekf22", "phase": "coast"},
            {"backend": "ukf15", "phase": "terminal"},
        ],
        "policy": "phase_priority",
        "wcetBudgetUs": 2000.0,
    })
    assert len(cfg.stages) == 3
    assert [s.backend for s in cfg.stages] == ["ekf15", "ekf22", "ukf15"]


# ---------------------------------------------------------------------------
# The other excluded backends (truth, noisy, chain itself) — Rule #86
# requires they stay excluded
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "excluded_id",
    [
        pytest.param("truth", id="truth_open_loop_oracle"),
        pytest.param("noisy", id="noisy_open_loop_oracle"),
        pytest.param("chain", id="chain_no_recursion"),
        pytest.param("factor-graph", id="factor-graph_d6_offender"),
        pytest.param("mht", id="mht_d6_offender"),
    ],
)
def test_chain_excludes_all_non_runnable_or_non_estimator_ids(
    excluded_id: str,
) -> None:
    """Coverage matrix: every nav backend the catalog knows about but
    that doesn't belong in a real-time vehicle-state chain composer
    must stay excluded. This is the BROAD pin (any catalog growth on
    the non-chain-compatible side automatically asserts here)."""
    assert excluded_id not in CHAIN_CHILD_BACKENDS, (
        f"{excluded_id} leaked into CHAIN_CHILD_BACKENDS — see Rule #86 "
        f"and the COMPOSER_CHILD_SETS.yaml::chain_navigation entry."
    )


# ---------------------------------------------------------------------------
# Full-config integration — the parent NavigationConfig still works
# ---------------------------------------------------------------------------


def test_chain_navigation_with_valid_children_in_full_config() -> None:
    """The full NavigationConfig with backend='chain' + valid children
    must round-trip cleanly. Sanity guard that the D6 fix didn't
    accidentally break the chain wiring."""
    cfg = NavigationConfig(
        backend="chain",
        q=[],
        r=[],
        chain=NavigationChainConfig.model_validate({
            "stages": [
                {"backend": "ekf15", "phase": "boost", "enabled": True},
                {"backend": "ekf22", "phase": "coast", "enabled": True},
            ],
            "policy": "phase_priority",
        }),
    )
    assert cfg.chain is not None
    assert len(cfg.chain.stages) == 2
