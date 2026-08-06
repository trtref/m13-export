/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// jihad/dynamics/aerodynamics.cpp — Implementation of AerodynamicsModel.
//
// CATEGORY: flight_essential

#include "jihad/dynamics/aerodynamics.hpp"
#include "jihad/common/no_exceptions.hpp"
#include "jihad/common/physical_envelope.hpp"
#include "jihad/dynamics/fin_loss.hpp"  // J-FAULT.2.3 — optional permanent fin-loss physics
#include "jihad/math/quaternion.hpp"

#include "jihad/dynamics/high_mach_aero.hpp"  // R3.8.7 — Newtonian CA correction

#include <algorithm>
#include <cmath>

namespace jihad::dynamics {

// ===========================================================================
// Constants matching aerodynamics.py
// ===========================================================================
namespace {
constexpr Scalar MIN_AIRSPEED_FOR_AERO = 5.0;
constexpr Scalar HIGH_ALPHA_THRESHOLD = 0.5235987755982988;  // 30° in radians
constexpr Scalar CD_CROSSFLOW = 1.2;
constexpr Scalar GAMMA_AIR = 1.4;
constexpr Scalar R_AIR = 287.05;
constexpr Scalar SUTHERLAND_C1 = 1.458e-6;
constexpr Scalar SUTHERLAND_S = 110.4;
}  // namespace

// ===========================================================================
// Construction
// ===========================================================================
AerodynamicsModel::AerodynamicsModel(AerodynamicsConfig config,
                                     AeroTables tables)
    : cfg_(std::move(config)), tables_(std::move(tables)) {
    if (cfg_.S_ref <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "AerodynamicsModel: reference_area (S_ref) must be > 0."));
    }
    if (cfg_.L_ref <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "AerodynamicsModel: reference_length (L_ref) must be > 0."));
    }
    // Rule #32 — physical envelope. `L_ref` is the axial characteristic
    // length used by the Reynolds-number calculation. Pitch/yaw moment
    // coefficients are based on caliber and therefore use `D_body` below.
    // Keeping the two quantities explicit prevents the same vehicle from
    // changing physics according to which construction path built it.
    physical_envelope::assert_vehicle_aero_reference_length_m(cfg_.L_ref);
    if (cfg_.D_body <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "AerodynamicsModel: body diameter (D_body) must be > 0; it cannot "
            "be inferred from the axial Reynolds length L_ref."));
    }
    switch (cfg_.damping_rate_reference) {
        case DampingRateReference::CoordinateRelative:
        case DampingRateReference::Inertial:
            break;
        default:
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "AerodynamicsModel: unsupported damping-rate reference."));
    }
    switch (cfg_.ca_reynolds_coordinate) {
        case CAReynoldsCoordinate::Dimensionless:
        case CAReynoldsCoordinate::RhoVelocityOverMuPerMeter:
            break;
        default:
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "AerodynamicsModel: unsupported CA Reynolds-coordinate "
                "semantics."));
    }
    switch (cfg_.sideslip_angle_policy) {
        case SideslipAnglePolicy::ThreeDimensionalVelocity:
        case SideslipAnglePolicy::AxialYawPlane:
            break;
        default:
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "AerodynamicsModel: unsupported sideslip-angle policy."));
    }
    switch (cfg_.ca_angle_policy) {
        case CAAnglePolicy::TotalAngle:
        case CAAnglePolicy::PitchPlaneAlpha:
            break;
        default:
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "AerodynamicsModel: unsupported CA angle policy."));
    }
    // Rule #32 — physical envelope (Page 1.2 frame diameter).
    physical_envelope::assert_vehicle_frame_diameter_m(cfg_.D_body);
    // J-R7.34.PAGE17-ENVELOPE-FOLLOWUP — Rule #32 closure for the
    // Page 1.7 aero scalars. Pre-fix the ctor had ZERO checks on
    // `CA_multiplier` (consumed unconditionally at line ~235 with
    // `CA *= cfg_.CA_multiplier`) and `high_mach_cone_half_angle_deg`
    // (consumed at line ~220 in the hypersonic Newtonian blend, only
    // when `apply_high_mach_correction == true`), so a programmatic
    // caller bypassing `_make_aero`'s silent clamp at `presets.py:2772`
    // could pass `CA_multiplier = -1` (silently produces NEGATIVE drag →
    // physically nonsensical thrust-like contribution) or
    // `cone_half_angle = 90°` (sin²(90°) = 1 → CA_newton saturates at
    // Cp_max for every Mach — bypasses the intended low-angle slender-
    // body modulation). The full-envelope helpers reject both at the
    // ctor boundary. The cone-angle assert is gated on the feature flag
    // because the field is dead-data when the correction is off (default
    // legacy path); rejecting an unused field would be a false positive.
    physical_envelope::assert_vehicle_aero_ca_multiplier(cfg_.CA_multiplier);
    if (cfg_.apply_high_mach_correction) {
        physical_envelope::assert_vehicle_aero_high_mach_cone_half_angle_deg(
            cfg_.high_mach_cone_half_angle_deg);
    }
    if (!tables_.ca.is_valid() || !tables_.cn.is_valid() ||
        !tables_.cm.is_valid()) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "AerodynamicsModel: ca / cn / cm tables must be provided."));
    }
    if (tables_.launcher_support_caa.has_value() &&
        tables_.launcher_support_caa->ndim() != 2) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "AerodynamicsModel: launcher_support_caa must be a 2-D "
            "(Mach, Reynolds_per_m) table."));
    }
    if (tables_.cn.ndim() != 2 || tables_.cm.ndim() != 2) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "AerodynamicsModel: cn / cm tables must both be 2-D "
            "(Mach, alpha_deg)."));
    }
    if (tables_.cn.axes() != tables_.cm.axes()) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "AerodynamicsModel: cn / cm axes must match exactly; mixed "
            "signed-alpha and magnitude-table contracts are forbidden."));
    }

    if (tables_.cnq.has_value() && tables_.cnq->ndim() == 2) {
        const Scalar cnq_alpha_min = tables_.cnq->axis_min(1);
        const Scalar cnq_alpha_max = tables_.cnq->axis_max(1);
        cnq_uses_signed_alpha_ = cnq_alpha_min < 0.0 && cnq_alpha_max > 0.0;
    }

    const Scalar static_alpha_axis_min = tables_.cn.axis_min(1);
    const Scalar static_alpha_axis_max = tables_.cn.axis_max(1);
    if (static_alpha_axis_min < 0.0) {
        if (static_alpha_axis_max <= 0.0) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "AerodynamicsModel: a negative static-alpha axis must also "
                "contain positive alpha; negative-only tables have no "
                "defined runtime convention."));
        }
        static_coefficients_use_signed_alpha_ = true;
    }

    // R3.13b.5 — When motor pair mode is active, the off-table must
    // share dimensionality with ``ca`` so the runtime selection branch
    // does not need a per-tick mode check.
    if (tables_.ca_motor_off.has_value()) {
        if (!tables_.ca_motor_off->is_valid()) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "AerodynamicsModel: ca_motor_off provided but invalid."));
        }
        if (tables_.ca_motor_off->ndim() != tables_.ca.ndim()) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "AerodynamicsModel: ca and ca_motor_off must have the "
                "same dimensionality (both 2-D or both 3-D)."));
        }
    }

    // Derive bounds from CN/CM tables (axes 0=Mach, 1=alpha_deg).
    mach_min_ = tables_.cn.axis_min(0);
    mach_max_ = tables_.cn.axis_max(0);
    alpha_min_deg_ = tables_.cn.axis_min(1);
    alpha_max_deg_ = tables_.cn.axis_max(1);

    // Tighten with CA bounds (intersection of all CA tables, including
    // motor_off when present — ensures every per-tick lookup is in-range
    // regardless of which CA table the runtime selects).
    mach_min_ = std::max(mach_min_, tables_.ca.axis_min(0));
    mach_max_ = std::min(mach_max_, tables_.ca.axis_max(0));

    if (tables_.ca.ndim() >= 3) {
        reynolds_min_ = tables_.ca.axis_min(2);
        reynolds_max_ = tables_.ca.axis_max(2);
    }

    if (tables_.ca_motor_off.has_value()) {
        const auto& off = *tables_.ca_motor_off;
        mach_min_ = std::max(mach_min_, off.axis_min(0));
        mach_max_ = std::min(mach_max_, off.axis_max(0));
        if (off.ndim() >= 3) {
            reynolds_min_ = std::max(reynolds_min_, off.axis_min(2));
            reynolds_max_ = std::min(reynolds_max_, off.axis_max(2));
        }
    }

    // The recovered low-Mach contract extrapolates the first two *authored*
    // Mach slices directly. Do not synthesize a Mach-zero slice: although
    // algebraically equivalent in real arithmetic, that changes the float32
    // rounding boundary and drifts the executed coefficient by one ULP.
    // lookup_2d/lookup_3d already select the first authored interval for a
    // below-axis query. Keep the public/effective envelope at Mach zero so
    // telemetry and config overrides preserve the established policy.
    if (cfg_.low_mach_table_policy ==
        LowMachTablePolicy::LinearExtrapolateFirstInterval) {
        mach_min_ = Scalar{0};
    }

    // Delta bounds from fin effectiveness (if available).
    if (tables_.cn_delta.has_value()) {
        const auto& t = *tables_.cn_delta;
        const std::size_t delta_axis = (t.ndim() == 3) ? 2 : 1;
        const Scalar dmin = t.axis_min(delta_axis);
        const Scalar dmax = t.axis_max(delta_axis);
        const Scalar mabs = std::max(std::abs(dmin), std::abs(dmax));
        delta_min_deg_ = -mabs;
        delta_max_deg_ = mabs;
    }

    // Apply config overrides.
    if (cfg_.mach_min)
        mach_min_ = std::max(mach_min_, *cfg_.mach_min);
    if (cfg_.mach_max)
        mach_max_ = std::min(mach_max_, *cfg_.mach_max);
    if (cfg_.alpha_min_deg)
        alpha_min_deg_ = std::max(alpha_min_deg_, *cfg_.alpha_min_deg);
    if (cfg_.alpha_max_deg)
        alpha_max_deg_ = std::min(alpha_max_deg_, *cfg_.alpha_max_deg);
    if (cfg_.delta_min_deg)
        delta_min_deg_ = std::max(delta_min_deg_, *cfg_.delta_min_deg);
    if (cfg_.delta_max_deg)
        delta_max_deg_ = std::min(delta_max_deg_, *cfg_.delta_max_deg);
    if (cfg_.reynolds_min)
        reynolds_min_ = std::max(reynolds_min_, *cfg_.reynolds_min);
    if (cfg_.reynolds_max)
        reynolds_max_ = std::min(reynolds_max_, *cfg_.reynolds_max);

    if (alpha_min_deg_ > alpha_max_deg_) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "AerodynamicsModel: alpha bounds have an empty intersection."));
    }
    if (static_coefficients_use_signed_alpha_ && alpha_min_deg_ >= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "AerodynamicsModel: alpha_min_deg override removes the negative "
            "half of a signed static-alpha table."));
    }

    // Validate fin mapping.
    std::array<int, 4> sorted = cfg_.fin_channel_mapping;
    std::sort(sorted.begin(), sorted.end());
    for (int i = 0; i < 4; ++i) {
        if (sorted[i] != i + 1) {
      JIHAD_THROW_OR_TRAP(
          std::invalid_argument("AerodynamicsModel: fin_channel_mapping must "
                                "be a permutation of [1,2,3,4]."));
        }
    }
    for (int i = 0; i < 4; ++i) {
        fin_remap_[i] = cfg_.fin_channel_mapping[i] - 1;
    }
  needs_fin_remap_ = !(fin_remap_[0] == 0 && fin_remap_[1] == 1 &&
                       fin_remap_[2] == 2 && fin_remap_[3] == 3);

    // Set fin_effectiveness_3d hint based on the table dimension.
    if (tables_.cn_delta.has_value()) {
        tables_.fin_effectiveness_3d = (tables_.cn_delta->ndim() == 3);
    }
}

