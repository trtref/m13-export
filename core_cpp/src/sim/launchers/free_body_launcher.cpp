// SPDX-License-Identifier: Apache-2.0
//
// jihad/sim/launchers/free_body_launcher.cpp — Degenerate identity launcher.
//
// CATEGORY: design_only
//
// @req SR-LAUNCH-FREEBODY-001

#include "jihad/sim/launchers/free_body_launcher.hpp"

namespace jihad::sim::launchers {

void FreeBodyLauncher::initialize(const Vector3& /*site_pos_ned*/,
                                  const Vector4& /*site_orient_quat*/) {
    // FreeBody starts in `Attached` (default-constructed status_), but the
    // first `step()` call transitions instantly to `Free`. We deliberately
    // do NOT touch the position / orientation here — `Simulator::initialize`
    // already places the rocket at the launch site via the legacy
    // `compute_*_launch_initial_state` helpers (R3.8.4 + R3.8.5 +
    // launch_initial_conditions.hpp). The launcher subsystem in R7.21 is
    // *additive* on top of those helpers; FreeBody's job is to be a no-op
    // pass-through so existing fleet golden trajectories stay bit-exact.
    //
    // Reset internal state so re-using the same instance across runs is safe.
    status_.phase = LifecyclePhase::Attached;
    status_.t_phase_start_s = 0.0;
    status_.t_in_phase_s = 0.0;
    status_.is_attached = true;
    status_.is_releasing = false;
    release_time_s_ = 0.0;
}

bool FreeBodyLauncher::step(Scalar t_s, Scalar /*dt_s*/,
                            ConstrainedState& /*state*/) {
    // FreeBody is the degenerate identity — the very first `step()` call
    // transitions Attached → Free in zero ticks (no constraint, no
    // rail-friction, no tip-off, no held-down phase). The simulator
    // immediately switches to its fast-path 6-DOF integrator on the next
    // tick.
    if (status_.phase != LifecyclePhase::Free) {
        status_.phase = LifecyclePhase::Free;
        status_.t_phase_start_s = t_s;
        status_.t_in_phase_s = 0.0;
        status_.is_attached = false;
        status_.is_releasing = false;
        release_time_s_ = t_s;
        // `state` is intentionally left untouched — the rocket inherits the
        // initial conditions established by `Simulator::initialize`.
        return false;  // launcher released; do not call step() again.
    }
    // Defensive: `step()` should not be called once Free was reached.
    // Match the contract documented in `i_launcher_model.hpp`.
    return false;
}

ReleaseEvent FreeBodyLauncher::compute_release_event() const {
    // FreeBody contributes zero perturbation to the free-flight initial
    // state — this is the bit-exact backwards-compat invariant
    // (SR-LAUNCH-FREEBODY-001). Tip-off omega = 0, exit velocity error = 0.
    ReleaseEvent evt{};
    evt.release_time_s = release_time_s_;
    return evt;
}

}  // namespace jihad::sim::launchers
