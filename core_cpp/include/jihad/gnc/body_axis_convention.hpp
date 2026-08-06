// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/gnc/body_axis_convention.hpp — canonical body-rate semantics.
//
// The modern GNC contract is right-handed body axes:
//   X = roll, Y = pitch, Z = yaw.
// Legacy Raj source names Wy/Wz describe historical array storage and must not
// silently redefine the physical pitch/yaw axes at a modern wire boundary.

#pragma once

#include "jihad/gnc/types.hpp"

#include <cstddef>
#include <cstdint>
#include <cmath>

namespace jihad::gnc {

enum class BodyAngularAxis : std::uint8_t {
    RollX = 0,
    PitchY = 1,
    YawZ = 2,
};

// CLOSED-ENUM wire contract:
//   CanonicalBodyYPitchBodyZYaw is the system-wide physical convention.
//   LegacyArrayZPitchArrayYYaw exists only for an explicitly selected legacy
//   replay/port and is never inferred from a vehicle name.
enum class TransverseRateAxisConvention : std::uint8_t {
    CanonicalBodyYPitchBodyZYaw = 0,
    LegacyArrayZPitchArrayYYaw = 1,
};

// CLOSED-ENUM command contract. The modern FRD body frame defines positive
// yaw about +body-Z (nose right). Raj's historical FUR law defines positive
// yaw as nose left. A legacy acceleration-law command is converted explicitly
// at the law boundary; the rate-array selection above never hides this sign.
enum class YawCommandAxisConvention : std::uint8_t {
    CanonicalFrdPositiveYawRight = 0,
    LegacyFurPositiveYawLeft = 1,
};

struct TransverseBodyRates {
    Scalar pitch_rad_s = 0.0;
    Scalar yaw_rad_s = 0.0;
};

constexpr std::size_t body_axis_index(BodyAngularAxis axis) noexcept {
    return static_cast<std::size_t>(axis);
}

inline Scalar body_roll_rate_rad_s(const StoredVec3& omega_body) noexcept {
    return omega_body(
        static_cast<Eigen::Index>(body_axis_index(BodyAngularAxis::RollX)));
}

inline Scalar body_pitch_rate_rad_s(const StoredVec3& omega_body) noexcept {
    return omega_body(
        static_cast<Eigen::Index>(body_axis_index(BodyAngularAxis::PitchY)));
}

inline Scalar body_yaw_rate_rad_s(const StoredVec3& omega_body) noexcept {
    return omega_body(
        static_cast<Eigen::Index>(body_axis_index(BodyAngularAxis::YawZ)));
}

inline TransverseBodyRates transverse_body_rates_rad_s(
    const StoredVec3& omega_body,
    TransverseRateAxisConvention convention =
        TransverseRateAxisConvention::CanonicalBodyYPitchBodyZYaw) noexcept {
    if (convention ==
        TransverseRateAxisConvention::LegacyArrayZPitchArrayYYaw) {
        return {body_yaw_rate_rad_s(omega_body),
                body_pitch_rate_rad_s(omega_body)};
    }
    return {body_pitch_rate_rad_s(omega_body),
            body_yaw_rate_rad_s(omega_body)};
}

inline Scalar canonical_body_yaw_command(
    Scalar command,
    YawCommandAxisConvention convention =
        YawCommandAxisConvention::CanonicalFrdPositiveYawRight) noexcept {
    return convention == YawCommandAxisConvention::LegacyFurPositiveYawLeft
               ? -command
               : command;
}

// Transverse semantic rotation for the canonical FRD body frame.
//
// `body_to_roll_stabilized` maps the physical pitch/yaw channels measured in
// the rolling body into the roll-stabilized execution frame. Its inverse maps
// controller outputs back into the body. Keeping both directions here prevents
// a caller from copying the historical FUR array equations and accidentally
// using the same rotation in both directions.
inline TransverseBodyRates body_to_roll_stabilized_transverse(
    Scalar pitch_body, Scalar yaw_body, Scalar bank_rad) noexcept {
    const Scalar c = std::cos(bank_rad);
    const Scalar s = std::sin(bank_rad);
    return {
        c * pitch_body - s * yaw_body,
        s * pitch_body + c * yaw_body,
    };
}

inline TransverseBodyRates roll_stabilized_to_body_transverse(
    Scalar pitch_stabilized, Scalar yaw_stabilized,
    Scalar bank_rad) noexcept {
    const Scalar c = std::cos(bank_rad);
    const Scalar s = std::sin(bank_rad);
    return {
        c * pitch_stabilized + s * yaw_stabilized,
        -s * pitch_stabilized + c * yaw_stabilized,
    };
}

}  // namespace jihad::gnc
