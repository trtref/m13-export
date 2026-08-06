"""J-FRG — build a FusedReserveConfig from a rocket catalog's frg_gain_schedule.

PLANS/FUSED_RESERVE_GNC/ §5-6. This is the parser/runtime-binding leg:

    catalog gains + mission-generated reference → FusedReserveConfig
        → FusedGnc → direct fins

so the operator's authored per-phase gains actually reach the surfaces (Rule
#98/#99 catalog reach + influence). Consumed ONLY when gnc_mode='fused_reserve'.

Each gain channel (k_att/k_rate/k_int/k_roll) is either:
  * a plain number  → sugar for k/q̄  (num=[k], den=[0,1]); or
  * a {num, den}    → the v4-EXACT rational num(q̄)/den(q̄), coeffs ASCENDING
                      power. den omitted ⇒ [1] (pure polynomial, no q division).

A missing / empty `frg_gain_schedule` yields an EMPTY config ⇒ neutral fins
(Rule #20: the fused reserve run is inert until the catalog carries gains).
"""
from __future__ import annotations

import logging
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

_LOG = logging.getLogger(__name__)

# web/public/data/rocket_models/<preset>/rocket_properties.yaml — the SSOT tree
# (same root the propulsion / gain-schedule loaders resolve, Rule #23).
_ROCKET_DATA_ROOT = (
    Path(__file__).resolve().parents[3] / "web" / "public" / "data" / "rocket_models"
)

# Catalog phase key → SixPhase enum int (fused_phase_map.hpp: Boost1=1 … Terminal=6).
_PHASE_TO_INT: Dict[str, int] = {
    "boost_1": 1,
    "boost_2": 2,
    "midcourse_asc": 3,
    "ballistic": 4,
    "descent_low_q": 5,
    "terminal": 6,
}

_REGIME_TO_INT: Dict[str, int] = {
    "nominal": 0,
    "pre_peak_low_q": 2,
    "pre_peak_high_q": 3,
    "post_peak": 4,
    "terminal_rising_q": 5,
    "terminal_falling_q": 6,
}

_FILTER_KIND_TO_INT: Dict[str, int] = {
    "ema": 0,
    "passthrough": 1,
    "lead_second_order": 2,
}
_FILTER_INITIAL_STATE_TO_INT: Dict[str, int] = {
    "first_sample": 0,
    "zero_state": 1,
}
_RATE_AXIS_CONVENTION_TO_INT: Dict[str, int] = {
    "body_y_pitch_body_z_yaw": 0,
    "legacy_wz_pitch_wy_yaw": 1,
}
_YAW_COMMAND_AXIS_CONVENTION_TO_INT: Dict[str, int] = {
    "canonical_frd_positive_yaw_right": 0,
    "legacy_fur_positive_yaw_left": 1,
}
_ACCEL_FEEDBACK_OUTPUT_SEMANTICS_TO_INT: Dict[str, int] = {
    "current_boundary": 0,
    "recovered_previous_boundary": 1,
    "latched_previous_plant_boundary": 2,
}
_ANGULAR_RATE_REFERENCE_TO_INT: Dict[str, int] = {
    "launch_fixed_local": 0,
    "body_relative_inertial": 1,
}
_ROLL_ATTITUDE_REFERENCE_TO_INT: Dict[str, int] = {
    "launch_fixed_local": 0,
    "launch_inertial": 1,
}
_LAUNCH_DISTANCE_METRIC_TO_INT: Dict[str, int] = {
    "planar_distance": 0,
    "firing_frame_longitudinal": 1,
}
_CONTROL_PRESSURE_COORDINATE_TO_INT: Dict[str, int] = {
    "physical_dynamic_pressure": 0,
    "recovered_v4_controller_coordinate": 1,
}
# Which coordinate the authored gain_surfaces Mach axes are calibrated in.
# Raj v4 does not model Mach: PILOT.CPP:194 indexes by Vm_t/330 and Mach_table
# (PILOT.CPP:35) is copied verbatim into the catalog, so physical Mach reads a
# different cell wherever the local speed of sound differs from the reference.
_SURFACE_MACH_COORDINATE_TO_INT: Dict[str, int] = {
    "physical_mach": 0,
    "recovered_v4_fixed_reference_speed": 1,
}
_PITCH_RATE_FEEDBACK_TO_INT: Dict[str, int] = {
    "body_rate": 0,
    "alpha_dot_gravity_compensated": 1,
}
_TRANSITION_TIME_ORIGIN_TO_INT: Dict[str, int] = {
    "regime_entry": 0,
    "previous_sample_boundary": 1,
}
_GAIN_CHANNEL_TO_INT: Dict[str, int] = {
    "k_att": 0,
    "k_rate": 1,
    "k_int": 2,
    "k_roll": 3,
    "k_att_yaw": 4,
    "k_rate_yaw": 5,
    "k_int_yaw": 6,
    "k_inner_pitch": 7,
    "k_inner_yaw": 8,
    "k_roll_att": 9,
    "k_roll_int": 10,
}


def _apply_gain_limits(
    page: Dict[str, Any],
    install: Any,
) -> None:
    """Validate and install post-evaluation per-channel gain limits."""
    raw = page.get("gain_max_abs")
    if raw is None:
        return
    if not isinstance(raw, dict):
        raise ValueError("FRG gain_max_abs must be a channel-to-limit mapping")
    for channel_name, authored_limit in raw.items():
        channel = _GAIN_CHANNEL_TO_INT.get(str(channel_name))
        if channel is None:
            raise ValueError(
                f"FRG gain_max_abs contains unknown channel {channel_name!r}"
            )
        limit = float(authored_limit)
        if not math.isfinite(limit) or limit <= 0.0:
            raise ValueError(
                f"FRG gain_max_abs[{channel_name!r}] must be finite and > 0"
            )
        install(channel, limit)


def _apply_explicit_transition_from(
    page: Dict[str, Any],
    install: Any,
) -> None:
    """Install typed per-channel phase-entry gains for selective ramps."""

    raw = page.get("transition_from_explicit")
    if raw is None:
        return
    if not isinstance(raw, dict) or not raw:
        raise ValueError(
            "FRG transition_from_explicit must be a non-empty "
            "channel-to-gain mapping"
        )
    for channel_name, authored_value in raw.items():
        channel = _GAIN_CHANNEL_TO_INT.get(str(channel_name))
        if channel is None:
            raise ValueError(
                "FRG transition_from_explicit contains unknown channel "
                f"{channel_name!r}"
            )
        value = float(authored_value)
        if not math.isfinite(value):
            raise ValueError(
                "FRG transition_from_explicit"
                f"[{channel_name!r}] must be finite"
            )
        install(channel, value)


def _apply_regime_entry_latched_scale(
    page: Dict[str, Any],
    install: Any,
) -> None:
    """Install typed previous-page gain capture scales for one regime edge."""

    raw = page.get("regime_entry_latched_scale")
    if raw is None:
        return
    if not isinstance(raw, dict) or not raw:
        raise ValueError(
            "FRG regime_entry_latched_scale must be a non-empty "
            "channel-to-scale mapping"
        )
    for channel_name, authored_scale in raw.items():
        channel = _GAIN_CHANNEL_TO_INT.get(str(channel_name))
        if channel is None:
            raise ValueError(
                "FRG regime_entry_latched_scale contains unknown channel "
                f"{channel_name!r}"
            )
        scale = float(authored_scale)
        if not math.isfinite(scale):
            raise ValueError(
                "FRG regime_entry_latched_scale"
                f"[{channel_name!r}] must be finite"
            )
        install(channel, scale)


def _apply_transition_blend_max_fraction(
    page: Dict[str, Any],
    install: Any,
) -> None:
    """Install bounded per-channel partial-transition fractions."""

    raw = page.get("transition_blend_max_fraction")
    if raw is None:
        return
    if not isinstance(raw, dict) or not raw:
        raise ValueError(
            "FRG transition_blend_max_fraction must be a non-empty "
            "channel-to-fraction mapping"
        )
    for channel_name, authored_fraction in raw.items():
        channel = _GAIN_CHANNEL_TO_INT.get(str(channel_name))
        if channel is None:
            raise ValueError(
                "FRG transition_blend_max_fraction contains unknown channel "
                f"{channel_name!r}"
            )
        fraction = float(authored_fraction)
        if not math.isfinite(fraction) or not 0.0 < fraction <= 1.0:
            raise ValueError(
                "FRG transition_blend_max_fraction"
                f"[{channel_name!r}] must be finite and inside (0, 1]"
            )
        install(channel, fraction)


def _apply_transition_from_previous_edge_source(
    page: Dict[str, Any],
    install: Any,
) -> None:
    """Install typed transition sources captured at the preceding edge."""

    raw = page.get("transition_from_previous_edge_source")
    if raw is None:
        return
    if not isinstance(raw, dict) or not raw:
        raise ValueError(
            "FRG transition_from_previous_edge_source must be a non-empty "
            "mapping"
        )
    for destination_name, contract in raw.items():
        destination = _GAIN_CHANNEL_TO_INT.get(str(destination_name))
        if destination is None:
            raise ValueError(
                "FRG transition_from_previous_edge_source contains unknown "
                f"destination channel {destination_name!r}"
            )
        if not isinstance(contract, dict):
            raise ValueError(
                "FRG transition_from_previous_edge_source"
                f"[{destination_name!r}] must be an object"
            )
        source_name = str(contract.get("source_channel", ""))
        source = _GAIN_CHANNEL_TO_INT.get(source_name)
        if source is None:
            raise ValueError(
                "FRG transition_from_previous_edge_source"
                f"[{destination_name!r}] has unknown source channel "
                f"{source_name!r}"
            )
        scale = float(contract.get("scale"))
        if not math.isfinite(scale):
            raise ValueError(
                "FRG transition_from_previous_edge_source"
                f"[{destination_name!r}].scale must be finite"
            )
        install(destination, source, scale)


