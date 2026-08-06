from __future__ import annotations

import pytest

from tools.legacy_m397_harness.emit_m397_frg_gains import (
    BALLISTIC4,
    BANDS,
    BOOST1_TAIL,
    BOOST1_TAIL_Q_GT_50,
    BOOST2_BASE,
    BOOST2_Q_GT_25,
    BOOST2_Q_LT_2P5_ROLL,
    BOOST2_Q_LT_2P6,
    COAST3,
    DESCENT5,
    GUIDANCE_SCALARS,
    TERMINAL6_FALLING_Q,
    TERMINAL6_Q_LT_2,
    TERMINAL6_RISING_Q,
)
from tools.legacy_m397_harness.build_m397_frg_profile import build_profile


def test_boost2_base_matches_legacy_stage2_expressions() -> None:
    q_v4 = 20.0
    assert BOOST2_BASE["k_att"].eval_qv4(q_v4) == pytest.approx(
        0.2523 * (4.5 / q_v4 + 0.35), abs=1e-15
    )
    assert BOOST2_BASE["k_int"].eval_qv4(q_v4) == pytest.approx(
        1.1585 * (4.0 / q_v4 + 0.1), abs=1e-15
    )
    assert BOOST2_BASE["k_rate"].eval_qv4(q_v4) == pytest.approx(
        1.384636 * 0.4996 * 5.86489426 / (q_v4 + 1.983), abs=1e-15
    )
    assert BOOST2_BASE["k_att_yaw"].eval_qv4(q_v4) == pytest.approx(
        1.7428 * (0.5 / q_v4) * 0.15000021, abs=1e-15
    )
    assert BOOST2_BASE["k_int_yaw"].eval_qv4(q_v4) == pytest.approx(
        0.0889 * (1.0 / q_v4) * 0.0185123, abs=1e-15
    )
    assert BOOST2_BASE["k_rate_yaw_ramp_target"].eval_qv4(q_v4) == pytest.approx(
        1.5 * 8.0 / q_v4, abs=1e-15
    )
    assert BOOST2_BASE["k_roll"].eval_qv4(q_v4) == pytest.approx(
        0.28 * 1.96301 * 1.05983 * (0.5 / q_v4), abs=1e-15
    )
    assert BOOST2_BASE["k_roll_att"].eval_qv4(q_v4) == pytest.approx(
        1.2 * 0.729759 * 0.124562 * (1.62 / q_v4), abs=1e-15
    )
    assert BOOST2_BASE["k_roll_int"].eval_qv4(q_v4) == pytest.approx(
        1.5 * 0.86838 * 0.1 * (0.15 / q_v4), abs=1e-15
    )


def test_boost2_q_gt_25_matches_high_q_overrides() -> None:
    q_v4 = 30.0
    assert BOOST2_Q_GT_25["k_rate"].eval_qv4(q_v4) == pytest.approx(
        4.5 / (q_v4 + 0.1), abs=1e-15
    )
    assert BOOST2_Q_GT_25["k_att_yaw"].eval_qv4(q_v4) == pytest.approx(
        0.70 * (-0.1551 * q_v4 + 11.31) / (q_v4 * q_v4 - 4.458 * q_v4 + 33.71),
        abs=1e-15,
    )
    assert BOOST2_Q_GT_25["k_rate_yaw"].eval_qv4(q_v4) == pytest.approx(
        0.4700 * (-0.04209 * q_v4 + 11.52) / (q_v4 + 1.866), abs=1e-15
    )
    assert BOOST2_Q_GT_25["k_int_yaw"].eval_qv4(q_v4) == pytest.approx(
        0.0981050 * (0.001395 * q_v4 * q_v4 - 0.1079 * q_v4 + 4.807) / (q_v4 + 9.728),
        abs=1e-15,
    )


def test_boost2_low_q_emergency_overrides_match_source() -> None:
    q_v4 = 2.0
    assert BOOST2_Q_LT_2P6["k_rate"].eval_qv4(q_v4) == pytest.approx(
        1.45 / (q_v4 + 0.1), abs=1e-15
    )
    assert BOOST2_Q_LT_2P6["k_rate_yaw"].eval_qv4(q_v4) == pytest.approx(
        1.15 / q_v4, abs=1e-15
    )
    assert BOOST2_Q_LT_2P6["k_att_guided"].eval_qv4(q_v4) == pytest.approx(
        1.025 / q_v4, abs=1e-15
    )
    assert BOOST2_Q_LT_2P6["k_att_unguided"].eval_qv4(q_v4) == pytest.approx(
        0.025 / q_v4, abs=1e-15
    )
    assert BOOST2_Q_LT_2P6["k_int"].eval_qv4(q_v4) == pytest.approx(
        1.5 * (3.0 / q_v4), abs=1e-15
    )


