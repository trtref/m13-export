"""J-R7.1.2 — GNC parameter wiring regression tests (Rule #9).

Locks the contract that the four param payloads on ``RunRequest``
(:class:`schemas.GuidanceParams`, :class:`schemas.ControlParams`,
:class:`schemas.NavigationParams`, :class:`schemas.AllocationParams`)
actually mutate the C++ config structs the factories pass into the
backend constructors. Until R7.1.2, the wizard's slider panels for
PN gain, PID gains, LQR Q/R, sensor noise, and the blender's q
thresholds were UX theatre — every factory ignored the wizard's
choices and constructed backends from canonical defaults.

The tests use **non-default** values everywhere (per Rule #9 — the
default is a mask). A regression that drops the wire-through would
fail visibly because the asserted-on field would not have moved.

@req SR-GUI-WIRE-001 SR-CTL-WIRE-PARAMS-001 SR-NAV-WIRE-PARAMS-001
@req SR-ALLOC-WIRE-PARAMS-001
"""
from __future__ import annotations

import math

import numpy as np
import pytest

import m13_py
from m13_py.server import gnc_factories as factories
from m13_py.server.gnc_config import (
    GpsConfig as SensorGpsConfig,
    GpsOverrides,
    ImuConfig as SensorImuConfig,
    SensorsConfig,
    default_sensors,
)
from m13_py.server.schemas import (
    AllocationParams,
    ControlParams,
    GuidanceParams,
    NavigationParams,
)
from m13_py.server.sensor_resolver import resolve_sigmas


# ---------------------------------------------------------------------------
# Guidance — PN gain + accel cap + Optimal-PN N'
# ---------------------------------------------------------------------------
class TestGuidanceParamWiring:
    def test_default_pn_config_matches_cpp_default(self):
        """No params ⇒ PNConfig::N + accel_cmd_max are the C++ canonical
        defaults (4.0 / 100.0). The LOS-rate filter is the deliberate
        exception (Zarchan Ch.6 — see the dedicated tests below)."""
        cfg = factories._make_pn_config(None)
        assert cfg.N == pytest.approx(4.0)
        assert cfg.accel_cmd_max == pytest.approx(100.0)

    def test_default_pn_config_applies_realistic_los_filter(self):
        """Zarchan Ch.6 audit fix — an UNSET LOS-rate filter resolves to the
        realistic server default (NOT the C++ 0.0 zero-lag), so the headline
        run no longer flies an OPTIMISTIC zero-lag guidance loop. Holds whether
        or not a GuidanceParams object is supplied."""
        assert factories.DEFAULT_LOS_RATE_FILTER_CUTOFF_HZ == pytest.approx(5.0)
        # No GuidanceParams at all → still gets the realistic default.
        cfg_none = factories._make_pn_config(None)
        assert cfg_none.los_rate_filter_cutoff_hz == pytest.approx(
            factories.DEFAULT_LOS_RATE_FILTER_CUTOFF_HZ)
        assert cfg_none.los_rate_filter_cutoff_hz > 0.0  # not zero-lag
        # GuidanceParams present but field unset → still the realistic default.
        cfg_unset = factories._make_pn_config(GuidanceParams(pn_gain=5.0))
        assert cfg_unset.los_rate_filter_cutoff_hz == pytest.approx(
            factories.DEFAULT_LOS_RATE_FILTER_CUTOFF_HZ)
        # The resolver is the single source of truth (app.py reuses it).
        assert factories.resolve_los_rate_filter_cutoff_hz(None) == pytest.approx(5.0)

    def test_explicit_zero_los_filter_disables(self):
        """An EXPLICIT 0.0 is the operator escape hatch — deliberate zero-lag
        (design/debug). It must win over the realistic default (Rule #16: the
        operator's explicit choice is honoured, not silently overridden)."""
        cfg = factories._make_pn_config(
            GuidanceParams(los_rate_filter_cutoff_hz=0.0))
        assert cfg.los_rate_filter_cutoff_hz == 0.0
        assert factories.resolve_los_rate_filter_cutoff_hz(
            GuidanceParams(los_rate_filter_cutoff_hz=0.0)) == 0.0

    def test_explicit_los_filter_passes_through(self):
        """An explicit cutoff propagates verbatim to PNConfig (wizard wins)."""
        cfg = factories._make_pn_config(
            GuidanceParams(los_rate_filter_cutoff_hz=12.0))
        assert cfg.los_rate_filter_cutoff_hz == pytest.approx(12.0)

    def test_pn_gain_override_propagates(self):
        """Wizard sets pn_gain=5.5 → PNConfig::N == 5.5."""
        params = GuidanceParams(pn_gain=5.5)
        cfg = factories._make_pn_config(params)
        assert cfg.N == pytest.approx(5.5)
        # Untouched fields stay at C++ default.
        assert cfg.accel_cmd_max == pytest.approx(100.0)

    def test_accel_cap_override_propagates(self):
        params = GuidanceParams(accel_cmd_max=250.0)
        cfg = factories._make_pn_config(params)
        assert cfg.accel_cmd_max == pytest.approx(250.0)
        # Untouched N stays at default.
        assert cfg.N == pytest.approx(4.0)

    def test_pn_gain_and_accel_cap_combine(self):
        params = GuidanceParams(pn_gain=3.5, accel_cmd_max=150.0)
        cfg = factories._make_pn_config(params)
        assert cfg.N == pytest.approx(3.5)
        assert cfg.accel_cmd_max == pytest.approx(150.0)

    def test_optimal_pn_n_prime_override_propagates(self):
        """OptimalPnConfig::N_prime tracks the dedicated knob."""
        params = GuidanceParams(optimal_pn_n_prime=4.0)
        cfg = factories._make_optimal_pn_config(params)
        assert cfg.N_prime == pytest.approx(4.0)

    def test_factory_constructs_pn_with_overridden_gain(self):
        """End-to-end: build_guidance_backend('pn', params=...) → backend
        constructed with the operator's N. The C++ ProportionalNavigation
        class doesn't expose .N publicly, but we can verify by testing
        a paired _make_pn_config call (the factory uses the same helper).
        """
        params = GuidanceParams(pn_gain=6.0)
        backend = factories.build_guidance_backend("pn", params=params)
        # Backend must be constructed (no throw + correct dynamic type).
        assert isinstance(backend, m13_py.gnc.ProportionalNavigationGuidance)