def _apply_regime_entry_latched_from(
    page: Dict[str, Any],
    install: Any,
) -> None:
    """Install typed cross-channel gain captures at one regime edge."""

    raw = page.get("regime_entry_latched_from")
    if raw is None:
        return
    if not isinstance(raw, dict) or not raw:
        raise ValueError(
            "FRG regime_entry_latched_from must be a non-empty mapping"
        )
    for destination_name, contract in raw.items():
        destination = _GAIN_CHANNEL_TO_INT.get(str(destination_name))
        if destination is None:
            raise ValueError(
                "FRG regime_entry_latched_from contains unknown destination "
                f"channel {destination_name!r}"
            )
        if not isinstance(contract, dict):
            raise ValueError(
                "FRG regime_entry_latched_from"
                f"[{destination_name!r}] must be an object"
            )
        source_name = str(contract.get("source_channel", ""))
        source = _GAIN_CHANNEL_TO_INT.get(source_name)
        if source is None:
            raise ValueError(
                "FRG regime_entry_latched_from"
                f"[{destination_name!r}] has unknown source channel "
                f"{source_name!r}"
            )
        scale = float(contract.get("scale"))
        if not math.isfinite(scale):
            raise ValueError(
                "FRG regime_entry_latched_from"
                f"[{destination_name!r}].scale must be finite"
            )
        install(destination, source, scale,
                bool(contract.get("retain_previous_snapshot", False)))


def _gain_to_num_den(g: Any) -> Tuple[List[float], List[float]]:
    """One authored gain → (num, den) ascending-power coefficient lists.

    A number k ⇒ k/q̄ (num=[k], den=[0,1]). A {num, den} dict passes through
    (den defaults to [1] = pure polynomial). None/absent ⇒ (empty ⇒ 0 gain).
    """
    if g is None:
        return [], [1.0]
    if isinstance(g, dict):
        num = [float(x) for x in (g.get("num") or [])]
        den = [float(x) for x in (g.get("den") or [1.0])]
        return num, den
    # plain scalar → the classic q-normalised k/q̄
    return [float(g)], [0.0, 1.0]


def _profile_gain_to_num_den(
    page: Dict[str, Any], name: str
) -> Tuple[List[float], List[float]]:
    """Read either catalog `{name: {num,den}}` or inline `{name}_num/den`."""
    # ``FrgPhaseGainsWire.model_dump()`` includes the scalar convenience
    # fields with value None even when the authored q-rational coefficients
    # live in ``{name}_num/{name}_den``.  Treating key presence as scalar
    # authorship silently replaced every such rational gain with zero.
    # Scalar form wins only when it has an actual value.
    if page.get(name) is not None:
        return _gain_to_num_den(page[name])
    num = page.get(f"{name}_num")
    den = page.get(f"{name}_den")
    return (
        [float(value) for value in (num or [])],
        [float(value) for value in (den or [1.0])],
    )


def _apply_causal_control_profile(cfg: Any, raw: Any) -> None:
    """Validate and install one generic FRG vehicle-control profile.

    Invalid catalog policy is a hard configuration error. It must never be
    silently downgraded to the unsafe legacy 1 Pa schedule (Rule #13).
    """
    if raw is None:
        return
    from .schemas import FrgCausalControlProfileWire

    profile = FrgCausalControlProfileWire.model_validate(raw).model_dump()
    if not profile["enabled"]:
        return
    gate = profile["launch_gate"]
    pressure = profile["pressure_tracking"]
    cfg.configure_causal_profile(
        float(gate["max_hold_time_s"]),
        float(gate["max_hold_downrange_m"]),
        _LAUNCH_DISTANCE_METRIC_TO_INT[str(gate["distance_metric"])],
        bool(gate["blend_gains_from_neutral_on_release"]),
        float(pressure["q_floor_pa"]),
        float(pressure["boost1_q_floor_pa"]),
        float(pressure["boost_low_q_threshold_pa"]),
        int(pressure["boost_falling_confirm_samples"]),
        int(pressure["terminal_falling_confirm_samples"]),
    )
    cfg.set_control_pressure_coordinate(
        _CONTROL_PRESSURE_COORDINATE_TO_INT[
            str(pressure["coordinate_semantics"])
        ]
    )
    # Absent => physical Mach, so no existing vehicle changes behaviour.
    surface_mach = profile.get("surface_mach_coordinate")
    if surface_mach is not None:
        cfg.set_surface_mach_coordinate(
            _SURFACE_MACH_COORDINATE_TO_INT[
                str(surface_mach["semantics"])
            ],
            float(surface_mach.get("reference_speed_mps", 330.0)),
        )
    output = profile.get("output_allocation")
    if output is not None:
        d2r = math.pi / 180.0
        cfg.configure_output_allocation(
            float(output["channel_budget_deg"]) * d2r,
            float(output["minimum_yaw_deg"]) * d2r,
            float(output["minimum_pitch_deg"]) * d2r,
            float(output["minimum_roll_deg"]) * d2r,
            float(output["fin_limit_deg"]) * d2r,
            float(output["terminal_fin_limit_deg"]) * d2r,
            float(output["terminal_fin_limit_qbar_pa"]),
            bool(output["zero_pitch_yaw_in_ballistic"]),
            bool(output["boost_alpha_roll_guard_enabled"]),
            float(output["boost_alpha_guard_start_s"]),
            float(output["boost_alpha_guard_qbar_pa"]),
            float(output["boost_alpha_trip_deg"]) * d2r,
            float(output["boost_alpha_roll_limit_deg"]) * d2r,
        )

    for phase_name, phase_page in profile["phases"].items():
        phase = _PHASE_TO_INT[phase_name]
        rate_filter = phase_page["rate_filter"]
        cfg.set_profile_phase_rate_filter(
            phase,
            _FILTER_KIND_TO_INT[rate_filter["kind"]],
            float(rate_filter["alpha_roll"]),
            float(rate_filter["alpha_pitch"]),
            float(rate_filter["alpha_yaw"]),
            float(rate_filter["lead_state_feedback"]),
            float(rate_filter["lead_output_prev"]),
            float(rate_filter["lead_output_raw"]),
            _FILTER_INITIAL_STATE_TO_INT[rate_filter["initial_state"]],
        )
        frame = phase_page["frame"]
        cfg.set_profile_phase_frame(
            phase,
            _RATE_AXIS_CONVENTION_TO_INT[frame["rate_axis_convention"]],
            bool(frame["rotate_rates_by_bank"]),
            bool(frame["rotate_output_by_bank"]),
        )
        cfg.set_profile_phase_yaw_command_axis_convention(
            phase,
            _YAW_COMMAND_AXIS_CONVENTION_TO_INT[
                frame["yaw_command_axis_convention"]
            ],
        )
        cfg.set_profile_phase_angular_rate_reference(
            phase,
            _ANGULAR_RATE_REFERENCE_TO_INT[
                frame["angular_rate_reference"]
            ],
        )
        cfg.set_profile_phase_roll_attitude_reference(
            phase,
            _ROLL_ATTITUDE_REFERENCE_TO_INT[
                frame["roll_attitude_reference"]
            ],
        )
        cfg.set_profile_phase_pitch_rate_feedback(
            phase,
            _PITCH_RATE_FEEDBACK_TO_INT[frame["pitch_rate_feedback"]],
        )
        inner = phase_page["inner_rate_integrator"]
        cfg.set_profile_phase_inner_rate_integrator(
            phase,
            bool(inner["enabled"]),
            float(inner["pitch_limit_bias_rad"]),
            float(inner["pitch_limit_slope_rad_per_pa"]),
            float(inner["yaw_limit_bias_rad"]),
            float(inner["yaw_limit_slope_rad_per_pa"]),
            bool(inner.get("pitch_enabled", True)),
            bool(inner.get("yaw_enabled", True)),
        )
        roll = phase_page["roll_loop"]
        cfg.set_profile_phase_roll_loop(
            phase,
            float(roll["k_p_qinv"]),
            float(roll["k_i_qinv"]),
            float(roll["q_floor_pa"]),
            float(roll["angle_sat_bias_rad"]),
            float(roll["angle_sat_slope_rad_per_pa"]),
            float(roll["angle_sat_knee_qbar_pa"]),
            float(roll["angle_sat_cap_rad"]),
            float(roll["integ_limit_rad"]),
            float(roll["integ_limit_lowq_rad"]),
            float(roll["integ_lowq_qbar_pa"]),
        )
        accel = phase_page["accel_feedback"]
        output_semantics = str(accel["output_semantics"])
        if output_semantics not in _ACCEL_FEEDBACK_OUTPUT_SEMANTICS_TO_INT:
            raise ValueError(
                "unsupported FRG acceleration-feedback output_semantics: "
                f"{output_semantics!r}"
            )
        cfg.set_profile_phase_accel_feedback(
            phase,
            float(accel["alpha"]),
            float(accel["gain"]),
            bool(accel["rotate_by_bank"]),
            float(accel["pitch_command_sign"]),
            float(accel["yaw_command_sign"]),
            _ACCEL_FEEDBACK_OUTPUT_SEMANTICS_TO_INT[output_semantics],
            float(accel["normalization_gravity_mps2"]),
        )

    for phase_name, regimes in profile["regime_gains"].items():
        phase = _PHASE_TO_INT[phase_name]
        for regime_name, bands in regimes.items():
            for band_index, page in enumerate(bands):
                channels: List[List[float]] = []
                for channel in (
                    "k_att", "k_rate", "k_int", "k_roll",
                    "k_att_yaw", "k_rate_yaw", "k_int_yaw",
                    "k_inner_pitch", "k_inner_yaw",
                    "k_roll_att", "k_roll_int",
                ):
                    num, den = _profile_gain_to_num_den(page, channel)
                    channels.extend((num, den))
                cfg.set_regime_rational_gains(
                    phase,
                    _REGIME_TO_INT[regime_name],
                    band_index,
                    *channels,
                    float(page["q_floor_pa"]),
                    float(page.get("q_min_pa") or 0.0),
                    float(page.get("q_max_pa") or 0.0),
                    float(page.get("transition_blend_s") or 0.0),
                )
                cfg.set_regime_transition_time_origin(
                    phase,
                    _REGIME_TO_INT[regime_name],
                    band_index,
                    _TRANSITION_TIME_ORIGIN_TO_INT[
                        str(page.get("transition_time_origin", "regime_entry"))
                    ],
                )
                for channel_name, surface in (
                    page.get("gain_surfaces") or {}
                ).items():
                    cfg.set_regime_gain_surface(
                        phase,
                        _REGIME_TO_INT[regime_name],
                        band_index,
                        _GAIN_CHANNEL_TO_INT[channel_name],
                        [float(value) for value in surface["mach_axis"]],
                        [float(value)
                         for value in surface["altitude_axis_m"]],
                        [float(value) for value in surface["values"]],
                        float(surface["output_scale"]),
                    )
                _apply_gain_limits(
                    page,
                    lambda channel, limit, *, _phase=phase,
                    _regime=_REGIME_TO_INT[regime_name],
                    _band=band_index: cfg.set_regime_gain_limit(
                        _phase, _regime, _band, channel, limit
                    ),
                )
                _apply_explicit_transition_from(
                    page,
                    lambda channel, value, *, _phase=phase,
                    _regime=_REGIME_TO_INT[regime_name],
                    _band=band_index: cfg.set_regime_transition_from_gain(
                        _phase, _regime, _band, channel, value
                    ),
                )
                _apply_transition_blend_max_fraction(
                    page,
                    lambda channel, fraction, *, _phase=phase,
                    _regime=_REGIME_TO_INT[regime_name],
                    _band=band_index:
                    cfg.set_regime_transition_blend_max_fraction(
                        _phase, _regime, _band, channel, fraction
                    ),
                )
                _apply_transition_from_previous_edge_source(
                    page,
                    lambda destination, source, scale, *, _phase=phase,
                    _regime=_REGIME_TO_INT[regime_name],
                    _band=band_index:
                    cfg.set_regime_transition_from_previous_edge_source(
                        _phase, _regime, _band, destination, source, scale
                    ),
                )
                _apply_regime_entry_latched_scale(
                    page,
                    lambda channel, scale, *, _phase=phase,
                    _regime=_REGIME_TO_INT[regime_name],
                    _band=band_index:
                    cfg.set_regime_entry_latched_gain_scale(
                        _phase, _regime, _band, channel, scale
                    ),
                )
                _apply_regime_entry_latched_from(
                    page,
                    lambda destination, source, scale, retain, *, _phase=phase,
                    _regime=_REGIME_TO_INT[regime_name],
                    _band=band_index:
                    cfg.set_regime_entry_latched_gain_source(
                        _phase, _regime, _band, destination, source, scale,
                        retain
                    ),
                )


