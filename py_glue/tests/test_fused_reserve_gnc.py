"""J-FRG Phase A — Fused Reserve GNC selection + no-harm wiring tests.

PLANS/FUSED_RESERVE_GNC/00_FUSED_RESERVE_GNC_PLAN.md §11 (Phase A).

Proves at the factory boundary:
  1. gnc_mode="separated" (the default) leaves the chain byte-identical to a
     legacy request — the requested guidance/control are returned unchanged and
     FusedGnc is NEVER constructed (Rule #20 no-harm).
  2. gnc_mode="fused_reserve" swaps in the MERGED v4-clone core: guidance is
     FusedGnc, and the (bypassed) control slot is a passthrough autopilot.
  3. FusedGnc owns the fins directly (has_fin_cmd_direct) — the merge primitive.
     Phase A emits NEUTRAL (zero) fins; Phases B/C add the real law.

These are Rule #59 gate tests for the wiring added in Phase A.
"""
from __future__ import annotations

import copy
import math
from pathlib import Path

import pytest
import yaml

import m13_py.jihad_py as m13_py
from m13_py.server import gnc_factories
from m13_py.server.fused_reserve_loader import (
    _transverse_control_signs_from_catalog,
    _roll_control_signs_from_catalog,
    build_fused_reserve_config,
    resolve_fused_reserve_actuator_model,
)


def _mission_reference_tables(
    pitch_deg: tuple[float, float] = (64.0, 34.0),
) -> dict:
    """Small executable mission package; never sourced from the catalog."""

    return {
        "boost_pitch_schedule_s": [0.0, 80.0],
        "boost_pitch_schedule_deg": list(pitch_deg),
        "boost_bearing_schedule_deg": [67.2, 67.0],
        "boost_lateral_schedule_s": [0.0, 80.0],
        "boost_lateral_position_m": [0.0, -450.0],
        "boost_lateral_velocity_m_s": [0.0, -7.0],
        "boost_lateral_k_vz": 20.0,
        "boost_lateral_firing_azimuth_deg": 67.2,
        "boost_lateral_cross_track_sign": 1.0,
    }


class TestFusedReserveSelection:
    def test_separated_default_returns_requested_guidance_not_fused(self):
        """Default gnc_mode ⇒ the requested PN guidance, NOT FusedGnc."""
        _nav, guidance, autopilot, _alloc = gnc_factories.build_chain_for_request(
            "truth", "pn", "three-loop", "fins", dt=0.01)
        assert isinstance(guidance, m13_py.gnc.ProportionalNavigationGuidance)
        assert not isinstance(guidance, m13_py.gnc.FusedGnc)

    def test_explicit_separated_matches_default(self):
        """Passing gnc_mode='separated' explicitly is identical to the default."""
        _nav, guidance, _ap, _alloc = gnc_factories.build_chain_for_request(
            "truth", "pn", "three-loop", "fins", dt=0.01, gnc_mode="separated")
        assert isinstance(guidance, m13_py.gnc.ProportionalNavigationGuidance)
        assert not isinstance(guidance, m13_py.gnc.FusedGnc)

    def test_fused_reserve_without_adopted_package_fails_closed(self):
        """The merged core cannot start from catalog/default mission tables."""

        with pytest.raises(ValueError, match="requires an adopted mission-generated"):
            gnc_factories.build_chain_for_request(
                "truth",
                "pn",
                "three-loop",
                "fins",
                dt=0.01,
                gnc_mode="fused_reserve",
            )


class TestFusedGncDirectFin:
    def test_fused_gnc_owns_fins_directly(self):
        """FusedGnc emits a direct-fin command (the merge primitive)."""
        cfg = m13_py.gnc.FusedReserveConfig()
        cfg.set_v4_bit_identical_roll_sign()  # J-FRG-PRE-P0A-FALLBACK-PURGE
        g = m13_py.gnc.FusedGnc(cfg)
        nav = m13_py.gnc.NavState()
        cmd = g.compute(nav, None, 4)  # phase 4 = ballistic bucket
        assert cmd.has_fin_cmd_direct is True

    def test_phase_a_emits_neutral_fins(self):
        """Phase A skeleton: neutral (zero) fins across every phase index."""
        cfg = m13_py.gnc.FusedReserveConfig()
        cfg.set_v4_bit_identical_roll_sign()  # J-FRG-PRE-P0A-FALLBACK-PURGE
        g = m13_py.gnc.FusedGnc(cfg)
        nav = m13_py.gnc.NavState()
        for phase in (3, 4, 5, 6, 10, 11):
            cmd = g.compute(nav, None, phase)
            assert list(cmd.fin_cmd_direct) == [0.0, 0.0, 0.0, 0.0]

    def test_name_is_fused_reserve(self):
        cfg = m13_py.gnc.FusedReserveConfig()
        cfg.set_v4_bit_identical_roll_sign()  # J-FRG-PRE-P0A-FALLBACK-PURGE
        g = m13_py.gnc.FusedGnc(cfg)
        assert g.name == "fused-reserve"


class TestFusedReserveCatalogGains:
    """J-FRG — prove the Raj source-equation profile reaches the fins.

    catalog `frg_control_profile.regime_gains` → build config → FusedGnc →
    direct fins (Rule #98 reach + Rule #99 influence). Terminal pressure
    history selects the applicable PILOT.CPP branch; no collapsed fallback
    schedule is needed.
    """

    @staticmethod
    def _terminal_nav():
        import numpy as np
        nav = m13_py.gnc.NavState()
        nav.flight_phase = 11  # Terminal
        # v4-faithful stage machine (raj catalog) derives the phase from mission
        # time + q̄, so Terminal must be a PHYSICALLY terminal state: descending
        # (Vym<0) at high q̄ past the sustain window (t>45 s). Speed = 300 m/s so
        # q̄ = ½·ρ·v² ≈ 55125 Pa (sea level) is unchanged from the horizontal case.
        nav.vel_ned = np.array([0.0, 0.0, 300.0])   # descending ⇒ Vym=-300 m/s
        nav.omega_body = np.array([0.0, 0.1, 0.0])  # pitch rate 0.1 rad/s
        nav.t = 60.0
        return nav

    def test_catalog_rational_reaches_fins(self):
        from m13_py.server.fused_reserve_loader import build_fused_reserve_config
        cfg = build_fused_reserve_config("rocket_canard_warhead_raj", m13_py)
        cmd = m13_py.gnc.FusedGnc(cfg).compute(self._terminal_nav(), None, 11)
        fins = list(cmd.fin_cmd_direct)
        assert cmd.has_fin_cmd_direct
        # Rule #99: the authored source terminal branch drives a real deflection.
        assert any(abs(x) > 1e-9 for x in fins), fins

    def test_empty_config_stays_neutral(self):
        # No catalog gains ⇒ neutral fins (the influence control + Rule #20).
        cfg = m13_py.gnc.FusedReserveConfig()
        cfg.set_v4_bit_identical_roll_sign()  # J-FRG-PRE-P0A-FALLBACK-PURGE
        cmd = m13_py.gnc.FusedGnc(cfg).compute(self._terminal_nav(), None, 11)
        assert all(abs(x) < 1e-15 for x in cmd.fin_cmd_direct)

    def test_terminal_fin_magnitude_matches_v4_rational(self):
        # Full-profile physics check: the terminal rational k_rate is followed
        # by Raj's first-sample second-order lead output (1.22·ω).  With the
        # canonical axis convention makes this body-y rate physical pitch; the
        # X-mix carries its magnitude onto every fin.
        from m13_py.server.fused_reserve_loader import build_fused_reserve_config
        cfg = build_fused_reserve_config("rocket_canard_warhead_raj", m13_py)
        guidance = m13_py.gnc.FusedGnc(cfg)
        cmd = guidance.compute(self._terminal_nav(), None, 11)
        diag = guidance.diagnostics_snapshot()
        expected_pitch = abs(float(diag.frg_active_gains[1]) * 1.22 * 0.1)
        assert abs(float(diag.frg_virtual_fin_cmd[0])) == pytest.approx(
            expected_pitch, rel=1e-12
        )
        # The physical X-mix also carries Raj's tiny inertial roll correction;
        # recover the mixed channels instead of misclassifying that legitimate
        # roll term as a pitch-gain error.
        mixed = m13_py.gnc.forward_mix(
            cmd.fin_cmd_direct, m13_py.gnc.FinLayout.X
        )
        assert abs(float(mixed.delta_pitch)) == pytest.approx(
            expected_pitch, rel=1e-12
        )


class TestFusedReserveTerminalContract:
    """Raj terminal law is typed, catalog-backed, and visible at runtime."""

    @staticmethod
    def _terminal_raw() -> dict:
        from m13_py.server.fused_reserve_loader import _load_props

        props = _load_props("rocket_canard_warhead_raj")
        assert props is not None
        return props["frg_guidance"]["terminal"]

    def test_raj_terminal_contract_is_complete_and_fail_loud(self):
        from m13_py.server.schemas import FrgTerminalWire

        raw = self._terminal_raw()
        terminal = FrgTerminalWire.model_validate(raw)
        assert terminal.impact_angle_deg == pytest.approx(-65.0)
        assert terminal.yaw_law == "los_rate"
        assert terminal.yaw_command_sign == -1
        assert terminal.yaw_accel_limit_g == pytest.approx(15.0)
        assert terminal.vertical_range_floor_m == pytest.approx(500.0)
        assert terminal.horizontal_range_floor_m == pytest.approx(100.0)
        assert terminal.pitch_axis == "launch_to_target_axis"
        assert terminal.pitch_gate == "target_ahead_and_not_above"
        assert terminal.yaw_gate == "positive_target_axis_velocity"
        assert terminal.gravity_compensation == "body_attitude_projection"
        assert terminal.command_envelope is not None
        assert len(terminal.command_envelope.rising_q) == 3
        assert len(terminal.command_envelope.falling_q) == 1

        missing_yaw_field = copy.deepcopy(raw)
        del missing_yaw_field["yaw_command_sign"]
        with pytest.raises(ValueError, match="must be authored together"):
            FrgTerminalWire.model_validate(missing_yaw_field)

        pressure_gap = copy.deepcopy(raw)
        pressure_gap["command_envelope"]["rising_q"][1]["q_min_pa"] += 1.0
        with pytest.raises(ValueError, match="must be contiguous"):
            FrgTerminalWire.model_validate(pressure_gap)

        unknown = copy.deepcopy(raw)
        unknown["silent_fallback"] = True
        with pytest.raises(ValueError, match="extra"):
            FrgTerminalWire.model_validate(unknown)

    def test_catalog_terminal_law_and_active_limits_reach_native_diagnostics(self):
        import numpy as np

        cfg = build_fused_reserve_config(
            "rocket_canard_warhead_raj",
            m13_py,
            frg_params=_mission_reference_tables(),
        )
        guidance = m13_py.gnc.FusedGnc(cfg)
        nav = TestFusedReserveCatalogGains._terminal_nav()
        target = m13_py.gnc.TargetState()
        target.pos_ned_launch = np.array([1000.0, 200.0, 0.0])
        target.has_pos_ned_launch = True

        guidance.compute(nav, target, 11)
        diag = guidance.diagnostics_snapshot()

        assert diag.frg_terminal_yaw_law == 1
        assert 0.0 < diag.frg_terminal_pitch_limit_g < 35.0
        assert 0.0 < diag.frg_terminal_yaw_limit_g < 15.0
        assert diag.frg_terminal_bias_limit_g > 0.0
        assert (
            diag.frg_terminal_pitch_limit_g
            > diag.frg_terminal_yaw_limit_g
        )

    def test_terminal_contract_reaches_typed_rocket_api(self):
        from m13_py.server.rockets import get_properties

        props = get_properties("rocket_canard_warhead_raj")
        terminal = props.frg_terminal_guidance
        assert terminal is not None
        assert terminal.yaw_law == "los_rate"
        assert terminal.command_envelope is not None
        assert terminal.command_envelope.rising_q[0].q_min_pa == 0.0
        assert terminal.command_envelope.rising_q[-1].q_max_pa == 0.0
        saturation = props.frg_saturation
        assert saturation is not None
        terminal_control = saturation.phases["terminal"]
        assert terminal_control.cmd_pitch_slope_rad_per_pa == pytest.approx(
            2.0e-4
        )
        assert terminal_control.cmd_yaw_slope_rad_per_pa == pytest.approx(
            2.0e-4
        )


