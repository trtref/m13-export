#!/usr/bin/env bash
# tools/local_ci.sh — local CI runner (scaffold landed by J-WEP Phase 4).
#
# Authority: PLANS/LAUNCHER_AND_SYSTEM_GAPS/02_WASM_EMBIND_PARITY.md §Phase-4
# Memory:    [[local-ci-and-gate-map]]
#
# Reproduces the strict gates the GitHub workflow (.github/workflows/
# test.yml) enforces, scoped to ones that run cheaply from a fresh
# checkout without a C++/WASM build (the build steps stay in the
# workflow only — running them locally requires Eigen + Emscripten +
# ninja and is too slow for every commit).
#
# Add new gates here with a clear `--- TAG ---` header so a reader can
# tell at a glance what each one protects. Run with:
#
#   tools/local_ci.sh             # all gates
#   tools/local_ci.sh --binding   # only binding-parity (fast loop)
#
# Exit non-zero on the first failure (set -e). Each gate prints its own
# header so a failure is easy to attribute.

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

SELECTED="${1:-all}"

run_binding_parity() {
  echo "─── [tools/local_ci.sh] binding parity (J-WEP) ─────────────────────"
  python3 tools/check_binding_parity.py --check
}

run_binding_parity_unit_test() {
  echo "─── [tools/local_ci.sh] binding-parity unit test (Rule #59) ────────"
  python3 -m pytest tools/tests/test_check_binding_parity.py -q --tb=short
}

run_gate_test_semantic_contract() {
  echo "─── [tools/local_ci.sh] Rule #59 semantic gate-test contract ───────"
  python3 tools/check_gate_test_coverage.py --run-tests
}

run_mock_debt_registry() {
  echo "─── [tools/local_ci.sh] Rule #7/#62 sharded MOCK_DEBT registry ─────"
  python3 tools/check_mock_debt_registry.py --check
  python3 -m pytest tools/tests/test_check_mock_debt_registry.py -q --tb=short
}

run_rule58_outcome_integrity() {
  echo "─── [tools/local_ci.sh] Rule #58 outcome lifecycle ────────────────"
  python3 tools/check_rule_system_audit_outcomes.py --check
  python3 -m pytest \
    tools/tests/test_check_rule_system_audit_outcomes.py \
    -q --tb=short
}

run_replacement_closure() {
  echo "─── [tools/local_ci.sh] Rule #120 replacement closure ─────────────"
  python3 tools/check_replacement_closure.py --check
  python3 -m pytest tools/tests/test_check_replacement_closure.py -q --tb=short
}

run_metrics_consumer_reach() {
  echo "─── [tools/local_ci.sh] metrics consumer reach (J-MOC Phase 6 strict) ─"
  python3 tools/check_metrics_consumer_reach.py --strict
}

run_metrics_consumer_reach_unit_test() {
  echo "─── [tools/local_ci.sh] metrics consumer reach unit test ───────────"
  python3 -m pytest tools/tests/test_check_metrics_consumer_reach.py -q --tb=short
}

run_orphan_ratchet() {
  echo "─── [tools/local_ci.sh] ui_orphan ratchet (J-SRH Phase 4) ──────────"
  python3 tools/check_orphan_ratchet.py --check
}

run_orphan_ratchet_unit_test() {
  echo "─── [tools/local_ci.sh] ui_orphan ratchet unit test ────────────────"
  python3 -m pytest tools/tests/test_check_orphan_ratchet.py -q --tb=short
}

run_ui_control_effects() {
  echo "─── [tools/local_ci.sh] UI control inventory/effect/reach ratchets ─"
  node tools/build_ui_control_inventory.mjs --check
  python3 tools/classify_ui_control_effects.py --check
  python3 tools/build_ui_control_structural_reach.py --check
  python3 tools/check_ui_control_structural_reach.py --ratchet
  python3 tools/build_ui_control_behavioral_correctness.py --check
  python3 tools/check_ui_control_behavioral_correctness.py --ratchet
  python3 tools/check_ui_control_effects.py \
    --inventory docs/system/UI_CONTROL_INVENTORY.generated.yaml \
    --ratchet
  python3 -m pytest \
    tools/tests/test_check_ui_control_effects.py \
    tools/tests/test_classify_ui_control_effects.py \
    tools/tests/test_build_ui_control_structural_reach.py \
    tools/tests/test_check_ui_control_structural_reach.py \
    tools/tests/test_build_ui_control_behavioral_correctness.py \
    tools/tests/test_check_ui_control_behavioral_correctness.py \
    -q --tb=short
  (cd web && node --test scripts/build-ui-control-inventory.test.mjs)
}

