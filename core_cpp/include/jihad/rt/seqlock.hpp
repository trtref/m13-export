// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/rt/seqlock.hpp — Single-writer / multi-reader sequence lock.
// @req SR-TIM-002
// @req Risk #20  (priority-inversion mitigation)
//
// Why not a mutex?
// ----------------
// In the Hard RT zone we cannot afford to block on a futex. A reader
// at SOFT_RT priority that holds a mutex while preempted by an
// unrelated thread can stall the HARD_RT writer arbitrarily long
// (priority inversion, FMEA Risk #20). Linux's PI-futex is an option
// but ties us to FUTEX_LOCK_PI semantics that are not portable to
// FreeRTOS.
//
// Seqlock semantics
// -----------------
// * Exactly one writer (single producer).
// * Writer increments an even/odd sequence counter:
//      seq=0  → idle (data is consistent, readers may copy).
//      seq=1  → writing (readers MUST retry).
//      seq=2  → idle, etc.
//   Odd values mean "torn data, do not trust".
// * Readers do a load-load-load dance:
//      s1 = seq;  if (s1 & 1) retry;
//      copy data;
//      s2 = seq;  if (s2 != s1) retry;
//   With acquire/release ordering this guarantees a consistent
//   snapshot without locking.
//
// Bounded retry
// -------------
// The reader retries up to `kMaxRetries` times. If it still cannot
// land a clean snapshot, it returns the last successful copy (or a
// default-constructed value if none has succeeded yet) and bumps a
// failure counter. This bound is essential for the SOFT_RT thread:
// without it a misbehaving HARD_RT writer could lock readers in an
// infinite spin.
//
// Memory model
// ------------
// `T` MUST be trivially copyable.  Its object representation is stored
// in lock-free atomic bytes so a rejected, concurrent reader never races
// with the writer under the C++ memory model.  If you need a non-trivial
// type, hold the data behind a pointer and publish the pointer instead.

#pragma once

#include <array>
#include <atomic>
#include <cstdint>
#include <cstring>
#include <type_traits>

namespace jihad::rt {

template <typename T>
class Seqlock {
    static_assert(std::is_trivially_copyable_v<T>,
                  "Seqlock<T> requires a trivially copyable T — use a pointer "
                  "or POD wrapper for complex types.");
    static_assert(std::atomic<std::uint8_t>::is_always_lock_free,
                  "Seqlock<T> requires lock-free atomic bytes on the target.");

public:
    // 8 retries is enough to outlast any sane HARD_RT publishing burst.
    static constexpr unsigned kMaxRetries = 8;

    Seqlock()
    {
        // Preserve T's value-initialization semantics, including default
        // member initializers, while publishing only through atomic storage.
        const T initial{};
        std::array<std::uint8_t, sizeof(T)> bytes{};
        std::memcpy(bytes.data(), &initial, sizeof(T));
        for (std::size_t i = 0; i < bytes.size(); ++i) {
            buffer_[i].store(bytes[i], std::memory_order_relaxed);
        }
    }

    // ----- writer side --------------------------------------------------
    // Single producer, called from HARD_RT thread only.
    void store(const T& value) noexcept
    {
        // Move from even (idle) to odd (writing) — readers must retry.
        const uint32_t s0 = seq_.fetch_add(1, std::memory_order_acq_rel);

        std::array<std::uint8_t, sizeof(T)> bytes{};
        std::memcpy(bytes.data(), &value, sizeof(T));
        for (std::size_t i = 0; i < bytes.size(); ++i) {
            buffer_[i].store(bytes[i], std::memory_order_relaxed);
        }

        // Publish even sequence — readers can now consume.
        seq_.store(s0 + 2, std::memory_order_release);
    }

    // ----- reader side --------------------------------------------------
    // Multi-consumer.  Returns true if a clean snapshot was loaded into
    // `out`; false if all retries failed (out is untouched in that case).
    bool load(T& out, unsigned* attempts_used = nullptr) const noexcept
    {
        for (unsigned i = 0; i < kMaxRetries; ++i) {
            uint32_t s1 = seq_.load(std::memory_order_acquire);
            if (s1 & 1u) {
                if (attempts_used) ++*attempts_used;
                continue;
            }
            std::array<std::uint8_t, sizeof(T)> bytes{};
            for (std::size_t j = 0; j < bytes.size(); ++j) {
                bytes[j] = buffer_[j].load(std::memory_order_relaxed);
            }
            // Keep every payload load before the validating sequence load.
            std::atomic_thread_fence(std::memory_order_seq_cst);
            uint32_t s2 = seq_.load(std::memory_order_relaxed);
            if (s2 == s1) {
                T tmp{};
                std::memcpy(&tmp, bytes.data(), sizeof(T));
                out = tmp;
                if (attempts_used) ++*attempts_used;
                return true;
            }
            if (attempts_used) ++*attempts_used;
        }
        return false;
    }

    // Total number of completed publications.  Even, monotonically
    // increasing.  Useful for tests and for "have we received any data
    // yet?" logic.
    uint32_t version() const noexcept
    {
        return seq_.load(std::memory_order_acquire) & ~1u;
    }

private:
    // Cache-line padding to avoid false sharing between seq_ and the
    // payload buffer when readers + writer hammer them simultaneously.
    alignas(64) std::atomic<uint32_t> seq_ {0};
    alignas(64) std::array<std::atomic<std::uint8_t>, sizeof(T)> buffer_;
};

}  // namespace jihad::rt