class TestFusedReserveCausalCatalogProfile:
    def test_raj_profile_is_typed_complete_and_keeps_mission_tables_out(self):
        from m13_py.server.fused_reserve_loader import (
            _boost_velocity_trim_from_props,
            _load_props,
        )
        from m13_py.server.schemas import FrgCausalControlProfileWire

        props = _load_props("rocket_canard_warhead_raj")
        assert props is not None
        raw = props["frg_control_profile"]
        profile = FrgCausalControlProfileWire.model_validate(raw)
        assert (
            profile.pressure_tracking.coordinate_semantics
            == "recovered_v4_controller_coordinate"
        )
        assert (
            profile.launch_gate.distance_metric
            == "firing_frame_longitudinal"
        )
        assert (
            profile.launch_gate.blend_gains_from_neutral_on_release
            is False
        )
        assert set(profile.phases) == {
            "boost_1", "boost_2", "midcourse_asc",
            "ballistic", "descent_low_q", "terminal",
        }
        assert set(profile.regime_gains) == set(profile.phases)
        assert profile.phases["boost_1"].rate_filter.initial_state == "zero_state"
        assert profile.phases["boost_2"].rate_filter.initial_state == "zero_state"
        assert (
            profile.phases["midcourse_asc"].rate_filter.initial_state
            == "zero_state"
        )
        assert profile.phases["terminal"].rate_filter.initial_state == "zero_state"
        assert profile.actuator_model is not None
        assert profile.actuator_model.kind == "second_order_delay"
        assert profile.actuator_model.natural_frequency_rad_s == pytest.approx(
            70.0
        )
        assert profile.actuator_model.damping_ratio == pytest.approx(0.6617)
        assert profile.actuator_model.rate_max_dps == pytest.approx(75.0)
        assert profile.actuator_model.delay_steps == 3
        assert profile.actuator_model.terminal_delay_steps == 5
        assert profile.actuator_model.delay_buffer_size == 12
        assert profile.actuator_model.rate_limit_mode == "position_derivative"
        assert (
            profile.actuator_model.integration_mode
            == "legacy_gill_output_phase_fifo"
        )
        assert profile.actuator_model.hard_stop_enabled is False
        assert profile.output_allocation is not None
        assert profile.output_allocation.channel_budget_deg == pytest.approx(
            24.0
        )
        assert profile.output_allocation.minimum_yaw_deg == pytest.approx(6.0)
        assert profile.output_allocation.minimum_pitch_deg == pytest.approx(9.0)
        assert profile.output_allocation.minimum_roll_deg == pytest.approx(9.0)
        assert profile.output_allocation.fin_limit_deg == pytest.approx(25.0)
        assert (
            profile.phases["boost_1"].accel_feedback.output_semantics
            == "recovered_previous_boundary"
        )
        assert profile.phases[
            "boost_1"
        ].accel_feedback.normalization_gravity_mps2 == pytest.approx(9.81)
        assert (
            profile.phases["terminal"].accel_feedback.output_semantics
            == "recovered_previous_boundary"
        )
        assert (
            profile.output_allocation.terminal_fin_limit_deg
            == pytest.approx(20.0)
        )
        assert (
            profile.output_allocation.terminal_fin_limit_qbar_pa
            == pytest.approx(600000.0)
        )
        assert {
            page.frame.rate_axis_convention
            for page in profile.phases.values()
        } == {"body_y_pitch_body_z_yaw"}
        assert {
            page.frame.yaw_command_axis_convention
            for page in profile.phases.values()
        } == {"legacy_fur_positive_yaw_left"}
        assert {
            page.frame.angular_rate_reference
            for page in profile.phases.values()
        } == {"body_relative_inertial"}
        assert {
            page.frame.roll_attitude_reference
            for page in profile.phases.values()
        } == {"launch_inertial"}
        assert (
            profile.phases["midcourse_asc"].frame.pitch_rate_feedback
            == "alpha_dot_gravity_compensated"
        )
        assert (
            profile.phases["descent_low_q"].frame.pitch_rate_feedback
            == "alpha_dot_gravity_compensated"
        )
        assert (
            profile.phases["ballistic"].frame.pitch_rate_feedback
            == "body_rate"
        )
        assert (
            profile.regime_gains["boost_1"]["pre_peak_low_q"][0]
            .transition_blend_s
        ) == pytest.approx(0.0)
        assert (
            profile.regime_gains["boost_1"]["pre_peak_high_q"][0]
            .regime_entry_latched_scale
        ) == {"k_att": pytest.approx(0.43093452 * 0.75)}
        boost1_high = profile.regime_gains["boost_1"]["pre_peak_high_q"]
        assert [(page.q_min_pa, page.q_max_pa) for page in boost1_high] == [
            (0.0, 400000.0),
            (400000.0, 488000.0),
            (488000.0, 500000.0),
            (500000.0, 550000.0),
            (550000.0, 0.0),
        ]
        assert [page.k_att_yaw_num[0] for page in boost1_high] == pytest.approx(
            [0.1575, 0.21, 0.1575, 0.11552835, 0.11552835]
        )
        assert boost1_high[1].k_int_yaw_num == pytest.approx([1.46247e-05])
        assert boost1_high[4].k_rate_yaw_num == pytest.approx(
            [1.043843472, 8.6986956e-06]
        )
        assert (
            profile.regime_gains["boost_1"]["post_peak"][0]
            .regime_entry_latched_scale
        ) == {
            "k_att": pytest.approx(0.0387),
            "k_rate": pytest.approx(2.999945685),
            "k_int": pytest.approx(1.17),
            "k_att_yaw": pytest.approx(0.5),
        }
        assert (
            profile.regime_gains["boost_1"]["post_peak"][0]
            .transition_blend_max_fraction
        ) == {
            "k_rate_yaw": pytest.approx(0.08),
            "k_int_yaw": pytest.approx(0.08),
        }
        assert (
            profile.regime_gains["boost_1"]["post_peak"][0]
            .transition_time_origin
            == "previous_sample_boundary"
        )
        assert (
            {
                channel: contract.model_dump()
                for channel, contract in (
                    profile.regime_gains["boost_1"]["post_peak"][0]
                    .regime_entry_latched_from or {}
                ).items()
            }
        ) == {
            "k_inner_pitch": {
                "source_channel": "k_att",
                "scale": pytest.approx(0.0774),
                # Boost-1 post-peak captures fresh at its own edge; only the
                # Boost-2 pages retain the earlier snapshot.
                "retain_previous_snapshot": False,
            },
            "k_inner_yaw": {
                "source_channel": "k_att",
                "scale": pytest.approx(0.04644),
                "retain_previous_snapshot": False,
            },
        }
        boost2_pages = profile.regime_gains["boost_2"]["post_peak"]
        assert [(page.q_min_pa, page.q_max_pa) for page in boost2_pages] == [
            (0.0, 250000.0),
            (250000.0, 490000.0),
            (490000.0, 0.0),
        ]
        boost2_entry = boost2_pages[1]
        assert boost2_entry.k_att_num == pytest.approx(
            [0.41535, 3.2305e-06]
        )
        assert boost2_entry.k_int_num == pytest.approx([2.34, 5.85e-06])
        assert boost2_entry.k_rate_num == pytest.approx([37.5])
        assert boost2_entry.k_rate_yaw_num == pytest.approx([22.5])
        assert boost2_entry.transition_from_explicit is None
        assert boost2_entry.transition_time_origin == (
            "previous_sample_boundary"
        )
        assert boost2_entry.transition_blend_max_fraction == {
            "k_rate": pytest.approx(0.21),
            "k_rate_yaw": pytest.approx(0.21),
        }
        assert {
            channel: contract.model_dump()
            for channel, contract in (
                boost2_entry.transition_from_previous_edge_source or {}
            ).items()
        } == {
            "k_rate": {
                "source_channel": "k_rate",
                "scale": pytest.approx(0.15),
            },
            "k_rate_yaw": {
                "source_channel": "k_rate_yaw",
                "scale": pytest.approx(1.2),
            },
        }
        assert [
            page.transition_from_previous_edge_source["k_rate"].scale
            for page in boost2_pages
        ] == pytest.approx([0.15, 0.15, 0.156])
        assert [
            page.transition_from_previous_edge_source["k_rate_yaw"].scale
            for page in boost2_pages
        ] == pytest.approx([1.0, 1.2, 1.0])
        velocity_trim = _boost_velocity_trim_from_props(props)
        assert velocity_trim is not None
        assert velocity_trim["reference_pitch_deg"] == pytest.approx(65.2252625)
        assert velocity_trim["pitch_ramp_s"] == pytest.approx(0.5)
        assert velocity_trim["guided_mode"] is True
        assert velocity_trim["trajectory_raise_enabled"] is False
        assert velocity_trim["theta_trim_min_deg"] == pytest.approx(-15.0)
        assert velocity_trim["theta_trim_max_deg"] == pytest.approx(10.0)
        assert [rule["bias_mps"] for rule in velocity_trim["speed_bias"]] == [
            35.0,
            10.0,
        ]
        assert len(velocity_trim["shape"]["stages"]) == 2
        assert velocity_trim["post_ramp_rules"][-1]["scale"] == pytest.approx(
            0.75
        )
        descent_limits = (
            profile.regime_gains["descent_low_q"]["nominal"][0]
            .gain_max_abs
        )
        assert descent_limits == {
            "k_rate": pytest.approx(20.0),
            "k_rate_yaw": pytest.approx(20.0),
        }
        midcourse_pages = profile.regime_gains["midcourse_asc"]["nominal"]
        assert [
            (page.q_min_pa, page.q_max_pa) for page in midcourse_pages
        ] == [
            (0.0, pytest.approx(7000.000000001)),
            (pytest.approx(7000.000000001), pytest.approx(15000.000000001)),
            (pytest.approx(15000.000000001), 0.0),
        ]
        assert [page.k_rate_num[0] for page in midcourse_pages] == pytest.approx(
            [0.1, 0.55, 0.85]
        )
        assert [
            page.k_rate_yaw_num[0] for page in midcourse_pages
        ] == pytest.approx([0.05, 0.275, 0.425])
        for page in midcourse_pages:
            assert page.transition_time_origin == "previous_sample_boundary"
            assert page.transition_blend_max_fraction == {
                "k_roll": pytest.approx(1.0),
                "k_roll_att": pytest.approx(1.0),
                "k_roll_int": pytest.approx(1.0),
            }
        assert (
            profile.regime_gains["descent_low_q"]["nominal"][0]
            .transition_blend_s
        ) == pytest.approx(0.0)
        surface = (
            profile.regime_gains["terminal"]["terminal_rising_q"][0]
            .gain_surfaces["k_inner_pitch"]
        )
        assert len(surface.mach_axis) == 13
        assert len(surface.altitude_axis_m) == 11
        assert len(surface.values) == 143
        assert surface.output_scale == pytest.approx(1.0)
        yaw_surface = (
            profile.regime_gains["terminal"]["terminal_rising_q"][0]
            .gain_surfaces["k_inner_yaw"]
        )
        assert yaw_surface.output_scale == pytest.approx(1.15)
        assert (
            profile.regime_gains["terminal"]["terminal_falling_q"][1]
            .gain_surfaces["k_inner_yaw"].output_scale
        ) == pytest.approx(1.15)
        # PILOT.CPP computes a terminal k_ramp but never consumes it in any
        # executed gain equation. Terminal gains switch immediately; only
        # GUIDANCE.cpp's independent k_5 command ramp lasts three seconds.
        assert all(
            page.transition_blend_s == pytest.approx(0.0)
            for regime in ("terminal_rising_q", "terminal_falling_q")
            for page in profile.regime_gains["terminal"][regime]
        )
        rising_pages = profile.regime_gains["terminal"]["terminal_rising_q"]
        falling_pages = profile.regime_gains["terminal"]["terminal_falling_q"]
        # J-RAJ-TERM-LAW: the terminal bands encode PILOT.CPP:711-752 after
        # resolving its sequential assignments, not a flat C/q_v4 fit. The
        # band edges are the source's own thresholds re-expressed in real q̄:
        # q_v4 2/20/30/70/80 -> 20k/200k/300k/700k/800k Pa. Verified against
        # the instrumented v4 trace by tools/frg_raj_terminal_parity.py
        # (5,884/5,884 ticks, worst scaled residual 8.7e-16).
        assert len(rising_pages) == 5
        assert len(falling_pages) == 5
        assert [page.q_min_pa for page in rising_pages] == pytest.approx(
            [0.0, 20000.0, 400000.0, 700000.0, 800000.0]
        )
        assert [page.q_max_pa for page in rising_pages] == pytest.approx(
            [20000.0, 400000.0, 700000.0, 800000.0, 0.0]
        )
        assert [page.q_min_pa for page in falling_pages] == pytest.approx(
            [0.0, 20000.0, 200000.0, 300000.0, 700000.0]
        )
        assert [page.q_max_pa for page in falling_pages] == pytest.approx(
            [20000.0, 200000.0, 300000.0, 700000.0, 0.0]
        )

        # K_p_integ_acc = 0.00657*(-0.263*q_v4 + 1.285)/(q_v4 + 0.007431),
        # PILOT.CPP:737+746. Its numerator crosses zero at q_v4 = 4.886, which
        # is why the withdrawn 1.389544238338988e-5/q_v4 fit could never carry
        # the right sign past that point.
        k_att_num = [0.00844245, -1.72791e-07]
        k_att_den = [0.007431, 0.0001]
        # K_w_pitch = a*(-0.06362*q_v4 + 4.241)/(q_v4 + 2.03), PILOT.CPP:730.
        rate_den = [2.03, 0.0001]
        rate_lo = [0.89591125, -1.3439725e-06]           # a = 0.21125
        rate_hi = [1.6883382831148435, -2.532706474222267e-06]
        rate_damped = [0.7167290, -1.075178e-06]         # a*0.8, q_v4 > 70
        # K_i_integ_acc, guided flight: PILOT.CPP:745 and the q_v4>30 arm :744.
        int_lo, int_lo_den = [0.06795, 9.06e-08], [0.0, 0.0001]
        int_hi, int_hi_den = [0.18, -3.25e-09], [0.3751, 0.0001]

        for page in [*rising_pages, *falling_pages]:
            assert page.k_att_num == pytest.approx(k_att_num)
            assert page.k_att_den == pytest.approx(k_att_den)
            assert page.k_rate_den == pytest.approx(rate_den)
            assert page.k_att_yaw_num == pytest.approx(page.k_att_num)
            assert page.k_att_yaw_den == pytest.approx(page.k_att_den)
            assert page.k_int_yaw_num == pytest.approx(page.k_int_num)
            assert page.k_int_yaw_den == pytest.approx(page.k_int_den)
        # flg_q==1 (falling) is the only regime that can reach the
        # a = 0.3980991000035 numerator, and only while q_v4 < 20.
        # PILOT.CPP:748 assigns K_w_yaw = K_w_pitch BEFORE the q_v4>70 damping
        # at :752, so the yaw twin never inherits the 0.8 factor.
        expected_terminal = {
            "k_rate_num": (
                [rate_lo, rate_lo, rate_lo, rate_damped, rate_damped],
                [rate_hi, rate_hi, rate_lo, rate_lo, rate_damped],
            ),
            "k_rate_yaw_num": (
                [rate_lo] * 5,
                [rate_hi, rate_hi, rate_lo, rate_lo, rate_lo],
            ),
            "k_int_num": (
                [int_lo] * 5,
                [int_lo, int_lo, int_lo, int_hi, int_hi],
            ),
            "k_int_den": (
                [int_lo_den] * 5,
                [int_lo_den, int_lo_den, int_lo_den, int_hi_den, int_hi_den],
            ),
        }
        for field, (rising_expected, falling_expected) in (
            expected_terminal.items()
        ):
            for pages, expected in (
                (rising_pages, rising_expected),
                (falling_pages, falling_expected),
            ):
                for index, (page, coeffs) in enumerate(zip(pages, expected)):
                    assert getattr(page, field) == pytest.approx(coeffs), (
                        f"{field} band {index}"
                    )

        # PILOT.CPP:717-720 replaces all three roll gains below q_v4 = 2 with
        # (q_v4 + 0.1) forms — a singularity guard the flat C/q_v4 form lacked.
        guard_den = [0.1, 0.0001]
        plain_den = [0.0, 0.0001]
        for pages in (rising_pages, falling_pages):
            assert pages[0].k_roll_num == pytest.approx([0.108])
            assert pages[0].k_roll_den == pytest.approx(guard_den)
            assert pages[0].k_roll_att_num == pytest.approx([0.15])
            assert pages[0].k_roll_att_den == pytest.approx(guard_den)
            assert pages[0].k_roll_int_num == pytest.approx([0.1])
            assert pages[0].k_roll_int_den == pytest.approx(guard_den)
            for page in pages[1:]:
                assert page.k_roll_num == pytest.approx([0.064])
                assert page.k_roll_den == pytest.approx(plain_den)
                assert page.k_roll_int_num == pytest.approx([0.0538499])
                assert page.k_roll_int_den == pytest.approx(plain_den)
        # PILOT.CPP:712-714 K_p_integ_roll: flg_q==1 | flg_q==0 && q_v4>80 |
        # else. Both non-default arms are reachable only above their own edge.
        for page, expected in zip(
            rising_pages[1:], [0.1270615, 0.1270615, 0.1270615, 0.00038671364]
        ):
            assert page.k_roll_att_num == pytest.approx([expected])
        for page in falling_pages[1:]:
            assert page.k_roll_att_num == pytest.approx([0.0018671364])
        assert [
            page.gain_surfaces["k_inner_yaw"].output_scale
            for page in rising_pages
        ] == pytest.approx([1.15, 1.15, 1.20, 1.20, 1.20])
        assert [
            page.gain_surfaces["k_inner_yaw"].output_scale
            for page in falling_pages
        ] == pytest.approx([1.15] * 5)
        invalid_scale = copy.deepcopy(raw)
        invalid_scale["regime_gains"]["terminal"]["terminal_rising_q"][0][
            "gain_surfaces"
        ]["k_inner_yaw"]["output_scale"] = 0.0
        with pytest.raises(ValueError, match="output_scale"):
            FrgCausalControlProfileWire.model_validate(invalid_scale)
        assert "boost_pitch_schedule_s" not in raw
        assert "boost_lateral_schedule_s" not in raw

        ambiguous = copy.deepcopy(raw)
        frame = ambiguous["phases"]["boost_1"]["frame"]
        frame.pop("rate_axis_convention")
        frame["legacy_pitch_z_yaw_y"] = False
        with pytest.raises(ValueError, match="legacy_pitch_z_yaw_y"):
            FrgCausalControlProfileWire.model_validate(ambiguous)

        invalid = copy.deepcopy(raw)
        invalid["phases"]["boost_1"]["frame"][
            "rate_axis_convention"
        ] = "pitch_x_yaw_y"
        with pytest.raises(ValueError, match="rate_axis_convention"):
            FrgCausalControlProfileWire.model_validate(invalid)

        invalid_feedback = copy.deepcopy(raw)
        invalid_feedback["phases"]["descent_low_q"]["frame"][
            "pitch_rate_feedback"
        ] = "simulator_truth_alpha_dot"
        with pytest.raises(ValueError, match="pitch_rate_feedback"):
            FrgCausalControlProfileWire.model_validate(invalid_feedback)

        invalid_yaw_command_frame = copy.deepcopy(raw)
        invalid_yaw_command_frame["phases"]["boost_1"]["frame"][
            "yaw_command_axis_convention"
        ] = "guess_from_rocket_name"
        with pytest.raises(ValueError, match="yaw_command_axis_convention"):
            FrgCausalControlProfileWire.model_validate(
                invalid_yaw_command_frame
            )

        invalid_rate_reference = copy.deepcopy(raw)
        invalid_rate_reference["phases"]["boost_1"]["frame"][
            "angular_rate_reference"
        ] = "guess_from_simulator_state"
        with pytest.raises(ValueError, match="angular_rate_reference"):
            FrgCausalControlProfileWire.model_validate(invalid_rate_reference)

        invalid_roll_reference = copy.deepcopy(raw)
        invalid_roll_reference["phases"]["boost_1"]["frame"][
            "roll_attitude_reference"
        ] = "infer_from_rate_reference"
        with pytest.raises(ValueError, match="roll_attitude_reference"):
            FrgCausalControlProfileWire.model_validate(invalid_roll_reference)

        invalid_delay = copy.deepcopy(raw)
        invalid_delay["actuator_model"]["delay_buffer_size"] = 5
        with pytest.raises(ValueError, match="delay_buffer_size"):
            FrgCausalControlProfileWire.model_validate(invalid_delay)

        invalid_gill_rate_mode = copy.deepcopy(raw)
        invalid_gill_rate_mode["actuator_model"][
            "rate_limit_mode"
        ] = "velocity_state"
        with pytest.raises(
            ValueError, match="position_derivative rate limiting"
        ):
            FrgCausalControlProfileWire.model_validate(
                invalid_gill_rate_mode
            )

        invalid_output = copy.deepcopy(raw)
        invalid_output["output_allocation"]["terminal_fin_limit_deg"] = 30.0
        with pytest.raises(ValueError, match="terminal_fin_limit_deg"):
            FrgCausalControlProfileWire.model_validate(invalid_output)

    def test_raw_pilot_terminal_profile_is_preserved_as_design_only(self):
        path = (
            Path(__file__).resolve().parents[2]
            / "data/reference_oracles"
            / "raj_v4_raw_pilot_terminal_control_profile_v1.yaml"
        )
        diagnostic = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert diagnostic["profile_id"] == "raj_v4_raw_pilot_terminal_v1"
        assert diagnostic["semantic_role"] == (
            "design_only_control_profile_overlay"
        )
        assert diagnostic["runtime_eligible"] is False
        assert diagnostic["base_runtime_profile"] == (
            "raj_v4_adopted_execution_v1"
        )
        assert diagnostic["source"]["sha256"] == (
            "95c08c6ec6710d1edc22b7b28c645a8a07d1288795c83c17edb16b868a4a1d3e"
        )
        rising = diagnostic["terminal_rising_q"]
        falling = diagnostic["terminal_falling_q"]
        assert len(rising) == 4
        assert len(falling) == 4
        assert rising[0]["k_rate_num"] == pytest.approx(
            [1.68791828311435, -2.53262247422257e-6]
        )
        assert rising[-1]["k_rate_num"] == pytest.approx(
            [0.716529, -1.075178e-6]
        )
        assert falling[0]["q_max_pa"] == pytest.approx(400000.000000001)
        assert falling[-1]["inner_yaw_output_scale"] == pytest.approx(1.20)

    def test_boost_trim_wire_fails_loud_on_ambiguous_or_nonfinite_input(self):
        from pydantic import ValidationError

        from m13_py.server.schemas import FrgBoostVelocityTrimWire

        with pytest.raises(ValidationError, match="extra_forbidden"):
            FrgBoostVelocityTrimWire.model_validate(
                {"launch_pitch_deg": 70.0}
            )
        with pytest.raises(ValidationError, match="finite_number"):
            FrgBoostVelocityTrimWire.model_validate(
                {"burnout_speed_mps": float("nan")}
            )
        with pytest.raises(ValidationError, match="greater_than"):
            FrgBoostVelocityTrimWire.model_validate({"pitch_ramp_s": 0.0})

    def test_raj_actuator_resolver_returns_exact_typed_plant(self):
        resolved = resolve_fused_reserve_actuator_model(
            "rocket_canard_warhead_raj"
        )
        assert resolved == {
            "kind": "second_order_delay",
            "natural_frequency_rad_s": 70.0,
            "damping_ratio": 0.6617,
            "rate_max_dps": 75.0,
            "hard_stop_max_deg": 90.0,
            "hard_stop_min_deg": -90.0,
            "hard_stop_enabled": False,
            "delay_steps": 3,
            "terminal_delay_steps": 5,
            "delay_buffer_size": 12,
            "rate_limit_mode": "position_derivative",
            "integration_mode": "legacy_gill_output_phase_fifo",
        }

    def test_raj_actuator_and_output_policy_reach_typed_rocket_api(self):
        from m13_py.server.rockets import get_properties

        props = get_properties("rocket_canard_warhead_raj")
        profile = props.frg_control_profile
        assert profile is not None
        assert (
            profile.pressure_tracking.coordinate_semantics
            == "recovered_v4_controller_coordinate"
        )
        assert profile.actuator_model is not None
        assert profile.actuator_model.kind == "second_order_delay"
        assert profile.output_allocation is not None
        assert profile.output_allocation.channel_budget_deg == pytest.approx(
            24.0
        )
        assert profile.output_allocation.fin_limit_deg == pytest.approx(25.0)

    def test_rational_coefficients_survive_typed_model_dump_to_cpp(self):
        """Regression: optional scalar ``None`` must not erase rational gains."""
        import numpy as np

        cfg = build_fused_reserve_config(
            "rocket_canard_warhead_raj",
            m13_py,
            frg_params=_mission_reference_tables((5.0, 5.0)),
        )
        guidance = m13_py.gnc.FusedGnc(cfg)
        nav = m13_py.gnc.NavState()
        nav.t = 40.0
        nav.flight_phase = 4
        nav.vel_ned = np.array([620.0, 0.0, -110.0])
        nav.alt = 2000.0
        guidance.compute(nav, None, 4)
        diagnostics = guidance.diagnostics_snapshot()
        gains = list(diagnostics.frg_active_gains)
        assert any(abs(value) > 1.0e-12 for value in gains), gains
        assert diagnostics.frg_pressure_coordinate_semantics == 1

    def test_profile_rejects_unknown_or_unreachable_policy(self):
        from m13_py.server.fused_reserve_loader import _load_props
        from m13_py.server.schemas import FrgCausalControlProfileWire

        props = _load_props("rocket_canard_warhead_raj")
        assert props is not None
        raw = props["frg_control_profile"]

        unknown = copy.deepcopy(raw)
        unknown["phases"]["typo_phase"] = copy.deepcopy(
            unknown["phases"]["boost_1"])
        with pytest.raises(ValueError, match="unknown phase"):
            FrgCausalControlProfileWire.model_validate(unknown)

        missing_phase = copy.deepcopy(raw)
        del missing_phase["regime_gains"]["ballistic"]
        with pytest.raises(ValueError, match="missing gain phases"):
            FrgCausalControlProfileWire.model_validate(missing_phase)

        missing_regime = copy.deepcopy(raw)
        del missing_regime["regime_gains"]["boost_1"]["pre_peak_low_q"]
        with pytest.raises(ValueError, match="missing reachable pressure regimes"):
            FrgCausalControlProfileWire.model_validate(missing_regime)

        dead = copy.deepcopy(raw)
        dead["regime_gains"]["boost_1"]["terminal_rising_q"] = [
            {
                "form": "q_rational",
                "q_floor_pa": 300.0,
                "k_att_num": [1.0],
                "k_att_den": [1.0],
            }
        ]
        with pytest.raises(ValueError, match="unreachable pressure regimes"):
            FrgCausalControlProfileWire.model_validate(dead)

        bad_initial_state = copy.deepcopy(raw)
        bad_initial_state["phases"]["boost_1"]["rate_filter"][
            "initial_state"
        ] = "implicit_magic"
        with pytest.raises(ValueError, match="literal_error"):
            FrgCausalControlProfileWire.model_validate(bad_initial_state)

        bad_feedback_timing = copy.deepcopy(raw)
        bad_feedback_timing["phases"]["boost_1"]["accel_feedback"][
            "output_semantics"
        ] = "implicit_same_tick_guess"
        with pytest.raises(ValueError, match="literal_error"):
            FrgCausalControlProfileWire.model_validate(bad_feedback_timing)

        zero_denominator = copy.deepcopy(raw)
        zero_denominator["regime_gains"]["boost_1"][
            "pre_peak_low_q"
        ][0]["k_att_den"] = [0.0, 0.0]
        with pytest.raises(ValueError, match="zero polynomial"):
            FrgCausalControlProfileWire.model_validate(zero_denominator)

        nonpositive_limit = copy.deepcopy(raw)
        nonpositive_limit["regime_gains"]["descent_low_q"]["nominal"][0][
            "gain_max_abs"
        ]["k_rate"] = 0.0
        with pytest.raises(ValueError, match="greater than 0"):
            FrgCausalControlProfileWire.model_validate(nonpositive_limit)

        unknown_limit = copy.deepcopy(raw)
        unknown_limit["regime_gains"]["descent_low_q"]["nominal"][0][
            "gain_max_abs"
        ]["k_typo"] = 20.0
        with pytest.raises(ValueError, match="k_typo"):
            FrgCausalControlProfileWire.model_validate(unknown_limit)

        empty_transition = copy.deepcopy(raw)
        empty_transition["regime_gains"]["boost_2"]["post_peak"][1][
            "transition_from_explicit"
        ] = {}
        with pytest.raises(ValueError, match="at least one"):
            FrgCausalControlProfileWire.model_validate(empty_transition)

        unknown_transition = copy.deepcopy(raw)
        unknown_transition["regime_gains"]["boost_2"]["post_peak"][1][
            "transition_from_explicit"
        ] = {"k_typo": 1.0}
        with pytest.raises(ValueError, match="k_typo"):
            FrgCausalControlProfileWire.model_validate(unknown_transition)

        nonfinite_transition = copy.deepcopy(raw)
        nonfinite_transition["regime_gains"]["boost_2"]["post_peak"][1][
            "transition_from_explicit"
        ] = {"k_rate": float("nan")}
        with pytest.raises(ValueError, match="finite number"):
            FrgCausalControlProfileWire.model_validate(nonfinite_transition)

        empty_fraction = copy.deepcopy(raw)
        empty_fraction["regime_gains"]["boost_1"]["post_peak"][0][
            "transition_blend_max_fraction"
        ] = {}
        with pytest.raises(ValueError, match="at least one"):
            FrgCausalControlProfileWire.model_validate(empty_fraction)

        excessive_fraction = copy.deepcopy(raw)
        excessive_fraction["regime_gains"]["boost_1"]["post_peak"][0][
            "transition_blend_max_fraction"
        ]["k_rate_yaw"] = 1.01
        with pytest.raises(ValueError, match="less than or equal to 1"):
            FrgCausalControlProfileWire.model_validate(excessive_fraction)

        empty_prior_edge_source = copy.deepcopy(raw)
        empty_prior_edge_source["regime_gains"]["boost_2"]["post_peak"][1][
            "transition_from_previous_edge_source"
        ] = {}
        with pytest.raises(ValueError, match="at least one"):
            FrgCausalControlProfileWire.model_validate(
                empty_prior_edge_source
            )

        unknown_prior_edge_source = copy.deepcopy(raw)
        unknown_prior_edge_source["regime_gains"]["boost_2"]["post_peak"][1][
            "transition_from_previous_edge_source"
        ]["k_rate"]["source_channel"] = "k_typo"
        with pytest.raises(ValueError, match="k_typo"):
            FrgCausalControlProfileWire.model_validate(
                unknown_prior_edge_source
            )

        missing_prior_edge_blend = copy.deepcopy(raw)
        missing_prior_edge_blend["regime_gains"]["boost_2"]["post_peak"][1][
            "transition_blend_s"
        ] = 0.0
        with pytest.raises(ValueError, match="positive transition_blend_s"):
            FrgCausalControlProfileWire.model_validate(
                missing_prior_edge_blend
            )

        overlapping_prior_edge_source = copy.deepcopy(raw)
        overlapping_prior_edge_source["regime_gains"]["boost_2"][
            "post_peak"
        ][1]["transition_from_explicit"] = {"k_rate": 0.1}
        with pytest.raises(ValueError, match="cannot combine"):
            FrgCausalControlProfileWire.model_validate(
                overlapping_prior_edge_source
            )

        unknown_clock = copy.deepcopy(raw)
        unknown_clock["regime_gains"]["boost_1"]["post_peak"][0][
            "transition_time_origin"
        ] = "future_sample"
        with pytest.raises(ValueError, match="previous_sample_boundary"):
            FrgCausalControlProfileWire.model_validate(unknown_clock)

        empty_latch = copy.deepcopy(raw)
        empty_latch["regime_gains"]["boost_1"]["pre_peak_high_q"][0][
            "regime_entry_latched_scale"
        ] = {}
        with pytest.raises(ValueError, match="at least one"):
            FrgCausalControlProfileWire.model_validate(empty_latch)

        unknown_latch = copy.deepcopy(raw)
        unknown_latch["regime_gains"]["boost_1"]["pre_peak_high_q"][0][
            "regime_entry_latched_scale"
        ]["k_typo"] = 1.0
        with pytest.raises(ValueError, match="k_typo"):
            FrgCausalControlProfileWire.model_validate(unknown_latch)

        overlapping_entry_semantics = copy.deepcopy(raw)
        overlapping_entry_semantics["regime_gains"]["boost_1"][
            "pre_peak_high_q"
        ][0]["transition_from_explicit"] = {"k_att": 0.1}
        with pytest.raises(ValueError, match="cannot define both"):
            FrgCausalControlProfileWire.model_validate(
                overlapping_entry_semantics
            )

        overlapping_latch_and_fraction = copy.deepcopy(raw)
        overlapping_latch_and_fraction["regime_gains"]["boost_1"][
            "post_peak"
        ][0]["transition_blend_max_fraction"]["k_att"] = 0.08
        with pytest.raises(ValueError, match="cannot define both"):
            FrgCausalControlProfileWire.model_validate(
                overlapping_latch_and_fraction
            )

        unknown_cross_source = copy.deepcopy(raw)
        unknown_cross_source["regime_gains"]["boost_1"]["post_peak"][0][
            "regime_entry_latched_from"
        ]["k_inner_pitch"]["source_channel"] = "k_typo"
        with pytest.raises(ValueError, match="k_typo"):
            FrgCausalControlProfileWire.model_validate(unknown_cross_source)

        overlapping_cross_latch = copy.deepcopy(raw)
        overlapping_cross_latch["regime_gains"]["boost_1"]["post_peak"][0][
            "regime_entry_latched_scale"
        ]["k_inner_pitch"] = 1.0
        with pytest.raises(ValueError, match="cannot combine"):
            FrgCausalControlProfileWire.model_validate(
                overlapping_cross_latch
            )

    def test_raj_high_q_attitude_gain_is_captured_from_last_low_q_tick(self):
        """PILOT.CPP K_p_integ_teta00 reaches the native hot path."""
        import numpy as np

        cfg = build_fused_reserve_config(
            "rocket_canard_warhead_raj", m13_py)
        law = m13_py.gnc.FusedGnc(cfg)
        nav = m13_py.gnc.NavState()
        nav.flight_phase = 1
        nav.air_data.valid = True
        nav.air_data.source = m13_py.gnc.AirDataSource.ProfileDensityGroundSpeed
        nav.air_data.mach = 1.0
        nav.air_data.altitude_msl_m = 0.0
        nav.air_data.density_kg_m3 = 1.0
        nav.air_data.speed_of_sound_mps = 340.0
        divisor = 2.0 ** 13.99548426

        def step(t_s: float, recovered_q_pa: float):
            speed = math.sqrt(recovered_q_pa * divisor / 10000.0)
            nav.t = t_s
            nav.vel_ned = np.array([speed, 0.0, 0.0])
            nav.air_data.q_dynamic_pa = 0.5 * speed * speed
            law.compute(nav, None, nav.flight_phase)
            return law.diagnostics_snapshot()

        low = step(1.0, 150000.0)
        assert low.frg_pressure_regime == 2  # pre_peak_low_q
        high = step(1.01, 170000.0)
        assert high.frg_pressure_regime == 3  # pre_peak_high_q
        assert high.frg_active_gains[0] == pytest.approx(
            low.frg_active_gains[0] * (0.43093452 * 0.75), rel=1e-12
        )
        later_high = step(1.02, 240000.0)
        assert later_high.frg_active_gains[0] == pytest.approx(
            high.frg_active_gains[0], rel=1e-12
        )

    def test_raj_post_peak_yaw_uses_source_partial_ramp_only(self):
        """PILOT.CPP:333-357 holds pitch/roll and ramps yaw by 8%."""
        import numpy as np

        cfg = build_fused_reserve_config(
            "rocket_canard_warhead_raj", m13_py)
        law = m13_py.gnc.FusedGnc(cfg)
        nav = m13_py.gnc.NavState()
        nav.flight_phase = 1
        nav.air_data.valid = True
        nav.air_data.source = m13_py.gnc.AirDataSource.ProfileDensityGroundSpeed
        nav.air_data.mach = 1.0
        nav.air_data.altitude_msl_m = 0.0
        nav.air_data.density_kg_m3 = 1.0
        nav.air_data.speed_of_sound_mps = 340.0
        divisor = 2.0 ** 13.99548426

        def step(t_s: float, recovered_q_pa: float):
            speed = math.sqrt(recovered_q_pa * divisor / 10000.0)
            nav.t = t_s
            nav.vel_ned = np.array([speed, 0.0, 0.0])
            nav.air_data.q_dynamic_pa = 0.5 * speed * speed
            law.compute(nav, None, nav.flight_phase)
            return law.diagnostics_snapshot()

        step(1.00, 150000.0)
        step(1.01, 200000.0)
        pre_peak = step(1.02, 300000.0)
        for index, q_pa in enumerate(
            (290000.0, 280000.0, 270000.0, 260000.0, 250000.0),
            start=3,
        ):
            pre_peak = step(1.0 + index * 0.01, q_pa)
        post_peak = step(1.08, 240000.0)
        assert post_peak.frg_pressure_regime == 4
        assert post_peak.frg_yaw_gain_att == pytest.approx(
            pre_peak.frg_yaw_gain_att * 0.5, rel=1e-12
        )
        # PILOT.CPP stores t_q_p0 on the preceding 1.07 s sample, so the
        # first 1.08 s post-peak sample already has one 0.01 s of k_ramp.
        entry_alpha = (0.01 / 3.0) * 0.08
        entry_rate_target = 15.0 / (240000.0 * 0.0001)
        entry_int_target = 4.1 / (240000.0 * 0.0001)
        assert post_peak.frg_yaw_gain_rate == pytest.approx(
            pre_peak.frg_yaw_gain_rate
            + entry_alpha * (entry_rate_target - pre_peak.frg_yaw_gain_rate),
            rel=1e-12,
        )
        assert post_peak.frg_yaw_gain_int == pytest.approx(
            pre_peak.frg_yaw_gain_int
            + entry_alpha * (entry_int_target - pre_peak.frg_yaw_gain_int),
            rel=1e-12,
        )

        capped = step(4.08, 240000.0)
        target_rate_yaw = 15.0 / (240000.0 * 0.0001)
        target_int_yaw = 4.1 / (240000.0 * 0.0001)
        assert capped.frg_yaw_gain_rate == pytest.approx(
            pre_peak.frg_yaw_gain_rate
            + 0.08 * (target_rate_yaw - pre_peak.frg_yaw_gain_rate),
            rel=1e-12,
        )
        assert capped.frg_yaw_gain_int == pytest.approx(
            pre_peak.frg_yaw_gain_int
            + 0.08 * (target_int_yaw - pre_peak.frg_yaw_gain_int),
            rel=1e-12,
        )

    def test_raj_pre_peak_yaw_executes_every_source_q_branch(self):
        """PILOT.CPP:267-301 q branches survive catalog-to-core loading."""
        import numpy as np

        cfg = build_fused_reserve_config(
            "rocket_canard_warhead_raj", m13_py)
        law = m13_py.gnc.FusedGnc(cfg)
        nav = m13_py.gnc.NavState()
        nav.flight_phase = 1
        nav.air_data.valid = True
        nav.air_data.source = m13_py.gnc.AirDataSource.ProfileDensityGroundSpeed
        nav.air_data.mach = 1.0
        nav.air_data.altitude_msl_m = 0.0
        nav.air_data.density_kg_m3 = 1.0
        nav.air_data.speed_of_sound_mps = 340.0
        divisor = 2.0 ** 13.99548426

        def step(t_s: float, q_native: float):
            recovered_q_pa = q_native * 10000.0
            speed = math.sqrt(recovered_q_pa * divisor / 10000.0)
            nav.t = t_s
            nav.vel_ned = np.array([speed, 0.0, 0.0])
            nav.air_data.q_dynamic_pa = 0.5 * speed * speed
            law.compute(nav, None, nav.flight_phase)
            return law.diagnostics_snapshot()

        step(1.00, 15.0)  # seed K_p_integ_teta00 before the high-q edge
        cases = (
            (39.0, 0.1575, 0.0847347, 0.8),
            (44.0, 0.21, 1.46247e-05, 0.8),
            (49.0, 0.1575, 0.0847347, 0.8),
            (52.0, 0.11552835, 0.07388487, 0.8),
            (60.0, 0.11552835, 0.07388487, 1.4),
        )
        for index, (q_native, yaw_att_num, yaw_int_num, yaw_rate_scale) in (
            enumerate(cases, start=1)
        ):
            diag = step(1.00 + index * 0.01, q_native)
            pitch_rate = 0.4142236 * (1.5 / q_native + 0.125) * 1.2
            assert diag.frg_pressure_regime == 3
            assert diag.frg_active_gains[1] == pytest.approx(
                pitch_rate, rel=1e-12
            )
            assert diag.frg_yaw_gain_att == pytest.approx(
                yaw_att_num / q_native, rel=1e-12
            )
            assert diag.frg_yaw_gain_rate == pytest.approx(
                yaw_rate_scale * pitch_rate, rel=1e-12
            )
            assert diag.frg_yaw_gain_int == pytest.approx(
                yaw_int_num / q_native, rel=1e-12
            )

    def test_raj_descent_low_q_rate_gain_is_bounded_in_native_trace(self):
        """Raj v4 s_s==5 min(0.4/q, 20) reaches the native hot path."""
        import numpy as np

        cfg = build_fused_reserve_config(
            "rocket_canard_warhead_raj", m13_py)
        law = m13_py.gnc.FusedGnc(cfg)
        nav = m13_py.gnc.NavState()
        nav.t = 200.0
        nav.flight_phase = 4
        nav.alt = 0.0
        nav.vel_ned = np.array([5.0, 0.0, 1.0])
        law.compute(nav, None, 4)
        diag = law.diagnostics_snapshot()

        assert diag.frg_pressure_regime == 0  # nominal
        assert 10.0 < diag.frg_effective_qbar_pa < 20.0
        assert diag.frg_active_gains[1] == pytest.approx(20.0)

    def test_catalog_profile_reaches_native_launch_gate_and_trace(self):
        import numpy as np

        cfg = build_fused_reserve_config(
            "rocket_canard_warhead_raj", m13_py)
        law = m13_py.gnc.FusedGnc(cfg)
        nav = m13_py.gnc.NavState()
        nav.t = 0.25
        nav.flight_phase = 4
        nav.pos_ned = np.array([0.0, 0.0, 0.0])
        nav.vel_ned = np.array([100.0, 0.0, 0.0])
        cmd = law.compute(nav, None, 4)
        diag = law.diagnostics_snapshot()
        assert list(cmd.fin_cmd_direct) == pytest.approx([0.0] * 4)
        assert diag.frg_launch_gate_held is True
        assert diag.frg_pressure_regime == 1
        assert diag.frg_rate_axis_convention == 0
        assert diag.frg_yaw_command_axis_convention == 1
        assert diag.frg_angular_rate_reference == 1
        assert diag.frg_roll_attitude_reference == 1
        assert diag.frg_pitch_rate_feedback_mode == 0
        assert diag.frg_accel_feedback_output_semantics == 1
        assert diag.frg_effective_qbar_pa >= 300.0

        # Raj v4 clears the controller state while held, then applies the
        # active gain page immediately at release.  The old 3 s zero→gain
        # blend was invented by the modern port and delayed real authority.
        nav.vel_ned = np.array([1.0, 0.0, 0.0])
        nav.omega_body = np.array([0.0, 0.1, 0.0])
        nav.t = 0.51
        released = law.compute(nav, None, 4)
        released_diag = law.diagnostics_snapshot()
        assert any(
            abs(value) > 1.0e-12 for value in released.fin_cmd_direct
        )
        # Exact values emitted by the executed legacy binary at q_v4=0.03.
        # The duplicate PILOT body after line 1465 is block-commented and
        # carries different, non-executed low-q coefficients.
        assert list(released_diag.frg_active_gains) == pytest.approx(
            [
                83.5055928,
                3.368241605,
                8.144811969456888e-05,
                19.66944,
            ],
            rel=1.0e-10,
            abs=1.0e-12,
        )
        nav.t = 0.61
        active = law.compute(nav, None, 4)
        assert any(abs(value) > 1.0e-12 for value in active.fin_cmd_direct)


