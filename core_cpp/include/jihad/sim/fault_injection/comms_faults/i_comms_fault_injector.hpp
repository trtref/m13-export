// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-COMMS-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/comms_faults/i_comms_fault_injector.hpp
//
// Phase 7 sub-interface for Category-F communications faults — the
// FIFTH sub-interface family after Phase 1 sensor (A.*), Phase 2
// actuator (B.*), Phase 3 engine (C.*), and Phase 9 FCS (H.*) — per
// Rule #24 open-closed.
//
// Phase 7 scope (5 fault types):
//
//   * F.1 can_bus_drop      (J-FAULT.7.1) — CAN bus packet loss for a
//     defined `[t_start_s, t_end_s]` window. Observable effect: when
//     armed, the Simulator marks the active CAN bus as "down" — every
//     CAN-routed sensor / actuator message is silently dropped during
//     the window. Tests whether downstream FDIR + redundancy logic
//     detects the bus loss and falls back to the redundant bus.
//
//   * F.2 uart_corruption   (J-FAULT.7.2) — UART bit-flip events on a
//     chosen UART id with a per-tick probability. When `t in window`
//     and `rng.uniform(0,1) < corruption_prob`, the next telemetry
//     frame on that UART is marked corrupt + a per-injector counter
//     advances (so tests can verify the corruption rate matches the
//     configured probability after N ticks).
//
//   * F.3 telemetry_loss    (J-FAULT.7.3) — Ground-link telemetry
//     downlink packet loss for a window. Same shape as can_bus_drop
//     but targets the WS/REST telemetry channel rather than the
//     on-vehicle CAN bus. Affects what the operator sees on the
//     ground station, not what the FCS commands.
//
//   * F.4 gps_spoofing      (J-FAULT.7.4) — GPS coordinates perturbed
//     by an operator-chosen offset `(delta_lat_deg, delta_lon_deg,
//     delta_alt_m)` during the window. Returns the corruption vector
//     in NED metres; the downstream navigation backend reads the true
//     GPS measurement + adds the offset before feeding the EKF. Tests
//     whether the EKF anomaly detector + RAIM-style cross-checks
//     catch the gradual drift before the trajectory deviates.
//
//   * F.5 gps_jamming       (J-FAULT.7.5) — GPS signal-blocking;
//     degrades GPS to "no fix" for a window. Sets a flag the
//     navigation backend's GPS update reads to skip the measurement
//     entirely. Tests whether the EKF survives extended GPS outages
//     via dead-reckoning + barometric/IMU fusion.
//
// UNLIKE the other 4 sub-interfaces
// ─────────────────────────────────
//
//   * Sensor / actuator / engine / FCS injectors target ONE concrete
//     model (ImuModel / ActuatorModel / IPropulsionSource /
//     SimSnapshot). Comms faults target the **Simulator state** at a
//     higher abstraction — the host simulator's flat-RAM model cannot
//     meaningfully simulate the embedded CAN/UART/RF hardware, so the
//     injectors model the **observable behaviour** at the Simulator
//     level (a "bus down" flag, a "telemetry blocked" flag, a "GPS
//     spoofed by N metres" delta vector, a "GPS jammed" flag).
//
//   * No single per-injector `apply()` signature fits all 5 dispatch
//     styles. We follow the engine + FCS precedent (distinct named
//     methods, default no-op virtuals) so each concrete injector
//     overrides only the method that matches its mechanism:
//
//       - `apply_window(t)`         → F.1 / F.3 / F.5 (window
//                                     membership predicate; returns
//                                     true when the channel is "down"
//                                     for this tick)
//       - `apply_corruption(t, rng)` → F.2 (probabilistic per-tick
//                                     dispatch; returns true when a
//                                     corruption event fires this
//                                     tick; advances a counter)
//       - `apply_position_offset(t, out_delta_ned)` → F.4 (vector
//                                     output; writes the spoofing
//                                     delta into the NED-frame
//                                     out-parameter when armed)
//
// HONEST SCOPE NOTE (Rule #36):
//   * The host simulator does NOT actually drop CAN frames or corrupt
//     UART bytes; it sets flags that the Simulator + downstream
//     subsystems read. The wider sweep (wiring these flags into the
//     actual CAN-routed sensor reads + actuator commands + WS relay
//     gating + navigation GPS-update path) is tracked in MOCK_DEBT.
//   * GPS spoofing/jamming operate at the navigation-backend level,
//     not the GPS-driver level — the embedded twin would intercept
//     the raw u-blox NMEA stream; the host simulator intercepts the
//     post-driver `GpsModel::corrupt` output.
//
// Rule compliance
// ───────────────
//
//   * Rule #6  — `design_only` header; never compiled into flight binary.
//   * Rule #12 — every override `isfinite()`-guards inputs.
//   * Rule #13 — overrides return void / bool; misconfiguration caught
//     at the Pydantic boundary (`_FaultCanBusDrop` / `_FaultUartCorruption`
//     / `_FaultTelemetryLoss` / `_FaultGpsSpoofing` / `_FaultGpsJamming`
//     validators) — defensive C++ clamps in the concrete injector
//     ctors are belt-and-suspenders, NOT silent fallback.
//   * Rule #20 — `apply_corruption` is deterministic given the
//     (t, rng) inputs; the manager owns the RNG + seeds it from the
//     cfg so two runs with the same cfg produce bit-identical
//     corruption sequences. No hidden state outside the RNG.
//   * Rule #28 — default no-op for every dispatch method (Liskov
//     non-pure interface).
//   * Rule #30 — every override MUST be a no-op when `!is_active(t)`
//     AND MUST NOT draw from the RNG when inactive (a stray draw
//     would silently advance the global RNG state and desynchronise
//     every later sample — same hazard as the engine combustion
//     instability injector).
//   * Rule #35 — concept names only (`can_bus_drop`, `gps_spoofing`);
//     no author-named identifiers.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/i_fault_injector.hpp"

