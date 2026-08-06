// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// core_cpp/include/jihad/bridge/spsc_ring.hpp — Single-Producer Single-
// Consumer lock-free ring buffer (J-R4.8.2).
//
// (Header-only ARM-safe lock-free primitive — pure std::atomic + std::array,
//  zero allocation, no threads/clocks. Cross-compiles for bare-metal
//  Cortex-M; Rule #6.)
//
// @req SR-BRIDGE-DAEMON-001
//
// Design rules (DAL B real-time path):
//   * Wait-free `try_push` / `try_pop`. No locks.
//   * Zero allocation after construction. Backing storage is supplied by
//     the caller (either an in-process `std::array` for tests or a POSIX
//     shm region wrapped by `SharedMemoryRegion` for the production
//     daemon).
//   * Power-of-2 capacity → modulo collapses to a bitmask. A
//     `static_assert` rejects non-power-of-2 capacities at compile time.
//   * `std::atomic<uint64_t>` head + tail with acquire/release ordering.
//     Cache-line-padded to avoid false sharing between producer and
//     consumer cores.
//   * Generic on element type `T` — `T` must be trivially-copyable POD
//     (the bridge moves bit-for-bit `bridge_v1` frames, no constructor
//     side-effects). A `static_assert` enforces this.
//
// Visibility contract (locked by `test_spsc_ring_visibility`):
//   Any item observed by `try_pop` was completely written by `try_push`
//   before the head counter was incremented. Specifically the producer
//   sequence is:
//      slots_[head & mask_] = item;       // 1. write payload
//      head_.store(head + 1, release);    // 2. publish
//   And the consumer reads it via:
//      head = head_.load(acquire);        // 1. observe publish
//      item = slots_[tail & mask_];       // 2. read payload
//   So the acquire-release pair forbids the consumer from observing a
//   bumped head without also observing the payload write.

#pragma once

#include <array>
#include <atomic>
#include <cstddef>
#include <cstdint>
#include <type_traits>

namespace jihad::bridge {

// 64-byte cache-line alignment — typical x86-64 + ARM Cortex-A line size.
// Exposed as a constant so subsequent users (BridgeStats etc) can re-use
// it for their own padding.
inline constexpr std::size_t kCacheLineBytes = 64;

namespace detail {

constexpr bool is_power_of_two(std::size_t n) noexcept {
    return n != 0 && (n & (n - 1)) == 0;
}

}  // namespace detail

// ─────────────────────────────────────────────────────────────────────
// SpscRing<T, N>
//
//   T : trivially-copyable element type (bridge_v1 frames are POD).
//   N : ring capacity in slots. Must be power-of-2 ≥ 2.
//
// The ring stores N slots, but the public capacity (number of items
// that fit at once) is N - 1 — one slot is reserved so head == tail
// can unambiguously mean "empty" rather than "full".
// ─────────────────────────────────────────────────────────────────────
template <typename T, std::size_t N>
class SpscRing {
public:
    static_assert(detail::is_power_of_two(N),
                  "SpscRing capacity must be a power of two");
    static_assert(N >= 2, "SpscRing capacity must be ≥ 2");
    static_assert(std::is_trivially_copyable<T>::value,
                  "SpscRing element type must be trivially-copyable POD");

    using value_type = T;
    static constexpr std::size_t kSlots    = N;
    static constexpr std::size_t kCapacity = N - 1;

    SpscRing() noexcept = default;

    // Non-copyable, non-movable — the atomic counters and the slot array
    // pin the ring's identity to its storage. If we need to relocate, do
    // it through the SharedMemoryRegion handle, not by moving the ring.
    SpscRing(const SpscRing&)            = delete;
    SpscRing& operator=(const SpscRing&) = delete;
    SpscRing(SpscRing&&)                 = delete;
    SpscRing& operator=(SpscRing&&)      = delete;

    // Push one item. Returns false if the ring is full. Wait-free.
    // Producer-only — must not be called concurrently with another
    // try_push.
    [[nodiscard]] bool try_push(const T& item) noexcept {
        const uint64_t head = head_.load(std::memory_order_relaxed);
        const uint64_t tail = tail_.load(std::memory_order_acquire);
        if (head - tail >= kCapacity) {
            // Full.
            return false;
        }
        slots_[head & kMask] = item;
        // Release: payload write happens-before the head bump observed
        // by the consumer's acquire load.
        head_.store(head + 1, std::memory_order_release);
        return true;
    }

    // Pop one item. Returns false if the ring is empty. Wait-free.
    // Consumer-only — must not be called concurrently with another
    // try_pop.
    [[nodiscard]] bool try_pop(T& out) noexcept {
        const uint64_t tail = tail_.load(std::memory_order_relaxed);
        const uint64_t head = head_.load(std::memory_order_acquire);
        if (head == tail) {
            // Empty.
            return false;
        }
        out = slots_[tail & kMask];
        tail_.store(tail + 1, std::memory_order_release);
        return true;
    }

    // Read-only observers — useful for stats / introspection. Returned
    // values are point-in-time snapshots; in concurrent use the actual
    // size may have changed by the time the caller reads them. Thread-
    // safe.
    std::size_t size_approx() const noexcept {
        const uint64_t head = head_.load(std::memory_order_acquire);
        const uint64_t tail = tail_.load(std::memory_order_acquire);
        return static_cast<std::size_t>(head - tail);
    }

    bool empty_approx() const noexcept {
        return size_approx() == 0;
    }

    bool full_approx() const noexcept {
        return size_approx() >= kCapacity;
    }

    static constexpr std::size_t capacity() noexcept { return kCapacity; }
    static constexpr std::size_t slots()    noexcept { return kSlots;    }

    // Total push attempts so far — strictly monotonic, useful for
    // determinism gates ("we observed N pushes in this run").
    uint64_t pushes_total() const noexcept {
        return head_.load(std::memory_order_acquire);
    }

    uint64_t pops_total() const noexcept {
        return tail_.load(std::memory_order_acquire);
    }

private:
    static constexpr std::size_t kMask = N - 1;

    // Cache-line-padded counters to avoid false sharing.
    alignas(kCacheLineBytes) std::atomic<uint64_t> head_ {0};
    alignas(kCacheLineBytes) std::atomic<uint64_t> tail_ {0};
    alignas(kCacheLineBytes) std::array<T, N>      slots_ {};
};

// ─────────────────────────────────────────────────────────────────────
// Default ring capacity for the bridge daemon's command + feedback
// channels. 1024 slots × 72 bytes (ServoCommandFrame) ≈ 72 KB per
// channel — fits easily in L2 cache and gives ~1 s of buffer at 1 ms
// tick before backpressure.
// ─────────────────────────────────────────────────────────────────────
inline constexpr std::size_t kDefaultRingSlots = 1024;

}  // namespace jihad::bridge