Scalar AerodynamicsModel::launcher_support_axial_coefficient(
    Scalar mach, Scalar reynolds_per_m) const {
    if (!tables_.launcher_support_caa.has_value()) {
        JIHAD_THROW_OR_TRAP(std::logic_error(
            "AerodynamicsModel: launcher-support CAA table is absent."));
    }
    if (!std::isfinite(mach) || mach < Scalar{0} ||
        !std::isfinite(reynolds_per_m) ||
        reynolds_per_m < Scalar{0}) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "AerodynamicsModel: launcher-support CAA query requires finite "
            "non-negative Mach and Reynolds_per_m."));
    }
    const auto& table = *tables_.launcher_support_caa;
    const auto& axes = table.axes();
    if (axes.size() != 2 || axes[0].size() < 2 || axes[1].size() < 2) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "AerodynamicsModel: launcher-support CAA requires a dense "
            "Mach x Reynolds_per_m table."));
    }

    // Source-faithful AERO.CPP::interpolm_ contract:
    //   1. the caller/query is binary32,
    //   2. Mach and Reynolds are clamped to the authored envelope,
    //   3. interpolation is Mach-first at the two Reynolds stations,
    //   4. the Reynolds blend is last, also in binary32.
    //
    // lookup_2d implements steps 3/4 with explicit float intermediates.
    // Clamp here because the general FRG lookup intentionally extrapolates
    // source intervals, while interpolm_ explicitly holds both CAA edges.
    float bounded_mach = static_cast<float>(mach);
    float bounded_reynolds = static_cast<float>(reynolds_per_m);
    bounded_mach = std::max(
        static_cast<float>(axes[0].front()),
        std::min(static_cast<float>(axes[0].back()), bounded_mach));
    bounded_reynolds = std::max(
        static_cast<float>(axes[1].front()),
        std::min(
            static_cast<float>(axes[1].back()),
            bounded_reynolds));
    return lookup_2d(
        table,
        static_cast<Scalar>(bounded_mach),
        static_cast<Scalar>(bounded_reynolds));
}

// ===========================================================================
// Static helper: quaternion → rotation matrix (body → NED)
// ===========================================================================
Matrix3 AerodynamicsModel::quaternion_to_rotation_matrix(const Vector4& q) {
    return math::quaternion_to_rotation_matrix(q);
}

