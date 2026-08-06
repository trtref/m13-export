// SPDX-License-Identifier: Apache-2.0
// @req SR-GNC-007
// test_algorithm_registry.cpp — Unit tests for AlgorithmRegistry (R3.2.1).

#include "jihad/gnc/registry.hpp"
#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/control.hpp"
#include "jihad/gnc/navigation.hpp"
#include "jihad/gnc/allocation.hpp"

#include <gtest/gtest.h>

#include <map>
#include <set>

using namespace jihad::gnc;
using json = nlohmann::json;

// ---------------------------------------------------------------------------
// Isolated registry (not the global singletons — those are populated by
// the real algorithm registrations; we test the template in isolation here)
// ---------------------------------------------------------------------------

namespace {

class DummyBase {
   public:
    virtual ~DummyBase() = default;
    virtual std::string whoami() const = 0;
};

class DummyAlpha : public DummyBase {
   public:
    std::string whoami() const override { return "alpha"; }
};

class DummyBeta : public DummyBase {
   public:
    std::string whoami() const override { return "beta"; }
};

}  // namespace

TEST(AlgorithmRegistry, RegisterAndCreate) {
    AlgorithmRegistry<DummyBase> reg;

    AlgorithmMetadata meta_a;
    meta_a.id = "alpha";
    meta_a.display_name = "Alpha Algorithm";
    meta_a.dal = DalLevel::B;
    meta_a.availability = AvailabilityStatus::Available;

    reg.register_algorithm("alpha", meta_a,
        [](const json&) { return std::make_unique<DummyAlpha>(); });

    ASSERT_TRUE(reg.has("alpha"));
    ASSERT_FALSE(reg.has("nope"));
    ASSERT_EQ(reg.size(), 1u);

    auto inst = reg.create("alpha");
    ASSERT_NE(inst, nullptr);
    EXPECT_EQ(inst->whoami(), "alpha");
}

TEST(AlgorithmRegistry, DuplicateIdThrows) {
    AlgorithmRegistry<DummyBase> reg;
    AlgorithmMetadata meta;
    meta.id = "dup";

    reg.register_algorithm("dup", meta,
        [](const json&) { return std::make_unique<DummyAlpha>(); });

    EXPECT_THROW(
        reg.register_algorithm("dup", meta,
            [](const json&) { return std::make_unique<DummyAlpha>(); }),
        std::runtime_error);
}

TEST(AlgorithmRegistry, UnknownIdThrows) {
    AlgorithmRegistry<DummyBase> reg;
    EXPECT_THROW(reg.create("nope"), std::runtime_error);
    EXPECT_THROW(reg.get_schema("nope"), std::runtime_error);
}

TEST(AlgorithmRegistry, ListPreservesInsertionOrder) {
    AlgorithmRegistry<DummyBase> reg;

    AlgorithmMetadata meta_a;
    meta_a.id = "alpha";
    meta_a.display_name = "Alpha";
    reg.register_algorithm("alpha", meta_a,
        [](const json&) { return std::make_unique<DummyAlpha>(); });

    AlgorithmMetadata meta_b;
    meta_b.id = "beta";
    meta_b.display_name = "Beta";
    reg.register_algorithm("beta", meta_b,
        [](const json&) { return std::make_unique<DummyBeta>(); });

    auto all = reg.list();
    ASSERT_EQ(all.size(), 2u);
    EXPECT_EQ(all[0].id, "alpha");
    EXPECT_EQ(all[1].id, "beta");
}

TEST(AlgorithmRegistry, GetSchemaReturnsParamSchema) {
    AlgorithmRegistry<DummyBase> reg;
    AlgorithmMetadata meta;
    meta.id = "withschema";
    meta.param_schema = json{{"type", "object"}, {"properties", json::object()}};

    reg.register_algorithm("withschema", meta,
        [](const json&) { return std::make_unique<DummyAlpha>(); });

    auto schema = reg.get_schema("withschema");
    EXPECT_EQ(schema["type"], "object");
}

