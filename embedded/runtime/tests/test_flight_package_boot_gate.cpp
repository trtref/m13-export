// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-FLIGHT-PACKAGE-001 SR-FLIGHT-PACKAGE-002

#include "jihad/runtime/flight_package_boot_gate.hpp"

#include "bootloader/signature_verify/sha256.hpp"

#include <gtest/gtest.h>

#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <string>
#include <vector>

namespace {

using namespace jihad::runtime;

constexpr char kGncJson[] =
    "{"
    "\"allocation_id\":\"fins\","
    "\"compiler_version\":\"test-1\","
    "\"control_id\":\"pid-cascade\","
    "\"created_at\":\"2026-08-04T00:00:00Z\","
    "\"derived_runtime_models\":[],"
    "\"execution_topology\":\"separated\","
    "\"gnc_design_hash\":"
      "\"5555555555555555555555555555555555555555555555555555555555555555\","
    "\"guidance_program\":[{"
      "\"guard\":\"immediate\","
      "\"guard_dwell_s\":0,"
      "\"guard_value\":null,"
      "\"handoff_duration_s\":0,"
      "\"handoff_slew_rate_mps3\":0,"
      "\"handoff_type\":\"immediate\","
      "\"law_id\":\"pn\","
      "\"preactivation_policy\":\"law_default\","
      "\"reference_epoch\":\"law_default\","
      "\"reset_policy\":\"law_default\"}],"
    "\"navigation_id\":\"ekf15\","
    "\"package_id\":\"gnc-1\","
    "\"qualified_envelope\":{"
      "\"allowed_launch_modes\":[\"ground\"],"
      "\"altitude_m_max\":100000,"
      "\"altitude_m_min\":0,"
      "\"mach_max\":10,"
      "\"mach_min\":0,"
      "\"mass_kg_max\":1000,"
      "\"mass_kg_min\":10,"
      "\"max_target_range_m\":200000,"
      "\"max_waypoints\":8,"
      "\"qbar_pa_max\":200000,"
      "\"qbar_pa_min\":0,"
      "\"speed_m_s_max\":3000,"
      "\"speed_m_s_min\":0},"
    "\"runtime_parameters\":[],"
    "\"scheduler_rates\":{"
      "\"allocation_hz\":200,"
      "\"control_hz\":200,"
      "\"guidance_hz\":50,"
      "\"health_hz\":10,"
      "\"nav_hz\":100,"
      "\"telemetry_hz\":20},"
    "\"schema_version\":\"m13.flight-gnc-package.v1\","
    "\"sensor_acceptance_matrix\":[]}"
;

class AcceptingVerifier final : public IPayloadEd25519Verifier {
public:
    bool verify(
        const std::uint8_t* message,
        std::size_t message_len,
        const std::uint8_t signature[kPayloadSignatureSize],
        const std::uint8_t public_key[kPayloadPublicKeySize]) noexcept override {
        return message != nullptr && message_len == 64U &&
               signature[0] == 0x5AU && public_key[0] == 0xA5U;
    }

