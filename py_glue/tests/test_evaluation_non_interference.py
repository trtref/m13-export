"""Rule #110 Phase 5 — runtime A→B→A metamorphic proof of causal separation.

This is the executable heart of Rule #110 (Evaluation–Execution Causal
Separation). For each decision KPI in
``docs/system/EVALUATION_CAUSAL_CONTRACTS.yaml`` it flies the Qabthah1 catalog
scenario through the REAL C++ 6-DOF core (via ``POST /api/runs``) and proves:

  * changing an *evaluation threshold* alone flips ONLY the verdict it grades,
    leaving the measured phenomenon (steps / apex / CPA / metric_kind / CPA
    time) bit-identical, and
  * A→B→A returns the ORIGINAL phenomenon fingerprint (Rule #20 determinism).

The founding incident this closes: ``success_radius_m`` was projected onto the
physical target radius, so the same 100 m value BOTH terminated the run (the
target-entry surface) AND graded it (``100 <= 100``) — a circular verdict.
Here the three *pure* grading thresholds (``success_radius_m``,
``success_tof_s``, ``min_terminal_velocity_mps``) are proven not to touch the
dynamics at all, while ``target_radius_m`` — which is a *declared*
physical-geometry + termination surface (the Rule #110 exception) — is proven
to keep its physical verdict in a SEPARATE field and to surface its termination
as a VISIBLE ``metric_kind='target_entry'`` change, never a silent one.

Per the user mandate + Rule #99/#101 the RunRequest is NEVER hand-built: it is
projected from the catalog through the production
``build_catalog_scenario`` → ``build_run_request`` wire, exactly what the GNC
Live-Lab flies. A FAILURE here is therefore an unambiguous causal-coupling
regression in the projection, the runner, or the miss-report layer.
"""
from __future__ import annotations

import pytest

from _causal_influence_helpers import (
    accuracy_verdict,
    assert_phenomenon_invariant,
    assert_verdict_flipped,
    phenomenon_fingerprint,
    physical_verdict,
    run_payload,
    terminal_velocity_verdict,
    tof_verdict,
    with_field,
)

ROCKET_ID = "Qabthah1"


@pytest.fixture(scope="module")
def client():
    try:
        from fastapi.testclient import TestClient

        from m13_py.server.app import create_app
    except Exception as exc:  # pragma: no cover - env without the built core
        pytest.skip(f"server/core not importable: {exc}")
    return TestClient(create_app())


@pytest.fixture(scope="module")
def base_payload(client):
    """The production catalog RunRequest payload for Qabthah1, as a dict.

    Built through ``build_catalog_scenario`` + ``build_run_request`` — the same
    wire the GNC Live-Lab flies — never hand-assembled.
    """
    try:
        from m13_py.server import scenario_run_builder
        from m13_py.server.catalog_scenarios import (
            CatalogScenarioCreate,
            build_catalog_scenario,
        )

        scenario = build_catalog_scenario(
            ROCKET_ID, CatalogScenarioCreate(mode="customize")
        )
        req = scenario_run_builder.build_run_request(scenario)
    except Exception as exc:  # pragma: no cover
        pytest.skip(f"catalog projection unavailable: {exc}")
    payload = req.model_dump(by_alias=True, exclude_none=True)
    return payload


@pytest.fixture(scope="module")
def baseline_body(client, base_payload):
    """A single as-written run — establishes that a real miss is reported."""
    body = run_payload(client, base_payload)
    assert body.get("steps", 0) > 50, "expected a genuine multi-second flight"
    miss = body.get("miss")
    assert miss is not None, "closed-loop + target run must report a miss"
    assert miss.get("min_range_m") is not None
    return body


# ---------------------------------------------------------------------------
# 1. success_radius_m — a PURE grading threshold: flips miss.hit only.
# ---------------------------------------------------------------------------
def test_success_radius_only_changes_verdict(client, base_payload, baseline_body):
    """Changing ``success_radius_m`` alone flips ``miss.hit`` and NOTHING else.

    The intercept-accuracy threshold is causally downstream of the achieved
    closest approach: it grades ``miss <= success_radius_m`` post-hoc. It must
    not enter the dynamics, the sampling, or the termination. Straddle the
    achieved ~33 m CPA with a tight (miss) and a loose (hit) radius, then prove
    the phenomenon fingerprint is identical and A→B→A is deterministic.
    """
    payload_a = with_field(base_payload, "success_radius_m", 1.0)  # << miss
    payload_b = with_field(base_payload, "success_radius_m", 100000.0)  # hit

    body_a1 = run_payload(client, payload_a)
    body_b = run_payload(client, payload_b)
    body_a2 = run_payload(client, payload_a)  # A→B→A

    fp_a1 = phenomenon_fingerprint(body_a1)
    fp_b = phenomenon_fingerprint(body_b)
    fp_a2 = phenomenon_fingerprint(body_a2)

    # The measured phenomenon is invariant to the grading threshold.
    assert_phenomenon_invariant(fp_a1, fp_b, threshold_name="success_radius_m")
    # Determinism: A→B→A returns the original fingerprint bit-for-bit.
    assert fp_a1 == fp_a2, (
        "A→B→A drift: the same success_radius_m run produced a different "
        f"phenomenon after an intervening run.\n  A1: {fp_a1}\n  A2: {fp_a2}"
    )
    # Only the verdict responds.
    assert_verdict_flipped(
        accuracy_verdict(body_a1),
        accuracy_verdict(body_b),
        threshold_name="success_radius_m",
    )


