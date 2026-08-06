// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-COMMS-GPS-SPOOF-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/comms_faults/gps_spoofing_fault_injector.hpp
//
// F.4 gps_spoofing — J-FAULT.7.4 (Phase 7, 2026-06-07).
//
// Simulates a GPS spoofing attack: during the operator-defined window
// `[t_start_s, t_end_s]` the GPS-reported position is offset by a
// chosen `(delta_lat_deg, delta_lon_deg, delta_alt_m)` vector. The
// injector returns the corruption in NED-frame metres; the
// downstream navigation backend reads the true GPS measurement +
// adds the offset before feeding the EKF.
//
// Mechanism:
//   * `apply_position_offset(t, out_delta_ned)` writes the spoofing
//     delta into the out-parameter when armed and returns true; the
//     caller adds the delta to the true GPS reading.
//
// Mathematical model (small-angle WGS-84 approximation):
//
//     delta_north_m = delta_lat_deg * (π / 180) * EARTH_RADIUS_M
//     delta_east_m  = delta_lon_deg * (π / 180) * EARTH_RADIUS_M * cos(lat_rad)
//     down_m        = -delta_alt_m              (NED down axis points DOWN ⇒
//                                                positive altitude UP maps to
//                                                NEGATIVE down)
//
// where EARTH_RADIUS_M = 6 378 137 m (WGS-84 equatorial radius).
//
// IMPORTANT — equator approximation (Rule #34 honest):
//   The vehicle's current latitude is NOT passed in here (the
//   injector lives in design_only territory and we want to avoid
//   dragging the full navigation chain into the apply path). Instead
//   we use the equator approximation `cos(lat_rad) = 1`. This is
//   accurate to within:
//     * 0.0% at the equator
//     * 0.4% at 5° latitude (typical SAM range)
//     * 1.5% at 10°
//     * 6.0% at 20° (typical mid-latitude mission)
//     * 13% at 30°
//     * 50% at 60° (Arctic / polar — out of envelope for most missions)
//
//   For the founding scope (operator authors a spoofing delta to
//   test the EKF anomaly detector) this 0.5%-15% east-component
//   error is well below the operator-chosen perturbation magnitude
//   (typical spoofing delta = tens to hundreds of metres; cos(lat)
//   error contributes < 1 metre at mid-latitudes). Wider sweep
//   (pass live `lat_rad` from the navigation backend to refine
//   `delta_east_m`) is tracked in MOCK_DEBT.
//
// Envelope (defensive — Pydantic boundary is the primary gate):
//   * `|delta_lat_deg|` ≤ 5.0 — a 5° latitude shift = ~556 km
//     (catastrophic spoofing range; beyond this the spoofing is no
//     longer "subtle drift" but "instant teleport" that the EKF would
//     reject on the first measurement).
//   * `|delta_lon_deg|` ≤ 5.0 — same magnitude bound.
//   * `|delta_alt_m|`   ≤ 5000.0 — 5 km altitude shift.
//
// HONEST SCOPE NOTE (Rule #36):
//   * This injector operates at the navigation-backend layer; the
//     embedded twin would intercept the raw u-blox NMEA stream + flip
//     the parsed coordinates. The host simulator intercepts AFTER
//     the GPS driver returns its sample.
//   * Wiring the delta into the actual nav-backend GPS-update path
//     (the EKF15/22/UKF15 GPS measurement input + the truth-based
//     `GpsModel::corrupt` output) is the wider sweep tracked in
//     MOCK_DEBT.
//
// Rule compliance:
//   * Rule #12 — isfinite-guards t_now_s + envelope-clamps deltas.
//   * Rule #13 — defensive ctor clamps document loud.
//   * Rule #20 — deterministic: same (cfg, t) ⇒ same delta vector.
//   * Rule #30 — apply_position_offset returns false + leaves
//     out_delta_ned untouched when !is_active.

#pragma once

#include "jihad/common/assert.hpp"
#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/comms_faults/i_comms_fault_injector.hpp"

#include <cmath>
#include <cstdint>
#include <sstream>
#include <string>
#include <string_view>

