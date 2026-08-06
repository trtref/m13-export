// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/tests/test_hardware_configuration_runtime.cpp
// @req SR-HARDWARE-CONFIG-MATERIALIZATION-001

#include <gtest/gtest.h>

#include <cstddef>
#include <cstring>

#include "firmware/hardware_configuration_runtime.hpp"

namespace fw = jihad::firmware;

namespace {

constexpr char kDigest[] =
    "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
constexpr char kManifestJson[] = "{}";
constexpr const char* kComponents[] = {
    "component/imu-bmi088",
    "component/imu-icm45686",
};
constexpr const char* kDrivers[] = {
    "driver/drivers_imu_bmi088",
    "driver/drivers_imu_icm45686",
};
constexpr const char* kProtocols[] = {
    "protocol/bosch-register-map",
    "protocol/ubx",
};
constexpr const char* kEndpoints[] = {
    "endpoint/pixhawk-6x/imu_primary",
    "endpoint/pixhawk-6x/imu_redundant_1",
};
constexpr const char* kPrimaryPins[] = {"CS=PI9"};
constexpr const char* kRedundantPins[] = {
    "SPI3_BMI088_ACCEL_CS",
    "SPI3_BMI088_GYRO_CS",
};
constexpr fw::HardwareConfigurationAssignmentView kAssignments[] = {
    {
        "imu-primary",
        "driver/drivers_imu_icm45686",
        "endpoint/pixhawk-6x/imu_primary",
        "spi",
        "SPI1",
        nullptr,
        "protocol/ubx",
        nullptr,
        nullptr,
        {kPrimaryPins, 1U},
    },
    {
        "imu-redundant",
        "driver/drivers_imu_bmi088",
        "endpoint/pixhawk-6x/imu_redundant_1",
        "spi",
        "SPI3",
        nullptr,
        "protocol/bosch-register-map",
        nullptr,
        nullptr,
        {kRedundantPins, 2U},
    },
};

fw::HardwareConfigurationManifestView valid_manifest() noexcept {
    return {
        true,
        "configuration-stage6-a",
        7U,
        kDigest,
        kDigest,
        kDigest,
        "board/pixhawk-6x",
        "mcu",
        kManifestJson,
        sizeof(kManifestJson) - 1U,
        {kComponents, 2U},
        {kDrivers, 2U},
        {kProtocols, 2U},
        {kEndpoints, 2U},
        {kAssignments, 2U},
    };
}

}  // namespace

TEST(HardwareConfigurationRuntime, ValidManifestSelectsExactRuntimeIds) {
    const auto manifest = valid_manifest();
    const auto selection = fw::resolve_hardware_configuration(
        manifest, "board/pixhawk-6x", "mcu");

    ASSERT_TRUE(selection.is_authored());
    EXPECT_TRUE(selection.selects_component("component/imu-bmi088"));
    EXPECT_TRUE(selection.selects_driver("driver/drivers_imu_icm45686"));
    EXPECT_TRUE(selection.selects_protocol("protocol/ubx"));
    EXPECT_TRUE(selection.selects_endpoint(
        "endpoint/pixhawk-6x/imu_primary"));
    EXPECT_TRUE(selection.selects_driver_endpoint(
        "driver/drivers_imu_icm45686",
        "endpoint/pixhawk-6x/imu_primary"));
    EXPECT_FALSE(selection.selects_driver_endpoint(
        "driver/drivers_imu_bmi088",
        "endpoint/pixhawk-6x/imu_primary"));
    const fw::HardwareConfigurationAssignmentSpec spec {
        "driver/drivers_imu_icm45686",
        "endpoint/pixhawk-6x/imu_primary",
        "spi",
        "SPI1",
        nullptr,
        "protocol/ubx",
        {kPrimaryPins, 1U},
    };
    EXPECT_EQ(selection.match_assignment(spec),
              fw::HardwareConfigurationAssignmentMatch::Matched);
    char instance_id[fw::kHardwareConfigurationMaxInstanceIdBytes + 1U] {};
    EXPECT_TRUE(selection.copy_component_instance_id(
        "endpoint/pixhawk-6x/imu_primary", instance_id,
        sizeof(instance_id)));
    EXPECT_STREQ(instance_id, "imu-primary");
    char too_small[4] {'x', 'x', 'x', '\0'};
    EXPECT_FALSE(selection.copy_component_instance_id(
        "endpoint/pixhawk-6x/imu_primary", too_small,
        sizeof(too_small)));
    EXPECT_EQ(too_small[sizeof(too_small) - 1U], '\0');
    EXPECT_FALSE(selection.selects_driver("driver/drivers_imu_bmi270"));
}

