// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

#include <gtest/gtest.h>

#include <array>
#include <cstring>

#include "drivers/radio/rfd900x/rfd900x_driver.hpp"

namespace {
class SerialStub final : public jihad::hal::ISerial {
public:
    jihad::hal::HalStatus open(const char *port, const jihad::hal::SerialConfig &cfg) override {
        opened_port = port;
        baud = cfg.baud_rate;
        opened = open_result == jihad::hal::HalStatus::OK;
        return open_result;
    }
    jihad::hal::HalStatus close() override { opened = false; return jihad::hal::HalStatus::OK; }
    jihad::hal::HalStatus write(const std::uint8_t *, std::size_t len,
                                std::size_t *written) override {
        *written = force_partial_write && len > 0U ? len - 1U : len;
        return write_result;
    }
    jihad::hal::HalStatus read(std::uint8_t *buffer, std::size_t capacity,
                               std::size_t *read) override {
        if (read_result != jihad::hal::HalStatus::OK) return read_result;
        if (force_oversized_read) {
            *read = capacity + 1U;
            return jihad::hal::HalStatus::OK;
        }
        buffer[0] = 0x42U;
        *read = 1U;
        return jihad::hal::HalStatus::OK;
    }
    std::size_t bytes_available() override { return 1U; }
    bool is_open() const override { return opened; }
    const char *name() const override { return "serial-stub"; }
    bool opened{false};
    const char *opened_port{nullptr};
    std::uint32_t baud{0U};
    jihad::hal::HalStatus open_result{jihad::hal::HalStatus::OK};
    jihad::hal::HalStatus write_result{jihad::hal::HalStatus::OK};
    jihad::hal::HalStatus read_result{jihad::hal::HalStatus::OK};
    bool force_partial_write{false};
    bool force_oversized_read{false};
};
}

TEST(Rfd900xDriver, OpensTransparentUartAndMovesFrames) {
    SerialStub serial;
    jihad::drivers::rfd900x::Rfd900xConfig config{};
    config.serial = &serial;
    config.baud_rate = 115200U;
    jihad::drivers::rfd900x::Rfd900xDriver driver{config};
    ASSERT_EQ(driver.init(), jihad::hal::HalStatus::OK);
    EXPECT_EQ(serial.baud, 115200U);
    const std::array<std::uint8_t, 2> tx{1U, 2U};
    EXPECT_EQ(driver.send(tx.data(), tx.size()), jihad::hal::HalStatus::OK);
    std::array<std::uint8_t, 2> rx{};
    std::size_t count = 0U;
    EXPECT_EQ(driver.recv(rx.data(), rx.size(), &count), jihad::hal::HalStatus::OK);
    EXPECT_EQ(count, 1U);
    EXPECT_EQ(driver.link_status().packets_tx, 1U);
    EXPECT_EQ(driver.link_status().packets_rx, 1U);
}

TEST(Rfd900xDriver, RejectsInvalidConstructionAndBaudParameters) {
    SerialStub serial;
    for (const auto config : std::array<jihad::drivers::rfd900x::Rfd900xConfig, 4>{
             jihad::drivers::rfd900x::Rfd900xConfig{},
             jihad::drivers::rfd900x::Rfd900xConfig{&serial, nullptr, 57600U},
             jihad::drivers::rfd900x::Rfd900xConfig{&serial, "", 57600U},
             jihad::drivers::rfd900x::Rfd900xConfig{&serial, "TELEM1", 1'000'001U},
         }) {
        jihad::drivers::rfd900x::Rfd900xDriver driver{config};
        EXPECT_EQ(driver.init(), jihad::hal::HalStatus::INVALID_PARAM);
        EXPECT_FALSE(driver.link_status().connected);
    }
}

TEST(Rfd900xDriver, PropagatesOpenFailureAndDoesNotReportConnected) {
    SerialStub serial;
    serial.open_result = jihad::hal::HalStatus::BUS_ERROR;
    jihad::drivers::rfd900x::Rfd900xConfig config{};
    config.serial = &serial;
    jihad::drivers::rfd900x::Rfd900xDriver driver{config};
    EXPECT_EQ(driver.init(), jihad::hal::HalStatus::BUS_ERROR);
    EXPECT_FALSE(driver.link_status().connected);
}

