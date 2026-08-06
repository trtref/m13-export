// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for the MdbRegistry C++ runtime (R3.15.3).
//
// @req SR-MDB-001 single source of truth
// @req SR-MDB-004 out-of-range values rejected
// @req SR-MDB-006 C++ ↔ Python catalog parity
#include <gtest/gtest.h>

#include <algorithm>
#include <string>
#include <string_view>

#include "jihad/mdb/registry.hpp"

using jihad::mdb::MdbLookupError;
using jihad::mdb::MdbRegistry;
using jihad::mdb::MdbValidationError;
using jihad::mdb::ParameterMeta;

// ---------------------------------------------------------------------------
// Singleton + schema identification
// ---------------------------------------------------------------------------

TEST(MdbRegistry, SingletonReturnsSameInstance) {
    auto const& a = MdbRegistry::instance();
    auto const& b = MdbRegistry::instance();
    EXPECT_EQ(&a, &b);
}

TEST(MdbRegistry, SchemaSha256Is64Hex) {
    auto sha = MdbRegistry::instance().schema_sha256();
    EXPECT_EQ(sha.size(), 64u);
    for (char c : sha) {
        EXPECT_TRUE((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))
            << "non-hex char in sha256: " << c;
    }
}

TEST(MdbRegistry, SchemaVersionIsPositive) {
    auto const& reg = MdbRegistry::instance();
    EXPECT_GE(reg.schema_major(), 1);
    EXPECT_GE(reg.schema_minor(), 0);
    EXPECT_GE(reg.schema_patch(), 0);
}

// ---------------------------------------------------------------------------
// Parameter access
// ---------------------------------------------------------------------------

TEST(MdbRegistry, ParameterCountMatchesGenerated) {
    auto const& reg = MdbRegistry::instance();
    // R3.15.1 foundation defines at least 30 parameters; sanity floor.
    EXPECT_GE(reg.parameter_count(), 30u);
}

TEST(MdbRegistry, KnownParameterIsFound) {
    auto const& reg = MdbRegistry::instance();
    EXPECT_TRUE(reg.has_parameter("mass_dry_kg"));
    auto const& p = reg.get_parameter("mass_dry_kg");
    EXPECT_EQ(p.unit, "kg");
    EXPECT_EQ(p.dal, 'B');
    EXPECT_EQ(p.type, "double");
    EXPECT_TRUE(p.has_range);
    EXPECT_GT(p.range_max, p.range_min);
}

TEST(MdbRegistry, UnknownParameterFindReturnsNull) {
    EXPECT_EQ(MdbRegistry::instance().find_parameter("does_not_exist"), nullptr);
    EXPECT_FALSE(MdbRegistry::instance().has_parameter("does_not_exist"));
}

TEST(MdbRegistry, UnknownParameterGetThrows) {
    EXPECT_THROW(MdbRegistry::instance().get_parameter("nope"), MdbLookupError);
}

TEST(MdbRegistry, ParameterNamesAreSortedAndUnique) {
    auto names = MdbRegistry::instance().parameter_names();
    EXPECT_EQ(names.size(), MdbRegistry::instance().parameter_count());
    EXPECT_TRUE(std::is_sorted(names.begin(), names.end()));
    std::set<std::string_view> uniq(names.begin(), names.end());
    EXPECT_EQ(uniq.size(), names.size());
}

TEST(MdbRegistry, EveryParameterHasRequiredFields) {
    auto const& reg = MdbRegistry::instance();
    for (auto const& name : reg.parameter_names()) {
        auto const& p = reg.get_parameter(name);
        EXPECT_FALSE(p.name.empty()) << "param has empty name";
        EXPECT_FALSE(p.type.empty()) << name << ": empty type";
        EXPECT_FALSE(p.unit.empty()) << name << ": empty unit";
        EXPECT_TRUE(p.dal == 'A' || p.dal == 'B' || p.dal == 'C' || p.dal == 'D')
            << name << ": invalid DAL " << p.dal;
        EXPECT_FALSE(p.description_en.empty()) << name << ": empty description_en";
    }
}

