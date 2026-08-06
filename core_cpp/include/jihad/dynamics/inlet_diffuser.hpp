/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/dynamics/inlet_diffuser.hpp — Supersonic inlet pressure-recovery
// primitive for air-breathing engines (ramjet / scramjet / ducted rocket).
//
// J-R10.0.1 (DAL D, design_only).  Second primitive in the R10 Advanced
// Propulsion Physics track.  Sits downstream of `air_capture` and upstream
// of the combustor: takes a freestream condition + inlet geometry and
// returns the total-pressure recovery factor η_d that drives ramjet
// thrust performance.
//
// Why this matters
// ----------------
// In an air-breathing engine, the inlet must decelerate the captured
// supersonic stream to subsonic speeds before the combustor.  All real
// shock processes are dissipative, so the diffuser-exit stagnation
// pressure P_t2 is strictly less than the freestream stagnation
// pressure P_t∞.  The ratio
//
//     η_d  ≡  P_t2 / P_t∞                                  (∈ [0, 1])
//
// is the dominant performance parameter for an air-breather: a 5 %
// loss in η_d is roughly a 15 % loss in installed thrust at Mach 3
// (Heiser & Pratt §4.5).  Below η_d ≈ 0.30 the inlet "unstarts" — the
// terminal normal shock is expelled forward of the cowl lip, mass-flow
// collapses, and the engine extinguishes.
//
// Inlet kinds
// -----------
//   * Pitot               — single normal shock (simplest, lowest η_d at high M)
//   * OneShockCone        — single conical oblique + terminal normal shock
//   * TwoShockCone        — two conical obliques in series + terminal normal
//   * TwoDimensionalRamp  — planar (wedge) oblique + terminal normal shock
//
// Verdict taxonomy
// ----------------
//   * Subsonic      — M < 1, isentropic capture, η_d = 1
//   * Critical      — operating at or very near design Mach (peak η_d)
//   * Subcritical   — M < design (η_d high, but mass-flow reduced — buzz risk)
//   * Supercritical — M > design (shock swallowed, η_d drops sharply)
//   * Unstart       — η_d < 0.30 (or mass-flow collapse) — emergency state
//
// Engineering approximation (documented)
// --------------------------------------
// The OneShockCone / TwoShockCone treatments use the planar β-θ-M relation
// for an oblique shock at the cone half-angle, rather than the full
// Taylor-Maccoll ODE for the conical flow field.  This is the standard
// engineering simplification: post-shock stagnation-pressure ratio is
// first-order identical between cone and wedge at the same surface angle;
// the difference appears only in the rotational post-shock streamline
// pattern (which a 0-D model does not resolve anyway).  Full
// Taylor-Maccoll integration is deferred to a later R10.x session.
//
// The TwoShockCone case approximates two cones-in-series as two planar
// obliques summing the deflection angles, ignoring shock-on-shock
// interactions and the curved post-shock streamline — appropriate for
// preliminary inlet sizing, not for detailed CFD-replacement work.
//
// Categorisation
// --------------
// `design_only` (Rule #6).  This primitive is part of the R10 design-time
// air-breathing toolchain; it is NOT linked into any flight binary on
// current targets (rocket boost-glide vehicles use solid/liquid rockets
// exclusively).  When dedicated ramjet hardware lands, the equivalent
// flight-side primitive will be re-implemented with HW-validated inlet
// maps and fixed-point math.
//
// References
// ----------
//   * NACA Report 1135 (Ames Research Staff, 1953), "Equations, Tables,
//     and Charts for Compressible Flow."  Eq. 100 (normal-shock total-
//     pressure ratio, Rayleigh-Pitot); Eq. 138 (θ-β-M).
//   * Anderson, J. D., "Modern Compressible Flow: With Historical
//     Perspective," 3rd ed., McGraw-Hill, 2003.  Ch. 3 (normal shocks),
//     Ch. 4 (oblique shocks), §5.8 (supersonic inlet operating modes).
//   * Heiser, W. H. & Pratt, D. T., "Hypersonic Airbreathing Propulsion,"
//     AIAA Education Series, 1994.  §4.5 (inlet design and performance).
//
// @req SR-DSN-INLET-001
// @req SR-DSN-INLET-002
// @req SR-DSN-INLET-003

#pragma once

#include "jihad/common/types.hpp"

#include <stdexcept>

namespace jihad::dynamics {

// ---------------------------------------------------------------------------
// InletKind — taxonomy of inlet topologies handled by this primitive.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding InletKind requires:
//   - inlet_diffuser.cpp shock-train branch per topology
//   - test_inlet_diffuser.cpp + engine pipeline integration
//   - DAL B reviewer pass (drives total-pressure recovery model)
// Rationale: 4 topologies cover the canonical supersonic inlet taxonomy
// (Pitot / 1-shock cone / 2-shock cone / 2-D ramp). A new value = new
// inlet geometry with its own shock-train physics.
enum class InletKind {
    Pitot,                ///< Single normal shock (no fore-body compression).
    OneShockCone,         ///< One conical oblique + terminal normal shock.
    TwoShockCone,         ///< Two conical obliques in series + terminal normal.
    TwoDimensionalRamp,   ///< Planar wedge oblique + terminal normal shock.
};

// ---------------------------------------------------------------------------
// InletDiffuserVerdict — qualitative operating-state classification.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding InletDiffuserVerdict requires:
//   - inlet_diffuser.cpp::classify_health branch
//   - test_inlet_diffuser.cpp + engine pipeline cascade
//   - DAL B reviewer pass (drives inlet-health → propulsion verdict)
// Rationale: 5 verdicts cover the canonical inlet operating regimes
// (Subsonic / Critical / Subcritical / Supercritical / Unstart). Each
// maps to a distinct shock-train geometry. A new value = new operating
// regime, an architectural extension.
enum class InletDiffuserVerdict {
    Subsonic,        ///< M < 1 — isentropic capture, η_d = 1.
    Critical,        ///< M ≈ design Mach — operating at peak η_d.
    Subcritical,     ///< M < design (η_d high but mass-flow reduced; buzz risk).
    Supercritical,   ///< M > design (shock swallowed, η_d drops sharply).
    Unstart,         ///< η_d < 0.30 OR mass-flow collapse — emergency state.
};

// ---------------------------------------------------------------------------
// InletGeometry — static inlet description (read once per session).
// ---------------------------------------------------------------------------
struct InletGeometry {
    /// Inlet topology — controls which shock-train algorithm is applied.
    InletKind kind = InletKind::Pitot;