def _load_props(preset: str) -> Optional[Dict[str, Any]]:
    """Read the full rocket_properties.yaml for `preset`, or None."""
    yaml_path = _ROCKET_DATA_ROOT / preset / "rocket_properties.yaml"
    if not yaml_path.is_file():
        return None
    try:
        props = yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return None
    return props if isinstance(props, dict) else None


def _stage_catalog_paths(
    preset: str, props: Dict[str, Any], *, purpose: str
) -> Tuple[Path, Path]:
    """Resolve boost/post-separation stage manifests from the parent catalog."""
    rocket_dir = _ROCKET_DATA_ROOT / preset
    stages = props.get("stages")
    if not isinstance(stages, list) or not stages:
        raise ValueError(
            f"FRG: {preset!r} has no catalog stages for {purpose} binding"
        )

    stage_ids: List[str] = []
    for index, stage in enumerate(stages):
        stage_id = stage.get("stage_id") if isinstance(stage, dict) else None
        if not isinstance(stage_id, str) or not stage_id.strip():
            raise ValueError(
                f"FRG: {preset!r} stage {index} has no stage_id for "
                f"{purpose} binding"
            )
        stage_ids.append(stage_id.strip())
    return (
        rocket_dir / "stages" / stage_ids[0] / "rocket_properties.yaml",
        rocket_dir / "stages" / stage_ids[-1] / "rocket_properties.yaml",
    )


def _roll_control_signs_from_catalog(
    preset: str, props: Dict[str, Any]
) -> Tuple[float, float]:
    """Derive boost/post-separation roll signs from the plant aero tables."""
    from .presets import roll_control_effectiveness_slope_from_catalog

    boost_yaml, post_sep_yaml = _stage_catalog_paths(
        preset, props, purpose="roll-sign"
    )
    boost_slope = roll_control_effectiveness_slope_from_catalog(boost_yaml)
    post_sep_slope = roll_control_effectiveness_slope_from_catalog(post_sep_yaml)
    return (
        1.0 if boost_slope > 0.0 else -1.0,
        1.0 if post_sep_slope > 0.0 else -1.0,
    )


def _transverse_control_signs_from_catalog(
    preset: str, props: Dict[str, Any]
) -> Tuple[float, float, float, float]:
    """Derive canonical direct-fin pitch/yaw signs for both active stages.

    Source Cmd is the signed pitch-moment derivative. Canonical body yaw is
    about body +Z=-source +Y, so its derivative is exactly -Cmd.
    """
    from .presets import (
        pitch_yaw_control_effectiveness_slope_from_catalog,
    )

    boost_yaml, post_sep_yaml = _stage_catalog_paths(
        preset, props, purpose="pitch/yaw-sign"
    )
    boost_slope = pitch_yaw_control_effectiveness_slope_from_catalog(boost_yaml)
    post_sep_slope = pitch_yaw_control_effectiveness_slope_from_catalog(
        post_sep_yaml
    )
    pitch_boost = 1.0 if boost_slope > 0.0 else -1.0
    pitch_post_sep = 1.0 if post_sep_slope > 0.0 else -1.0
    return (
        pitch_boost,
        pitch_post_sep,
        -pitch_boost,
        -pitch_post_sep,
    )


def _terminal_from_props(
    props: Dict[str, Any]
) -> Optional[Tuple[float, float, float, float]]:
    """Extract the shared vertical terminal biased-path parameters.

    Source: frg_guidance.terminal.{N, impact_angle_deg, tau_pn_s, accel_limit_g}.
    Returns (N, impact_angle_deg, tau_pn_s, accel_limit_g) or None when absent
    (⇒ terminal stays neutral, Rule #20: inert until the catalog carries it).
    """
    guid = props.get("frg_guidance")
    if not isinstance(guid, dict):
        return None
    term = guid.get("terminal")
    if not isinstance(term, dict):
        return None
    try:
        n = float(term["N"])
        impact = float(term["impact_angle_deg"])
    except (KeyError, TypeError, ValueError):
        return None
    try:
        tau = float(term.get("tau_pn_s", 10.0))
        accel = float(term.get("accel_limit_g", 35.0))
    except (TypeError, ValueError):
        return None
    return n, impact, tau, accel


_TERMINAL_YAW_LAWS = {
    "proportional_navigation": 0,
    "los_rate": 1,
}

_TERMINAL_PITCH_LAWS = {
    "biased_proportional_navigation": 0,
    "los_rate_acceleration": 1,
}

_TERMINAL_PITCH_AXES = {
    "unsigned_horizontal_magnitude": 0,
    "launch_to_target_axis": 1,
}

_TERMINAL_PITCH_GATES = {
    "none": 0,
    "target_ahead_and_not_above": 1,
    "positive_target_axis_velocity": 2,
}

_TERMINAL_YAW_GATES = {
    "none": 0,
    "positive_target_axis_velocity": 1,
}
_TERMINAL_GRAVITY_COMPENSATION = {
    "flight_path_cosine": 0,
    "body_attitude_projection": 1,
}