class TestBoostTracksGeneratedReference:
    """J-FRG boost guidance — the FIRST phases track the GENERATED reference.

    The reference-trajectory generator (reference_trajectory.py guidance_tables)
    produces tetac/psic and the adopted mission package sends them directly to
    the fused-reserve loader via set_boost_reference. The boost guidance forms
    du_pitch = tetac(t) − tetam (v4 M_teta_command), which drives the fins. This
    proves the GENERATED path reaches the boost fins (Rule #98/#99), exactly as
    v4 reads tetac.dat.
    """

    @staticmethod
    def _boost_fins_at(t: float):
        import numpy as np
        from m13_py.server.fused_reserve_loader import build_fused_reserve_config
        # Fresh core per call ⇒ no integral-state carryover between samples.
        cfg = build_fused_reserve_config(
            "rocket_canard_warhead_raj",
            m13_py,
            frg_params=_mission_reference_tables(),
        )
        g = m13_py.gnc.FusedGnc(cfg)
        nav = m13_py.gnc.NavState()
        nav.flight_phase = 4        # PoweredAscent → Boost1
        nav.t = t
        # REALISTIC mid-boost dynamic pressure. The raj boost_1 saturation page
        # (v4 PILOT PER-PHASE, J-FRG-SATURATION-PER-PHASE) applies v4's low-q̄
        # departure guard: for q̄ < cmd_lowq_qbar_pa (100 kPa) the pitch command
        # clamp collapses to 0.1·(bias + slope·q̄). At the old artificial "q̄>0"
        # probe (V≈224 m/s @ 5 km ⇒ q̄≈18 kPa) that low-q̄ clamp is ~0.018 rad, so
        # BOTH tetac samples (0.42 / 0.66 rad) saturate to the SAME value and the
        # schedule's time variation is (correctly, per v4) invisible. To observe
        # the schedule reaching the fins we probe a representative boost point:
        #   V = √(620²+110²) ≈ 630 m/s (~Mach 1.9), alt 2 km ⇒ ρ≈1.006 kg/m³
        #   q̄ = ½·ρ·V² ≈ 199 kPa  (> 100 kPa ⇒ full clamp = 0.12 + 3.2e-6·q̄ ≈
        #   0.76 rad), so du_pitch(t=5)=0.42 and du_pitch(t=40)=0.66 both stay
        #   UNCLAMPED ⇒ time-varying fins (Rule #99 schedule influence).
        nav.vel_ned = np.array([620.0, 0.0, -110.0])
        nav.alt = 2000.0
        # identity quat (default) ⇒ tetam = 0 ⇒ du_pitch = tetac(t)
        return np.array(list(g.compute(nav, None, 4).fin_cmd_direct))

    def test_mission_pre_table_hold_reaches_native_guidance(self):
        import math
        import numpy as np

        params = _mission_reference_tables()
        params.update(
            {
                "boost_pitch_schedule_s": [1.09, 80.0],
                "boost_pitch_schedule_deg": [64.774262, 34.0],
                "boost_bearing_schedule_deg": [67.09316577, 67.0],
                "boost_lateral_schedule_s": [1.09, 80.0],
                "boost_pre_table_pitch_hold_deg": 65.225262,
                "boost_pre_table_bearing_hold_deg": 67.29016577,
            }
        )
        cfg = build_fused_reserve_config(
            "rocket_canard_warhead_raj", m13_py, frg_params=params
        )
        law = m13_py.gnc.FusedGnc(cfg)
        nav = m13_py.gnc.NavState()
        nav.t = 0.51
        nav.flight_phase = 4
        nav.vel_ned = np.array([20.0, 0.0, 0.0])
        law.compute(nav, None, 4)
        diag = law.diagnostics_snapshot()
        assert math.degrees(diag.frg_pitch_table_rad) == pytest.approx(
            65.225262
        )
        assert math.degrees(diag.frg_bearing_table_rad) == pytest.approx(
            67.29016577
        )

    def test_generated_reference_reaches_boost_fins(self):
        import numpy as np
        fins = self._boost_fins_at(40.0)  # past the 1–10 s ramp ⇒ full command
        # Rule #99: the generated tetac table drives a real boost deflection.
        assert np.any(np.abs(fins) > 1e-9), fins

    def test_time_varying_table_produces_time_varying_fins(self):
        import numpy as np
        # tetac sweeps 64°→34° across the schedule; two different times ⇒ two
        # different commands ⇒ two different fin states (the generated SCHEDULE,
        # not a constant, drives the loop).
        f_early = self._boost_fins_at(5.0)   # inside the ramp, tetac≈54°
        f_late = self._boost_fins_at(40.0)   # past ramp, tetac≈38°
        assert not np.allclose(f_early, f_late), (f_early, f_late)

    def test_no_generated_reference_no_boost_command(self):
        # A config with NO boost reference (empty) ⇒ du_pitch = 0 ⇒ with zero
        # body rates the boost fins are neutral (isolates the reference as the
        # sole driver, Rule #99 control).
        import numpy as np
        cfg = m13_py.gnc.FusedReserveConfig()  # no boost ref, no gains
        cfg.set_v4_bit_identical_roll_sign()  # J-FRG-PRE-P0A-FALLBACK-PURGE
        g = m13_py.gnc.FusedGnc(cfg)
        nav = m13_py.gnc.NavState()
        nav.flight_phase = 4
        nav.t = 40.0
        nav.vel_ned = np.array([200.0, 0.0, -100.0])
        nav.alt = 5000.0
        fins = np.array(list(g.compute(nav, None, 4).fin_cmd_direct))
        assert np.all(np.abs(fins) < 1e-15), fins

    def test_different_mission_packages_produce_different_boost_commands(self):
        """The direct mission input, not any catalog row, drives fused boost."""
        import numpy as np

        def fins_for(pitch_deg: float):
            cfg = build_fused_reserve_config(
                "rocket_canard_warhead_raj",
                m13_py,
                frg_params=_mission_reference_tables((pitch_deg, pitch_deg)),
            )
            guidance = m13_py.gnc.FusedGnc(cfg)
            nav = m13_py.gnc.NavState()
            nav.flight_phase = 4
            nav.t = 40.0
            # Representative boost q̄ (~199 kPa, ~Mach 1.9 @ 2 km) so the boost_1
            # low-q̄ command clamp does NOT collapse both pitch programs to the
            # same value — see _boost_fins_at for the full q̄ rationale. du(5°)=
            # 0.087 rad stays unclamped, du(65°)=1.134 rad clamps to ~0.76 rad ⇒
            # the adopted schedule visibly changes the fins (Rule #99).
            nav.vel_ned = np.array([620.0, 0.0, -110.0])
            nav.alt = 2000.0
            return np.array(list(guidance.compute(nav, None, 4).fin_cmd_direct))

        low = fins_for(5.0)
        high = fins_for(65.0)
        assert not np.allclose(low, high), (low, high)

    @staticmethod
    def _fins_for_lateral_reference(
        *,
        schedule_s=(1.0, 10.0),
        position_m=(0.0, 20.0),
        velocity_m_s=(0.0, 0.0),
        k_vz=20.0,
        firing_azimuth_deg=0.0,
        cross_track_sign=1.0,
        t=5.0,
        pos_ned=(0.0, 0.0, 0.0),
        vel_ned=(620.0, 0.0, -110.0),
    ):
        """Evaluate one mission-generated zm package at an unclamped boost point."""
        import numpy as np

        tables = _mission_reference_tables((0.0, 0.0))
        tables.update(
            {
                "boost_lateral_schedule_s": list(schedule_s),
                "boost_lateral_position_m": list(position_m),
                "boost_lateral_velocity_m_s": list(velocity_m_s),
                "boost_lateral_k_vz": k_vz,
                "boost_lateral_firing_azimuth_deg": firing_azimuth_deg,
                "boost_lateral_cross_track_sign": cross_track_sign,
            }
        )
        cfg = build_fused_reserve_config(
            "rocket_canard_warhead_raj",
            m13_py,
            frg_params=tables,
        )
        nav = m13_py.gnc.NavState()
        nav.flight_phase = 4
        nav.t = t
        nav.pos_ned = np.asarray(pos_ned, dtype=float)
        nav.vel_ned = np.asarray(vel_ned, dtype=float)
        nav.alt = 2000.0
        guidance = m13_py.gnc.FusedGnc(cfg)
        seed_nav = m13_py.gnc.NavState()
        seed_nav.flight_phase = nav.flight_phase
        seed_nav.t = max(0.0, t - 0.01)
        seed_nav.pos_ned = np.asarray(pos_ned, dtype=float)
        seed_nav.vel_ned = np.asarray(vel_ned, dtype=float)
        seed_nav.alt = nav.alt
        guidance.compute(seed_nav, None, 4)
        return np.asarray(list(guidance.compute(nav, None, 4).fin_cmd_direct))

    def test_generated_zm_position_and_time_reach_boost_fins(self):
        """Changing only zm position or its time grid changes the fin command."""
        import numpy as np

        base = self._fins_for_lateral_reference()
        changed_position = self._fins_for_lateral_reference(
            position_m=(0.0, -20.0)
        )
        changed_time = self._fins_for_lateral_reference(
            schedule_s=(1.0, 20.0)
        )
        assert not np.allclose(base, changed_position), (base, changed_position)
        assert not np.allclose(base, changed_time), (base, changed_time)

    def test_generated_zm_velocity_weight_reaches_boost_fins(self):
        """The generated zm velocity column and k_vz both affect yaw control."""
        import numpy as np

        low = self._fins_for_lateral_reference(
            position_m=(0.0, 0.0),
            velocity_m_s=(0.01, 0.01),
            k_vz=1.0,
        )
        high = self._fins_for_lateral_reference(
            position_m=(0.0, 0.0),
            velocity_m_s=(0.01, 0.01),
            k_vz=20.0,
        )
        reversed_velocity = self._fins_for_lateral_reference(
            position_m=(0.0, 0.0),
            velocity_m_s=(-0.01, -0.01),
            k_vz=20.0,
        )
        assert not np.allclose(low, high), (low, high)
        assert not np.allclose(high, reversed_velocity), (
            high,
            reversed_velocity,
        )

    def test_generated_zm_frame_metadata_reaches_boost_fins(self):
        """Firing azimuth and cross-track sign define the consumed zm frame."""
        import numpy as np

        base = self._fins_for_lateral_reference(
            position_m=(0.0, 0.0),
            pos_ned=(10.0, 4.0, 0.0),
            firing_azimuth_deg=0.0,
            cross_track_sign=1.0,
        )
        rotated = self._fins_for_lateral_reference(
            position_m=(0.0, 0.0),
            pos_ned=(10.0, 4.0, 0.0),
            firing_azimuth_deg=90.0,
            cross_track_sign=1.0,
        )
        reversed_sign = self._fins_for_lateral_reference(
            position_m=(0.0, 0.0),
            pos_ned=(10.0, 4.0, 0.0),
            firing_azimuth_deg=0.0,
            cross_track_sign=-1.0,
        )
        assert not np.allclose(base, rotated), (base, rotated)
        assert not np.allclose(base, reversed_sign), (base, reversed_sign)