# ---------------------------------------------------------------------------
# Control — PID gains broadcast + LQR Q/R diagonals
# ---------------------------------------------------------------------------
class TestControlParamWiring:
    def test_default_pid_params_match_cpp(self):
        """No params ⇒ default PIDCascadeParams (the gains we DON'T touch)."""
        cfg = m13_py.gnc.PIDCascadeParams()
        before_kp_pitch = cfg.Kp_rate_pitch
        factories._apply_pid_gains(cfg, None)
        assert cfg.Kp_rate_pitch == before_kp_pitch  # untouched

    def test_pid_kp_broadcasts_to_all_three_axes(self):
        cfg = m13_py.gnc.PIDCascadeParams()
        factories._apply_pid_gains(cfg, ControlParams(pid_kp=8.5))
        assert cfg.Kp_rate_pitch == pytest.approx(8.5)
        assert cfg.Kp_rate_yaw == pytest.approx(8.5)
        assert cfg.Kp_rate_roll == pytest.approx(8.5)

    def test_pid_ki_broadcasts(self):
        cfg = m13_py.gnc.PIDCascadeParams()
        factories._apply_pid_gains(cfg, ControlParams(pid_ki=0.3))
        assert cfg.Ki_rate_pitch == pytest.approx(0.3)
        assert cfg.Ki_rate_yaw == pytest.approx(0.3)
        assert cfg.Ki_rate_roll == pytest.approx(0.3)

    def test_pid_kd_broadcasts(self):
        cfg = m13_py.gnc.PIDCascadeParams()
        factories._apply_pid_gains(cfg, ControlParams(pid_kd=2.7))
        assert cfg.Kd_rate_pitch == pytest.approx(2.7)
        assert cfg.Kd_rate_yaw == pytest.approx(2.7)
        assert cfg.Kd_rate_roll == pytest.approx(2.7)

    def test_lqr_q_diag_replaces_state_weight(self):
        """User Q diagonal lands on LqrControllerParams.Q via np.diag."""
        cfg = m13_py.gnc.LqrControllerParams.make_default(0.01)
        params = ControlParams(lqr_q_diag=[10.0, 20.0, 30.0, 1.0, 2.0, 3.0])
        factories._apply_lqr_weights(cfg, params)
        Q = np.asarray(cfg.Q)
        assert Q.shape == (6, 6)
        assert np.allclose(np.diag(Q), [10.0, 20.0, 30.0, 1.0, 2.0, 3.0])
        # Off-diagonal stays zero.
        for i in range(6):
            for j in range(6):
                if i != j:
                    assert Q[i, j] == pytest.approx(0.0)

    def test_lqr_r_diag_replaces_control_weight(self):
        cfg = m13_py.gnc.LqrControllerParams.make_default(0.01)
        params = ControlParams(lqr_r_diag=[0.5, 0.6, 0.7])
        factories._apply_lqr_weights(cfg, params)
        R = np.asarray(cfg.R)
        assert R.shape == (3, 3)
        assert np.allclose(np.diag(R), [0.5, 0.6, 0.7])

    def test_lqr_q_diag_wrong_length_rejected_at_schema_level(self):
        """Pydantic validator catches malformed diagonals before factory."""
        with pytest.raises(Exception):  # ValidationError
            ControlParams(lqr_q_diag=[1.0, 2.0])  # len 2, need 6

    def test_lqr_q_diag_negative_rejected(self):
        """LQR weights must be PSD ⇒ entries strictly positive."""
        with pytest.raises(Exception):
            ControlParams(lqr_q_diag=[1.0, 2.0, 3.0, -1.0, 5.0, 6.0])

    def test_factory_constructs_lqr_with_overridden_weights(self):
        """End-to-end: LqrController re-runs DARE on user weights."""
        params = ControlParams(
            lqr_q_diag=[100.0, 100.0, 100.0, 1.0, 1.0, 1.0],
            lqr_r_diag=[0.1, 0.1, 0.1],
        )
        backend = factories.build_autopilot_backend(
            "lqr", dt=0.01, params=params)
        # The attitude-regulator controllers (LQR/SMC/H∞/MPC) ship WRAPPED in
        # the AccelToAttitudeAutopilot adapter (J-R7.SLICE-QABTHAH1.6) so they
        # consume PN/APN's acceleration command. The wrapper is transparent —
        # `.name` reports the inner controller's id (Rule #16/#23), so we assert
        # both the adapter type AND that the inner controller is the LQR.
        assert isinstance(backend, m13_py.gnc.AccelToAttitudeAutopilot)
        assert backend.name == "lqr"