run_fault_observable_map() {
  echo "─── [tools/local_ci.sh] fault × observable map (J-CPG Phase 4) ────"
  python3 tools/check_fault_observable_map.py --check
}

run_fault_observable_map_unit_test() {
  echo "─── [tools/local_ci.sh] fault × observable map unit test ──────────"
  python3 -m pytest tools/tests/test_check_fault_observable_map.py -q --tb=short
}

run_visual_clamp_ratchet() {
  echo "─── [tools/local_ci.sh] visual-clamp ratchet (J-LPL Phase 5 STATIC) ─"
  python3 tools/check_visual_clamp_ratchet.py --check
}

run_visual_clamp_ratchet_unit_test() {
  echo "─── [tools/local_ci.sh] visual-clamp ratchet unit test ────────────"
  python3 -m pytest tools/tests/test_check_visual_clamp_ratchet.py -q --tb=short
}

run_exact_ratchet_contract_tests() {
  echo "─── [tools/local_ci.sh] exact-ratchet contract + migration tests ──"
  python3 -m pytest \
    tools/tests/test_exact_identity_ratchet.py \
    tools/tests/test_migrate_local_ratchets_v1_to_v2.py \
    -q --tb=short
}

run_envelope_coverage() {
  echo "─── [tools/local_ci.sh] launcher envelope coverage (J-LPL Phase 5 VISUAL) ─"
  # Per-field coverage = (clamp_hi - clamp_lo) / (schema_le - schema_ge).
  # Monotonic NON-DECREASE vs the baseline in
  # docs/system/LAUNCHER_ENVELOPE_COVERAGE_BASELINE.yaml — a PR widening
  # a clamp must bump the matching value (Rule #85 trajectory gate).
  python3 tools/check_launcher_envelope_coverage.py --check
}

run_controller_convergence() {
  echo "─── [tools/local_ci.sh] controller-backend convergence (J-CPG Phase 3) ─"
  # Gate 3: every plug-able controller converges on the benign reference;
  # documented-divergent backends are strict-xfail (~60s — closed-loop sims).
  python3 -m pytest tests/parity/test_controller_backend_convergence.py -q --tb=short
}

run_launcher_parity() {
  echo "─── [tools/local_ci.sh] launcher × controller parity (J-CPG Phase 1) ──"
  # Gate 1: per-archetype apogee band on the Qabthah1 benign reference. Catches
  # the structural regression where attach_launcher disconnection would collapse
  # every non-free_body archetype onto the free_body baseline. Single-controller
  # (three-loop) by design — see LAUNCHER_PARITY_ENVELOPES.yaml header for
  # the "no ultracode" re-scope provenance. ~10 sims, ~20s.
  python3 -m pytest tests/parity/test_launcher_parity_matrix.py -q --tb=short
}

run_runtime_reachability() {
  echo "─── [tools/local_ci.sh] runtime reachability strict (J-CPG Phase 5) ─"
  # Rule #16: every UI_RUNTIME_REACH entry resolves to a real ui_location /
  # runtime_consumer / e2e_test file and has a valid status. --strict (tracked-
  # or-bust, J-CPG Phase 5) additionally fails on any incomplete-reach entry
  # (wired_partial / ui_orphan / backend_orphan / planned) that lacks a valid
  # MOCK_DEBT tracker — so the gate enforces both "no drift" AND "every
  # incomplete reach is honestly registered" (Rule #16 option-c).
  python3 tools/check_runtime_reachability.py --strict
}

run_runtime_reachability_unit_test() {
  echo "─── [tools/local_ci.sh] runtime reachability gate unit test ────────"
  PYTHONPATH="$ROOT" python3 -m pytest py_glue/tests/test_check_runtime_reachability.py -q --tb=short
}