def _apply_terminal_law_details(cfg: Any, term: Dict[str, Any]) -> None:
    """Apply the typed yaw law + pressure-history command envelope."""
    pitch_law = str(
        term.get("pitch_law", "biased_proportional_navigation")
    )
    if pitch_law not in _TERMINAL_PITCH_LAWS:
        raise ValueError(
            f"unsupported FRG terminal pitch_law: {pitch_law!r}"
        )
    if pitch_law == "los_rate_acceleration":
        required_pitch = (
            "pitch_los_rate_scale",
            "pitch_los_rate_gain",
            "pitch_range_squared_floor_m2",
        )
        missing_pitch = [
            name for name in required_pitch if term.get(name) is None
        ]
        if missing_pitch:
            raise ValueError(
                "FRG terminal pitch contract missing: "
                + ", ".join(missing_pitch)
            )
        cfg.set_terminal_pitch_law(
            _TERMINAL_PITCH_LAWS[pitch_law],
            float(term["pitch_los_rate_scale"]),
            float(term["pitch_los_rate_gain"]),
            float(term["pitch_range_squared_floor_m2"]),
        )

    yaw_law = term.get("yaw_law")
    if yaw_law is not None:
        if yaw_law not in _TERMINAL_YAW_LAWS:
            raise ValueError(f"unsupported FRG terminal yaw_law: {yaw_law!r}")
        required = (
            "yaw_los_rate_gain",
            "yaw_command_sign",
            "yaw_accel_limit_g",
            "vertical_range_floor_m",
            "horizontal_range_floor_m",
        )
        missing = [name for name in required if term.get(name) is None]
        if missing:
            raise ValueError(
                "FRG terminal yaw contract missing: " + ", ".join(missing)
            )
        cfg.set_terminal_yaw_law(
            _TERMINAL_YAW_LAWS[str(yaw_law)],
            float(term["yaw_los_rate_gain"]),
            float(term["yaw_command_sign"]),
            float(term["yaw_accel_limit_g"]),
            float(term["vertical_range_floor_m"]),
            float(term["horizontal_range_floor_m"]),
        )

    pitch_axis = str(
        term.get("pitch_axis", "unsigned_horizontal_magnitude")
    )
    pitch_gate = str(term.get("pitch_gate", "none"))
    yaw_gate = str(term.get("yaw_gate", "none"))
    gravity_compensation = str(
        term.get("gravity_compensation", "flight_path_cosine")
    )
    try:
        cfg.set_terminal_geometry_policy(
            _TERMINAL_PITCH_AXES[pitch_axis],
            _TERMINAL_PITCH_GATES[pitch_gate],
            _TERMINAL_YAW_GATES[yaw_gate],
            _TERMINAL_GRAVITY_COMPENSATION[gravity_compensation],
        )
    except KeyError as exc:
        raise ValueError(
            f"unsupported FRG terminal geometry policy: {exc.args[0]!r}"
        ) from exc

    envelope = term.get("command_envelope")
    if envelope is None:
        return
    if not isinstance(envelope, dict):
        raise ValueError("FRG terminal command_envelope must be an object")
    q_floor_pa = float(envelope.get("q_floor_pa", 1.0))
    cfg.clear_terminal_command_envelope()
    for regime_name, falling_q in (("rising_q", False), ("falling_q", True)):
        bands = envelope.get(regime_name)
        if not isinstance(bands, list) or not bands:
            raise ValueError(
                f"FRG terminal command_envelope.{regime_name} must be non-empty"
            )
        for band in bands:
            if not isinstance(band, dict):
                raise ValueError(
                    f"FRG terminal {regime_name} band must be an object"
                )
            curves = []
            for curve_name in (
                "bias_limit_g",
                "pitch_limit_g",
                "yaw_limit_g",
            ):
                curve = band.get(curve_name)
                if not isinstance(curve, dict):
                    raise ValueError(
                        f"FRG terminal band missing {curve_name}"
                    )
                curves.append(
                    (
                        [float(value) for value in curve.get("num", [])],
                        [float(value) for value in curve.get("den", [1.0])],
                    )
                )
            cfg.add_terminal_command_envelope_band(
                falling_q,
                float(band.get("q_min_pa", 0.0)),
                float(band.get("q_max_pa", 0.0)),
                curves[0][0],
                curves[0][1],
                curves[1][0],
                curves[1][1],
                curves[2][0],
                curves[2][1],
                q_floor_pa,
            )


def _boost_velocity_trim_from_props(
    props: Dict[str, Any]
) -> Optional[Dict[str, Any]]:
    """Extract the v4 velocity-loss boost trim (theta_p/psi_p).

    The typed block distinguishes the guidance datum Teta0 from the physical
    launcher attitude and carries an entirely catalog-owned shaping policy.
    None means fully inactive table tracking.
    """
    guid = props.get("frg_guidance")
    if not isinstance(guid, dict):
        return None
    boost = guid.get("boost")
    if not isinstance(boost, dict):
        return None
    vtrim = boost.get("velocity_trim")
    if not isinstance(vtrim, dict):
        return None
    from .schemas import FrgBoostVelocityTrimWire

    typed = FrgBoostVelocityTrimWire.model_validate(vtrim).model_dump()
    vburn = float(typed["burnout_speed_mps"])
    lat = float(typed["lateral_ref_speed_mps"])
    if vburn <= 0.0 and lat == 0.0:
        return None  # nothing active ⇒ pure table tracking
    return typed


def _trim_tri_state(value: Optional[bool]) -> int:
    """Map the wire's None/False/True guard onto the C++ closed enum."""
    if value is None:
        return 0
    return 2 if value else 1


def _install_boost_trim_rule(cfg: Any, stage_index: int, rule: Dict[str, Any]) -> None:
    value_min = rule.get("value_min_deg")
    value_max = rule.get("value_max_deg")
    pitch_min = rule.get("reference_pitch_min_deg")
    pitch_max = rule.get("reference_pitch_max_deg")
    cfg.add_boost_trim_rule(
        stage_index,
        value_min is not None,
        float(value_min or 0.0),
        value_max is not None,
        float(value_max or 0.0),
        pitch_min is not None,
        float(pitch_min or 0.0),
        pitch_max is not None,
        float(pitch_max or 0.0),
        _trim_tri_state(rule.get("require_guided")),
        _trim_tri_state(rule.get("require_trajectory_raise")),
        float(rule["scale"]),
        bool(rule["use_coefficient"]),
        bool(rule["assign"]),
    )


def _install_boost_velocity_trim(cfg: Any, trim: Dict[str, Any]) -> None:
    """Project the validated generic wire policy into the native config."""
    cfg.set_boost_velocity_trim(
        float(trim["burnout_speed_mps"]),
        float(trim["kv"]),
        float(trim["lateral_ref_speed_mps"]),
        float(trim["k_lateral"]),
        float(trim["reference_pitch_deg"]),
        float(trim["pitch_ramp_s"]),
        bool(trim["guided_mode"]),
        bool(trim["trajectory_raise_enabled"]),
    )

    theta_min = trim.get("theta_trim_min_deg")
    theta_max = trim.get("theta_trim_max_deg")
    psi_limit = trim.get("psi_trim_limit_deg")
    cfg.set_boost_trim_limits(
        theta_min is not None and theta_max is not None,
        float(theta_min or 0.0),
        float(theta_max or 0.0),
        psi_limit is not None,
        float(psi_limit or 0.0),
        float(trim["psi_ramp_s"]),
        float(trim["lateral_deadband"]),
        float(trim["command_fade_in_start_s"]),
        float(trim["command_fade_in_end_s"]),
    )

    for rule in trim["speed_bias"]:
        pitch_min = rule.get("reference_pitch_min_deg")
        pitch_max = rule.get("reference_pitch_max_deg")
        cfg.add_boost_speed_bias_rule(
            pitch_min is not None,
            float(pitch_min or 0.0),
            pitch_max is not None,
            float(pitch_max or 0.0),
            _trim_tri_state(rule.get("require_guided")),
            float(rule["bias_mps"]),
        )

    shape = trim.get("shape")
    if isinstance(shape, dict):
        coefficient_num = [float(value) for value in shape["coefficient_num"]]
        coefficient_den = [float(value) for value in shape["coefficient_den"]]
        if coefficient_num:
            cfg.set_boost_trim_shape_coefficient(
                coefficient_num,
                coefficient_den,
                float(shape["coefficient_scale"]),
            )
        for stage_index, stage in enumerate(shape["stages"]):
            for rule in stage:
                _install_boost_trim_rule(cfg, stage_index, rule)

    for rule in trim["post_ramp_rules"]:
        _install_boost_trim_rule(cfg, -1, rule)


def _stage_machine_tuple(
    sm: Any,
) -> Optional[Tuple[float, float, float, float, float, float, int, int]]:
    """Validate one stage-machine block → the C++ argument tuple.

    Shared by the catalog path (``frg_guidance.stage_machine``) and the operator
    path (``frg_params.stage_machine``) so the two can never disagree on
    validation, defaults or the active/inactive rule (Rule #23).

    Returns None when the block is absent or INACTIVE (t_boost1_end_s ≤ 0 or
    t_sustain_end_s ≤ t_boost1_end_s) ⇒ the reserve core keeps mapping the
    primary FlightPhase (Rule #20).
    """
    if not isinstance(sm, dict):
        return None
    from .schemas import FrgStageMachineWire

    typed = FrgStageMachineWire.model_validate(sm).model_dump()
    t_b1 = float(typed["t_boost1_end_s"])
    t_sus = float(typed["t_sustain_end_s"])
    if t_b1 <= 0.0 or t_sus <= t_b1:
        return None  # inactive ⇒ fall back to the primary FlightPhase mapping
    return (
        t_b1,
        t_sus,
        float(typed["terminal_qbar_pa"]),
        float(typed["atmos_floor_qbar_pa"]),
        float(typed["guid_start_s"]),
        float(typed["midcourse_entry_command_ramp_s"]),
        1 if typed["pressure_sample_boundary"] == "previous_scheduler_tick" else 0,
        1 if typed["actuator_phase_boundary"] == "previous_controller_tick" else 0,
    )


def _install_stage_machine(cfg: Any, values: Optional[Tuple[Any, ...]]) -> None:
    """Push one validated stage-machine tuple onto the config."""
    if values is None:
        return
    cfg.set_stage_machine(*values[:5])
    cfg.set_midcourse_entry_command_ramp(values[5])
    cfg.set_stage_machine_causal_ordering(values[6], values[7])


