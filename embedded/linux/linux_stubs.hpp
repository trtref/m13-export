/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/linux/linux_stubs.hpp — Placeholder Linux drivers for sensors/actuators
// that have no shipping reference yet.  They report DEVICE_ABSENT until a
// concrete driver is wired up.
// @req SR-HAL-001
// @req SR-HAL-DISP-002 (J-HAL-STM32-WIRE 2026-06-02: extended with IMU/GPS/Servo
//                       stubs so build_hal_from_bsp() resolves every Pixhawk-6X
//                       BSP slot under PlatformId::STM32_H7 — no more silent
//                       nullptr in the IMU/GPS/Servo channels; reads return
//                       DEVICE_ABSENT explicitly. Real chip wiring is board-
//                       specific — see embedded/boards/pixhawk-6x/sensor_buses_init.cpp.)

#pragma once

#include "../hal/i_baro.hpp"
#include "../hal/i_comm.hpp"
#include "../hal/i_gps.hpp"
#include "../hal/i_imu.hpp"
#include "../hal/i_mag.hpp"
#include "../hal/i_motor_esc.hpp"
#include "../hal/i_pitot.hpp"
#include "../hal/i_pyro.hpp"
#include "../hal/i_seeker.hpp"
#include "../hal/i_servo.hpp"

namespace jihad::hal::linux_impl {

// J-HAL-STM32-WIRE — fail-loud stub for an IMU slot that has no real driver
// wired yet.  Returns DEVICE_ABSENT explicitly so downstream nav backends
// reject the sample (Rule #13) instead of consuming garbage from a
// nullptr-cast.  Production wiring lives in the board's sensor_buses_init.cpp.
class LinuxImuStub : public IIMU {
public:
    HalStatus init() override { return HalStatus::DEVICE_ABSENT; }
    ImuSample read() override { ImuSample s; s.status = HalStatus::DEVICE_ABSENT; return s; }
    double      nominal_rate_hz() const override { return 1000.0; }
    const char* name() const override { return "linux-imu-stub"; }
};

class LinuxGpsStub : public IGPS {
public:
    HalStatus init() override { return HalStatus::DEVICE_ABSENT; }
    GpsFix read() override { GpsFix s; s.status = HalStatus::DEVICE_ABSENT; return s; }
    double      nominal_rate_hz() const override { return 5.0; }
    const char* name() const override { return "linux-gps-stub"; }
};

class LinuxServoStub : public IServo {
public:
    HalStatus init() override { return HalStatus::DEVICE_ABSENT; }
    HalStatus write(const ServoCommand&) override { return HalStatus::DEVICE_ABSENT; }
    ServoFeedback read_feedback() override { ServoFeedback f; f.status = HalStatus::DEVICE_ABSENT; return f; }
    double min_angle_rad() const override { return 0.0; }
    double max_angle_rad() const override { return 0.0; }
    unsigned num_channels() const override { return 0; }
    const char* name() const override { return "linux-servo-stub"; }
};

class LinuxBaroStub : public IBaro {
public:
    HalStatus init() override { return HalStatus::DEVICE_ABSENT; }
    BaroSample read() override { BaroSample s; s.status = HalStatus::DEVICE_ABSENT; return s; }
    double      nominal_rate_hz() const override { return 50.0; }
    const char* name() const override { return "linux-baro-stub"; }
};

class LinuxMagStub : public IMag {
public:
    HalStatus init() override { return HalStatus::DEVICE_ABSENT; }
    MagSample read() override { MagSample s; s.status = HalStatus::DEVICE_ABSENT; return s; }
    double      nominal_rate_hz() const override { return 50.0; }
    const char* name() const override { return "linux-mag-stub"; }
};

class LinuxPitotStub : public IPitot {
public:
    HalStatus init() override { return HalStatus::DEVICE_ABSENT; }
    PitotSample read() override { PitotSample s; s.status = HalStatus::DEVICE_ABSENT; return s; }
    double      nominal_rate_hz() const override { return 50.0; }
    const char* name() const override { return "linux-pitot-stub"; }
};

class LinuxSeekerStub : public ISeeker {
public:
    HalStatus init() override { return HalStatus::DEVICE_ABSENT; }
    SeekerFrame read() override { SeekerFrame f; f.status = HalStatus::DEVICE_ABSENT; return f; }
    HalStatus set_gimbal_command(const GimbalCommand&) override { return HalStatus::NOT_SUPPORTED; }
    HalStatus set_mode(SeekerMode) override { return HalStatus::NOT_SUPPORTED; }
    SeekerType  type() const override { return SeekerType::NONE; }
    bool        is_gimballed() const override { return false; }
    double      nominal_rate_hz() const override { return 50.0; }
    const char* name() const override { return "linux-seeker-stub"; }
};

class LinuxMotorEscStub : public IMotorESC {
public:
    HalStatus init() override { return HalStatus::DEVICE_ABSENT; }
    HalStatus set_throttle(const MotorCommand&) override { return HalStatus::DEVICE_ABSENT; }
    MotorFeedback read_feedback() override { MotorFeedback m; m.status = HalStatus::DEVICE_ABSENT; return m; }
    const char* name() const override { return "linux-motor-stub"; }
};

class LinuxPyroStub : public IPyro {
public:
    HalStatus init() override { return HalStatus::DEVICE_ABSENT; }
    unsigned num_channels() const override { return 0; }
    HalStatus arm(uint8_t) override { return HalStatus::NOT_SUPPORTED; }
    HalStatus disarm(uint8_t) override { return HalStatus::NOT_SUPPORTED; }
    HalStatus fire(uint8_t) override { return HalStatus::NOT_SUPPORTED; }
    PyroChannelStatus status(uint8_t) override { PyroChannelStatus s; s.status = HalStatus::DEVICE_ABSENT; return s; }
    const char* name() const override { return "linux-pyro-stub"; }
};

class LinuxAdcStub : public IAdc {
public:
    HalStatus init() override { return HalStatus::DEVICE_ABSENT; }
    HalStatus read_voltage(uint8_t, double*) override { return HalStatus::DEVICE_ABSENT; }
    HalStatus read_raw(uint8_t, uint32_t*) override   { return HalStatus::DEVICE_ABSENT; }
    unsigned num_channels() const override { return 0; }
    double v_ref() const override { return 3.3; }
    unsigned resolution_bits() const override { return 12; }
    const char* name() const override { return "linux-adc-stub"; }
};

}  // namespace jihad::hal::linux_impl
