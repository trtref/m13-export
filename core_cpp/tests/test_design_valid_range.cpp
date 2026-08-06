// SPDX-License-Identifier: Apache-2.0
// test_design_valid_range.cpp — Unit tests for physics-derived slider bounds (N4).

#include <gtest/gtest.h>
#include "jihad/design/valid_range.hpp"
#include "jihad/design/design_spec.hpp"

using namespace jihad::design;

static DesignSpec make_spec() {
    DesignSpec s;
    s.nose.shape = NoseShape::Ogive;
    s.nose.length_m = 0.30;
    s.nose.base_diameter_m = 0.155;
    s.body.length_m = 1.50;
    s.body.diameter_m = 0.155;
    s.fins_tail.count = 4;
    s.fins_tail.root_chord_m = 0.20;
    s.fins_tail.tip_chord_m = 0.10;
    s.fins_tail.semi_span_m = 0.12;
    s.fins_tail.sweep_length_m = 0.05;
    s.fins_tail.position_from_nose_m = 1.60;
    s.mass_dry_kg = 80.0;
    s.mass_propellant_kg = 50.0;
    s.xcg_dry_m = 1.10;
    s.xcg_full_m = 1.30;
    s.thrust_max_N = 1900.0;
    s.burn_time_s = 6.0;
    return s;
}

TEST(ValidRange, BodyLengthBoundedByFineness) {
    auto s = make_spec();
    auto r = valid_range_for_field("body.length_m", s);
    EXPECT_NEAR(r.min, 0.155 * 6.0, 1e-9);
    EXPECT_NEAR(r.max, 0.155 * 20.0, 1e-9);
    EXPECT_FALSE(r.binding_constraints.empty());
}

TEST(ValidRange, BodyDiameterBoundedByFineness) {
    auto s = make_spec();
    double L = s.nose.length_m + s.body.length_m;
    auto r = valid_range_for_field("body.diameter_m", s);
    EXPECT_NEAR(r.min, L / 20.0, 1e-9);
    EXPECT_NEAR(r.max, L / 6.0, 1e-9);
}

TEST(ValidRange, NoseLengthBoundedByBody) {
    auto s = make_spec();
    auto r = valid_range_for_field("nose.length_m", s);
    EXPECT_NEAR(r.min, s.body.length_m * 0.10, 1e-9);
    EXPECT_NEAR(r.max, s.body.length_m * 0.50, 1e-9);
}

TEST(ValidRange, FinSpanBoundedByDiameter) {
    auto s = make_spec();
    auto r = valid_range_for_field("fins_tail.semi_span_m", s);
    EXPECT_NEAR(r.min, s.body.diameter_m * 0.3, 1e-9);
    EXPECT_NEAR(r.max, s.body.diameter_m * 3.0, 1e-9);
}

TEST(ValidRange, FinChordBoundedByBody) {
    auto s = make_spec();
    auto r = valid_range_for_field("fins_tail.root_chord_m", s);
    EXPECT_DOUBLE_EQ(r.min, 0.01);
    EXPECT_NEAR(r.max, s.body.length_m * 0.40, 1e-9);
}

TEST(ValidRange, PropellantBoundedByDryMass) {
    auto s = make_spec();
    auto r = valid_range_for_field("mass_propellant_kg", s);
    EXPECT_DOUBLE_EQ(r.min, 0.0);
    // 70% max → prop ≤ dry * 0.7 / 0.3
    EXPECT_NEAR(r.max, 80.0 * 0.7 / 0.3, 1e-9);
}

TEST(ValidRange, ThrustBoundedByTW) {
    auto s = make_spec();
    auto r = valid_range_for_field("thrust_max_N", s);
    double m = 130.0;
    EXPECT_NEAR(r.min, m * 9.80665 * 1.2, 0.1);
    EXPECT_NEAR(r.max, m * 9.80665 * 20.0, 0.1);
}

TEST(ValidRange, UnknownFieldReturnsSafeRange) {
    auto s = make_spec();
    auto r = valid_range_for_field("does.not.exist", s);
    EXPECT_DOUBLE_EQ(r.min, 0.0);
    EXPECT_DOUBLE_EQ(r.max, 1e6);
    EXPECT_TRUE(r.binding_constraints.empty());
}

TEST(ValidRange, MinAlwaysLessThanMax) {
    DesignSpec s;
    // Very small spec that might cause min >= max
    s.body.diameter_m = 0.001;
    s.body.length_m = 0.001;
    auto r = valid_range_for_field("body.length_m", s);
    EXPECT_LT(r.min, r.max);
}
