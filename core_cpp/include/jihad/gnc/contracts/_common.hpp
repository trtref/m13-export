// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// jihad/gnc/contracts/_common.hpp
//
//
// Shared helpers used by all 4 GNC interface contract headers
// (navigation_backend_contract.hpp, autopilot_backend_contract.hpp,
// guidance_law_contract.hpp, allocator_contract.hpp). Defined here to
// avoid ODR violations when multiple contract headers are included in the
// same TYPED_TEST translation unit (e.g. closed-loop integration sweep).

#pragma once

#include "jihad/gnc/types.hpp"
#include "jihad/common/types.hpp"

#include <cmath>
#include <string>

namespace jihad::gnc::contracts {

// ---------------------------------------------------------------------------
// Finite checks (shared across all contracts)
// ---------------------------------------------------------------------------
inline bool all_finite_vec3(const StoredVec3& v) noexcept {
    return std::isfinite(v(0)) && std::isfinite(v(1)) && std::isfinite(v(2));
}

inline bool all_finite_vec4(const StoredVec4& v) noexcept {
    return std::isfinite(v(0)) && std::isfinite(v(1)) && std::isfinite(v(2)) && std::isfinite(v(3));
}

// ---------------------------------------------------------------------------
// Contract violation reporting (shared across all contracts)
// ---------------------------------------------------------------------------
struct ContractViolation {
    bool any_failed = false;
    std::string first_failure;

    void fail(const char* msg) {
        if (!any_failed) {
            first_failure = msg;
            any_failed = true;
        }
    }
};

}  // namespace jihad::gnc::contracts
