// SPDX-License-Identifier: Apache-2.0
// @req SR-GNC-007
// CATEGORY: flight_essential

// jihad/gnc/registry.hpp — Algorithm pluginization framework (R3.2).
//
// Provides a type-safe, self-registering algorithm registry. Each algorithm
// class registers itself at static-init time via JIHAD_REGISTER_* macros.
// The registry is queryable from Python (pybind11) and the UI discovers
// algorithms dynamically via /api/algorithms/list?kind=guidance.
//
// Rule #3 (Pluginization): NO hardcoded if-else for algorithm selection.
// All discovery flows through this registry.

#pragma once

#include "jihad/common/no_exceptions.hpp"
#include "jihad/gnc/types.hpp"

#include <functional>
#include <memory>
#include <optional>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <vector>

// std::mutex exists only when the C++ runtime has thread support
// (__STDCPP_THREADS__ — gthreads on GCC). Bare-metal arm-none-eabi has
// exceptions but NO gthreads, so gating on __cpp_exceptions alone broke
// the ARM cross-compile (J-AUDIT-GREEN 2026-07-04). Single-threaded
// targets get the no-op lock — correct: registration happens once at
// boot, before the scheduler starts.
#if defined(__cpp_exceptions) && __cpp_exceptions && defined(__STDCPP_THREADS__)
#include <mutex>
#endif

#include <nlohmann/json.hpp>

namespace jihad::gnc {

namespace detail {

#if defined(__cpp_exceptions) && __cpp_exceptions && defined(__STDCPP_THREADS__)
using RegistryMutex = std::mutex;
using RegistryLock = std::lock_guard<std::mutex>;
#else
class RegistryMutex {
   public:
    void lock() noexcept {}
    void unlock() noexcept {}
};

class RegistryLock {
   public:
    explicit RegistryLock(RegistryMutex& mu) noexcept : mu_(mu) {
        mu_.lock();
    }
    ~RegistryLock() { mu_.unlock(); }

    RegistryLock(const RegistryLock&) = delete;
    RegistryLock& operator=(const RegistryLock&) = delete;

