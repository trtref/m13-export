#!/usr/bin/env python3
"""Generate the standalone M397 causal FRG control profile.

The equations come from the typed rationals in ``emit_m397_frg_gains.py``;
the terminal inner-rate surface is parsed from the M397 archive's own
``K_ACC61.h``.  The output is catalog-ready YAML and contains no dependency on
another rocket at runtime.
"""

from __future__ import annotations

import argparse
import re
import sys
import textwrap
from fractions import Fraction
from pathlib import Path
from typing import Any

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))

from emit_m397_frg_gains import (
    BALLISTIC4,
    BOOST1_HIGHQ,
    BOOST1_LOWQ,
    BOOST1_MIDQ,
    BOOST1_TAIL,
    BOOST1_TAIL_Q_GT_50,
    BOOST2_BASE,
    BOOST2_Q_GT_25,
    BOOST2_Q_LT_2P5_ROLL,
    BOOST2_Q_LT_2P6,
    COAST3,
    DESCENT5,
    TERMINAL6_FALLING_Q,
    TERMINAL6_Q_LT_2,
    TERMINAL6_RISING_Q,
)
from frg_qrational_from_legacy import Poly, Rational

REPO = Path(__file__).resolve().parents[2]
SOURCE = REPO / "simulator_2 - mex 397_v3.1"
CATALOG = (
    REPO / "web/public/data/rocket_models/rocket_canard_warhead_mex397/"
    "rocket_properties.yaml"
)
CHANNELS = (
    "k_att", "k_rate", "k_int", "k_roll", "k_att_yaw", "k_rate_yaw",
    "k_int_yaw", "k_inner_pitch", "k_inner_yaw", "k_roll_att", "k_roll_int",
)
ZERO = Rational(num=Poly.of("0"), den=Poly.of("1"))


def scaled(value: Rational, factor: str | float) -> Rational:
    return Rational(value.num, value.den, value.scale * Fraction(str(factor)))


def overlay(*parts: dict[str, Rational]) -> dict[str, Rational]:
    result: dict[str, Rational] = {}
    for part in parts:
        result.update(part)
    return result


def complete(gains: dict[str, Rational]) -> dict[str, Rational]:
    out = dict(gains)
    out.setdefault("k_att_yaw", out.get("k_att", ZERO))
    out.setdefault("k_rate_yaw", out.get("k_rate", ZERO))
    out.setdefault("k_int_yaw", out.get("k_int", ZERO))
    for name in CHANNELS:
        out.setdefault(name, ZERO)
    return out


def page(
    gains: dict[str, Rational], q_min: float, q_max: float, *,
    q_floor: float = 10.0, extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "form": "q_rational", "q_min_pa": q_min, "q_max_pa": q_max,
    }
    for name, rational in complete(gains).items():
        num, den = rational.catalog()
        result[f"{name}_num"] = num
        result[f"{name}_den"] = den
    result["q_floor_pa"] = q_floor
    if extra:
        result.update(extra)
    return result


def parse_surface(name: str) -> list[float]:
    text = (SOURCE / "K_ACC61.h").read_text(encoding="utf-8", errors="replace")
    match = re.search(
        rf"float\s+{re.escape(name)}\s*\[143\]\s*=\s*\{{(.*?)\}}\s*;",
        text, re.DOTALL,
    )
    if match is None:
        raise RuntimeError(f"M397 surface {name!r} not found")
    values = [float(token.strip()) for token in match.group(1).split(",") if token.strip()]
    if len(values) != 143:
        raise RuntimeError(f"M397 surface {name!r} has {len(values)} values, expected 143")
    return values