TEST(AlgorithmRegistry, MetadataToJson) {
    AlgorithmMetadata meta;
    meta.id = "test";
    meta.display_name = "Test Algo";
    meta.description = "A test";
    meta.reference = "Book ch.1";
    meta.dal = DalLevel::A;
    meta.availability = AvailabilityStatus::Beta;
    meta.required_capabilities = {"seeker", "tvc"};
    meta.applicable_phases = {"terminal"};
    meta.param_schema = json{{"type", "object"}};

    auto j = meta.to_json();
    EXPECT_EQ(j["id"], "test");
    EXPECT_EQ(j["dal"], "A");
    EXPECT_EQ(j["availability"], "beta");
    EXPECT_EQ(j["required_capabilities"].size(), 2u);
    EXPECT_EQ(j["applicable_phases"][0], "terminal");
}

TEST(AlgorithmRegistry, FilterByCapabilities) {
    AlgorithmRegistry<DummyBase> reg;

    AlgorithmMetadata meta_a;
    meta_a.id = "needs_seeker";
    meta_a.required_capabilities = {"seeker"};
    reg.register_algorithm("needs_seeker", meta_a,
        [](const json&) { return std::make_unique<DummyAlpha>(); });

    AlgorithmMetadata meta_b;
    meta_b.id = "needs_nothing";
    meta_b.required_capabilities = {};
    reg.register_algorithm("needs_nothing", meta_b,
        [](const json&) { return std::make_unique<DummyBeta>(); });

    AlgorithmMetadata meta_c;
    meta_c.id = "needs_tvc";
    meta_c.required_capabilities = {"tvc"};
    reg.register_algorithm("needs_tvc", meta_c,
        [](const json&) { return std::make_unique<DummyAlpha>(); });

    // Only "seeker" available — should match needs_seeker + needs_nothing
    auto filtered = reg.filter_by_capabilities({"seeker"});
    ASSERT_EQ(filtered.size(), 2u);
    EXPECT_EQ(filtered[0].id, "needs_seeker");
    EXPECT_EQ(filtered[1].id, "needs_nothing");

    // No capabilities — only needs_nothing
    auto empty = reg.filter_by_capabilities({});
    ASSERT_EQ(empty.size(), 1u);
    EXPECT_EQ(empty[0].id, "needs_nothing");

    // All capabilities
    auto all = reg.filter_by_capabilities({"seeker", "tvc"});
    ASSERT_EQ(all.size(), 3u);
}

// ---------------------------------------------------------------------------
// Global registry smoke tests — verify they exist and can be accessed
// ---------------------------------------------------------------------------

TEST(GlobalRegistries, GuidanceRegistryAccessible) {
    auto& reg = guidance_registry();
    // May already have entries from static-init registrations
    (void)reg.size();
}

// F20 landmine guard (Rule #24): the "lambert" guidance id is a Stage-2.6
// ballistic PLANNING solver, NOT a runtime steering law — its runtime equivalent
// is a passthrough (unpowered ballistic coast = no active steering). The registry
// factory MUST agree with the Python runtime remap
// (gnc_factories.py::_GUIDANCE_PLANNING_TO_RUNTIME{"lambert": "passthrough"}) so a
// Rule #24 registry.create("lambert") dispatch returns passthrough — NOT the
// Waypoint3DGuidance (name() == "waypoint3d") it used to silently register.
// Reverting the registered class fails here, keeping the landmine closed.
TEST(GlobalRegistries, LambertGuidanceAliasesPassthrough) {
    force_link_algorithm_registrations();
    force_link_truth_navigation_registrations();  // design-only truth/noisy anchor (J-AUDIT-GREEN)
    auto& reg = guidance_registry();
    ASSERT_TRUE(reg.has("lambert"));
    ASSERT_TRUE(reg.has("passthrough"));
    auto lambert = reg.create("lambert");
    auto passthrough = reg.create("passthrough");
    ASSERT_NE(lambert, nullptr);
    ASSERT_NE(passthrough, nullptr);
    EXPECT_STREQ(lambert->name(), "passthrough");
    EXPECT_STREQ(lambert->name(), passthrough->name());
    EXPECT_STRNE(lambert->name(), "waypoint3d");
}

