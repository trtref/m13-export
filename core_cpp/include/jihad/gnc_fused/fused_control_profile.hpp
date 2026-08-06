/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// Generic causal control profile for the Fused Reserve GNC.
//
// The profile describes behaviour; it never identifies a rocket. A catalog
// entry may therefore configure the same state machine for any airframe.
// Mission trajectory tables remain outside this profile.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/types.hpp"
#include "jihad/gnc_fused/fused_control.hpp"
#include "jihad/gnc_fused/fused_gain_schedule.hpp"
#include "jihad/gnc_fused/fused_guidance_accel_feedback.hpp"
#include "jihad/gnc_fused/fused_phase_map.hpp"

#include <array>
#include <cstddef>
#include <cstdint>
#include <vector>

namespace jihad::gnc_fused {

enum class FrgPressureRegime : std::uint8_t {
    Nominal = 0,
    LaunchHold = 1,
    PrePeakLowQ = 2,
    PrePeakHighQ = 3,
    PostPeak = 4,
    TerminalRisingQ = 5,
    TerminalFallingQ = 6,
};

// Coordinate used by the launch/reset gate.  The generic planar metric is
// retained for non-legacy vehicles.  Raj's executable law gates on |Xm| in
// its fixed firing frame (PILOT.CPP:772), so that policy must be explicit
// rather than silently replaced by horizontal distance.
enum class FrgLaunchDistanceMetric : std::uint8_t {
    PlanarDistance = 0,
    FiringFrameLongitudinal = 1,
};

inline constexpr std::size_t kFrgPressureRegimeCount = 7;
// Source laws may contain several independent q-interval branches inside one
// causal pressure regime. Eight bounded slots cover the recovered Raj law's
// five pre-peak branches while remaining a fixed-size, allocation-free hot
// path resource.
inline constexpr std::size_t kFrgRegimeBandCount = 8;
// Optional bounded Mach×altitude overlay for one resolved gain channel.
// Values are row-major [mach][altitude], matching Raj look2_binlxpw.
struct FrgGainSurface2D {
    bool enabled = false;
    // Signed multiplier applied after interpolation. This lets two physical
    // channels share one authored table while retaining their exact control-
    // law scaling (for example Raj terminal yaw = 1.15/1.20 × pitch Ki).
    jihad::Scalar output_scale = 1;
    std::vector<jihad::Scalar> mach_axis;
    std::vector<jihad::Scalar> altitude_axis_m;
    std::vector<jihad::Scalar> values;

    jihad::Scalar eval(jihad::Scalar mach,
                       jihad::Scalar altitude_m) const noexcept;
};

// Which Mach coordinate an authored `gain_surfaces` Mach axis is calibrated
// in. This is a MEANING contract, not a unit conversion: the axis numbers are
// identical either way, so feeding the wrong coordinate silently reads a
// different table cell instead of failing (Rule #102, Rule #119).
enum class FrgSurfaceMachCoordinate : std::uint8_t {
    // Normal system behaviour: the authoritative air-data Mach number.
    PhysicalMach = 0,
    // Source-compatibility behaviour: Raj v4 does NOT model Mach. PILOT.CPP:194
    // computes `mach330 = Vm_t / 330.` against a FIXED reference speed and its
    // own comment says so -- "in oc mach isn't modeling". `Mach_table`
    // (PILOT.CPP:35 = {0.5, 3, 4 ... 15}) is calibrated in THOSE units and is
    // copied verbatim into the catalog, so indexing it with true Mach reads the
    // wrong cell wherever the local speed of sound differs from the reference.
    RecoveredV4FixedReferenceSpeed = 1,
};

struct FrgLaunchGateConfig {
    bool enabled = false;
    // Some vehicles deliberately soften the zero-authority -> active-law
    // edge. Raj v4 does not: PILOT.CPP evaluates the selected low-q gain page
    // immediately after the launch gate opens.
    bool blend_gains_from_neutral_on_release = false;
    jihad::Scalar max_hold_time_s = 0;
    jihad::Scalar max_hold_downrange_m = 0;
    FrgLaunchDistanceMetric distance_metric =
        FrgLaunchDistanceMetric::PlanarDistance;

