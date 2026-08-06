/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

//
// JIHAD — ParameterStore (R3.14, J-R3.14.1).
//
// Signed, versioned, indexed binary blob holding the runtime-tunable
// gains drawn from MDB.yaml's ``category: tuning`` parameters. The
// store is the single source of truth for live values; the Python
// FastAPI router (J-R3.14.2) wraps it with auth + Ed25519 verification
// + audit logging, the simulator (J-R3.14.3) reloads from it, and the
// rollback ring buffer (J-R3.14.4) records its diff history.
//
// Design choices:
//
//   * Custom binary format (not FlatBuffers). FlatBuffers would have
//     dragged in a schema compiler + generated headers. The on-wire
//     layout below is < 200 lines of code, deterministic, and small
//     enough to fit on a Cortex-M7 if the store ever ships to the
//     flight computer.
//
//   * MdbRegistry is the authoritative type/range gate. Set rejects
//     unknown ids, type mismatches, and range violations *before* any
//     mutation, so a failed Set leaves the store identical.
//
//   * Signatures are opaque bytes. The actual Ed25519 verification
//     happens in Python (audit.verify_bytes) — this lets the C++
//     library stay free of crypto deps. The store still hashes its
//     contents into ``store_canonical_bytes()`` so the Python signer
//     can attest the whole blob with one signature.
//
//   * Errors are reported via ``SetResult`` enum, not exceptions.
//     The hot path is the live-tuning slider; we don't want stack
//     unwinding for an out-of-range slider drag.
//
// @req SR-PARAM-001 ParameterStore signed + versioned binary blob
// @req SR-PARAM-005 ParameterStore round-trip preserves all fields
// @req SR-PARAM-006 ParameterStore validates against MDB ranges
// @req SR-PARAM-007 ParameterStore rejects type mismatches
#pragma once

#include "jihad/parameters/types.hpp"

#include <cstdint>
#include <map>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

namespace jihad::parameters {

// ---------------------------------------------------------------------------
// SetResult — outcome of a Set/Apply call.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding SetResult requires:
//   - store.cpp::to_string() switch + Set/Apply validation branch
//   - test_parameter_store.cpp + Stage 8 parameters UI feedback
//   - DAL B reviewer pass (drives parameter-tuning audit chain)
//   - audit-log stable values (renumber = breaking change)
// Rationale: 7 outcomes cover the parameter-store mutation taxonomy
// (Ok + UnknownParam + NotTunable + OutOfRange + TypeMismatch +
// StaleVersion CAS + BackwardsTimestamp). Each maps to a distinct
// operator-actionable failure. A new value = new validation check.
enum class SetResult : std::uint8_t {
    Ok = 0,
    UnknownParam = 1,        // id not in MDB
    NotTunable = 2,          // MDB category != "tuning"
    OutOfRange = 3,
    TypeMismatch = 4,        // ParamKind doesn't match MDB type
    StaleVersion = 5,        // optimistic CAS failed
    BackwardsTimestamp = 6,  // ts_ns less than current store wall-clock
};

const char* to_string(SetResult r) noexcept;

// ---------------------------------------------------------------------------
// Errors — only thrown for I/O / format errors, never for validation.
// ---------------------------------------------------------------------------
class ParameterStoreError : public std::runtime_error {
public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// ParameterStore — sorted map of records keyed by id.
//
// Threading: all const methods are safe to call concurrently. Mutators
// (``apply``, ``load_from_path``) require external synchronization —
// the Python wrapper holds a single asyncio.Lock per process.
// ---------------------------------------------------------------------------
class ParameterStore {
public:
    // ---- Construction --------------------------------------------------
    ParameterStore() = default;

    /// Build a store seeded with MDB defaults for every tuning parameter.
    /// Records get version=0, timestamp_ns=0, empty author, zero signature.
    /// Useful as the initial state when no save file exists yet.
    static ParameterStore with_mdb_defaults();

    /// Load from disk. Throws ParameterStoreError on bad magic / truncation.
    static ParameterStore load_from_path(const std::string& path);

    /// Deserialize from raw bytes (test-friendly form).
    static ParameterStore load_from_bytes(const std::vector<std::uint8_t>& blob);

    // ---- Persistence ---------------------------------------------------
    /// Serialize to disk atomically (write-to-temp + rename).
    void save_to_path(const std::string& path) const;

    /// Serialize to bytes (test-friendly form).
    std::vector<std::uint8_t> save_to_bytes() const;

    // ---- Read access ---------------------------------------------------
    bool has(std::string_view id) const noexcept;
    std::size_t size() const noexcept { return records_.size(); }
    std::uint64_t store_version() const noexcept { return store_version_; }

    /// Returns the record for ``id`` or std::nullopt if absent.
    std::optional<ParamRecord> get(std::string_view id) const;

    /// Convenience scalar accessor.
    std::optional<double> get_scalar(std::string_view id) const;

    /// Sorted list of every id currently in the store.
    std::vector<std::string> list_ids() const;

    /// Read-only handle — used by hot-reload + history diff.
    const std::map<std::string, ParamRecord, std::less<>>& records() const noexcept {
        return records_;
    }

    // ---- Mutation ------------------------------------------------------
    /// Apply a new value. Performs MDB validation (existence, tunable
    /// category, type, range). Bumps store_version on success and
    /// stamps the supplied signature into the record.
    ///
    /// ``expected_version`` is an optional CAS gate: when non-zero, the
    /// call fails with StaleVersion if the existing record's version
    /// doesn't match. Pass 0 to skip the check.
    [[nodiscard]] SetResult apply(const std::string& id,
                    const ParamValue& value,
                    const std::string& author,
                    std::array<std::uint8_t, 64> signature,
                    std::uint64_t timestamp_ns,
                    std::uint64_t expected_version = 0);

    /// Replace the entire record (used by rollback). Does not run MDB
    /// validation — the caller is asserting the record came out of a
    /// previously-validated history entry.
    void replace_record(const ParamRecord& rec);

    /// Reset to MDB defaults. Used by tests.
    void reset_to_defaults();

    // ---- Signing helpers -----------------------------------------------
    /// Canonical bytes of one record, used as the Ed25519 sign-input.
    /// Layout: id_len(u32) || id || kind(u8) || value bytes ||
    ///         version(u64) || timestamp_ns(u64) || author_len(u32) || author.
    /// Signature is intentionally NOT included — that's what the bytes
    /// authenticate.
    static std::vector<std::uint8_t> canonical_bytes(const ParamRecord& rec);

    /// Canonical bytes of the whole store (records concatenated in id
    /// order, then store_version). Used as the Ed25519 sign-input for
    /// the store-level signature.
    std::vector<std::uint8_t> store_canonical_bytes() const;

    /// Stamp the store-level signature. Verified externally (Python).
    void set_store_signature(std::array<std::uint8_t, 64> sig) noexcept {
        store_signature_ = sig;
    }
    const std::array<std::uint8_t, 64>& store_signature() const noexcept {
        return store_signature_;
    }

    // ---- Format constants ----------------------------------------------
    // Magic = 'JPS\1' little-endian.
    static constexpr std::uint32_t kMagic = 0x0153504AU;
    static constexpr std::uint32_t kFormatVersion = 1U;

private:
    // Sorted by id for deterministic store_canonical_bytes() output.
    std::map<std::string, ParamRecord, std::less<>> records_;
    std::uint64_t store_version_ = 0;
    std::array<std::uint8_t, 64> store_signature_{};

    // Internal helpers used by apply().
    [[nodiscard]] static SetResult validate_against_mdb(const std::string& id,
                                          const ParamValue& value);
};

}  // namespace jihad::parameters
