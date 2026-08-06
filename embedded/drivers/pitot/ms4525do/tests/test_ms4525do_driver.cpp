// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/drivers/pitot/ms4525do/tests/test_ms4525do_driver.cpp
// @req SR-HAL-001  (pending dedicated SR-DRV-AIRSPEED-001)
//
// ─────────────────────────────────────────────────────────────────────
// Host-side tests for the MS4525DO pitot driver (J-R2.3.8).
//
// `MockI2c` here supports the new `write_raw` + `read_raw` raw-I²C
// methods (MS4525DO has no register interface). Each test installs a
// scripted sequence of raw-read responses, then asserts the driver's
// externally-observable behaviour.
// ─────────────────────────────────────────────────────────────────────

#include <gtest/gtest.h>

#include "drivers/pitot/ms4525do/ms4525do_driver.hpp"
#include "hal/hal_types.hpp"
#include "hal/i_i2c.hpp"

#include <array>
#include <cstdint>
#include <cstring>
#include <vector>

using jihad::hal::HalStatus;
using jihad::drivers::ms4525do::Ms4525doDriver;
using jihad::drivers::ms4525do::Ms4525doConfig;
using jihad::drivers::ms4525do::Ms4525Status;
using jihad::drivers::ms4525do::FullScalePsi;
using jihad::drivers::ms4525do::kI2cAddressDefault;
using jihad::drivers::ms4525do::kCmdReadMr;
using jihad::drivers::ms4525do::kBridgeFullRange;
using jihad::drivers::ms4525do::kBridgeZeroFraction;
using jihad::drivers::ms4525do::kBridgeSpanFraction;

namespace {

// ─────────────────────────────────────────────────────────────────────
// MockI2c — scripted raw-read responses.
// ─────────────────────────────────────────────────────────────────────
class MockI2c : public jihad::hal::II2c {
public:
    HalStatus open(const char*, uint32_t) override { open_ = true; return HalStatus::OK; }
    HalStatus close() override { open_ = false; return HalStatus::OK; }
    HalStatus set_slave(uint8_t addr) override { last_slave_ = addr; return HalStatus::OK; }
    bool      is_open() const override { return open_; }
    const char* name() const override { return "MockI2c"; }

    // We never use register-style I/O for MS4525DO, but the HAL interface
    // requires them — return NOT_SUPPORTED.
    HalStatus read_register(uint8_t, uint8_t*, std::size_t) override {
        return HalStatus::NOT_SUPPORTED;
    }
    HalStatus write_register(uint8_t, const uint8_t*, std::size_t) override {
        return HalStatus::NOT_SUPPORTED;
    }

    HalStatus write_raw(const uint8_t* tx, std::size_t len) override {
        ++writes_;
        if (force_bus_error_on_write_) return HalStatus::BUS_ERROR;
        if (tx == nullptr || len == 0) return HalStatus::INVALID_PARAM;
        last_write_.assign(tx, tx + len);
        return HalStatus::OK;
    }

    HalStatus read_raw(uint8_t* rx, std::size_t len) override {
        ++reads_;
        if (force_bus_error_on_read_) return HalStatus::BUS_ERROR;
        if (rx == nullptr || len == 0) return HalStatus::INVALID_PARAM;
        if (raw_frames_.empty()) {
            // No scripted frame → produce zeros (caller will see status=0=Normal).
            std::memset(rx, 0, len);
            return HalStatus::OK;
        }
        const auto& frame = raw_frames_.front();
        const std::size_t n = std::min(len, frame.size());
        std::memcpy(rx, frame.data(), n);
        if (n < len) std::memset(rx + n, 0, len - n);
        raw_frames_.erase(raw_frames_.begin());
        return HalStatus::OK;
    }

