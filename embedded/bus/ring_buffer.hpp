// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/bus/ring_buffer.hpp — Lock-free single-producer / single-consumer ring.
// @req SR-HAL-005
//
// Designed for the cold-path messaging infrastructure (telemetry, logging,
// UI updates).  ONE producer thread and ONE consumer thread is the only
// supported configuration; multi-producer or multi-consumer use is
// undefined behaviour.
//
// - No dynamic allocation after construction (template fixed-size storage).
// - No mutex; uses std::atomic head/tail indices with appropriate memory
//   ordering (acquire/release).
// - Capacity must be a power of two — checked at compile time.

#pragma once

#include <array>
#include <atomic>
#include <cstddef>
#include <type_traits>

namespace jihad::bus {

template <typename T, std::size_t Capacity>
class RingBuffer {
    static_assert((Capacity & (Capacity - 1)) == 0, "Capacity must be a power of two");
    static_assert(Capacity >= 2, "Capacity must be ≥ 2");

public:
    RingBuffer() = default;
    RingBuffer(const RingBuffer&) = delete;
    RingBuffer& operator=(const RingBuffer&) = delete;

    static constexpr std::size_t capacity() { return Capacity; }
    static constexpr std::size_t mask()     { return Capacity - 1; }

    // Producer side.
    bool push(const T& value)
    {
        const std::size_t h = head_.load(std::memory_order_relaxed);
        const std::size_t t = tail_.load(std::memory_order_acquire);
        if (((h + 1) & mask()) == (t & mask())) return false;   // full
        buffer_[h & mask()] = value;
        head_.store(h + 1, std::memory_order_release);
        return true;
    }

    // Consumer side.
    bool pop(T& out)
    {
        const std::size_t t = tail_.load(std::memory_order_relaxed);
        const std::size_t h = head_.load(std::memory_order_acquire);
        if ((h & mask()) == (t & mask())) return false;         // empty
        out = buffer_[t & mask()];
        tail_.store(t + 1, std::memory_order_release);
        return true;
    }

    // Approximate size (best-effort under contention).
    std::size_t size() const
    {
        const std::size_t h = head_.load(std::memory_order_acquire);
        const std::size_t t = tail_.load(std::memory_order_acquire);
        return (h - t) & mask();
    }

    bool empty() const { return size() == 0; }
    bool full()  const { return size() == capacity() - 1; }

private:
    std::array<T, Capacity> buffer_ {};
    std::atomic<std::size_t> head_ {0};
    std::atomic<std::size_t> tail_ {0};
};

}  // namespace jihad::bus