#include <random>

namespace jihad::sim::fault_injection::comms_faults {

class ICommsFaultInjector : public IFaultInjector {
public:
    /// F.1 / F.3 / F.5 window-membership dispatch. Override in
    /// injectors whose mechanism is "the channel is down during the
    /// `[t_start_s, t_end_s]` window". Returns true when the channel
    /// is currently impaired for this tick, false otherwise.
    ///
    /// Used by:
    ///   * F.1 can_bus_drop      — bus is down
    ///   * F.3 telemetry_loss    — downlink is blocked
    ///   * F.5 gps_jamming       — GPS has no fix
    ///
    /// Default: no-op (false). Concrete window injectors override.
    ///
    /// MUST be a no-op when `!is_active(t_now_s)` (Rule #30).
    [[nodiscard]] virtual bool apply_window(Scalar t_now_s) noexcept {
        (void)t_now_s;
        return false;
    }

    /// F.2 probabilistic corruption dispatch. Override in injectors
    /// whose mechanism is "with probability p per tick, corrupt the
    /// next frame on this channel". Returns true if the corruption
    /// fires THIS tick (false on the majority of ticks).
    ///
    /// The RNG reference is caller-owned (Rule #20 determinism — the
    /// manager seeds it deterministically from `t_start_s` so two
    /// runs with the same operator-authored cfg produce bit-identical
    /// corruption sequences).
    ///
    /// Default: no-op (false). Concrete F.2 injector overrides.
    ///
    /// MUST be a no-op when `!is_active(t_now_s)` AND MUST NOT draw
    /// from the RNG when inactive (a stray draw would silently
    /// advance the global RNG state and desynchronise every later
    /// sample — Rule #30 + Rule #20).
    [[nodiscard]] virtual bool apply_corruption(Scalar t_now_s,
                                                 std::mt19937_64& rng) noexcept {
        (void)t_now_s;
        (void)rng;
        return false;
    }

    /// F.4 position-offset dispatch. Override in injectors whose
    /// mechanism is "add a body/world-frame offset to the navigation
    /// measurement". Writes the NED-frame delta into `out_delta_ned`
    /// when armed (north_m, east_m, down_m components) and returns
    /// true; leaves `out_delta_ned` untouched and returns false when
    /// inactive.
    ///
    /// Convention: positive `delta_alt_m` (altitude UP) maps to
    /// NEGATIVE `down_m` (NED down axis points DOWN).
    ///
    /// Default: no-op (returns false, does not touch
    /// `out_delta_ned`). Concrete F.4 injector overrides.
    ///
    /// MUST be a no-op when `!is_active(t_now_s)` (Rule #30).
    [[nodiscard]] virtual bool apply_position_offset(
        Scalar t_now_s, jihad::Vector3& out_delta_ned) noexcept {
        (void)t_now_s;
        (void)out_delta_ned;
        return false;
    }

    /// Communications fault category — sub-interface owns the override
    /// so concrete derived classes inherit the right tag without each
    /// overriding individually. Maps to `FaultCategory::Comms` = 'F'
    /// per the canonical taxonomy (`FAULT_TAXONOMY.yaml` +
    /// `i_fault_injector.hpp` enum).
    [[nodiscard]] FaultCategory category() const noexcept override {
        return FaultCategory::Comms;
    }
};

}  // namespace jihad::sim::fault_injection::comms_faults
