// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for ParameterStore (R3.14, J-R3.14.1).
//
// @req SR-PARAM-001 ParameterStore signed + versioned binary blob
// @req SR-PARAM-005 ParameterStore round-trip preserves all fields
// @req SR-PARAM-006 ParameterStore validates against MDB ranges
// @req SR-PARAM-007 ParameterStore rejects type mismatches
#include <gtest/gtest.h>

#include <array>
#include <cstdint>
#include <filesystem>
#include <numeric>
#include <utility>
#include <vector>

#include "jihad/parameters/store.hpp"

using jihad::parameters::ParamKind;
using jihad::parameters::ParamValue;
using jihad::parameters::ParameterStore;
using jihad::parameters::ParameterStoreError;
using jihad::parameters::SetResult;

namespace {

std::array<std::uint8_t, 64> mock_signature(std::uint8_t fill) {
    std::array<std::uint8_t, 64> sig{};
    sig.fill(fill);
    return sig;
}

}  // namespace

// ---------------------------------------------------------------------------
// Default seeding
// ---------------------------------------------------------------------------

TEST(ParameterStore, DefaultsContainTuningCategoryEntries) {
    auto s = ParameterStore::with_mdb_defaults();
    // Exact contract: 10 control/guidance gains + five scheduler rates.
    EXPECT_EQ(s.size(), 15u);
    EXPECT_TRUE(s.has("pn_gain_n"));
    EXPECT_TRUE(s.has("pid_outer_kp"));
    EXPECT_TRUE(s.has("lqr_q_scalar"));
    EXPECT_TRUE(s.has("scheduler.nav_rate_hz"));
    EXPECT_TRUE(s.has("scheduler.control_rate_hz"));
    EXPECT_TRUE(s.has("scheduler.guidance_rate_hz"));
    EXPECT_TRUE(s.has("scheduler.telemetry_rate_hz"));
    EXPECT_TRUE(s.has("scheduler.health_rate_hz"));
}

TEST(ParameterStore, DefaultsExcludeNonTuningParameters) {
    auto s = ParameterStore::with_mdb_defaults();
    EXPECT_FALSE(s.has("mass_dry_kg"));        // category=vehicle
    EXPECT_FALSE(s.has("flight_phase"));       // category=state
    EXPECT_FALSE(s.has("fin_angle_cmd_rad"));  // category=control
}

TEST(ParameterStore, DefaultScalarValuesUseCuratedMdbDefault) {
    auto s = ParameterStore::with_mdb_defaults();
    // Default is authored in MDB, not inferred from the range midpoint.
    auto v = s.get_scalar("pn_gain_n");
    ASSERT_TRUE(v.has_value());
    EXPECT_DOUBLE_EQ(*v, 4.0);
}

TEST(ParameterStore, SchedulerDefaultsAreTypedIntegersFromMdb) {
    auto s = ParameterStore::with_mdb_defaults();
    for (auto const& [id, expected] :
         std::array<std::pair<const char*, std::int64_t>, 5>{{
             {"scheduler.nav_rate_hz", 1000},
             {"scheduler.control_rate_hz", 250},
             {"scheduler.guidance_rate_hz", 100},
             {"scheduler.telemetry_rate_hz", 50},
             {"scheduler.health_rate_hz", 10},
         }}) {
        auto rec = s.get(id);
        ASSERT_TRUE(rec.has_value()) << id;
        EXPECT_EQ(rec->value.kind, ParamKind::Int) << id;
        EXPECT_EQ(rec->value.int_value, expected) << id;
    }
}

// ---------------------------------------------------------------------------
// apply() — happy path + version monotonicity
// ---------------------------------------------------------------------------