   private:
    RegistryMutex& mu_;
};
#endif

}  // namespace detail

// ---------------------------------------------------------------------------
// DAL + Availability enums
// ---------------------------------------------------------------------------

// CLOSED-ENUM (Rule #24): adding DalLevel requires:
//   - dal_level_str() below + 32 usage sites across registry + gnc_factories
//   - DAL A reviewer pass (DAL classification = certification decision)
// Rationale: DO-178C defines exactly 4 levels (A/B/C/D); no extension expected.
enum class DalLevel { A, B, C, D };

inline const char* dal_level_str(DalLevel d) noexcept {
    switch (d) {
        case DalLevel::A: return "A";
        case DalLevel::B: return "B";
        case DalLevel::C: return "C";
        case DalLevel::D: return "D";
    }
    return "?";
}

// CLOSED-ENUM (Rule #24): adding AvailabilityStatus requires:
//   - availability_str() below + 32 usage sites across registry + UI badges
//   - DAL C reviewer pass (algorithm lifecycle gating)
// Rationale: 4 states (Available/Beta/Experimental/Deprecated) cover full lifecycle.
enum class AvailabilityStatus {
    Available,
    Beta,
    Experimental,
    Deprecated
};

inline const char* availability_str(AvailabilityStatus s) noexcept {
    switch (s) {
        case AvailabilityStatus::Available:    return "available";
        case AvailabilityStatus::Beta:         return "beta";
        case AvailabilityStatus::Experimental: return "experimental";
        case AvailabilityStatus::Deprecated:   return "deprecated";
    }
    return "?";
}

// ---------------------------------------------------------------------------
// AlgorithmMetadata — describes one registered algorithm
// ---------------------------------------------------------------------------

struct AlgorithmMetadata {
    std::string id;
    std::string display_name;
    std::string description;
    std::string reference;                        // book/paper citation
    DalLevel dal = DalLevel::B;
    AvailabilityStatus availability = AvailabilityStatus::Available;
    std::vector<std::string> required_capabilities;  // e.g. {"seeker", "tvc"}
    std::vector<std::string> applicable_phases;      // e.g. {"boost", "terminal"}
    // J-LAUNCH-MODE-SSOT — launch modes (ground/air/ship) a LAUNCHER archetype
    // is physically valid in. This is the SINGLE SOURCE OF TRUTH for the Stage
    // 2.3 mode→archetype picker (web reads it from /api/launchers instead of
    // hand-maintaining a parallel map). Empty for non-launcher algorithms
    // (controllers / estimators / guidance laws) — it is launcher-specific
    // metadata carried on the shared registry struct exactly like
    // applicable_phases above (a generic registry bag where not every field
    // applies to every entry; unset members default-init to empty).
    std::vector<std::string> applicable_launch_modes;  // e.g. {"ground","ship"}
    nlohmann::json param_schema;                      // JSON Schema for config
    // Guidance-only law-level semantic contract. Non-guidance registries leave
    // these optionals empty and normative_quantities empty.  `domains` is the
    // union of every output a supported configuration may authoritatively
    // emit. Composition/reference describe the DEFAULT configured instance;
    // the macro records that exact default contract below. Runtime instances
    // resolve the possible union to their own exact GuidanceExecutionContract.
    // Lists are authoritative; legacy singular strings are derived.
    std::optional<GuidanceOutputDomain> guidance_output_domains;
    std::optional<GuidanceOutputComposition> guidance_output_composition;
    std::optional<GuidanceOutputDomain> guidance_reference_output_domain;
    std::optional<GuidanceReferenceRole> guidance_reference_role;
    std::vector<std::string> normative_quantities;
    std::optional<GuidanceOutputDomain> guidance_default_output_domains;
    std::optional<GuidanceOutputComposition> guidance_default_output_composition;
    std::optional<GuidanceOutputDomain> guidance_default_reference_output_domain;
    // Law-owned lifecycle and input requirements captured from the same
    // default C++ instance as the output contract.  These are intentionally
    // not hand-authored registry literals: the execution contract is the
    // single source of truth used by both preflight and flight runtime.
    std::optional<GuidanceReferenceEpoch> guidance_reference_epoch;
    std::optional<GuidancePreactivationPolicy> guidance_preactivation_policy;
    std::optional<GuidanceResetPolicy> guidance_reset_policy;
    std::optional<std::uint32_t> guidance_required_inputs;

    // Control-only compatibility metadata. `control_guidance_input_domains`
    // is the union accepted by supported configurations; the ordered vector
    // is the deterministic selection policy for equivalent alternatives.
    // The default field is populated from the actual default C++ instance by
    // JIHAD_REGISTER_CONTROL, preventing registry/runtime drift.
    std::optional<GuidanceOutputDomain> control_guidance_input_domains;
    std::vector<GuidanceOutputDomain> control_guidance_input_priority;
    std::optional<GuidanceOutputDomain>
        control_default_guidance_input_domains;
    std::optional<GuidanceOutputDomain>
        control_guidance_compound_input_domains;
    std::optional<GuidanceOutputDomain>
        control_default_guidance_compound_input_domains;

    static std::vector<std::string> output_domain_names(
        GuidanceOutputDomain domains) {
        std::vector<std::string> names;
        const auto add = [&](GuidanceOutputDomain domain, const char* name) {
            if (guidance_output_domain_contains(domains, domain)) {
                names.emplace_back(name);
            }
        };
        add(GuidanceOutputDomain::AccelerationNed, "acceleration_ned");
        add(GuidanceOutputDomain::AttitudeQuaternion, "attitude_quaternion");
        add(GuidanceOutputDomain::BodyRate, "body_rate");
        add(GuidanceOutputDomain::AngularAccelerationBody,
            "angular_acceleration_body");
        add(GuidanceOutputDomain::DirectFin, "direct_fin");
        add(GuidanceOutputDomain::AltitudeSetpoint, "altitude_setpoint");
        add(GuidanceOutputDomain::Thrust, "thrust");
        return names;
    }

