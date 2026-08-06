// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// Internal GNC runtime-view layout checks. The signed FlightGncPackage
// semantic adapter, not a standalone config.bin loader, populates this POD.

#include <gtest/gtest.h>

#include <cstdint>
#include <type_traits>

#include "jihad/runtime/flight_runtime_config.hpp"

TEST(SensorPhaseMatrix, RowSizeIs4Bytes) {
    static_assert(sizeof(jihad::runtime::SensorPhaseRow) == 4u);
    SUCCEED();
}

TEST(SensorPhaseMatrix, MatrixSizeIs16Bytes) {
    static_assert(sizeof(jihad::runtime::SensorPhaseMatrix) == 16u);
    SUCCEED();
}

TEST(SensorPhaseMatrix, DefaultMatrixIsAllZero) {
    jihad::runtime::SensorPhaseMatrix matrix{};
    const auto* bytes = reinterpret_cast<const std::uint8_t*>(&matrix);
    for (std::size_t index = 0u; index < sizeof(matrix); ++index) {
        EXPECT_EQ(bytes[index], 0u) << "byte " << index;
    }
}

TEST(SensorPhaseMatrix, IsTriviallyCopyable) {
    EXPECT_TRUE(std::is_trivially_copyable_v<jihad::runtime::SensorPhaseMatrix>);
    EXPECT_TRUE(std::is_trivially_copyable_v<jihad::runtime::SensorPhaseRow>);
}