def phase_profile(kind: str) -> dict[str, Any]:
    boost = kind in {"boost_1", "boost_2"}
    terminal = kind == "terminal"
    coast = kind in {"midcourse_asc", "ballistic", "descent_low_q"}
    lead = terminal
    frame_rotate = boost or terminal
    return {
        "rate_filter": {
            "kind": "lead_second_order" if lead else "ema",
            "initial_state": "zero_state",
            "alpha_roll": 0.1 if coast or terminal else 0.25,
            "alpha_pitch": 1.0 if lead else (0.047619047619 if coast else 0.25),
            "alpha_yaw": 1.0 if lead else (0.047619047619 if coast else 0.25),
            **({
                "lead_state_feedback": 0.5864,
                "lead_output_prev": -0.17969,
                "lead_output_raw": 1.22,
            } if lead else {}),
        },
        "frame": {
            "rate_axis_convention": "body_y_pitch_body_z_yaw",
            "yaw_command_axis_convention": "legacy_fur_positive_yaw_left",
            "angular_rate_reference": "body_relative_inertial",
            "roll_attitude_reference": "launch_inertial",
            "pitch_rate_feedback": (
                "alpha_dot_gravity_compensated"
                if kind in {"midcourse_asc", "descent_low_q"}
                else "body_rate"
            ),
            "rotate_rates_by_bank": frame_rotate,
            "rotate_output_by_bank": frame_rotate,
        },
        "inner_rate_integrator": {
            "enabled": boost or terminal,
            "pitch_enabled": boost or terminal,
            "yaw_enabled": boost or terminal,
            "pitch_limit_bias_rad": 0.0,
            "pitch_limit_slope_rad_per_pa": (
                2.918e-5 if kind == "boost_2" else (2.5e-6 if boost or terminal else 0.0)
            ),
            "yaw_limit_bias_rad": 0.0,
            "yaw_limit_slope_rad_per_pa": 1.25e-6 if boost or terminal else 0.0,
        },
        "roll_loop": {
            "k_p_qinv": 0.0, "k_i_qinv": 0.0,
            "q_floor_pa": 300.0 if boost else 10.0,
            "angle_sat_bias_rad": 0.4188,
            "angle_sat_slope_rad_per_pa": 1.0497e-5,
            "angle_sat_knee_qbar_pa": 150000.0,
            "angle_sat_cap_rad": 1.9896,
            "integ_limit_rad": 0.002,
            "integ_limit_lowq_rad": 0.01 if kind == "boost_1" else 0.0,
            "integ_lowq_qbar_pa": 100000.0 if kind == "boost_1" else 0.0,
        },
        "accel_feedback": {
            "alpha": 0.25,
            "gain": 1.0 if boost or terminal else 0.0,
            "normalization_gravity_mps2": 9.81,
            "rotate_by_bank": True,
            "pitch_command_sign": -1.0,
            "yaw_command_sign": 1.0,
            "output_semantics": "recovered_previous_boundary",
        },
    }


