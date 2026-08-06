// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-FLIGHT-PACKAGE-001

#include "jihad/runtime/flight_package_wire_loader.hpp"

#include "bootloader/signature_verify/sha256.hpp"

#include <gtest/gtest.h>

#include <array>
#include <cstddef>
#include <cstdint>

namespace {
using namespace jihad::runtime;

class AcceptingVerifier final : public IPayloadEd25519Verifier {
public:
    bool verify(
        const std::uint8_t* message,
        std::size_t message_len,
        const std::uint8_t signature[kPayloadSignatureSize],
        const std::uint8_t public_key[kPayloadPublicKeySize]) noexcept override {
        called = true;
        return message != nullptr && message_len == 64u &&
               signature[0] == 0x5Au && public_key[0] == 0xA5u;
    }
    const char* name() const noexcept override { return "test"; }
    bool called = false;
};

std::uint32_t crc32(
    const std::uint8_t* first,
    std::size_t first_len,
    const std::uint8_t* second,
    std::size_t second_len) {
    std::uint32_t state = 0xFFFFFFFFu;
    const auto update = [&state](
                            const std::uint8_t* bytes,
                            std::size_t length) {
        for (std::size_t i = 0u; i < length; ++i) {
            state ^= bytes[i];
            for (std::uint8_t bit = 0u; bit < 8u; ++bit) {
                state = (state >> 1u) ^
                        ((0u - (state & 1u)) & 0xEDB88320u);
            }
        }
    };
    update(first, first_len);
    update(second, second_len);
    return state ^ 0xFFFFFFFFu;
}

void write_u16(std::uint8_t* bytes, std::uint16_t value) {
    bytes[0] = static_cast<std::uint8_t>(value);
    bytes[1] = static_cast<std::uint8_t>(value >> 8u);
}

void write_u32(std::uint8_t* bytes, std::uint32_t value) {
    for (std::size_t i = 0u; i < 4u; ++i) {
        bytes[i] = static_cast<std::uint8_t>(value >> (8u * i));
    }
}

struct Fixture final {
    static constexpr std::size_t kPayloadSize = 37u;
    std::array<std::uint8_t,
               kFlightPackageWireHeaderBytes + kPayloadSize> blob{};
    std::array<std::uint8_t, 32> key{};

    Fixture() {
        const std::uint8_t magic[4] = {'J', 'G', 'N', 'C'};
        for (std::size_t i = 0u; i < 4u; ++i) blob[i] = magic[i];
        write_u16(blob.data() + 4u, 1u);
        write_u16(blob.data() + 6u,
                  static_cast<std::uint16_t>(
                      kFlightPackageWireHeaderBytes));
        write_u32(blob.data() + 8u,
                  static_cast<std::uint32_t>(kPayloadSize));
        for (std::size_t i = 0u; i < kPayloadSize; ++i) {
            blob[kFlightPackageWireHeaderBytes + i] =
                static_cast<std::uint8_t>((i * 17u + 3u) & 0xFFu);
        }
        jihad::bootloader::sha256(
            blob.data() + kFlightPackageWireHeaderBytes,
            kPayloadSize,
            blob.data() + 12u);
        blob[44u] = 0x5Au;
        key.fill(0xA5u);
        for (std::size_t i = 0u; i < key.size(); ++i) {
            blob[108u + i] = key[i];
        }
        write_u32(
            blob.data() + 140u,
            crc32(blob.data(), 140u,
                  blob.data() + kFlightPackageWireHeaderBytes,
                  kPayloadSize));
    }