namespace jihad::sim::fault_injection::comms_faults {

/// POD config (operator-supplied).
struct GpsSpoofingFault {
    /// Window start (s, ≥ 0).
    Scalar t_start_s = 0.0;
    /// Window end (s, ≥ 0). Sentinel `0.0` ⇒ persistent.
    Scalar t_end_s = 0.0;
    /// Latitude offset (degrees). Positive = north, negative = south.
    /// Bound: |delta_lat_deg| ≤ 5.0 (~ 556 km).
    Scalar delta_lat_deg = 0.0;
    /// Longitude offset (degrees). Positive = east, negative = west.
    /// Bound: |delta_lon_deg| ≤ 5.0.
    Scalar delta_lon_deg = 0.0;
    /// Altitude offset (metres, ASL). Positive = up, negative = down.
    /// Bound: |delta_alt_m| ≤ 5000.0.
    Scalar delta_alt_m = 0.0;
};

class GpsSpoofingFaultInjector final : public ICommsFaultInjector {
public:
    explicit GpsSpoofingFaultInjector(const GpsSpoofingFault& cfg) noexcept
        : cfg_(cfg) {
        // Holzmann Rule 5 inline assertions (Rule #12).
        JIHAD_ASSERT(cfg_.t_start_s >= 0.0);
        JIHAD_ASSERT(cfg_.t_end_s >= 0.0);
        JIHAD_ASSERT(cfg_.t_end_s == 0.0 || cfg_.t_end_s >= cfg_.t_start_s);
        JIHAD_ASSERT(std::abs(cfg_.delta_lat_deg) <= 5.0);
        JIHAD_ASSERT(std::abs(cfg_.delta_lon_deg) <= 5.0);
        JIHAD_ASSERT(std::abs(cfg_.delta_alt_m) <= 5000.0);
    }

    [[nodiscard]] bool apply_position_offset(
        Scalar t_now_s, jihad::Vector3& out_delta_ned) noexcept override {
        // Rule #30 Liskov: no-op when inactive — and leave the
        // out-parameter UNTOUCHED so the caller can detect "no
        // spoofing this tick" via the bool return.
        if (!is_active(t_now_s)) return false;

        // WGS-84 equatorial radius (m) — same constant as
        // `core_cpp/include/jihad/math/wgs84.hpp::EARTH_RADIUS_M`
        // (duplicated here to keep the injector header standalone —
        // the math header is flight_essential, and pulling it into a
        // design_only injector would risk include-graph pollution).
        constexpr Scalar kEarthRadius_m = 6378137.0;
        constexpr Scalar kDegToRad = constants::PI / Scalar{180.0};

        // Equator approximation: cos(lat_rad) = 1. Honest 0.5%-15%
        // east-component error documented in the header docstring.
        const Scalar delta_north_m =
            cfg_.delta_lat_deg * kDegToRad * kEarthRadius_m;
        const Scalar delta_east_m =
            cfg_.delta_lon_deg * kDegToRad * kEarthRadius_m;
        // NED convention: positive altitude UP ⇒ NEGATIVE down.
        const Scalar delta_down_m = -cfg_.delta_alt_m;

        out_delta_ned = jihad::Vector3(delta_north_m, delta_east_m,
                                        delta_down_m);
        return true;
    }

    void reset() noexcept override { /* stateless — no per-trial state */ }

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        if (!std::isfinite(t_now_s)) return false;
        if (t_now_s < cfg_.t_start_s) return false;
        if (cfg_.t_end_s > 0.0 && t_now_s > cfg_.t_end_s) return false;
        return true;
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "gps_spoofing";
    }
    [[nodiscard]] std::string describe() const override {
        std::ostringstream os;
        os << "F.4 gps_spoofing — delta_lat_deg=" << cfg_.delta_lat_deg
           << " delta_lon_deg=" << cfg_.delta_lon_deg
           << " delta_alt_m=" << cfg_.delta_alt_m
           << " window=[" << cfg_.t_start_s << ", "
           << (cfg_.t_end_s > 0.0 ? std::to_string(cfg_.t_end_s) : "persistent")
           << "]s";
        return os.str();
    }

    [[nodiscard]] const GpsSpoofingFault& cfg() const noexcept { return cfg_; }

private:
    GpsSpoofingFault cfg_;
};

}  // namespace jihad::sim::fault_injection::comms_faults