class TestStageMachineDrivesBoost2ThetaP:
    """J-FRG v4-faithful phase machine — the raj catalog frg_guidance.stage_machine
    drives its OWN M_stage() clone (GUIDANCE.cpp:97), so the s_s==2 sustain window
    (SixPhase::Boost2) that gates the velocity-loss loft trim (theta_p,
    GUIDANCE.cpp:139-215) is reachable on a single-powered-stage airframe.

    ROOT CAUSE this closes: without the stage machine the FRG mapped SixPhase from
    the primary FlightPhase estimator, whose Boost2 == physical stage_index>=1 —
    never true for raj (one powered stage) — so theta_p NEVER fired. With the
    catalog stage machine active, t in [t_boost1_end, t_sustain_end) == Boost2 on
    the mission clock (v4-exact), and theta_p latches + reaches the fins (Rule #99).

    The raw speed-error angle is shaped by the executed GUIDANCE.cpp nonlinear
    Teta0 curve, ramped over 0.5 s, then scaled by the guided branch. Raj keeps
    Teta0=65.225° distinct from its physical 70° launcher attitude.
    """

    import math as _math
    _R2D = 180.0 / _math.pi
    _D2R = _math.pi / 180.0
    VBURN = 2316.022879
    KV = 0.7
    TETA0 = 65.2252625
    BIAS = 35.0  # guidance Teta0 > 60

    @classmethod
    def _hand_effective_theta_p_deg(cls, vm: float) -> float:
        dv = vm - cls.VBURN + cls.BIAS
        tp = -(dv / vm) * cls.KV * cls._R2D
        t = cls.TETA0
        coef = 2.15 * (
            34.873 * t * t - 1403.8 * t - 41.433
        ) / (
            t * t * t - 133.96 * t * t + 4549.1 * t + 277.88
        )
        if tp < -0.5:
            tp *= 0.5 * coef
        tp = max(-15.0, min(10.0, tp))
        return tp * 0.75

    @classmethod
    def _nav(cls, t: float, vm: float, alt: float):
        import numpy as np
        nav = m13_py.gnc.NavState()
        nav.flight_phase = 4
        nav.t = t
        # climb along the launch pitch so vm is the speed the trim reads
        vn = vm * cls._math.cos(cls.TETA0 * cls._D2R)
        vd = -vm * cls._math.sin(cls.TETA0 * cls._D2R)
        nav.vel_ned = np.array([vn, 0.0, vd])
        nav.alt = alt
        return nav

    @staticmethod
    def _step_seq(cfg, seq):
        """Step ONE FusedGnc instance through (t, vm, alt); return fins list."""
        import numpy as np
        g = m13_py.gnc.FusedGnc(cfg)
        out = []
        for (t, vm, alt) in seq:
            cmd = g.compute(
                TestStageMachineDrivesBoost2ThetaP._nav(t, vm, alt), None, 4)
            out.append(np.array(list(cmd.fin_cmd_direct)))
        return out

    @staticmethod
    def _config_no_trim():
        """raj config with the velocity-trim DISABLED, everything else identical."""
        from m13_py.server import fused_reserve_loader as L
        orig = L._boost_velocity_trim_from_props
        L._boost_velocity_trim_from_props = lambda props: None
        try:
            return build_fused_reserve_config(
                "rocket_canard_warhead_raj",
                m13_py,
                frg_params=_mission_reference_tables((0.0, 0.0)),
            )
        finally:
            L._boost_velocity_trim_from_props = orig

    @staticmethod
    def _config_with_mission_reference():
        return build_fused_reserve_config(
            "rocket_canard_warhead_raj",
            m13_py,
            frg_params=_mission_reference_tables((0.0, 0.0)),
        )

    def test_theta_p_reaches_boost2_fins_after_ramp(self):
        """Same instance Boost1→Boost2(latch)→Boost2(ramped): theta_p moves the fins.

        At the latch tick elapsed=0 ⇒ theta_p ramp=0 ⇒ NO influence yet; after the
        0.5 s ramp the full latched loft trim reaches the fins (isolated vs a
        trim-disabled config). q̄ held >100 kPa so the low-q̄ command clamp does
        not mask the difference (see _boost_fins_at rationale).
        """
        import numpy as np
        # vm≈burnout @ 15 km ⇒ q̄≈523 kPa (unclamped); theta_p≈-0.61°.
        seq = [(10.0, 2316.0, 15000.0),   # Boost1
               (24.0, 2316.0, 15000.0),   # Boost2 entry — latch, elapsed=0
               (30.0, 2316.0, 15000.0)]   # Boost2 — elapsed=6 s > ramp ⇒ full
        fa = self._step_seq(self._config_with_mission_reference(), seq)
        fb = self._step_seq(self._config_no_trim(), seq)
        # Latch tick: theta_p not yet ramped in ⇒ identical to no-trim.
        assert np.max(np.abs(fa[1] - fb[1])) < 1e-12, (fa[1], fb[1])
        # After ramp: theta_p reaches the fins (Rule #99 influence).
        assert np.max(np.abs(fa[2] - fb[2])) > 1e-6, (fa[2], fb[2])

    def test_theta_p_fin_influence_scales_with_speed_deficit(self):
        """Rule #99: a larger speed surplus produces a larger flattening trim.

        Both cases remain on the executed negative-theta branch. The larger
        surplus reaches the -15° pre-scale clamp and must influence the fins
        more strongly than the near-reference case.
        """
        import numpy as np
        small = [(10.0, 2316.0, 15000.0), (24.0, 2316.0, 15000.0),
                 (30.0, 2316.0, 15000.0)]        # theta_p ≈ -0.61°
        big = [(10.0, 2500.0, 15000.0), (24.0, 2500.0, 15000.0),
               (30.0, 2500.0, 15000.0)]           # -15° clamp × 0.75
        assert self._hand_effective_theta_p_deg(
            2316.0
        ) == pytest.approx(-6.068, abs=0.01)
        assert self._hand_effective_theta_p_deg(2500.0) == -11.25
        trim = self._config_with_mission_reference()
        none = self._config_no_trim()
        d_small = np.max(np.abs(
            self._step_seq(trim, small)[2] - self._step_seq(none, small)[2]))
        d_big = np.max(np.abs(
            self._step_seq(trim, big)[2] - self._step_seq(none, big)[2]))
        assert d_big > d_small > 1e-6, (d_small, d_big)

    def test_stage_machine_boost2_is_deterministic_A_B_A(self):
        """A→B→A: an interleaved different run leaves the A result bit-identical."""
        import numpy as np
        seqA = [(10.0, 2316.0, 15000.0), (24.0, 2316.0, 15000.0),
                (30.0, 2316.0, 15000.0)]
        seqB = [(10.0, 630.0, 2000.0), (24.0, 630.0, 2000.0),
                (35.0, 630.0, 2000.0)]
        r1 = self._step_seq(self._config_with_mission_reference(), seqA)
        _ = self._step_seq(self._config_with_mission_reference(), seqB)
        r2 = self._step_seq(self._config_with_mission_reference(), seqA)
        assert all(np.array_equal(a, b) for a, b in zip(r1, r2))

    def test_inactive_stage_machine_is_no_harm(self):
        """Rule #20: a bare config (no stage machine, no ref, no trim) ⇒ zero fins.

        With the stage machine inactive the reserve core falls back to the primary
        FlightPhase mapping and, with nothing authored, emits neutral fins — the
        stage-machine addition changes nothing when unconfigured.
        """
        import numpy as np
        cfg = m13_py.gnc.FusedReserveConfig()
        cfg.set_v4_bit_identical_roll_sign()  # J-FRG-PRE-P0A-FALLBACK-PURGE
        g = m13_py.gnc.FusedGnc(cfg)
        fins = np.array(list(
            g.compute(self._nav(30.0, 2316.0, 15000.0), None, 4).fin_cmd_direct))
        assert np.all(np.abs(fins) < 1e-12), fins