    void set_magic(
        char first,
        char second,
        char third,
        char fourth) {
        blob[0] = static_cast<std::uint8_t>(first);
        blob[1] = static_cast<std::uint8_t>(second);
        blob[2] = static_cast<std::uint8_t>(third);
        blob[3] = static_cast<std::uint8_t>(fourth);
        write_u32(
            blob.data() + 140u,
            crc32(blob.data(), 140u,
                  blob.data() + kFlightPackageWireHeaderBytes,
                  kPayloadSize));
    }
};

TEST(FlightPackageWireLoader, AcceptsBoundedTrustedGncEnvelope) {
    Fixture fixture;
    AcceptingVerifier verifier;
    FlightPackageWireView view{};
    FlightPackageWireReport report{};
    EXPECT_EQ(load_flight_package_wire(
                  fixture.blob.data(), fixture.blob.size(),
                  FlightPackageWireKind::FlightGnc,
                  fixture.key.data(), verifier, &view, &report),
              FlightPackageWireStatus::Ok);
    EXPECT_TRUE(verifier.called);
    EXPECT_EQ(view.payload_size, Fixture::kPayloadSize);
    EXPECT_EQ(view.envelope_size, fixture.blob.size());
    EXPECT_EQ(report.status, FlightPackageWireStatus::Ok);
}

TEST(FlightPackageWireLoader, AcceptsBoundedTrustedBoardEventBindingEnvelope) {
    Fixture fixture;
    fixture.set_magic('J', 'B', 'E', 'B');
    AcceptingVerifier verifier;
    FlightPackageWireView view{};
    FlightPackageWireReport report{};
    EXPECT_EQ(load_flight_package_wire(
                  fixture.blob.data(), fixture.blob.size(),
                  FlightPackageWireKind::BoardEventBinding,
                  fixture.key.data(), verifier, &view, &report),
              FlightPackageWireStatus::Ok);
    EXPECT_TRUE(verifier.called);
    EXPECT_EQ(view.kind, FlightPackageWireKind::BoardEventBinding);
    EXPECT_EQ(view.payload_size, Fixture::kPayloadSize);
    EXPECT_EQ(report.status, FlightPackageWireStatus::Ok);
}

TEST(FlightPackageWireLoader, RejectsLegacyMagicBeforeSignature) {
    Fixture fixture;
    fixture.blob[1] = 'M';
    AcceptingVerifier verifier;
    FlightPackageWireView view{};
    EXPECT_EQ(load_flight_package_wire(
                  fixture.blob.data(), fixture.blob.size(),
                  FlightPackageWireKind::FlightGnc,
                  fixture.key.data(), verifier, &view, nullptr),
              FlightPackageWireStatus::MagicMismatch);
    EXPECT_FALSE(verifier.called);
}

TEST(FlightPackageWireLoader, RejectsWrongAuthorityEvenWithValidEnvelope) {
    Fixture fixture;
    auto wrong_key = fixture.key;
    wrong_key[0] ^= 0x01u;
    AcceptingVerifier verifier;
    FlightPackageWireView view{};
    EXPECT_EQ(load_flight_package_wire(
                  fixture.blob.data(), fixture.blob.size(),
                  FlightPackageWireKind::FlightGnc,
                  wrong_key.data(), verifier, &view, nullptr),
              FlightPackageWireStatus::AuthorityKeyMismatch);
    EXPECT_FALSE(verifier.called);
}

TEST(FlightPackageWireLoader, RejectsTamperAfterCrcRepairBySha) {
    Fixture fixture;
    fixture.blob.back() ^= 0x01u;
    write_u32(
        fixture.blob.data() + 140u,
        crc32(fixture.blob.data(), 140u,
              fixture.blob.data() + kFlightPackageWireHeaderBytes,
              Fixture::kPayloadSize));
    AcceptingVerifier verifier;
    FlightPackageWireView view{};
    EXPECT_EQ(load_flight_package_wire(
                  fixture.blob.data(), fixture.blob.size(),
                  FlightPackageWireKind::FlightGnc,
                  fixture.key.data(), verifier, &view, nullptr),
              FlightPackageWireStatus::Sha256Mismatch);
}

TEST(FlightPackageWireLoader, RejectsDeclaredPayloadBeyondPartition) {
    Fixture fixture;
    write_u32(fixture.blob.data() + 8u, 0xFFFFFFFFu);
    AcceptingVerifier verifier;
    FlightPackageWireView view{};
    EXPECT_EQ(load_flight_package_wire(
                  fixture.blob.data(), fixture.blob.size(),
                  FlightPackageWireKind::FlightGnc,
                  fixture.key.data(), verifier, &view, nullptr),
              FlightPackageWireStatus::PayloadSizeInvalid);
}

}  // namespace