// ===========================================================================
// Coefficient lookups
// ===========================================================================
Scalar AerodynamicsModel::get_axial_force_coeff(Scalar mach, Scalar alpha_deg,
                                                Scalar reynolds, bool motor_on,
                                                 Scalar mach_raw) const {
    // R3.13b.5 — Motor on/off CA pair selection.
    //
    // Mode A (legacy): ``ca_motor_off`` absent. ``ca`` is used for both
    //                  states; motor_on multiplier applied below.
    // Mode B (pair):   ``ca_motor_off`` present. Switch table by motor
    //                  state; multiplier suppressed (already baked into
    //                  the wind-tunnel data).
  const auto &ca_table = (motor_on || !tables_.ca_motor_off.has_value())
            ? tables_.ca
            : *tables_.ca_motor_off;

    Scalar CA{};
    if (tables_.ca_has_reynolds && ca_table.ndim() == 3) {
        const auto& axes = ca_table.axes();
        if (axes.size() != 3 || axes[1].empty()) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "AerodynamicsModel: CA Reynolds table requires a non-empty "
                "alpha axis."));
        }
        const Scalar alpha_query = std::clamp(
            std::abs(alpha_deg), axes[1].front(), axes[1].back());
        CA = lookup_3d_mach_first(ca_table, mach, alpha_query, reynolds,
                                  /*clamp_axis2=*/true);
    } else {
        CA = lookup_2d(ca_table, mach, std::abs(alpha_deg));
    }

    // ---- R3.8.7 — Hypersonic / real-gas correction ------------------------
    // When the toggle is on AND we are above the cross-over Mach, blend the
    // table-extrapolated CA with a modified-Newtonian estimate based on the
    // body's equivalent half-cone angle. This catches the regime where
    // small-body Cd extrapolations from supersonic tables (which typically
    // top out at Mach 5–6) become unphysical, by leaning on Anderson's
    // §3.4 Newtonian relation that is provably valid as M → ∞.
    //
    // Math:
    //   T_freestream  ≈ 216.65 K (US-standard above 11 km — the Mach > 5
    //                   regime is always above the troposphere)
    //   T_stagnation  = T_∞ · (1 + (γ-1)/2 · M²)
    //   γ_eff         = HighMachAero::gamma_effective(T_stag)
    //   Cp_max        = HighMachAero::cp_max_modified_newtonian(M, γ_eff)
    //   CA_newton     = Cp_max · sin²(θ_cone)
    //
    //   blend(M)      = clamp((M - Mx) / 2, 0, 1)
    //   CA            = (1 - blend) · CA_table + blend · CA_newton
    //
    // The blend ramps from 0% at the cross-over Mach ``Mx`` to 100% at
    // ``Mx + 2`` to keep the crossover continuous in CA (no integration
    // glitches at the hand-off). ``Mx`` defaults to the legacy Mach 5 but,
    // when ``cfg_.mach_high_correction_crossover`` is set, moves to the
    // rocket's actual table upper bound so the Newtonian estimate takes over
    // exactly where the supersonic table stops being valid — instead of
    // letting a Mach-3/4 table silently edge-clamp up to Mach 5. The blend
    // start is never below Mach 1 (tables top out at ≥ 3), so the Mach ≥ 1
    // precondition of ``cp_max_modified_newtonian`` always holds.
    //
    // @req SR-AER-HMA-005
    //
    // SAFETY FLOOR — the cross-over is clamped to >= Mach 1 because
    // ``HighMachAero::cp_max_modified_newtonian`` requires Mach >= 1 (a normal
    // shock only forms supersonically) and traps below it. A vehicle whose aero
    // table ceiling is subsonic (rare — e.g. a slow drone) would otherwise pass
    // a < 1 cross-over and trap the blend the instant it went transonic. The
    // floor keeps the Newtonian model inside its own valid domain. ``value_or``
    // preserves the legacy Mach-5 default bit-exact (max(1,5)=5, Rule #20); a
    // Mach-3/4 table is unaffected (max(1,3)=3).
    const Scalar high_mach_xover = std::max(
        Scalar(1), cfg_.mach_high_correction_crossover.value_or(Scalar(5)));
    if (cfg_.apply_high_mach_correction && mach_raw > high_mach_xover) {
        constexpr Scalar T_freestream_K = Scalar(216.65);
    const Scalar T_stag =
        HighMachAero::stagnation_temperature_K(T_freestream_K, mach_raw);
        const Scalar gamma_eff = HighMachAero::gamma_effective(T_stag);
        const Scalar Cp_max =
            HighMachAero::cp_max_modified_newtonian(mach_raw, gamma_eff);
    constexpr Scalar deg2rad = Scalar(0.017453292519943295); // π/180
    const Scalar theta_c = cfg_.high_mach_cone_half_angle_deg * deg2rad;
        const Scalar sin_t = std::sin(theta_c);
        const Scalar CA_newton = Cp_max * sin_t * sin_t;

        const Scalar blend =
            std::min(Scalar(1), (mach_raw - high_mach_xover) * Scalar(0.5));
        CA = (Scalar(1) - blend) * CA + blend * CA_newton;
    }

    // R3.13b.5 — In pair mode the plume effect is baked into the
    // wind-tunnel data, so the scalar multiplier is suppressed. This
    // matches the Python reference's ``_use_ca_motor_pair`` branch.
    if (motor_on && !tables_.ca_motor_off.has_value()) {
        CA *= cfg_.CA_motor_multiplier;
    }
    CA *= cfg_.CA_multiplier;

    // ---- Phase 16 K Tier-2 — base_drag + compressibility multipliers ------
    // Rule #34 linear-scaling approximations. Default 1.0 ⇒ bit-exact
    // (Rule #20). These wire AFTER the existing CA_multiplier so the MC
    // dispersion can compose with the operator's hand-tuned bias.
    //
    // base_drag: base drag (rocket aft-body wake) dominates motor-off CA
    // in tactical missiles. When the motor is on the plume pressurises
    // the base and base drag collapses (captured by CA_motor_multiplier).
    // When motor is off we scale CA by base_drag_multiplier as a
    // first-order proxy for base-drag uncertainty (Pisacane & Moore
    // §5.4.3 — base drag is ~30–50% of motor-off CA for typical bodies).
    if (!motor_on) {
        CA *= cfg_.base_drag_multiplier;
    }
    // compressibility: scale CA in the transonic+ regime where Mach >
    // 0.8 — captures shock-formation drag-rise uncertainty (the +Cd_w
    // wave-drag spike between Mach 0.85 and 1.2). Below Mach 0.8 the
    // CA table is incompressible and the multiplier is suppressed (no
    // wave drag to disperse). Uses ``mach_raw`` so the multiplier fires
    // EVEN when ``mach_raw`` exceeds the table upper bound (envelope
    // exceed is independent of compressibility uncertainty).
    if (mach_raw > Scalar(0.8)) {
        CA *= cfg_.compressibility_multiplier;
    }
    return CA;
}

Scalar AerodynamicsModel::cm_alpha_per_rad(Scalar mach) const {
    // J-R7.72 (Zarchan Ch.5) — near-trim slope of the static pitch-moment
    // coefficient, finite-differenced between α = 0° and 1° (the linear
    // short-period stiffness region). Per-deg → per-rad via 180/π. A statically
    // stable airframe gives C_mα < 0 (restoring); the Simulator takes √|·| so the
    // sign does not matter for the dt-guard fast-mode magnitude.
    constexpr Scalar kAlpha1Deg = 1.0;
    constexpr Scalar kRad2Deg = 57.29577951308232;  // 180 / π
    Scalar cn0 = 0.0, cm0 = 0.0, cn1 = 0.0, cm1 = 0.0;
    get_normal_moment_coeffs(mach, 0.0, cn0, cm0);
    get_normal_moment_coeffs(mach, kAlpha1Deg, cn1, cm1);
    return ((cm1 - cm0) / kAlpha1Deg) * kRad2Deg;
}

Scalar AerodynamicsModel::lookup_2d(const BoundedGridInterpolator &table,
                                    Scalar axis0, Scalar axis1) const {
  // System interpolation contract (FRG-COMP-005):
  // AERO.CPP::interpolmd(float m, float a, float mx[][]). The implementation
  // finds the enclosing Mach/second-axis cells, evaluates Mach first at both
  // stations, then evaluates the second axis. Explicit float locals force
  // source-faithful binary32 rounding in the otherwise double-Scalar runtime.
  // The last authored interval is extrapolated; no hot-path allocation.
    const auto& axes = table.axes();
    const auto& values = table.values();
    if (axes.size() != 2 || axes[0].size() < 2 || axes[1].size() < 2) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
        "AerodynamicsModel: FRG-COMP-005 interpolation requires a valid 2-D "
            "table with at least two stations per axis."));
    }

    const auto source_interval = [](const std::vector<Scalar>& axis,
                                    const float query) noexcept {
        std::size_t upper = 1;
    while (upper + 1 < axis.size() && query > static_cast<float>(axis[upper])) {
            ++upper;
        }
        return upper - 1;
    };

    const float x0 = static_cast<float>(axis0);
    const float x1 = static_cast<float>(axis1);
    const std::size_t i0 = source_interval(axes[0], x0);
    const std::size_t i1 = source_interval(axes[1], x1);
    const std::size_t n1 = axes[1].size();
    const auto cell = [&](const std::size_t mach_index,
                          const std::size_t angle_index) noexcept {
        return static_cast<float>(values[mach_index * n1 + angle_index]);
    };

    const float mach0 = static_cast<float>(axes[0][i0]);
    const float mach1 = static_cast<float>(axes[0][i0 + 1]);
    const float angle0 = static_cast<float>(axes[1][i1]);
    const float angle1 = static_cast<float>(axes[1][i1 + 1]);
    const float c1 =
        cell(i0, i1) +
        (cell(i0 + 1, i1) - cell(i0, i1)) * (x0 - mach0) /
            (mach1 - mach0);
    const float c2 =
        cell(i0, i1 + 1) +
        (cell(i0 + 1, i1 + 1) - cell(i0, i1 + 1)) * (x0 - mach0) /
            (mach1 - mach0);
    const float result =
        c1 + (c2 - c1) * (x1 - angle0) / (angle1 - angle0);
    return static_cast<Scalar>(result);
}

