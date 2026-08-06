/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// jihad/design/design_spec.hpp — POD types for design-time analytical estimators.
//
// SCOPE: This header defines a *minimal* POD struct used by reduced-order
// design-time tools (Barrowman static margin, T/W ratio, ballistic apogee
// estimator). It is NOT a replacement for the full RocketSpec used by
// the runtime simulator (which uses tabulated aero, full mass-properties
// model, etc.).
//
// Rationale: design-time UI (Stages 1-3 composers) needs a lightweight,
// WebAssembly-friendly value type that Embind can copy across the JS↔WASM
// boundary cheaply. std::optional is replaced by has_* booleans for the
// same reason (Embind-friendly).
//
// All quantities SI: meters, kilograms, Newtons, seconds.
// Body frame: +X nose tip is origin; positive x downstream toward tail.
//
// Reference: DESIGN_TIME_FEEDBACK_PLAN.md §1 (SR-UX-036..045).

#pragma once

namespace jihad::design {

// ---------------------------------------------------------------------------
// Nose cone shape — used by Barrowman to pick CN_α and x_cp formulas.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding NoseShape requires:
//   - design_spec.cpp + Barrowman CN_α/x_cp formula table per shape
//   - Page12Frame.vue nose-shape picker + Pydantic schema
//   - shared/schemas/enums/vehicle.yaml + TS codegen
//   - Rule #18 stability derivation (static margin depends on x_cp)
//   - DAL D reviewer pass (design-time vehicle composition)
// Rationale: 4 shapes (Conical / Ogive / Parabolic / VonKarman) cover
// the canonical Barrowman nose-cone taxonomy (Barrowman 1967). A new
// value = new closed-form aerodynamic formula.
enum class NoseShape : int {
    Conical    = 0,
    Ogive      = 1,
    Parabolic  = 2,
    VonKarman  = 3,
};

struct NoseConeGeom {
    NoseShape shape         = NoseShape::Ogive;
    double    length_m      = 0.30;   // L_n
    double    base_diameter_m = 0.155; // d at base of nose
};

// ---------------------------------------------------------------------------
// Cylindrical body tube (constant diameter, no transitions for v0).
// ---------------------------------------------------------------------------
struct BodyTubeGeom {
    double length_m   = 1.50;
    double diameter_m = 0.155;
};

// ---------------------------------------------------------------------------
// Trapezoidal fin set (3 or 4 fins, identical, evenly spaced).
//
//      tip_chord (Ct)
//     ┌──────────┐
//     │          │←── tip leading edge (after sweep_length m from root LE)
//     │           ╲
//     │            ╲     semi_span (s)
//     │             ╲
//     └──────────────┘
//          root_chord (Cr) → at body surface
//     ↑
//     position_from_nose_m (XB)  — axial position of root leading edge
// ---------------------------------------------------------------------------
struct FinSetGeom {
    int    count                = 4;     // 3 or 4
    double root_chord_m         = 0.20;  // Cr
    double tip_chord_m          = 0.10;  // Ct
    double semi_span_m          = 0.12;  // s
    double sweep_length_m       = 0.05;  // m (axial distance, root LE → tip LE)
    double position_from_nose_m = 1.70;  // XB (axial position of root LE)
};

// ---------------------------------------------------------------------------
// Wing set (fixed lifting surface) — the LIFT analogue of the fin (CONTROL).
//
// Unlike FinSetGeom (Barrowman slender-fin, sweep stored as a linear offset),
// the wing uses finite-wing lifting-surface theory, so it stores the sweep
// ANGLE (the CL_alpha formula needs tan Lambda) and the FULL span of one pair.
// See jihad/design/wing_lift.hpp for the estimator + derivations.
//
//   count                — number of wing panels (2 = one pair).
//   span_m  (b)          — full tip-to-tip span of one pair.
//   sweep_deg (Lambda)   — quarter-chord sweep angle (deg).
// ---------------------------------------------------------------------------
struct WingSetGeom {
    int    count                = 2;     // panels (2 = one pair)
    double root_chord_m         = 0.40;  // Cr
    double tip_chord_m          = 0.20;  // Ct
    double span_m               = 1.00;  // b (full tip-to-tip span of a pair)
    double sweep_deg            = 25.0;  // Lambda (quarter-chord sweep, deg)
    double position_from_nose_m = 2.00;  // axial position of root LE
    double incidence_deg        = 0.0;   // fixed incidence (reserved)
};

// ---------------------------------------------------------------------------
// DesignSpec — top-level POD passed to all design-time estimators.
//
// Design-time invariants checked by callers:
//   - nose.base_diameter_m == body.diameter_m   (nose mates the tube)
//   - mass_dry_kg > 0
//   - 0 ≤ mass_propellant_kg
//   - 0 ≤ payload_mass_kg  (metadata only, not summed into total mass)
//   - thrust_max_N > 0  (else T/W is undefined)
//   - burn_time_s > 0
//   - 0 ≤ xcg_dry_m, xcg_full_m ≤ nose.length_m + body.length_m
// ---------------------------------------------------------------------------
struct DesignSpec {
    NoseConeGeom nose;
    BodyTubeGeom body;