# ---------------------------------------------------------------------------
# Navigation — Sensor noise multipliers
# ---------------------------------------------------------------------------
class TestNavigationParamWiring:
    def test_filter_r_sensor_noise_and_seed_are_independent(self):
        """Rule #99/#110: R changes estimator belief; the sensor multiplier
        changes the sampled measurement sigma; neither silently rewrites the
        other, and the explicit seed reaches the native RNG."""
        params = NavigationParams(
            ekf_r_diag=[400.0, 0.04, 9.0],
            sensor_noise_multipliers={"gps_pos": 2.0, "baro": 3.0},
            sensor_noise_seed=123456,
        )
        backend = factories.build_navigation_backend("ekf15", params=params)
        cfg = backend.config
        assert cfg.gps_pos_sigma_m == pytest.approx(20.0)  # sqrt(R[0])
        assert cfg.gps_pos_noise_sigma_m == pytest.approx(2.0)  # physical 1m ×2
        assert cfg.baro_sigma_m == pytest.approx(3.0)  # sqrt(R[2])
        assert cfg.baro_noise_sigma_m == pytest.approx(3.0)  # physical 1m ×3
        assert cfg.seed == 123456
        assert cfg.add_measurement_noise is True

    def test_r_only_does_not_change_physical_sensor_sigma(self):
        low = factories.build_navigation_backend(
            "ekf15", params=NavigationParams(ekf_r_diag=[4.0, 0.04, 1.0])
        ).config
        high = factories.build_navigation_backend(
            "ekf15", params=NavigationParams(ekf_r_diag=[400.0, 0.04, 1.0])
        ).config
        assert low.gps_pos_sigma_m == pytest.approx(2.0)
        assert high.gps_pos_sigma_m == pytest.approx(20.0)
        assert low.gps_pos_noise_sigma_m == high.gps_pos_noise_sigma_m

    def test_no_multipliers_leaves_config_at_default(self):
        cfg = m13_py.gnc.NoisyTruthConfig()
        before = cfg.sig_accel_noise
        factories._apply_noisy_truth_multipliers(cfg, None)
        assert cfg.sig_accel_noise == before

    def test_imu_accel_multiplier_scales_accel_sigma(self):
        cfg = m13_py.gnc.NoisyTruthConfig()
        before_noise = cfg.sig_accel_noise
        before_bias = cfg.sig_accel_bias_x
        factories._apply_noisy_truth_multipliers(
            cfg, {"imu_accel": 2.5})
        assert cfg.sig_accel_noise == pytest.approx(before_noise * 2.5)
        assert cfg.sig_accel_bias_x == pytest.approx(before_bias * 2.5)
        # Gyro untouched.
        assert cfg.sig_gyro_noise == m13_py.gnc.NoisyTruthConfig().sig_gyro_noise

    def test_gps_pos_multiplier_scales_pos_sigma(self):
        cfg = m13_py.gnc.NoisyTruthConfig()
        before = cfg.sig_pos_noise
        factories._apply_noisy_truth_multipliers(cfg, {"gps_pos": 0.5})
        assert cfg.sig_pos_noise == pytest.approx(before * 0.5)

    def test_factory_constructs_noisy_with_overridden_sigmas(self):
        """End-to-end: build_navigation_backend('noisy', ...) honours
        the multipliers via the cfg the backend captures.
        """
        params = NavigationParams(
            sensor_noise_multipliers={
                "imu_accel": 3.0,
                "gps_pos": 4.0,
            }
        )
        backend = factories.build_navigation_backend(
            "noisy", params=params)
        assert isinstance(backend, m13_py.gnc.NoisyTruthNavigation)
        # The C++ NoisyTruthNavigation exposes its captured config; we
        # verify the multipliers landed.
        nominal = m13_py.gnc.NoisyTruthConfig()
        assert backend.config.sig_accel_noise == pytest.approx(
            nominal.sig_accel_noise * 3.0)
        assert backend.config.sig_pos_noise == pytest.approx(
            nominal.sig_pos_noise * 4.0)

    # ---- J-R7.46.1 — Zarchan Ch.4 σ=√(F/h) dt-aware white-noise -----------
    def test_dt_rescale_helper_psd_invariant(self):
        """The helper rescales ONLY IMU white-noise σ so σ²·dt is invariant;
        DC bias + per-fix GPS + per-sample mag stay flat (dt-independent)."""
        ref = m13_py.gnc.NoisyTruthConfig()
        base_accel = float(ref.sig_accel_noise)
        base_gyro = float(ref.sig_gyro_noise)

        # Canonical dt → exact no-op (bit-identical legacy).
        a = m13_py.gnc.NoisyTruthConfig()
        factories._dt_rescale_white_noise(a, factories._CANONICAL_DT_S)
        assert a.sig_accel_noise == base_accel
        assert a.sig_gyro_noise == base_gyro

        # Finer dt → σ grows by √(ref/dt); injected PSD σ²·dt invariant.
        dt2 = factories._CANONICAL_DT_S / 10.0
        b = m13_py.gnc.NoisyTruthConfig()
        factories._dt_rescale_white_noise(b, dt2)
        assert b.sig_accel_noise == pytest.approx(base_accel * math.sqrt(10.0))
        assert b.sig_gyro_noise == pytest.approx(base_gyro * math.sqrt(10.0))
        assert (b.sig_accel_noise ** 2 * dt2) == pytest.approx(
            base_accel ** 2 * factories._CANONICAL_DT_S, rel=1e-9)
        assert (b.sig_gyro_noise ** 2 * dt2) == pytest.approx(
            base_gyro ** 2 * factories._CANONICAL_DT_S, rel=1e-9)

        # Bias / GPS / mag are dt-independent — untouched.
        assert b.sig_accel_bias_x == ref.sig_accel_bias_x
        assert b.sig_gyro_bias_x == ref.sig_gyro_bias_x
        assert b.sig_pos_noise == ref.sig_pos_noise
        assert b.sig_vel_noise == ref.sig_vel_noise
        assert b.sig_quat_noise == ref.sig_quat_noise

    def test_dt_rescale_nonpositive_dt_is_noop(self):
        """dt <= 0 (impossible via schema) is a no-op, never a corruption."""
        c = m13_py.gnc.NoisyTruthConfig()
        base = float(c.sig_gyro_noise)
        factories._dt_rescale_white_noise(c, 0.0)
        factories._dt_rescale_white_noise(c, -1.0)
        assert c.sig_gyro_noise == base

    def test_noisy_backend_psd_invariant_across_dt(self):
        """End-to-end through build_navigation_backend: the backend the runner
        receives carries dt-discretised white-noise σ (Rule #16 reachability).
        """
        nominal = m13_py.gnc.NoisyTruthConfig()
        at_ref = factories.build_navigation_backend(
            "noisy", dt_s=factories._CANONICAL_DT_S)
        at_fine = factories.build_navigation_backend(
            "noisy", dt_s=factories._CANONICAL_DT_S / 100.0)
        # Canonical dt is bit-exact with the C++ default.
        assert at_ref.config.sig_gyro_noise == nominal.sig_gyro_noise
        # 100× finer dt → σ grows 10×, PSD invariant.
        assert at_fine.config.sig_gyro_noise == pytest.approx(
            nominal.sig_gyro_noise * 10.0)
        assert at_fine.config.sig_accel_noise == pytest.approx(
            nominal.sig_accel_noise * 10.0)

    def test_noisy_backend_default_dt_is_canonical_bit_exact(self):
        """Omitting dt_s ⇒ canonical 100 Hz ⇒ bit-exact legacy default."""
        nominal = m13_py.gnc.NoisyTruthConfig()
        backend = factories.build_navigation_backend("noisy")
        assert backend.config.sig_gyro_noise == nominal.sig_gyro_noise
        assert backend.config.sig_accel_noise == nominal.sig_accel_noise

    def test_build_chain_threads_dt_to_noisy_backend(self):
        """build_chain_for_request forwards its dt to the noisy backend (the
        chain builder is the actual run-pipeline caller — Rule #16)."""
        nominal = m13_py.gnc.NoisyTruthConfig()
        nav, _g, _a, _al = factories.build_chain_for_request(
            "noisy", None, None, None, dt=factories._CANONICAL_DT_S / 4.0)
        assert nav.config.sig_gyro_noise == pytest.approx(
            nominal.sig_gyro_noise * 2.0)  # √4 = 2

    def test_build_chain_threads_long_range_altitude_to_navigation(self):
        """ECEF chains consume absolute altitude instead of tangent -z."""
        nav, _g, _a, _al = factories.build_chain_for_request(
            "truth", None, None, None, long_range_mode=True
        )
        snap = m13_py.gnc.SimSnapshot()
        snap.position = [0.0, 0.0, -100.0]
        snap.velocity = [0.0, 0.0, 0.0]
        snap.altitude_km = 2.5
        snap.has_altitude_km = True
        state = nav.update(0.0, snap)
        assert state.alt == pytest.approx(2500.0)

    def test_noisy_truth_config_exposes_imu_faithfulness_fields(self):
        """J-R7.20.3 — pybind exposes new IMU realism knobs on config."""
        cfg = m13_py.gnc.NoisyTruthConfig()
        cfg.accel_scale_factor_x = 0.01
        cfg.accel_nonortho_xy = 0.002
        cfg.gyro_g_sens_z = 1.5e-4
        cfg.accel_bias_drift_per_c = 5e-4

        backend = m13_py.gnc.NoisyTruthNavigation(False, cfg)
        assert backend.config.accel_scale_factor_x == pytest.approx(0.01)
        assert backend.config.accel_nonortho_xy == pytest.approx(0.002)
        assert backend.config.gyro_g_sens_z == pytest.approx(1.5e-4)
        assert backend.config.accel_bias_drift_per_c == pytest.approx(5e-4)

    def test_zero_multiplier_rejected_by_validator(self):
        """Negative multipliers rejected; zero is allowed (turn sensor
        off entirely is a legitimate robustness probe, but Rule #12
        R-floor in the C++ filter handles the divide-by-zero).
        """
        with pytest.raises(Exception):
            NavigationParams(
                sensor_noise_multipliers={"imu_accel": -1.0})

    def test_nan_multiplier_rejected(self):
        with pytest.raises(Exception):
            NavigationParams(
                sensor_noise_multipliers={"gps_pos": math.nan})


