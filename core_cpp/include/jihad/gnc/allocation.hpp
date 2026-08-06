/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// @req SR-PER-005
// CATEGORY: flight_essential

// jihad/gnc/allocation.hpp — Actuator allocators (fins, TVC, RCS, blender).
//
// Parity with 6DOF_v4_pure/gnc/allocation/*.py.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/types.hpp"

#include <array>
#include <memory>
#include <optional>
#include <stdexcept>
#include <string>
#include <vector>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// Mixing helpers (X / + fin layouts, signed coefficient contract)
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding FinLayout requires:
//   - allocation.cpp (forward_mix / inverse_mix branches per layout)
//   - aerodynamics.cpp::FinConfig (mirror enum must add same value)
//   - presets.py fin-layout decoding + wizard YAML enum
//   - DAL B reviewer pass (drives control surface mixing on every tick)
// Rationale: only 2 industry-standard fin orientations exist on cruciform
// missiles (X = roll-aligned, Plus = pitch/yaw-aligned). A new layout =
// new airframe class, not an enum extension.
enum class FinLayout { X, Plus };
// CLOSED-ENUM (Rule #24): adding FinLocation requires:
//   - allocation and aerodynamics parallel mirror enums kept in lock-step
//   - wizard YAML enum (`web/public/data/.../rocket_properties.yaml::geometry.fin_location_kind`)
//   - draftToDesignSpec.ts + pybind FinLocation
//   - Rule #18 stability derivation (response_type depends on fin location)
//   - DAL B reviewer pass (signed Cmd/Cnd convention on commanded pitch/yaw)
// Rationale: 3 placements cover the universe of fixed-fin missiles —
// Tail (NMP response), Canard (min-phase response), Both (mixed). A new
// value would be a new airframe taxonomy, not an enum extension.
enum class FinLocation { Tail, Canard, Both };

// Forward mixer: 4 fin deflections → (pitch, yaw, roll) virtual.
// Mirrors aerodynamics.py::compute_state fin mixing.
struct VirtualFins {
    Scalar delta_pitch;
    Scalar delta_yaw;
    Scalar delta_roll;
};

VirtualFins forward_mix(const Vector4& fins, FinLayout layout = FinLayout::X);

// Inverse mixer: virtual deflections → 4 physical fins.
Vector4 inverse_mix(Scalar delta_pitch, Scalar delta_yaw, Scalar delta_roll,
                    FinLayout layout = FinLayout::X);

// Linearised inverse aero map: body moments → virtual fin deflections.
//   delta_pitch = M_pitch / (q_dyn * S_ref * D_ref * CM_delta)   (etc.)
// q_dyn below 1e-9 returns zeros.
VirtualFins moments_to_virtual_deflections(const Vector3& moment_body,
                                            Scalar q_dyn, Scalar s_ref,
                                            Scalar d_ref, Scalar cm_delta,
                                            Scalar cn_delta, Scalar cl_delta);

// ---------------------------------------------------------------------------
// Abstract allocator base
// ---------------------------------------------------------------------------
class ActuatorAllocator {
   public:
    virtual ~ActuatorAllocator() = default;
    virtual ActuatorCmd allocate(const ControlCmd& ctrl, const NavState& nav) = 0;
    virtual const char* name() const noexcept { return "abstract"; }
};

// ---------------------------------------------------------------------------
// BallisticPassthroughAllocator — emits a fixed config-driven 4-fin pattern.
// ---------------------------------------------------------------------------
class BallisticPassthroughAllocator : public ActuatorAllocator {
   public:
    explicit BallisticPassthroughAllocator(const Vector4& fixed_deflections);
    ActuatorCmd allocate(const ControlCmd&, const NavState&) override;
    const char* name() const noexcept override { return "ballistic_passthrough"; }

   private:
    Vector4 fixed_;
};

// ---------------------------------------------------------------------------
// FinAllocator — inverse mixer with X/+ geometry and signed derivatives.
// ---------------------------------------------------------------------------
struct FinAllocatorParams {
    FinLayout layout = FinLayout::X;
    // Geometric metadata retained on the wire/ABI. It does not alter the sign
    // of signed cm_delta/cn_delta derivatives.
    FinLocation location = FinLocation::Tail;
    Scalar s_ref = 0.01327;
    Scalar d_ref = 0.13;
    Scalar cm_delta = 0.05;
    Scalar cn_delta = 0.05;
    Scalar cl_delta = 1.0;
    Vector4 delta_min = -Vector4::Constant(20.0 * 0.017453292519943295);
    Vector4 delta_max = Vector4::Constant(20.0 * 0.017453292519943295);
    Vector4 delta_trim = Vector4::Zero();
    Vector4 delta_scale = Vector4::Ones();
    Scalar q_dyn_floor = 50.0;
};