class TestFusedReserveTransversePhysicalSign:
    """The direct-fin pitch/yaw signs come from each stage's plant table.

    Raj's booster table has positive signed Cmd; its warhead table has negative
    signed Cmd. Pitch therefore derives (+1, -1), while canonical yaw derives
    (-1, +1) from the source-to-body axis rotation.
    """

    @staticmethod
    def _boost_fins(cfg):
        import numpy as np
        g = m13_py.gnc.FusedGnc(cfg)
        nav = m13_py.gnc.NavState()
        nav.flight_phase = 4       # PoweredAscent → Boost1
        nav.t = 40.0               # past the tetac ramp ⇒ full boost command
        nav.vel_ned = np.array([200.0, 0.0, -100.0])  # climbing ⇒ q̄ > 0
        nav.alt = 5000.0
        return np.array(list(g.compute(nav, None, 4).fin_cmd_direct))

    def test_raj_signs_are_derived_from_both_stage_plants(self):
        from m13_py.server.fused_reserve_loader import _load_props
        from m13_py.server.presets import (
            pitch_yaw_control_effectiveness_slope_from_catalog,
        )

        props = _load_props("rocket_canard_warhead_raj")
        assert props is not None
        assert _transverse_control_signs_from_catalog(
            "rocket_canard_warhead_raj", props
        ) == (1.0, -1.0, -1.0, 1.0)
        root = (
            Path(__file__).resolve().parents[2]
            / "web/public/data/rocket_models/rocket_canard_warhead_raj/stages"
        )
        assert (
            pitch_yaw_control_effectiveness_slope_from_catalog(
                root / "booster/rocket_properties.yaml"
            )
            > 0.0
        )
        assert (
            pitch_yaw_control_effectiveness_slope_from_catalog(
                root / "warhead/rocket_properties.yaml"
            )
            < 0.0
        )

    def test_raj_boost_command_uses_table_derived_positive_sign(self):
        import numpy as np
        from m13_py.server.fused_reserve_loader import build_fused_reserve_config

        physical = self._boost_fins(
            build_fused_reserve_config(
                "rocket_canard_warhead_raj",
                m13_py,
                frg_params=_mission_reference_tables(),
            )
        )
        cfg_negative = build_fused_reserve_config(
            "rocket_canard_warhead_raj",
            m13_py,
            frg_params=_mission_reference_tables(),
        )
        # Raj Cmd is positive during boost and negative after separation.
        # Flip only the pitch channel while retaining the independently
        # derived canonical yaw signs (-Cmd).
        cfg_negative.set_transverse_control_signs(-1.0, 1.0, -1.0, 1.0)
        wrong_negative = self._boost_fins(cfg_negative)
        assert np.any(np.abs(physical) > 1e-9), physical
        physical_virtual = m13_py.gnc.forward_mix(
            physical, m13_py.gnc.FinLayout.X
        )
        negative_virtual = m13_py.gnc.forward_mix(
            wrong_negative, m13_py.gnc.FinLayout.X
        )
        assert physical_virtual.delta_pitch == pytest.approx(
            -negative_virtual.delta_pitch, abs=1e-12
        )
        # This perturbation flips pitch only; yaw keeps its canonical,
        # independently derived sign.
        assert physical_virtual.delta_yaw == pytest.approx(
            negative_virtual.delta_yaw, abs=1e-12
        )
        # Plant pitch/yaw effectiveness does not reverse the independent roll
        # channel. Comparing raw fins to their whole-vector negative conflates
        # that unchanged roll authority with the axis-sign contract under test.
        assert physical_virtual.delta_roll == pytest.approx(
            negative_virtual.delta_roll, abs=1e-12
        )

    def test_table_derived_sign_is_deterministic(self):
        import numpy as np
        from m13_py.server.fused_reserve_loader import build_fused_reserve_config

        cfg_a = build_fused_reserve_config(
            "rocket_canard_warhead_raj",
            m13_py,
            frg_params=_mission_reference_tables(),
        )
        cfg_b = build_fused_reserve_config(
            "rocket_canard_warhead_raj",
            m13_py,
            frg_params=_mission_reference_tables(),
        )
        a = self._boost_fins(cfg_a)
        b = self._boost_fins(cfg_b)
        np.testing.assert_array_equal(a, b)

    def test_raj_signed_yaw_impulse_produces_positive_plant_moment_each_stage(
        self,
    ):
        """The derived sign is proved at the real per-stage aero hot path.

        A table-slope assertion alone does not prove that inverse mixing,
        canard/tail handling and the active AerodynamicsModel agree.  Inject a
        +1 degree virtual-yaw impulse through the exact direct-fin boundary and
        require a +body-Z yaw moment before and after separation.
        """
        import math

        import numpy as np

        from m13_py.server import presets

        rocket_id = "rocket_canard_warhead_raj"
        preset = presets.get_preset(rocket_id)
        stage_root = (
            Path(__file__).resolve().parents[2]
            / "web/public/data/rocket_models"
            / rocket_id
            / "stages"
        )
        stage_ids = ("booster", "warhead")
        # Canonical +body-Z moment requires sign(-Cmd) at the physical
        # virtual-yaw boundary: booster Cmd>0 ⇒ dy<0; warhead Cmd<0 ⇒ dy>0.
        physical_signs = (-1.0, 1.0)
        qbar_pa = 50_000.0
        rho_kg_m3 = 0.5
        sound_speed_mps = 340.0
        speed_mps = math.sqrt(2.0 * qbar_pa / rho_kg_m3)
        velocity = np.array([speed_mps, 0.0, 0.0])
        omega = np.zeros(3)
        quaternion = np.array([1.0, 0.0, 0.0, 0.0])

        for stage_index, (stage_id, physical_sign) in enumerate(
            zip(stage_ids, physical_signs)
        ):
            stage = preset.stages[stage_index]
            stage_contract = presets._stage_aero_preset(
                preset, stage_index
            )
            aero, _report = presets._make_aero(
                stage_contract,
                catalog_yaml_path=(
                    stage_root / stage_id / "rocket_properties.yaml"
                ),
                fin_location=stage.fin_location,
                n_fins=stage.fin_count or 4,
                fin_config=stage.fin_config,
                apply_high_mach_correction=False,
            )
            yaw_impulse = math.radians(1.0)
            physical_fins = list(
                m13_py.gnc.inverse_mix(
                    0.0,
                    physical_sign * yaw_impulse,
                    0.0,
                    m13_py.gnc.FinLayout.X,
                )
            )
            neutral = aero.compute_state(
                velocity,
                omega,
                quaternion,
                qbar_pa,
                rho_kg_m3,
                [0.0, 0.0, 0.0, 0.0],
                True,
                sound_speed_mps,
            )
            pulsed = aero.compute_state(
                velocity,
                omega,
                quaternion,
                qbar_pa,
                rho_kg_m3,
                physical_fins,
                True,
                sound_speed_mps,
            )
            delta_yaw_moment = float(
                pulsed.moments[2] - neutral.moments[2]
            )
            assert delta_yaw_moment > 0.0, (
                stage_id,
                physical_fins,
                delta_yaw_moment,
            )

    def test_raj_primary_allocator_closes_signed_moment_chain_each_stage(self):
        """The separated/primary path uses the same signed-table contract.

        This is intentionally distinct from the fused direct-fin test above:
        it exercises ``ControlCmd -> FinAllocator -> AerodynamicsModel`` with
        the exact Raj booster/warhead tables and their reported derivatives.
        """
        import math

        import numpy as np

        from m13_py.server import gnc_factories, presets

        rocket_id = "rocket_canard_warhead_raj"
        preset = presets.get_preset(rocket_id)
        stage_root = (
            Path(__file__).resolve().parents[2]
            / "web/public/data/rocket_models"
            / rocket_id
            / "stages"
        )
        qbar_pa = 50_000.0
        rho_kg_m3 = 1.225
        sound_speed_mps = 340.0
        speed_mps = math.sqrt(2.0 * qbar_pa / rho_kg_m3)
        velocity = np.array([speed_mps, 0.0, 0.0])
        quaternion = np.array([1.0, 0.0, 0.0, 0.0])

        for stage_index, stage_id in enumerate(("booster", "warhead")):
            stage = preset.stages[stage_index]
            aero, report = presets._make_aero(
                presets._stage_aero_preset(preset, stage_index),
                catalog_yaml_path=(
                    stage_root / stage_id / "rocket_properties.yaml"
                ),
                fin_location=stage.fin_location,
                n_fins=stage.fin_count or 4,
                fin_config=stage.fin_config,
                apply_high_mach_correction=False,
            )
            assert report.fin_cm_delta_per_rad not in (None, 0.0)
            assert report.fin_cn_delta_per_rad not in (None, 0.0)
            assert report.s_ref_m2 not in (None, 0.0)
            assert report.d_ref_m not in (None, 0.0)
            match = gnc_factories.FinAeroMatch(
                cm_delta_per_rad=float(report.fin_cm_delta_per_rad),
                cn_delta_per_rad=float(report.fin_cn_delta_per_rad),
                yaw_moment_delta_per_rad=float(
                    report.fin_yaw_moment_delta_per_rad
                ),
                s_ref_m2=float(report.s_ref_m2),
                d_ref_m=float(report.d_ref_m),
                cl_delta_per_rad=report.fin_cl_delta_per_rad,
            )
            allocator = gnc_factories.build_allocator_backend(
                "fins", fin_match=match
            )
            nav = m13_py.gnc.NavState()
            nav.vel_ned = velocity
            nav.alt = 0.0
            command = m13_py.gnc.ControlCmd()
            command.moment_body = np.array([0.0, 5.0, 5.0])
            actuator = allocator.allocate(command, nav)

            neutral = aero.compute_state(
                velocity,
                np.zeros(3),
                quaternion,
                qbar_pa,
                rho_kg_m3,
                [0.0, 0.0, 0.0, 0.0],
                True,
                sound_speed_mps,
            )
            pulsed = aero.compute_state(
                velocity,
                np.zeros(3),
                quaternion,
                qbar_pa,
                rho_kg_m3,
                actuator.fin_deflections,
                True,
                sound_speed_mps,
            )
            assert float(pulsed.moments[1] - neutral.moments[1]) > 0.0
            assert float(pulsed.moments[2] - neutral.moments[2]) > 0.0


