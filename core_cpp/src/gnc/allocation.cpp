// SPDX-License-Identifier: Apache-2.0
// jihad/gnc/allocation.cpp — Allocator implementations.
//
// CATEGORY: flight_essential

#include "jihad/common/no_exceptions.hpp"
#include "jihad/gnc/allocation.hpp"
#include "jihad/gnc/scheduler_air_data.hpp"

#include <algorithm>
#include <cmath>

namespace jihad::gnc {

namespace {

// J-R7.19.2 — Rule #12 R-floor for allocators. Returns true iff every
// component of the input moment vector is finite. Used at the entry of
// each allocator to reject NaN/Inf-poisoned ControlCmd input before it
// reaches the inverse-mixer / scalar divisions (which would silently
// propagate the poison into fin_deflections / rcs_pulses / tvc_gimbal).
//
// Discovered by Rule #30 contract test
// (`test_actuator_allocator_contract.cpp::AdversarialInputDoesNotPropagateNaN`,
// J-R7.18.4 audit). Closure replaces the MOCK_DEBT entry
// `allocator-nan-propagation-debt` with this in-tree guard.
inline bool moment_is_finite(const ControlCmd& ctrl) noexcept {
    return std::isfinite(ctrl.moment_body(0))
        && std::isfinite(ctrl.moment_body(1))
        && std::isfinite(ctrl.moment_body(2));
}

}  // namespace

// ===========================================================================
// Mixing helpers
// ===========================================================================
VirtualFins forward_mix(const Vector4& fins, FinLayout layout) {
    const Scalar d1 = fins(0), d2 = fins(1), d3 = fins(2), d4 = fins(3);
    VirtualFins v{};
    if (layout == FinLayout::X) {
        v.delta_pitch = 0.25 * (-d1 - d2 + d3 + d4);
        v.delta_yaw = 0.25 * (-d1 + d2 + d3 - d4);
        v.delta_roll = 0.25 * (d1 + d2 + d3 + d4);
    } else {
        v.delta_pitch = 0.5 * (-d1 + d3);
        v.delta_yaw = 0.5 * (d2 - d4);
        v.delta_roll = 0.25 * (d1 - d2 + d3 - d4);
    }
    return v;
}

Vector4 inverse_mix(Scalar dp, Scalar dy, Scalar dr, FinLayout layout) {
    Vector4 f;
    if (layout == FinLayout::X) {
        f(0) = -dp - dy + dr;
        f(1) = -dp + dy + dr;
        f(2) = dp + dy + dr;
        f(3) = dp - dy + dr;
    } else {
        f(0) = -dp + dr;
        f(1) = dy - dr;
        f(2) = dp + dr;
        f(3) = -dy - dr;
    }
    return f;
}

VirtualFins moments_to_virtual_deflections(const Vector3& M, Scalar q_dyn,
                                            Scalar s_ref, Scalar d_ref,
                                            Scalar cm_delta, Scalar cn_delta,
                                            Scalar cl_delta) {
    constexpr Scalar EPS = 1e-9;
    const Scalar qSD = q_dyn * s_ref * d_ref;
    if (qSD < EPS) return {0.0, 0.0, 0.0};
    const Scalar cmd = (std::abs(cm_delta) > EPS) ? cm_delta : EPS;
    const Scalar cnd = (std::abs(cn_delta) > EPS) ? cn_delta : EPS;
    const Scalar cld = (std::abs(cl_delta) > EPS) ? cl_delta : EPS;
    return {M(1) / (qSD * cmd),  // pitch from My
            M(2) / (qSD * cnd),   // yaw from Mz
            M(0) / (qSD * cld)};  // roll from Mx
}

// ===========================================================================
// BallisticPassthroughAllocator
// ===========================================================================
BallisticPassthroughAllocator::BallisticPassthroughAllocator(const Vector4& f)
    : fixed_(f) {}

ActuatorCmd BallisticPassthroughAllocator::allocate(const ControlCmd&,
                                                     const NavState&) {
    ActuatorCmd c;
    c.fin_deflections = fixed_;
    c.meta["allocator"] = 0.0;  // diagnostic placeholder
    return c;
}

// ===========================================================================
// FinAllocator
// ===========================================================================
FinAllocator::FinAllocator(FinAllocatorParams params) : p_(std::move(params)) {
    for (int i = 0; i < 4; ++i) {
        if (p_.delta_min(i) >= p_.delta_max(i)) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "FinAllocator: delta_min must be < delta_max element-wise."));
        }
    }
}

