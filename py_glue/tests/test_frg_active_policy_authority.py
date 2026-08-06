"""FRG active-policy authority and input-influence regression tests.

An enabled causal profile owns control gains through ``regime_gains``.  Legacy
``frg_params.phases`` must not be accepted beside it because those values are
not consumed by the causal runtime.
"""
from __future__ import annotations

import copy

import numpy as np
import pytest
from pydantic import ValidationError

import m13_py.jihad_py as m13_py
from m13_py.server.fused_reserve_loader import (
    _load_props,
    build_fused_reserve_config,
)
from m13_py.server.schemas import FrgParams


ROCKET_ID = "rocket_canard_warhead_raj"
GAIN_CHANNELS = (
    "k_att",
    "k_rate",
    "k_int",
    "k_roll",
    "k_att_yaw",
    "k_rate_yaw",
    "k_int_yaw",
    "k_inner_pitch",
    "k_inner_yaw",
    "k_roll_att",
    "k_roll_int",
)


def _catalog_profile() -> dict:
    props = _load_props(ROCKET_ID)
    assert props is not None
    return copy.deepcopy(props["frg_control_profile"])


def _mission_reference() -> dict:
    return {
        "boost_pitch_schedule_s": [0.0, 80.0],
        "boost_pitch_schedule_deg": [64.0, 34.0],
        "boost_bearing_schedule_deg": [67.2, 67.0],
        "boost_lateral_schedule_s": [0.0, 80.0],
        "boost_lateral_position_m": [0.0, -450.0],
        "boost_lateral_velocity_m_s": [0.0, -7.0],
        "boost_lateral_k_vz": 20.0,
        "boost_lateral_firing_azimuth_deg": 67.2,
        "boost_lateral_cross_track_sign": 1.0,
    }


def _boost_fins(profile: dict) -> np.ndarray:
    params = {
        **_mission_reference(),
        "control_profile": profile,
    }
    cfg = build_fused_reserve_config(
        ROCKET_ID,
        m13_py,
        frg_params=FrgParams.model_validate(params),
    )
    law = m13_py.gnc.FusedGnc(cfg)
    nav = m13_py.gnc.NavState()
    nav.flight_phase = 4
    nav.t = 40.0
    nav.vel_ned = np.array([620.0, 0.0, -110.0])
    nav.alt = 2000.0
    return np.asarray(list(law.compute(nav, None, 4).fin_cmd_direct))


@pytest.mark.parametrize(
    ("field", "value"),
    (
        (
            "phases",
            {
                "boost_1": {
                    "form": "q_norm_scalar",
                    "k_att": 999.0,
                    "q_floor_pa": 1.0,
                }
            },
        ),
        (
            "rate_filter",
            {"alpha_roll": 0.1, "alpha_pitch": 0.1, "alpha_yaw": 0.1},
        ),
        (
            "roll_loop",
            {
                "kp_qnorm": 99.0,
                "ki_qnorm": 98.0,
                "angle_sat_pos_rad": 1.0,
                "angle_sat_neg_rad": 1.0,
                "integ_limit": 1.0,
            },
        ),
        ("accel_feedback", {"alpha": 0.1, "gain": 97.0}),
    ),
)
def test_enabled_causal_profile_rejects_inactive_legacy_fields(
    field: str, value: object
) -> None:
    with pytest.raises(
        ValidationError,
        match=rf"legacy fields are inactive.*{field}.*control_profile",
    ):
        FrgParams.model_validate(
            {
                "control_profile": _catalog_profile(),
                field: value,
            }
        )


def test_active_regime_gain_edit_changes_fused_simulator_fin_output() -> None:
    authored = _catalog_profile()
    neutral = copy.deepcopy(authored)
    for regimes in neutral["regime_gains"].values():
        for bands in regimes.values():
            for page in bands:
                for channel in GAIN_CHANNELS:
                    page[f"{channel}_num"] = []
                    page[f"{channel}_den"] = [1.0]
                page.pop("gain_surfaces", None)
                page.pop("regime_entry_latched_scale", None)
                page.pop("regime_entry_latched_from", None)
                page.pop("transition_from_explicit", None)
                page.pop("transition_from_previous_edge_source", None)
                page.pop("transition_blend_max_fraction", None)

    authored_fins = _boost_fins(authored)
    neutral_fins = _boost_fins(neutral)

    assert np.any(np.abs(authored_fins) > 1.0e-9), authored_fins
    assert not np.allclose(authored_fins, neutral_fins), (
        authored_fins,
        neutral_fins,
    )