TEST(HardwareConfigurationRuntime, DriverAndEndpointSetsCannotForgeTuplePairing) {
    fw::HardwareConfigurationAssignmentView swapped[] = {
        kAssignments[0],
        kAssignments[1],
    };
    swapped[0].driver_id = "driver/drivers_imu_bmi088";
    swapped[1].driver_id = "driver/drivers_imu_icm45686";
    auto manifest = valid_manifest();
    manifest.assignments = {swapped, 2U};
    const auto selection = fw::resolve_hardware_configuration(
        manifest, "board/pixhawk-6x", "mcu");

    ASSERT_TRUE(selection.is_authored());
    EXPECT_FALSE(selection.selects_driver_endpoint(
        "driver/drivers_imu_icm45686",
        "endpoint/pixhawk-6x/imu_primary"));
    EXPECT_TRUE(selection.selects_driver_endpoint(
        "driver/drivers_imu_bmi088",
        "endpoint/pixhawk-6x/imu_primary"));
}

TEST(HardwareConfigurationRuntime, BusProtocolAddressAndPinsMustMatchBspTuple) {
    const auto manifest = valid_manifest();
    const auto selection = fw::resolve_hardware_configuration(
        manifest, "board/pixhawk-6x", "mcu");
    ASSERT_TRUE(selection.is_authored());

    const fw::HardwareConfigurationAssignmentSpec wrong_bus {
        "driver/drivers_imu_icm45686",
        "endpoint/pixhawk-6x/imu_primary",
        "spi",
        "SPI2",
        nullptr,
        "protocol/ubx",
        {kPrimaryPins, 1U},
    };
    EXPECT_EQ(selection.match_assignment(wrong_bus),
              fw::HardwareConfigurationAssignmentMatch::TupleMismatch);

    const fw::HardwareConfigurationAssignmentSpec wrong_protocol {
        "driver/drivers_imu_icm45686",
        "endpoint/pixhawk-6x/imu_primary",
        "spi",
        "SPI1",
        nullptr,
        nullptr,
        {kPrimaryPins, 1U},
    };
    EXPECT_EQ(selection.match_assignment(wrong_protocol),
              fw::HardwareConfigurationAssignmentMatch::TupleMismatch);

    constexpr const char* kWrongPins[] = {"CS=PH5"};
    const fw::HardwareConfigurationAssignmentSpec wrong_pins {
        "driver/drivers_imu_icm45686",
        "endpoint/pixhawk-6x/imu_primary",
        "spi",
        "SPI1",
        nullptr,
        "protocol/ubx",
        {kWrongPins, 1U},
    };
    EXPECT_EQ(selection.match_assignment(wrong_pins),
              fw::HardwareConfigurationAssignmentMatch::TupleMismatch);
}

TEST(HardwareConfigurationRuntime, EveryAuthoredAssignmentMustBeConsumedByBsp) {
    const auto manifest = valid_manifest();
    const auto selection = fw::resolve_hardware_configuration(
        manifest, "board/pixhawk-6x", "mcu");
    ASSERT_TRUE(selection.is_authored());

    const fw::HardwareConfigurationAssignmentSpec primary {
        "driver/drivers_imu_icm45686",
        "endpoint/pixhawk-6x/imu_primary",
        "spi",
        "SPI1",
        nullptr,
        "protocol/ubx",
        {kPrimaryPins, 1U},
    };
    const fw::HardwareConfigurationAssignmentSpec redundant {
        "driver/drivers_imu_bmi088",
        "endpoint/pixhawk-6x/imu_redundant_1",
        "spi",
        "SPI3",
        nullptr,
        "protocol/bosch-register-map",
        {kRedundantPins, 2U},
    };
    const fw::HardwareConfigurationAssignmentSpec* complete[] = {
        &primary,
        &redundant,
    };
    const fw::HardwareConfigurationAssignmentSpec* incomplete[] = {
        &primary,
    };

    EXPECT_TRUE(selection.all_authored_assignments_consumed(complete, 2U));
    EXPECT_FALSE(selection.all_authored_assignments_consumed(incomplete, 1U));
    EXPECT_FALSE(selection.all_authored_assignments_consumed(nullptr, 1U));
}