    const char* name() const noexcept override { return "test"; }
};

void write_u16(std::uint8_t* bytes, std::uint16_t value) noexcept {
    bytes[0] = static_cast<std::uint8_t>(value);
    bytes[1] = static_cast<std::uint8_t>(value >> 8U);
}

void write_u32(std::uint8_t* bytes, std::uint32_t value) noexcept {
    for (std::size_t index = 0U; index < 4U; ++index) {
        bytes[index] =
            static_cast<std::uint8_t>(value >> (8U * index));
    }
}

std::uint32_t crc32(
    const std::uint8_t* first,
    std::size_t first_len,
    const std::uint8_t* second,
    std::size_t second_len) noexcept {
    std::uint32_t state = 0xFFFFFFFFU;
    const auto update = [&state](const std::uint8_t* bytes,
                                 std::size_t length) noexcept {
        for (std::size_t index = 0U; index < length; ++index) {
            state ^= bytes[index];
            for (std::uint8_t bit = 0U; bit < 8U; ++bit) {
                state = (state >> 1U) ^
                        ((0U - (state & 1U)) & 0xEDB88320U);
            }
        }
    };
    update(first, first_len);
    update(second, second_len);
    return state ^ 0xFFFFFFFFU;
}

std::string hex_digest_from_envelope(const std::uint8_t* blob) {
    constexpr char kHex[] = "0123456789abcdef";
    std::string out(kFlightPackageDigestBytes * 2U, '\0');
    for (std::size_t index = 0U; index < kFlightPackageDigestBytes; ++index) {
        const std::uint8_t byte = blob[12U + index];
        out[index * 2U] = kHex[byte >> 4U];
        out[index * 2U + 1U] = kHex[byte & 0x0FU];
    }
    return out;
}

std::string board_event_json(const std::string& gnc_hash) {
    return std::string("{")
        + "\"board_component_id\":\"board/pixhawk-6x\","
        + "\"board_profile\":\"mcu\","
        + "\"created_at\":\"2026-08-06T00:00:00Z\","
        + "\"event_bindings\":[{"
          "\"acknowledgement\":\"required\","
          "\"board_endpoint_id\":\"endpoint/pixhawk-6x/igniter0\","
          "\"component_instance_id\":\"igniter0\","
          "\"component_role\":\"propulsion-interface\","
          "\"continuity\":\"required\","
          "\"depends_on\":[],"
          "\"driver_id\":\"driver/stm32/gpio\","
          "\"event_id\":\"ignite\","
          "\"event_type\":\"ignite_stage\","
          "\"logical_capability_id\":\"stage0.ignite\","
          "\"max_attempts\":1,"
          "\"predicates\":[{"
            "\"kind\":\"operator_release\","
            "\"producer\":\"operations_gcs\","
            "\"release\":\"pre_t0_event_authorized\"}],"
          "\"refusal_policy\":\"fail_closed\","
          "\"timeout_s\":2,"
          "\"transport\":\"gpio\""
        "}],"
        + "\"firmware_sha256\":"
          "\"cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc\","
        + "\"flight_event_plan_hash\":"
          "\"eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee\","
        + "\"flight_event_plan_id\":\"events-v1\","
        + "\"flight_event_plan_schema\":\"m13.flight-event-plan.v1\","
        + "\"flight_gnc_package_hash\":\"" + gnc_hash + "\","
        + "\"flight_gnc_package_id\":\"gnc-1\","
        + "\"hardware_configuration_hash\":"
          "\"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb\","
        + "\"hardware_configuration_id\":\"hw.pixhawk.1\","
        + "\"package_id\":\"beb-events-v1\","
        + "\"schema_version\":\"m13.board-event-binding-package.v1\"}";
}

template <std::size_t PayloadBytes>
std::array<std::uint8_t,
           kFlightPackageWireHeaderBytes + PayloadBytes - 1U>
make_envelope(
    const char (&magic)[5],
    const char (&payload)[PayloadBytes],
    const std::array<std::uint8_t, kPayloadPublicKeySize>& key) {
    constexpr std::size_t payload_size = PayloadBytes - 1U;
    std::array<std::uint8_t,
               kFlightPackageWireHeaderBytes + payload_size> blob{};
    for (std::size_t index = 0U; index < 4U; ++index) {
        blob[index] = static_cast<std::uint8_t>(magic[index]);
    }
    write_u16(blob.data() + 4U, 1U);
    write_u16(blob.data() + 6U,
              static_cast<std::uint16_t>(kFlightPackageWireHeaderBytes));
    write_u32(blob.data() + 8U,
              static_cast<std::uint32_t>(payload_size));
    std::memcpy(blob.data() + kFlightPackageWireHeaderBytes,
                payload, payload_size);
    jihad::bootloader::sha256(
        blob.data() + kFlightPackageWireHeaderBytes,
        payload_size, blob.data() + 12U);
    blob[44U] = 0x5AU;
    for (std::size_t index = 0U; index < key.size(); ++index) {
        blob[108U + index] = key[index];
    }
    write_u32(blob.data() + 140U,
              crc32(blob.data(), 140U,
                    blob.data() + kFlightPackageWireHeaderBytes,
                    payload_size));
    return blob;
}

std::vector<std::uint8_t> make_envelope_dynamic(
    const char (&magic)[5],
    const std::string& payload,
    const std::array<std::uint8_t, kPayloadPublicKeySize>& key) {
    std::vector<std::uint8_t> blob(
        kFlightPackageWireHeaderBytes + payload.size());
    for (std::size_t index = 0U; index < 4U; ++index) {
        blob[index] = static_cast<std::uint8_t>(magic[index]);
    }
    write_u16(blob.data() + 4U, 1U);
    write_u16(blob.data() + 6U,
              static_cast<std::uint16_t>(kFlightPackageWireHeaderBytes));
    write_u32(blob.data() + 8U,
              static_cast<std::uint32_t>(payload.size()));
    std::memcpy(blob.data() + kFlightPackageWireHeaderBytes,
                payload.data(), payload.size());
    jihad::bootloader::sha256(
        blob.data() + kFlightPackageWireHeaderBytes,
        payload.size(), blob.data() + 12U);
    blob[44U] = 0x5AU;
    for (std::size_t index = 0U; index < key.size(); ++index) {
        blob[108U + index] = key[index];
    }
    write_u32(blob.data() + 140U,
              crc32(blob.data(), 140U,
                    blob.data() + kFlightPackageWireHeaderBytes,
                    payload.size()));
    return blob;
}

struct GateFixture final {
    std::array<std::uint8_t, kPayloadPublicKeySize> key{};
    decltype(make_envelope("JGNC", kGncJson, key)) gnc{};
    std::vector<std::uint8_t> board_event{};
    AcceptingVerifier verifier{};

    GateFixture()
        : key{},
          gnc{},
          board_event{},
          verifier{} {
        key.fill(0xA5U);
        gnc = make_envelope("JGNC", kGncJson, key);
        board_event = make_envelope_dynamic(
            "JBEB", board_event_json(hex_digest_from_envelope(gnc.data())),
            key);
    }

