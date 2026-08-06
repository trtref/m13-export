// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/rt/shared_state.hpp — Typed publisher/reader pair using Seqlock.
// @req SR-TIM-002
//
// Convenience API on top of `Seqlock<T>`.  A `Publisher<T>` owns the
// underlying Seqlock and writes to it; one or more `Reader<T>` values
// hold a pointer to the same lock and consume snapshots.
//
// Lifetime: the Publisher MUST outlive every Reader.  In the standard
// pipeline the Publisher lives in `posix_scheduler` (per-thread state)
// and Readers live in the consuming thread.

#pragma once

#include <atomic>
#include <utility>

#include "seqlock.hpp"

namespace jihad::rt {

template <typename T>
class Publisher;

template <typename T>
class Reader {
public:
    Reader() = default;

    bool valid() const noexcept { return lock_ != nullptr; }

    // Read latest snapshot.  Returns false only when the snapshot was
    // unstable through all retries (rare).  A counter of failed reads
    // is exposed via `read_failures()`.
    bool read(T& out) noexcept
    {
        if (!lock_) return false;
        unsigned attempts = 0;
        bool ok = lock_->load(out, &attempts);
        attempts_total_ += attempts;
        if (!ok) ++failures_;
        return ok;
    }

    uint32_t version() const noexcept
    {
        return lock_ ? lock_->version() : 0u;
    }

    uint64_t read_failures() const noexcept { return failures_; }
    uint64_t total_attempts() const noexcept { return attempts_total_; }

private:
    template <typename U> friend class Publisher;
    explicit Reader(const Seqlock<T>* lock) : lock_(lock) {}

    const Seqlock<T>* lock_           {nullptr};
    uint64_t          failures_       {0};
    uint64_t          attempts_total_ {0};
};

template <typename T>
class Publisher {
public:
    Publisher()  = default;
    Publisher(const Publisher&)            = delete;
    Publisher& operator=(const Publisher&) = delete;

    // Single-producer write.  Called from HARD_RT thread.
    void publish(const T& value) noexcept { lock_.store(value); }

    // Spawn a reader pointing at this publisher.
    Reader<T> make_reader() const noexcept { return Reader<T>(&lock_); }

    uint32_t version() const noexcept { return lock_.version(); }

private:
    Seqlock<T> lock_;
};

}  // namespace jihad::rt
