"""
J-RAG Phase 1 — risk aggregator model tests.

Table-driven across signal combinations. Verifies:
  * Monotonicity (worse input → worse or equal severity per signal).
  * Determinism (same inputs → same assessment_hash).
  * Aggregation rule (risk_index = max(per_signal)).
  * Recommendation thresholds (GO < 25, CONDITIONAL 25–59, NO-GO ≥ 60).
  * Happy-path all-green → GO + index 0.
  * Single NO-GO → index driven by that signal.
"""
import pytest

from m13_py.server.risk.aggregator import assess, RiskSignal, _recommendation_for


class TestRecommendationThresholds:
    def test_go_below_25(self):
        assert _recommendation_for(0) == "GO"
        assert _recommendation_for(24) == "GO"

    def test_conditional_25_to_59(self):
        assert _recommendation_for(25) == "CONDITIONAL"
        assert _recommendation_for(59) == "CONDITIONAL"

    def test_no_go_60_plus(self):
        assert _recommendation_for(60) == "NO-GO"
        assert _recommendation_for(100) == "NO-GO"


class TestHappyPath:
    def test_all_green_signals_yields_go(self):
        r = assess(
            flight_id="test-001",
            cal_load_result={"status": "Ok", "cal_key_fingerprint": "7c4a92f1", "bsp_verifier_name": "monocypher"},
            hw_status_sources={"inventory": "hardware", "calibration": "hardware"},
            sim_hit_margin_m=50.0,
            sim_divergent=False,
            gnc_controller_class="pid",
            auth_system_actions_24h=0,
            launcher_reach_status="wired",
            target_frame_acknowledged=True,
            external_context_red=False,
        )
        assert r.risk_index == 0
        assert r.recommendation == "GO"
        assert len(r.signals) == 8
        assert all(s.severity == 0 for s in r.signals)


class TestMonotonicity:
    def test_cal_pipeline_none_vs_ok(self):
        r_none = assess(flight_id="t", cal_load_result=None)
        r_ok = assess(flight_id="t", cal_load_result={"status": "Ok", "cal_key_fingerprint": "ab", "bsp_verifier_name": "v"})
        cal_none = next(s for s in r_none.signals if s.name == "cal_pipeline_status")
        cal_ok = next(s for s in r_ok.signals if s.name == "cal_pipeline_status")
        assert cal_none.severity > cal_ok.severity

    def test_sim_divergent_worse_than_stable(self):
        r_stable = assess(flight_id="t", sim_divergent=False, sim_hit_margin_m=100.0)
        r_div = assess(flight_id="t", sim_divergent=True)
        sim_stable = next(s for s in r_stable.signals if s.name == "sim_stability")
        sim_div = next(s for s in r_div.signals if s.name == "sim_stability")
        assert sim_div.severity > sim_stable.severity

    def test_mock_coverage_synthetic_worse_than_hardware(self):
        r_hw = assess(flight_id="t", hw_status_sources={"a": "hardware"})
        r_synth = assess(flight_id="t", hw_status_sources={"a": "synthetic"})
        mock_hw = next(s for s in r_hw.signals if s.name == "mock_coverage_residual")
        mock_synth = next(s for s in r_synth.signals if s.name == "mock_coverage_residual")
        assert mock_synth.severity > mock_hw.severity


class TestDeterminism:
    def test_same_inputs_same_hash(self):
        kwargs = dict(
            flight_id="det-001",
            cal_load_result={"status": "Ok", "cal_key_fingerprint": "fp1"},
            sim_hit_margin_m=30.0,
            gnc_controller_class="lqr",
        )
        r1 = assess(**kwargs)
        r2 = assess(**kwargs)
        assert r1.assessment_hash() == r2.assessment_hash()

    def test_different_inputs_different_hash(self):
        r1 = assess(flight_id="d1", cal_load_result={"status": "Ok", "cal_key_fingerprint": "fp1"})
        r2 = assess(flight_id="d2", cal_load_result={"status": "Ok", "cal_key_fingerprint": "fp2"})
        assert r1.assessment_hash() != r2.assessment_hash()


class TestAggregationRule:
    def test_single_no_go_drives_whole_score(self):
        r = assess(
            flight_id="t",
            cal_load_result=None,  # → severity 100
        )
        assert r.risk_index == 100
        assert r.recommendation == "NO-GO"

    def test_single_conditional_drives_to_conditional(self):
        r = assess(
            flight_id="t",
            target_frame_acknowledged=False,  # → severity 20
            cal_load_result={"status": "Ok", "cal_key_fingerprint": "fp", "bsp_verifier_name": "v"},
        )
        assert r.risk_index == 20
        assert r.recommendation == "GO"  # 20 < 25

    def test_two_conditionals_take_max(self):
        r = assess(
            flight_id="t",
            cal_load_result={"status": "Ok", "cal_key_fingerprint": "fp", "bsp_verifier_name": "v"},
            target_frame_acknowledged=False,  # 20
            auth_system_actions_24h=3,       # 30
        )
        assert r.risk_index == 30
        assert r.recommendation == "CONDITIONAL"