TEST(MdbRegistry, NumericParametersHaveValidRange) {
    auto const& reg = MdbRegistry::instance();
    for (auto const& name : reg.parameter_names()) {
        auto const& p = reg.get_parameter(name);
        bool numeric = (p.type == "double" || p.type == "float" ||
                        p.type == "int32"  || p.type == "int64" ||
                        p.type == "uint32" || p.type == "uint64");
        if (numeric) {
            EXPECT_TRUE(p.has_range) << name << ": numeric without range";
            EXPECT_LE(p.range_min, p.range_max) << name << ": min > max";
        }
    }
}

// ---------------------------------------------------------------------------
// Categories
// ---------------------------------------------------------------------------

TEST(MdbRegistry, CategoriesReturnsKnownGroups) {
    auto cats = MdbRegistry::instance().categories();
    EXPECT_FALSE(cats.empty());
    auto has = [&cats](std::string_view target) {
        return std::find(cats.begin(), cats.end(), target) != cats.end();
    };
    EXPECT_TRUE(has("vehicle"));
    EXPECT_TRUE(has("propulsion"));
    EXPECT_TRUE(has("state"));
}

TEST(MdbRegistry, ParametersInCategoryFiltered) {
    auto const& reg = MdbRegistry::instance();
    auto in_vehicle = reg.parameter_names_in_category("vehicle");
    EXPECT_FALSE(in_vehicle.empty());
    for (auto const& name : in_vehicle) {
        EXPECT_EQ(reg.get_parameter(name).category, "vehicle");
    }
}

TEST(MdbRegistry, ParametersInUnknownCategoryEmpty) {
    auto const& reg = MdbRegistry::instance();
    auto out = reg.parameter_names_in_category("not_a_real_category");
    EXPECT_TRUE(out.empty());
}

// ---------------------------------------------------------------------------
// Validation
// ---------------------------------------------------------------------------

TEST(MdbRegistry, IsInRangeAcceptsMidRange) {
    auto const& reg = MdbRegistry::instance();
    auto const& p = reg.get_parameter("mass_dry_kg");
    double mid = (p.range_min + p.range_max) * 0.5;
    EXPECT_TRUE(reg.is_in_range("mass_dry_kg", mid));
}

TEST(MdbRegistry, IsInRangeRejectsOutOfRange) {
    auto const& reg = MdbRegistry::instance();
    auto const& p = reg.get_parameter("mass_dry_kg");
    EXPECT_FALSE(reg.is_in_range("mass_dry_kg", p.range_min - 1.0));
    EXPECT_FALSE(reg.is_in_range("mass_dry_kg", p.range_max + 1.0));
}

TEST(MdbRegistry, IsInRangeRejectsUnknownName) {
    EXPECT_FALSE(MdbRegistry::instance().is_in_range("nope", 0.0));
}

TEST(MdbRegistry, IsInRangeAcceptsBoundary) {
    auto const& reg = MdbRegistry::instance();
    auto const& p = reg.get_parameter("fin_angle_cmd_rad");
    EXPECT_TRUE(reg.is_in_range("fin_angle_cmd_rad", p.range_min));
    EXPECT_TRUE(reg.is_in_range("fin_angle_cmd_rad", p.range_max));
}

TEST(MdbRegistry, ValidateDoubleAcceptsInRange) {
    auto const& reg = MdbRegistry::instance();
    EXPECT_NO_THROW(reg.validate_double("mass_dry_kg", 250.0));
}

TEST(MdbRegistry, ValidateDoubleRejectsOutOfRange) {
    auto const& reg = MdbRegistry::instance();
    EXPECT_THROW(reg.validate_double("mass_dry_kg", -1.0), MdbValidationError);
    EXPECT_THROW(reg.validate_double("mass_dry_kg", 1.0e10), MdbValidationError);
}

TEST(MdbRegistry, ValidateDoubleUnknownThrowsLookupError) {
    EXPECT_THROW(MdbRegistry::instance().validate_double("nope", 0.0), MdbLookupError);
}

TEST(MdbRegistry, ValidateIntAcceptsInRange) {
    auto const& reg = MdbRegistry::instance();
    EXPECT_NO_THROW(reg.validate_int("flight_phase", 3));
}

TEST(MdbRegistry, ValidateIntRejectsOutOfRange) {
    auto const& reg = MdbRegistry::instance();
    EXPECT_THROW(reg.validate_int("flight_phase", -1), MdbValidationError);
    EXPECT_THROW(reg.validate_int("flight_phase", 100), MdbValidationError);
}