// Every runnable law must declare a machine-readable reference/output
// contract.  The registry's domain list is the POSSIBLE union across supported
// configurations; its explicit default fields pin the exact contract returned
// by the default C++ factory instance.  This catches omissions when a new law
// is added to one language/catalog without completing the execution contract.
TEST(GlobalRegistries, EveryGuidanceLawHasCoherentOutputAndReferenceMetadata) {
    force_link_algorithm_registrations();
    auto& reg = guidance_registry();

    const std::set<std::string> expected_ids{
        "passthrough", "ballistic", "pitch-program", "waypoint-3d",
        "glide", "cruise", "boost-alt-hold", "pn", "apn", "pn-biased",
        "optimal-pn", "pure-pursuit", "lead-collision", "clos", "igc",
        "bang-bang", "sliding-mode-guidance", "impact-angle", "lambert"};
    std::map<std::string, AlgorithmMetadata> by_id;
    for (const AlgorithmMetadata& meta : reg.list()) {
        by_id.emplace(meta.id, meta);
    }

    for (const std::string& id : expected_ids) {
        ASSERT_TRUE(by_id.count(id)) << "missing C++ guidance registration: " << id;
        const AlgorithmMetadata& meta = by_id.at(id);
        ASSERT_TRUE(meta.guidance_output_domains.has_value()) << id;
        ASSERT_TRUE(meta.guidance_output_composition.has_value()) << id;
        ASSERT_TRUE(meta.guidance_reference_output_domain.has_value()) << id;
        ASSERT_TRUE(meta.guidance_reference_role.has_value()) << id;
        ASSERT_TRUE(meta.guidance_default_output_domains.has_value()) << id;
        ASSERT_TRUE(meta.guidance_default_output_composition.has_value()) << id;
        ASSERT_TRUE(meta.guidance_default_reference_output_domain.has_value()) << id;
        ASSERT_TRUE(meta.guidance_reference_epoch.has_value()) << id;
        ASSERT_TRUE(meta.guidance_preactivation_policy.has_value()) << id;
        ASSERT_TRUE(meta.guidance_reset_policy.has_value()) << id;
        ASSERT_TRUE(meta.guidance_required_inputs.has_value()) << id;
        EXPECT_TRUE(AlgorithmMetadata::guidance_required_inputs_are_valid(
            *meta.guidance_required_inputs)) << id;

        EXPECT_TRUE(guidance_output_domain_is_subset(
            *meta.guidance_default_output_domains,
            *meta.guidance_output_domains)) << id;
        EXPECT_TRUE(guidance_output_contract_is_valid(
            *meta.guidance_default_output_domains,
            *meta.guidance_default_output_composition,
            *meta.guidance_default_reference_output_domain)) << id;
        EXPECT_EQ(*meta.guidance_output_composition,
                  *meta.guidance_default_output_composition) << id;
        EXPECT_EQ(*meta.guidance_reference_output_domain,
                  *meta.guidance_default_reference_output_domain) << id;

        const auto law = reg.create(id);
        ASSERT_NE(law, nullptr) << id;
        const GuidanceExecutionContract contract = law->execution_contract();
        EXPECT_EQ(contract.output_domain,
                  *meta.guidance_default_output_domains) << id;
        EXPECT_EQ(contract.output_composition,
                  *meta.guidance_default_output_composition) << id;
        EXPECT_EQ(contract.preferred_output_domain,
                  *meta.guidance_default_reference_output_domain) << id;
        EXPECT_EQ(contract.reference_epoch,
                  *meta.guidance_reference_epoch) << id;
        EXPECT_EQ(contract.preactivation,
                  *meta.guidance_preactivation_policy) << id;
        EXPECT_EQ(contract.reset_policy,
                  *meta.guidance_reset_policy) << id;
        EXPECT_EQ(contract.required_inputs,
                  *meta.guidance_required_inputs) << id;

        const nlohmann::json wire = meta.to_json();
        EXPECT_EQ(wire["guidance_possible_output_domains"],
                  wire["guidance_output_domains"]) << id;
        EXPECT_FALSE(wire["guidance_default_output_domains"].is_null()) << id;
        EXPECT_FALSE(wire["guidance_reference_role"].is_null()) << id;
        EXPECT_FALSE(wire["guidance_reference_epoch"].is_null()) << id;
        EXPECT_FALSE(wire["guidance_preactivation_policy"].is_null()) << id;
        EXPECT_FALSE(wire["guidance_reset_policy"].is_null()) << id;
        EXPECT_FALSE(wire["guidance_required_inputs"].empty()) << id;
    }

    const AlgorithmMetadata& boost = by_id.at("boost-alt-hold");
    EXPECT_TRUE(guidance_output_domain_contains(
        *boost.guidance_output_domains, GuidanceOutputDomain::DirectFin));
    EXPECT_FALSE(guidance_output_domain_contains(
        *boost.guidance_default_output_domains, GuidanceOutputDomain::DirectFin));
    EXPECT_TRUE(guidance_output_domain_contains(
        *boost.guidance_default_output_domains,
        GuidanceOutputDomain::AltitudeSetpoint));

    const AlgorithmMetadata& biased = by_id.at("pn-biased");
    EXPECT_EQ(*biased.guidance_reference_epoch,
              GuidanceReferenceEpoch::SegmentEntry);
    EXPECT_EQ(*biased.guidance_preactivation_policy,
              GuidancePreactivationPolicy::None);
    EXPECT_EQ(*biased.guidance_reset_policy,
              GuidanceResetPolicy::SegmentEntry);
    EXPECT_EQ(*biased.guidance_required_inputs,
              GuidanceInputNavigation | GuidanceInputTarget);
}