def _stage_machine_from_props(
    props: Dict[str, Any]
) -> Optional[Tuple[float, float, float, float, float, float, int, int]]:
    """Extract the v4 M_stage() phase-machine thresholds from the catalog.

    Source: frg_guidance.stage_machine.{t_boost1_end_s, t_sustain_end_s,
    terminal_qbar_pa, atmos_floor_qbar_pa, guid_start_s,
    midcourse_entry_command_ramp_s, pressure_sample_boundary,
    actuator_phase_boundary}. This is what lets the v4 s_s==2 sustain window
    (which gates theta_p/psi_p + the Boost2 pages) be reached on any airframe,
    matching v4 independently of the primary phase estimator.

    An operator-authored ``frg_params.stage_machine`` overrides this; see
    ``_apply_frg_params``.
    """
    guid = props.get("frg_guidance")
    if not isinstance(guid, dict):
        return None
    return _stage_machine_tuple(guid.get("stage_machine"))


def _gama_correction_from_props(
    props: Dict[str, Any]
) -> Optional[
    Tuple[
        Tuple[float, float, float, float, float, float],
        Optional[Tuple[List[float], List[float], List[float], List[float]]],
    ]
]:
    """Extract the v4 midcourse trajectory-shaping correction (Gama_correction).

    Source: frg_guidance.gama_correction.{L_x, L_y, L_v, L_gama, clamp_rad,
    ramp_s, reference.{time_s, downrange_m, altitude_m, speed_mps}}.

    Returns ((L_x, L_y, L_v, L_gama, clamp_rad, ramp_s), reference) where
    reference is (time_s, downrange_m, altitude_m, speed_mps) or None, or None
    when the block is absent. L_gama ≤ 0 or an empty reference ⇒ the C++ law
    stays inactive (Δγ = 0, Rule #20). HONESTY: v4 defined but never called
    this — a NEW opt-in capability, not restored v4 behaviour (Rule #36/#109).
    """
    guid = props.get("frg_guidance")
    if not isinstance(guid, dict):
        return None
    gama = guid.get("gama_correction")
    if not isinstance(gama, dict):
        return None
    try:
        gains = (
            float(gama.get("L_x", 0.0) or 0.0),
            float(gama.get("L_y", 0.0) or 0.0),
            float(gama.get("L_v", 0.0) or 0.0),
            float(gama.get("L_gama", 0.0) or 0.0),
            float(gama.get("clamp_rad", 0.07)),
            float(gama.get("ramp_s", 3.0)),
        )
    except (TypeError, ValueError):
        return None
    return gains, _gama_reference_arrays(gama.get("reference"))


def _gama_reference_arrays(
    ref: Any,
) -> Optional[Tuple[List[float], List[float], List[float], List[float]]]:
    """Parse a gama-correction reference block → 4 aligned float arrays or None."""
    if not isinstance(ref, dict):
        return None
    t = ref.get("time_s")
    dr = ref.get("downrange_m")
    al = ref.get("altitude_m")
    sp = ref.get("speed_mps")
    if not all(isinstance(x, list) for x in (t, dr, al, sp)):
        return None
    n = min(len(t), len(dr), len(al), len(sp))
    if n == 0:
        return None
    return (
        [float(x) for x in t[:n]],
        [float(x) for x in dr[:n]],
        [float(x) for x in al[:n]],
        [float(x) for x in sp[:n]],
    )


def _rate_filter_from_props(
    props: Dict[str, Any]
) -> Optional[Tuple[float, float, float]]:
    """Extract the v4 body-rate EMA filter (Wx/Wy/Wz_filter, PILOT.CPP:805).

    Source: frg_guidance.rate_filter.{alpha_roll, alpha_pitch, alpha_yaw}.
    Each alpha is the EMA weight on the fresh sample (filtered = a*raw +
    (1-a)*prev). alpha = 1 (default/absent) ⇒ passthrough (no filtering,
    Rule #20 bit-identical). Returns (alpha_roll, alpha_pitch, alpha_yaw) or
    None when the block is absent. This is CONTROL, not guidance. HONESTY: v4
    uses this every tick (NOT dead code) but PHASE-schedules the coefficients +
    adds a 2nd-order terminal lead; this single per-axis EMA is a declared
    simplification that must be measured (Rule #34/#36).
    """
    guid = props.get("frg_guidance")
    if not isinstance(guid, dict):
        return None
    rf = guid.get("rate_filter")
    if not isinstance(rf, dict):
        return None
    try:
        return (
            float(rf.get("alpha_roll", 1.0)),
            float(rf.get("alpha_pitch", 1.0)),
            float(rf.get("alpha_yaw", 1.0)),
        )
    except (TypeError, ValueError):
        return None


def _roll_loop_from_props(
    props: Dict[str, Any]
) -> Optional[Tuple[float, float, float, float, float, float, float, float, float, float]]:
    """Extract the v4 roll-ANGLE PI loop (PILOT.CPP:898-906).

    Source: frg_guidance.roll_loop.{k_p_qinv, k_i_qinv, q_floor_pa,
    angle_sat_bias_rad, angle_sat_slope_rad_per_pa, angle_sat_knee_qbar_pa,
    angle_sat_cap_rad, integ_limit_rad, integ_limit_lowq_rad,
    integ_lowq_qbar_pa}. The PI gains are authored Q-INVARIANT (k = K*q_design);
    the loop divides by max(qbar, q_floor_pa) to recover physical authority
    proportional to qbar (v4 K=base/q). BOTH PI gains 0 (default/absent) ⇒
    INACTIVE (rate-only roll, Rule #20 bit-identical). angle_sat_* is the v4
    Roll_sat clamp on the ANGLE error -- the SEMANTIC CORRECTION (v4 clamps the
    angle, not the fin). Returns the 10-tuple or None when the block is absent.
    This is CONTROL. HONESTY: v4 q-schedules K_p/K_i by phase; this single
    q-normalised pair is a declared simplification that must be measured
    (Rule #34/#36).
    """
    guid = props.get("frg_guidance")
    if not isinstance(guid, dict):
        return None
    rl = guid.get("roll_loop")
    if not isinstance(rl, dict):
        return None
    try:
        return (
            float(rl.get("k_p_qinv", 0.0)),
            float(rl.get("k_i_qinv", 0.0)),
            float(rl.get("q_floor_pa", 1.0)),
            float(rl.get("angle_sat_bias_rad", 0.0)),
            float(rl.get("angle_sat_slope_rad_per_pa", 0.0)),
            float(rl.get("angle_sat_knee_qbar_pa", 0.0)),
            float(rl.get("angle_sat_cap_rad", 0.0)),
            float(rl.get("integ_limit_rad", 0.0)),
            float(rl.get("integ_limit_lowq_rad", 0.0)),
            float(rl.get("integ_lowq_qbar_pa", 0.0)),
        )
    except (TypeError, ValueError):
        return None