Scalar FinAllocator::estimate_q_dyn(const NavState& nav) const {
    // F-CPP-6 (J-GNC-STRUCT.1, 2026-06-29 — Rule #37 input-derived physics):
    // dynamic pressure must use ISA density AT ALTITUDE, not a fixed sea-level
    // ρ=1.225. The old constant over-estimated q (and therefore fin control
    // authority) at altitude — e.g. at 15 km ρ_isa ≈ 0.19 kg/m³ (≈ 16% of
    // sea level), so a fixed 1.225 over-states q by ~6×, telling the
    // weighting logic the fins are far more effective than they are.
    // Rule #23: reuse the canonical ISA derivation the 2-D gain schedulers
    // already use (derive_scheduler_air_data.q_dynamic_pa = ½·ρ_isa(h)·|v|²),
    // so the allocator's q and the controller's scheduling q agree bit-exactly
    // (same ρ₀·exp(−max(h,0)/H) formula). Adversarial-safe: the helper returns
    // q=0 on a non-finite NavState (Rule #12) rather than propagating NaN.
    return derive_scheduler_air_data_at_boundary(
               nav, DynamicPressureSampleBoundary::CurrentSchedulerTick)
        .q_dynamic_pa;
}

ActuatorCmd FinAllocator::allocate(const ControlCmd& ctrl, const NavState& nav) {
    const Scalar q_dyn = estimate_q_dyn(nav);
    ActuatorCmd out;
    out.meta["allocator"] = 1.0;
    out.meta["q_dyn"] = q_dyn;

    // Rule #12 R-floor — reject NaN/Inf moment before inverse-mixer.
    // J-R7.19.2 — Rule #30 contract test would otherwise see NaN reach fin_deflections.
    if (!moment_is_finite(ctrl)) {
        out.meta["rejected_nan_input"] = 1.0;
        return out;  // saturated zero
    }

    if (q_dyn < p_.q_dyn_floor) {
        out.meta["below_q_dyn_floor"] = 1.0;
        return out;  // zeros
    }

    // Step 1: moment → virtual deflections.
    VirtualFins v = moments_to_virtual_deflections(
        ctrl.moment_body, q_dyn, p_.s_ref, p_.d_ref, p_.cm_delta, p_.cn_delta,
        p_.cl_delta);
    last_virtual_ = v;
    // Step 2: inverse mix.  cm_delta/cn_delta are signed physical
    // derivatives; no fin-location sign transform is permitted here.
    Vector4 fins_raw = inverse_mix(v.delta_pitch, v.delta_yaw, v.delta_roll,
                                     p_.layout);
    // Step 3: trim + scale.
    Vector4 fins_cal = fins_raw.cwiseProduct(p_.delta_scale) + p_.delta_trim;
    // Step 4: clip.
    Vector4 fins_clipped = fins_cal.cwiseMax(p_.delta_min).cwiseMin(p_.delta_max);
    bool sat = false;
    for (int i = 0; i < 4; ++i) {
        if (fins_clipped(i) != fins_cal(i)) {
            sat = true;
            break;
        }
    }

    out.fin_deflections = fins_clipped;
    out.meta["saturated"] = sat ? 1.0 : 0.0;
    return out;
}

