/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/gnc_fused/fused_guidance_gravity_turn.hpp — FRG midcourse guidance law.
//
// INDEPENDENT clone of v4's s_s 3/5 branch (GUIDANCE.cpp:899): du_pitch = −α,
// du_yaw = −β — the gravity-turn / aerodynamic-null coast that drives the angle
// of attack and sideslip to zero so the body follows its ballistic flight path
// with minimal lift. Does NOT reuse the primary system's laws (plan §4).

#pragma once

#include "jihad/gnc/types.hpp"
#include "jihad/gnc_fused/fused_guidance_cmd.hpp"

namespace jihad::gnc_fused {

// Drive AoA (α) and sideslip (β) to zero. α = θ − γ in the pitch plane
// (θ = body pitch from nav.quat, γ = flight-path angle from nav.vel_ned);
// β = ψ − ψ_v in the yaw plane — v4's decoupled 2-plane convention. Stateless.
FrgGuidanceCmd frg_gravity_turn_stage(const jihad::gnc::NavState& nav) noexcept;

}  // namespace jihad::gnc_fused