class TestRollChannelReachesFins:
    """J-FRG roll channel — an authored k_roll must reach the fins (Rule #99),
    closing the F111 accepted-dead-data leak.

    k_roll is authored end-to-end (UI FrgGainScheduleCard → frg_params → loader
    → schedule → FrgThreeLoopGains.k_roll) but FrgThreeLoop USED to drop
    delta_roll to 0, so the authored gain changed nothing. The roll-rate-damping
    fix (delta_roll = −k_roll·ω_roll) makes it live: a body roll rate now drives
    the fins whenever k_roll is authored. Proven at the exact FusedGnc.compute
    surface the server calls.
    """

    @staticmethod
    def _rolling_terminal_nav():
        import numpy as np
        nav = m13_py.gnc.NavState()
        nav.flight_phase = 11                       # Terminal → SixPhase 6
        nav.vel_ned = np.array([300.0, 0.0, 0.0])   # q̄ > 0
        nav.omega_body = np.array([0.2, 0.0, 0.0])  # body roll rate 0.2 rad/s
        nav.t = 0.02
        return nav

    def test_authored_k_roll_drives_the_fin(self):
        # SixPhase Terminal = 6; scalar k_roll only (÷q̄). Rule #99 must_change.
        cfg = m13_py.gnc.FusedReserveConfig()
        cfg.set_v4_bit_identical_roll_sign()  # J-FRG-PRE-P0A-FALLBACK-PURGE
        cfg.set_phase_gains(6, 0.0, 0.0, 0.0, 100.0, 1.0)
        cmd = m13_py.gnc.FusedGnc(cfg).compute(self._rolling_terminal_nav(), None, 11)
        fins = list(cmd.fin_cmd_direct)
        assert cmd.has_fin_cmd_direct
        assert any(abs(x) > 1e-9 for x in fins), fins

    def test_zero_k_roll_leaves_fins_neutral(self):
        # Same rolling nav, k_roll = 0 ⇒ neutral (isolates k_roll as the driver).
        cfg = m13_py.gnc.FusedReserveConfig()
        cfg.set_v4_bit_identical_roll_sign()  # J-FRG-PRE-P0A-FALLBACK-PURGE
        cfg.set_phase_gains(6, 0.0, 0.0, 0.0, 0.0, 1.0)
        cmd = m13_py.gnc.FusedGnc(cfg).compute(self._rolling_terminal_nav(), None, 11)
        assert all(abs(x) < 1e-15 for x in cmd.fin_cmd_direct)

    def test_no_roll_rate_no_roll_fin(self):
        # k_roll authored but ZERO roll rate ⇒ no deflection (rate feedback).
        import numpy as np
        cfg = m13_py.gnc.FusedReserveConfig()
        cfg.set_v4_bit_identical_roll_sign()  # J-FRG-PRE-P0A-FALLBACK-PURGE
        cfg.set_phase_gains(6, 0.0, 0.0, 0.0, 100.0, 1.0)
        nav = self._rolling_terminal_nav()
        nav.omega_body = np.array([0.0, 0.0, 0.0])
        cmd = m13_py.gnc.FusedGnc(cfg).compute(nav, None, 11)
        assert all(abs(x) < 1e-15 for x in cmd.fin_cmd_direct)