def _saturation_block_from_props(props: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Locate the per-phase FRG saturation block in a catalog props dict.

    Preferred location is ``frg_gain_schedule.saturation`` (per-phase, co-located
    with the gains); ``frg_guidance.saturation`` is accepted as a fallback for
    older catalogs. Returns the raw dict or None.
    """
    sched = props.get("frg_gain_schedule")
    if isinstance(sched, dict) and isinstance(sched.get("saturation"), dict):
        return sched["saturation"]
    guid = props.get("frg_guidance")
    if isinstance(guid, dict) and isinstance(guid.get("saturation"), dict):
        return guid["saturation"]
    return None


# integ_reset string → FrgIntegratorReset value (v4 coast HoldZero, else Free).
_INTEG_RESET_HOLD = "hold_zero"


def _apply_saturation(cfg: Any, sat: Any, m13_py: Any) -> None:
    """Apply the v4 PILOT PER-PHASE saturation schedule + departure guard.

    ``sat`` is the frg_gain_schedule.saturation / frg_params.saturation dict:
    ``{phases: {boost_1: {...}, ...}, departure_roll_rate_rad_s,
    departure_roll_fin_rad}``. Each phase page builds a bound FrgSaturationConfig
    and installs it via ``set_phase_saturation(idx, page)``; the departure trips
    install via ``set_departure_protection``. CONTROL-loop hygiene, active every
    tick in v4. A malformed page/field is rejected loudly (Rule #13). An absent
    block ⇒ INACTIVE (bit-identical off, Rule #20).

    HONESTY (Rule #108/#109): slopes are Pa (real q̄, air-data chokepoint); the
    seeds are the ISA-converted v4 coefficients — NOT bit-exact v4 at altitude
    (declared: APPROXIMATION_REGISTRY::frg-saturation-qbar-v4-vs-isa).
    """
    if not isinstance(sat, dict):
        return
    phases = sat.get("phases")
    if isinstance(phases, dict):
        for name, page in phases.items():
            idx = _PHASE_TO_INT.get(name)
            if idx is None:
                raise ValueError(f"FRG saturation has unknown phase {name!r}")
            if not isinstance(page, dict):
                raise ValueError(
                    f"FRG saturation phase {name!r} must be an object")
            p = m13_py.gnc.FrgSaturationConfig()
            p.cmd_pitch_bias_rad = float(page.get("cmd_pitch_bias_rad", 0.0))
            p.cmd_pitch_slope_rad_per_pa = float(
                page.get("cmd_pitch_slope_rad_per_pa", 0.0))
            p.cmd_yaw_bias_rad = float(page.get("cmd_yaw_bias_rad", 0.0))
            p.cmd_yaw_slope_rad_per_pa = float(
                page.get("cmd_yaw_slope_rad_per_pa", 0.0))
            p.cmd_lowq_qbar_pa = float(page.get("cmd_lowq_qbar_pa", 0.0))
            p.cmd_lowq_pitch_mult = float(page.get("cmd_lowq_pitch_mult", 1.0))
            p.integ_pitch_lowq_limit = float(
                page.get("integ_pitch_lowq_limit", 0.0))
            p.roll_sat_bias_rad = float(page.get("roll_sat_bias_rad", 0.0))
            p.roll_sat_slope_rad_per_pa = float(
                page.get("roll_sat_slope_rad_per_pa", 0.0))
            p.roll_sat_cap_rad = float(page.get("roll_sat_cap_rad", 0.0))
            p.integ_pitch_limit = float(page.get("integ_pitch_limit", 0.0))
            p.integ_yaw_limit = float(page.get("integ_yaw_limit", 0.0))
            p.integ_yaw_gain_reciprocal_numerator = float(
                page.get("integ_yaw_gain_reciprocal_numerator", 0.0))
            p.integ_yaw_gain_reciprocal_bias = float(
                page.get("integ_yaw_gain_reciprocal_bias", 0.0))
            reset = str(page.get("integ_reset", "free")).strip().lower()
            if reset not in {"free", _INTEG_RESET_HOLD}:
                raise ValueError(
                    f"FRG saturation phase {name!r} has invalid "
                    f"integ_reset={reset!r}")
            p.integ_reset = (
                m13_py.gnc.FrgIntegratorReset.HoldZero
                if reset == _INTEG_RESET_HOLD
                else m13_py.gnc.FrgIntegratorReset.Free
            )
            cfg.set_phase_saturation(idx, p)
    rate = float(sat.get("departure_roll_rate_rad_s", 0.0))
    fin = float(sat.get("departure_roll_fin_rad", 0.0))
    if rate > 0.0 or fin > 0.0:
        cfg.set_departure_protection(rate, fin)


def _accel_feedback_from_props(
    props: Dict[str, Any]
) -> Optional[Tuple[float, float]]:
    """Extract the v4 accelerometer feedback (Azb/Ayb_filter, PILOT.CPP:851).

    Source: frg_guidance.accel_feedback.{alpha, gain}. The acceleration (outer)
    loop of the three-loop autopilot, closed in the TERMINAL phase by
    subtracting the measured filtered load factor from the PN accel command
    (CONTROL, not guidance). gain = 0 (default/absent) ⇒ OPEN loop (bit-
    identical off, Rule #20); gain > 0 closes the loop (v4 = 1.0). alpha is the
    EMA weight on the load factor (v4 = 0.25). Returns (alpha, gain) or None
    when the block is absent. HONESTY: v4 uses this every terminal tick (NOT
    dead code); this port declares roll-stabilised / terminal-only / yaw-sign
    simplifications that must be measured (Rule #34/#36/#108).
    """
    guid = props.get("frg_guidance")
    if not isinstance(guid, dict):
        return None
    af = guid.get("accel_feedback")
    if not isinstance(af, dict):
        return None
    try:
        return (
            float(af.get("alpha", 1.0)),
            float(af.get("gain", 0.0)),
        )
    except (TypeError, ValueError):
        return None


def _glide_cruise_from_props(
    props: Dict[str, Any]
) -> Optional[Dict[str, Any]]:
    """Extract the v4 terminal glide-cruise (control_altitude + homing_phase).

    Source: frg_guidance.glide_cruise. GUIDANCE: makes the Terminal phase
    GLIDING — hold a cruise altitude until the slant range to the target falls
    below homing_range_m, then blend to biased-PN. INACTIVE (bit-identical off,
    Rule #20) when cruise_altitude_m <= 0 OR homing_range_m <= 0. Returns the
    raw block for ``_install_glide_cruise``, or None when it is absent.
    HONESTY: the homing gate is range-only (v4 also gates on tgo, closing speed
    and downrange deviation) — a declared simplification that must be measured
    (Rule #34/#36).
    """
    guid = props.get("frg_guidance")
    if not isinstance(guid, dict):
        return None
    gc = guid.get("glide_cruise")
    if not isinstance(gc, dict):
        return None
    return gc


_GLIDE_GRAVITY_REFERENCE = {
    "flight_path_cosine": 0,
    "body_attitude_projection": 1,
}


def _install_glide_cruise(cfg: Any, gc: Dict[str, Any]) -> None:
    """Install one validated glide-cruise block (catalog or frg_params).

    Shared by both authoring paths so they can never disagree on defaults or
    on the recovered-shape semantics (Rule #23). Everything beyond the six
    base params defaults to the generic law, so a block that omits them stays
    bit-identical to the previous behaviour (Rule #20).
    """
    cfg.set_glide_cruise(
        float(gc.get("cruise_altitude_m", 0.0)),
        float(gc.get("homing_range_m", 0.0)),
        float(gc.get("k_alt", 0.05)),
        float(gc.get("k_alt_rate", 0.075)),
        float(gc.get("accel_limit_g", 17.5)),
        float(gc.get("blend_s", 3.0)),
    )
    cfg.set_glide_homing_gates(
        float(gc.get("homing_range_scale", 1.0)),
        float(gc.get("homing_range_max_tgo_s", 0.0)),
        float(gc.get("traveled_range_gate_m", 0.0)),
        float(gc.get("traveled_range_max_tgo_s", 0.0)),
        float(gc.get("speed_gate_mps", 0.0)),
    )

    reference = str(gc.get("gravity_reference", "flight_path_cosine"))
    if reference not in _GLIDE_GRAVITY_REFERENCE:
        raise ValueError(
            f"unsupported FRG glide gravity_reference: {reference!r}"
        )
    cfg.set_glide_cruise_shape(
        float(gc.get("outer_scale", 1.0)),
        float(gc.get("low_q_outer_scale", 0.0)),
        float(gc.get("low_q_qbar_pa", 0.0)),
        _GLIDE_GRAVITY_REFERENCE[reference],
        bool(gc.get("gravity_normalized_by_g", False)),
        float(gc.get("post_clamp_scale", 1.0)),
    )

    inner = gc.get("inner_limit")
    cfg.clear_glide_cruise_inner_limit()
    if not isinstance(inner, dict):
        return
    q_floor_pa = float(inner.get("q_floor_pa", 1.0))
    for falling_q, key in ((False, "rising_q"), (True, "falling_q")):
        for band in inner.get(key) or []:
            num, den = _gain_to_num_den(band.get("limit_g"))
            cfg.add_glide_cruise_inner_limit_band(
                falling_q,
                float(band.get("q_min_pa", 0.0)),
                float(band.get("q_max_pa", 0.0)),
                num,
                den,
                q_floor_pa,
            )


def build_fused_reserve_config(
    preset: Optional[str],
    m13_py: Any,
    *,
    frg_params: Any = None,
    launch_latitude_deg: float | None = None,
) -> Any:
    """Build a `gnc.FusedReserveConfig` from vehicle tuning + mission tables.

    Returns an EMPTY config (⇒ neutral fins) when the preset is unknown or has
    no `frg_gain_schedule`, so a fused_reserve run on a catalog without gains is
    inert rather than an error (Rule #13 surfaces the gap in the run, not a 500).

    Vehicle control tuning may come from the catalog and be overridden by
    ``frg_params``. Mission-derived tetac/psic/zm tables are accepted only from
    ``frg_params`` after the server has validated their adopted artifact
    binding; no catalog reference-table fallback exists.
    """
    cfg = m13_py.gnc.FusedReserveConfig()
    if launch_latitude_deg is not None:
        launch_latitude = float(launch_latitude_deg)
        if not math.isfinite(launch_latitude) or not -90.0 <= launch_latitude <= 90.0:
            raise ValueError(
                "launch_latitude_deg must be finite and inside [-90, 90] "
                "for inertial body-rate reconstruction"
            )
        cfg.set_launch_frame_latitude(math.radians(launch_latitude))
    # Direct/inline callers without a catalog retain an explicit legacy
    # convention. Catalog-backed runs replace every direct-control sign below
    # with values derived from the SAME per-stage aero inputs as the plant.
    cfg.set_v4_bit_identical_roll_sign()
    if not preset:
        # Even without a preset, apply inline frg_params if present.
        if frg_params is not None:
            _apply_frg_params(
                cfg, frg_params, m13_py, base_velocity_trim=None
            )
        return cfg
    props = _load_props(preset)
    if not props:
        # No catalog file found — still apply inline override if present.
        if frg_params is not None:
            _apply_frg_params(
                cfg, frg_params, m13_py, base_velocity_trim=None
            )
        return cfg
    boost_roll_sign, post_sep_roll_sign = _roll_control_signs_from_catalog(
        preset, props
    )
    (
        boost_pitch_sign,
        post_sep_pitch_sign,
        boost_yaw_sign,
        post_sep_yaw_sign,
    ) = _transverse_control_signs_from_catalog(preset, props)
    cfg.set_transverse_control_signs(
        boost_pitch_sign,
        post_sep_pitch_sign,
        boost_yaw_sign,
        post_sep_yaw_sign,
    )
    cfg.set_roll_control_sign(boost_roll_sign, post_sep_roll_sign)
    _LOG.info(
        "FRG: bound pitch, yaw, and roll signs from stage aero for "
        "rocket_id=%s: pitch=%+.0f,%+.0f yaw=%+.0f,%+.0f "
        "roll=%+.0f,%+.0f",
        preset,
        boost_pitch_sign,
        post_sep_pitch_sign,
        boost_yaw_sign,
        post_sep_yaw_sign,
        boost_roll_sign,
        post_sep_roll_sign,
    )

    # Generic vehicle control policy. This carries no mission reference tables
    # and contains no rocket-name switch; the selected catalog simply supplies
    # one validated instance of the reusable profile schema.
    _apply_causal_control_profile(cfg, props.get("frg_control_profile"))

    # Terminal vertical biased-path params — installed independently of the
    # gain schedule. The typed details below select the horizontal law and
    # pressure-history command envelope.
    term = _terminal_from_props(props)
    if term is not None:
        cfg.set_terminal_config(term[0], term[1], term[2], term[3])

    # Terminal engagement ramp (v4 k_5, GUIDANCE.cpp:930) — ramps the PN command
    # from 0→1 over engagement_ramp_s at terminal entry to prevent departure.
    guid = props.get("frg_guidance")
    if isinstance(guid, dict):
        term_block = guid.get("terminal")
        if isinstance(term_block, dict):
            _apply_terminal_law_details(cfg, term_block)
            ramp_s = term_block.get("engagement_ramp_s")
            if ramp_s is not None:
                cfg.set_terminal_engagement_ramp(float(ramp_s))

    # Boost velocity-loss trim (v4 theta_p/psi_p, GUIDANCE.cpp:139-215/340-395)
    # — a guidance-level loft/bearing trim from the speed deficit vs VburnOut,
    # latched at Boost2 entry. Installed independently of the gain schedule.
    vtrim = _boost_velocity_trim_from_props(props)
    if vtrim is not None:
        _install_boost_velocity_trim(cfg, vtrim)

    # v4 M_stage() phase-machine thresholds (GUIDANCE.cpp:97) — when authored,
    # the reserve core computes SixPhase from its own M_stage clone (matching v4
    # independently of the primary FlightPhase estimator), so the s_s==2 sustain
    # window that gates theta_p/psi_p is reachable on any airframe. INACTIVE ⇒
    # falls back to the primary FlightPhase mapping (Rule #20).
    stage_machine = _stage_machine_from_props(props)
    _install_stage_machine(cfg, stage_machine)

    # Midcourse trajectory-shaping correction (v4 Gama_correction,
    # GUIDANCE.cpp:265) — an LQR-style Δγ added to the coast pitch command.
    # Installed independently of the gain schedule (guidance-level, not control
    # gains). Inactive (L_gama ≤ 0 or empty reference) ⇒ Δγ = 0 (Rule #20).
    gama = _gama_correction_from_props(props)
    if gama is not None:
        gains, reference = gama
        cfg.set_gama_correction(*gains)
        if reference is not None:
            cfg.set_gama_reference(*reference)

    # Body-rate EMA filter (v4 Wx/Wy/Wz_filter, PILOT.CPP:805) — a CONTROL-level
    # low-pass on the measured body rates before the three-loop rate feedback.
    # Installed independently of the gain schedule. Passthrough (alpha = 1) ⇒
    # raw feedback, bit-identical when off (Rule #20).
    rate_filter = _rate_filter_from_props(props)
    if rate_filter is not None:
        cfg.set_rate_filter(*rate_filter)

    # v4 roll-ANGLE PI loop (wings-level regulator, PILOT.CPP:898-906) — a
    # CONTROL-level PI on the bank angle φ, ADDED to the rate-only roll channel
    # so a banked airframe is driven back to wings-level. Installed independently
    # of the gain schedule. Both PI gains 0 ⇒ INACTIVE (rate-only roll,
    # bit-identical when off, Rule #20).
    roll_loop = _roll_loop_from_props(props)
    if roll_loop is not None:
        cfg.set_roll_loop(*roll_loop)

    # v4 accelerometer feedback (Azb/Ayb_filter): the acceleration (outer) loop
    # of the three-loop autopilot, closed in the terminal phase. OPEN loop by
    # default (gain = 0) ⇒ command passes through, bit-identical when off
    # (Rule #20). v4 = alpha 0.25, gain 1.0.
    accel_feedback = _accel_feedback_from_props(props)
    if accel_feedback is not None:
        cfg.set_accel_feedback(*accel_feedback)

    # v4 terminal glide-cruise (control_altitude + homing_phase): makes the
    # Terminal phase GLIDING (altitude-hold until a range gate hands off to
    # biased-PN). INACTIVE by default (cruise_altitude_m <= 0 or homing_range_m
    # <= 0) => Terminal is biased-PN immediately, bit-identical when off
    # (Rule #20). Authored per-vehicle (HGV/glide); raj (ballistic) leaves it off.
    glide_cruise = _glide_cruise_from_props(props)
    if glide_cruise is not None:
        _install_glide_cruise(cfg, glide_cruise)

    # v4 PILOT PER-PHASE saturation + integrator anti-windup + coast hold +
    # separation reset + departure guard (CONTROL hygiene). INACTIVE by default
    # (empty pages) => un-clamped loop, bit-identical when off (Rule #20). raj
    # seeds the ISA-converted v4 per-phase values (active every tick). Slopes are
    # in Pa (real qbar, Rule #108); declared divergence from v4's non-ISA q
    # (APPROXIMATION_REGISTRY::frg-saturation-qbar-v4-vs-isa, Rule #109).
    _apply_saturation(cfg, _saturation_block_from_props(props), m13_py)

    block = props.get("frg_gain_schedule")
    if not isinstance(block, dict):
        # No catalog gains — apply inline override if present, then return.
        if frg_params is not None:
            _apply_frg_params(
                cfg, frg_params, m13_py, base_velocity_trim=vtrim
            )
        return cfg
    phases = block.get("phases")
    if not isinstance(phases, dict):
        if frg_params is not None:
            _apply_frg_params(
                cfg, frg_params, m13_py, base_velocity_trim=vtrim
            )
        return cfg

    for name, page in phases.items():
        phase_int = _PHASE_TO_INT.get(name)
        if phase_int is None or not isinstance(page, dict):
            continue
        form = str(page.get("form", "none"))
        q_floor = float(page.get("q_floor_pa", 1.0))
        if form == "none":
            continue  # leave the page empty ⇒ neutral for this phase
        if form == "q_rational":
            na, da = _gain_to_num_den(page.get("k_att"))
            nr, dr = _gain_to_num_den(page.get("k_rate"))
            ni, di = _gain_to_num_den(page.get("k_int"))
            nl, dl = _gain_to_num_den(page.get("k_roll"))
            cfg.set_phase_rational_gains(
                phase_int, na, da, nr, dr, ni, di, nl, dl, q_floor
            )
        else:  # q_norm_scalar (the default scalar form)
            cfg.set_phase_gains(
                phase_int,
                float(page.get("k_att", 0.0)),
                float(page.get("k_rate", 0.0)),
                float(page.get("k_int", 0.0)),
                float(page.get("k_roll", 0.0)),
                q_floor,
            )
        _apply_gain_limits(
            page,
            lambda channel, limit, *, _phase=phase_int:
                cfg.set_phase_gain_limit(_phase, channel, limit),
        )
        # Phase-transition blend duration (v4 k_ramp) — when entering this
        # phase, gains blend from prev→new over this many seconds.
        blend_s = page.get("transition_blend_s")
        if blend_s is not None and float(blend_s) > 0:
            cfg.set_phase_transition_blend(phase_int, float(blend_s))

    # Inline frg_params carry operator-authored gain overrides and the active
    # mission's adopted tetac/psic/zm package. Applied after catalog control
    # policy; mission tables never come from the catalog.
    if frg_params is not None:
        _apply_frg_params(
            cfg, frg_params, m13_py, base_velocity_trim=vtrim
        )
    return cfg


def resolve_fused_reserve_actuator_model(
    preset: Optional[str],
    frg_params: Any = None,
) -> Optional[Dict[str, Any]]:
    """Resolve the actuator plant paired with the effective FRG profile.

    An inline ``frg_params.control_profile`` atomically replaces the catalog
    profile; otherwise the selected catalog profile is used.  Callers invoke
    this helper only for ``gnc_mode=fused_reserve``, so the primary separated
    GNC actuator path cannot be changed by an FRG catalog field.
    """
    raw_profile: Any = None
    if preset:
        props = _load_props(preset)
        if props:
            raw_profile = props.get("frg_control_profile")

    if frg_params is not None:
        inline = (
            frg_params.model_dump()
            if hasattr(frg_params, "model_dump")
            else frg_params
        )
        if (
            isinstance(inline, dict)
            and inline.get("control_profile") is not None
        ):
            raw_profile = inline["control_profile"]

    if raw_profile is None:
        return None

    from .schemas import FrgCausalControlProfileWire

    profile = FrgCausalControlProfileWire.model_validate(raw_profile)
    if not profile.enabled or profile.actuator_model is None:
        return None
    return profile.actuator_model.model_dump()


def _apply_frg_params(
    cfg: Any,
    frg_params: Any,
    m13_py: Any,
    *,
    base_velocity_trim: Optional[Dict[str, Any]],
) -> None:
    """Apply inline FRG params (from RunRequest.frg_params) onto cfg.

    frg_params is the validated FrgParams Pydantic model (or a dict with
    the same shape). Each sub-field overrides the corresponding catalog value.
    """
    # Access as dict (Pydantic model has .model_dump(), raw dict works directly)
    p = frg_params if isinstance(frg_params, dict) else frg_params.model_dump(exclude_none=True)

    # Inline engineering fork of the generic vehicle-control profile. Mission
    # tetac/psic/zm arrays remain separate fields below.
    inline_profile = p.get("control_profile")
    if isinstance(inline_profile, dict) and inline_profile.get("enabled", True):
        inactive_legacy_fields = [
            name
            for name in (
                "phases",
                "rate_filter",
                "roll_loop",
                "accel_feedback",
            )
            if p.get(name) is not None
        ]
        if inactive_legacy_fields:
            fields = ", ".join(inactive_legacy_fields)
            raise ValueError(
                "FRG legacy fields cannot be combined with an enabled causal "
                f"control profile: {fields}; use control_profile."
                "regime_gains/control_profile.phases"
            )
    if inline_profile is not None:
        _apply_causal_control_profile(cfg, inline_profile)

    # Terminal guidance overrides
    term = p.get("terminal")
    if isinstance(term, dict):
        N = term.get("N")
        impact = term.get("impact_angle_deg")
        tau = term.get("tau_pn_s")
        accel = term.get("accel_limit_g")
        if N is not None and impact is not None and tau is not None and accel is not None:
            cfg.set_terminal_config(float(N), float(impact), float(tau), float(accel))
        _apply_terminal_law_details(cfg, term)
        ramp_s = term.get("engagement_ramp_s")
        if ramp_s is not None:
            cfg.set_terminal_engagement_ramp(float(ramp_s))

    # Boost schedule override
    time_s = p.get("boost_pitch_schedule_s")
    pitch_deg = p.get("boost_pitch_schedule_deg")
    bearing_deg = p.get("boost_bearing_schedule_deg")
    if time_s and pitch_deg:
        bearing = bearing_deg if bearing_deg else [0.0] * len(time_s)
        cfg.set_boost_reference(
            [float(x) for x in time_s],
            [float(x) for x in pitch_deg],
            [float(x) for x in bearing],
        )
        hold_pitch_deg = p.get("boost_pre_table_pitch_hold_deg")
        hold_bearing_deg = p.get("boost_pre_table_bearing_hold_deg")
        if hold_pitch_deg is not None and hold_bearing_deg is not None:
            cfg.set_boost_pre_table_hold(
                float(hold_pitch_deg), float(hold_bearing_deg)
            )

    # Mission-generated zm schedule. Unlike control gains, this is never read
    # from rocket properties: it belongs to the adopted target/launch solution.
    lateral_time_s = p.get("boost_lateral_schedule_s")
    lateral_position_m = p.get("boost_lateral_position_m")
    lateral_velocity_m_s = p.get("boost_lateral_velocity_m_s")
    lateral_k_vz = p.get("boost_lateral_k_vz")
    lateral_azimuth_deg = p.get("boost_lateral_firing_azimuth_deg")
    lateral_sign = p.get("boost_lateral_cross_track_sign")
    if (
        lateral_time_s
        and lateral_position_m
        and lateral_velocity_m_s
        and lateral_k_vz is not None
        and lateral_azimuth_deg is not None
        and lateral_sign is not None
    ):
        cfg.set_lateral_deviation(
            [float(x) for x in lateral_time_s],
            [float(x) for x in lateral_position_m],
            [float(x) for x in lateral_velocity_m_s],
            float(lateral_k_vz),
            math.radians(float(lateral_azimuth_deg)),
            float(lateral_sign),
        )

    # Boost velocity-loss trim override (v4 theta_p/psi_p).
    vt = p.get("boost_velocity_trim")
    runtime_vtrim = None
    if isinstance(vt, dict):
        from .schemas import FrgBoostVelocityTrimWire

        runtime_vtrim = FrgBoostVelocityTrimWire.model_validate(vt).model_dump()

    # VburnOut is a mission-reference result, not immutable vehicle policy.
    # Preserve the catalog/operator-owned gains and nonlinear shaping, but
    # replace their stale speed datum with the exact adopted artifact value.
    mission_burnout_speed = p.get("boost_burnout_reference_speed_mps")
    if mission_burnout_speed is not None:
        if runtime_vtrim is None:
            runtime_vtrim = base_velocity_trim
        if runtime_vtrim is None:
            raise ValueError(
                "mission burnout reference requires an authored boost "
                "velocity-trim policy"
            )
        runtime_vtrim = dict(runtime_vtrim)
        runtime_vtrim["burnout_speed_mps"] = float(mission_burnout_speed)
    if runtime_vtrim is not None:
        _install_boost_velocity_trim(cfg, runtime_vtrim)

    # v4 M_stage() phase-machine override (GUIDANCE.cpp:97). When active
    # (t_boost1_end_s>0 and t_sustain_end_s>t_boost1_end_s) the reserve core
    # computes its own SixPhase, matching v4 independently of the primary
    # FlightPhase estimator (so the s_s==2 sustain window that gates theta_p/
    # psi_p is reachable on any airframe). INACTIVE ⇒ primary mapping (Rule #20).
    #
    # Routed through the SAME validated helper as the catalog path, so an
    # operator block cannot bypass the FrgStageMachineWire bounds/enum checks
    # that the catalog block is held to (Rule #23, Rule #12).
    _install_stage_machine(cfg, _stage_machine_tuple(p.get("stage_machine")))

    # Midcourse trajectory-shaping correction override (v4 Gama_correction).
    gama = p.get("gama_correction")
    if isinstance(gama, dict):
        cfg.set_gama_correction(
            float(gama.get("L_x", 0.0) or 0.0),
            float(gama.get("L_y", 0.0) or 0.0),
            float(gama.get("L_v", 0.0) or 0.0),
            float(gama.get("L_gama", 0.0) or 0.0),
            float(gama.get("clamp_rad", 0.07)),
            float(gama.get("ramp_s", 3.0)),
        )
        reference = _gama_reference_arrays(gama.get("reference"))
        if reference is not None:
            cfg.set_gama_reference(*reference)

    # Body-rate EMA filter override (v4 Wx/Wy/Wz_filter, PILOT.CPP:805).
    rf = p.get("rate_filter")
    if isinstance(rf, dict):
        cfg.set_rate_filter(
            float(rf.get("alpha_roll", 1.0)),
            float(rf.get("alpha_pitch", 1.0)),
            float(rf.get("alpha_yaw", 1.0)),
        )

    # Roll-angle PI loop override (v4 PILOT.CPP:898-906). Both PI gains 0 ⇒
    # INACTIVE (rate-only roll, bit-identical off, Rule #20). angle_sat_* is the
    # v4 Roll_sat clamp on the ANGLE error (the semantic correction).
    rl = p.get("roll_loop")
    if isinstance(rl, dict):
        cfg.set_roll_loop(
            float(rl.get("k_p_qinv", 0.0)),
            float(rl.get("k_i_qinv", 0.0)),
            float(rl.get("q_floor_pa", 1.0)),
            float(rl.get("angle_sat_bias_rad", 0.0)),
            float(rl.get("angle_sat_slope_rad_per_pa", 0.0)),
            float(rl.get("angle_sat_knee_qbar_pa", 0.0)),
            float(rl.get("angle_sat_cap_rad", 0.0)),
            float(rl.get("integ_limit_rad", 0.0)),
            float(rl.get("integ_limit_lowq_rad", 0.0)),
            float(rl.get("integ_lowq_qbar_pa", 0.0)),
        )

    # Accelerometer-feedback override (v4 Azb/Ayb_filter, PILOT.CPP:851). The
    # acceleration (outer) loop, closed in the terminal phase. gain = 0 ⇒ OPEN
    # (bit-identical off, Rule #20).
    af = p.get("accel_feedback")
    if isinstance(af, dict):
        cfg.set_accel_feedback(
            float(af.get("alpha", 1.0)),
            float(af.get("gain", 0.0)),
        )

    # Glide-cruise override (v4 control_altitude + homing_phase). INACTIVE when
    # cruise_altitude_m <= 0 OR homing_range_m <= 0 (bit-identical off, Rule #20).
    gc = p.get("glide_cruise")
    if isinstance(gc, dict):
        _install_glide_cruise(cfg, gc)

    # Per-phase saturation + anti-windup + coast hold + separation reset +
    # departure guard override (v4 PILOT per-s_s clamps). Empty pages =>
    # INACTIVE (bit-identical off, Rule #20).
    _apply_saturation(cfg, p.get("saturation"), m13_py)

    # Per-phase gains override
    phases = p.get("phases")
    if not isinstance(phases, dict):
        return
    for name, page in phases.items():
        phase_int = _PHASE_TO_INT.get(name)
        if phase_int is None or not isinstance(page, dict):
            continue
        form = str(page.get("form", "none"))
        q_floor = float(page.get("q_floor_pa", 1.0))
        if form == "none":
            continue
        if form == "q_rational":
            na = [float(x) for x in (page.get("k_att_num") or [])]
            da = [float(x) for x in (page.get("k_att_den") or [1.0])]
            nr = [float(x) for x in (page.get("k_rate_num") or [])]
            dr = [float(x) for x in (page.get("k_rate_den") or [1.0])]
            ni = [float(x) for x in (page.get("k_int_num") or [])]
            di = [float(x) for x in (page.get("k_int_den") or [1.0])]
            nl = [float(x) for x in (page.get("k_roll_num") or [])]
            dl = [float(x) for x in (page.get("k_roll_den") or [1.0])]
            cfg.set_phase_rational_gains(
                phase_int, na, da, nr, dr, ni, di, nl, dl, q_floor)
        else:  # q_norm_scalar
            cfg.set_phase_gains(
                phase_int,
                float(page.get("k_att", 0.0)),
                float(page.get("k_rate", 0.0)),
                float(page.get("k_int", 0.0)),
                float(page.get("k_roll", 0.0)),
                q_floor,
            )
        _apply_gain_limits(
            page,
            lambda channel, limit, *, _phase=phase_int:
                cfg.set_phase_gain_limit(_phase, channel, limit),
        )
        blend_s = page.get("transition_blend_s")
        if blend_s is not None and float(blend_s) > 0:
            cfg.set_phase_transition_blend(phase_int, float(blend_s))