    static std::string legacy_output_domain_name(GuidanceOutputDomain domains) {
        const std::vector<std::string> names = output_domain_names(domains);
        if (names.empty()) return "dynamic";
        std::string result;
        for (const std::string& name : names) {
            if (!result.empty()) result += "+";
            result += name;
        }
        return result;
    }

    static std::vector<std::string> output_priority_names(
        const std::vector<GuidanceOutputDomain>& priority) {
        std::vector<std::string> names;
        names.reserve(priority.size());
        for (const GuidanceOutputDomain domain : priority) {
            names.push_back(legacy_output_domain_name(domain));
        }
        return names;
    }

    static const char* reference_epoch_name(
        GuidanceReferenceEpoch epoch) noexcept {
        switch (epoch) {
            case GuidanceReferenceEpoch::MissionStart: return "mission_start";
            case GuidanceReferenceEpoch::Launch: return "launch";
            case GuidanceReferenceEpoch::SegmentEntry: return "segment_entry";
            case GuidanceReferenceEpoch::LawDefault: return "law_default";
        }
        return "unknown";
    }

    static const char* preactivation_policy_name(
        GuidancePreactivationPolicy policy) noexcept {
        switch (policy) {
            case GuidancePreactivationPolicy::None: return "none";
            case GuidancePreactivationPolicy::InitializeOnly:
                return "initialize_only";
            case GuidancePreactivationPolicy::FullStateEvolution:
                return "full_state_evolution";
            case GuidancePreactivationPolicy::LawDefault: return "law_default";
        }
        return "unknown";
    }

    static const char* reset_policy_name(GuidanceResetPolicy policy) noexcept {
        switch (policy) {
            case GuidanceResetPolicy::MissionStart: return "mission_start";
            case GuidanceResetPolicy::SegmentEntry: return "segment_entry";
            case GuidanceResetPolicy::LawDefault: return "law_default";
        }
        return "unknown";
    }

    static bool guidance_required_inputs_are_valid(
        std::uint32_t required_inputs) noexcept {
        constexpr std::uint32_t kKnownRequiredInputs =
            GuidanceInputNavigation | GuidanceInputTarget |
            GuidanceInputSeekerLosRate;
        return (required_inputs & GuidanceInputNavigation) != 0u &&
               (required_inputs & ~kKnownRequiredInputs) == 0u;
    }

    static std::vector<std::string> guidance_required_input_names(
        std::uint32_t required_inputs) {
        std::vector<std::string> names;
        if ((required_inputs & GuidanceInputNavigation) != 0u) {
            names.emplace_back("navigation");
        }
        if ((required_inputs & GuidanceInputTarget) != 0u) {
            names.emplace_back("target");
        }
        if ((required_inputs & GuidanceInputSeekerLosRate) != 0u) {
            names.emplace_back("seeker_los_rate");
        }
        return names;
    }

    bool control_contract_matches_default(
        const AutopilotGuidanceInputContract& contract) const noexcept {
        if (!control_guidance_input_domains.has_value() ||
            !control_guidance_compound_input_domains.has_value() ||
            !autopilot_guidance_input_contract_is_valid(contract) ||
            !guidance_output_domain_is_valid(
                *control_guidance_input_domains) ||
            !guidance_output_domain_is_subset(
                contract.accepted_domains,
                *control_guidance_input_domains) ||
            !guidance_output_domain_is_subset(
                contract.accepted_compound_domains,
                *control_guidance_compound_input_domains) ||
            control_guidance_input_priority.size() >
                kMaxGuidanceInputPriority) {
            return false;
        }

        GuidanceOutputDomain possible_priority_union =
            GuidanceOutputDomain::Dynamic;
        std::size_t default_priority_index = 0u;
        for (const GuidanceOutputDomain domain :
             control_guidance_input_priority) {
            if (guidance_output_domain_count(domain) != 1u ||
                !guidance_output_domain_is_subset(
                    domain, *control_guidance_input_domains) ||
                guidance_output_domain_contains(possible_priority_union,
                                                domain)) {
                return false;
            }
            possible_priority_union = possible_priority_union | domain;
            if (guidance_output_domain_contains(contract.accepted_domains,
                                                domain)) {
                if (default_priority_index >=
                        contract.alternative_priority_count ||
                    contract.alternative_priority[default_priority_index] !=
                        domain) {
                    return false;
                }
                ++default_priority_index;
            }
        }
        return possible_priority_union == *control_guidance_input_domains &&
               default_priority_index ==
                   contract.alternative_priority_count;
    }