TEST(Rfd900xDriver, RejectsIoBeforeInitialization) {
    SerialStub serial;
    jihad::drivers::rfd900x::Rfd900xConfig config{};
    config.serial = &serial;
    jihad::drivers::rfd900x::Rfd900xDriver driver{config};
    std::uint8_t byte = 0U;
    std::size_t count = 7U;
    EXPECT_EQ(driver.send(&byte, 1U), jihad::hal::HalStatus::NOT_INITIALIZED);
    EXPECT_EQ(driver.recv(&byte, 1U, &count),
              jihad::hal::HalStatus::NOT_INITIALIZED);
    EXPECT_EQ(count, 0U);
}

TEST(Rfd900xDriver, RejectsNullAndEmptyIoArgumentsAfterInitialization) {
    SerialStub serial;
    jihad::drivers::rfd900x::Rfd900xConfig config{};
    config.serial = &serial;
    jihad::drivers::rfd900x::Rfd900xDriver driver{config};
    ASSERT_EQ(driver.init(), jihad::hal::HalStatus::OK);
    std::uint8_t byte = 0U;
    std::size_t count = 9U;
    EXPECT_EQ(driver.send(nullptr, 1U), jihad::hal::HalStatus::INVALID_PARAM);
    EXPECT_EQ(driver.send(&byte, 0U), jihad::hal::HalStatus::INVALID_PARAM);
    EXPECT_EQ(driver.recv(nullptr, 1U, &count),
              jihad::hal::HalStatus::INVALID_PARAM);
    EXPECT_EQ(count, 0U);
    EXPECT_EQ(driver.recv(&byte, 0U, &count),
              jihad::hal::HalStatus::INVALID_PARAM);
    EXPECT_EQ(driver.recv(&byte, 1U, nullptr),
              jihad::hal::HalStatus::INVALID_PARAM);
}

TEST(Rfd900xDriver, ConvertsPartialWriteToBusyWithoutCountingPacket) {
    SerialStub serial;
    serial.force_partial_write = true;
    jihad::drivers::rfd900x::Rfd900xConfig config{};
    config.serial = &serial;
    jihad::drivers::rfd900x::Rfd900xDriver driver{config};
    ASSERT_EQ(driver.init(), jihad::hal::HalStatus::OK);
    const std::array<std::uint8_t, 2> data{1U, 2U};
    EXPECT_EQ(driver.send(data.data(), data.size()), jihad::hal::HalStatus::BUSY);
    EXPECT_EQ(driver.link_status().packets_tx, 0U);
}

TEST(Rfd900xDriver, PropagatesReadErrorAndRejectsImpossibleByteCount) {
    SerialStub serial;
    jihad::drivers::rfd900x::Rfd900xConfig config{};
    config.serial = &serial;
    jihad::drivers::rfd900x::Rfd900xDriver driver{config};
    ASSERT_EQ(driver.init(), jihad::hal::HalStatus::OK);
    std::array<std::uint8_t, 2> data{};
    std::size_t count = 0U;
    serial.read_result = jihad::hal::HalStatus::TIMEOUT;
    EXPECT_EQ(driver.recv(data.data(), data.size(), &count),
              jihad::hal::HalStatus::TIMEOUT);
    EXPECT_EQ(driver.link_status().packets_rx, 0U);
    serial.read_result = jihad::hal::HalStatus::OK;
    serial.force_oversized_read = true;
    EXPECT_EQ(driver.recv(data.data(), data.size(), &count),
              jihad::hal::HalStatus::OVERFLOW_ERR);
    EXPECT_EQ(count, 0U);
    EXPECT_EQ(driver.link_status().packets_rx, 0U);
}

TEST(Rfd900xDriver, ReinitializationClearsCountersAndStatusDeterministically) {
    SerialStub serial;
    jihad::drivers::rfd900x::Rfd900xConfig config{};
    config.serial = &serial;
    jihad::drivers::rfd900x::Rfd900xDriver driver{config};
    ASSERT_EQ(driver.init(), jihad::hal::HalStatus::OK);
    const std::uint8_t byte = 1U;
    ASSERT_EQ(driver.send(&byte, 1U), jihad::hal::HalStatus::OK);
    ASSERT_EQ(driver.link_status().packets_tx, 1U);
    ASSERT_EQ(driver.init(), jihad::hal::HalStatus::OK);
    const auto status = driver.link_status();
    EXPECT_TRUE(status.connected);
    EXPECT_EQ(status.packets_tx, 0U);
    EXPECT_EQ(status.packets_rx, 0U);
    EXPECT_EQ(status.last_rx_us, 0U);
}
