// SPDX-License-Identifier: Apache-2.0
// @req SR-TIM-003 @req SR-PER-005
// CATEGORY: flight_essential

// jihad/calibration/pitot_zero.hpp — Pitot-tube zero-point calibration.
//
// At rest with a covered pitot port, the differential pressure transducer
// outputs a small DC offset (electronics + transducer asymmetry). This
// offset must be subtracted from in-flight readings or false IAS will
// be reported.
//
// Calibration procedure:
//   1) Cover pitot port (or ensure zero airflow).
//   2) Collect N samples of differential pressure (Pa).
//   3) Estimate mean offset and noise sigma.
//
// Optional temperature compensation: linear fit q_offset(T) = a + b·T.
// Useful when zero offset drifts measurably with thermal soak.

#pragma once

#include "jihad/common/assert.hpp"
#include "jihad/common/types.hpp"

#include <cmath>
#include <vector>

namespace jihad::calibration {

// Physical envelope for ambient temperature feeding the linear T-comp
// (Rule #32). MS4525DO datasheet operating range: -25..+85 °C; military
// pitot-tube tooling commonly tested -55..+125 °C. ±150 °C is the outer
// hull that still keeps the linear extrapolation defensible and rejects
// garbage like sensor-comm corruption.
inline constexpr Scalar kPitotAmbientTempMin_C = -150.0;
inline constexpr Scalar kPitotAmbientTempMax_C =  150.0;

// Calibration result.
struct PitotZeroCalibration {
    Scalar offset_pa = 0.0;          // mean differential pressure at rest
    Scalar offset_slope_pa_per_c = 0.0;  // dq/dT (Pa/°C), linear comp
    Scalar noise_sigma_pa = 0.0;     // sample stddev (post-mean)
    int    samples_used = 0;
    bool   has_temperature_fit = false;

    // Apply correction to a raw reading.
    //
    // Rule #12 / Rule #32 placement note (asymmetric input handling):
    //
    //   * q_raw_pa is a MEASUREMENT — same propagate-to-validator
    //     contract as AccelCalibration::apply / MagCalibration::apply.
    //     A NaN pressure reading flows forward so the air-data EKF
    //     branch rejects it with diagnostic context (which port).
    //
    //   * temperature_c is METADATA — the EKF never gates on it
    //     directly, so a garbage 1e10 °C from a corrupt I²C burst
    //     would silently corrupt the linear extrapolation
    //     `offset_pa + slope · T`, feeding an absurd offset (and
    //     therefore airspeed) downstream with the root cause
    //     invisible. The envelope assert here makes the metadata
    //     fault root-cause-visible. Skipped when has_temperature_fit
    //     is false (legacy constant-offset path).
    Scalar apply(Scalar q_raw_pa, Scalar temperature_c = 0.0) const {
        if (has_temperature_fit) {
            JIHAD_ASSERT(std::isfinite(temperature_c));
            JIHAD_ASSERT(temperature_c >= kPitotAmbientTempMin_C &&
                         temperature_c <= kPitotAmbientTempMax_C);
        }
        const Scalar offset = has_temperature_fit
            ? (offset_pa + offset_slope_pa_per_c * temperature_c)
            : offset_pa;
        return q_raw_pa - offset;
    }
};

// ---------------------------------------------------------------------------
// Mean / sigma over N samples (no temperature dependence).
// Throws std::invalid_argument if samples.empty().
// ---------------------------------------------------------------------------
PitotZeroCalibration fit_zero_offset(const std::vector<Scalar>& q_samples_pa);

// ---------------------------------------------------------------------------
// Linear T-comp fit:  q_offset(T) = a + b·T   (a = offset_pa, b = slope)
// Requires N ≥ 2 samples and var(temperatures) > 1e-3 °C² for the slope to
// be meaningful; otherwise the slope is zero and the result reduces to
// `fit_zero_offset`.
// ---------------------------------------------------------------------------
PitotZeroCalibration fit_zero_offset_with_temperature(
    const std::vector<Scalar>& q_samples_pa,
    const std::vector<Scalar>& temperatures_c);

}  // namespace jihad::calibration
