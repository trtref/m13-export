// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// Shared physical-input fixtures for flight-task scheduler tests.

#pragma once

#include <atomic>
#include <cstdint>

#include "hal/i_gps.hpp"
#include "hal/i_mag.hpp"
#include "jihad/dynamics/flight_phase.hpp"
#include "jihad/gnc/navigation.hpp"

namespace jihad::runtime::test_support {

// A deliberately small estimator double that accepts only the production
// FlightNavInput contract. Counters make any accidental SimSnapshot fallback
// observable in every scheduler backend that uses this fixture.
class FlightInputNavigation final : public gnc::NavigationBackend {
public:
    gnc::NavState update(Scalar,
                         const gnc::SimSnapshot&) override {
        sim_update_calls_.fetch_add(1U, std::memory_order_relaxed);
        return {};
    }

    gnc::NavState update_flight(
        Scalar t,
        const gnc::FlightNavInput& input) override {
        flight_update_calls_.fetch_add(1U, std::memory_order_relaxed);
        last_imu_valid_.store(input.imu_valid, std::memory_order_relaxed);
        last_gyro_z_.store(input.angular_velocity_rad_s(2),
                           std::memory_order_relaxed);
        if (input.gps_valid) {
            saw_gps_valid_.store(true, std::memory_order_relaxed);
        }
        if (input.mag_valid) {
            saw_mag_valid_.store(true, std::memory_order_relaxed);
        }
        has_flight_update_.store(true, std::memory_order_release);

        gnc::NavState state;
        state.t = t;
        state.pos_ned = input.gps_position_ned_m;
        state.vel_ned = input.gps_velocity_ned_m_s;
        state.quat = input.alignment_valid
            ? input.initial_quaternion_body_to_ned
            : gnc::StoredVec4(1.0, 0.0, 0.0, 0.0);
        state.omega_body = input.angular_velocity_rad_s;
        state.accel_body = input.accel_body_m_s2;
        state.has_accel_body = input.imu_valid;
        state.alt = input.baro_valid
            ? input.baro_altitude_above_launch_m
            : -input.gps_position_ned_m(2);
        state.flight_phase = input.flight_phase;
        return state;
    }

    bool supports_flight_input() const noexcept override { return true; }
    void reset() override {}
    const char* name() const noexcept override {
        return "flight-input-test-navigation";
    }

    gnc::NavigationDiagnostics diagnostics_snapshot()
        const noexcept override {
        gnc::NavigationDiagnostics diagnostics;
        if (!has_flight_update_.load(std::memory_order_acquire)) {
            return diagnostics;
        }
        if (last_imu_valid_.load(std::memory_order_relaxed)) {
            diagnostics.health = gnc::NavigationHealth::Healthy;
            diagnostics.state_valid = true;
        } else {
            diagnostics.health = gnc::NavigationHealth::Failed;
            diagnostics.failure_reason =
                gnc::NavigationFailureReason::InvalidImuMeasurement;
            diagnostics.state_valid = false;
        }
        return diagnostics;
    }

    std::uint64_t flight_update_calls() const noexcept {
        return flight_update_calls_.load(std::memory_order_relaxed);
    }
    std::uint64_t sim_update_calls() const noexcept {
        return sim_update_calls_.load(std::memory_order_relaxed);
    }
    bool last_imu_valid() const noexcept {
        return last_imu_valid_.load(std::memory_order_relaxed);
    }
    Scalar last_gyro_z() const noexcept {
        return last_gyro_z_.load(std::memory_order_relaxed);
    }
    bool saw_gps_valid() const noexcept {
        return saw_gps_valid_.load(std::memory_order_relaxed);
    }
    bool saw_mag_valid() const noexcept {
        return saw_mag_valid_.load(std::memory_order_relaxed);
    }

private:
    std::atomic<std::uint64_t> flight_update_calls_{0U};
    std::atomic<std::uint64_t> sim_update_calls_{0U};
    std::atomic<bool> has_flight_update_{false};
    std::atomic<bool> last_imu_valid_{false};
    std::atomic<Scalar> last_gyro_z_{0.0};
    std::atomic<bool> saw_gps_valid_{false};
    std::atomic<bool> saw_mag_valid_{false};
};

// These sensor doubles model fresh physical samples: every conversion has a
// non-zero, strictly increasing source identity. Cached/frozen samples are
// tested separately by the flight-task freshness tests.
class FreshGps final : public hal::IGPS {
public:
    hal::HalStatus init() override { return hal::HalStatus::OK; }

    hal::GpsFix read() override {
        const std::uint64_t identity =
            reads_.fetch_add(1U, std::memory_order_relaxed) + 1U;
        hal::GpsFix fix;
        fix.lat_deg = 0.0;
        fix.lon_deg = 0.0;
        fix.alt_msl_m = 0.0;
        fix.hdop = 1.0;
        fix.vdop = 1.0;
        fix.sats_used = 10U;
        fix.fix_type = hal::GpsFixType::FIX_3D;
        fix.timestamp_us = identity * 100'000U;
        fix.status = hal::HalStatus::OK;
        return fix;
    }

    double nominal_rate_hz() const override { return 10.0; }
    const char* name() const override { return "fresh-test-gps"; }
    std::uint64_t reads() const noexcept {
        return reads_.load(std::memory_order_relaxed);
    }

private:
    std::atomic<std::uint64_t> reads_{0U};
};

class FreshMag final : public hal::IMag {
public:
    hal::HalStatus init() override { return hal::HalStatus::OK; }

    hal::MagSample read() override {
        const std::uint32_t identity =
            reads_.fetch_add(1U, std::memory_order_relaxed) + 1U;
        hal::MagSample sample;
        sample.field_mgauss = {200.0, 0.0, 400.0};
        sample.timestamp_us =
            static_cast<hal::Timestamp>(identity) * 20'000U;
        sample.sample_count = identity;
        sample.status = hal::HalStatus::OK;
        return sample;
    }

    double nominal_rate_hz() const override { return 50.0; }
    const char* name() const override { return "fresh-test-mag"; }
    std::uint32_t reads() const noexcept {
        return reads_.load(std::memory_order_relaxed);
    }

private:
    std::atomic<std::uint32_t> reads_{0U};
};

inline dynamics::FlightPhaseConfig make_flight_phase_config() {
    dynamics::FlightPhaseConfig config;
    config.auto_arm = true;
    return config;
}

}  // namespace jihad::runtime::test_support