Scalar
AerodynamicsModel::lookup_3d_mach_first(const BoundedGridInterpolator &table,
                                        Scalar mach, Scalar axis1, Scalar axis2,
                                        bool clamp_axis2) const {
    const auto& axes = table.axes();
    const auto& values = table.values();
    if (axes.size() != 3 || axes[0].size() < 2 || axes[1].size() < 2 ||
        axes[2].size() < 2) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
        "AerodynamicsModel: FRG-COMP-005 interpolation requires a valid "
        "3-D table with at least two stations per axis."));
    }
    const auto source_interval = [](const std::vector<Scalar>& axis,
                                    const float query) noexcept {
        std::size_t upper = 1;
    while (upper + 1 < axis.size() && query > static_cast<float>(axis[upper])) {
            ++upper;
        }
        return upper - 1;
    };

    const float m = static_cast<float>(mach);
  const float a = static_cast<float>(axis1);
  const Scalar axis2_query =
      clamp_axis2 ? std::clamp(axis2, axes[2].front(), axes[2].back()) : axis2;
  const float d = static_cast<float>(axis2_query);
    const std::size_t im = source_interval(axes[0], m);
    const std::size_t ia = source_interval(axes[1], a);
    const std::size_t ir = source_interval(axes[2], d);
    const std::size_t na = axes[1].size();
    const std::size_t nr = axes[2].size();
    const auto cell = [&](const std::size_t mach_index,
                          const std::size_t angle_index,
                          const std::size_t reynolds_index) noexcept {
        return static_cast<float>(
            values[(mach_index * na + angle_index) * nr + reynolds_index]);
    };
    const float m0 = static_cast<float>(axes[0][im]);
    const float m1 = static_cast<float>(axes[0][im + 1]);
    const float a0 = static_cast<float>(axes[1][ia]);
    const float a1 = static_cast<float>(axes[1][ia + 1]);
    const float d0 = static_cast<float>(axes[2][ir]);
    const float d1 = static_cast<float>(axes[2][ir + 1]);
    const auto mach_interp = [&](const std::size_t angle_index,
                                 const std::size_t reynolds_index) {
        return cell(im, angle_index, reynolds_index) +
               (cell(im + 1, angle_index, reynolds_index) -
                cell(im, angle_index, reynolds_index)) *
                   (m - m0) / (m1 - m0);
    };
    const float c1 = mach_interp(ia, ir);
    const float c2 = mach_interp(ia + 1, ir);
    const float c3 = c1 + (c2 - c1) * (a - a0) / (a1 - a0);
    const float c4 = mach_interp(ia, ir + 1);
    const float c5 = mach_interp(ia + 1, ir + 1);
    const float c6 = c4 + (c5 - c4) * (a - a0) / (a1 - a0);
    const float result = c3 + (c6 - c3) * (d - d0) / (d1 - d0);
    return static_cast<Scalar>(result);
}

void AerodynamicsModel::get_normal_moment_coeffs(Scalar mach, Scalar alpha_deg,
                                                   Scalar& CN, Scalar& CM) const {
  if (static_coefficients_use_signed_alpha_) {
    // Signed rows are authored data, independent of the numeric interpolation
    // arithmetic. FRG-COMP-005 changes precision/order only; it must not fold
    // away a vehicle's independently authored negative-alpha coefficients.
    CN = lookup_2d(tables_.cn, mach, alpha_deg) * cfg_.CN_multiplier;
    CM = lookup_2d(tables_.cm, mach, alpha_deg) * cfg_.CM_multiplier;
        return;
    }
    CN = lookup_2d(tables_.cn, mach, alpha_deg) * cfg_.CN_multiplier;
    CM = lookup_2d(tables_.cm, mach, alpha_deg) * cfg_.CM_multiplier;
}

void AerodynamicsModel::get_damping_derivatives(
    Scalar mach, Scalar alpha_deg, Scalar beta_deg, Scalar alpha_total_deg,
    Scalar alpha_deg_signed, Scalar &CMq, Scalar &CNq, Scalar &Clp,
    Scalar &Clnr, Scalar &Cyr) const {
    CMq = cfg_.CMq_default;
    CNq = cfg_.Cnq_default;
    Clp = cfg_.Clp_default;
    Clnr = cfg_.Cnq_default;
    Cyr = 0.0;

    if (tables_.cmq)
        CMq = lookup_2d(*tables_.cmq, mach, alpha_deg);
    if (tables_.cnq) {
        const auto& cnq_alpha_axis = tables_.cnq->axes()[1];
        const Scalar cnq_alpha = cnq_uses_signed_alpha_
            ? std::clamp(alpha_deg_signed, cnq_alpha_axis.front(),
                         cnq_alpha_axis.back())
            : alpha_deg;
        CNq = lookup_2d(*tables_.cnq, mach, cnq_alpha);
    }
    if (tables_.clp)
        Clp = lookup_2d(*tables_.clp, mach, alpha_total_deg);

    if (tables_.clnr) {
        Clnr = lookup_2d(*tables_.clnr, mach, beta_deg);
    } else if (tables_.cmq) {
        Clnr = lookup_2d(*tables_.cmq, mach, beta_deg);
    }

    if (tables_.cyr) {
        Cyr = lookup_2d(*tables_.cyr, mach, beta_deg);
    } else if (tables_.cnq) {
        Cyr = lookup_2d(*tables_.cnq, mach, beta_deg);
    }

    // ---- Phase 16 K Tier-2 — damping derivative dispersion multipliers ----
    // Rule #34 approximations. Default 1.0 ⇒ bit-exact (Rule #20). Applied
    // AFTER the table lookup AND the default fallback so both code paths
    // (table-driven + scalar default) receive the dispersion.
    //
    // Clp_multiplier (cl_p in MC dispersion taxonomy): roll damping
    //   derivative — ±15% wind-tunnel vs flight-test uncertainty.
    //
    // Cnr_multiplier (cn_r in MC dispersion taxonomy): yaw damping
    //   derivative (named Clnr internally because the table key is
    //   "clnr" historically; the multiplier field name follows the MC
    //   dispersion convention "cn_r"). Same uncertainty band as Clp.
    Clp *= cfg_.Clp_multiplier;
    Clnr *= cfg_.Cnr_multiplier;
}

void AerodynamicsModel::get_fin_effectiveness(Scalar mach, Scalar alpha_deg,
                                                Scalar delta_deg,
                                                Scalar& CN_delta,
                                                Scalar& CM_delta) const {
    if (!tables_.cn_delta || !tables_.cm_delta) {
        CN_delta = 0.0;
        CM_delta = 0.0;
        return;
    }
    if (tables_.fin_effectiveness_3d) {
        CN_delta =
            lookup_3d_mach_first(*tables_.cn_delta, mach, alpha_deg, delta_deg,
                                 /*clamp_axis2=*/false);
        CM_delta =
            lookup_3d_mach_first(*tables_.cm_delta, mach, alpha_deg, delta_deg,
                                 /*clamp_axis2=*/false);
    } else {
        CN_delta = lookup_2d(*tables_.cn_delta, mach, delta_deg);
        CM_delta = lookup_2d(*tables_.cm_delta, mach, delta_deg);
    }

    // ---- Phase 16 K Tier-2 — fin control authority dispersion multipliers -
    // Rule #34 approximations. Default 1.0 ⇒ bit-exact (Rule #20). Applied
    // AFTER the table lookup so the dispersion composes with the existing
    // fin-loss multiplier downstream in compute_state.
    //
    // CN_delta_multiplier (cn_delta in MC dispersion taxonomy): fin normal-
    //   force control authority — ±15% wind-tunnel vs CFD vs flight-test
    //   uncertainty. The dispersion captures hinge moment + fin alignment
    //   + boundary-layer-thickness uncertainty.
    //
    // CM_delta_multiplier (cm_delta in MC dispersion taxonomy): fin pitch-
    //   moment control authority — same uncertainty band as CN_delta.
    CN_delta *= cfg_.CN_delta_multiplier;
    CM_delta *= cfg_.CM_delta_multiplier;
}

Scalar AerodynamicsModel::get_fin_drag_coeff(Scalar mach,
                                             Scalar delta_deg) const {
    if (!tables_.cd_delta)
        return 0.0;
    return lookup_2d(*tables_.cd_delta, mach, delta_deg);
}

std::optional<Scalar>
AerodynamicsModel::get_roll_moment_coeff(Scalar mach, Scalar alpha_total_deg,
                                         Scalar def_roll_deg) const {
    if (!tables_.cll_roll)
        return std::nullopt;
    // The roll deck owns a narrower Mach domain than the other separated-
    // stage tables.  The recovered source contract in
    // AERO.CPP::interpol3rw holds Mach at [0.8, 8.0] before selecting a
    // source interval.  Clamp to this table's authored endpoints here rather
    // than to the model-wide CN/CM envelope; otherwise a Mach 0.7 query is
    // silently extrapolated from the 0.8/1.2 roll slices even though the
    // source executes the 0.8 slice.  This is a table-coordinate policy, not
    // a clamp of the physical freestream Mach retained in AeroState::mach_raw.
    const Scalar roll_mach =
        std::clamp(mach, tables_.cll_roll->axis_min(0),
                   tables_.cll_roll->axis_max(0));
    return lookup_3d_mach_first(*tables_.cll_roll, roll_mach, alpha_total_deg,
                                def_roll_deg,
                                /*clamp_axis2=*/false);
}

// J-CATALOG-WIRE.2.B-CPP — cross-coupling roll moment from a pitch/yaw fin
// deflection (Cl_d). Returns 0.0 when the optional table is absent so the
// caller stays bit-exact with the pre-wire path (Rule #20).
Scalar
AerodynamicsModel::get_roll_cross_coupling_coeff(Scalar mach,
                                                 Scalar delta_deg) const {
    if (!tables_.cll_delta_2d)
        return 0.0;
    return lookup_2d(*tables_.cll_delta_2d, mach, delta_deg);
}