class FinAllocator : public ActuatorAllocator {
   public:
    explicit FinAllocator(FinAllocatorParams params);
    ActuatorCmd allocate(const ControlCmd& ctrl, const NavState& nav) override;
    const char* name() const noexcept override { return "fins"; }

    const FinAllocatorParams& params() const noexcept { return p_; }
    const VirtualFins& last_virtual() const noexcept { return last_virtual_; }

   private:
    FinAllocatorParams p_;
    VirtualFins last_virtual_{0.0, 0.0, 0.0};

    Scalar estimate_q_dyn(const NavState& nav) const;
};

// ---------------------------------------------------------------------------
// TVCAllocator — single-axis gimbal (pitch + yaw, no roll).
// ---------------------------------------------------------------------------
struct TVCAllocatorParams {
    Scalar L_tvc = 0.5;
    Scalar gimbal_max_rad = 8.0 * 0.017453292519943295;  // ±8°
    Scalar thrust_floor = 50.0;
};

class TVCAllocator : public ActuatorAllocator {
   public:
    explicit TVCAllocator(TVCAllocatorParams params) : p_(std::move(params)) {}
    ActuatorCmd allocate(const ControlCmd& ctrl, const NavState& nav) override;
    const char* name() const noexcept override { return "tvc"; }

    const TVCAllocatorParams& params() const noexcept { return p_; }

   private:
    TVCAllocatorParams p_;
};

// ---------------------------------------------------------------------------
// RCSAllocator — 6-thruster bang-bang reaction control system.
// ---------------------------------------------------------------------------
struct RCSAllocatorParams {
    int n_thrusters = 6;
    Scalar moment_per_thruster_Nm = 5.0;
    Scalar deadband_Nm = 0.05;
};

class RCSAllocator : public ActuatorAllocator {
   public:
    explicit RCSAllocator(RCSAllocatorParams params);
    ActuatorCmd allocate(const ControlCmd& ctrl, const NavState&) override;
    const char* name() const noexcept override { return "rcs"; }

    const RCSAllocatorParams& params() const noexcept { return p_; }

   private:
    RCSAllocatorParams p_;
};

// ---------------------------------------------------------------------------
// BlendedAllocator — schedules fins/TVC/RCS by dynamic pressure.
// ---------------------------------------------------------------------------
struct BlenderParams {
    Scalar q_low_pa = 100.0;
    Scalar q_high_pa = 1000.0;
};

class BlendedAllocator : public ActuatorAllocator {
   public:
    BlendedAllocator(std::shared_ptr<FinAllocator> fin,
                     std::shared_ptr<TVCAllocator> tvc,
                     std::shared_ptr<RCSAllocator> rcs,
                     BlenderParams params = {});
    ActuatorCmd allocate(const ControlCmd& ctrl, const NavState& nav) override;
    const char* name() const noexcept override { return "blended"; }

    const BlenderParams& params() const noexcept { return p_; }
    const FinAllocator* fin_allocator() const noexcept { return fin_.get(); }
    const TVCAllocator* tvc_allocator() const noexcept { return tvc_.get(); }
    const RCSAllocator* rcs_allocator() const noexcept { return rcs_.get(); }

   private:
    std::shared_ptr<FinAllocator> fin_;
    std::shared_ptr<TVCAllocator> tvc_;
    std::shared_ptr<RCSAllocator> rcs_;
    BlenderParams p_;
};

// ---------------------------------------------------------------------------
// PhaseDrivenAllocator — keyed on FlightPhase.
// ---------------------------------------------------------------------------
struct AllocatorPhaseRange {
    int low;
    int high;
    std::shared_ptr<ActuatorAllocator> allocator;
};

class PhaseDrivenAllocator : public ActuatorAllocator {
   public:
    PhaseDrivenAllocator(std::vector<AllocatorPhaseRange> schedule,
                          std::shared_ptr<ActuatorAllocator> fallback);
    ActuatorCmd allocate(const ControlCmd& ctrl, const NavState& nav) override;
    const char* name() const noexcept override { return "phase_driven"; }

   private:
    std::vector<AllocatorPhaseRange> schedule_;
    std::shared_ptr<ActuatorAllocator> fallback_;

    ActuatorAllocator& select(int phase);
};

}  // namespace jihad::gnc