    FinSetGeom   fins_tail;          // always present
    bool         has_canard          = false;
    FinSetGeom   fins_canard;        // ignored when has_canard == false

    // Fixed lifting surface (wing). Defaults to absent so every pre-wing
    // vehicle is bit-exact (Rule #20): has_wing=false ⇒ zero CN/CP/drag
    // contribution everywhere (static margin, runtime aero grid, UI).
    bool         has_wing            = false;
    WingSetGeom  wing;               // ignored when has_wing == false

    double mass_dry_kg               = 80.0;
    double mass_propellant_kg        = 50.0;

    // Payload (warhead / cargo / instrumentation) mass — METADATA ONLY.
    //
    // `mass_dry_kg` ALREADY INCLUDES the warhead (operator-confirmed
    // 2026-06-28). The catalog presets store `mass_dry_kg` as the total
    // non-propellant mass (structure + warhead + electronics), and
    // `xcg_dry_m` as the empty CG with the warhead included. Adding
    // `payload_mass_kg` on top of `mass_dry_kg` would double-count the
    // warhead — this was the J-R7.10.6 bug, now reverted.
    //
    // This field is retained as metadata for display/accounting purposes
    // (e.g. knowing what fraction of dry mass is warhead) but is NOT
    // summed into `total_dry_mass_kg` or `total_mass_kg`. The mass
    // estimators read `mass_dry_kg` directly, which already accounts for
    // the warhead's contribution to T/W, ballistic range, and CG.
    double payload_mass_kg           = 0.0;

    // CG axial positions (from nose tip), at empty / full propellant.
    // Linear interpolation by propellant fraction is assumed for in-between.
    double xcg_dry_m                 = 1.20;
    double xcg_full_m                = 1.50;

    double thrust_max_N              = 1900.0;
    double burn_time_s               = 6.0;
};

// ---------------------------------------------------------------------------
// Helpers used by multiple estimators.
// ---------------------------------------------------------------------------

// Total length: nose + body. (Fins add no length — they sit on the body.)
inline double total_length_m(const DesignSpec& s) noexcept {
    return s.nose.length_m + s.body.length_m;
}

// Reference diameter for static-margin caliber definition. We pick the body
// main diameter (matches industry convention; SpaceX, Estes, OpenRocket all
// use d_body for caliber arithmetic).
inline double reference_diameter_m(const DesignSpec& s) noexcept {
    return s.body.diameter_m;
}

// Linearly interpolated CG between full and empty by propellant fraction
// remaining ∈ [0, 1]. fraction=1 → xcg_full_m; fraction=0 → xcg_dry_m.
inline double interp_cg_m(const DesignSpec& s, double prop_fraction_remaining) noexcept {
    const double f = prop_fraction_remaining < 0.0 ? 0.0
                   : prop_fraction_remaining > 1.0 ? 1.0
                   : prop_fraction_remaining;
    return s.xcg_dry_m + f * (s.xcg_full_m - s.xcg_dry_m);
}

// Total static (post-burn) mass = vehicle dry mass (warhead included).
//
// Used wherever a design-time estimator needs "the mass that stays after
// the propellant burns out" (e.g. ballistic post-burnout coast, control
// authority at burnout, propellant-range envelope from valid_range.cpp).
//
// `mass_dry_kg` already includes the warhead (constant mass ⇒ part of
// the empty vehicle). `payload_mass_kg` is metadata only and is NOT
// added — doing so would double-count the warhead.
inline double total_dry_mass_kg(const DesignSpec& s) noexcept {
    return s.mass_dry_kg;
}

// Total instantaneous mass at given propellant fraction remaining.
//
// `mass_dry_kg` includes the warhead; `payload_mass_kg` is not added
// (it would double-count). For every caller with `payload_mass_kg = 0`
// (all catalog presets, all test fixtures, all golden parity runs) this
// is BIT-EXACT identical to the legacy formula.
inline double total_mass_kg(const DesignSpec& s, double prop_fraction_remaining) noexcept {
    const double f = prop_fraction_remaining < 0.0 ? 0.0
                   : prop_fraction_remaining > 1.0 ? 1.0
                   : prop_fraction_remaining;
    return total_dry_mass_kg(s) + f * s.mass_propellant_kg;
}

}  // namespace jihad::design
