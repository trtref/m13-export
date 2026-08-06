// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/linux/linux_spi.cpp
// @req SR-HAL-001

#include "linux_spi.hpp"

#include <cerrno>
#include <cstring>
#include <fcntl.h>
#include <linux/spi/spidev.h>
#include <sys/ioctl.h>
#include <unistd.h>

namespace jihad::hal::linux_impl {

HalStatus LinuxSpi::open(const char* device, SpiMode mode, uint32_t hz, uint8_t bits_per_word)
{
    close();
    if (!device || !*device) return HalStatus::INVALID_PARAM;

    fd_ = ::open(device, O_RDWR);
    if (fd_ < 0) return HalStatus::DEVICE_ABSENT;

    uint8_t mode_byte = static_cast<uint8_t>(mode);
    if (ioctl(fd_, SPI_IOC_WR_MODE, &mode_byte) < 0) { close(); return HalStatus::BUS_ERROR; }
    if (ioctl(fd_, SPI_IOC_WR_BITS_PER_WORD, &bits_per_word) < 0) { close(); return HalStatus::BUS_ERROR; }
    if (ioctl(fd_, SPI_IOC_WR_MAX_SPEED_HZ, &hz) < 0) { close(); return HalStatus::BUS_ERROR; }

    device_ = device; mode_ = mode; hz_ = hz; bits_ = bits_per_word;
    return HalStatus::OK;
}

HalStatus LinuxSpi::close()
{
    if (fd_ >= 0) ::close(fd_);
    fd_ = -1;
    return HalStatus::OK;
}

HalStatus LinuxSpi::transfer(const uint8_t* tx, uint8_t* rx, std::size_t len)
{
    if (fd_ < 0) return HalStatus::NOT_INITIALIZED;

    struct spi_ioc_transfer xfer = {};
    xfer.tx_buf        = reinterpret_cast<unsigned long>(tx);
    xfer.rx_buf        = reinterpret_cast<unsigned long>(rx);
    xfer.len           = static_cast<uint32_t>(len);
    xfer.speed_hz      = hz_;
    xfer.bits_per_word = bits_;
    xfer.cs_change     = 0;

    int r = ioctl(fd_, SPI_IOC_MESSAGE(1), &xfer);
    return (r < 0) ? HalStatus::BUS_ERROR : HalStatus::OK;
}

HalStatus LinuxSpi::assert_cs()
{
    // spidev controls CS via the kernel driver during each transfer.
    // For soft-NSS sensors the application must wire CS to a GPIO and
    // toggle it via the IGpio interface.  Here we accept the call but
    // do nothing.
    return HalStatus::OK;
}

HalStatus LinuxSpi::release_cs() { return HalStatus::OK; }

}  // namespace jihad::hal::linux_impl