class TestBoostVelocityTrimReachesCommand:
    """J-FRG velocity-loss trim — v4 theta_p reaches the boost fins (Rule #99).

    Energy management (GUIDANCE.cpp:139-215) latched at Boost2 entry from the
    speed deficit vs VburnOut. Proven at the FusedGnc.compute surface the server
    calls: an authored VburnOut deflects the boost fins differently from no-trim,
    while the fin path (schedule → three-loop → inverse_mix) is unchanged.
    """

    @staticmethod
    def _boost2_nav(t: float, v_north: float):
        import numpy as np
        nav = m13_py.gnc.NavState()
        nav.flight_phase = 4       # PoweredAscent
        nav.stage_index = 1        # ⇒ SixPhase Boost2 (the latch gate)
        nav.t = t
        nav.vel_ned = np.array([v_north, 0.0, 0.0])
        return nav

    @staticmethod
    def _boost_cfg(with_trim: bool):
        cfg = m13_py.gnc.FusedReserveConfig()
        cfg.set_v4_bit_identical_roll_sign()  # J-FRG-PRE-P0A-FALLBACK-PURGE
        cfg.set_boost_reference([0.0, 100.0], [45.0, 45.0], [0.0, 0.0])
        cfg.set_phase_gains(2, 5.0, 0.0, 0.0, 0.0, 1.0)  # Boost2 k_att → fins
        if with_trim:
            cfg.set_boost_velocity_trim(
                800.0, 0.7, 0.0, 10.0, 45.0, 5.5,
                False, False,
            )  # VburnOut=800, generic linear shaping
        return cfg

    def test_authored_vburnout_changes_the_boost_fin(self):
        # Two ticks: t=40 latches (ramp=0), t=43 applies the ramped loft trim.
        g = m13_py.gnc.FusedGnc(self._boost_cfg(with_trim=True))
        g.compute(self._boost2_nav(40.0, 500.0), None, 4)
        trimmed = list(g.compute(self._boost2_nav(43.0, 500.0), None, 4).fin_cmd_direct)
        g2 = m13_py.gnc.FusedGnc(self._boost_cfg(with_trim=False))
        g2.compute(self._boost2_nav(40.0, 500.0), None, 4)
        plain = list(g2.compute(self._boost2_nav(43.0, 500.0), None, 4).fin_cmd_direct)
        # Rule #99: the authored VburnOut trim changes the boost fin command.
        assert any(abs(a - b) > 1e-9 for a, b in zip(trimmed, plain)), (trimmed, plain)

    def test_no_vburnout_is_deterministic_table_tracking(self):
        # No trim ⇒ two identical configs reproduce the fins bit-for-bit (Rule #20).
        g = m13_py.gnc.FusedGnc(self._boost_cfg(with_trim=False))
        g.compute(self._boost2_nav(40.0, 500.0), None, 4)
        a = list(g.compute(self._boost2_nav(43.0, 500.0), None, 4).fin_cmd_direct)
        g2 = m13_py.gnc.FusedGnc(self._boost_cfg(with_trim=False))
        g2.compute(self._boost2_nav(40.0, 500.0), None, 4)
        b = list(g2.compute(self._boost2_nav(43.0, 500.0), None, 4).fin_cmd_direct)
        assert a == b


class TestFusedReserveGamaCorrectionProjection:
    """J-FRG Gama — the Python loader projects an inline ``gama_correction``
    wire block through ``build_fused_reserve_config`` into a FusedReserveConfig
    that measurably steers the coast fins (Rule #98/#99 reach + influence),
    while its absence / inactive form stays bit-exact neutral (Rule #20).

    v4 DEFINED but NEVER CALLED Gama_correction — this is a NEW opt-in
    capability proven here to be genuinely wired end-to-end (wire → loader →
    config → C++ law → fins), not vaporware (Rule #36).
    """

    # Ballistic-phase scalar gains so a non-zero guidance du_pitch reaches the
    # fins (empty gains ⇒ zero fins regardless of guidance).
    _PHASE_GAINS = {
        "ballistic": {
            "form": "q_norm_scalar",
            "k_att": 1.0,
            "k_rate": 0.0,
            "k_int": 0.0,
            "k_roll": 0.0,
            "q_floor_pa": 1.0,
        }
    }

    # Active gama: reference altitude 1000 m while the vehicle flies at 900 m ⇒
    # below reference ⇒ +Δγ (climb back). ramp_s = 0 ⇒ full on the first
    # decelerating tick.
    _ACTIVE_GAMA = {
        "L_x": 0.0,
        "L_y": 0.001,
        "L_v": 0.0,
        "L_gama": 10.0,
        "clamp_rad": 0.07,
        "ramp_s": 0.0,
        "reference": {
            "time_s": [0.0, 100.0],
            "downrange_m": [0.0, 50000.0],
            "altitude_m": [1000.0, 1000.0],
            "speed_mps": [600.0, 600.0],
        },
    }

    @staticmethod
    def _coast_fins(cfg):
        """Two Midcourse(10) ticks at 900 m, decelerating 600→500 m/s.

        vel_ned(2) = 0 ⇒ the Ballistic bucket (base neutral), so the ONLY pitch
        command is Δγ; the gate opens on the 2nd (decelerating) tick.
        """
        g = m13_py.gnc.FusedGnc(cfg)
        n1 = m13_py.gnc.NavState()
        n1.t = 1.0
        n1.pos_ned = [40000.0, 0.0, -900.0]
        n1.vel_ned = [600.0, 0.0, 0.0]
        g.compute(n1, None, 10)  # FlightPhase.Midcourse → Ballistic (vd = 0)
        n2 = m13_py.gnc.NavState()
        n2.t = 2.0
        n2.pos_ned = [40000.0, 0.0, -900.0]
        n2.vel_ned = [500.0, 0.0, 0.0]  # decelerating ⇒ gate opens
        return list(g.compute(n2, None, 10).fin_cmd_direct)

    def test_gama_projected_from_wire_influences_coast_fins(self):
        base = build_fused_reserve_config(
            None, m13_py, frg_params={"phases": self._PHASE_GAINS})
        with_gama = build_fused_reserve_config(
            None,
            m13_py,
            frg_params={
                "phases": self._PHASE_GAINS,
                "gama_correction": self._ACTIVE_GAMA,
            },
        )
        base_fins = self._coast_fins(base)
        gama_fins = self._coast_fins(with_gama)
        # Coast base is neutral (du_pitch = 0 ⇒ zero fins); Δγ steers them.
        assert base_fins == [0.0, 0.0, 0.0, 0.0]
        assert gama_fins != [0.0, 0.0, 0.0, 0.0]

    def test_gama_absent_is_bit_exact_neutral(self):
        cfg = build_fused_reserve_config(None, m13_py, frg_params={})
        assert self._coast_fins(cfg) == [0.0, 0.0, 0.0, 0.0]

    def test_gama_inactive_when_L_gama_zero(self):
        inactive = dict(self._ACTIVE_GAMA, L_gama=0.0)
        cfg = build_fused_reserve_config(
            None,
            m13_py,
            frg_params={
                "phases": self._PHASE_GAINS,
                "gama_correction": inactive,
            },
        )
        # L_gama = 0 ⇒ correction inactive ⇒ coast stays neutral even though a
        # reference is present (Rule #20 fail-safe).
        assert self._coast_fins(cfg) == [0.0, 0.0, 0.0, 0.0]