    nlohmann::json to_json() const {
        nlohmann::json result{
            {"id", id},
            {"display_name", display_name},
            {"description", description},
            {"reference", reference},
            {"dal", dal_level_str(dal)},
            {"availability", availability_str(availability)},
            {"required_capabilities", required_capabilities},
            {"applicable_phases", applicable_phases},
            {"applicable_launch_modes", applicable_launch_modes},
            {"param_schema", param_schema},
            {"guidance_output_domains", guidance_output_domains.has_value()
                 ? nlohmann::json(output_domain_names(*guidance_output_domains))
                 : nlohmann::json::array()},
            {"guidance_output_domain", guidance_output_domains.has_value()
                 ? nlohmann::json(legacy_output_domain_name(*guidance_output_domains))
                 : nlohmann::json(nullptr)},
            {"guidance_possible_output_domains",
             guidance_output_domains.has_value()
                 ? nlohmann::json(output_domain_names(*guidance_output_domains))
                 : nlohmann::json::array()},
            {"guidance_possible_output_domain",
             guidance_output_domains.has_value()
                 ? nlohmann::json(legacy_output_domain_name(
                       *guidance_output_domains))
                 : nlohmann::json(nullptr)},
            {"guidance_output_composition",
             guidance_output_composition.has_value()
                 ? nlohmann::json(guidance_output_composition_name(
                       *guidance_output_composition))
                 : nlohmann::json(nullptr)},
            {"guidance_default_output_domains",
             guidance_default_output_domains.has_value()
                 ? nlohmann::json(output_domain_names(
                       *guidance_default_output_domains))
                 : nlohmann::json::array()},
            {"guidance_default_output_domain",
             guidance_default_output_domains.has_value()
                 ? nlohmann::json(legacy_output_domain_name(
                       *guidance_default_output_domains))
                 : nlohmann::json(nullptr)},
            {"guidance_default_output_composition",
             guidance_default_output_composition.has_value()
                 ? nlohmann::json(guidance_output_composition_name(
                       *guidance_default_output_composition))
                 : nlohmann::json(nullptr)},
            {"guidance_reference_output_domain",
             guidance_reference_output_domain.has_value()
                 ? nlohmann::json(legacy_output_domain_name(
                       *guidance_reference_output_domain))
                 : nlohmann::json(nullptr)},
            {"guidance_reference_output_domains",
             guidance_reference_output_domain.has_value()
                 ? nlohmann::json(output_domain_names(
                       *guidance_reference_output_domain))
                 : nlohmann::json::array()},
            {"guidance_default_reference_output_domains",
             guidance_default_reference_output_domain.has_value()
                 ? nlohmann::json(output_domain_names(
                       *guidance_default_reference_output_domain))
                 : nlohmann::json::array()},
            {"guidance_default_reference_output_domain",
             guidance_default_reference_output_domain.has_value()
                 ? nlohmann::json(legacy_output_domain_name(
                       *guidance_default_reference_output_domain))
                 : nlohmann::json(nullptr)},
            {"guidance_reference_role", guidance_reference_role.has_value()
                 ? nlohmann::json(guidance_reference_role_name(
                       *guidance_reference_role))
                 : nlohmann::json(nullptr)},
            {"guidance_reference_epoch", guidance_reference_epoch.has_value()
                 ? nlohmann::json(reference_epoch_name(
                       *guidance_reference_epoch))
                 : nlohmann::json(nullptr)},
            {"guidance_preactivation_policy",
             guidance_preactivation_policy.has_value()
                 ? nlohmann::json(preactivation_policy_name(
                       *guidance_preactivation_policy))
                 : nlohmann::json(nullptr)},
            {"guidance_reset_policy", guidance_reset_policy.has_value()
                 ? nlohmann::json(reset_policy_name(*guidance_reset_policy))
                 : nlohmann::json(nullptr)},
            {"guidance_required_inputs", guidance_required_inputs.has_value()
                 ? nlohmann::json(guidance_required_input_names(
                       *guidance_required_inputs))
                 : nlohmann::json::array()},
            {"normative_quantities", normative_quantities},
            {"control_guidance_input_domains",
             control_guidance_input_domains.has_value()
                 ? nlohmann::json(output_domain_names(
                       *control_guidance_input_domains))
                 : nlohmann::json::array()},
            {"control_guidance_input_domain",
             control_guidance_input_domains.has_value()
                 ? nlohmann::json(legacy_output_domain_name(
                       *control_guidance_input_domains))
                 : nlohmann::json(nullptr)},
            {"control_guidance_input_priority",
             output_priority_names(control_guidance_input_priority)},
            {"control_default_guidance_input_domains",
             control_default_guidance_input_domains.has_value()
                 ? nlohmann::json(output_domain_names(
                       *control_default_guidance_input_domains))
                 : nlohmann::json::array()},
            {"control_default_guidance_input_domain",
             control_default_guidance_input_domains.has_value()
                 ? nlohmann::json(legacy_output_domain_name(
                       *control_default_guidance_input_domains))
                 : nlohmann::json(nullptr)},
            {"control_guidance_compound_input_domains",
             control_guidance_compound_input_domains.has_value()
                 ? nlohmann::json(output_domain_names(
                       *control_guidance_compound_input_domains))
                 : nlohmann::json::array()},
            {"control_default_guidance_compound_input_domains",
             control_default_guidance_compound_input_domains.has_value()
                 ? nlohmann::json(output_domain_names(
                       *control_default_guidance_compound_input_domains))
                 : nlohmann::json::array()}
        };
        return result;
    }
};

// ---------------------------------------------------------------------------
// AlgorithmRegistry<Base> — thread-safe, self-registering registry
// ---------------------------------------------------------------------------

template <typename Base>
class AlgorithmRegistry {
   public:
    using Factory = std::function<std::unique_ptr<Base>(const nlohmann::json&)>;