// ===========================================================================
// TVCAllocator
// ===========================================================================
ActuatorCmd TVCAllocator::allocate(const ControlCmd& ctrl, const NavState& nav) {
    ActuatorCmd out;
    out.meta["allocator"] = 2.0;
    out.meta["thrust"] = nav.thrust;

    if (nav.thrust < p_.thrust_floor || p_.L_tvc <= 0.0) {
        out.meta["below_thrust_floor"] = 1.0;
        return out;
    }

    const Scalar M_pitch = ctrl.moment_body(1);
    const Scalar M_yaw = ctrl.moment_body(2);
    const Scalar denom = nav.thrust * p_.L_tvc;
    Scalar theta_y = M_pitch / denom;
    Scalar theta_z = M_yaw / denom;
    Scalar ty_clip = std::clamp(theta_y, -p_.gimbal_max_rad, p_.gimbal_max_rad);
    Scalar tz_clip = std::clamp(theta_z, -p_.gimbal_max_rad, p_.gimbal_max_rad);
    bool sat = (ty_clip != theta_y) || (tz_clip != theta_z);

    out.tvc_gimbal(0) = ty_clip;
    out.tvc_gimbal(1) = tz_clip;
    out.meta["saturated"] = sat ? 1.0 : 0.0;
    return out;
}

// ===========================================================================
// RCSAllocator
// ===========================================================================
RCSAllocator::RCSAllocator(RCSAllocatorParams params) : p_(std::move(params)) {
    if (p_.n_thrusters != 6) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "RCSAllocator: only 6-thruster RCS is supported (one pair per axis)"));
    }
}

ActuatorCmd RCSAllocator::allocate(const ControlCmd& ctrl, const NavState&) {
    ActuatorCmd out;
    out.rcs_pulses = Eigen::VectorXd::Zero(p_.n_thrusters);

    // Rule #12 R-floor — reject NaN/Inf moment. NaN > deadband == false in
    // IEEE 754, so without this gate, NaN input silently emits zeros — that
    // is acceptable output here but the rejection metadata makes the
    // failure visible (Rule #13 fail-loud).
    if (!moment_is_finite(ctrl)) {
        out.meta["allocator"] = 3.0;
        out.meta["rejected_nan_input"] = 1.0;
        return out;
    }

    for (int axis = 0; axis < 3; ++axis) {
        const Scalar mag = ctrl.moment_body(axis);
        if (std::abs(mag) < p_.deadband_Nm) continue;
        const Scalar duty = std::clamp(std::abs(mag) / p_.moment_per_thruster_Nm,
                                         Scalar(0.0), Scalar(1.0));
        if (mag > 0.0) {
            out.rcs_pulses(2 * axis) = duty;
        } else {
            out.rcs_pulses(2 * axis + 1) = duty;
        }
    }
    out.meta["allocator"] = 3.0;
    return out;
}

// ===========================================================================
// BlendedAllocator
// ===========================================================================
BlendedAllocator::BlendedAllocator(std::shared_ptr<FinAllocator> fin,
                                     std::shared_ptr<TVCAllocator> tvc,
                                     std::shared_ptr<RCSAllocator> rcs,
                                     BlenderParams params)
    : fin_(std::move(fin)),
      tvc_(std::move(tvc)),
      rcs_(std::move(rcs)),
      p_(params) {
    if (!fin_ && !tvc_ && !rcs_) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "BlendedAllocator: at least one underlying allocator required"));
    }
}