def boost1_regimes() -> dict[str, list[dict[str, Any]]]:
    low = overlay(BOOST1_LOWQ, BOOST1_TAIL)
    mid = overlay(BOOST1_MIDQ, BOOST1_TAIL)
    high = overlay(mid, BOOST1_HIGHQ)
    very_high = overlay(high, BOOST1_TAIL_Q_GT_50)

    target = {
        "k_att": Rational.over_q("90", inverse_term="1", offset="0"),
        "k_rate": Rational.over_q("24.5", inverse_term="1", offset="0"),
        "k_int": Rational.over_q("100", inverse_term="1", offset="0"),
        "k_att_yaw": ZERO,
        "k_rate_yaw": Rational.over_q("22.5", inverse_term="1", offset="0"),
        "k_int_yaw": Rational.over_q("3.1", inverse_term="1", offset="0"),
        "k_inner_pitch": Rational.over_q("13.5", inverse_term="1", offset="0"),
        "k_inner_yaw": Rational.over_q("45", inverse_term="1", offset="0"),
        "k_roll": BOOST1_TAIL["k_roll"],
        "k_roll_att": Rational.over_q(
            "1.3", "1.174", "0.729759", "0.124562",
            inverse_term="1.62", offset="0",
        ),
        "k_roll_int": BOOST1_TAIL["k_roll_int"],
    }
    generic_transition = {
        "transition_blend_s": 3.0,
        "transition_blend_max_fraction": {
            name: 0.1 for name in (
                "k_att", "k_int", "k_rate_yaw",
                "k_inner_pitch", "k_inner_yaw",
            )
        },
        "transition_from_previous_edge_source": {
            "k_att": {"source_channel": "k_att", "scale": 0.462},
            "k_int": {"source_channel": "k_int", "scale": 2.4},
            "k_rate_yaw": {"source_channel": "k_rate_yaw", "scale": 1.0},
            "k_inner_pitch": {"source_channel": "k_att", "scale": 0.0693},
            "k_inner_yaw": {"source_channel": "k_att", "scale": 0.231},
        },
        "regime_entry_latched_from": {
            "k_att_yaw": {
                "source_channel": "k_att_yaw", "scale": 1.0,
                "retain_previous_snapshot": True,
            },
        },
        "transition_time_origin": "previous_sample_boundary",
    }
    latched_30_50 = overlay(target, {
        "k_att": ZERO, "k_rate": ZERO, "k_int": ZERO,
        "k_inner_pitch": ZERO, "k_inner_yaw": ZERO,
    })
    lower_transition = {
        **generic_transition,
        "transition_blend_max_fraction": {
            **generic_transition["transition_blend_max_fraction"],
            "k_rate": 0.1,
            "k_int_yaw": 0.1,
        },
        "transition_from_previous_edge_source": {
            **generic_transition["transition_from_previous_edge_source"],
            "k_rate": {"source_channel": "k_rate", "scale": 2.5},
            "k_int_yaw": {"source_channel": "k_int_yaw", "scale": 1.0},
        },
    }
    latch_extra = {
        "regime_entry_latched_scale": {
            "k_att": 0.58, "k_rate": 2.3, "k_int": 0.328,
            "k_att_yaw": 1.0, "k_inner_pitch": 0.087,
            "k_inner_yaw": 0.29,
        },
        "transition_blend_s": 3.0,
        "transition_blend_max_fraction": {
            "k_rate_yaw": 0.1, "k_int_yaw": 0.1,
        },
        "transition_from_previous_edge_source": {
            "k_rate_yaw": {"source_channel": "k_rate_yaw", "scale": 1.0},
            "k_int_yaw": {"source_channel": "k_int_yaw", "scale": 1.0},
        },
        "transition_time_origin": "previous_sample_boundary",
    }
    latch_50_55 = {
        "regime_entry_latched_scale": {
            "k_att": 0.0696, "k_int": 0.328, "k_att_yaw": 1.0,
            "k_inner_pitch": 0.01044, "k_inner_yaw": 0.0348,
        },
        "transition_blend_s": 3.0,
        "transition_blend_max_fraction": {"k_rate_yaw": 0.1},
        "transition_from_previous_edge_source": {
            "k_rate_yaw": {"source_channel": "k_rate_yaw", "scale": 1.0},
        },
        "transition_time_origin": "previous_sample_boundary",
    }
    high_tail = overlay(target, BOOST1_TAIL_Q_GT_50, {
        # The final q>50 statements execute AFTER the post-peak transition:
        # K_p_integ_teta1 *= .12; inner pitch/yaw use .15/.5 of that result.
        "k_att": scaled(target["k_att"], "0.12"),
        "k_inner_pitch": scaled(target["k_att"], "0.018"),
        "k_inner_yaw": scaled(target["k_att"], "0.06"),
    })
    high_tail_roll_reduced = dict(high_tail)
    high_tail_roll_reduced["k_roll"] = scaled(high_tail["k_roll"], "0.7")
    high_transition = {
        **generic_transition,
        "transition_from_previous_edge_source": {
            **generic_transition["transition_from_previous_edge_source"],
            "k_att": {"source_channel": "k_att", "scale": 0.05544},
            "k_inner_pitch": {"source_channel": "k_att", "scale": 0.008316},
            "k_inner_yaw": {"source_channel": "k_att", "scale": 0.02772},
        },
    }
    post = [
        page(target, 0.0, 300000.0, q_floor=300.0, extra=lower_transition),
        page(latched_30_50, 300000.0, 500000.0, q_floor=300.0, extra=latch_extra),
        page(
            overlay(latched_30_50, BOOST1_TAIL_Q_GT_50),
            500000.0, 550000.0, q_floor=300.0,
            extra=latch_50_55,
        ),
        page(high_tail, 550000.0, 600000.0, q_floor=300.0,
             extra=high_transition),
        page(high_tail_roll_reduced, 600000.0, 0.0, q_floor=300.0,
             extra=high_transition),
    ]
    pre_high = [
        page(mid, 0.0, 400000.0, q_floor=300.0),
        page(high, 400000.0, 500000.0, q_floor=300.0),
        page(very_high, 500000.0, 0.0, q_floor=300.0),
    ]
    return {
        "pre_peak_low_q": [page(low, 0.0, 0.0, q_floor=300.0)],
        "pre_peak_high_q": pre_high,
        "post_peak": post,
    }