def test_boost2_low_q_roll_override_matches_source() -> None:
    q_v4 = 2.0
    assert BOOST2_Q_LT_2P5_ROLL["k_roll"].eval_qv4(q_v4) == pytest.approx(
        0.26 / (q_v4 + 1.0), abs=1e-15
    )
    assert BOOST2_Q_LT_2P5_ROLL["k_roll_att"].eval_qv4(q_v4) == pytest.approx(
        0.14 / (q_v4 + 1.0), abs=1e-15
    )


def test_coast_phase3_matches_settled_source_law() -> None:
    q_v4 = 5.0
    # PILOT.CPP:556 ocv14 override K_w_pitch = (1*0.5*0.2)/q, and :562 yaw = pitch
    assert COAST3["k_rate"].eval_qv4(q_v4) == pytest.approx(0.1 / q_v4, abs=1e-15)
    assert COAST3["k_rate_yaw"].eval_qv4(q_v4) == pytest.approx(0.1 / q_v4, abs=1e-15)
    # PILOT.CPP:559-560 are plain constants, so they must not vary with q.
    assert COAST3["k_att"].eval_qv4(q_v4) == pytest.approx(0.10, abs=1e-15)
    assert COAST3["k_att"].eval_qv4(50.0) == pytest.approx(0.10, abs=1e-15)
    assert COAST3["k_int"].eval_qv4(q_v4) == pytest.approx(0.10, abs=1e-15)
    assert COAST3["k_roll"].eval_qv4(q_v4) == pytest.approx(
        0.1 / (q_v4 + 0.01), abs=1e-15
    )
    assert COAST3["k_roll_att"].eval_qv4(q_v4) == pytest.approx(
        0.12 * 0.19 * 0.5 / (q_v4 + 0.1), abs=1e-15
    )
    assert COAST3["k_roll_int"].eval_qv4(q_v4) == pytest.approx(
        0.12 * 0.25 / (q_v4 + 3.0), abs=1e-15
    )


def test_ballistic_phase4_zeroes_pitch_and_yaw_but_keeps_roll() -> None:
    q_v4 = 5.0
    for channel in ("k_rate", "k_rate_yaw", "k_att", "k_int"):
        assert BALLISTIC4[channel].eval_qv4(q_v4) == 0.0
    assert BALLISTIC4["k_roll"].eval_qv4(q_v4) == pytest.approx(
        0.1 / (q_v4 + 0.01), abs=1e-15
    )
    assert BALLISTIC4["k_roll_att"].eval_qv4(q_v4) == pytest.approx(
        0.2 * 0.9 * 0.5 / (q_v4 + 0.1), abs=1e-15
    )
    assert BALLISTIC4["k_roll_int"].eval_qv4(q_v4) == pytest.approx(
        0.2 * 0.25 / (q_v4 + 3.0), abs=1e-15
    )


def test_descent_phase5_matches_guided_branch() -> None:
    q_v4 = 3.0
    assert DESCENT5["k_roll"].eval_qv4(q_v4) == pytest.approx(
        0.18 / (q_v4 + 0.1), abs=1e-15
    )
    assert DESCENT5["k_roll_att"].eval_qv4(q_v4) == pytest.approx(
        0.109 / (q_v4 + 0.1), abs=1e-15
    )
    assert DESCENT5["k_roll_int"].eval_qv4(q_v4) == pytest.approx(
        0.11 / (q_v4 + 0.1), abs=1e-15
    )
    assert DESCENT5["k_rate"].eval_qv4(q_v4) == pytest.approx(0.4 / q_v4, abs=1e-15)
    assert DESCENT5["k_rate_yaw"].eval_qv4(q_v4) == pytest.approx(
        0.4 / q_v4, abs=1e-15
    )
    assert DESCENT5["k_att"].eval_qv4(q_v4) == 0.0
    assert DESCENT5["k_int"].eval_qv4(q_v4) == 0.0