run_gnc_oos_honesty() {
  echo "─── [tools/local_ci.sh] GNC-card deferral honesty (J-OOSC Phase 6) ─"
  python3 tools/check_no_out_of_scope_in_gnc_cards.py
}

run_gnc_oos_honesty_unit_test() {
  echo "─── [tools/local_ci.sh] GNC deferral-honesty gate unit test ────────"
  PYTHONPATH="$ROOT" python3 -m pytest py_glue/tests/test_check_no_out_of_scope_in_gnc_cards.py -q --tb=short
}

run_frg_roll_sign_default() {
  echo "─── [tools/local_ci.sh] FRG roll-sign fallback purge (J-FRG-PRE-P0A) ─"
  python3 tools/check_no_roll_sign_default.py
}

run_frg_roll_sign_default_unit_test() {
  echo "─── [tools/local_ci.sh] FRG roll-sign gate unit test ────────────────"
  PYTHONPATH="$ROOT" python3 -m pytest tools/tests/test_check_no_roll_sign_default.py -q --tb=short
}

case "$SELECTED" in
  all)
    run_mock_debt_registry
    run_rule58_outcome_integrity
    run_replacement_closure
    run_gate_test_semantic_contract
    run_binding_parity
    run_binding_parity_unit_test
    run_metrics_consumer_reach
    run_metrics_consumer_reach_unit_test
    run_orphan_ratchet
    run_orphan_ratchet_unit_test
    run_ui_control_effects
    run_fault_observable_map
    run_fault_observable_map_unit_test
    run_visual_clamp_ratchet
    run_visual_clamp_ratchet_unit_test
    run_exact_ratchet_contract_tests
    run_envelope_coverage
    run_controller_convergence
    run_launcher_parity
    run_runtime_reachability
    run_runtime_reachability_unit_test
    run_gnc_oos_honesty
    run_gnc_oos_honesty_unit_test
    run_frg_roll_sign_default
    run_frg_roll_sign_default_unit_test
    ;;
  --gate-tests|gate-tests|--rule59|rule59)
    run_gate_test_semantic_contract
    ;;
  --mock-debt|mock-debt|--registry|registry)
    run_mock_debt_registry
    ;;
  --rule58|rule58|--audit-outcomes|audit-outcomes)
    run_rule58_outcome_integrity
    ;;
  --replacement|replacement|--rule120|rule120)
    run_replacement_closure
    ;;
  --binding|binding)
    run_binding_parity
    run_binding_parity_unit_test
    ;;
  --metrics|metrics)
    run_metrics_consumer_reach
    run_metrics_consumer_reach_unit_test
    ;;
  --orphan|orphan|--ratchet|ratchet)
    run_orphan_ratchet
    run_orphan_ratchet_unit_test
    run_exact_ratchet_contract_tests
    ;;
  --ui-controls|ui-controls|--control-effects|control-effects)
    run_ui_control_effects
    ;;
  --fault|fault|--observable|observable)
    run_fault_observable_map
    run_fault_observable_map_unit_test
    ;;
  --clamp|clamp|--visual|visual)
    run_visual_clamp_ratchet
    run_visual_clamp_ratchet_unit_test
    run_exact_ratchet_contract_tests
    ;;
  --envelope|envelope|--coverage|coverage)
    run_envelope_coverage
    ;;
  --convergence|convergence|--controller|controller)
    run_controller_convergence
    ;;
  --parity|parity|--launcher|launcher)
    run_launcher_parity
    ;;
  --reach|reach|--reachability|reachability)
    run_runtime_reachability
    run_runtime_reachability_unit_test
    ;;
  --gnc-oos|gnc-oos|--oosc|oosc)
    run_gnc_oos_honesty
    run_gnc_oos_honesty_unit_test
    ;;
  --frg-roll-sign|frg-roll-sign|--roll-sign|roll-sign)
    run_frg_roll_sign_default
    run_frg_roll_sign_default_unit_test
    ;;
  *)
    echo "usage: $0 [all|--rule58|--rule120|--mock-debt|--gate-tests|--binding|--metrics|--orphan|--ui-controls|--fault|--clamp|--envelope|--convergence|--parity|--reach|--gnc-oos|--frg-roll-sign]" >&2
    exit 2
    ;;
esac

echo "─── [tools/local_ci.sh] OK ─────────────────────────────────────────"