def boost2_bands(post_peak: bool) -> list[dict[str, Any]]:
    bounds = (0.0, 25000.0, 26000.0, 250000.0, 310000.0, 0.0)
    bands: list[dict[str, Any]] = []
    for lo, hi in zip(bounds, bounds[1:]):
        gains = dict(BOOST2_BASE)
        gains["k_rate_yaw"] = BOOST2_BASE["k_rate_yaw_ramp_target"]
        gains.pop("k_rate_yaw_ramp_target", None)
        if lo < 25000.0:
            gains.update(BOOST2_Q_LT_2P5_ROLL)
        if lo < 26000.0:
            gains.update({
                "k_rate": BOOST2_Q_LT_2P6["k_rate"],
                "k_rate_yaw": BOOST2_Q_LT_2P6["k_rate_yaw"],
                "k_att": BOOST2_Q_LT_2P6["k_att_guided"],
                "k_int": BOOST2_Q_LT_2P6["k_int"],
            })
        if lo >= 250000.0:
            gains.update(BOOST2_Q_GT_25)
        if lo >= 310000.0:
            gains["k_att"] = Rational.over_q(
                "0.0281305126523", inverse_term="4.5", offset="0.35"
            )
        # s_s==2 always integrates pitch rate with 2*K_p_integ_teta1;
        # yaw's inner-rate integral is gated by pik_q.
        gains["k_inner_pitch"] = scaled(gains["k_att"], "2.0")
        if post_peak:
            gains["k_inner_yaw"] = scaled(gains["k_att"], "0.5")
        extra: dict[str, Any] = {}
        if 26000.0 <= lo < 250000.0:
            extra = {
                "transition_blend_s": 1.0,
                "transition_blend_max_fraction": {"k_rate_yaw": 0.1},
                "transition_from_previous_edge_source": {
                    "k_rate_yaw": {"source_channel": "k_rate_yaw", "scale": 1.0}
                },
            }
        bands.append(page(gains, lo, hi, extra=extra))
    return bands


def terminal_regimes() -> dict[str, list[dict[str, Any]]]:
    surface = {
        "mach_axis": [0.5, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0, 11.0, 12.0, 13.0, 15.0],
        "altitude_axis_m": [0.0, 5000.0, 10000.0, 15000.0, 20000.0, 25000.0, 30000.0, 35000.0, 40000.0, 45000.0, 50000.0],
        "values": parse_surface("ki_w_acc6"),
    }
    rising_bounds = (0.0, 20000.0, 700000.0, 800000.0, 0.0)
    rising: list[dict[str, Any]] = []
    for lo, hi in zip(rising_bounds, rising_bounds[1:]):
        gains = complete(dict(TERMINAL6_RISING_Q))
        gains["k_att_yaw"] = gains["k_att"]
        gains["k_int_yaw"] = gains["k_int"]
        if lo < 20000.0:
            gains.update(TERMINAL6_Q_LT_2)
        if lo >= 700000.0:
            gains["k_rate"] = scaled(gains["k_rate"], "0.8")
        if lo >= 800000.0:
            gains["k_roll_att"] = Rational.over_q(
                "0.00038671364", inverse_term="1", offset="0"
            )
        rising.append(page(gains, lo, hi))

    falling_bounds = (0.0, 20000.0, 200000.0, 300000.0, 700000.0, 0.0)
    falling: list[dict[str, Any]] = []
    for lo, hi in zip(falling_bounds, falling_bounds[1:]):
        gains = complete(dict(TERMINAL6_FALLING_Q))
        if lo >= 200000.0:
            gains["k_rate"] = TERMINAL6_RISING_Q["k_rate"]
            gains["k_rate_yaw"] = TERMINAL6_RISING_Q["k_rate_yaw"]
        if lo < 300000.0:
            gains["k_int"] = TERMINAL6_RISING_Q["k_int"]
        gains["k_att_yaw"] = gains["k_att"]
        gains["k_int_yaw"] = gains["k_int"]
        if lo < 20000.0:
            gains.update(TERMINAL6_Q_LT_2)
        if lo >= 700000.0:
            gains["k_rate"] = scaled(gains["k_rate"], "0.8")
        extra = {"gain_surfaces": {
            "k_inner_pitch": {**surface, "output_scale": 0.97},
            "k_inner_yaw": {**surface, "output_scale": 2.0855},
        }}
        falling.append(page(gains, lo, hi, extra=extra))
    return {"terminal_rising_q": rising, "terminal_falling_q": falling}