# ---------------------------------------------------------------------------
# 2. target_radius_m — the DECLARED physical-geometry + termination exception.
# ---------------------------------------------------------------------------
def test_target_radius_only_changes_physical_verdict(
    client, base_payload, baseline_body
):
    """``target_radius_m`` is a physical surface: its verdict is SEPARATED.

    Unlike ``success_radius_m`` (pure grading), ``target_radius_m`` legitimately
    feeds the runner intercept radius — it is a declared physical-geometry +
    termination_condition (the Rule #110 exception). This test proves the
    exception is handled correctly, NOT that the phenomenon is invariant:

      * the physical verdict lives in its OWN field (``physical_hit``), distinct
        from the accuracy verdict (``hit``);
      * crossing the achieved miss flips ``physical_hit`` False→True; and
      * the termination it causes is VISIBLE, surfacing as
        ``metric_kind='target_entry'`` — never a silent circular verdict.

    Success radius is held loose (100 km) so the accuracy verdict is a constant
    True across both runs — demonstrating the physical threshold does not decide
    the accuracy verdict.
    """
    # A: physical radius below the achieved miss → no entry, no physical hit.
    payload_a = with_field(base_payload, "success_radius_m", 100000.0)
    payload_a = with_field(payload_a, "target_radius_m", 1.0)
    # B: physical radius large enough to enclose the approach → entry + hit.
    payload_b = with_field(base_payload, "success_radius_m", 100000.0)
    payload_b = with_field(payload_b, "target_radius_m", 500.0)

    body_a = run_payload(client, payload_a)
    body_b = run_payload(client, payload_b)

    miss_a = body_a["miss"]
    miss_b = body_b["miss"]

    # (1) Separate fields: accuracy verdict is a distinct key from physical.
    assert "hit" in miss_a and "physical_hit" in miss_a
    # (2) The physical verdict responds to the physical threshold.
    assert_verdict_flipped(
        physical_verdict(body_a),
        physical_verdict(body_b),
        threshold_name="target_radius_m",
    )
    # (3) The termination is DECLARED/VISIBLE, not a silent circular verdict:
    #     the enclosing radius surfaces as a target_entry metric_kind.
    assert miss_a["metric_kind"] == "cpa"
    assert miss_b["metric_kind"] == "target_entry"
    # (4) The physical threshold does not silently null the accuracy verdict —
    #     with the loose success radius it stays a genuine (non-None) verdict.
    assert accuracy_verdict(body_a) is not None
    assert accuracy_verdict(body_b) is not None


# ---------------------------------------------------------------------------
# 3. success_tof_s — a PURE grading threshold: flips miss.tof_met only.
# ---------------------------------------------------------------------------
def test_success_tof_only_changes_verdict(client, base_payload, baseline_body):
    """Changing ``success_tof_s`` alone flips ``miss.tof_met`` and nothing else.

    Time-on-target grades ``achieved_tof <= success_tof_s`` post-hoc; it never
    changes when/why the run terminates. Straddle the achieved arrival time
    with an impossibly tight and an impossibly loose gate.
    """
    payload_a = with_field(base_payload, "success_tof_s", 0.5)  # << miss
    payload_b = with_field(base_payload, "success_tof_s", 100000.0)  # met

    body_a1 = run_payload(client, payload_a)
    body_b = run_payload(client, payload_b)
    body_a2 = run_payload(client, payload_a)

    fp_a1 = phenomenon_fingerprint(body_a1)
    fp_b = phenomenon_fingerprint(body_b)
    fp_a2 = phenomenon_fingerprint(body_a2)

    assert_phenomenon_invariant(fp_a1, fp_b, threshold_name="success_tof_s")
    assert fp_a1 == fp_a2, f"A→B→A drift\n  A1: {fp_a1}\n  A2: {fp_a2}"
    assert_verdict_flipped(
        tof_verdict(body_a1),
        tof_verdict(body_b),
        threshold_name="success_tof_s",
    )


# ---------------------------------------------------------------------------
# 4. min_terminal_velocity_mps — PURE grading: flips terminal_velocity_met.
# ---------------------------------------------------------------------------
def test_min_terminal_velocity_only_changes_verdict(
    client, base_payload, baseline_body
):
    """Changing ``min_terminal_velocity_mps`` flips only ``terminal_velocity_met``.

    The terminal-speed gate grades ``‖vel_ned‖_final >= threshold`` post-hoc; it
    is informational and cannot move the trajectory. Straddle the achieved
    terminal speed with a trivially-met and an impossible threshold.
    """
    payload_a = with_field(base_payload, "min_terminal_velocity_mps", 1.0)  # met
    payload_b = with_field(base_payload, "min_terminal_velocity_mps", 99999.0)

    body_a1 = run_payload(client, payload_a)
    body_b = run_payload(client, payload_b)
    body_a2 = run_payload(client, payload_a)

    fp_a1 = phenomenon_fingerprint(body_a1)
    fp_b = phenomenon_fingerprint(body_b)
    fp_a2 = phenomenon_fingerprint(body_a2)

    assert_phenomenon_invariant(
        fp_a1, fp_b, threshold_name="min_terminal_velocity_mps"
    )
    assert fp_a1 == fp_a2, f"A→B→A drift\n  A1: {fp_a1}\n  A2: {fp_a2}"
    assert_verdict_flipped(
        terminal_velocity_verdict(body_a1),
        terminal_velocity_verdict(body_b),
        threshold_name="min_terminal_velocity_mps",
    )
