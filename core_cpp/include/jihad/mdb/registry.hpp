// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

//
// JIHAD — Mission Database (MDB) C++ runtime registry.
//
// Wraps the codegen-frozen ``parameters_generated.hpp`` catalog with a
// friendly, throwing API for runtime consumers (telemetry pipeline,
// command verifier, MCAP archive, board sensor mapping).
//
// Phase: R3.15.3 — C++ MdbRegistry runtime.
// @req SR-MDB-001 single source of truth (mirrors Python)
// @req SR-MDB-004 out-of-range values rejected at ingestion
// @req SR-MDB-006 C++ ↔ Python catalog parity
#pragma once

#include <cstdint>
#include <stdexcept>
#include <string_view>
#include <vector>

#include "jihad/mdb/parameters_generated.hpp"

namespace jihad::mdb {

// ---------------------------------------------------------------------------
// Public namespace re-export of the codegen structs (ergonomic aliases).
// ---------------------------------------------------------------------------
using ParameterMeta = generated::ParameterMeta;
using CommandMeta   = generated::CommandMeta;
using ComponentMeta = generated::ComponentMeta;  // R3.15.7-ext-2

/// Thrown when a value or command argument fails MDB validation.
class MdbValidationError : public std::runtime_error {
public:
    using std::runtime_error::runtime_error;
};

/// Thrown when a parameter / command name is not in the catalog.
class MdbLookupError : public std::runtime_error {
public:
    using std::runtime_error::runtime_error;
};

/// Read-only singleton view over the codegen-frozen MDB catalog.
///
/// The underlying data is `inline constexpr` (zero allocations, zero
/// copies). The registry just provides:
///   * friendlier name resolution with throwing accessors,
///   * enumeration helpers (all names, names per category, all categories),
///   * range validation for numeric parameters.
///
/// Thread-safe by construction (immutable, all methods const).
class MdbRegistry {
public:
    /// Singleton accessor. Returns a process-wide registry.
    static MdbRegistry const& instance();

    // ---- Schema identification ---------------------------------------------
    std::string_view schema_sha256() const noexcept;
    int schema_major() const noexcept;
    int schema_minor() const noexcept;
    int schema_patch() const noexcept;

    // ---- Parameter access --------------------------------------------------
    bool has_parameter(std::string_view name) const noexcept;

    /// Look up a parameter by name. Returns nullptr if not found.
    ParameterMeta const* find_parameter(std::string_view name) const noexcept;

    /// Look up a parameter by name. Throws MdbLookupError if not found.
    ParameterMeta const& get_parameter(std::string_view name) const;

    std::size_t parameter_count() const noexcept;

    /// Sorted list of all parameter names.
    std::vector<std::string_view> parameter_names() const;

    /// Sorted list of parameter names in a given category.
    /// Returns an empty vector if the category has no members.
    std::vector<std::string_view> parameter_names_in_category(std::string_view category) const;

    /// Sorted distinct list of category strings.
    std::vector<std::string_view> categories() const;

    // ---- Validation --------------------------------------------------------
    /// True when ``value`` falls within the parameter's declared range.
    /// False when name unknown, parameter has no range, or value out-of-range.
    bool is_in_range(std::string_view name, double value) const noexcept;

    /// Validate a floating-point value against the declared range.
    /// Throws MdbLookupError if name is unknown, MdbValidationError on
    /// type mismatch (parameter is non-numeric) or range violation.
    void validate_double(std::string_view name, double value) const;

    /// Validate an integer value. Same throw contract as validate_double.
    /// Integer-typed parameters accept the value as-is; double-typed
    /// parameters accept any int64 (cast to double for the range check).
    void validate_int(std::string_view name, std::int64_t value) const;

    // ---- Commands ----------------------------------------------------------
    bool has_command(std::string_view name) const noexcept;
    CommandMeta const* find_command(std::string_view name) const noexcept;
    CommandMeta const& get_command(std::string_view name) const;
    std::size_t command_count() const noexcept;
    std::vector<std::string_view> command_names() const;

    // ---- Components (R3.15.7-ext-2 — board hardware slot catalog) ----------
    /// True iff a component with this id exists in the catalog.
    bool has_component(std::string_view id) const noexcept;

    /// Look up a component by id. Returns nullptr if not found.
    ComponentMeta const* find_component(std::string_view id) const noexcept;

    /// Look up a component by id. Throws MdbLookupError if not found.
    ComponentMeta const& get_component(std::string_view id) const;

    /// Total number of components in the catalog.
    std::size_t component_count() const noexcept;

    /// Sorted list of all component ids.
    std::vector<std::string_view> component_ids() const;

    /// Sorted list of component ids matching a kind ('imu', 'servo', ...).
    /// Returns an empty vector if the kind has no members.
    std::vector<std::string_view> component_ids_by_kind(std::string_view kind) const;

    /// R3.15.7-ext-3 — SR identifiers attached to a component in MDB.
    /// Throws :c:`MdbLookupError` if the component id is unknown.
    /// Returns an empty span for components whose MDB entry has no refs.
    std::vector<std::string_view> component_srs_refs(std::string_view id) const;

    /// R3.15.7-ext-3 (B) — verify a BSP slot list against the MDB.
    ///
    /// Returns the subset of ``slot_ids`` that have **no** matching
    /// component in MDB (i.e. orphan slots that should fail the build).
    /// An empty result means the BSP and MDB are consistent.
    ///
    /// Designed for component-slot lists supplied by a board integration.
    /// Peripheral slots (spi, gpio, ...) must not be included, so they cannot
    /// trip this catalog-consistency check.
    std::vector<std::string_view> verify_bsp(
        std::vector<std::string_view> const& slot_ids) const;

private:
    MdbRegistry() = default;
};

}  // namespace jihad::mdb
