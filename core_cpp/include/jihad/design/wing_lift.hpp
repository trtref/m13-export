// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// jihad/design/wing_lift.hpp — Lifting-surface (wing) analytical estimator.
//
// Models a fixed lifting surface (a *wing*) as a design-time estimate of:
//   * (CN_alpha)_wing  — wing normal-force slope referenced to the body
//                        cross-section S_ref (per radian), so it sums into
//                        the same Barrowman CP roll-up as the fins.
//   * x_cp_wing         — wing center of pressure (m from nose tip).
//   * ΔCN / ΔCA         — per-(Mach, alpha) lift + induced-drag increments,
//                         referenced to S_ref, injected into the runtime aero
//                         grid so a winged airframe actually flies with the
//                         extra lift (Rule #16 runtime reach).
//
// The wing is the LIFT surface (it holds the vehicle up during level cruise);
// the fin is the CONTROL surface (it deflects to steer). They share the same
// AeroContribution struct and the same Barrowman CP roll-up (Rule #23), but
// the wing uses finite-wing lifting-surface theory (a fixed CN_alpha vs angle
// of attack) where the fin uses Barrowman's slender-fin formula (a CN_delta
// vs deflection). See static_margin.hpp::fins_contribution for the sibling.
//
// Reference (Tier A — a physical *estimate*, anchored, not fabricated):
//   * E. C. Polhamus, "A Simple Method of Estimating the Subsonic Lift and
//     Damping in Roll of Sweptback Wings", NACA TN 1862 (1949) — the
//     swept-finite-wing lift-curve-slope formula used below.
//   * USAF Stability and Control DATCOM (1978), §4.1.3.2 — wing lift.
//   * J. D. Anderson, "Fundamentals of Aerodynamics", §5.3 (finite wings,
//     induced drag CD_i = CL^2 / (pi * AR * e)).
//
// Validity envelope (a *design-time* estimate, Rule #34):
//   * Subsonic to transonic: the Polhamus slope is incompressible-ideal with
//     a Prandtl-Glauert correction. Primary regime is the cruise band the
//     winged anti-ship / cruise missiles fly in (M <= ~0.95). The supersonic
//     branch is a rough extrapolation, marked as ESTIMATE in the UI.
//   * Small angle of attack (linear lift, alpha <= ~12 deg before stall).
//   * Outside this band the estimate degrades to full-fidelity CFD (Tier B),
//     which stays documented in MOCK_DEBT::cruise-aero-fidelity. The wing
//     model never claims to be CFD.
//
#pragma once

#include "jihad/design/design_spec.hpp"  // WingSetGeom

namespace jihad::design {

// Forward decl: shared per-surface contribution (CN_alpha + x_cp), defined in
// static_margin.hpp. wing_lift.cpp includes static_margin.hpp for the body.
// WingSetGeom lives in design_spec.hpp (alongside FinSetGeom) so DesignSpec can
// carry an optional wing without a circular include.
struct AeroContribution;

// ---------------------------------------------------------------------------
// Derived geometry (Rule #37 — computed from the geometry, never declared).
// All return 0.0 on degenerate / non-finite input (graceful, no throw).
// ---------------------------------------------------------------------------

// Exposed planform area of ONE pair (both sides): S_pair = (b/2)*(Cr+Ct).
double wing_pair_area_m2(const WingSetGeom& w);

// Total exposed planform area across all panels: S_total = (count/2)*S_pair.
double wing_total_area_m2(const WingSetGeom& w);

// Aspect ratio of one pair: AR = b^2 / S_pair  (= 2b/(Cr+Ct)).
double wing_aspect_ratio(const WingSetGeom& w);

// Mean aerodynamic chord: MAC = (2/3)*Cr*(1+lambda+lambda^2)/(1+lambda),
// lambda = Ct/Cr (the taper ratio).
double wing_mac_m(const WingSetGeom& w);

// ---------------------------------------------------------------------------
// Lifting-surface lift-curve slope CL_alpha (per radian), referenced to the
// WING area, including the Prandtl-Glauert compressibility correction and
// quarter-chord sweep (Polhamus NACA TN 1862):
//
//   beta  = sqrt(|1 - M^2|)
//   CL_a  = 2*pi*AR / (2 + sqrt(4 + AR^2*(beta^2 + tan^2(Lambda))))
//
// (The radical is the singularity-free rearrangement of the textbook
//  AR^2*beta^2*(1 + tan^2 Lambda / beta^2), valid through M = 1.)
// Returns 0.0 for AR <= 0 or non-finite Mach.
// ---------------------------------------------------------------------------
double wing_lift_curve_slope_per_rad(const WingSetGeom& w, double mach);

// Induced-drag coefficient CD_i = CL^2 / (pi * AR * e), referenced to the
// WING area (e = Oswald efficiency). Returns 0.0 on degenerate input.
double wing_induced_drag_coeff(double CL, double aspect_ratio, double oswald_e);

// ---------------------------------------------------------------------------
// Barrowman-style per-surface contribution for the static-margin roll-up.
//
//   d_ref_m — body reference diameter for nondimensionalization (S_ref).
//
// Returns (CN_alpha)_wing referenced to S_ref = pi*d_ref^2/4 (so it sums with
// nose + fins) and the wing's center of pressure (m from nose tip), placed at
// the quarter-MAC subsonically and drifting aft toward the half-MAC
// supersonically. Zero contribution on degenerate / non-finite input.
// ---------------------------------------------------------------------------
AeroContribution wing_contribution(const WingSetGeom& w, double mach,
                                   double d_ref_m);

// ---------------------------------------------------------------------------
// Runtime aero-grid increments, referenced to S_ref (so they add directly
// onto the body CN / CA grid the simulator interpolates). Both are zero on
// degenerate input — a wingless airframe gets bit-exact-zero increments.
//
//   wing_cn_increment — ΔCN = (CN_alpha)_wing(mach) * alpha_rad  (linear lift,
//                        ALPHA part only; antisymmetric → safe in the |alpha| grid).
//   wing_ca_increment — ΔCA = CD_i(mach, alpha) * (S_total/S_ref) (induced drag).
//   wing_incidence_cn0 — zero-alpha CN OFFSET from the wing mounting incidence,
//                        signed for the sim CN convention (lift-up ⇒ negative).
//                        Asymmetric ⇒ applied as a continuous CN0 on the aero
//                        config, NOT via the |alpha| table (J-CAH.FIX).
// ---------------------------------------------------------------------------
double wing_cn_increment(const WingSetGeom& w, double mach, double alpha_rad,
                         double d_ref_m);
double wing_ca_increment(const WingSetGeom& w, double mach, double alpha_rad,
                         double d_ref_m);
double wing_incidence_cn0(const WingSetGeom& w, double mach, double d_ref_m);

}  // namespace jihad::design
