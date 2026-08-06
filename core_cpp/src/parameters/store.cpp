// SPDX-License-Identifier: Apache-2.0
//
// JIHAD — ParameterStore implementation (R3.14, J-R3.14.1).
//
// @req SR-PARAM-001 SR-PARAM-005 SR-PARAM-006 SR-PARAM-007
#include "jihad/common/no_exceptions.hpp"
#include "jihad/parameters/store.hpp"
//
// CATEGORY: flight_essential

#include <algorithm>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <stdexcept>
#include <string>
#include <utility>

#include "jihad/mdb/registry.hpp"

namespace jihad::parameters {

namespace {

// ---------------------------------------------------------------------------
// Little-endian binary helpers.
// ---------------------------------------------------------------------------
template <typename T>
void put_u(std::vector<std::uint8_t>& out, T value) {
    static_assert(std::is_integral_v<T> || std::is_same_v<T, double>,
                  "put_u operates on integral or double types");
    std::uint8_t buf[sizeof(T)];
    std::memcpy(buf, &value, sizeof(T));
    out.insert(out.end(), buf, buf + sizeof(T));
}

template <typename T>
T read_u(const std::uint8_t* data, std::size_t size, std::size_t& cursor) {
    if (cursor + sizeof(T) > size) {
        JIHAD_THROW_OR_TRAP(ParameterStoreError("ParameterStore: truncated blob (read_u)"));
    }
    T value;
    std::memcpy(&value, data + cursor, sizeof(T));
    cursor += sizeof(T);
    return value;
}

void put_string(std::vector<std::uint8_t>& out, const std::string& s) {
    if (s.size() > 0xFFFFFFFFULL) {
        JIHAD_THROW_OR_TRAP(ParameterStoreError("ParameterStore: string too large"));
    }
    put_u<std::uint32_t>(out, static_cast<std::uint32_t>(s.size()));
    out.insert(out.end(), s.begin(), s.end());
}

std::string read_string(const std::uint8_t* data, std::size_t size,
                         std::size_t& cursor) {
    auto len = read_u<std::uint32_t>(data, size, cursor);
    if (cursor + len > size) {
        JIHAD_THROW_OR_TRAP(ParameterStoreError("ParameterStore: truncated blob (string)"));
    }
    std::string s(reinterpret_cast<const char*>(data + cursor), len);
    cursor += len;
    return s;
}

void put_bytes(std::vector<std::uint8_t>& out,
                const std::uint8_t* src, std::size_t n) {
    out.insert(out.end(), src, src + n);
}

void read_bytes(const std::uint8_t* data, std::size_t size,
                 std::size_t& cursor,
                 std::uint8_t* dst, std::size_t n) {
    if (cursor + n > size) {
        JIHAD_THROW_OR_TRAP(ParameterStoreError("ParameterStore: truncated blob (bytes)"));
    }
    std::memcpy(dst, data + cursor, n);
    cursor += n;
}

// ---------------------------------------------------------------------------
// ParamValue serialization.
//
// Layout per kind:
//   Scalar  : f64 (8 bytes)
//   Int     : i64 (8 bytes)
//   Bool    : u8  (1 byte)
//   String  : len(u32) || bytes
//   Vector3 : 3 × f64 (24 bytes)
// ---------------------------------------------------------------------------
void serialize_value(std::vector<std::uint8_t>& out, const ParamValue& v) {
    out.push_back(static_cast<std::uint8_t>(v.kind));
    switch (v.kind) {
        case ParamKind::Scalar: put_u<double>(out, v.scalar); break;
        case ParamKind::Int:    put_u<std::int64_t>(out, v.int_value); break;
        case ParamKind::Bool:   out.push_back(v.bool_value ? 1u : 0u); break;
        case ParamKind::String: put_string(out, v.str); break;
        case ParamKind::Vector3:
            put_u<double>(out, v.vec3[0]);
            put_u<double>(out, v.vec3[1]);
            put_u<double>(out, v.vec3[2]);
            break;
    }
}

ParamValue deserialize_value(const std::uint8_t* data, std::size_t size,
                              std::size_t& cursor) {
    auto kind_byte = read_u<std::uint8_t>(data, size, cursor);
    if (kind_byte > static_cast<std::uint8_t>(ParamKind::Vector3)) {
        JIHAD_THROW_OR_TRAP(ParameterStoreError("ParameterStore: unknown ParamKind in blob"));
    }
    auto kind = static_cast<ParamKind>(kind_byte);
    ParamValue v;
    v.kind = kind;
    switch (kind) {
        case ParamKind::Scalar:
            v.scalar = read_u<double>(data, size, cursor);
            break;
        case ParamKind::Int:
            v.int_value = read_u<std::int64_t>(data, size, cursor);
            break;
        case ParamKind::Bool:
            v.bool_value = read_u<std::uint8_t>(data, size, cursor) != 0u;
            break;
        case ParamKind::String:
            v.str = read_string(data, size, cursor);
            break;
        case ParamKind::Vector3:
            v.vec3[0] = read_u<double>(data, size, cursor);
            v.vec3[1] = read_u<double>(data, size, cursor);
            v.vec3[2] = read_u<double>(data, size, cursor);
            break;
    }
    return v;
}

// ---------------------------------------------------------------------------
// MDB type → ParamKind compatibility check.
// ---------------------------------------------------------------------------
bool kind_matches_mdb_type(ParamKind k, std::string_view mdb_type) {
    if (mdb_type == "double" || mdb_type == "float") {
        return k == ParamKind::Scalar;
    }
    if (mdb_type == "int32"  || mdb_type == "int64" ||
        mdb_type == "uint32" || mdb_type == "uint64") {
        return k == ParamKind::Int;
    }
    if (mdb_type == "bool")   return k == ParamKind::Bool;
    if (mdb_type == "string") return k == ParamKind::String;
    return false;
}

// Numeric value (as double) for range checks.
double numeric_value(const ParamValue& v) {
    switch (v.kind) {
        case ParamKind::Scalar: return v.scalar;
        case ParamKind::Int:    return static_cast<double>(v.int_value);
        default:                return 0.0;
    }
}

ParamValue default_value_for(const mdb::ParameterMeta& meta) {
    const double numeric_default = meta.has_default
        ? meta.default_value
        : (meta.has_range
            ? 0.5 * (meta.range_min + meta.range_max)
            : 0.0);
    if (meta.type == "double" || meta.type == "float") {
        return ParamValue::make_scalar(numeric_default);
    }
    if (meta.type == "int32" || meta.type == "int64" ||
        meta.type == "uint32" || meta.type == "uint64") {
        return ParamValue::make_int(
            static_cast<std::int64_t>(numeric_default));
    }
    if (meta.type == "bool") {
        return ParamValue::make_bool(false);
    }
    if (meta.type == "string") {
        return ParamValue::make_string("");
    }
    JIHAD_THROW_OR_TRAP(ParameterStoreError(
        "ParameterStore: unsupported MDB type for default seed"));
}

}  // namespace

// ---------------------------------------------------------------------------
// to_string(ParamKind) / parse_kind
// ---------------------------------------------------------------------------
const char* to_string(ParamKind k) noexcept {
    switch (k) {
        case ParamKind::Scalar:  return "scalar";
        case ParamKind::Int:     return "int";
        case ParamKind::Bool:    return "bool";
        case ParamKind::String:  return "string";
        case ParamKind::Vector3: return "vec3";
    }
    return "?";
}

bool parse_kind(std::string_view s, ParamKind& out) noexcept {
    if (s == "scalar") { out = ParamKind::Scalar;  return true; }
    if (s == "int")    { out = ParamKind::Int;     return true; }
    if (s == "bool")   { out = ParamKind::Bool;    return true; }
    if (s == "string") { out = ParamKind::String;  return true; }
    if (s == "vec3")   { out = ParamKind::Vector3; return true; }
    return false;
}

// ---------------------------------------------------------------------------
// to_string(SetResult)
// ---------------------------------------------------------------------------
const char* to_string(SetResult r) noexcept {
    switch (r) {
        case SetResult::Ok:                 return "ok";
        case SetResult::UnknownParam:       return "unknown_param";
        case SetResult::NotTunable:         return "not_tunable";
        case SetResult::OutOfRange:         return "out_of_range";
        case SetResult::TypeMismatch:       return "type_mismatch";
        case SetResult::StaleVersion:       return "stale_version";
        case SetResult::BackwardsTimestamp: return "backwards_timestamp";
    }
    return "?";
}

// ---------------------------------------------------------------------------
// validate_against_mdb
// ---------------------------------------------------------------------------
SetResult ParameterStore::validate_against_mdb(const std::string& id,
                                                 const ParamValue& value) {
    auto const& reg = mdb::MdbRegistry::instance();
    auto const* meta = reg.find_parameter(id);
    if (meta == nullptr) {
        return SetResult::UnknownParam;
    }
    if (meta->category != "tuning") {
        return SetResult::NotTunable;
    }
    if (!kind_matches_mdb_type(value.kind, meta->type)) {
        return SetResult::TypeMismatch;
    }
    if (meta->has_range &&
        (value.kind == ParamKind::Scalar || value.kind == ParamKind::Int)) {
        double const v = numeric_value(value);
        if (v < meta->range_min || v > meta->range_max) {
            return SetResult::OutOfRange;
        }
    }
    return SetResult::Ok;
}

// ---------------------------------------------------------------------------
// with_mdb_defaults
// ---------------------------------------------------------------------------
ParameterStore ParameterStore::with_mdb_defaults() {
    ParameterStore out;
    auto const& reg = mdb::MdbRegistry::instance();
    for (auto const& name : reg.parameter_names()) {
        auto const& meta = reg.get_parameter(name);
        if (meta.category != "tuning") continue;

        ParamRecord rec;
        rec.id = std::string(name);
        // The generated MDB record carries both the curated default and the
        // declared wire type. Initial records are therefore valid without a
        // Python-side overlay and are identical in host, SIL and board builds.
        rec.value = default_value_for(meta);
        rec.version = 0;
        rec.timestamp_ns = 0;
        // signature stays zero — the Python signer rewrites it on first apply.
        out.records_.emplace(rec.id, std::move(rec));
    }
    out.store_version_ = 0;
    return out;
}

// ---------------------------------------------------------------------------
// apply
// ---------------------------------------------------------------------------
SetResult ParameterStore::apply(const std::string& id,
                                  const ParamValue& value,
                                  const std::string& author,
                                  std::array<std::uint8_t, 64> signature,
                                  std::uint64_t timestamp_ns,
                                  std::uint64_t expected_version) {
    auto const result = validate_against_mdb(id, value);
    if (result != SetResult::Ok) return result;

    auto it = records_.find(id);
    if (it != records_.end()) {
        if (expected_version != 0 && it->second.version != expected_version) {
            return SetResult::StaleVersion;
        }
        if (timestamp_ns < it->second.timestamp_ns) {
            return SetResult::BackwardsTimestamp;
        }
        it->second.value = value;
        it->second.version += 1;
        it->second.timestamp_ns = timestamp_ns;
        it->second.author = author;
        it->second.signature = signature;
    } else {
        // First-time write for a parameter that wasn't seeded by defaults
        // (rare — typically MDB defaults seed everything). expected_version
        // 0 still allowed for a brand-new key.
        if (expected_version != 0) {
            return SetResult::StaleVersion;
        }
        ParamRecord rec;
        rec.id = id;
        rec.value = value;
        rec.version = 1;
        rec.timestamp_ns = timestamp_ns;
        rec.author = author;
        rec.signature = signature;
        records_.emplace(id, std::move(rec));
    }
    store_version_ += 1;
    return SetResult::Ok;
}

void ParameterStore::replace_record(const ParamRecord& rec) {
    records_[rec.id] = rec;
    store_version_ += 1;
}

void ParameterStore::reset_to_defaults() {
    *this = with_mdb_defaults();
}

// ---------------------------------------------------------------------------
// Read accessors
// ---------------------------------------------------------------------------
bool ParameterStore::has(std::string_view id) const noexcept {
    return records_.find(id) != records_.end();
}

std::optional<ParamRecord> ParameterStore::get(std::string_view id) const {
    auto it = records_.find(id);
    if (it == records_.end()) return std::nullopt;
    return it->second;
}

std::optional<double> ParameterStore::get_scalar(std::string_view id) const {
    auto it = records_.find(id);
    if (it == records_.end()) return std::nullopt;
    if (it->second.value.kind != ParamKind::Scalar) return std::nullopt;
    return it->second.value.scalar;
}

std::vector<std::string> ParameterStore::list_ids() const {
    std::vector<std::string> out;
    out.reserve(records_.size());
    for (auto const& [k, _] : records_) {
        out.push_back(k);
    }
    return out;  // map iterates in key order → already sorted
}

// ---------------------------------------------------------------------------
// Canonical bytes
// ---------------------------------------------------------------------------
std::vector<std::uint8_t> ParameterStore::canonical_bytes(const ParamRecord& rec) {
    std::vector<std::uint8_t> out;
    out.reserve(64 + rec.id.size() + rec.author.size());
    put_string(out, rec.id);
    serialize_value(out, rec.value);
    put_u<std::uint64_t>(out, rec.version);
    put_u<std::uint64_t>(out, rec.timestamp_ns);
    put_string(out, rec.author);
    // Signature deliberately NOT included — these bytes are what get
    // signed.
    return out;
}

std::vector<std::uint8_t> ParameterStore::store_canonical_bytes() const {
    std::vector<std::uint8_t> out;
    put_u<std::uint32_t>(out, kMagic);
    put_u<std::uint32_t>(out, kFormatVersion);
    put_u<std::uint64_t>(out, store_version_);
    put_u<std::uint32_t>(out, static_cast<std::uint32_t>(records_.size()));
    for (auto const& [_, rec] : records_) {
        auto rec_bytes = canonical_bytes(rec);
        put_u<std::uint32_t>(out, static_cast<std::uint32_t>(rec_bytes.size()));
        out.insert(out.end(), rec_bytes.begin(), rec_bytes.end());
    }
    return out;
}

// ---------------------------------------------------------------------------
// save_to_bytes / load_from_bytes
//
// Disk layout:
//   u32 magic
//   u32 format_version
//   u64 store_version
//   u32 record_count
//   for each record:
//     u32  rec_len     (lets older readers skip unknown extensions)
//     bytes(canonical_bytes)
//     u8[64] signature
//   u8[64] store_signature
// ---------------------------------------------------------------------------
std::vector<std::uint8_t> ParameterStore::save_to_bytes() const {
    std::vector<std::uint8_t> out;
    put_u<std::uint32_t>(out, kMagic);
    put_u<std::uint32_t>(out, kFormatVersion);
    put_u<std::uint64_t>(out, store_version_);
    put_u<std::uint32_t>(out, static_cast<std::uint32_t>(records_.size()));
    for (auto const& [_, rec] : records_) {
        auto rec_bytes = canonical_bytes(rec);
        put_u<std::uint32_t>(out, static_cast<std::uint32_t>(rec_bytes.size()));
        out.insert(out.end(), rec_bytes.begin(), rec_bytes.end());
        put_bytes(out, rec.signature.data(), rec.signature.size());
    }
    put_bytes(out, store_signature_.data(), store_signature_.size());
    return out;
}

ParameterStore ParameterStore::load_from_bytes(const std::vector<std::uint8_t>& blob) {
    if (blob.size() < 16) {
        JIHAD_THROW_OR_TRAP(ParameterStoreError("ParameterStore: blob too small for header"));
    }
    std::size_t cursor = 0;
    auto const* data = blob.data();
    auto const size = blob.size();

    auto magic = read_u<std::uint32_t>(data, size, cursor);
    if (magic != kMagic) {
        JIHAD_THROW_OR_TRAP(ParameterStoreError("ParameterStore: bad magic in blob"));
    }
    auto format_version = read_u<std::uint32_t>(data, size, cursor);
    if (format_version != kFormatVersion) {
        JIHAD_THROW_OR_TRAP(ParameterStoreError(
            "ParameterStore: unsupported format version " +
            std::to_string(format_version)));
    }
    auto store_version = read_u<std::uint64_t>(data, size, cursor);
    auto count = read_u<std::uint32_t>(data, size, cursor);

    ParameterStore out;
    out.store_version_ = store_version;
    for (std::uint32_t i = 0; i < count; ++i) {
        auto rec_len = read_u<std::uint32_t>(data, size, cursor);
        auto rec_start = cursor;
        if (cursor + rec_len > size) {
            JIHAD_THROW_OR_TRAP(ParameterStoreError("ParameterStore: truncated record body"));
        }
        ParamRecord rec;
        rec.id = read_string(data, size, cursor);
        rec.value = deserialize_value(data, size, cursor);
        rec.version = read_u<std::uint64_t>(data, size, cursor);
        rec.timestamp_ns = read_u<std::uint64_t>(data, size, cursor);
        rec.author = read_string(data, size, cursor);
        if (cursor != rec_start + rec_len) {
            JIHAD_THROW_OR_TRAP(ParameterStoreError(
                "ParameterStore: record body length mismatch (id=" + rec.id + ")"));
        }
        read_bytes(data, size, cursor, rec.signature.data(), rec.signature.size());
        out.records_.emplace(rec.id, std::move(rec));
    }
    read_bytes(data, size, cursor, out.store_signature_.data(),
                out.store_signature_.size());
    if (cursor != size) {
        JIHAD_THROW_OR_TRAP(ParameterStoreError("ParameterStore: trailing bytes after store signature"));
    }
    return out;
}

void ParameterStore::save_to_path(const std::string& path) const {
    auto bytes = save_to_bytes();
    // Atomic write: write to ``<path>.tmp`` then rename. Avoids leaving a
    // half-written blob on power loss.
    std::filesystem::path target(path);
    std::filesystem::path temp = target;
    temp += ".tmp";
    {
        std::ofstream f(temp, std::ios::binary | std::ios::trunc);
        if (!f) {
            JIHAD_THROW_OR_TRAP(ParameterStoreError("ParameterStore: cannot open " + temp.string()));
        }
        f.write(reinterpret_cast<const char*>(bytes.data()),
                static_cast<std::streamsize>(bytes.size()));
        if (!f) {
            JIHAD_THROW_OR_TRAP(ParameterStoreError("ParameterStore: write failed " + temp.string()));
        }
    }
    std::error_code ec;
    std::filesystem::rename(temp, target, ec);
    if (ec) {
        JIHAD_THROW_OR_TRAP(ParameterStoreError(
            "ParameterStore: rename failed (" + ec.message() + ")"));
    }
}

ParameterStore ParameterStore::load_from_path(const std::string& path) {
    std::ifstream f(path, std::ios::binary);
    if (!f) {
        JIHAD_THROW_OR_TRAP(ParameterStoreError("ParameterStore: cannot open " + path));
    }
    f.seekg(0, std::ios::end);
    auto size = f.tellg();
    if (size < 0) {
        JIHAD_THROW_OR_TRAP(ParameterStoreError("ParameterStore: tellg failed " + path));
    }
    f.seekg(0, std::ios::beg);
    std::vector<std::uint8_t> blob(static_cast<std::size_t>(size));
    f.read(reinterpret_cast<char*>(blob.data()), size);
    if (!f) {
        JIHAD_THROW_OR_TRAP(ParameterStoreError("ParameterStore: read failed " + path));
    }
    return load_from_bytes(blob);
}

}  // namespace jihad::parameters
