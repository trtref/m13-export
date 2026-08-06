// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/linux/linux_gpio.cpp
// @req SR-HAL-001

#include "linux_gpio.hpp"

#include <cstdio>
#include <cstring>
#include <fcntl.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <unistd.h>

namespace jihad::hal::linux_impl {

namespace {

bool write_file(const char* path, const char* str)
{
    int fd = ::open(path, O_WRONLY);
    if (fd < 0) return false;
    ssize_t n = ::write(fd, str, std::strlen(str));
    ::close(fd);
    return n > 0;
}

}  // namespace

LinuxGpio::~LinuxGpio()
{
    for (auto& kv : pins_) {
        if (kv.second.value_fd >= 0) ::close(kv.second.value_fd);
        unexport_pin_(kv.first);
    }
}

HalStatus LinuxGpio::export_pin_(uint32_t pin)
{
    char path[64];
    std::snprintf(path, sizeof(path), "/sys/class/gpio/gpio%u", pin);
    struct stat st;
    if (::stat(path, &st) == 0) return HalStatus::OK;

    char num[16];
    std::snprintf(num, sizeof(num), "%u", pin);
    if (!write_file("/sys/class/gpio/export", num)) return HalStatus::BUS_ERROR;
    return HalStatus::OK;
}

HalStatus LinuxGpio::unexport_pin_(uint32_t pin)
{
    char num[16];
    std::snprintf(num, sizeof(num), "%u", pin);
    if (!write_file("/sys/class/gpio/unexport", num)) return HalStatus::BUS_ERROR;
    return HalStatus::OK;
}

HalStatus LinuxGpio::configure(uint32_t pin, GpioDirection dir, GpioPull /*pull*/)
{
    HalStatus s = export_pin_(pin);
    if (s != HalStatus::OK) return s;

    char dir_path[80];
    std::snprintf(dir_path, sizeof(dir_path), "/sys/class/gpio/gpio%u/direction", pin);
    if (!write_file(dir_path, dir == GpioDirection::OUTPUT ? "out" : "in")) {
        return HalStatus::BUS_ERROR;
    }

    char val_path[80];
    std::snprintf(val_path, sizeof(val_path), "/sys/class/gpio/gpio%u/value", pin);
    int fd = ::open(val_path, O_RDWR);
    if (fd < 0) return HalStatus::BUS_ERROR;
    pins_[pin].value_fd = fd;
    return HalStatus::OK;
}

HalStatus LinuxGpio::set(uint32_t pin, bool level)
{
    auto it = pins_.find(pin);
    if (it == pins_.end() || it->second.value_fd < 0) return HalStatus::NOT_INITIALIZED;
    const char* s = level ? "1" : "0";
    if (::pwrite(it->second.value_fd, s, 1, 0) != 1) return HalStatus::BUS_ERROR;
    return HalStatus::OK;
}

HalStatus LinuxGpio::get(uint32_t pin, bool* out)
{
    auto it = pins_.find(pin);
    if (it == pins_.end() || it->second.value_fd < 0) return HalStatus::NOT_INITIALIZED;
    char b = '0';
    if (::pread(it->second.value_fd, &b, 1, 0) != 1) return HalStatus::BUS_ERROR;
    if (out) *out = (b == '1');
    return HalStatus::OK;
}

HalStatus LinuxGpio::toggle(uint32_t pin)
{
    bool v = false;
    HalStatus s = get(pin, &v);
    if (s != HalStatus::OK) return s;
    return set(pin, !v);
}

HalStatus LinuxGpio::register_interrupt(uint32_t /*pin*/, GpioEdge /*edge*/,
                                         GpioCallback /*cb*/, void* /*user_data*/)
{
    // Sysfs edge interrupts require poll() on the value file descriptor.
    // Implementation deferred to Phase 7 (real-time scheduler) — a separate
    // poller thread will dispatch callbacks.
    return HalStatus::NOT_SUPPORTED;
}

HalStatus LinuxGpio::unregister_interrupt(uint32_t /*pin*/) { return HalStatus::NOT_SUPPORTED; }

}  // namespace jihad::hal::linux_impl