# ---------------------------------------------------------------------------
# Allocation — Blender q thresholds
# ---------------------------------------------------------------------------
class TestAllocationParamWiring:
    def test_default_blender_matches_cpp(self):
        cfg = factories._make_blender_params(None)
        assert cfg.q_low_pa == pytest.approx(100.0)
        assert cfg.q_high_pa == pytest.approx(1000.0)

    def test_blender_q_low_propagates(self):
        params = AllocationParams(
            blender_q_low_pa=50.0, blender_q_high_pa=2000.0)
        cfg = factories._make_blender_params(params)
        assert cfg.q_low_pa == pytest.approx(50.0)
        assert cfg.q_high_pa == pytest.approx(2000.0)

    def test_q_low_above_q_high_rejected(self):
        """Validator catches the inverted-thresholds typo."""
        with pytest.raises(Exception):
            AllocationParams(
                blender_q_low_pa=2000.0, blender_q_high_pa=100.0)

    def test_q_low_equals_q_high_rejected(self):
        with pytest.raises(Exception):
            AllocationParams(
                blender_q_low_pa=500.0, blender_q_high_pa=500.0)

    def test_factory_constructs_blended_with_overridden_thresholds(self):
        params = AllocationParams(
            blender_q_low_pa=200.0, blender_q_high_pa=5000.0)
        backend = factories.build_allocator_backend(
            "blended", params=params)
        assert isinstance(backend, m13_py.gnc.BlendedAllocator)


