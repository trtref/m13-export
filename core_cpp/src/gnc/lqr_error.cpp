// SPDX-License-Identifier: Apache-2.0
//
// Implementation of jihad::gnc::lqr_error_name — see
// jihad/gnc/lqr_error.hpp for the enum + design notes.
//
// CATEGORY: flight_essential
// Rule #6 (AGENTS.md §1): LqrError values flow through ARM-link contract
// surfaces (load_from_table, try_from_params) even on builds that ship a
// non-LQR controller — the enum names are referenced by the gain-table
// loader and the diagnostic logger.
//
// The lookup is a switch over the enum (compiler enforces total
// coverage at -Wswitch + -Werror in CI). The default branch returns
// a single static literal so a stray cast can't crash the logger.
//
// @req SR-CTL-LQR-LOADER-001

#include "jihad/gnc/lqr_error.hpp"

namespace jihad::gnc {

const char* lqr_error_name(LqrError e) noexcept {
    switch (e) {
        case LqrError::Ok:                    return "LqrError::Ok";
        case LqrError::NullOutput:            return "LqrError::NullOutput";
        case LqrError::NullTableHeader:       return "LqrError::NullTableHeader";
        case LqrError::NullTableAnchors:      return "LqrError::NullTableAnchors";
        case LqrError::TableEmpty:            return "LqrError::TableEmpty";
        case LqrError::AnchorIndexOutOfRange: return "LqrError::AnchorIndexOutOfRange";
        case LqrError::BadStateDim:           return "LqrError::BadStateDim";
        case LqrError::BadInputDim:           return "LqrError::BadInputDim";
        case LqrError::BadKShape:             return "LqrError::BadKShape";
        case LqrError::BadPShape:             return "LqrError::BadPShape";
        case LqrError::NonFiniteAnchor:       return "LqrError::NonFiniteAnchor";
        case LqrError::SolverDidNotConverge:  return "LqrError::SolverDidNotConverge";
        case LqrError::NonStabilisable:       return "LqrError::NonStabilisable";
        case LqrError::DegenerateQuaternion:  return "LqrError::DegenerateQuaternion";
        case LqrError::BadParamShape:         return "LqrError::BadParamShape";
        case LqrError::NonFiniteQueryMach:    return "LqrError::NonFiniteQueryMach";
        case LqrError::DuplicateMach:         return "LqrError::DuplicateMach";
        case LqrError::ScheduleEmpty:         return "LqrError::ScheduleEmpty";
        case LqrError::PNotSymmetric:         return "LqrError::PNotSymmetric";
        case LqrError::PNotPositiveSemidefinite:
            return "LqrError::PNotPositiveSemidefinite";
        case LqrError::GainTableGridMismatch:
            return "LqrError::GainTableGridMismatch";
        case LqrError::ArtifactIdentityMismatch:
            return "LqrError::ArtifactIdentityMismatch";
        case LqrError::BadMomentLimit:       return "LqrError::BadMomentLimit";
        case LqrError::BadArtifactModel:     return "LqrError::BadArtifactModel";
    }
    return "LqrError::Unknown";
}

}  // namespace jihad::gnc