def build_profile() -> dict[str, Any]:
    nominal_mid = complete(COAST3)
    nominal_ballistic = complete(BALLISTIC4)
    nominal_descent = complete(DESCENT5)
    return {
        "schema_version": 1,
        "enabled": True,
        "launch_gate": {
            "distance_metric": "firing_frame_longitudinal",
            "blend_gains_from_neutral_on_release": False,
            "max_hold_time_s": 0.5,
            "max_hold_downrange_m": 20.0,
        },
        "pressure_tracking": {
            "coordinate_semantics": "recovered_v4_controller_coordinate",
            "q_floor_pa": 1.0,
            "boost1_q_floor_pa": 300.0,
            "boost_low_q_threshold_pa": 40000.0,
            "boost_falling_confirm_samples": 6,
            "terminal_falling_confirm_samples": 4,
        },
        "surface_mach_coordinate": {
            "semantics": "recovered_v4_fixed_reference_speed",
            "reference_speed_mps": 330.0,
        },
        "actuator_model": {
            "kind": "second_order_delay",
            "natural_frequency_rad_s": 63.0,
            "damping_ratio": 0.7115,
            "rate_max_dps": 110.0,
            "hard_stop_max_deg": 90.0,
            "hard_stop_min_deg": -90.0,
            "hard_stop_enabled": False,
            "delay_steps": 3,
            "terminal_delay_steps": 5,
            "delay_buffer_size": 12,
            "rate_limit_mode": "position_derivative",
            "integration_mode": "legacy_gill_output_phase_fifo",
        },
        "output_allocation": {
            "channel_budget_deg": 20.0,
            "minimum_yaw_deg": 5.0,
            "minimum_pitch_deg": 7.0,
            "minimum_roll_deg": 8.0,
            "fin_limit_deg": 20.0,
            "terminal_fin_limit_deg": 20.0,
            "terminal_fin_limit_qbar_pa": 0.0,
            "zero_pitch_yaw_in_ballistic": True,
            "boost_alpha_roll_guard_enabled": True,
            "boost_alpha_guard_start_s": 1.0,
            "boost_alpha_guard_qbar_pa": 100000.0,
            "boost_alpha_trip_deg": 7.0,
            "boost_alpha_roll_limit_deg": 4.0,
        },
        "phases": {name: phase_profile(name) for name in (
            "boost_1", "boost_2", "midcourse_asc", "ballistic",
            "descent_low_q", "terminal",
        )},
        "regime_gains": {
            "boost_1": boost1_regimes(),
            "boost_2": {
                "pre_peak_low_q": boost2_bands(False),
                "pre_peak_high_q": boost2_bands(False),
                "post_peak": boost2_bands(True),
            },
            "midcourse_asc": {"nominal": [page(nominal_mid, 0.0, 0.0)]},
            "ballistic": {"nominal": [page(nominal_ballistic, 0.0, 0.0)]},
            "descent_low_q": {"nominal": [page(
                nominal_descent, 0.0, 0.0,
                extra={"gain_max_abs": {"k_rate": 20.0, "k_rate_yaw": 20.0}},
            )]},
            "terminal": terminal_regimes(),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-catalog", action="store_true")
    parser.add_argument("--write-catalog", action="store_true")
    args = parser.parse_args()
    if args.check_catalog and args.write_catalog:
        parser.error("--check-catalog and --write-catalog are mutually exclusive")
    generated = build_profile()
    if args.check_catalog:
        catalog = yaml.safe_load(CATALOG.read_text(encoding="utf-8"))
        if catalog.get("frg_control_profile") != generated:
            print("M397 frg_control_profile drifted from generated source")
            return 1
        print("M397 frg_control_profile matches generated source")
        return 0
    if args.write_catalog:
        source = CATALOG.read_text(encoding="utf-8")
        start_marker = "frg_control_profile:\n"
        end_marker = "\n# v4-EXACT per-phase three-loop pitch"
        start = source.find(start_marker)
        end = source.find(end_marker, start)
        if start < 0 or end < 0:
            raise RuntimeError("M397 catalog profile markers not found")
        dumped = yaml.safe_dump(
            generated, sort_keys=False, allow_unicode=True, width=1000
        ).rstrip()
        replacement = start_marker + textwrap.indent(dumped, "  ")
        CATALOG.write_text(
            source[:start] + replacement + source[end:] + "\n",
            encoding="utf-8",
        )
        print(f"updated {CATALOG}")
        return 0
    print(yaml.safe_dump(
        generated, sort_keys=False, allow_unicode=True, width=1000
    ).rstrip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