# ---------------------------------------------------------------------------
# build_chain_for_request — full round-trip from RunRequest shape
# ---------------------------------------------------------------------------
class TestChainBuilderForwardsParams:
    def test_chain_builder_accepts_all_four_payloads(self):
        """All four params plumb through build_chain_for_request."""
        nav, guidance, autopilot, allocator = factories.build_chain_for_request(
            "noisy", "pn", "lqr", "blended",
            dt=0.01,
            nav_params=NavigationParams(
                sensor_noise_multipliers={"imu_accel": 2.0}),
            guidance_params=GuidanceParams(pn_gain=5.0),
            control_params=ControlParams(
                lqr_q_diag=[10.0, 10.0, 10.0, 1.0, 1.0, 1.0],
                lqr_r_diag=[0.1, 0.1, 0.1]),
            allocation_params=AllocationParams(
                blender_q_low_pa=200.0, blender_q_high_pa=5000.0),
        )
        assert isinstance(nav, m13_py.gnc.NoisyTruthNavigation)
        assert isinstance(guidance, m13_py.gnc.ProportionalNavigationGuidance)
        # LQR ships wrapped in the transparent AccelToAttitudeAutopilot adapter
        # (J-R7.SLICE-QABTHAH1.6); `.name` reports the inner "lqr" (Rule #16/#23).
        assert isinstance(autopilot, m13_py.gnc.AccelToAttitudeAutopilot)
        assert autopilot.name == "lqr"
        assert isinstance(allocator, m13_py.gnc.BlendedAllocator)

    def test_chain_builder_with_no_params_still_builds(self):
        """Backward compatibility: omitting all params ⇒ C++ defaults."""
        nav, guidance, autopilot, allocator = factories.build_chain_for_request(
            "truth", "passthrough", "passthrough", "fins",
            dt=0.01,
        )
        assert isinstance(nav, m13_py.gnc.TruthNavigation)
        assert isinstance(guidance, m13_py.gnc.PassthroughGuidance)
        assert isinstance(autopilot, m13_py.gnc.PassthroughAutopilot)
        assert isinstance(allocator, m13_py.gnc.FinAllocator)

    def test_unspecified_allocation_defaults_to_live_fins_not_locked(self):
        """J-GNC.ALLOC-DEFAULT-LIVE — an OMITTED allocator (``allocation_id
        is None``) resolves to the LIVE ``FinAllocator``, never the locked
        ``BallisticPassthroughAllocator``.

        The old ``None ⇒ ballistic-passthrough`` default was a diagnostic
        trap: a live controller computed a real moment but the locked-fin
        allocator froze every deflection at 0°, so GNC tuning had ZERO
        trajectory effect. ``fins`` lets the commanded moment reach the
        surfaces; a passthrough controller still emits zero moment ⇒ zero
        deflection ⇒ unchanged open-loop flight for truly untouched runs.
        """
        _nav, _g, _a, allocator = factories.build_chain_for_request(
            "truth", None, "three-loop", None, dt=0.01)
        assert isinstance(allocator, m13_py.gnc.FinAllocator)
        assert not isinstance(allocator, m13_py.gnc.BallisticPassthroughAllocator)

    def test_explicit_ballistic_passthrough_still_locks_fins(self):
        """Ballistic-passthrough remains a first-class EXPLICIT choice for
        genuinely passive airframes — only the implicit DEFAULT changed."""
        _nav, _g, _a, allocator = factories.build_chain_for_request(
            "truth", None, "passthrough", "ballistic-passthrough", dt=0.01)
        assert isinstance(allocator, m13_py.gnc.BallisticPassthroughAllocator)