def _terminal_rate(scale: float, q_v4: float) -> float:
    return scale * (-0.06362 * q_v4 + 4.241) / (q_v4 + 2.03)


def test_terminal_phase6_rising_q_matches_guided_branch() -> None:
    q_v4 = 40.0
    assert TERMINAL6_RISING_Q["k_rate"].eval_qv4(q_v4) == pytest.approx(
        _terminal_rate(0.21125, q_v4), abs=1e-15
    )
    # PILOT.CPP:695 guid_flg==1 -> K_w_yaw = 2.15*K_w_pitch
    assert TERMINAL6_RISING_Q["k_rate_yaw"].eval_qv4(q_v4) == pytest.approx(
        2.15 * _terminal_rate(0.21125, q_v4), abs=1e-15
    )
    assert TERMINAL6_RISING_Q["k_att"].eval_qv4(q_v4) == pytest.approx(
        0.0057 * (-0.263 * q_v4 + 1.285) / (q_v4 + 0.007431), abs=1e-15
    )
    assert TERMINAL6_RISING_Q["k_int"].eval_qv4(q_v4) == pytest.approx(
        1.2 * (0.5 / q_v4 + 0.004) * 0.2065, abs=1e-15
    )
    assert TERMINAL6_RISING_Q["k_roll"].eval_qv4(q_v4) == pytest.approx(
        0.064 / q_v4, abs=1e-15
    )
    assert TERMINAL6_RISING_Q["k_roll_att"].eval_qv4(q_v4) == pytest.approx(
        0.254123 * 0.5 / q_v4, abs=1e-15
    )
    assert TERMINAL6_RISING_Q["k_roll_int"].eval_qv4(q_v4) == pytest.approx(
        0.0538499 / q_v4, abs=1e-15
    )


def test_terminal_phase6_falling_q_matches_latched_branch() -> None:
    q_v4 = 35.0
    assert TERMINAL6_FALLING_Q["k_rate"].eval_qv4(q_v4) == pytest.approx(
        _terminal_rate(0.080591000035, q_v4), abs=1e-15
    )
    assert TERMINAL6_FALLING_Q["k_rate_yaw"].eval_qv4(q_v4) == pytest.approx(
        2.15 * _terminal_rate(0.080591000035, q_v4), abs=1e-15
    )
    # PILOT.CPP:688 guid_flg==1 && flg_q==1 && q>30
    assert TERMINAL6_FALLING_Q["k_int"].eval_qv4(q_v4) == pytest.approx(
        0.15 * (-0.00226 * q_v4 + 1.44) / (q_v4 + 0.3751) * 1.82053, abs=1e-15
    )
    assert TERMINAL6_FALLING_Q["k_roll_att"].eval_qv4(q_v4) == pytest.approx(
        0.0018671364 / q_v4, abs=1e-15
    )


def test_terminal_phase6_low_q_roll_override_matches_source() -> None:
    q_v4 = 1.5
    assert TERMINAL6_Q_LT_2["k_roll"].eval_qv4(q_v4) == pytest.approx(
        0.095108 / (q_v4 + 0.1), abs=1e-15
    )
    assert TERMINAL6_Q_LT_2["k_roll_att"].eval_qv4(q_v4) == pytest.approx(
        0.0105 / (q_v4 + 0.1), abs=1e-15
    )
    assert TERMINAL6_Q_LT_2["k_roll_int"].eval_qv4(q_v4) == pytest.approx(
        0.0538499 / q_v4, abs=1e-15
    )


def test_boost1_unconditional_tail_overrides_roll_law() -> None:
    q_v4 = 20.0
    # PILOT.CPP:326/328 run after the pik_q if/else, so they are operative.
    assert BOOST1_TAIL["k_roll"].eval_qv4(q_v4) == pytest.approx(
        0.432 * (0.5 / q_v4), abs=1e-15
    )
    assert BOOST1_TAIL["k_roll_int"].eval_qv4(q_v4) == pytest.approx(
        1.130 * (0.15 / q_v4), abs=1e-15
    )