    /// Geometric capture (throat) area [m²].  Must be > 0.
    Scalar capture_area_m2 = 0.0;

    /// Half-angle of the first conical ramp [rad].  Used by OneShockCone
    /// and TwoShockCone (first cone).  Must lie in [0, π/3].
    Scalar cone_half_angle_rad = 0.0;

    /// Half-angle of the second conical ramp [rad], measured cumulatively
    /// from the original freestream direction (i.e. should be ≥
    /// `cone_half_angle_rad`).  Used only by TwoShockCone — the effective
    /// turn at the second shock is (second − first).  Must lie in [0, π/3].
    Scalar second_cone_half_angle_rad = 0.0;

    /// Planar wedge angle [rad].  Used only by TwoDimensionalRamp.
    /// Must lie in [0, π/3].
    Scalar ramp_angle_rad = 0.0;

    /// Design-point Mach number [-].  Informational — used purely for the
    /// verdict classification (Critical / Sub-/Supercritical).  Setting
    /// this to 0 means "unspecified"; verdict defaults to Critical when
    /// supersonic and η_d ≥ 0.30.
    Scalar design_mach = 0.0;
};

// ---------------------------------------------------------------------------
// InletFreestream — per-call ambient state.
// ---------------------------------------------------------------------------
struct InletFreestream {
    /// Freestream Mach number [-].  Must be ≥ 0.
    Scalar mach = 0.0;

    /// Freestream static pressure P_∞ [Pa].  Must be > 0.
    Scalar static_pressure_Pa = 0.0;

    /// Freestream static temperature T_∞ [K].  Must be > 0.
    Scalar static_temperature_K = 0.0;
};

// ---------------------------------------------------------------------------
// InletDiffuserResult — output of `compute_inlet_diffuser`.
// ---------------------------------------------------------------------------
struct InletDiffuserResult {
    /// Total-pressure recovery η_d = P_t2 / P_t∞ ∈ [0, 1].
    Scalar pressure_recovery = 0.0;

    /// Freestream stagnation pressure P_t∞ [Pa] (isentropic from M, P_∞).
    Scalar total_pressure_in_Pa = 0.0;

    /// Diffuser-exit stagnation pressure P_t2 [Pa] (= η_d · P_t∞).
    Scalar total_pressure_out_Pa = 0.0;

    /// Total temperature T_t [K].  Adiabatic across shocks → unchanged
    /// across the entire diffuser (= freestream T_t).
    Scalar total_temperature_K = 0.0;

    /// Mach number at the throat (subsonic, after the terminal normal
    /// shock).  Equal to freestream Mach in the subsonic regime.
    Scalar mach_at_throat = 0.0;

    /// Qualitative operating-state classification.
    InletDiffuserVerdict verdict = InletDiffuserVerdict::Subsonic;
};

// ---------------------------------------------------------------------------
// InletDiffuserError — invariant violation in geometry / freestream
// inputs, or detached-shock condition (cone/ramp angle exceeds maximum
// attached-shock deflection for the given Mach).
// ---------------------------------------------------------------------------
class InletDiffuserError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// compute_inlet_diffuser — main entry point.
//
// Algorithm (cited inline in the .cpp at each step):
//   1. Validate `geom`, `fs`, and `gamma`.
//   2. Compute freestream stagnation P_t∞, T_t (Anderson Eqs. 3.30/3.31).
//   3. If M < 1 → return Subsonic with η_d = 1.
//   4. Otherwise apply the kind-specific shock train:
//        Pitot              → single normal shock (Rayleigh-Pitot).
//        OneShockCone       → oblique (cone, planar approximation)
//                              + terminal normal shock.
//        TwoShockCone       → two obliques (θ₁, θ₂−θ₁) + terminal normal.
//        TwoDimensionalRamp → planar oblique + terminal normal.
//   5. Compute mach_at_throat = post-normal-shock subsonic Mach
//      (Anderson Eq. 3.51).
//   6. Classify verdict (Subsonic / Critical / Sub-/Supercritical /
//      Unstart) based on η_d and `design_mach`.
//   7. Clamp η_d ∈ [0, 1] for numerical sanity.
//
// Throws `InletDiffuserError` on invalid inputs or when an attached
// oblique shock does not exist for the requested (cone/ramp angle, Mach)
// pair (detached bow shock — the user should select Pitot mode instead).
//
// Default `gamma = 1.4` corresponds to dry air at ambient temperature.
// ---------------------------------------------------------------------------
[[nodiscard]] InletDiffuserResult compute_inlet_diffuser(
    const InletGeometry& geom,
    const InletFreestream& fs,
    Scalar gamma = 1.4);

}  // namespace jihad::dynamics