TEST(HardwareConfigurationRuntime, EndpointMayExposeAlternativeCompatibleDrivers) {
    const auto manifest = valid_manifest();
    const auto selection = fw::resolve_hardware_configuration(
        manifest, "board/pixhawk-6x", "mcu");
    ASSERT_TRUE(selection.is_authored());

    const fw::HardwareConfigurationAssignmentSpec primary_alternative {
        "driver/drivers_imu_iim42653",
        "endpoint/pixhawk-6x/imu_primary",
        "spi",
        "SPI1",
        nullptr,
        "protocol/ubx",
        {kPrimaryPins, 1U},
    };
    const fw::HardwareConfigurationAssignmentSpec primary_selected {
        "driver/drivers_imu_icm45686",
        "endpoint/pixhawk-6x/imu_primary",
        "spi",
        "SPI1",
        nullptr,
        "protocol/ubx",
        {kPrimaryPins, 1U},
    };
    const fw::HardwareConfigurationAssignmentSpec redundant {
        "driver/drivers_imu_bmi088",
        "endpoint/pixhawk-6x/imu_redundant_1",
        "spi",
        "SPI3",
        nullptr,
        "protocol/bosch-register-map",
        {kRedundantPins, 2U},
    };
    const fw::HardwareConfigurationAssignmentSpec* alternatives[] = {
        &primary_alternative,
        &primary_selected,
        &redundant,
    };

    EXPECT_TRUE(selection.all_authored_assignments_consumed(alternatives, 3U));
}

TEST(HardwareConfigurationRuntime, InvalidAssignmentAddressFailsClosed) {
    fw::HardwareConfigurationAssignmentView assignments[] = {
        kAssignments[0],
        kAssignments[1],
    };
    assignments[0].transport = "i2c";
    assignments[0].address_or_node = "0x7f";
    auto manifest = valid_manifest();
    manifest.assignments = {assignments, 2U};

    const auto selection = fw::resolve_hardware_configuration(
        manifest, "board/pixhawk-6x", "mcu");
    EXPECT_EQ(selection.validation().code,
              fw::HardwareConfigurationValidationCode::InvalidAssignment);
    EXPECT_EQ(selection.validation().table,
              fw::HardwareConfigurationTable::Assignments);
    EXPECT_EQ(selection.validation().index, 0U);
}

TEST(HardwareConfigurationRuntime, SmbusUsesTheSameSevenBitAddressGateAsI2c) {
    fw::HardwareConfigurationAssignmentView assignments[] = {
        kAssignments[0],
        kAssignments[1],
    };
    assignments[0].transport = "smbus";
    assignments[0].address_or_node = "0x0b";
    auto manifest = valid_manifest();
    manifest.assignments = {assignments, 2U};
    EXPECT_TRUE(fw::resolve_hardware_configuration(
                    manifest, "board/pixhawk-6x", "mcu")
                    .validation()
                    .is_ready());

    assignments[0].address_or_node = "0x07";
    EXPECT_EQ(fw::resolve_hardware_configuration(
                  manifest, "board/pixhawk-6x", "mcu")
                  .validation()
                  .code,
              fw::HardwareConfigurationValidationCode::InvalidAssignment);
}

TEST(HardwareConfigurationRuntime, BoardMismatchFailsClosed) {
    const auto manifest = valid_manifest();
    const auto selection = fw::resolve_hardware_configuration(
        manifest, "board/micoair-h743", "mcu");

    EXPECT_EQ(selection.validation().code,
              fw::HardwareConfigurationValidationCode::BoardMismatch);
    EXPECT_FALSE(selection.is_usable());
    EXPECT_FALSE(selection.selects_driver("driver/drivers_imu_icm45686"));
}