// ---------------------------------------------------------------------------
// Commands
// ---------------------------------------------------------------------------

TEST(MdbRegistry, CommandCountMatchesGenerated) {
    EXPECT_GE(MdbRegistry::instance().command_count(), 5u);
}

TEST(MdbRegistry, KnownCommandIsFound) {
    auto const& reg = MdbRegistry::instance();
    EXPECT_TRUE(reg.has_command("cmd_arm"));
    auto const& c = reg.get_command("cmd_arm");
    EXPECT_EQ(c.dal, 'A');
    EXPECT_TRUE(c.verification_required);
}

TEST(MdbRegistry, UnknownCommandThrows) {
    EXPECT_THROW(MdbRegistry::instance().get_command("cmd_nope"), MdbLookupError);
    EXPECT_EQ(MdbRegistry::instance().find_command("cmd_nope"), nullptr);
}

TEST(MdbRegistry, CommandNamesSortedUnique) {
    auto names = MdbRegistry::instance().command_names();
    EXPECT_EQ(names.size(), MdbRegistry::instance().command_count());
    EXPECT_TRUE(std::is_sorted(names.begin(), names.end()));
    std::set<std::string_view> uniq(names.begin(), names.end());
    EXPECT_EQ(uniq.size(), names.size());
}

TEST(MdbRegistry, AllCommandsAreDalA) {
    // R3.15.1 design choice: every initial command is DAL-A (arm/disarm/launch/fin).
    auto const& reg = MdbRegistry::instance();
    for (auto const& name : reg.command_names()) {
        auto const& c = reg.get_command(name);
        EXPECT_EQ(c.dal, 'A') << name << ": expected DAL A";
        EXPECT_TRUE(c.verification_required) << name << ": expected verification required";
    }
}

// ---------------------------------------------------------------------------
// Components (R3.15.7-ext-2)
// ---------------------------------------------------------------------------

TEST(MdbRegistry, ComponentCountAtLeastFifteen) {
    // Current baseline: 15 hardware slot identities.
    EXPECT_GE(MdbRegistry::instance().component_count(), 15u);
}

TEST(MdbRegistry, KnownComponentIsFound) {
    auto const& reg = MdbRegistry::instance();
    EXPECT_TRUE(reg.has_component("imu_primary"));
    auto const& c = reg.get_component("imu_primary");
    EXPECT_EQ(c.id, "imu_primary");
    EXPECT_EQ(c.kind, "imu");
    EXPECT_EQ(c.dal, 'A');
    EXPECT_FALSE(c.label.empty());
    auto refs = reg.component_srs_refs("imu_primary");
    EXPECT_FALSE(refs.empty());
}

TEST(MdbRegistry, UnknownComponentFindReturnsNull) {
    EXPECT_EQ(MdbRegistry::instance().find_component("no_such_slot"), nullptr);
    EXPECT_FALSE(MdbRegistry::instance().has_component("no_such_slot"));
}

TEST(MdbRegistry, UnknownComponentGetThrows) {
    EXPECT_THROW(MdbRegistry::instance().get_component("ghost"), MdbLookupError);
}

TEST(MdbRegistry, ComponentIdsAreSortedAndUnique) {
    auto ids = MdbRegistry::instance().component_ids();
    EXPECT_EQ(ids.size(), MdbRegistry::instance().component_count());
    EXPECT_TRUE(std::is_sorted(ids.begin(), ids.end()));
    std::set<std::string_view> uniq(ids.begin(), ids.end());
    EXPECT_EQ(uniq.size(), ids.size());
}

TEST(MdbRegistry, ComponentIdsByKindImu) {
    auto const& reg = MdbRegistry::instance();
    auto imus = reg.component_ids_by_kind("imu");
    // R3.15.7 baseline: 3 IMUs (primary + 2 redundant).
    EXPECT_EQ(imus.size(), 3u);
    for (auto const& id : imus) {
        EXPECT_EQ(reg.get_component(id).kind, "imu");
    }
}

TEST(MdbRegistry, ComponentIdsByKindUnknownEmpty) {
    EXPECT_TRUE(
        MdbRegistry::instance().component_ids_by_kind("alien").empty());
}