    struct Entry {
        AlgorithmMetadata meta;
        Factory factory;
    };

    // Register an algorithm. Throws if id already registered.
    void register_algorithm(const std::string& id,
                            const AlgorithmMetadata& meta,
                            Factory factory) {
        detail::RegistryLock lock(mu_);
        if (entries_.count(id)) {
            JIHAD_THROW_OR_TRAP(std::runtime_error(
                "AlgorithmRegistry: duplicate id '" + id + "'"));
        }
        entries_[id] = Entry{meta, std::move(factory)};
        order_.push_back(id);
    }

    // Create an instance by id. Throws on unknown id.
    std::unique_ptr<Base> create(const std::string& id,
                                  const nlohmann::json& config = {}) const {
        detail::RegistryLock lock(mu_);
        auto it = entries_.find(id);
        if (it == entries_.end()) {
            JIHAD_THROW_OR_TRAP(std::runtime_error(
                "AlgorithmRegistry: unknown id '" + id + "'"));
        }
        return it->second.factory(config);
    }

    // List all registered algorithms (insertion order).
    std::vector<AlgorithmMetadata> list() const {
        detail::RegistryLock lock(mu_);
        std::vector<AlgorithmMetadata> result;
        result.reserve(order_.size());
        for (const auto& id : order_) {
            result.push_back(entries_.at(id).meta);
        }
        return result;
    }