ActuatorCmd BlendedAllocator::allocate(const ControlCmd& ctrl,
                                        const NavState& nav) {
    // Rule #12 R-floor — reject upstream before fanning out to sub-allocators
    // (the scalar `* w_fin` blend would multiply NaN by zero giving NaN).
    if (!moment_is_finite(ctrl)) {
        ActuatorCmd out;
        out.meta["allocator"] = 4.0;
        out.meta["rejected_nan_input"] = 1.0;
        return out;
    }

    // F-CPP-6 (Rule #37 + Rule #23): ISA density at altitude, not fixed
    // ρ=1.225 — same canonical helper FinAllocator::estimate_q_dyn uses, so
    // the fin/TVC blend weight responds to the real q-falloff with altitude
    // (a fixed sea-level ρ kept w_fin pinned high in thin air, starving the
    // TVC blend exactly when fins lose authority).
    const Scalar q_dyn =
        derive_scheduler_air_data_at_boundary(
            nav, DynamicPressureSampleBoundary::CurrentSchedulerTick)
            .q_dynamic_pa;

    Scalar w_fin{};
    if (q_dyn >= p_.q_high_pa) {
        w_fin = 1.0;
    } else if (q_dyn <= p_.q_low_pa) {
        w_fin = 0.0;
    } else {
        w_fin = (q_dyn - p_.q_low_pa) / (p_.q_high_pa - p_.q_low_pa);
    }
    const Scalar w_lq = 1.0 - w_fin;

    ControlCmd ctrl_fin{ctrl};
    ctrl_fin.moment_body = ctrl.moment_body * w_fin;
    ctrl_fin.saturated = false;

    ControlCmd ctrl_lq{ctrl};
    ctrl_lq.moment_body = ctrl.moment_body * w_lq;
    ctrl_lq.saturated = false;

    ActuatorCmd out;
    out.meta["allocator"] = 4.0;
    out.meta["q_dyn"] = q_dyn;
    out.meta["w_fin"] = w_fin;
    out.meta["w_low_q"] = w_lq;

    if (fin_ && w_fin > 0.0) {
        ActuatorCmd cmd_f = fin_->allocate(ctrl_fin, nav);
        out.fin_deflections = cmd_f.fin_deflections;
    }
    if (tvc_ && w_lq > 0.0) {
        ActuatorCmd cmd_t = tvc_->allocate(ctrl_lq, nav);
        out.tvc_gimbal = cmd_t.tvc_gimbal;
    }
    if (rcs_ && w_lq > 0.0) {
        ActuatorCmd cmd_r = rcs_->allocate(ctrl_lq, nav);
        out.rcs_pulses = cmd_r.rcs_pulses;
    }
    return out;
}

// ===========================================================================
// PhaseDrivenAllocator
// ===========================================================================
PhaseDrivenAllocator::PhaseDrivenAllocator(
    std::vector<AllocatorPhaseRange> schedule,
    std::shared_ptr<ActuatorAllocator> fallback)
    : schedule_(std::move(schedule)), fallback_(std::move(fallback)) {
    if (schedule_.empty()) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "PhaseDrivenAllocator: schedule cannot be empty"));
    }
    if (!fallback_) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "PhaseDrivenAllocator: fallback cannot be null"));
    }
}

ActuatorAllocator& PhaseDrivenAllocator::select(int phase) {
    for (auto& r : schedule_) {
        if (phase >= r.low && phase <= r.high) return *r.allocator;
    }
    return *fallback_;
}

ActuatorCmd PhaseDrivenAllocator::allocate(const ControlCmd& ctrl,
                                            const NavState& nav) {
    // Rule #12 R-floor — defense-in-depth. The selected sub-allocator
    // has its own gate, but PhaseDriven is the public boundary; rejecting
    // here also keeps the metadata consistent (phase + rejection in same
    // ActuatorCmd) instead of relying on the sub-allocator's metadata.
    if (!moment_is_finite(ctrl)) {
        ActuatorCmd out;
        out.meta["phase_driven_active"] = 99.0;
        out.meta["phase"] = static_cast<Scalar>(nav.flight_phase);
        out.meta["rejected_nan_input"] = 1.0;
        return out;
    }

    ActuatorAllocator& alloc = select(nav.flight_phase);
    ActuatorCmd out = alloc.allocate(ctrl, nav);
    out.meta["phase_driven_active"] = 99.0;  // placeholder marker
    out.meta["phase"] = static_cast<Scalar>(nav.flight_phase);
    return out;
}

}  // namespace jihad::gnc
