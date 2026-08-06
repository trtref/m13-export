from types import SimpleNamespace

from m13_py.server.schemas import GncNavTraceOut


def test_navigation_diagnostics_wire_preserves_non_default_values() -> None:
    sample = SimpleNamespace(
        nav_pos_ned=(1.0, 2.0, 3.0), nav_vel_ned=(4.0, 5.0, 6.0),
        nav_quat=(1.0, 0.0, 0.0, 0.0), nav_omega_body=(0.1, 0.2, 0.3),
        nav_accel_body=(7.0, 8.0, 9.0), nav_has_accel_body=True,
        nav_mass=10.0, nav_thrust=11.0, nav_alt=12.0,
        nav_actuator_positions=(), nav_has_actuator_positions=False,
        nav_los_rate_meas_ned=(), nav_has_los_rate_meas=False,
        nav_seeker_gated=False, nav_target_accel_est_ned=(),
        nav_has_target_accel_est=False, nav_has_covariance=True,
        nav_covariance_rows=15, nav_covariance_cols=15,
        nav_covariance_trace=42.0, nav_has_filter_diagnostics=True,
        nav_health=2, nav_failure_reason=0, nav_state_valid=True,
        nav_reset_count=3, nav_innovation_norm=1.25,
        nav_innovation_chi2=2.5, nav_rejections_total=7,
        nav_has_position_covariance=True,
        nav_position_covariance_ned_m2=(9.0, 1.0, 0.5, 4.0, 0.25, 2.0),
        nav_gps_supported=True, nav_gps_attempts=12, nav_gps_accepted=10,
        nav_gps_rejected=2, nav_gps_last_attempt_time_s=5.5,
        nav_gps_last_accepted_time_s=5.0, nav_gps_last_status=2,
        nav_imu_supported=True, nav_imu_samples=101, nav_imu_propagated=100,
        nav_imu_invalid=1, nav_imu_last_sample_time_s=5.6,
        nav_imu_last_propagated_time_s=5.6, nav_imu_last_status=3,
        nav_baro_supported=True, nav_baro_attempts=8, nav_baro_accepted=8,
        nav_baro_rejected=0, nav_baro_last_attempt_time_s=5.4,
        nav_baro_last_accepted_time_s=5.4, nav_baro_last_status=1,
        nav_mag_supported=False, nav_mag_attempts=0, nav_mag_accepted=0,
        nav_mag_rejected=0, nav_mag_last_attempt_time_s=-1.0,
        nav_mag_last_accepted_time_s=-1.0, nav_mag_last_status=5,
        nav_q_dynamic_pa_used=1234.0,
        nav_previous_q_dynamic_pa=1200.0,
        nav_has_previous_q_dynamic_pa=True,
        nav_air_data_source=4,
    )

    out = GncNavTraceOut.from_sample(sample)
    assert out.position_covariance_ned_m2 == [9.0, 1.0, 0.5, 4.0, 0.25, 2.0]
    assert (out.gps.attempts, out.gps.accepted, out.gps.rejected) == (12, 10, 2)
    assert out.imu.last_status == 3
    assert out.mag.supported is False
    assert out.mag.last_status == 5
    assert out.q_dynamic_pa_used == 1234.0
    assert out.previous_q_dynamic_pa == 1200.0
    assert out.has_previous_q_dynamic_pa is True