class TestFusedReserveRateFilterProjection:
    """J-FRG rate-filter — the Python loader projects an inline ``rate_filter``
    wire block through ``build_fused_reserve_config`` into a FusedReserveConfig
    that measurably changes the control rate feedback (Rule #98/#99 reach +
    influence), while its absence / passthrough form stays bit-exact neutral
    (Rule #20).

    The v4 Wx/Wy/Wz_filter is CONTROL (a low-pass on the body rates before the
    three-loop rate feedback), used every tick in v4 but with PHASE-scheduled
    coefficients + a 2nd-order terminal lead; this single per-axis EMA is a
    declared simplification that must be measured (Rule #34/#36).
    """

    # Ballistic-phase gains: k_rate only (pitch/yaw rate feedback) so a body
    # pitch rate reaches the fins with NO guidance command (base du_pitch = 0).
    _RATE_GAINS = {
        "ballistic": {
            "form": "q_norm_scalar",
            "k_att": 0.0,
            "k_rate": 1.0,
            "k_int": 0.0,
            "k_roll": 0.0,
            "q_floor_pa": 1.0,
        }
    }

    @staticmethod
    def _rate_fins(cfg):
        """Two Midcourse(10) ticks: seed at ω = 0, then STEP pitch rate to 0.4.

        vel_ned(2) = 0 ⇒ the Ballistic bucket (base du_pitch = 0), so the ONLY
        pitch command is −k_rate·(filtered pitch rate). Tick 1 seeds the filter;
        tick 2 applies the step so the EMA lag (if active) shows up.
        """
        g = m13_py.gnc.FusedGnc(cfg)
        n1 = m13_py.gnc.NavState()
        n1.t = 1.0
        n1.pos_ned = [40000.0, 0.0, -900.0]
        n1.vel_ned = [600.0, 0.0, 0.0]
        n1.omega_body = [0.0, 0.0, 0.0]
        g.compute(n1, None, 10)  # seed filter to 0
        n2 = m13_py.gnc.NavState()
        n2.t = 2.0
        n2.pos_ned = [40000.0, 0.0, -900.0]
        n2.vel_ned = [600.0, 0.0, 0.0]
        n2.omega_body = [0.0, 0.4, 0.0]  # step ⇒ filtered lags passthrough
        return list(g.compute(n2, None, 10).fin_cmd_direct)

    def test_rate_filter_projected_from_wire_influences_fins(self):
        passthrough = build_fused_reserve_config(
            None, m13_py, frg_params={"phases": self._RATE_GAINS})
        filtered = build_fused_reserve_config(
            None,
            m13_py,
            frg_params={
                "phases": self._RATE_GAINS,
                "rate_filter": {"alpha_pitch": 0.5},
            },
        )
        pf = self._rate_fins(passthrough)
        ff = self._rate_fins(filtered)
        # Rate feedback active ⇒ non-zero fins; the EMA changes them.
        assert pf != [0.0, 0.0, 0.0, 0.0]
        assert ff != pf

    def test_rate_filter_lag_halves_step_response(self):
        # alpha_pitch = 0.5, seeded to 0: a step to 0.4 rad/s gives a filtered
        # rate 0.5·0.4 = 0.2 ⇒ EXACTLY half the passthrough fin response on that
        # tick (linear rate feedback + linear inverse_mix).
        passthrough = build_fused_reserve_config(
            None, m13_py, frg_params={"phases": self._RATE_GAINS})
        filtered = build_fused_reserve_config(
            None,
            m13_py,
            frg_params={
                "phases": self._RATE_GAINS,
                "rate_filter": {"alpha_pitch": 0.5},
            },
        )
        pf = self._rate_fins(passthrough)
        ff = self._rate_fins(filtered)
        assert pf != [0.0, 0.0, 0.0, 0.0]
        for a, b in zip(ff, pf):
            assert a == pytest.approx(0.5 * b, rel=1e-9, abs=1e-15)

    def test_rate_filter_absent_matches_passthrough_alpha_one(self):
        # No rate_filter block ⇒ raw feedback; an explicit alpha = 1 block ⇒
        # passthrough. The two must be bit-identical (Rule #20 inert when off).
        absent = build_fused_reserve_config(
            None, m13_py, frg_params={"phases": self._RATE_GAINS})
        alpha_one = build_fused_reserve_config(
            None,
            m13_py,
            frg_params={
                "phases": self._RATE_GAINS,
                "rate_filter": {
                    "alpha_roll": 1.0,
                    "alpha_pitch": 1.0,
                    "alpha_yaw": 1.0,
                },
            },
        )
        assert self._rate_fins(absent) == self._rate_fins(alpha_one)


class TestFusedReserveGlideCruiseProjection:
    """J-FRG terminal glide-cruise — the Python loader projects an inline
    ``glide_cruise`` wire block through ``build_fused_reserve_config`` into a
    FusedReserveConfig whose Terminal phase GLIDES (altitude-hold) until the
    slant-range gate hands off to biased-PN (Rule #98/#99 reach + influence),
    while its absence / inactive form leaves the Terminal at biased-PN,
    bit-identical (Rule #20).

    The v4 control_altitude + homing_phase is GUIDANCE, used to glide HGV/glide
    vehicles (currently unactivated); the range-only gate + cos(gamma) feed-
    forward are declared simplifications that must be measured (Rule #34/#36).
    """

    # Terminal gains: k_att only, so the glide/PN du_pitch reaches the fins with
    # no rate/integral term in the way.
    _TERM_GAINS = {
        "terminal": {
            "form": "q_norm_scalar",
            "k_att": 1.0,
            "k_rate": 0.0,
            "k_int": 0.0,
            "k_roll": 0.0,
            "q_floor_pa": 1.0,
        }
    }
    _GLIDE = {"cruise_altitude_m": 10000.0, "homing_range_m": 2000.0}

    @staticmethod
    def _terminal_fins(cfg, target_n):
        """One Terminal(11) tick at 9 km alt (below the 10 km cruise), level, with
        the target `target_n` metres downrange at the same altitude."""
        g = m13_py.gnc.FusedGnc(cfg)
        nav = m13_py.gnc.NavState()
        nav.t = 1.0
        nav.pos_ned = [0.0, 0.0, -9000.0]   # 9 km altitude
        nav.vel_ned = [250.0, 0.0, 0.0]     # level, horizontal ⇒ q̄ > 0
        tgt = m13_py.gnc.TargetState()
        tgt.pos_ned_launch = [target_n, 0.0, -9000.0]
        tgt.has_pos_ned_launch = True
        return list(g.compute(nav, tgt, 11).fin_cmd_direct)

    def test_glide_projected_from_wire_makes_terminal_glide(self):
        # Far target (30 km ≫ 2 km gate) ⇒ GLIDE: below the cruise altitude ⇒
        # a climb command reaches the fins. Terminal biased-PN is NOT configured
        # (N = 0), so WITHOUT the glide the Terminal command is zero — the
        # non-zero fins are unambiguously the glide's doing (Rule #99).
        glide = build_fused_reserve_config(
            None, m13_py,
            frg_params={"phases": self._TERM_GAINS, "glide_cruise": self._GLIDE})
        fins = self._terminal_fins(glide, target_n=30000.0)
        assert any(abs(x) > 1e-9 for x in fins), fins

    def test_glide_absent_is_bit_exact_neutral(self):
        # No glide block + no terminal PN config ⇒ the Terminal command is zero
        # (biased-PN with N = 0), so the fins are neutral (Rule #20).
        cfg = build_fused_reserve_config(
            None, m13_py, frg_params={"phases": self._TERM_GAINS})
        assert self._terminal_fins(cfg, target_n=30000.0) == [0.0, 0.0, 0.0, 0.0]

    def test_glide_inactive_when_homing_range_zero(self):
        # A cruise altitude with NO hand-off range ⇒ INACTIVE (a glide that never
        # homes is unsafe), so the Terminal stays biased-PN ⇒ neutral here
        # (Rule #20 fail-safe — incomplete config is off, not half-on).
        inactive = {"cruise_altitude_m": 10000.0, "homing_range_m": 0.0}
        cfg = build_fused_reserve_config(
            None, m13_py,
            frg_params={"phases": self._TERM_GAINS, "glide_cruise": inactive})
        assert self._terminal_fins(cfg, target_n=30000.0) == [0.0, 0.0, 0.0, 0.0]


class TestFusedReserveSaturationProjection:
    """J-FRG saturation — the Python loader projects an inline ``saturation`` wire
    block through ``build_fused_reserve_config`` into a FusedReserveConfig whose
    control loop is CLAMPED (v4 Teta_sat command saturation), while its absence /
    all-zero form leaves the loop un-clamped, bit-identical (Rule #20).

    v4's per-phase Teta_sat/Roll_sat + out_integ anti-windup + coast hold +
    departure guard are CONTROL-loop hygiene used every tick; the q̄-slope in Pa
    tracks the plant's TRUE q̄ (an intentional Rule #108 + measured Rule #109
    divergence from v4's non-ISA q at altitude).
    """

    _TERM_GAINS = {
        "terminal": {
            "form": "q_norm_scalar",
            "k_att": 1.0,
            "k_rate": 0.0,
            "k_int": 0.0,
            "k_roll": 0.0,
            "q_floor_pa": 1.0,
        }
    }
    _TERMINAL = {
        "N": 4.5,
        "impact_angle_deg": -70.0,
        "tau_pn_s": 10.0,
        "accel_limit_g": 35.0,
    }

    @staticmethod
    def _terminal_fins(cfg):
        """One Terminal(11) tick homing on a target 3 km downrange, 800 m below."""
        g = m13_py.gnc.FusedGnc(cfg)
        nav = m13_py.gnc.NavState()
        nav.t = 1.0
        nav.pos_ned = [0.0, 0.0, -5000.0]
        nav.vel_ned = [300.0, 0.0, 20.0]     # ~300 m/s ⇒ q̄ > 0
        tgt = m13_py.gnc.TargetState()
        tgt.pos_ned_launch = [3000.0, 0.0, -4200.0]
        tgt.has_pos_ned_launch = True
        return list(g.compute(nav, tgt, 11).fin_cmd_direct)

    def test_command_saturation_clamps_the_fins(self):
        # The biased-PN command drives a real fin deflection; a TIGHT command
        # clamp (bias 0.001 rad, no q̄ slope) caps it ⇒ smaller fins (Rule #99).
        base = build_fused_reserve_config(
            None, m13_py,
            frg_params={"phases": self._TERM_GAINS, "terminal": self._TERMINAL})
        clamped = build_fused_reserve_config(
            None,
            m13_py,
            frg_params={
                "phases": self._TERM_GAINS,
                "terminal": self._TERMINAL,
                "saturation": {
                    "phases": {
                        "terminal": {
                            "cmd_pitch_bias_rad": 0.001,
                            "cmd_yaw_bias_rad": 0.001,
                        }
                    }
                },
            },
        )
        bf = self._terminal_fins(base)
        cf = self._terminal_fins(clamped)
        assert max(abs(x) for x in bf) > 1e-6, bf
        assert max(abs(x) for x in cf) < max(abs(x) for x in bf)

    def test_saturation_absent_is_bit_exact(self):
        # No saturation block vs an explicit all-zero block ⇒ bit-identical
        # (un-clamped loop, Rule #20 inert when off).
        base = build_fused_reserve_config(
            None, m13_py,
            frg_params={"phases": self._TERM_GAINS, "terminal": self._TERMINAL})
        empty_sat = build_fused_reserve_config(
            None,
            m13_py,
            frg_params={
                "phases": self._TERM_GAINS,
                "terminal": self._TERMINAL,
                "saturation": {
                    "phases": {
                        "terminal": {
                            "cmd_pitch_bias_rad": 0.0,
                            "cmd_pitch_slope_rad_per_pa": 0.0,
                            "roll_sat_bias_rad": 0.0,
                            "integ_pitch_limit": 0.0,
                            "integ_reset": "free",
                        }
                    },
                    "departure_roll_rate_rad_s": 0.0,
                    "departure_roll_fin_rad": 0.0,
                },
            },
        )
        assert self._terminal_fins(base) == self._terminal_fins(empty_sat)


# ── J-FRG-PRE-P0A-FALLBACK-PURGE — Rule #12/#13 adversarial matrix ──────────
#
# The roll-control sign fields on FusedReserveConfig used to default to +1,
# which silently swallowed missing catalog authoring. Per the pre-Phase-0A
# fallback purge they now have NO default and reject non-finite/zero at
# authoring; construction of FusedGnc rejects a config that never authored
# either sign. pybind11 translates std::invalid_argument to ValueError by
# default, so we expect ValueError on the Python side.
class TestRollSignAdversarial:
    def test_raj_signs_are_derived_from_both_stage_aero_tables(self):
        from m13_py.server.fused_reserve_loader import _load_props

        props = _load_props("rocket_canard_warhead_raj")
        assert props is not None
        assert _roll_control_signs_from_catalog(
            "rocket_canard_warhead_raj", props
        ) == (1.0, 1.0)

    def test_rejects_nan_boost(self):
        cfg = m13_py.gnc.FusedReserveConfig()
        with pytest.raises(ValueError):
            cfg.set_roll_control_sign(float("nan"), 1.0)

    def test_rejects_inf_post_sep(self):
        cfg = m13_py.gnc.FusedReserveConfig()
        with pytest.raises(ValueError):
            cfg.set_roll_control_sign(1.0, float("inf"))

    def test_rejects_zero_boost(self):
        cfg = m13_py.gnc.FusedReserveConfig()
        with pytest.raises(ValueError):
            cfg.set_roll_control_sign(0.0, 1.0)

    def test_rejects_zero_post_sep(self):
        cfg = m13_py.gnc.FusedReserveConfig()
        with pytest.raises(ValueError):
            cfg.set_roll_control_sign(1.0, 0.0)

    def test_fused_gnc_ctor_rejects_unset_sign(self):
        # Default-constructed config: no roll sign authored ⇒ FusedGnc ctor
        # rejects (no silent +1 fallback per J-FRG-PRE-P0A-FALLBACK-PURGE).
        cfg = m13_py.gnc.FusedReserveConfig()
        with pytest.raises(ValueError):
            m13_py.gnc.FusedGnc(cfg)

    def test_v4_bit_identical_shortcut_allows_construction(self):
        # The self-documenting shortcut authors both stages ⇒ ctor succeeds.
        cfg = m13_py.gnc.FusedReserveConfig()
        cfg.set_v4_bit_identical_roll_sign()
        m13_py.gnc.FusedGnc(cfg)  # no throw

    @pytest.mark.parametrize("boost,post_sep", [(1.0, -1.0), (-1.0, 1.0)])
    def test_accepts_both_signed_directions(self, boost, post_sep):
        cfg = m13_py.gnc.FusedReserveConfig()
        cfg.set_transverse_control_signs(1.0, 1.0, 1.0, 1.0)
        cfg.set_roll_control_sign(boost, post_sep)
        m13_py.gnc.FusedGnc(cfg)  # no throw


class TestTransverseSignAdversarial:
    @pytest.mark.parametrize(
        "boost,post_sep",
        [
            (float("nan"), 1.0),
            (1.0, float("inf")),
            (0.0, 1.0),
            (1.0, 0.0),
        ],
    )
    def test_rejects_non_finite_or_zero(self, boost, post_sep):
        cfg = m13_py.gnc.FusedReserveConfig()
        with pytest.raises(ValueError):
            cfg.set_transverse_control_signs(
                boost, post_sep, -boost, -post_sep
            )

    def test_ctor_rejects_missing_transverse_even_with_roll(self):
        cfg = m13_py.gnc.FusedReserveConfig()
        cfg.set_roll_control_sign(1.0, 1.0)
        with pytest.raises(ValueError):
            m13_py.gnc.FusedGnc(cfg)

    @pytest.mark.parametrize("boost,post_sep", [(1.0, -1.0), (-1.0, 1.0)])
    def test_accepts_both_signed_directions(self, boost, post_sep):
        cfg = m13_py.gnc.FusedReserveConfig()
        cfg.set_transverse_control_signs(
            boost, post_sep, -boost, -post_sep
        )
        cfg.set_roll_control_sign(1.0, 1.0)
        m13_py.gnc.FusedGnc(cfg)