    // Test-side helpers.
    void enqueue_raw_frame(std::vector<uint8_t> frame) { raw_frames_.push_back(std::move(frame)); }
    void force_bus_error_on_read(bool v)  { force_bus_error_on_read_  = v; }
    void force_bus_error_on_write(bool v) { force_bus_error_on_write_ = v; }
    uint8_t last_slave() const { return last_slave_; }
    const std::vector<uint8_t>& last_write() const { return last_write_; }
    uint32_t writes() const { return writes_; }
    uint32_t reads()  const { return reads_; }

private:
    bool                              open_ {false};
    uint8_t                           last_slave_ {0};
    std::vector<std::vector<uint8_t>> raw_frames_;
    std::vector<uint8_t>              last_write_;
    bool                              force_bus_error_on_read_  {false};
    bool                              force_bus_error_on_write_ {false};
    uint32_t                          reads_  {0};
    uint32_t                          writes_ {0};
};

// Pack a DF4 frame: status (2 bits) + 14-bit bridge + 11-bit temp.
std::array<uint8_t, 4> make_df4(Ms4525Status status, int16_t bridge_14, int16_t temp_11) {
    std::array<uint8_t, 4> f{};
    f[0] = static_cast<uint8_t>((static_cast<uint8_t>(status) & 0b11) << 6)
         | static_cast<uint8_t>((static_cast<uint16_t>(bridge_14) >> 8) & 0b00111111);
    f[1] = static_cast<uint8_t>(static_cast<uint16_t>(bridge_14) & 0xFF);
    // Temp: T[10:3] in byte[2], T[2:0] in upper 3 bits of byte[3].
    const uint16_t t = static_cast<uint16_t>(temp_11) & 0x07FF;
    f[2] = static_cast<uint8_t>((t >> 3) & 0xFF);
    f[3] = static_cast<uint8_t>((t & 0x07) << 5);
    return f;
}

// Install a successful probe: 2 DF3 frames (Normal then Stale).
void install_probe_ok(MockI2c& bus) {
    // DF3 = first 3 bytes of a DF4; the driver only inspects byte[0]
    // (status bits) during probe.
    bus.enqueue_raw_frame({0x00 /*Normal*/, 0x00, 0x00});
    bus.enqueue_raw_frame({0x80 /*Stale */, 0x00, 0x00});   // bit7..6 = 0b10
}

void install_sample_ok(MockI2c& bus, int16_t bridge, int16_t temp) {
    auto f1 = make_df4(Ms4525Status::Normal_Operation, bridge, temp);
    auto f2 = make_df4(Ms4525Status::Stale_Data,       bridge, temp);
    bus.enqueue_raw_frame({f1[0], f1[1], f1[2], f1[3]});
    bus.enqueue_raw_frame({f2[0], f2[1], f2[2], f2[3]});
}

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Pure conversion (no I/O)
// ─────────────────────────────────────────────────────────────────────
TEST(Ms4525do, BridgeToPaZeroBridgeYieldsZeroDifferentialAtMidScale) {
    // Zero output corresponds to bridge_raw = 0.1*16383 + 0.4*16383 = 0.5*FS
    // (i.e., P=Pmin + 0.5*(Pmax-Pmin) = 0 PSI for the ±1 PSI variant).
    const int16_t mid_bridge = static_cast<int16_t>(0.5 * kBridgeFullRange);
    const double pa = Ms4525doDriver::bridge_to_pa(mid_bridge, FullScalePsi::PSI_1, false);
    EXPECT_NEAR(pa, 0.0, 10.0);   // ±10 Pa rounding
}

TEST(Ms4525do, BridgeToPaFullScaleMatchesDatasheet) {
    // At bridge_raw = 0.9*FS (= +Pmax = +1 PSI), pressure should be -1 PSI
    // due to PX4's negation. -1 PSI = -6894.757 Pa.
    const int16_t hi_bridge = static_cast<int16_t>(0.9 * kBridgeFullRange);
    const double pa = Ms4525doDriver::bridge_to_pa(hi_bridge, FullScalePsi::PSI_1, false);
    EXPECT_NEAR(pa, -6894.757, 5.0);
}

TEST(Ms4525do, BridgeToPaReverseFlipsSign) {
    const int16_t hi_bridge = static_cast<int16_t>(0.9 * kBridgeFullRange);
    const double pa_fwd = Ms4525doDriver::bridge_to_pa(hi_bridge, FullScalePsi::PSI_1, false);
    const double pa_rev = Ms4525doDriver::bridge_to_pa(hi_bridge, FullScalePsi::PSI_1, true);
    EXPECT_DOUBLE_EQ(pa_rev, -pa_fwd);
}

TEST(Ms4525do, TempRawToCMatchesDatasheet) {
    // Datasheet: T_C = (200 * T / 2047) - 50.
    //   T=0    → -50.0      °C
    //   T=1024 → +50.04885… °C  (200 * 1024 / 2047 - 50)
    //   T=2047 → +150.0     °C
    EXPECT_NEAR(Ms4525doDriver::temp_raw_to_c(0),    -50.0,    1e-6);
    EXPECT_NEAR(Ms4525doDriver::temp_raw_to_c(1024), 50.04885, 1e-4);
    EXPECT_NEAR(Ms4525doDriver::temp_raw_to_c(2047), 150.0,    1e-6);
}

// ─────────────────────────────────────────────────────────────────────
// Construction + naming
// ─────────────────────────────────────────────────────────────────────
TEST(Ms4525do, DefaultConfigYields100HzAndCorrectName) {
    MockI2c bus;
    Ms4525doConfig cfg{}; cfg.i2c = &bus;
    Ms4525doDriver drv(cfg);
    EXPECT_DOUBLE_EQ(drv.nominal_rate_hz(), 100.0);
    EXPECT_STREQ(drv.name(), "MS4525DO");
    EXPECT_FALSE(drv.is_initialised());
}

TEST(Ms4525do, NullI2cMakesInitFail) {
    Ms4525doConfig cfg{}; cfg.i2c = nullptr;
    Ms4525doDriver drv(cfg);
    EXPECT_EQ(drv.init(), HalStatus::INVALID_PARAM);
    EXPECT_FALSE(drv.is_initialised());
}

// ─────────────────────────────────────────────────────────────────────
// Probe path
// ─────────────────────────────────────────────────────────────────────
TEST(Ms4525do, ProbeAcceptsNormalThenStale) {
    MockI2c bus;
    install_probe_ok(bus);
    Ms4525doConfig cfg{}; cfg.i2c = &bus;
    Ms4525doDriver drv(cfg);
    EXPECT_EQ(drv.probe(), HalStatus::OK);
}

TEST(Ms4525do, ProbeFailsAfter10AttemptsOnBadStatus) {
    MockI2c bus;
    // Always-fault frames force probe to exhaust all 10 attempts.
    for (int i = 0; i < 20; ++i) {
        bus.enqueue_raw_frame({0xC0 /*Fault*/, 0, 0});   // status bits 0b11
    }
    Ms4525doConfig cfg{}; cfg.i2c = &bus;
    Ms4525doDriver drv(cfg);
    EXPECT_EQ(drv.probe(), HalStatus::DEVICE_ABSENT);
    EXPECT_EQ(drv.counters().probe_attempts, 10u);
}

TEST(Ms4525do, ProbePropagatesBusError) {
    MockI2c bus;
    bus.force_bus_error_on_read(true);
    Ms4525doConfig cfg{}; cfg.i2c = &bus;
    Ms4525doDriver drv(cfg);
    // After 10 attempts of read failure, probe returns DEVICE_ABSENT
    // (the inner BUS_ERROR is recorded in comms_errors but probe walks the
    // full retry budget — matches PX4 semantics).
    EXPECT_EQ(drv.probe(), HalStatus::DEVICE_ABSENT);
}

// ─────────────────────────────────────────────────────────────────────
// Sample read path
// ─────────────────────────────────────────────────────────────────────
TEST(Ms4525do, ReadIssuesReadMrCommandFirst) {
    MockI2c bus;
    install_probe_ok(bus);
    install_sample_ok(bus, /*bridge*/ static_cast<int16_t>(0.5 * kBridgeFullRange), /*temp*/ 1024);
    Ms4525doConfig cfg{}; cfg.i2c = &bus;
    Ms4525doDriver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);