// J-CATALOG-WIRE.2.B-CPP — hinge-moment coefficient (CH_d) for servo torque
// sizing. NOT a body moment (see AeroState::hinge_moment_coeff). Returns 0.0
// when the optional table is absent.
Scalar AerodynamicsModel::get_hinge_moment_coeff(Scalar mach,
                                                 Scalar delta_deg) const {
    if (!tables_.ch_delta_2d)
        return 0.0;
    return lookup_2d(*tables_.ch_delta_2d, mach, delta_deg);
}

// ===========================================================================
// Compute state — runtime hot path
// ===========================================================================
// IEEE 754 audit (Rule #12):
// - All scalar comparisons handle NaN: rejection on NaN, not acceptance.
// - All divisions check denominator (or use floor / safe_divide).
// - All matrix solves check info() before using result.
// - All sigma inputs floored to max(σ², 1e-12).
// - Inline assertion density ≥ 1 per function (Holzmann Rule 5).
AeroState AerodynamicsModel::compute_state(
    const Vector3 &velocity_ned, const Vector3 &angular_velocity_body,
    const Vector4 &quaternion, Scalar q_dyn, Scalar rho,
    const std::array<Scalar, 4> &control_input, bool motor_on,
    Scalar sound_speed, std::optional<Scalar> dynamic_viscosity,
    std::optional<Scalar> cg_position,
    const Vector3& coordinate_frame_angular_velocity_ned,
    bool preserve_quaternion_norm) const {
    AeroState s;

    // Rule #12 — Adversarial input guard. NaN/Inf in any primary scalar
    // poisons the entire computation (IEEE 754: NaN propagates through
    // every arithmetic op). Return a safe zero AeroState with CA=0.3
    // (drag-only fallback) so the simulator decelerates rather than
    // diverges. The caller (Simulator::step) sees finite forces and
    // continues the tick — the trajectory degrades gracefully instead
    // of exploding to NaN.
    if (!std::isfinite(q_dyn) || !std::isfinite(rho) ||
        !std::isfinite(sound_speed) || sound_speed <= 0.0 ||
        !velocity_ned.allFinite() || !angular_velocity_body.allFinite() ||
        !quaternion.allFinite() ||
      !coordinate_frame_angular_velocity_ned.allFinite() ||
      !std::all_of(control_input.begin(), control_input.end(),
                   [](const Scalar value) { return std::isfinite(value); })) {
        s.CA = 0.3;
        s.rejected_inputs = true;
        return s;
    }

    // Body-from-NED rotation: v_ned = R * v_body  ⇒  v_body = R^T v_ned.
    const Matrix3 R =
        preserve_quaternion_norm
            ? math::quaternion_to_rotation_matrix_preserve_norm(quaternion)
            : quaternion_to_rotation_matrix(quaternion);
    const Vector3 velocity_body = R.transpose() * velocity_ned;
    Vector3 damping_angular_velocity_body = angular_velocity_body;
  if (cfg_.damping_rate_reference == DampingRateReference::Inertial) {
        damping_angular_velocity_body +=
            R.transpose() * coordinate_frame_angular_velocity_ned;
    }

    const Scalar V = velocity_body.norm();

    // ----- Low airspeed guard ------------------------------------------------
    if (!std::isfinite(V) || V < MIN_AIRSPEED_FOR_AERO) {
        s.mach_raw = (sound_speed > 0.0) ? (V / sound_speed) : 0.0;
    if (!std::isfinite(s.mach_raw))
      s.mach_raw = 0.0;
        s.CA = 0.3;
        return s;
    }

    // ----- Angles -----------------------------------------------------------
    const Scalar alpha = std::atan2(velocity_body(2), velocity_body(0));
    const Scalar beta =
        cfg_.sideslip_angle_policy == SideslipAnglePolicy::AxialYawPlane
            ? std::atan2(velocity_body(1), velocity_body(0))
            : std::atan2(
                  velocity_body(1),
                  std::sqrt(velocity_body(0) * velocity_body(0) +
                            velocity_body(2) * velocity_body(2)));
  const Scalar alpha_total =
      std::atan2(std::sqrt(velocity_body(1) * velocity_body(1) +
                  velocity_body(2) * velocity_body(2)),
        velocity_body(0));

    // ----- Mach table coordinate --------------------------------------------
    const Scalar mach_raw = V / sound_speed;
    const Scalar mach = std::clamp(mach_raw, mach_min_, mach_max_);
    const Scalar coefficient_mach =
        cfg_.low_mach_table_policy == LowMachTablePolicy::HoldLowestSlice
            ? std::max(mach_raw, mach_min_)
            : mach_raw;
    // FRG-COMP-005 evaluates the selected coordinate with binary32 Mach-first
    // arithmetic and extrapolates the last authored interval above the deck.
    // The independent low-Mach table-domain contract chooses hold-lowest or
    // first-interval extrapolation below the deck.
    // ── F-AERO-1 (J-R-AERO-1) ───────────────────────────────────────────────
  // The counter records that last-interval extrapolation ran beyond the
  // authored Mach envelope while the optional Newtonian correction was off.
    //
    // Rule #13 (fail-loud) is satisfied by the auditable counter + Rule #36
    // (output provenance) is satisfied because `tools/check_*` can scrape
    // `AerodynamicsModel::envelope_exceeded_count()` via pybind. The full
    // Reject path lives on `BoundedGridInterpolator::OutOfRangePolicy` and
    // is opt-in (cert pipeline / adversarial test fixtures). Default
    // behaviour stays bit-exact (Rule #20). The structured log emission
    // is tracked in MOCK_DEBT::aero-envelope-structured-log-deferred.
    if (mach_raw > mach_max_ && !cfg_.apply_high_mach_correction) {
        ++envelope_exceeded_count_;
    }

    // ----- Reynolds ---------------------------------------------------------
    Scalar mu{};
    if (dynamic_viscosity && *dynamic_viscosity > 0.0) {
        mu = *dynamic_viscosity;
    } else {
        const Scalar T = sound_speed * sound_speed / (GAMMA_AIR * R_AIR);
        mu = SUTHERLAND_C1 * std::pow(T, 1.5) / (T + SUTHERLAND_S);
    }
    Scalar reynolds_raw = Scalar{1e6};
    if (mu > Scalar{0}) {
        const Scalar rho_velocity_over_mu_per_m = rho * V / mu;
        switch (cfg_.ca_reynolds_coordinate) {
            case CAReynoldsCoordinate::Dimensionless:
      reynolds_raw = rho_velocity_over_mu_per_m * cfg_.L_ref;
                break;
            case CAReynoldsCoordinate::RhoVelocityOverMuPerMeter:
                reynolds_raw = rho_velocity_over_mu_per_m;
                break;
            default:
                // Constructor validation makes this unreachable. Keep the
                // hot path total and fail-safe for corrupted enum storage.
                reynolds_raw = Scalar{1e6};
                break;
        }
    }
  const Scalar reynolds =
      std::clamp(reynolds_raw, reynolds_min_, reynolds_max_);

    // ----- Angle conversions for table lookups ------------------------------
    const Scalar r2d = 57.29577951308232;  // 180 / π
    const Scalar alpha_deg_signed = alpha * r2d;
    const Scalar alpha_magnitude_min_deg = std::max(Scalar{0.0}, alpha_min_deg_);
    const Scalar alpha_deg_for_damping = std::clamp(
        std::abs(alpha) * r2d, alpha_magnitude_min_deg, alpha_max_deg_);
    const Scalar beta_deg_signed = beta * r2d;
  const Scalar beta_deg_for_damping =
      std::clamp(std::abs(beta) * r2d, alpha_magnitude_min_deg, alpha_max_deg_);
    const Scalar alpha_total_deg_for_damping = std::clamp(
        std::abs(alpha_total) * r2d, alpha_magnitude_min_deg, alpha_max_deg_);

    // ----- Static coefficients ---------------------------------------------
    const Scalar ca_lookup_alpha_deg =
        cfg_.ca_angle_policy == CAAnglePolicy::PitchPlaneAlpha
            ? alpha * r2d
            : alpha_total * r2d;
    const Scalar CA = get_axial_force_coeff(coefficient_mach,
                                            ca_lookup_alpha_deg, reynolds,
                                            motor_on, mach_raw);

    Scalar CN_base{};
    Scalar CM_base{};
    const bool extrapolate_static_alpha =
        cfg_.static_alpha_table_policy ==
        StaticAlphaTablePolicy::LinearExtrapolateBoundaryIntervals;
    if (static_coefficients_use_signed_alpha_) {
        // Signed contract: every authored negative-alpha CN/CM cell is a
        // first-class runtime input. CN alone receives the fixed conversion
        // from the catalog's aerodynamic-normal convention to body +Z-down;
        // CM is already authored in the simulator's pitch-moment convention.
        const Scalar alpha_deg_for_static =
            extrapolate_static_alpha
                ? alpha_deg_signed
                : std::clamp(alpha_deg_signed, alpha_min_deg_, alpha_max_deg_);
    get_normal_moment_coeffs(coefficient_mach, alpha_deg_for_static, CN_base,
                             CM_base);
        CN_base = -CN_base;
    } else {
        // Magnitude contract: legacy positive-only tables retain their exact
        // behavior by restoring direction outside the interpolator.
        const Scalar alpha_deg_for_static =
            extrapolate_static_alpha ? std::abs(alpha_deg_signed)
                                     : alpha_deg_for_damping;
    get_normal_moment_coeffs(coefficient_mach, alpha_deg_for_static, CN_base,
                             CM_base);
        const Scalar alpha_sign = (alpha_deg_signed >= 0.0) ? 1.0 : -1.0;
        CN_base = -CN_base * alpha_sign;
        CM_base = CM_base * alpha_sign;
    }

    Scalar CY_base{};
    Scalar Cn_base{};
  get_normal_moment_coeffs(coefficient_mach, beta_deg_for_damping, CY_base,
                           Cn_base);
    const Scalar beta_sign = (beta_deg_signed >= 0.0) ? 1.0 : -1.0;
    CY_base = -CY_base * beta_sign;
    Cn_base = -Cn_base * beta_sign;

    // ---- Phase 16 K Tier-2 — side-force coefficient dispersion ------------
    // Rule #34 approximation. Default 1.0 ⇒ bit-exact (Rule #20). Applied
    // AFTER the symmetric ±sign(beta) logic so it scales the signed value
    // without introducing a discontinuity at beta=0.
    //
    // CY_multiplier (cy_beta in MC dispersion taxonomy): side-force
    //   coefficient (sideslip sensitivity) — ±15% wind-tunnel uncertainty.
    //   Does NOT scale Cn_base (yaw moment) because Cn dispersion is
    //   captured separately via the moment-coefficient table and the
    //   downstream Cn_total compositions.
    CY_base *= cfg_.CY_multiplier;

    // ----- Damping ----------------------------------------------------------
    Scalar CMq{};
    Scalar CNq{};
    Scalar Clp{};
    Scalar Clnr{};
    Scalar Cyr{};
  get_damping_derivatives(coefficient_mach, alpha_deg_for_damping,
                          beta_deg_for_damping, alpha_total_deg_for_damping,
                          alpha_deg_signed, CMq, CNq, Clp, Clnr, Cyr);

    Scalar ddv = cfg_.D_body / (2.0 * V);
    if (cfg_.damping_units == DampingUnits::PerDeg) {
        ddv *= r2d;
    }
    const Scalar p = damping_angular_velocity_body(0);
    const Scalar q = damping_angular_velocity_body(1);
    const Scalar r = damping_angular_velocity_body(2);

    // J-FAULT.2.3 (Rule #34 approximation) — fin-loss multipliers
    // applied to the damping derivatives (CMq, Cnr) BEFORE they fold
    // into the per-axis damping moments. Linear scaling matches the
    // `cn_alpha_multiplier()` semantics used below on the fin-
    // effectiveness branch; declared error budget 30% in
    // `APPROXIMATION_REGISTRY.yaml::fin_loss_aero_simple_multiplier`.
    // Null model (default) ⇒ multipliers are 1.0 ⇒ bit-exact baseline
    // (Rule #20). When ALL fins are lost the multipliers go to 0 ⇒
    // the damping channel vanishes ⇒ the airframe is pitch-yaw
    // neutrally stable (the operator sees the controller fight the
    // un-damped short period).
    const Scalar fin_loss_cm_q_mult =
        fin_loss_ ? fin_loss_->cm_q_multiplier() : Scalar{1.0};
    const Scalar fin_loss_cn_r_mult =
        fin_loss_ ? fin_loss_->cn_r_multiplier() : Scalar{1.0};
    // Catalog CNq is authored in the aerodynamic-normal convention.  Its
    // pitch-force contribution therefore changes sign when mapped to body
    // +Z-down.  The corresponding yaw-rate side-force contribution does NOT:
    // rotating the right-handed source axes
    //     [x_body, y_body, z_body] = [x_source, z_source, -y_source]
    // gives source ``-CNq * omega_source_y`` -> body
    // ``+CNq * omega_body_z``.  Applying the pitch sign conversion to Cyr
    // as well was a second, incorrect reflection: it reversed side damping
    // and its CG-transfer yaw moment.  Explicit Cyr decks and historical
    // scalar defaults are already body-Y derivatives and retain their sign.
    // This single right-handed mapping is shared by every vehicle; no
    // reference-trajectory special case is involved.
    const Scalar cnq_body = tables_.cnq ? -CNq : CNq;
    const Scalar cyr_body = Cyr;
    const Scalar CN_damp = cnq_body * q * ddv * fin_loss_cn_r_mult;
    const Scalar CY_damp = cyr_body * r * ddv * fin_loss_cn_r_mult;
    const Scalar CM_damp = CMq * q * ddv * fin_loss_cm_q_mult;
    const Scalar Cl_damp = Clp * p * ddv;
  const Scalar Cn_damp = cfg_.negate_Cnq
            ? (-std::abs(Clnr) * r * ddv * fin_loss_cn_r_mult)
            : (Clnr * r * ddv * fin_loss_cn_r_mult);

    // ----- Fin remapping ----------------------------------------------------
    std::array<Scalar, 4> ctrl = control_input;
    if (needs_fin_remap_) {
        ctrl = {control_input[fin_remap_[0]], control_input[fin_remap_[1]],
                control_input[fin_remap_[2]], control_input[fin_remap_[3]]};
    }

    // ----- Fin mixing -------------------------------------------------------
    // J-R8.VARIABLE-FIN — Variable-fin mixing matrix per fin count.
    // n_fins=4: bit-exact legacy (X / + config mixing, Rule #20).
    // n_fins=3: Y-tail 120° spacing, 3 individual fin commands (c[0..2]).
    // n_fins=6: 60° clocking, 4 channels = {pitch, yaw, roll, spare}.
    // n_fins=8: 45° star, 4 channels = {pitch, yaw, roll, spare}.
    Scalar delta_pitch{};
    Scalar delta_yaw{};
    Scalar delta_roll{};
    if (cfg_.n_fins == 3) {
        // Y-tail: fins at 90°, 210°, 330°. Use first 3 channels.
        const Scalar sqrt3_2 = static_cast<Scalar>(0.8660254037844386);
    delta_pitch = (-ctrl[0] + static_cast<Scalar>(0.5) * ctrl[1] +
                   static_cast<Scalar>(0.5) * ctrl[2]) /
                  static_cast<Scalar>(3.0);
    delta_yaw =
        (-sqrt3_2 * ctrl[1] + sqrt3_2 * ctrl[2]) / static_cast<Scalar>(3.0);
        delta_roll = (ctrl[0] + ctrl[1] + ctrl[2]) / static_cast<Scalar>(3.0);
    } else if (cfg_.n_fins == 6) {
        // 6 fins at 60° spacing. 4 channels = {pitch, yaw, roll, spare}.
        // Each fin at angle θ_i contributes sin(θ_i) to pitch, cos(θ_i) to yaw.
        // Sum over 6 fins: Σsin²(θ_i) = 3, Σcos²(θ_i) = 3, Σsin·cos = 0.
        // Effective: delta = cmd / (n_fins/2) for pitch/yaw, cmd/n_fins for roll.
        delta_pitch = ctrl[0] * static_cast<Scalar>(2.0 / 6.0);
        delta_yaw = ctrl[1] * static_cast<Scalar>(2.0 / 6.0);
        delta_roll = ctrl[2] / static_cast<Scalar>(6.0);
    } else if (cfg_.n_fins == 8) {
        // 8 fins at 45° spacing (star). Same channel interpretation as 6-fin.
        // Σsin²(θ_i) = 4, Σcos²(θ_i) = 4 for 8 fins at 45°.
        delta_pitch = ctrl[0] * static_cast<Scalar>(2.0 / 8.0);
        delta_yaw = ctrl[1] * static_cast<Scalar>(2.0 / 8.0);
        delta_roll = ctrl[2] / static_cast<Scalar>(8.0);
    } else if (cfg_.fin_config == FinConfig::X) {
        delta_pitch = 0.25 * (-ctrl[0] - ctrl[1] + ctrl[2] + ctrl[3]);
        delta_yaw = 0.25 * (-ctrl[0] + ctrl[1] + ctrl[2] - ctrl[3]);
        delta_roll = 0.25 * (ctrl[0] + ctrl[1] + ctrl[2] + ctrl[3]);
    } else {
        delta_pitch = 0.5 * (-ctrl[0] + ctrl[2]);
        delta_yaw = 0.5 * (ctrl[1] - ctrl[3]);
        delta_roll = 0.25 * (ctrl[0] - ctrl[1] + ctrl[2] - ctrl[3]);
    }

    // ----- Fin effectiveness ------------------------------------------------
    const Scalar delta_pitch_deg = std::abs(delta_pitch) * r2d;
    const Scalar delta_yaw_deg = std::abs(delta_yaw) * r2d;
    const Scalar delta_roll_deg = std::abs(delta_roll) * r2d;

    Scalar CN_delta_p{};
    Scalar CM_delta_p{};
  get_fin_effectiveness(coefficient_mach, alpha_deg_for_damping,
                        delta_pitch_deg, CN_delta_p, CM_delta_p);
  const Scalar pitch_sign =
      (delta_pitch >= 0.0) ? 1.0 : (delta_pitch < 0.0 ? -1.0 : 0.0);
    const Scalar fin_scale = static_cast<Scalar>(cfg_.n_fins) / 4.0;
    // J-FAULT.2.3 (Rule #34) — apply the fin-loss CN_α multiplier to
    // the control authority. Null model (default) ⇒ multiplier is 1.0
    // ⇒ bit-exact baseline (Rule #20). When 1 fin is lost the
    // allocator sees its commands produce 75 % of nominal CN_control
    // (linear approximation; the true value depends on which fin
    // was lost AND which axis the allocator is driving — captured in
    // the 30 % error budget of `APPROXIMATION_REGISTRY.yaml::
    // fin_loss_aero_simple_multiplier`).
    const Scalar fin_loss_cn_alpha_mult =
        fin_loss_ ? fin_loss_->cn_alpha_multiplier() : Scalar{1.0};
    // Cnd is authored in the same aerodynamic-normal convention as the
    // static Cn(alpha) table above.  Map it to the simulator's body +Z-down
    // axis exactly once, just as CN_base and table-backed CNq are mapped.
    // Cmd is already in the simulator's pitch-moment convention and is not
    // reflected.  Omitting this force-axis conversion made a fin produce the
    // right pitching moment but the wrong normal force/reference-transfer
    // moment — an internally inconsistent plant.
  Scalar CN_control =
      -CN_delta_p * pitch_sign * fin_scale * fin_loss_cn_alpha_mult;
  Scalar CM_control =
      CM_delta_p * pitch_sign * fin_scale * fin_loss_cn_alpha_mult;

    Scalar CN_delta_y{};
    Scalar CM_delta_y{};
    get_fin_effectiveness(coefficient_mach, alpha_deg_for_damping, delta_yaw_deg,
                          CN_delta_y, CM_delta_y);
  const Scalar yaw_sign =
      (delta_yaw >= 0.0) ? 1.0 : (delta_yaw < 0.0 ? -1.0 : 0.0);
    // Phase 16 K Tier-2 — CY_control is non-const so the
    // fin_effectiveness_multiplier (applied below, after signed lookup)
    // can scale it in-place uniformly with the pitch/yaw channels.
    // The right-handed source→body mapping is
    // [x_body,y_body,z_body]=[x_source,z_source,-y_source].  The source deck's
    // yaw Cnd contribution appears with a leading minus in source-Z, so the
    // body-Y side-force contribution is -Cnd. Its yaw moment is authored about
    // source +Y, while canonical body yaw is about body +Z=-source +Y;
    // therefore the Cmd-derived yaw moment is -Cmd. Pitch remains +Cmd about
    // body +Y=source +Z. These are coordinate transforms, not fin-location
    // heuristics; the signed table already carries fin-station physics.
  Scalar CY_control =
      -CN_delta_y * yaw_sign * fin_scale * fin_loss_cn_alpha_mult;
  Scalar Cn_control =
      -CM_delta_y * yaw_sign * fin_scale * fin_loss_cn_alpha_mult;

    // Roll
    Scalar Cl_control = 0.0;
  auto cll = get_roll_moment_coeff(coefficient_mach,
                                   alpha_total_deg_for_damping, delta_roll_deg);
    if (cll) {
        const Scalar roll_sign = (delta_roll >= 0.0) ? 1.0 : -1.0;
        // Canonical roll-table contract: Cll_body is already the final
        // physical body-axis rolling-moment coefficient magnitude. Source
        // decks with another convention must be converted before admission;
        // runtime never guesses or selects a table meaning.
        Cl_control = roll_sign * (*cll);
    }
    // J-CATALOG-WIRE.2.B-CPP — cross-coupling roll from the PITCH-channel
    // deflection (Cl_d). A +pitch command on an asymmetric fin set leaks a
    // parasitic roll moment. The magnitude + sign come from the tabulated
    // coefficient × the pitch deflection direction (direct mirror of the
    // cll_roll path above) — no new physics constant is introduced. An
    // absent cll_delta_2d table contributes +0.0 (Rule #20 bit-exact).
    if (tables_.cll_delta_2d) {
    Cl_control += pitch_sign * get_roll_cross_coupling_coeff(coefficient_mach,
                                                             delta_pitch_deg);
    }

    // Signed-table contract: CM_delta is the physical moment coefficient for
    // the authored configuration.  Its sign already contains the effect of
    // the fin station (canard/tail); applying a second location-based flip
    // would reverse it.  Cnd is likewise signed, but is authored in the
    // declared aerodynamic-normal axes and receives only the fixed coordinate
    // conversion above.  Geometry metadata never reinterprets either table.

    // ---- Phase 16 K Tier-2 — fin_effectiveness multiplier -----------------
    // Rule #34 approximation. Default 1.0 ⇒ bit-exact (Rule #20). Applied
    // AFTER the signed table lookup + AFTER the existing fin_loss multiplier
    // so the MC dispersion composes multiplicatively with both. Scales
    // ALL four control-authority channels uniformly (Barrowman: CN_α
    // ∝ n_fins; same uncertainty propagates through every channel).
    //
    // fin_effectiveness_multiplier (fin_effectiveness in MC dispersion
    //   taxonomy): overall fin authority degradation factor — ±15% range
    //   captures ice accretion + debris + vibration-induced loss.
    //   Composes with fin_loss_cn_alpha_mult (J-FAULT.2.3) so a partially
    //   lost fin in a Monte-Carlo trial can also carry an effectiveness
    //   dispersion.
    if (cfg_.fin_effectiveness_multiplier != Scalar(1.0)) {
        CN_control *= cfg_.fin_effectiveness_multiplier;
        CM_control *= cfg_.fin_effectiveness_multiplier;
        CY_control *= cfg_.fin_effectiveness_multiplier;
        Cn_control *= cfg_.fin_effectiveness_multiplier;
    }

    // ----- Fin drag ---------------------------------------------------------
    std::array<Scalar, 4> fin_drag{0.0, 0.0, 0.0, 0.0};
    Scalar CA_fin_total = 0.0;
    if (cfg_.compute_fin_drag && tables_.cd_delta) {
        const Scalar delta_max_rad = delta_max_deg_ * (1.0 / r2d);
        for (int i = 0; i < 4; ++i) {
            const Scalar d_clamped = std::min(std::abs(ctrl[i]), delta_max_rad);
            const Scalar d_deg = d_clamped * r2d;
            const Scalar cd_d = get_fin_drag_coeff(coefficient_mach, d_deg);
            fin_drag[i] = cd_d;
            CA_fin_total += cd_d;
        }
        // Phase 16 K Tier-2 — apply fin_effectiveness_multiplier to per-fin
        // drag uniformly. Same Rule #34 approximation as the control
        // channels above. The branch keeps the bit-exact baseline when the
        // multiplier is 1.0 (Rule #20 — avoids the round-trip through
        // multiply-by-one).
        if (cfg_.fin_effectiveness_multiplier != Scalar(1.0)) {
            for (int i = 0; i < 4; ++i) {
                fin_drag[i] *= cfg_.fin_effectiveness_multiplier;
            }
            CA_fin_total *= cfg_.fin_effectiveness_multiplier;
        }
    }

    // ----- Hinge moment (servo torque envelope) -----------------------------
    // J-CATALOG-WIRE.2.B-CPP — per-fin hinge-moment coefficient CH_d(|δ|).
    // This is the actuator load each servo must hold, NOT an airframe body
    // moment: it is reported per fin for servo-torque-envelope checks and is
    // NEVER added to M_roll/M_pitch/M_yaw (folding an internal reaction into
    // the 6-DOF moment sum would double-count it). All-zero when ch_delta_2d
    // is absent (Rule #20 bit-exact). Uses the same |δ| clamp as fin drag.
    std::array<Scalar, 4> hinge_moment_coeff{0.0, 0.0, 0.0, 0.0};
    if (tables_.ch_delta_2d) {
        const Scalar delta_max_rad = delta_max_deg_ * (1.0 / r2d);
        for (int i = 0; i < 4; ++i) {
            const Scalar d_clamped = std::min(std::abs(ctrl[i]), delta_max_rad);
            hinge_moment_coeff[i] =
                get_hinge_moment_coeff(coefficient_mach, d_clamped * r2d);
        }
    }

    const Scalar CA_total = CA + CA_fin_total;
    // J-CAH.FIX — add the asymmetric wing-incidence zero-alpha offsets to the
    // TOTAL coefficients after either signed-table lookup or magnitude-table
    // sign restoration, so alpha=0 remains continuous.
    const Scalar CN_total =
        CN_base + CN_control + CN_damp + cfg_.wing_cn0_incidence;
    const Scalar CY_total = CY_base + CY_control + CY_damp;
    const Scalar Cl_total = Cl_damp + Cl_control;

    const Scalar forcc = q_dyn * cfg_.S_ref;
    const Scalar torqc = forcc * cfg_.D_body;

    // J-GNC-HINGE — recover the per-fin hinge moment in N·m by scaling the
    // coefficient with the SAME q̄·S_ref·D_body factor (`torqc`) the body
    // moments use. Aero-truth actuator load (Rule #108 single-source);
    // diagnostic only — NEVER folded into the 6-DOF moment sum. Zero when
    // ch_delta_2d is absent (hinge_moment_coeff stays all-zero ⇒ bit-exact).
    std::array<Scalar, 4> hinge_moment_Nm{0.0, 0.0, 0.0, 0.0};
    for (int i = 0; i < 4; ++i) {
        hinge_moment_Nm[i] = hinge_moment_coeff[i] * torqc;
    }

    const Scalar CM_static = CM_base + cfg_.wing_cm0_incidence;
    Scalar CM_reference_transfer = Scalar{0};
    Scalar CM_total = CM_static + CM_damp + CM_control;
    Scalar Cn_total = Cn_base + Cn_damp + Cn_control;

    // Reference-point moment transfer
    if (cfg_.moment_reference_point && cg_position) {
        // ---- Phase 16 K Tier-2 — CP_shift_m dispersion ---------------------
        // Rule #34 approximation. Default 0.0 ⇒ bit-exact (Rule #20).
        // CP_shift_m is an ADDITIVE offset (in meters from nose) on the
        // moment_reference_point, equivalent to "the actual aerodynamic CP
        // is shifted longitudinally by CP_shift_m relative to the catalog
        // reference point". Captures wind-tunnel-vs-flight CP migration
        // uncertainty (typically ±0.05 m for tactical missiles, can reach
        // ±0.5 m for high-AoA transonic excursions per Pisacane & Moore
        // §5.6.2). Requires moment_reference_point to be set — otherwise
        // the moment-transfer block doesn't fire and the dispersion is
        // a silent no-op (Rule #36 honest disclosure: the operator can
        // detect this by checking whether moment_reference_point is set
        // BEFORE adding CP_shift_m to the MC dispersion plumbing).
        const Scalar ref_point_shifted =
            *cfg_.moment_reference_point + cfg_.CP_shift_m;
        const Scalar delta_x_m = *cg_position - ref_point_shifted;

        // The dimensional moments below use q*S*D_body. Therefore the
        // reference-point transfer must be non-dimensionalised by the SAME
        // diameter: delta_Cm = -CN*delta_x/D and delta_Cn = CY*delta_x/D.
        // Dividing by L_ref (the axial/Reynolds length) under-scales the
        // transfer by L/D and makes the result construction-path dependent.
        const Scalar delta_x_over_diameter = delta_x_m / cfg_.D_body;
        CM_reference_transfer = -CN_total * delta_x_over_diameter;
        CM_total += CM_reference_transfer;
        Cn_total += CY_total * delta_x_over_diameter;
    }

    // ----- Forces -----------------------------------------------------------
    Vector3 forces_body;
    const Vector3 velocity_unit = velocity_body / V;
    const bool direct_body_coefficients =
        cfg_.force_application_policy ==
        ForceApplicationPolicy::DirectBodyCoefficients;
    if (direct_body_coefficients ||
        std::abs(alpha_total) <= HIGH_ALPHA_THRESHOLD) {
    const Scalar u_sign = (std::abs(velocity_body(0)) > 0.1)
                ? (velocity_body(0) >= 0.0 ? 1.0 : -1.0)
                : 1.0;
        const Scalar F_axial = -forcc * CA_total * u_sign;
        const Scalar F_normal = forcc * CN_total;
        const Scalar F_side = forcc * CY_total;
        forces_body = Vector3(F_axial, F_side, F_normal);
    } else {
        const Scalar sin_a = std::sin(std::abs(alpha_total));
        const Scalar cos_a = std::cos(std::abs(alpha_total));
    const Scalar CD_eff =
        CA_total * cos_a * cos_a + CD_CROSSFLOW * sin_a * sin_a;
        const Vector3 F_drag = -forcc * CD_eff * velocity_unit;
        Vector3 F_perp(0.0, forcc * CY_total * cos_a, forcc * CN_total * cos_a);
        const Scalar along_v = F_perp.dot(velocity_unit);
        F_perp -= along_v * velocity_unit;
        forces_body = F_drag + F_perp;
    }

    // The source-deck direct-body contract has no additional force projection;
    // applying this modern guard would change q*S*C after the table lookup.
    if (!direct_body_coefficients) {
        // Energy guard: F · v ≤ 0
        const Scalar F_along_v = forces_body.dot(velocity_unit);
        if (F_along_v > 0.0) {
            forces_body -= F_along_v * velocity_unit;
        }
    }

    // ----- Moments ----------------------------------------------------------
    Scalar M_roll = torqc * Cl_total;
    Scalar M_pitch = torqc * CM_total;
    Scalar M_yaw = torqc * Cn_total;

    // ----- Pack output ------------------------------------------------------
    s.forces = forces_body;
    s.moments = Vector3(M_roll, M_pitch, M_yaw);
    s.alpha = alpha;
    s.beta = beta;
    s.alpha_total = alpha_total;
    s.mach = mach;
    s.mach_raw = mach_raw;
    s.reynolds = reynolds;
    s.CA = CA_total;
    s.CN = CN_total;
    s.CM = CM_total;
    s.CY = CY_total;
    // J-MOC Phase 2 — wind-axis drag force (N), diagnostic output ONLY.
    // Drag is the component of the FINAL aerodynamic force opposing the
    // wind-relative velocity: D = -(forces_body · v_hat). `forces_body` here
    // is post-energy-guard + post-fade, so this reflects exactly the force the
    // 6-DOF sum saw this tick (no recompute drift — Rule #23/#36). The energy
    // guard above (F·v ≤ 0) makes the projection ≥ 0; the max() is a numerical
    // backstop. Reading off `forces_body` (not q·S·CA) keeps it faithful at
    // high alpha where the crossflow branch dominates. NOT fed back into the
    // dynamics — Rule #20 bit-exact trajectory preserved.
    s.drag_force_n = std::max(Scalar{0}, -forces_body.dot(velocity_unit));
    s.Cn = Cn_total;
    s.Cl = Cl_total;
    s.fin_drag = fin_drag;
    s.hinge_moment_coeff = hinge_moment_coeff;
    s.hinge_moment_Nm = hinge_moment_Nm;
    s.has_hinge_moment = static_cast<bool>(tables_.ch_delta_2d);
    s.CN_control = CN_control;
    s.CM_static = CM_static;
    s.CM_damping = CM_damp;
    s.CM_control = CM_control;
    s.CM_reference_transfer = CM_reference_transfer;
    s.CY_control = CY_control;
    s.Cn_control = Cn_control;
    s.M_roll = M_roll;
    s.M_pitch = M_pitch;
    s.M_yaw = M_yaw;
    return s;
}

void AerodynamicsModel::set_reference_length(Scalar L_ref) {
    if (L_ref <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "AerodynamicsModel::set_reference_length: L_ref must be > 0."));
    }
    // Rule #32 — the same axial/Reynolds contract enforced by the ctor.
    physical_envelope::assert_vehicle_aero_reference_length_m(L_ref);
    cfg_.L_ref = L_ref;
}

}  // namespace jihad::dynamics
