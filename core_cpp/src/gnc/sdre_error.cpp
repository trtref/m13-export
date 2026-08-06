/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
//
// sdre_error.cpp — SdreError diagnostic-name table. See sdre_error.hpp.
//
// @req SR-CTL-SDRE-005

#include "jihad/gnc/sdre_error.hpp"

namespace jihad::gnc {

const char* sdre_error_name(SdreError e) noexcept {
    switch (e) {
        case SdreError::Ok:
            return "SdreError::Ok";
        case SdreError::NullOutput:
            return "SdreError::NullOutput";
        case SdreError::NullTableHeader:
            return "SdreError::NullTableHeader";
        case SdreError::NullTableAnchors:
            return "SdreError::NullTableAnchors";
        case SdreError::TableEmpty:
            return "SdreError::TableEmpty";
        case SdreError::AnchorIndexOutOfRange:
            return "SdreError::AnchorIndexOutOfRange";
        case SdreError::BadStateDim:
            return "SdreError::BadStateDim";
        case SdreError::BadInputDim:
            return "SdreError::BadInputDim";
        case SdreError::NonFiniteAnchor:
            return "SdreError::NonFiniteAnchor";
    }
    return "SdreError::Unknown";
}

}  // namespace jihad::gnc