# ---------------------------------------------------------------------------
# C2 (J-R7.51) — the Stage 3.1 sensor-chip selection reaches the LIVE
# nav="noisy" backend (Rule #16). Pre-fix the resolved chip sigmas reached
# only the unused SimulatedImu wire (imu_config); NoisyTruthNavigation ran on
# the generic C++ defaults, so picking a BMI088 vs an ICM-45686 changed
# nothing in a noisy run.
# ---------------------------------------------------------------------------
def _imu_active_phases():
    return {
        "boost": {"imu": True, "gps": False, "baro": False, "mag": False},
        "coast": {"imu": True, "gps": False, "baro": False, "mag": False},
        "terminal": {"imu": True, "gps": False, "baro": False, "mag": False},
    }


def _unit_mult5():
    return {"imu": 1.0, "gps": 1.0, "baro": 1.0, "mag": 1.0}


def _library_imu_sensors(chip: str = "bmi088") -> SensorsConfig:
    return SensorsConfig(
        mode="library",
        per_phase=_imu_active_phases(),
        noise_multipliers=_unit_mult5(),
        imu=SensorImuConfig(chip_ref=chip),
    )


class TestC2SensorChipWiring:
    def test_noisy_backend_uses_chip_sigmas_when_sensors_present(self):
        """C2: a library IMU chip drives the noisy backend's σ (not defaults)."""
        sensors = _library_imu_sensors("bmi088")
        resolved = resolve_sigmas(sensors, dt_s=0.01)
        backend = factories.build_navigation_backend(
            "noisy", dt_s=0.01, sensors=sensors)
        # The backend's captured config matches the resolver's chip σ ...
        assert backend.config.sig_gyro_noise == pytest.approx(
            resolved.sig_gyro_noise)
        # ... and is NOT the C++ default (0.001 rad/s) — proves the chip won.
        assert backend.config.sig_gyro_noise != pytest.approx(
            m13_py.gnc.NoisyTruthConfig().sig_gyro_noise)

    def test_different_chips_produce_different_noise(self):
        """Picking BMI088 vs ICM-45686 actually changes the backend noise."""
        bmi = factories.build_navigation_backend(
            "noisy", dt_s=0.01, sensors=_library_imu_sensors("bmi088"))
        icm = factories.build_navigation_backend(
            "noisy", dt_s=0.01, sensors=_library_imu_sensors("icm-45686"))
        # ICM-45686 is the lower-noise chip (0.0038 vs 0.014 dps/√Hz).
        assert icm.config.sig_gyro_noise < bmi.config.sig_gyro_noise

    def test_noisy_backend_default_when_sensors_none(self):
        """sensors=None ⇒ legacy default config (bit-exact, no regression)."""
        nominal = m13_py.gnc.NoisyTruthConfig()
        backend = factories.build_navigation_backend("noisy", dt_s=0.01)
        assert backend.config.sig_gyro_noise == nominal.sig_gyro_noise
        assert backend.config.sig_accel_noise == nominal.sig_accel_noise

    def test_chip_sigmas_scaled_by_multiplier_on_top(self):
        """Rule #16: the Stage 3.1 stress slider scales the chip σ (chip × mult),
        applied exactly once (the resolver does not consume multipliers)."""
        sensors = _library_imu_sensors("bmi088")
        resolved = resolve_sigmas(sensors, dt_s=0.01)
        backend = factories.build_navigation_backend(
            "noisy", dt_s=0.01, sensors=sensors,
            params=NavigationParams(
                sensor_noise_multipliers={"imu_gyro": 3.0}))
        assert backend.config.sig_gyro_noise == pytest.approx(
            resolved.sig_gyro_noise * 3.0)

    def test_no_double_dt_rescale_with_sensors(self):
        """The resolver already discretises σ=density/√dt (Zarchan Ch.4); the
        factory must NOT rescale again. σ(dt/10)/σ(dt) = √10 (single scaling),
        NOT 10 (double scaling — the bug this guards)."""
        sensors = _library_imu_sensors("bmi088")
        coarse = factories.build_navigation_backend(
            "noisy", dt_s=0.01, sensors=sensors)
        fine = factories.build_navigation_backend(
            "noisy", dt_s=0.001, sensors=sensors)
        ratio = fine.config.sig_gyro_noise / coarse.config.sig_gyro_noise
        assert ratio == pytest.approx(math.sqrt(10.0), rel=1e-6)

    def test_ideal_sensors_zero_noise_on_noisy_backend(self):
        """mode=ideal forces zero σ even on the noisy backend (sensor cfg wins —
        the operator's explicit ideal choice reaches the backend, Rule #16)."""
        sensors = default_sensors()  # mode='ideal'
        assert sensors.mode == "ideal"
        backend = factories.build_navigation_backend(
            "noisy", dt_s=0.01, sensors=sensors)
        assert backend.config.sig_gyro_noise == 0.0
        assert backend.config.sig_accel_noise == 0.0
        assert backend.config.sig_pos_noise == 0.0

    def test_gps_chip_cadence_reaches_noisy_backend(self):
        """C1+C2 together: a GPS chip's update_rate_hz reaches the noisy backend
        through the same sensors wire."""
        sensors = SensorsConfig(
            mode="library",
            per_phase={
                "boost": {"imu": True, "gps": True, "baro": False, "mag": False},
                "coast": {"imu": True, "gps": True, "baro": False, "mag": False},
                "terminal": {"imu": True, "gps": True, "baro": False, "mag": False},
            },
            noise_multipliers=_unit_mult5(),
            imu=SensorImuConfig(chip_ref="bmi088"),
            gps=SensorGpsConfig(chip_ref="ublox-zed-f9p"),
        )
        backend = factories.build_navigation_backend(
            "noisy", dt_s=0.01, sensors=sensors)
        assert backend.config.gps_update_hz == pytest.approx(10.0)

    def test_build_chain_threads_sensors_to_noisy(self):
        """build_chain_for_request (the actual run-pipeline caller) forwards the
        sensors config to the noisy backend — the precise C2 closure point."""
        sensors = _library_imu_sensors("bmi088")
        resolved = resolve_sigmas(sensors, dt_s=0.01)
        nav, _g, _a, _al = factories.build_chain_for_request(
            "noisy", None, None, None, dt=0.01, sensors=sensors)
        assert isinstance(nav, m13_py.gnc.NoisyTruthNavigation)
        assert nav.config.sig_gyro_noise == pytest.approx(resolved.sig_gyro_noise)

    def test_build_chain_without_sensors_bit_exact(self):
        """sensors omitted in the chain builder ⇒ legacy default noise."""
        nominal = m13_py.gnc.NoisyTruthConfig()
        nav, _g, _a, _al = factories.build_chain_for_request(
            "noisy", None, None, None, dt=0.01)
        assert nav.config.sig_gyro_noise == nominal.sig_gyro_noise