TEST(MdbRegistry, SafetyCriticalSlotsAreDalA) {
    // Canonical DAL A set from R3.15.7: fc + 3 IMUs + servo + pyro.
    auto const& reg = MdbRegistry::instance();
    for (auto const& id : {"fc", "imu_primary", "imu_redundant_0",
                           "imu_redundant_1", "servo", "pyro"}) {
        ASSERT_TRUE(reg.has_component(id)) << id << " missing from MDB";
        EXPECT_EQ(reg.get_component(id).dal, 'A') << id << ": expected DAL A";
    }
}

TEST(MdbRegistry, EveryComponentHasRequiredFields) {
    auto const& reg = MdbRegistry::instance();
    for (auto const& id : reg.component_ids()) {
        auto const& c = reg.get_component(id);
        EXPECT_FALSE(c.id.empty()) << id << ": empty id";
        EXPECT_FALSE(c.kind.empty()) << id << ": empty kind";
        EXPECT_FALSE(c.label.empty()) << id << ": empty label";
        char const d = c.dal;
        EXPECT_TRUE(d == 'A' || d == 'B' || d == 'C' || d == 'D')
            << id << ": invalid DAL '" << d << "'";
    }
}

TEST(MdbRegistry, FindComponentAndGetComponentAgree) {
    auto const& reg = MdbRegistry::instance();
    for (auto const& id : reg.component_ids()) {
        auto const* p = reg.find_component(id);
        ASSERT_NE(p, nullptr);
        EXPECT_EQ(&reg.get_component(id), p);
    }
}

// ---------------------------------------------------------------------------
// SR refs (R3.15.7-ext-3 — flat kSrsRefs + slice indices)
// ---------------------------------------------------------------------------

TEST(MdbRegistry, ComponentSrsRefsImuPrimary) {
    auto refs = MdbRegistry::instance().component_srs_refs("imu_primary");
    // imu_primary in MDB.yaml carries SR-MDB-008 + SR-NAV-003 + SR-DRV-001.
    EXPECT_GE(refs.size(), 3u);
    auto has = [&refs](std::string_view target) {
        return std::find(refs.begin(), refs.end(), target) != refs.end();
    };
    EXPECT_TRUE(has("SR-MDB-008"));
    EXPECT_TRUE(has("SR-NAV-003"));
}

TEST(MdbRegistry, ComponentSrsRefsUnknownThrows) {
    EXPECT_THROW(MdbRegistry::instance().component_srs_refs("ghost"),
                 MdbLookupError);
}

TEST(MdbRegistry, EveryComponentHasAtLeastOneSrsRef) {
    auto const& reg = MdbRegistry::instance();
    for (auto const& id : reg.component_ids()) {
        auto refs = reg.component_srs_refs(id);
        EXPECT_FALSE(refs.empty()) << id << ": expected ≥1 SR ref in MDB.yaml";
        // Sanity: no empty strings smuggled into the flat array.
        for (auto sv : refs) {
            EXPECT_FALSE(sv.empty()) << id << ": empty SR ref";
        }
    }
}

TEST(MdbRegistry, ComponentSrsRefsSliceMatchesMeta) {
    // Direct readout of struct fields equals the wrapper's vector copy.
    auto const& reg = MdbRegistry::instance();
    auto const& c = reg.get_component("pyro");
    auto refs = reg.component_srs_refs("pyro");
    ASSERT_EQ(refs.size(), c.srs_refs_count);
    for (std::size_t i = 0; i < refs.size(); ++i) {
        EXPECT_EQ(refs[i],
                  jihad::mdb::generated::kSrsRefs[c.srs_refs_offset + i]);
    }
}

// ---------------------------------------------------------------------------
// BSP ↔ MDB consistency gate (R3.15.7-ext-3 part B)
// ---------------------------------------------------------------------------

TEST(BspMdbGate, KnownOrphanIsReported) {
    // Defensive: feed a bogus slot list — verify_bsp must surface it.
    auto const& reg = MdbRegistry::instance();
    std::vector<std::string_view> bogus = {"imu_primary", "fc", "ghost_slot"};
    auto orphans = reg.verify_bsp(bogus);
    ASSERT_EQ(orphans.size(), 1u);
    EXPECT_EQ(orphans[0], "ghost_slot");
}

TEST(BspMdbGate, EmptyBspListYieldsNoOrphans) {
    EXPECT_TRUE(MdbRegistry::instance().verify_bsp({}).empty());
}