    auto s = drv.read();
    EXPECT_EQ(s.status, HalStatus::OK);
    EXPECT_EQ(bus.last_slave(), kI2cAddressDefault);
    // The very last *write* the driver issued must be the Read_MR command.
    ASSERT_EQ(bus.last_write().size(), 1u);
    EXPECT_EQ(bus.last_write()[0], kCmdReadMr);
}

TEST(Ms4525do, ReadProducesExpectedPressureAndTemperature) {
    MockI2c bus;
    install_probe_ok(bus);
    const int16_t mid_bridge = static_cast<int16_t>(0.5 * kBridgeFullRange);  // → 0 Pa
    const int16_t temp_1024  = 1024;                                          // → ~50 °C
    install_sample_ok(bus, mid_bridge, temp_1024);
    Ms4525doConfig cfg{}; cfg.i2c = &bus;
    Ms4525doDriver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);

    auto s = drv.read();
    EXPECT_EQ(s.status, HalStatus::OK);
    EXPECT_NEAR(s.diff_pressure_pa, 0.0,      10.0);
    EXPECT_NEAR(s.temperature_c,    50.04885, 0.05);
}

TEST(Ms4525do, ReadFaultDetectedSetsBusError) {
    MockI2c bus;
    install_probe_ok(bus);
    // Both DF4 frames carry Fault_Detected status.
    auto f1 = make_df4(Ms4525Status::Fault_Detected, 0, 0);
    auto f2 = make_df4(Ms4525Status::Fault_Detected, 0, 0);
    bus.enqueue_raw_frame({f1[0], f1[1], f1[2], f1[3]});
    bus.enqueue_raw_frame({f2[0], f2[1], f2[2], f2[3]});
    Ms4525doConfig cfg{}; cfg.i2c = &bus;
    Ms4525doDriver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);

    auto s = drv.read();
    EXPECT_EQ(s.status, HalStatus::BUS_ERROR);
    EXPECT_GE(drv.counters().fault_detected, 1u);
}