    // Check if an id is registered.
    bool has(const std::string& id) const {
        detail::RegistryLock lock(mu_);
        return entries_.count(id) > 0;
    }

    // Get param_schema for a given id.
    nlohmann::json get_schema(const std::string& id) const {
        detail::RegistryLock lock(mu_);
        auto it = entries_.find(id);
        if (it == entries_.end()) {
            JIHAD_THROW_OR_TRAP(std::runtime_error(
                "AlgorithmRegistry: unknown id '" + id + "'"));
        }
        return it->second.meta.param_schema;
    }

    // Number of registered algorithms.
    std::size_t size() const {
        detail::RegistryLock lock(mu_);
        return entries_.size();
    }

    // Filter by capabilities — returns only algorithms whose
    // required_capabilities are ALL present in the provided set.
    std::vector<AlgorithmMetadata> filter_by_capabilities(
        const std::vector<std::string>& available_caps) const {
        detail::RegistryLock lock(mu_);
        std::vector<AlgorithmMetadata> result;
        for (const auto& id : order_) {
            const auto& meta = entries_.at(id).meta;
            bool ok = true;
            for (const auto& req : meta.required_capabilities) {
                bool found = false;
                for (const auto& cap : available_caps) {
                    if (cap == req) { found = true; break; }
                }
                if (!found) { ok = false; break; }
            }
            if (ok) result.push_back(meta);
        }
        return result;
    }