TEST(HardwareConfigurationRuntime, ConfigurationPurposeMustMatchConsumer) {
    auto manifest = valid_manifest();
    manifest.configuration_purpose = "hardware_preflight";

    const auto flight_selection = fw::resolve_hardware_configuration(
        manifest, "board/pixhawk-6x", "mcu");
    EXPECT_EQ(flight_selection.validation().code,
              fw::HardwareConfigurationValidationCode::PurposeMismatch);
    EXPECT_FALSE(flight_selection.is_usable());

    const auto preflight_selection = fw::resolve_hardware_configuration(
        manifest, "board/pixhawk-6x", "mcu", "hardware_preflight");
    EXPECT_TRUE(preflight_selection.is_authored());
}

TEST(HardwareConfigurationRuntime, UnknownConfigurationPurposeFailsClosed) {
    auto manifest = valid_manifest();
    manifest.configuration_purpose = "bench";

    const auto selection = fw::resolve_hardware_configuration(
        manifest, "board/pixhawk-6x", "mcu", "bench");
    EXPECT_EQ(selection.validation().code,
              fw::HardwareConfigurationValidationCode::InvalidPurpose);
    EXPECT_FALSE(selection.is_usable());
}

TEST(HardwareConfigurationRuntime, ReadySelectionCannotCarryNullManifest) {
    const fw::HardwareConfigurationSelection selection {
        nullptr,
        {
            fw::HardwareConfigurationValidationCode::Ready,
            fw::HardwareConfigurationTable::None,
            0U,
        },
    };

    EXPECT_EQ(selection.validation().code,
              fw::HardwareConfigurationValidationCode::NullRequiredField);
    EXPECT_FALSE(selection.is_usable());
}

TEST(HardwareConfigurationRuntime, AuthoredUnavailableFlagRemainsUnusable) {
    auto manifest = valid_manifest();
    manifest.available = false;
    const auto selection = fw::resolve_hardware_configuration(
        manifest, "board/pixhawk-6x", "mcu");

    EXPECT_EQ(
        selection.validation().code,
        fw::HardwareConfigurationValidationCode::GeneratedConfigurationUnavailable);
    EXPECT_FALSE(selection.is_usable());
}

TEST(HardwareConfigurationRuntime, AuthoredEmptyAssignmentSetFailsClosed) {
    auto manifest = valid_manifest();
    manifest.driver_ids = {nullptr, 0U};
    manifest.protocol_ids = {nullptr, 0U};
    manifest.endpoint_ids = {nullptr, 0U};
    manifest.assignments = {nullptr, 0U};
    const auto selection = fw::resolve_hardware_configuration(
        manifest, "board/pixhawk-6x", "mcu");

    EXPECT_EQ(selection.validation().code,
              fw::HardwareConfigurationValidationCode::InvalidAssignment);
    EXPECT_EQ(selection.validation().table,
              fw::HardwareConfigurationTable::Assignments);
    EXPECT_FALSE(selection.is_usable());
}

TEST(HardwareConfigurationRuntime, OversizedTableRejectedBeforeDereference) {
    auto manifest = valid_manifest();
    manifest.driver_ids = {
        nullptr,
        fw::kHardwareConfigurationMaxAssignments + 1U,
    };
    const auto selection = fw::resolve_hardware_configuration(
        manifest, "board/pixhawk-6x", "mcu");

    EXPECT_EQ(selection.validation().code,
              fw::HardwareConfigurationValidationCode::TableTooLarge);
    EXPECT_EQ(selection.validation().table,
              fw::HardwareConfigurationTable::Drivers);
}