TEST(ParameterStore, ApplySetsValueAndBumpsVersions) {
    auto s = ParameterStore::with_mdb_defaults();
    auto initial_store_v = s.store_version();
    auto initial_rec_v = s.get("pn_gain_n")->version;

    auto r = s.apply("pn_gain_n", ParamValue::make_scalar(4.0),
                      "operator", mock_signature(0x11), 1'000'000'000ULL);
    EXPECT_EQ(r, SetResult::Ok);

    auto rec = s.get("pn_gain_n");
    ASSERT_TRUE(rec.has_value());
    EXPECT_EQ(rec->value.kind, ParamKind::Scalar);
    EXPECT_DOUBLE_EQ(rec->value.scalar, 4.0);
    EXPECT_EQ(rec->author, "operator");
    EXPECT_EQ(rec->version, initial_rec_v + 1u);
    EXPECT_EQ(s.store_version(), initial_store_v + 1u);
}

TEST(ParameterStore, ApplyMonotonicVersionsAcrossWrites) {
    auto s = ParameterStore::with_mdb_defaults();
    EXPECT_EQ(s.apply("pn_gain_n", ParamValue::make_scalar(3.0), "op",
                       mock_signature(0x01), 1ULL), SetResult::Ok);
    EXPECT_EQ(s.apply("pn_gain_n", ParamValue::make_scalar(3.5), "op",
                       mock_signature(0x02), 2ULL), SetResult::Ok);
    EXPECT_EQ(s.apply("pn_gain_n", ParamValue::make_scalar(4.0), "op",
                       mock_signature(0x03), 3ULL), SetResult::Ok);
    auto rec = s.get("pn_gain_n");
    ASSERT_TRUE(rec.has_value());
    EXPECT_EQ(rec->version, 3u);
    EXPECT_DOUBLE_EQ(rec->value.scalar, 4.0);
}

// ---------------------------------------------------------------------------
// Validation errors
// ---------------------------------------------------------------------------

TEST(ParameterStore, ApplyUnknownParamRejected) {
    auto s = ParameterStore::with_mdb_defaults();
    auto r = s.apply("does_not_exist", ParamValue::make_scalar(0.0),
                      "op", mock_signature(0xAA), 0ULL);
    EXPECT_EQ(r, SetResult::UnknownParam);
}

TEST(ParameterStore, ApplyNonTunableParamRejected) {
    auto s = ParameterStore::with_mdb_defaults();
    // mass_dry_kg is a real MDB parameter but lives in category "vehicle"
    // — must NOT be writable through the live tuning surface.
    auto r = s.apply("mass_dry_kg", ParamValue::make_scalar(50.0),
                      "op", mock_signature(0xAA), 0ULL);
    EXPECT_EQ(r, SetResult::NotTunable);
}

TEST(ParameterStore, ApplyOutOfRangeRejected) {
    auto s = ParameterStore::with_mdb_defaults();
    // pn_gain_n range is [1.0, 10.0].
    EXPECT_EQ(s.apply("pn_gain_n", ParamValue::make_scalar(-5.0),
                       "op", mock_signature(0x01), 1ULL),
              SetResult::OutOfRange);
    EXPECT_EQ(s.apply("pn_gain_n", ParamValue::make_scalar(20.0),
                       "op", mock_signature(0x01), 2ULL),
              SetResult::OutOfRange);
    // Unchanged.
    auto rec = s.get("pn_gain_n");
    ASSERT_TRUE(rec.has_value());
    EXPECT_EQ(rec->version, 0u);
}

TEST(ParameterStore, ApplyTypeMismatchRejected) {
    auto s = ParameterStore::with_mdb_defaults();
    // pn_gain_n is double; passing a Bool is a clear type mismatch.
    auto r = s.apply("pn_gain_n", ParamValue::make_bool(true),
                      "op", mock_signature(0x01), 1ULL);
    EXPECT_EQ(r, SetResult::TypeMismatch);
}

TEST(ParameterStore, SchedulerRateApplyUsesIntegerTypeAndMdbRange) {
    auto s = ParameterStore::with_mdb_defaults();
    EXPECT_EQ(
        s.apply("scheduler.guidance_rate_hz", ParamValue::make_int(150),
                "operator", mock_signature(0x01), 1ULL),
        SetResult::Ok);
    auto rec = s.get("scheduler.guidance_rate_hz");
    ASSERT_TRUE(rec.has_value());
    EXPECT_EQ(rec->value.kind, ParamKind::Int);
    EXPECT_EQ(rec->value.int_value, 150);

    EXPECT_EQ(
        s.apply("scheduler.guidance_rate_hz", ParamValue::make_int(201),
                "operator", mock_signature(0x02), 2ULL),
        SetResult::OutOfRange);
    EXPECT_EQ(
        s.apply("scheduler.guidance_rate_hz", ParamValue::make_scalar(150.0),
                "operator", mock_signature(0x03), 3ULL),
        SetResult::TypeMismatch);
}

TEST(ParameterStore, ApplyStaleVersionWithCasFails) {
    auto s = ParameterStore::with_mdb_defaults();
    EXPECT_EQ(s.apply("pn_gain_n", ParamValue::make_scalar(4.0), "op",
                       mock_signature(0x01), 1ULL),
              SetResult::Ok);
    // Try to write expecting v=0 even though it's now v=1.
    auto r = s.apply("pn_gain_n", ParamValue::make_scalar(5.0), "op",
                      mock_signature(0x02), 2ULL,
                      /*expected_version=*/100ULL);
    EXPECT_EQ(r, SetResult::StaleVersion);
}

TEST(ParameterStore, ApplyBackwardsTimestampRejected) {
    auto s = ParameterStore::with_mdb_defaults();
    EXPECT_EQ(s.apply("pn_gain_n", ParamValue::make_scalar(4.0), "op",
                       mock_signature(0x01), 1'000'000ULL),
              SetResult::Ok);
    EXPECT_EQ(s.apply("pn_gain_n", ParamValue::make_scalar(5.0), "op",
                       mock_signature(0x02), 500'000ULL),
              SetResult::BackwardsTimestamp);
}

// ---------------------------------------------------------------------------
// Round-trip: save → load → equality
// ---------------------------------------------------------------------------

TEST(ParameterStore, RoundTripBytesPreservesEverything) {
    auto s = ParameterStore::with_mdb_defaults();
    s.apply("pn_gain_n", ParamValue::make_scalar(3.5), "alice",
             mock_signature(0xAB), 1'000'000'000ULL);
    s.apply("lqr_q_scalar", ParamValue::make_scalar(2.0), "bob",
             mock_signature(0xCD), 2'000'000'000ULL);
    s.apply("scheduler.guidance_rate_hz", ParamValue::make_int(150), "alice",
             mock_signature(0xBC), 3'000'000'000ULL);
    s.set_store_signature(mock_signature(0xEF));

    auto blob = s.save_to_bytes();
    auto reloaded = ParameterStore::load_from_bytes(blob);

    EXPECT_EQ(reloaded.size(), s.size());
    EXPECT_EQ(reloaded.store_version(), s.store_version());
    EXPECT_EQ(reloaded.store_signature(), s.store_signature());

    for (auto const& id : s.list_ids()) {
        auto a = s.get(id);
        auto b = reloaded.get(id);
        ASSERT_TRUE(a.has_value() && b.has_value()) << "missing id: " << id;
        EXPECT_EQ(*a, *b) << "round-trip mismatch for id: " << id;
    }
}

TEST(ParameterStore, SaveLoadFromPathRoundTrip) {
    auto s = ParameterStore::with_mdb_defaults();
    s.apply("pn_gain_n", ParamValue::make_scalar(3.0), "carol",
             mock_signature(0x11), 1'000'000ULL);

    auto tmp = std::filesystem::temp_directory_path() / "jihad_pstore_test.bin";
    std::filesystem::remove(tmp);
    s.save_to_path(tmp.string());

    auto reloaded = ParameterStore::load_from_path(tmp.string());
    EXPECT_EQ(reloaded.size(), s.size());
    EXPECT_DOUBLE_EQ(*reloaded.get_scalar("pn_gain_n"), 3.0);

    std::filesystem::remove(tmp);
}

// ---------------------------------------------------------------------------
// Bad blob handling
// ---------------------------------------------------------------------------

TEST(ParameterStore, LoadFromBytesRejectsTooSmallBlob) {
    std::vector<std::uint8_t> tiny(4, 0);
    EXPECT_THROW(ParameterStore::load_from_bytes(tiny), ParameterStoreError);
}

TEST(ParameterStore, LoadFromBytesRejectsBadMagic) {
    std::vector<std::uint8_t> blob(80, 0);
    blob[0] = 'X'; blob[1] = 'X'; blob[2] = 'X'; blob[3] = 'X';
    EXPECT_THROW(ParameterStore::load_from_bytes(blob), ParameterStoreError);
}

TEST(ParameterStore, LoadFromBytesRejectsTruncated) {
    auto s = ParameterStore::with_mdb_defaults();
    s.apply("pn_gain_n", ParamValue::make_scalar(3.5), "op",
             mock_signature(0x55), 1ULL);
    auto blob = s.save_to_bytes();
    blob.resize(blob.size() / 2);
    EXPECT_THROW(ParameterStore::load_from_bytes(blob), ParameterStoreError);
}

// ---------------------------------------------------------------------------
// Canonical bytes determinism (signing precondition)
// ---------------------------------------------------------------------------

TEST(ParameterStore, CanonicalBytesDeterministic) {
    auto s1 = ParameterStore::with_mdb_defaults();
    auto s2 = ParameterStore::with_mdb_defaults();
    s1.apply("pn_gain_n", ParamValue::make_scalar(4.0), "op",
              mock_signature(0xAA), 1ULL);
    s2.apply("pn_gain_n", ParamValue::make_scalar(4.0), "op",
              mock_signature(0xAA), 1ULL);
    EXPECT_EQ(s1.store_canonical_bytes(), s2.store_canonical_bytes());
}

TEST(ParameterStore, CanonicalBytesChangesOnAnyEdit) {
    auto s = ParameterStore::with_mdb_defaults();
    s.apply("pn_gain_n", ParamValue::make_scalar(4.0), "op",
             mock_signature(0xAA), 1ULL);
    auto bytes_before = s.store_canonical_bytes();
    s.apply("pn_gain_n", ParamValue::make_scalar(5.0), "op",
             mock_signature(0xBB), 2ULL);
    auto bytes_after = s.store_canonical_bytes();
    EXPECT_NE(bytes_before, bytes_after);
}

// ---------------------------------------------------------------------------
// list_ids / replace_record
// ---------------------------------------------------------------------------

TEST(ParameterStore, ListIdsReturnsSortedAndUnique) {
    auto s = ParameterStore::with_mdb_defaults();
    auto ids = s.list_ids();
    EXPECT_FALSE(ids.empty());
    EXPECT_TRUE(std::is_sorted(ids.begin(), ids.end()));
    auto last = std::unique(ids.begin(), ids.end());
    EXPECT_EQ(last, ids.end()) << "duplicate ids found";
}

TEST(ParameterStore, ReplaceRecordOverwritesWithoutValidation) {
    auto s = ParameterStore::with_mdb_defaults();
    s.apply("pn_gain_n", ParamValue::make_scalar(4.0), "op",
             mock_signature(0xAA), 1ULL);

    // A rollback restores a record that was once valid; replace_record
    // must accept it verbatim and bump the store version.
    auto rec = *s.get("pn_gain_n");
    rec.value = ParamValue::make_scalar(2.0);
    rec.version = 99;
    rec.author = "history-replay";
    rec.signature = mock_signature(0xCD);
    auto v_before = s.store_version();
    s.replace_record(rec);
    EXPECT_EQ(s.store_version(), v_before + 1u);
    EXPECT_DOUBLE_EQ(*s.get_scalar("pn_gain_n"), 2.0);
    EXPECT_EQ(s.get("pn_gain_n")->version, 99u);
    EXPECT_EQ(s.get("pn_gain_n")->author, "history-replay");
}

// ---------------------------------------------------------------------------
// reset_to_defaults
// ---------------------------------------------------------------------------

TEST(ParameterStore, ResetToDefaultsClearsApplyTrail) {
    auto s = ParameterStore::with_mdb_defaults();
    s.apply("pn_gain_n", ParamValue::make_scalar(4.0), "op",
             mock_signature(0xAA), 1ULL);
    s.set_store_signature(mock_signature(0xCD));
    EXPECT_GT(s.store_version(), 0u);

    s.reset_to_defaults();
    EXPECT_EQ(s.store_version(), 0u);
    EXPECT_EQ(s.get("pn_gain_n")->version, 0u);
    EXPECT_EQ(s.get("pn_gain_n")->author, "");
}