TEST(Ms4525do, ReadMismatchedDoubleReadIsRejected) {
    MockI2c bus;
    install_probe_ok(bus);
    // First DF4: Normal, bridge=0x1234, temp=100
    auto f1 = make_df4(Ms4525Status::Normal_Operation, 0x1234, 100);
    // Second DF4: Stale, bridge=0x5678 (≠ f1 → staleness check fails)
    auto f2 = make_df4(Ms4525Status::Stale_Data, 0x5678, 100);
    bus.enqueue_raw_frame({f1[0], f1[1], f1[2], f1[3]});
    bus.enqueue_raw_frame({f2[0], f2[1], f2[2], f2[3]});
    Ms4525doConfig cfg{}; cfg.i2c = &bus;
    Ms4525doDriver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);

    auto s = drv.read();
    EXPECT_EQ(s.status, HalStatus::CRC_ERROR);   // staleness/data integrity
    EXPECT_GE(drv.counters().stale_mismatch, 1u);
}

TEST(Ms4525do, ReverseFlagFlipsSign) {
    const int16_t hi_bridge = static_cast<int16_t>(0.9 * kBridgeFullRange);

    // Forward orientation.
    MockI2c bus_fwd;
    install_probe_ok(bus_fwd);
    install_sample_ok(bus_fwd, hi_bridge, 1024);
    Ms4525doConfig cfg_fwd{}; cfg_fwd.i2c = &bus_fwd; cfg_fwd.reverse_pressure = false;
    Ms4525doDriver drv_fwd(cfg_fwd);
    ASSERT_EQ(drv_fwd.init(), HalStatus::OK);
    auto s_fwd = drv_fwd.read();

    // Reversed orientation.
    MockI2c bus_rev;
    install_probe_ok(bus_rev);
    install_sample_ok(bus_rev, hi_bridge, 1024);
    Ms4525doConfig cfg_rev{}; cfg_rev.i2c = &bus_rev; cfg_rev.reverse_pressure = true;
    Ms4525doDriver drv_rev(cfg_rev);
    ASSERT_EQ(drv_rev.init(), HalStatus::OK);
    auto s_rev = drv_rev.read();

    EXPECT_DOUBLE_EQ(s_rev.diff_pressure_pa, -s_fwd.diff_pressure_pa);
}

TEST(Ms4525do, ReadBeforeInitReturnsNotInitialized) {
    MockI2c bus;
    Ms4525doConfig cfg{}; cfg.i2c = &bus;
    Ms4525doDriver drv(cfg);
    auto s = drv.read();
    EXPECT_EQ(s.status, HalStatus::NOT_INITIALIZED);
}

TEST(Ms4525do, EveryTransactionSetsConfiguredSlaveAddress) {
    MockI2c bus;
    install_probe_ok(bus);
    install_sample_ok(bus, 8192, 1024);
    Ms4525doConfig cfg{}; cfg.i2c = &bus; cfg.slave_addr = 0x29;   // non-default
    Ms4525doDriver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);
    EXPECT_EQ(bus.last_slave(), 0x29);
    (void)drv.read();
    EXPECT_EQ(bus.last_slave(), 0x29);
}