    bool active() const noexcept {
        return enabled && max_hold_time_s >= jihad::Scalar{0} &&
               max_hold_downrange_m >= jihad::Scalar{0};
    }
};

enum class FrgControlPressureCoordinate : std::uint8_t {
    // Normal system behaviour: consume the authoritative plant/air-data qbar.
    PhysicalDynamicPressure = 0,
    // Source-compatibility behaviour: Raj v4 PILOT.CPP::DynPress computes
    // V^2 / 2^f(h) in N/cm^2.  The runtime exposes it in Pa-equivalent scale
    // (*10000) so every downstream threshold remains SI-typed.
    RecoveredV4ControllerCoordinate = 1,
};

struct FrgPressureTrackingConfig {
    bool enabled = false;
    FrgControlPressureCoordinate coordinate =
        FrgControlPressureCoordinate::PhysicalDynamicPressure;
    // Physical q-bar in Pa. These floors replace the unsafe 1 Pa launch floor
    // only while this profile is active.
    jihad::Scalar q_floor_pa = 10;
    jihad::Scalar boost1_q_floor_pa = 300;
    jihad::Scalar boost_low_q_threshold_pa = 160000;
    std::uint16_t boost_falling_confirm_samples = 6;
    std::uint16_t terminal_falling_confirm_samples = 4;

    bool active() const noexcept { return enabled; }
};

struct FrgPressureTrackingState {
    bool launch_released = false;
    bool q_initialized = false;
    jihad::Scalar previous_q_pa = 0;
    jihad::Scalar peak_q_pa = 0;
    std::uint16_t boost_falling_samples = 0;
    std::uint16_t terminal_falling_samples = 0;
    bool boost_peak_latched = false;
    bool terminal_falling_latched = false;
    bool phase_initialized = false;
    SixPhase previous_phase = SixPhase::Boost1;
    FrgPressureRegime regime = FrgPressureRegime::Nominal;
    // Fixed launch-frame azimuth captured from the first accepted navigation
    // attitude.  It is state, not a duplicated mission scalar: subsequent
    // tip-off/yaw motion cannot rotate Raj's firing-frame Xm gate.
    bool launch_firing_azimuth_initialized = false;
    jihad::Scalar launch_firing_azimuth_rad = 0;

    void reset() noexcept { *this = {}; }
};

// Raj's executable Outputs() policy is a priority allocator in virtual-fin
// space followed by a per-physical-fin clamp. It is not an actuator hard stop
// and it is not the primary system's moment allocator. Keeping it in the
// FRG-only causal profile preserves both meanings and keeps the separated path
// bit-identical.
struct FrgOutputAllocationConfig {
    bool enabled = false;
    jihad::Scalar channel_budget_rad = 0;
    jihad::Scalar minimum_yaw_rad = 0;
    jihad::Scalar minimum_pitch_rad = 0;
    jihad::Scalar minimum_roll_rad = 0;
    jihad::Scalar fin_limit_rad = 0;
    jihad::Scalar terminal_fin_limit_rad = 0;
    jihad::Scalar terminal_fin_limit_qbar_pa = 0;
    bool zero_pitch_yaw_in_ballistic = false;

    // Boost-1 low-q alpha protection (PILOT.CPP::Outputs). The latch is
    // caller-owned in FusedGnc; these fields contain policy only.
    bool boost_alpha_roll_guard_enabled = false;
    jihad::Scalar boost_alpha_guard_start_s = 0;
    jihad::Scalar boost_alpha_guard_qbar_pa = 0;
    jihad::Scalar boost_alpha_trip_rad = 0;
    jihad::Scalar boost_alpha_roll_limit_rad = 0;

    bool active() const noexcept { return enabled; }
};

struct FrgRegimeGainPage {
    bool enabled = false;
    jihad::Scalar q_min_pa = 0;
    jihad::Scalar q_max_pa = 0;  // <= 0 means unbounded
    FrgPhaseSchedule schedule;
    std::array<FrgGainSurface2D, kFrgGainChannelCount> gain_surfaces{};

    bool contains(jihad::Scalar q_pa) const noexcept {
        return enabled && q_pa >= q_min_pa &&
               (q_max_pa <= jihad::Scalar{0} || q_pa < q_max_pa);
    }
    FrgThreeLoopGains resolve(jihad::Scalar mach, jihad::Scalar altitude_m,
                              jihad::Scalar q_pa) const noexcept;
};

class FrgRegimeGainSchedule {
   public:
    FrgRegimeGainPage& page(SixPhase phase, FrgPressureRegime regime,
                            std::size_t band = 0) noexcept {
        return pages_[index(phase, regime, band)];
    }
    const FrgRegimeGainPage& page(SixPhase phase,
                                  FrgPressureRegime regime,
                                  std::size_t band = 0) const noexcept {
        return pages_[index(phase, regime, band)];
    }
    const FrgRegimeGainPage* select(
        SixPhase phase, FrgPressureRegime regime,
        jihad::Scalar q_pa) const noexcept {
        for (std::size_t band = 0; band < kFrgRegimeBandCount; ++band) {
            const auto& candidate = page(phase, regime, band);
            if (candidate.contains(q_pa)) return &candidate;
        }
        return nullptr;
    }
    // True only when enabled bands cover [0,+inf) contiguously. The active
    // causal law must never escape to a legacy phase table through a gap.
    bool covers(SixPhase phase, FrgPressureRegime regime) const noexcept;

