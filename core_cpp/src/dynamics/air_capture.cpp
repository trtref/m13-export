// SPDX-License-Identifier: Apache-2.0
//
// jihad/dynamics/air_capture.cpp — implementation of the air-capture
// mass-flow primitive for air-breathing propulsion.
//
// @req SR-DSN-AIRCAP-001 SR-DSN-AIRCAP-002 SR-DSN-AIRCAP-003
//
// CATEGORY: design_only
//
// Formulas (cited at each step):
//
//   ṁ_air = ρ_∞ · V_∞ · A_capture · η_capture        (Heiser & Pratt §2.5.1)
//   η_α(α) = cos^n(|α|),   |α| < α_crit               (Heiser & Pratt §2.5.3)
//   η_α(α) = collapse_factor,   |α| ≥ α_crit          (post-stall residual)
//   η_M(M) = max(0, 1 − slope · |M − M_design|)       (linear de-rate)
//   η_capture = baseline · η_α · η_M                  (Hill & Peterson Ch. 4)

#include "jihad/dynamics/air_capture.hpp"

#include <algorithm>
#include <cmath>
#include <sstream>

namespace jihad::dynamics {

namespace {

// Verdict combination — priority order:
//   Separated > OffDesignMach > HighAlphaLoss > Nominal.
//
// Implemented as an ordered if-cascade rather than a bitmask because the
// enum is open to future additions and ordering is the only invariant
// the public API guarantees.
AirCaptureVerdict combine_verdicts(AirCaptureVerdict aoa,
                                   AirCaptureVerdict mach) {
    if (aoa == AirCaptureVerdict::Separated
        || mach == AirCaptureVerdict::Separated) {
        return AirCaptureVerdict::Separated;
    }
    if (aoa == AirCaptureVerdict::OffDesignMach
        || mach == AirCaptureVerdict::OffDesignMach) {
        return AirCaptureVerdict::OffDesignMach;
    }
    if (aoa == AirCaptureVerdict::HighAlphaLoss
        || mach == AirCaptureVerdict::HighAlphaLoss) {
        return AirCaptureVerdict::HighAlphaLoss;
    }
    return AirCaptureVerdict::Nominal;
}

// Throw helper that builds an informative message with the offending field
// name and value.
[[noreturn]] void throw_bad_field(const char* field, Scalar value,
                                  const char* requirement) {
    std::ostringstream oss;
    oss << "AirCapture: " << field << " = " << static_cast<double>(value)
        << " violates requirement (" << requirement << ")";
    throw AirCaptureError(oss.str());
}

}  // namespace

// ---------------------------------------------------------------------------
// Spec validation — throws AirCaptureError on any non-physical field.
// ---------------------------------------------------------------------------
void validate_air_capture_spec(const AirCaptureSpec& spec) {
    if (!(spec.capture_area_m2 > Scalar(0))) {
        throw_bad_field("capture_area_m2", spec.capture_area_m2, "> 0");
    }
    if (!(spec.baseline_efficiency >= Scalar(0)
          && spec.baseline_efficiency <= Scalar(1))) {
        throw_bad_field("baseline_efficiency", spec.baseline_efficiency,
                        "in [0, 1]");
    }
    if (!(spec.aoa_loss_exponent >= Scalar(0))) {
        throw_bad_field("aoa_loss_exponent", spec.aoa_loss_exponent, ">= 0");
    }
    if (!(spec.aoa_critical_rad > Scalar(0))) {
        throw_bad_field("aoa_critical_rad", spec.aoa_critical_rad, "> 0");
    }
    if (!(spec.capture_collapse_factor >= Scalar(0)
          && spec.capture_collapse_factor <= Scalar(1))) {
        throw_bad_field("capture_collapse_factor",
                        spec.capture_collapse_factor, "in [0, 1]");
    }
    if (!(spec.mach_loss_slope >= Scalar(0))) {
        throw_bad_field("mach_loss_slope", spec.mach_loss_slope, ">= 0");
    }
}

// ---------------------------------------------------------------------------
// Main computation — see header for the physical model.
// ---------------------------------------------------------------------------
AirCaptureResult compute_air_capture(const AirCaptureSpec& spec,
                                     const AirCaptureInputs& inputs) {
    // (1) Spec validation.
    validate_air_capture_spec(spec);

    // (2) Per-call input validation.  Zero is physically meaningful
    //     (stationary case, vacuum case) so only strictly negative
    //     values are rejected.
    if (!(inputs.density_kg_m3 >= Scalar(0))) {
        throw_bad_field("inputs.density_kg_m3", inputs.density_kg_m3, ">= 0");
    }
    if (!(inputs.velocity_m_s >= Scalar(0))) {
        throw_bad_field("inputs.velocity_m_s", inputs.velocity_m_s, ">= 0");
    }

    // (3) Angle-of-attack factor — Heiser & Pratt §2.5.3.
    //     |α| ≥ α_crit  →  separated, η_α collapses to residual.
    //     |α| < α_crit  →  η_α = cos^n(|α|).
    const Scalar abs_aoa = std::abs(inputs.aoa_rad);

    Scalar aoa_factor;
    AirCaptureVerdict verdict_aoa;
    if (abs_aoa >= spec.aoa_critical_rad) {
        aoa_factor = spec.capture_collapse_factor;
        verdict_aoa = AirCaptureVerdict::Separated;
    } else {
        aoa_factor = std::pow(std::cos(abs_aoa), spec.aoa_loss_exponent);
        if (abs_aoa > Scalar(0.8) * spec.aoa_critical_rad) {
            verdict_aoa = AirCaptureVerdict::HighAlphaLoss;
        } else {
            verdict_aoa = AirCaptureVerdict::Nominal;
        }
    }

    // (4) Mach off-design factor — linear de-rate disabled when
    //     mach_design == 0 (caller opts out of the term).
    Scalar mach_factor;
    AirCaptureVerdict verdict_mach;
    if (spec.mach_design > Scalar(0)) {
        const Scalar mach_dev = std::abs(inputs.mach - spec.mach_design);
        mach_factor = std::max(Scalar(0),
                               Scalar(1) - spec.mach_loss_slope * mach_dev);
        if (mach_factor < Scalar(0.80)) {
            verdict_mach = AirCaptureVerdict::OffDesignMach;
        } else {
            verdict_mach = AirCaptureVerdict::Nominal;
        }
    } else {
        mach_factor = Scalar(1);
        verdict_mach = AirCaptureVerdict::Nominal;
    }

    // (5) Effective efficiency η_capture = baseline · η_α · η_M.
    const Scalar eff = spec.baseline_efficiency * aoa_factor * mach_factor;

    // (6) Captured mass flow ṁ_air = ρ_∞ · V_∞ · A_capture · η_capture.
    const Scalar mdot = inputs.density_kg_m3 * inputs.velocity_m_s
                        * spec.capture_area_m2 * eff;

    // (7) Combine verdicts under the documented priority order.
    const AirCaptureVerdict verdict = combine_verdicts(verdict_aoa, verdict_mach);

    // (8) Populate and return the result.
    AirCaptureResult out;
    out.mass_flow_kg_s = mdot;
    out.effective_efficiency = eff;
    out.aoa_factor = aoa_factor;
    out.mach_factor = mach_factor;
    out.verdict = verdict;
    return out;
}

}  // namespace jihad::dynamics
