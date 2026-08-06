// SPDX-License-Identifier: Apache-2.0
// @req SR-DYN-TVC-001
// CATEGORY: flight_essential
//
// jihad/dynamics/tvc_model.hpp
//
// J-FAULT.2.2 (Phase 2 sub-session B.4, 2026-06-06) — minimal stub for
// Thrust-Vector Control nozzle. Header-only.
//
// **Why a stub** — the founding instance of the J-FAULT.2.2 series
// (tvc_stuck fault injection) needs a target model: a class on which
// `jam_at(pitch, yaw)` + `release_jam()` can be called. The current
// JIHAD catalog (38/38 rockets per AGENTS.md §6.3 maturity matrix)
// uses fin-only actuation — none of the on-disk rocket archetypes
// instantiate a TVC nozzle, and `Simulator` therefore holds no
// `TvcModel` member today. Rather than block J-FAULT.2.2 on the
// architectural integration work (~12-16h: aero-side moment coupling,
// per-stage TVC config in `presets.py`, controller allocation
// pathway, baseline parity tests), this header ships the minimal POD
// surface that the fault injector + the Vue editor + the wire
// translation layer need to lock down the operator-facing contract
// END-TO-END for the `tvc_stuck` fault TODAY.
//
// **Full Simulator integration is deferred to J-FAULT.2.2.WIDER-SWEEP**
// (~12-16h, blocked on a TVC-capable rocket archetype landing in the
// catalog — e.g. an HGV or air-breathing cruise sustainer with a
// gimballed nozzle). The skeleton lands without that, so the Pydantic
// + TS + Vue + i18n + audit-log layers all carry the contract through
// pybind into a real `TvcModel` instance NOW (Rule #1: backend exists
// before UI ships; Rule #16: the runtime consumer is the test
// harness + the fault injector — both wired this session).
//
// **Scope of the stub** — `TvcModel` is a 2-axis (pitch + yaw)
// nozzle gimbal model with:
//   * `set_command(pitch_rad, yaw_rad)` — accept commands (no-op for
//     a stub; real model would apply a 1st/2nd-order servo lag)
//   * `current_pitch_rad()` / `current_yaw_rad()` — read outputs
//   * `jam_at(pitch_rad, yaw_rad)` — freeze outputs at a target
//   * `release_jam()` — restore commanded passthrough
//   * `is_jammed()` — query state
//   * `reset()` — clear jam + zero commands (Monte Carlo independence)
//
// **No servo dynamics, no aero coupling, no propulsion moment** —
// those land with the wider-sweep integration. The stub exists so the
// fault injector + the fault manager + the operator authoring chain
// can be tested end-to-end TODAY.
//
// Rule compliance
// ───────────────
//
// * Rule #6  — CATEGORY: flight_essential because `jam_at()` is a
//   real-time-safe primitive (no heap, no exceptions) that lands in
//   the flight binary when a TVC archetype eventually arrives. The
//   fault injector that DRIVES `jam_at()` remains design_only (see
//   `core_cpp/include/jihad/sim/fault_injection/actuator_faults/
//   tvc_stuck_fault_injector.hpp`).
//
// * Rule #12 — `jam_at()` accepts any finite Scalar pair; the
//   Pydantic boundary clamps `[-π/4, π/4]` per typical TVC gimbal
//   envelope (Sutton & Biblarz, *Rocket Propulsion Elements* §16.4 —
//   gimbal angles of ±10° to ±20° are typical for medium-class
//   launchers; ±45° is the extreme upper bound for thrust-vectoring
//   warheads).
//
// * Rule #20 — `reset()` restores byte-identical state regardless of
//   prior `jam_at` / `set_command` history; the optional jam_state_
//   is the only persistent member.
//
// * Rule #25 — every scalar carries `_rad` suffix; every method's
//   return type matches its input by construction.
//
// * Rule #26 — header-only inline (no .cpp), no heap, no virtual
//   dispatch (this is a concrete leaf class, not an interface), no
//   blocking calls. `noexcept` on every member.
//
// * Rule #39 — every member initialised in-class (`cmd_*_rad_ = 0.0`,
//   `jam_state_ = std::nullopt`).
//
// * Rule #45 — no global state; all state is on the instance.

#pragma once

#include "jihad/common/types.hpp"

#include <optional>
#include <utility>

namespace jihad::dynamics {

class TvcModel {
public:
    TvcModel() noexcept = default;

    /// Accept commanded gimbal angles. When jammed, the command is
    /// stored but the output (read via current_*_rad) stays at the
    /// jam target — same pattern as `ActuatorModel::jam_fin` /
    /// `release_fin`.
    void set_command(Scalar pitch_rad, Scalar yaw_rad) noexcept {
        cmd_pitch_rad_ = pitch_rad;
        cmd_yaw_rad_ = yaw_rad;
    }

    /// Freeze the gimbal at a 2-axis target. Idempotent: calling
    /// again with a different target updates the jam. Mirrors the
    /// `ActuatorModel::jam_fin(idx, angle)` contract used by the
    /// servo_stuck + servo_runaway fault injectors (Rule #23 — the
    /// J-FAULT.2.1 / J-FAULT.2.1B pattern transplanted to TVC).
    void jam_at(Scalar pitch_rad, Scalar yaw_rad) noexcept {
        jam_state_ = std::make_pair(pitch_rad, yaw_rad);
    }

    /// Clear the jam so commanded angles pass through again.
    /// Idempotent (no-op if already unjammed).
    void release_jam() noexcept {
        jam_state_.reset();
    }

    /// True iff a jam is currently active.
    [[nodiscard]] bool is_jammed() const noexcept {
        return jam_state_.has_value();
    }

    /// Current pitch output. When jammed → jam target's pitch;
    /// otherwise → last commanded pitch.
    [[nodiscard]] Scalar current_pitch_rad() const noexcept {
        return jam_state_.has_value() ? jam_state_->first : cmd_pitch_rad_;
    }

    /// Current yaw output. When jammed → jam target's yaw;
    /// otherwise → last commanded yaw.
    [[nodiscard]] Scalar current_yaw_rad() const noexcept {
        return jam_state_.has_value() ? jam_state_->second : cmd_yaw_rad_;
    }

    /// Reset to a clean, byte-identical post-construction state.
    /// Called between Monte Carlo trials so fault state never leaks
    /// across trials (Rule #20 trial independence).
    void reset() noexcept {
        cmd_pitch_rad_ = Scalar{0};
        cmd_yaw_rad_ = Scalar{0};
        jam_state_.reset();
    }

    /// Jam target for diagnostics + tests. Returns nullopt when
    /// not jammed.
    [[nodiscard]] const std::optional<std::pair<Scalar, Scalar>>&
    jam_state() const noexcept {
        return jam_state_;
    }

private:
    Scalar cmd_pitch_rad_ = Scalar{0};
    Scalar cmd_yaw_rad_ = Scalar{0};
    // Optional jam target: {pitch_rad, yaw_rad}. nullopt ⇒ commands
    // pass through to the outputs.
    std::optional<std::pair<Scalar, Scalar>> jam_state_;
};

}  // namespace jihad::dynamics