TEST(GlobalRegistries, GuidanceReferenceOntologyIsPinnedForEveryLaw) {
    force_link_algorithm_registrations();
    const std::map<std::string, std::vector<std::string>> expected{
        {"passthrough", {}},
        {"ballistic", {"body_x_velocity_alignment"}},
        {"pitch-program", {"pitch_angle_profile_deg"}},
        {"waypoint-3d", {"waypoint_position_ned_m"}},
        {"pn", {"terminal_position_ned_m", "line_of_sight_rate_rad_s"}},
        {"apn", {"terminal_position_ned_m", "line_of_sight_rate_rad_s"}},
        {"optimal-pn", {"terminal_position_ned_m", "line_of_sight_rate_rad_s"}},
        {"pure-pursuit", {"terminal_position_ned_m"}},
        {"lead-collision", {"terminal_position_ned_m"}},
        {"clos", {"terminal_position_ned_m", "line_of_sight_rate_rad_s"}},
        {"igc", {"terminal_position_ned_m", "line_of_sight_rate_rad_s"}},
        {"bang-bang", {"terminal_position_ned_m"}},
        {"sliding-mode-guidance",
         {"terminal_position_ned_m", "line_of_sight_rate_rad_s"}},
        {"impact-angle", {"terminal_position_ned_m", "impact_angle_rad"}},
        {"lambert", {"planned_position_ned_m", "planned_velocity_ned_m"}},
        {"glide", {"flight_path_angle_rad", "bearing_rad"}},
        {"cruise", {"altitude_agl_m", "bearing_rad"}},
        {"boost-alt-hold", {"altitude_agl_m"}},
        {"pn-biased", {"terminal_position_ned_m", "impact_angle_rad"}},
    };
    std::map<std::string, AlgorithmMetadata> by_id;
    for (const AlgorithmMetadata& meta : guidance_registry().list()) {
        by_id.emplace(meta.id, meta);
    }
    for (const auto& [id, quantities] : expected) {
        ASSERT_TRUE(by_id.count(id)) << id;
        EXPECT_EQ(by_id.at(id).normative_quantities, quantities) << id;
    }
    EXPECT_EQ(*by_id.at("glide").guidance_reference_role,
              GuidanceReferenceRole::SetpointProfile);
}

TEST(GlobalRegistries, ControlRegistryAccessible) {
    auto& reg = control_registry();
    (void)reg.size();
}

