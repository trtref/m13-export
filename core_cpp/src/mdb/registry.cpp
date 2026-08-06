// SPDX-License-Identifier: Apache-2.0
//
// JIHAD — MdbRegistry implementation (R3.15.3).
//
// All data lives in the codegen-frozen kParameters / kCommands arrays
// (constexpr in parameters_generated.hpp). This translation unit only
// adds the wrapper logic.
#include "jihad/common/no_exceptions.hpp"
#include "jihad/mdb/registry.hpp"
//
// CATEGORY: flight_essential

#include <algorithm>
#include <set>
#include <string>

namespace jihad::mdb {

namespace gen = ::jihad::mdb::generated;

// ---------------------------------------------------------------------------
// Singleton
// ---------------------------------------------------------------------------
MdbRegistry const& MdbRegistry::instance() {
    static MdbRegistry const k_instance;
    return k_instance;
}

// ---------------------------------------------------------------------------
// Schema identification
// ---------------------------------------------------------------------------
std::string_view MdbRegistry::schema_sha256() const noexcept {
    return gen::kSchemaSha256;
}
int MdbRegistry::schema_major() const noexcept { return gen::kSchemaMajor; }
int MdbRegistry::schema_minor() const noexcept { return gen::kSchemaMinor; }
int MdbRegistry::schema_patch() const noexcept { return gen::kSchemaPatch; }

// ---------------------------------------------------------------------------
// Parameter access
// ---------------------------------------------------------------------------
bool MdbRegistry::has_parameter(std::string_view name) const noexcept {
    return gen::find_parameter(name) != nullptr;
}

ParameterMeta const* MdbRegistry::find_parameter(std::string_view name) const noexcept {
    return gen::find_parameter(name);
}

ParameterMeta const& MdbRegistry::get_parameter(std::string_view name) const {
    auto const* p = gen::find_parameter(name);
    if (p == nullptr) {
        JIHAD_THROW_OR_TRAP(MdbLookupError("unknown MDB parameter: " + std::string(name)));
    }
    return *p;
}

std::size_t MdbRegistry::parameter_count() const noexcept {
    return gen::kParameterCount;
}

std::vector<std::string_view> MdbRegistry::parameter_names() const {
    std::vector<std::string_view> out;
    out.reserve(gen::kParameterCount);
    for (auto const& p : gen::kParameters) {
        out.push_back(p.name);
    }
    // The generated array is already sorted by name (codegen emits in sorted
    // order). We keep std::sort defensive in case future generators change
    // emission order — cheap on ~50 elements.
    std::sort(out.begin(), out.end());
    return out;
}

std::vector<std::string_view> MdbRegistry::parameter_names_in_category(
        std::string_view category) const {
    std::vector<std::string_view> out;
    for (auto const& p : gen::kParameters) {
        if (p.category == category) {
            out.push_back(p.name);
        }
    }
    std::sort(out.begin(), out.end());
    return out;
}

std::vector<std::string_view> MdbRegistry::categories() const {
    std::set<std::string_view> uniq;
    for (auto const& p : gen::kParameters) {
        if (!p.category.empty()) {
            uniq.insert(p.category);
        }
    }
    return {uniq.begin(), uniq.end()};  // already sorted by std::set
}

// ---------------------------------------------------------------------------
// Validation
// ---------------------------------------------------------------------------
namespace {

bool is_numeric_type(std::string_view t) noexcept {
    return t == "double" || t == "float" ||
           t == "int32"  || t == "int64" ||
           t == "uint32" || t == "uint64";
}

}  // namespace

bool MdbRegistry::is_in_range(std::string_view name, double value) const noexcept {
    auto const* p = gen::find_parameter(name);
    if (p == nullptr || !p->has_range) return false;
    return value >= p->range_min && value <= p->range_max;
}

void MdbRegistry::validate_double(std::string_view name, double value) const {
    auto const& p = get_parameter(name);  // throws MdbLookupError
    if (!is_numeric_type(p.type)) {
        JIHAD_THROW_OR_TRAP(MdbValidationError(
            "parameter '" + std::string(name) + "' has non-numeric type '" +
            std::string(p.type) + "'; cannot validate as double"));
    }
    if (p.has_range && (value < p.range_min || value > p.range_max)) {
        JIHAD_THROW_OR_TRAP(MdbValidationError(
            "parameter '" + std::string(name) +
            "' value out of range (unit=" + std::string(p.unit) + ")"));
    }
}

void MdbRegistry::validate_int(std::string_view name, std::int64_t value) const {
    auto const& p = get_parameter(name);  // throws MdbLookupError
    if (!is_numeric_type(p.type)) {
        JIHAD_THROW_OR_TRAP(MdbValidationError(
            "parameter '" + std::string(name) + "' has non-numeric type '" +
            std::string(p.type) + "'; cannot validate as int"));
    }
    double const v = static_cast<double>(value);
    if (p.has_range && (v < p.range_min || v > p.range_max)) {
        JIHAD_THROW_OR_TRAP(MdbValidationError(
            "parameter '" + std::string(name) +
            "' value out of range (unit=" + std::string(p.unit) + ")"));
    }
}

// ---------------------------------------------------------------------------
// Commands
// ---------------------------------------------------------------------------
namespace {

generated::CommandMeta const* find_command_impl(std::string_view name) noexcept {
    for (auto const& c : gen::kCommands) {
        if (c.name == name) return &c;
    }
    return nullptr;
}

}  // namespace

bool MdbRegistry::has_command(std::string_view name) const noexcept {
    return find_command_impl(name) != nullptr;
}

CommandMeta const* MdbRegistry::find_command(std::string_view name) const noexcept {
    return find_command_impl(name);
}

CommandMeta const& MdbRegistry::get_command(std::string_view name) const {
    auto const* c = find_command_impl(name);
    if (c == nullptr) {
        JIHAD_THROW_OR_TRAP(MdbLookupError("unknown MDB command: " + std::string(name)));
    }
    return *c;
}

std::size_t MdbRegistry::command_count() const noexcept {
    return gen::kCommandCount;
}

std::vector<std::string_view> MdbRegistry::command_names() const {
    std::vector<std::string_view> out;
    out.reserve(gen::kCommandCount);
    for (auto const& c : gen::kCommands) {
        out.push_back(c.name);
    }
    std::sort(out.begin(), out.end());
    return out;
}

// ---------------------------------------------------------------------------
// Components (R3.15.7-ext-2)
// ---------------------------------------------------------------------------
bool MdbRegistry::has_component(std::string_view id) const noexcept {
    return gen::find_component(id) != nullptr;
}

ComponentMeta const* MdbRegistry::find_component(std::string_view id) const noexcept {
    return gen::find_component(id);
}

ComponentMeta const& MdbRegistry::get_component(std::string_view id) const {
    auto const* c = gen::find_component(id);
    if (c == nullptr) {
        JIHAD_THROW_OR_TRAP(MdbLookupError("unknown MDB component: " + std::string(id)));
    }
    return *c;
}

std::size_t MdbRegistry::component_count() const noexcept {
    return gen::kComponentCount;
}

std::vector<std::string_view> MdbRegistry::component_ids() const {
    std::vector<std::string_view> out;
    out.reserve(gen::kComponentCount);
    for (auto const& c : gen::kComponents) {
        out.push_back(c.id);
    }
    // Codegen emits in sorted order; defensive sort is cheap on ~16 elements.
    std::sort(out.begin(), out.end());
    return out;
}

std::vector<std::string_view> MdbRegistry::component_ids_by_kind(
        std::string_view kind) const {
    std::vector<std::string_view> out;
    for (auto const& c : gen::kComponents) {
        if (c.kind == kind) {
            out.push_back(c.id);
        }
    }
    std::sort(out.begin(), out.end());
    return out;
}

std::vector<std::string_view> MdbRegistry::component_srs_refs(
        std::string_view id) const {
    auto const& c = get_component(id);  // throws MdbLookupError
    std::vector<std::string_view> out;
    out.reserve(c.srs_refs_count);
    for (std::size_t i = 0; i < c.srs_refs_count; ++i) {
        out.push_back(gen::kSrsRefs[c.srs_refs_offset + i]);
    }
    return out;
}

std::vector<std::string_view> MdbRegistry::verify_bsp(
        std::vector<std::string_view> const& slot_ids) const {
    std::vector<std::string_view> orphans;
    for (auto const& sid : slot_ids) {
        if (gen::find_component(sid) == nullptr) {
            orphans.push_back(sid);
        }
    }
    return orphans;
}

}  // namespace jihad::mdb
