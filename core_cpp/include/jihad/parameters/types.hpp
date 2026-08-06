/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

//
// JIHAD — Live parameter types (R3.14).
//
// ParamValue is a tagged union over the small set of value kinds the
// tuning surface actually needs. Vector3/Quaternion are reserved for
// future tuning surfaces (e.g. EKF state-bias vectors); the R3.14
// foundation only exercises Scalar/Int/Bool but the on-disk format
// already accommodates them so we don't have to break compatibility.
//
// @req SR-PARAM-001 — typed parameter values
// @req SR-PARAM-006 — MDB metadata is the validation source of truth
#pragma once

#include <array>
#include <cstdint>
#include <string>
#include <vector>

namespace jihad::parameters {

// ---------------------------------------------------------------------------
// ParamKind — narrow, on-wire stable enum.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding ParamKind requires:
//   - types.cpp::to_string() + parse_kind() switches
//   - ParamValue tagged-union storage + every consumer's type branch
//   - MDB.yaml::components type matching (test_mdb_components.py)
//   - DAL B reviewer pass (on-wire stable; renumber = breaking change)
// Rationale: 5 kinds cover the canonical operator-tunable primitive set
// (Scalar / Int / Bool / String / Vector3 reserved). A new value = new
// parameter type with bespoke serialisation + MDB schema support.
enum class ParamKind : std::uint8_t {
    Scalar = 0,    // double
    Int    = 1,    // int64
    Bool   = 2,
    String = 3,
    Vector3 = 4,   // 3-vector double (reserved)
};

const char* to_string(ParamKind k) noexcept;
bool parse_kind(std::string_view s, ParamKind& out) noexcept;

// ---------------------------------------------------------------------------
// ParamValue — tagged union. Trivially copyable when not String.
//
// Exposed as a struct (not std::variant) so pybind11 can return it by
// value and our binary serializer can address each leaf by name. The
// payload fields not relevant to the active ``kind`` are zero/empty.
// ---------------------------------------------------------------------------
struct ParamValue {
    ParamKind kind = ParamKind::Scalar;
    double scalar = 0.0;
    std::int64_t int_value = 0;
    bool bool_value = false;
    std::string str;
    std::array<double, 3> vec3{0.0, 0.0, 0.0};

    // Convenience constructors. Templated explicit-cast variants are
    // intentionally avoided to keep the per-kind contract obvious to
    // callers.
    static ParamValue make_scalar(double v) {
        ParamValue out;
        out.kind = ParamKind::Scalar;
        out.scalar = v;
        return out;
    }
    static ParamValue make_int(std::int64_t v) {
        ParamValue out;
        out.kind = ParamKind::Int;
        out.int_value = v;
        return out;
    }
    static ParamValue make_bool(bool v) {
        ParamValue out;
        out.kind = ParamKind::Bool;
        out.bool_value = v;
        return out;
    }
    static ParamValue make_string(std::string v) {
        ParamValue out;
        out.kind = ParamKind::String;
        out.str = std::move(v);
        return out;
    }
    static ParamValue make_vec3(double x, double y, double z) {
        ParamValue out;
        out.kind = ParamKind::Vector3;
        out.vec3 = {x, y, z};
        return out;
    }

    bool operator==(const ParamValue& o) const noexcept {
        if (kind != o.kind) return false;
        switch (kind) {
            case ParamKind::Scalar:  return scalar == o.scalar;
            case ParamKind::Int:     return int_value == o.int_value;
            case ParamKind::Bool:    return bool_value == o.bool_value;
            case ParamKind::String:  return str == o.str;
            case ParamKind::Vector3: return vec3 == o.vec3;
        }
        return false;
    }
    bool operator!=(const ParamValue& o) const noexcept { return !(*this == o); }
};

// ---------------------------------------------------------------------------
// ParamRecord — one entry in the on-disk store.
//
// ``signature`` is opaque to ParameterStore: we serialize it verbatim and
// hand it back to the Python signing layer (see audit.py / parameters.py)
// for verification. The store-level signature in ``ParameterStore`` is
// also opaque for the same reason.
//
// Versions are monotonic per record; ``timestamp_ns`` is monotonic
// store-wide (callers MUST supply a non-decreasing clock — the store
// rejects backwards timestamps to keep the audit trail honest).
// ---------------------------------------------------------------------------
struct ParamRecord {
    std::string id;
    ParamValue value;
    std::uint64_t version = 0;
    std::uint64_t timestamp_ns = 0;
    std::string author;
    std::array<std::uint8_t, 64> signature{};  // Ed25519 (verified in Python)

    bool operator==(const ParamRecord& o) const noexcept {
        return id == o.id && value == o.value && version == o.version &&
               timestamp_ns == o.timestamp_ns && author == o.author &&
               signature == o.signature;
    }
};

}  // namespace jihad::parameters