   private:
    static constexpr std::size_t index(SixPhase phase,
                                       FrgPressureRegime regime,
                                       std::size_t band) noexcept {
        return (static_cast<std::size_t>(phase) * kFrgPressureRegimeCount +
                static_cast<std::size_t>(regime)) *
                   kFrgRegimeBandCount +
               band;
    }
    std::array<FrgRegimeGainPage,
               7 * kFrgPressureRegimeCount * kFrgRegimeBandCount>
        pages_{};
};

template <typename T>
class FrgPhaseProfileSchedule {
   public:
    T& page(SixPhase phase) noexcept {
        return pages_[static_cast<std::size_t>(phase)];
    }
    const T& page(SixPhase phase) const noexcept {
        return pages_[static_cast<std::size_t>(phase)];
    }

   private:
    std::array<T, 7> pages_{};
};

struct FrgCausalControlProfile {
    bool enabled = false;
    FrgLaunchGateConfig launch_gate;
    FrgPressureTrackingConfig pressure_tracking;
    FrgRegimeGainSchedule regime_gains;
    FrgPhaseProfileSchedule<FrgRateFilterConfig> rate_filters;
    FrgPhaseProfileSchedule<FrgRollLoopConfig> roll_loops;
    FrgPhaseProfileSchedule<FrgControlFrameConfig> frames;
    FrgPhaseProfileSchedule<FrgInnerRateIntegratorConfig>
        inner_rate_integrators;
    FrgPhaseProfileSchedule<FrgAccelFeedbackConfig> accel_feedback;
    FrgOutputAllocationConfig output_allocation;
    // Coordinate the `gain_surfaces` Mach axes are authored in, and the fixed
    // reference speed used when that coordinate is the recovered v4 one. The
    // default keeps physical Mach, so no existing vehicle changes behaviour.
    FrgSurfaceMachCoordinate surface_mach_coordinate =
        FrgSurfaceMachCoordinate::PhysicalMach;
    jihad::Scalar surface_mach_reference_speed_mps = 330;

    bool active() const noexcept { return enabled; }
    bool complete() const noexcept;
};

// Resolve the source-executed Boost-1 pitch-inner-loop gate. PILOT.CPP:969
// starts out_integ_wz only after pik_q latches; PILOT.CPP:986-988 integrates
// it unconditionally in Boost-2. Keeping this in the generic causal profile
// avoids a vehicle-name branch or a reference-run time threshold.
FrgInnerRateIntegratorConfig frg_resolve_inner_rate_integrator(
    const FrgInnerRateIntegratorConfig& authored, SixPhase phase,
    bool boost_peak_latched) noexcept;

// Apply the Raj Outputs() channel-priority policy before inverse mixing.
// `boost_peak_latched` is the typed modern equivalent of legacy pik_q and
// `boost_alpha_guard_latched` is the caller-owned equivalent of flag_alfa.
FrgFinDeflections frg_shape_virtual_output(
    const FrgOutputAllocationConfig& cfg, SixPhase phase,
    bool boost_peak_latched, const jihad::gnc::NavState& nav,
    jihad::Scalar q_dynamic_pa, bool& boost_alpha_guard_latched,
    const FrgFinDeflections& input) noexcept;

// Apply the physical-fin command cap after inverse mixing. This is deliberately
// separate from the actuator state envelope: legacy Outputs() capped the
// command while the second-order servo state itself had no position hard stop.
jihad::gnc::StoredVec4 frg_limit_physical_fins(
    const FrgOutputAllocationConfig& cfg, SixPhase phase,
    jihad::Scalar q_dynamic_pa,
    const jihad::gnc::StoredVec4& input) noexcept;

FrgPressureRegime frg_update_pressure_regime(
    const FrgLaunchGateConfig& launch,
    const FrgPressureTrackingConfig& cfg,
    FrgPressureTrackingState& state,
    SixPhase phase,
    const jihad::gnc::NavState& nav,
    jihad::Scalar q_dynamic_pa) noexcept;

jihad::Scalar frg_effective_qbar(
    const FrgPressureTrackingConfig& cfg,
    SixPhase phase,
    jihad::Scalar q_dynamic_pa) noexcept;

jihad::Scalar frg_control_pressure_coordinate_pa(
    const FrgPressureTrackingConfig& cfg,
    const jihad::gnc::NavState& nav,
    jihad::Scalar altitude_msl_m,
    jihad::Scalar physical_q_dynamic_pa) noexcept;

}  // namespace jihad::gnc_fused