TEST(HardwareConfigurationRuntime, UnterminatedIdentifierIsBoundedAndRejected) {
    char unterminated[fw::kHardwareConfigurationMaxIdBytes + 1U];
    std::memset(unterminated, 'x', sizeof(unterminated));
    constexpr char kPrefix[] = "driver/";
    std::memcpy(unterminated, kPrefix, sizeof(kPrefix) - 1U);
    const char* drivers[] = {unterminated};
    auto manifest = valid_manifest();
    manifest.driver_ids = {drivers, 1U};

    const auto selection = fw::resolve_hardware_configuration(
        manifest, "board/pixhawk-6x", "mcu");
    EXPECT_EQ(selection.validation().code,
              fw::HardwareConfigurationValidationCode::InvalidIdentifier);
    EXPECT_EQ(selection.validation().table,
              fw::HardwareConfigurationTable::Drivers);
}

TEST(HardwareConfigurationRuntime, DuplicateOrUnsortedTableIsRejected) {
    constexpr const char* kDuplicateDrivers[] = {
        "driver/drivers_imu_bmi088",
        "driver/drivers_imu_bmi088",
    };
    auto manifest = valid_manifest();
    manifest.driver_ids = {kDuplicateDrivers, 2U};

    const auto selection = fw::resolve_hardware_configuration(
        manifest, "board/pixhawk-6x", "mcu");
    EXPECT_EQ(
        selection.validation().code,
        fw::HardwareConfigurationValidationCode::NonCanonicalTableOrder);
    EXPECT_EQ(selection.validation().index, 1U);
}

TEST(HardwareConfigurationRuntime, ForeignBoardEndpointIsRejected) {
    constexpr const char* kForeignEndpoints[] = {
        "endpoint/micoair-h743/imu_primary",
    };
    auto manifest = valid_manifest();
    manifest.endpoint_ids = {kForeignEndpoints, 1U};

    const auto selection = fw::resolve_hardware_configuration(
        manifest, "board/pixhawk-6x", "mcu");
    EXPECT_EQ(
        selection.validation().code,
        fw::HardwareConfigurationValidationCode::EndpointBoardMismatch);
    EXPECT_EQ(selection.validation().table,
              fw::HardwareConfigurationTable::Endpoints);
}

TEST(HardwareConfigurationRuntime, MalformedProtocolIdIsRejected) {
    constexpr const char* kMalformedProtocols[] = {
        "protocol/../escape",
    };
    auto manifest = valid_manifest();
    manifest.protocol_ids = {kMalformedProtocols, 1U};

    const auto selection = fw::resolve_hardware_configuration(
        manifest, "board/pixhawk-6x", "mcu");
    EXPECT_EQ(selection.validation().code,
              fw::HardwareConfigurationValidationCode::InvalidIdentifier);
    EXPECT_EQ(selection.validation().table,
              fw::HardwareConfigurationTable::Protocols);
}

TEST(HardwareConfigurationRuntime, MissingGeneratedSourceFailsClosed) {
    const auto selection = fw::active_hardware_configuration_selection(
        "board/pixhawk-6x", "mcu");

    ASSERT_EQ(selection.validation().code,
              fw::HardwareConfigurationValidationCode::NoGeneratedConfiguration);
    EXPECT_FALSE(selection.is_usable());
    EXPECT_FALSE(selection.selects_driver("driver/unmaterialized-static-driver"));
    EXPECT_FALSE(selection.selects_endpoint("endpoint/unmaterialized/static-endpoint"));
    EXPECT_FALSE(selection.selects_driver(nullptr));
    const fw::HardwareConfigurationAssignmentSpec malformed {
        nullptr,
        "endpoint/unmaterialized/static-endpoint",
        "spi",
        "SPI1",
        nullptr,
        nullptr,
        {nullptr, 0U},
    };
    EXPECT_EQ(selection.match_assignment(malformed),
              fw::HardwareConfigurationAssignmentMatch::InvalidConfiguration);
}

TEST(HardwareConfigurationRuntime, ValidationIsDeterministicAcrossRepeatedCalls) {
    const auto manifest = valid_manifest();
    const auto first = fw::resolve_hardware_configuration(
        manifest, "board/pixhawk-6x", "mcu").validation();
    const auto second = fw::resolve_hardware_configuration(
        manifest, "board/pixhawk-6x", "mcu").validation();

    EXPECT_EQ(first.code, second.code);
    EXPECT_EQ(first.table, second.table);
    EXPECT_EQ(first.index, second.index);
}