   private:
    mutable detail::RegistryMutex mu_;
    std::unordered_map<std::string, Entry> entries_;
    std::vector<std::string> order_;  // insertion order
};

// ---------------------------------------------------------------------------
// Global registry singletons — one per GNC layer
// ---------------------------------------------------------------------------

// Forward declarations of base classes (defined in their own headers)
class GuidanceLaw;
class AutopilotBackend;
class NavigationBackend;
class ActuatorAllocator;

AlgorithmRegistry<GuidanceLaw>&      guidance_registry();
AlgorithmRegistry<AutopilotBackend>& control_registry();
AlgorithmRegistry<NavigationBackend>& navigation_registry();
AlgorithmRegistry<ActuatorAllocator>& allocation_registry();

// Call this once from the pybind11 module init to ensure the static-init
// registrations in algorithm_registrations.cpp are not dead-stripped.
void force_link_algorithm_registrations();

// J-AUDIT-GREEN (2026-07-04) — same anchor trick for the design-only
// `truth` / `noisy` oracle registrations that live in truth_navigation.cpp
// (jihad_core_design). Host consumers (pybind module, registry tests) call
// BOTH anchors; the flight archive links neither this TU nor the oracles.
void force_link_truth_navigation_registrations();

// ---------------------------------------------------------------------------
// Auto-registration macros
// ---------------------------------------------------------------------------
// Usage:
//   JIHAD_REGISTER_GUIDANCE(PNGuidance, "pn",
//       .display_name = "Proportional Navigation",
//       .dal = DalLevel::B, ...);
//
// The macro creates a static bool whose initializer calls register_algorithm.
// The designated-initializer-like syntax works via aggregate init of
// AlgorithmMetadata (C++17 aggregate, all fields have defaults).

// Counter-based unique name to avoid issues with namespaced class names.
#define JIHAD_REG_CAT2_(a, b) a##b
#define JIHAD_REG_CAT_(a, b) JIHAD_REG_CAT2_(a, b)
#define JIHAD_REG_UID_(prefix) JIHAD_REG_CAT_(prefix, __COUNTER__)

#if defined(__GNUC__) || defined(__clang__)
  #define JIHAD_REG_DIAG_PUSH_ _Pragma("GCC diagnostic push")
  #define JIHAD_REG_DIAG_POP_ _Pragma("GCC diagnostic pop")
  #define JIHAD_REG_DIAG_IGNORE_DESIGNATORS_ \
      _Pragma("GCC diagnostic ignored \"-Wpedantic\"")
  #define JIHAD_REG_DIAG_IGNORE_MISSING_INITIALIZERS_ \
      _Pragma("GCC diagnostic ignored \"-Wmissing-field-initializers\"")
#else
  #define JIHAD_REG_DIAG_PUSH_
  #define JIHAD_REG_DIAG_POP_
  #define JIHAD_REG_DIAG_IGNORE_DESIGNATORS_
  #define JIHAD_REG_DIAG_IGNORE_MISSING_INITIALIZERS_
#endif

// The factory lambdas accept ``cfg`` for interface uniformity (every
// registered algorithm sees the same signature) but the default
// JIHAD_REGISTER_* path constructs the algorithm from defaults and does
// not consume the config. The ``[[maybe_unused]]`` attribute (C++17) is
// the standard way to silence the unused-parameter warning — it
// replaces the legacy ``(void)cfg;`` C-style discard so the macros are
// AGENTS.md Rule #28 type-safety compliant (no C-style casts in
// headers) and Rule #44 unused-code clean.
#define JIHAD_REGISTER_GUIDANCE(Class, id_str, ...)                         \
    static const bool JIHAD_REG_UID_(_jihad_reg_g_) = [] {                  \
        JIHAD_REG_DIAG_PUSH_                                                 \
        JIHAD_REG_DIAG_IGNORE_DESIGNATORS_                                   \
        JIHAD_REG_DIAG_IGNORE_MISSING_INITIALIZERS_                          \
        ::jihad::gnc::AlgorithmMetadata meta{.id = id_str, __VA_ARGS__};     \
        JIHAD_REG_DIAG_POP_                                                  \
        meta.id = id_str;                                                    \
        const Class contract_probe{};                                        \
        const auto contract = contract_probe.execution_contract();           \
        meta.guidance_default_output_domains = contract.output_domain;       \
        meta.guidance_default_output_composition =                           \
            contract.output_composition;                                     \
        meta.guidance_default_reference_output_domain =                      \
            contract.preferred_output_domain;                                \
        meta.guidance_reference_epoch = contract.reference_epoch;             \
        meta.guidance_preactivation_policy = contract.preactivation;           \
        meta.guidance_reset_policy = contract.reset_policy;                    \
        meta.guidance_required_inputs = contract.required_inputs;              \
        if (!meta.guidance_output_domains.has_value() ||                     \
            !meta.guidance_output_composition.has_value() ||                 \
            !meta.guidance_reference_output_domain.has_value() ||            \
            !meta.guidance_reference_role.has_value() ||                     \
            !::jihad::gnc::guidance_output_domain_is_valid(                  \
                *meta.guidance_output_domains) ||                            \
            !::jihad::gnc::guidance_output_contract_is_valid(                \
                contract.output_domain, contract.output_composition,         \
                contract.preferred_output_domain) ||                         \
            !::jihad::gnc::guidance_output_domain_is_subset(                \
                contract.output_domain, *meta.guidance_output_domains) ||   \
            contract.reference_epoch ==                                     \
                ::jihad::gnc::GuidanceReferenceEpoch::LawDefault ||          \
            contract.preactivation ==                                        \
                ::jihad::gnc::GuidancePreactivationPolicy::LawDefault ||     \
            contract.reset_policy ==                                         \
                ::jihad::gnc::GuidanceResetPolicy::LawDefault ||             \
            !::jihad::gnc::AlgorithmMetadata::                               \
                guidance_required_inputs_are_valid(contract.required_inputs) || \
            *meta.guidance_output_composition !=                             \
                contract.output_composition ||                               \
            *meta.guidance_reference_output_domain !=                        \
                contract.preferred_output_domain) {                          \
            JIHAD_THROW_OR_TRAP(std::runtime_error(                          \
                std::string("Guidance registry contract mismatch for '") +  \
                id_str + "'"));                                              \
        }                                                                    \
        ::jihad::gnc::guidance_registry().register_algorithm(               \
            id_str, meta,                                                    \
            []([[maybe_unused]] const nlohmann::json& cfg)                  \
                -> std::unique_ptr<::jihad::gnc::GuidanceLaw> {             \
                return std::make_unique<Class>();                             \
            });                                                               \
        return true;                                                          \
    }()

#define JIHAD_REGISTER_CONTROL(Class, id_str, ...)                          \
    static const bool JIHAD_REG_UID_(_jihad_reg_c_) = [] {                  \
        JIHAD_REG_DIAG_PUSH_                                                 \
        JIHAD_REG_DIAG_IGNORE_DESIGNATORS_                                   \
        JIHAD_REG_DIAG_IGNORE_MISSING_INITIALIZERS_                          \
        ::jihad::gnc::AlgorithmMetadata meta{.id = id_str, __VA_ARGS__};     \
        JIHAD_REG_DIAG_POP_                                                  \
        meta.id = id_str;                                                    \
        const Class contract_probe{};                                        \
        const auto input_contract =                                          \
            contract_probe.guidance_input_contract(0);                       \
        meta.control_default_guidance_input_domains =                        \
            input_contract.accepted_domains;                                 \
        meta.control_default_guidance_compound_input_domains =               \
            input_contract.accepted_compound_domains;                        \
        if (!meta.control_contract_matches_default(input_contract)) {        \
            JIHAD_THROW_OR_TRAP(std::runtime_error(                          \
                std::string("Control registry contract mismatch for '") +   \
                id_str + "'"));                                              \
        }                                                                    \
        ::jihad::gnc::control_registry().register_algorithm(                \
            id_str, meta,                                                    \
            []([[maybe_unused]] const nlohmann::json& cfg)                  \
                -> std::unique_ptr<::jihad::gnc::AutopilotBackend> {        \
                return std::make_unique<Class>();                             \
            });                                                               \
        return true;                                                          \
    }()

#define JIHAD_REGISTER_NAV(Class, id_str, ...)                              \
    static const bool JIHAD_REG_UID_(_jihad_reg_n_) = [] {                  \
        JIHAD_REG_DIAG_PUSH_                                                 \
        JIHAD_REG_DIAG_IGNORE_DESIGNATORS_                                   \
        JIHAD_REG_DIAG_IGNORE_MISSING_INITIALIZERS_                          \
        ::jihad::gnc::AlgorithmMetadata meta{.id = id_str, __VA_ARGS__};     \
        JIHAD_REG_DIAG_POP_                                                  \
        meta.id = id_str;                                                    \
        ::jihad::gnc::navigation_registry().register_algorithm(             \
            id_str, meta,                                                    \
            []([[maybe_unused]] const nlohmann::json& cfg)                  \
                -> std::unique_ptr<::jihad::gnc::NavigationBackend> {       \
                return std::make_unique<Class>();                             \
            });                                                               \
        return true;                                                          \
    }()

#define JIHAD_REGISTER_ALLOC(Class, id_str, ...)                            \
    static const bool JIHAD_REG_UID_(_jihad_reg_a_) = [] {                  \
        JIHAD_REG_DIAG_PUSH_                                                 \
        JIHAD_REG_DIAG_IGNORE_DESIGNATORS_                                   \
        JIHAD_REG_DIAG_IGNORE_MISSING_INITIALIZERS_                          \
        ::jihad::gnc::AlgorithmMetadata meta{.id = id_str, __VA_ARGS__};     \
        JIHAD_REG_DIAG_POP_                                                  \
        meta.id = id_str;                                                    \
        ::jihad::gnc::allocation_registry().register_algorithm(             \
            id_str, meta,                                                    \
            []([[maybe_unused]] const nlohmann::json& cfg)                  \
                -> std::unique_ptr<::jihad::gnc::ActuatorAllocator> {       \
                return std::make_unique<Class>();                             \
            });                                                               \
        return true;                                                          \
    }()

}  // namespace jihad::gnc