def test_boost1_tail_high_q_override_matches_source() -> None:
    q_v4 = 60.0
    assert BOOST1_TAIL_Q_GT_50["k_int_yaw"].eval_qv4(q_v4) == pytest.approx(
        0.0014026 / q_v4, abs=1e-15
    )
    assert BOOST1_TAIL_Q_GT_50["k_rate"].eval_qv4(q_v4) == pytest.approx(
        (0.1582 * q_v4 * q_v4 - 3.577 * q_v4 + 85.85)
        / (q_v4 * q_v4 + 36.29 * q_v4 + 114.9),
        abs=1e-15,
    )
    base_mid_att = (
        0.3 * 0.180 * 1.89 * 1.3611 * 1.40257 *
        (4.5 / q_v4 + 0.35) * 0.15
    )
    assert BOOST1_TAIL_Q_GT_50["k_att"].eval_qv4(q_v4) == pytest.approx(
        base_mid_att * 0.012 * 0.12, abs=1e-15
    )


def test_every_band_round_trips_through_the_real_qbar_catalog_form() -> None:
    """Each emitted band must evaluate identically in q_v4 and in real qbar."""
    for band_name, gains in BANDS.items():
        for channel, rational in gains.items():
            for q_v4 in (0.5, 5.0, 30.0, 90.0):
                legacy = rational.eval_qv4(q_v4)
                catalog = rational.eval_catalog(q_v4 / 1e-4)
                assert catalog == pytest.approx(
                    legacy, rel=1e-12, abs=1e-18
                ), f"{band_name}.{channel} diverged at q_v4={q_v4}"


def test_guidance_scalars_carry_the_executed_hgv_lane_values() -> None:
    values = {name: value for name, (value, _) in GUIDANCE_SCALARS.items()}
    assert values["boost.kv"] == 1.2
    assert values["boost.speed_bias_mps"] == 50.0
    assert values["boost.theta_trim_max_deg"] == 10.0
    assert values["boost.theta_trim_min_deg"] == -10.0
    assert values["terminal.yaw_los_rate_gain"] == 0.501
    assert values["terminal.pg"] == 0.23
    assert values["terminal.engagement_ramp_s"] == 3.0
    assert values["glide.cruise_altitude_m"] == 20500.0
    assert values["glide.k_alt_rate"] == pytest.approx(1.5 * 0.05, abs=1e-15)
    assert values["stage.t_stg2_s"] == 55.0
    # Every scalar must carry a source citation (Rule #36 provenance).
    for name, (_, citation) in GUIDANCE_SCALARS.items():
        assert ".CPP:" in citation or ".cpp:" in citation, name


def _eval_catalog(channel: str, page: dict, q_pa: float) -> float:
    num = page[f"{channel}_num"]
    den = page[f"{channel}_den"]
    numerator = sum(value * q_pa**power for power, value in enumerate(num))
    denominator = sum(value * q_pa**power for power, value in enumerate(den))
    return numerator / denominator


def test_full_profile_carries_all_eleven_channels_and_m397_inner_loops() -> None:
    profile = build_profile()
    channels = {
        "k_att", "k_rate", "k_int", "k_roll", "k_att_yaw", "k_rate_yaw",
        "k_int_yaw", "k_inner_pitch", "k_inner_yaw", "k_roll_att", "k_roll_int",
    }
    for regimes in profile["regime_gains"].values():
        for pages in regimes.values():
            for page in pages:
                assert channels == {
                    key[:-4] for key in page if key.endswith("_num")
                }

    boost2_pre = profile["regime_gains"]["boost_2"]["pre_peak_high_q"][2]
    q_pa = 100000.0
    assert _eval_catalog("k_inner_pitch", boost2_pre, q_pa) == pytest.approx(
        2.0 * _eval_catalog("k_att", boost2_pre, q_pa), rel=1e-12
    )
    assert _eval_catalog("k_inner_yaw", boost2_pre, q_pa) == 0.0


def test_post_peak_high_q_applies_tail_after_transition_equation() -> None:
    page = build_profile()["regime_gains"]["boost_1"]["post_peak"][-1]
    q_pa = 700000.0
    q_v4 = q_pa * 1e-4
    expected_att = 0.12 * 90.0 / q_v4
    assert _eval_catalog("k_att", page, q_pa) == pytest.approx(
        expected_att, rel=1e-12
    )
    assert _eval_catalog("k_inner_pitch", page, q_pa) == pytest.approx(
        0.15 * expected_att, rel=1e-12
    )
    assert _eval_catalog("k_inner_yaw", page, q_pa) == pytest.approx(
        0.5 * expected_att, rel=1e-12
    )
    assert _eval_catalog("k_roll", page, q_pa) == pytest.approx(
        0.7 * 0.432 * 0.5 / q_v4, rel=1e-12
    )