    FlightPackageBootGateInputs inputs() noexcept {
        FlightPackageBootGateInputs value{};
        value.gnc_partition = gnc.data();
        value.gnc_partition_size = gnc.size();
        value.gnc_authority_key = key.data();
        value.board_event_binding_authority_key = key.data();
        value.hardware_configuration_id = "hw.pixhawk.1";
        value.hardware_configuration_hash =
            "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
        value.firmware_sha256 =
            "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc";
        value.verifier = &verifier;
        return value;
    }
};

TEST(FlightPackageBootGate, ValidGncAndErasedBoardEventBindingFailsClosed) {
    GateFixture fixture;
    std::array<std::uint8_t, 256U> erased{};
    erased.fill(0xFFU);
    auto inputs = fixture.inputs();
    inputs.board_event_binding_partition = erased.data();
    inputs.board_event_binding_partition_size = erased.size();
    FlightPackageBootGateOutputs outputs{};

    EXPECT_EQ(evaluate_flight_package_boot_gate(inputs, &outputs),
              FlightPackageBootGateStatus::BoardEventMissing);
    EXPECT_TRUE(outputs.gnc_ready);
    EXPECT_FALSE(outputs.board_event_ready);
    EXPECT_EQ(outputs.gnc_wire_status, FlightPackageWireStatus::Ok);
    EXPECT_EQ(outputs.gnc_semantic_status, FlightPackageSemanticStatus::Ok);
}

TEST(FlightPackageBootGate, ValidGncAndMissingBoardEventBindingFailsClosed) {
    GateFixture fixture;
    const auto inputs = fixture.inputs();
    FlightPackageBootGateOutputs outputs{};

    EXPECT_EQ(evaluate_flight_package_boot_gate(inputs, &outputs),
              FlightPackageBootGateStatus::BoardEventMissing);
    EXPECT_TRUE(outputs.gnc_ready);
    EXPECT_FALSE(outputs.board_event_ready);
}

TEST(FlightPackageBootGate, RejectsInvalidGncBeforeInspectingBoardEventBinding) {
    GateFixture fixture;
    fixture.gnc[0U] = 'X';
    auto inputs = fixture.inputs();
    inputs.board_event_binding_partition = fixture.board_event.data();
    inputs.board_event_binding_partition_size = fixture.board_event.size();
    FlightPackageBootGateOutputs outputs{};

    EXPECT_EQ(evaluate_flight_package_boot_gate(inputs, &outputs),
              FlightPackageBootGateStatus::GncWireRejected);
    EXPECT_FALSE(outputs.gnc_ready);
    EXPECT_FALSE(outputs.board_event_ready);
}

TEST(FlightPackageBootGate, RejectsMalformedBoardEventBindingAfterGnc) {
    GateFixture fixture;
    fixture.board_event[0U] = 'X';
    auto inputs = fixture.inputs();
    inputs.board_event_binding_partition = fixture.board_event.data();
    inputs.board_event_binding_partition_size = fixture.board_event.size();
    FlightPackageBootGateOutputs outputs{};

    EXPECT_EQ(evaluate_flight_package_boot_gate(inputs, &outputs),
              FlightPackageBootGateStatus::BoardEventWireRejected);
    EXPECT_TRUE(outputs.gnc_ready);
    EXPECT_FALSE(outputs.board_event_ready);
}

TEST(FlightPackageBootGate, MissingBoardEventAuthorityKeyFailsArguments) {
    GateFixture fixture;
    auto inputs = fixture.inputs();
    inputs.board_event_binding_partition = fixture.board_event.data();
    inputs.board_event_binding_partition_size = fixture.board_event.size();
    inputs.board_event_binding_authority_key = nullptr;
    FlightPackageBootGateOutputs outputs{};

    EXPECT_EQ(evaluate_flight_package_boot_gate(inputs, &outputs),
              FlightPackageBootGateStatus::InvalidArguments);
    EXPECT_FALSE(outputs.gnc_ready);
    EXPECT_FALSE(outputs.board_event_ready);
}

TEST(FlightPackageBootGate, ValidGncAndBoardEventBindingBecomeReady) {
    GateFixture fixture;
    auto inputs = fixture.inputs();
    inputs.board_event_binding_partition = fixture.board_event.data();
    inputs.board_event_binding_partition_size = fixture.board_event.size();
    FlightPackageBootGateOutputs outputs{};

    EXPECT_EQ(evaluate_flight_package_boot_gate(inputs, &outputs),
              FlightPackageBootGateStatus::Ready);
    EXPECT_TRUE(outputs.gnc_ready);
    EXPECT_TRUE(outputs.board_event_ready);
    EXPECT_TRUE(outputs.board_event_package.present);
    EXPECT_EQ(outputs.board_event_package.event_count, 1U);
    EXPECT_EQ(outputs.board_event_binding_wire_status,
              FlightPackageWireStatus::Ok);
    EXPECT_EQ(outputs.board_event_binding_semantic_status,
              FlightPackageSemanticStatus::Ok);
}

}  // namespace