// @req SR-GUI-REF-CONTRACT-001
TEST(GlobalRegistries, EveryControlBackendDeclaresGuidanceInputCompatibility) {
    force_link_algorithm_registrations();
    auto& registry = control_registry();
    const std::set<std::string> expected_ids{
        "passthrough", "pid-cascade", "three-loop", "dynamic-inversion", "lqr",
        "linear-mpc", "sliding-mode-control", "h-infinity", "adaptive",
        "sdre"};
    std::map<std::string, AlgorithmMetadata> by_id;
    for (const AlgorithmMetadata& meta : registry.list()) {
        by_id.emplace(meta.id, meta);
    }

    for (const std::string& id : expected_ids) {
        ASSERT_TRUE(by_id.count(id)) << id;
        const AlgorithmMetadata& meta = by_id.at(id);
        ASSERT_TRUE(meta.control_guidance_input_domains.has_value()) << id;
        ASSERT_TRUE(meta.control_default_guidance_input_domains.has_value())
            << id;
        ASSERT_TRUE(meta.control_guidance_compound_input_domains.has_value())
            << id;
        ASSERT_TRUE(
            meta.control_default_guidance_compound_input_domains.has_value())
            << id;
        EXPECT_TRUE(guidance_output_domain_is_subset(
            *meta.control_default_guidance_input_domains,
            *meta.control_guidance_input_domains)) << id;

        const nlohmann::json wire = meta.to_json();
        EXPECT_TRUE(wire.contains("control_guidance_input_domains")) << id;
        EXPECT_TRUE(wire.contains("control_guidance_input_priority")) << id;
        EXPECT_TRUE(
            wire.contains("control_guidance_compound_input_domains")) << id;

        if (id == "adaptive") continue;
        const auto controller = registry.create(id);
        ASSERT_NE(controller, nullptr) << id;
        const AutopilotGuidanceInputContract contract =
            controller->guidance_input_contract(0);
        EXPECT_TRUE(autopilot_guidance_input_contract_is_valid(contract))
            << id;
        EXPECT_EQ(contract.accepted_domains,
                  *meta.control_default_guidance_input_domains) << id;
        EXPECT_EQ(contract.accepted_compound_domains,
                  *meta.control_default_guidance_compound_input_domains) << id;
    }
}

TEST(GlobalRegistries, NavigationRegistryAccessible) {
    auto& reg = navigation_registry();
    (void)reg.size();
}

// F-CPP-4 (Rule #102 meaning-contract + Rule #10 consumer-reach) — the "chain"
// nav id MUST build the REAL EstimatorChainNavigation (name() == "chain"), not a
// TruthNavigation perfect-state oracle (name() == "truth"). Pre-fix the registry
// macro registered TruthNavigation under "chain" with a display_name/description
// that LIED ("Estimator chain / IMM-style switching"), so any registry-driven
// C++ consumer (fleet_runner, capability introspection) silently received an
// oracle masquerading as a real estimator chain. The fix is a manual factory
// that seeds the default child set (EKF15 boost + UKF15 coast) — identical to
// the Python gnc_factories._chain() default.
TEST(GlobalRegistries, ChainNavBuildsRealEstimatorChain) {
    auto& reg = navigation_registry();
    auto backend = reg.create("chain", nlohmann::json::object());
    ASSERT_NE(backend, nullptr) << "chain nav id is not registered";
    EXPECT_STREQ(backend->name(), "chain")
        << "chain id must build EstimatorChainNavigation (name 'chain'), not "
           "TruthNavigation (name 'truth') — F-CPP-4 Rule #102";
    EXPECT_STRNE(backend->name(), "truth");
}

TEST(GlobalRegistries, AllocationRegistryAccessible) {
    auto& reg = allocation_registry();
    (void)reg.size();
}

// J-SDRE (Rule #104 + Rule #10) — `sdre` must be discoverable via the
// control registry and its factory must produce a live SdreController
// (name() == "sdre"). NOT a catalog default (Rule #104); registered with
// AvailabilityStatus::Experimental so the wizard can surface it.
TEST(GlobalRegistries, SdreControllerIsRegisteredAndBuildsCleanly) {
    auto& reg = control_registry();
    ASSERT_TRUE(reg.has("sdre"))
        << "sdre is not registered in control_registry — check "
           "algorithm_registrations.cpp";
    auto backend = reg.create("sdre", nlohmann::json::object());
    ASSERT_NE(backend, nullptr);
    EXPECT_STREQ(backend->name(), "sdre");
}
