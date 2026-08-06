// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-HW-MICOAIR-SENSOR-BUS-001 SR-DEP-001

#include <gtest/gtest.h>

#include <cstddef>
#include <cstdint>
#include <vector>

#include "boards/micoair-h743/shared_spi_bus.hpp"

namespace mic = jihad::boards::micoair_h743;

namespace {

class RecordingSpi final : public jihad::hal::ISpi {
public:
  jihad::hal::HalStatus open(const char *, jihad::hal::SpiMode mode,
                             std::uint32_t hz,
                             std::uint8_t bits_per_word) override {
    modes.push_back(mode);
    rates.push_back(hz);
    widths.push_back(bits_per_word);
    open_ = true;
    return jihad::hal::HalStatus::OK;
  }
  jihad::hal::HalStatus close() override {
    open_ = false;
    return jihad::hal::HalStatus::OK;
  }
  jihad::hal::HalStatus transfer(const std::uint8_t *, std::uint8_t *,
                                 std::size_t) override {
    ++transfers;
    return jihad::hal::HalStatus::OK;
  }
  jihad::hal::HalStatus assert_cs() override {
    return jihad::hal::HalStatus::NOT_SUPPORTED;
  }
  jihad::hal::HalStatus release_cs() override {
    return jihad::hal::HalStatus::NOT_SUPPORTED;
  }
  bool is_open() const override { return open_; }
  const char *name() const override { return "recording-spi"; }

  std::vector<jihad::hal::SpiMode> modes;
  std::vector<std::uint32_t> rates;
  std::vector<std::uint8_t> widths;
  std::uint32_t transfers{0U};

private:
  bool open_{false};
};

struct ChipSelectRecorder final {
  std::vector<bool> levels;
  bool fail_assert{false};

  static jihad::hal::HalStatus set(bool asserted, void *user) noexcept {
    auto &self = *static_cast<ChipSelectRecorder *>(user);
    self.levels.push_back(asserted);
    return asserted && self.fail_assert ? jihad::hal::HalStatus::BUS_ERROR
                                        : jihad::hal::HalStatus::OK;
  }
};

} // namespace

TEST(MicoAirSharedSpiBus, ReappliesModeBeforeEachChipSelect) {
  RecordingSpi transport;
  mic::SharedSpiBus bus{&transport};
  ChipSelectRecorder bmi270_cs;
  ChipSelectRecorder bmi088_cs;
  mic::SharedSpiEndpoint bmi270{&bus, "bmi270", &ChipSelectRecorder::set,
                                &bmi270_cs};
  mic::SharedSpiEndpoint bmi088{&bus, "bmi088", &ChipSelectRecorder::set,
                                &bmi088_cs};

  ASSERT_EQ(bmi270.open("BMI270", jihad::hal::SpiMode::MODE_0, 10'000'000U, 8U),
            jihad::hal::HalStatus::OK);
  ASSERT_EQ(bmi088.open("BMI088", jihad::hal::SpiMode::MODE_3, 8'000'000U, 8U),
            jihad::hal::HalStatus::OK);

  std::uint8_t byte = 0U;
  ASSERT_EQ(bmi270.assert_cs(), jihad::hal::HalStatus::OK);
  EXPECT_EQ(bmi270.transfer(&byte, &byte, 1U), jihad::hal::HalStatus::OK);
  ASSERT_EQ(bmi270.release_cs(), jihad::hal::HalStatus::OK);
  ASSERT_EQ(bmi088.assert_cs(), jihad::hal::HalStatus::OK);
  EXPECT_EQ(bmi088.transfer(&byte, &byte, 1U), jihad::hal::HalStatus::OK);
  ASSERT_EQ(bmi088.release_cs(), jihad::hal::HalStatus::OK);

  ASSERT_EQ(transport.modes.size(), 2U);
  EXPECT_EQ(transport.modes[0], jihad::hal::SpiMode::MODE_0);
  EXPECT_EQ(transport.modes[1], jihad::hal::SpiMode::MODE_3);
  EXPECT_EQ(transport.rates,
            (std::vector<std::uint32_t>{10'000'000U, 8'000'000U}));
  EXPECT_EQ(bmi270_cs.levels, (std::vector<bool>{true, false}));
  EXPECT_EQ(bmi088_cs.levels, (std::vector<bool>{true, false}));
  EXPECT_EQ(transport.transfers, 2U);
}

TEST(MicoAirSharedSpiBus, RejectsCrossEndpointTransferAndBoundsContention) {
  RecordingSpi transport;
  mic::SharedSpiBus bus{&transport};
  ChipSelectRecorder first_cs;
  ChipSelectRecorder second_cs;
  mic::SharedSpiEndpoint first{&bus, "first", &ChipSelectRecorder::set,
                               &first_cs};
  mic::SharedSpiEndpoint second{&bus, "second", &ChipSelectRecorder::set,
                                &second_cs};
  ASSERT_EQ(first.open("first", jihad::hal::SpiMode::MODE_0, 1'000'000U, 8U),
            jihad::hal::HalStatus::OK);
  ASSERT_EQ(second.open("second", jihad::hal::SpiMode::MODE_3, 1'000'000U, 8U),
            jihad::hal::HalStatus::OK);

  ASSERT_EQ(first.assert_cs(), jihad::hal::HalStatus::OK);
  std::uint8_t byte = 0U;
  EXPECT_EQ(second.transfer(&byte, &byte, 1U),
            jihad::hal::HalStatus::BUS_ERROR);
  EXPECT_EQ(second.assert_cs(), jihad::hal::HalStatus::TIMEOUT);
  EXPECT_EQ(first.release_cs(), jihad::hal::HalStatus::OK);
}

TEST(MicoAirSharedSpiBus, FailedChipSelectReleasesOwnership) {
  RecordingSpi transport;
  mic::SharedSpiBus bus{&transport};
  ChipSelectRecorder bad_cs;
  bad_cs.fail_assert = true;
  ChipSelectRecorder good_cs;
  mic::SharedSpiEndpoint bad{&bus, "bad", &ChipSelectRecorder::set, &bad_cs};
  mic::SharedSpiEndpoint good{&bus, "good", &ChipSelectRecorder::set, &good_cs};
  ASSERT_EQ(bad.open("bad", jihad::hal::SpiMode::MODE_0, 1'000'000U, 8U),
            jihad::hal::HalStatus::OK);
  ASSERT_EQ(good.open("good", jihad::hal::SpiMode::MODE_0, 1'000'000U, 8U),
            jihad::hal::HalStatus::OK);

  EXPECT_EQ(bad.assert_cs(), jihad::hal::HalStatus::BUS_ERROR);
  EXPECT_EQ(bad_cs.levels, (std::vector<bool>{true, false}));
  EXPECT_EQ(good.assert_cs(), jihad::hal::HalStatus::OK);
  EXPECT_EQ(good.release_cs(), jihad::hal::HalStatus::OK);
}
