// SPDX-License-Identifier: Apache-2.0
// crashDetector.ts — R4.5.6 — Crash detection + flight-stat aggregator.
//
// Pure-TS module (no Vue, no Three.js) that watches the live WASM
// ``SnapshotJs`` stream and:
//   * Aggregates peak KPIs (apogee, max-Q, max-G, max speed/mach).
//   * Detects ground impact (low altitude + downward velocity away from
//     a pre-landed phase).
//   * Emits a one-shot ``CrashEvent`` on the impact frame that the
//     Cinema uses to trigger camera shake + summary panel.
//
// The detector is stateful so consumers can compose it into their
// render loop without re-deriving peaks each frame. A single instance
// is cheap (~ 120 bytes).
//
// Design rationale:
//   * Keep the logic pure TS so we can unit-test peak detection and
//     impact classification without a WASM stub.
//   * Do not reach into THREE.* — the crash UX integration (camera
//     shake, particle emission) stays in Page44Cinema.vue.
//   * Provide a ``cameraShakeOffset`` helper so the same 1 s decay
//     curve is used by any consumer who opts into the effect.
//
// @req SR-UX-067 (HUD + Cinema share one snapshot source)
// @req SR-PER-005 (WASM parity — detector reads the same fields the
//                   native Simulator populates)
import type { SnapshotJs } from "@/lib/wasm/types";
import { densityKgM3, speedOfSoundMs } from "./useSimHud";

// ---------------------------------------------------------------------------
// FlightPhase mirror (subset — only the values the detector needs).
// Matches `core_cpp/include/jihad/dynamics/flight_phase.hpp`.
// ---------------------------------------------------------------------------
export const PHASE_DROGUE = 10;
export const PHASE_IMPACT = 12;
export const PHASE_CRASHED = 13;
export const PHASE_RECOVERY = 14;

/** J-CINEMA.4.3 (F-EXPERT-10) — impact severity, replacing the old binary
 *  "every ground contact is a crash". */
export type CrashKind =
  | "nominal_landing"
  | "hard_landing"
  | "high_speed_impact"
  | "catastrophic";

/** Classify an impact by its downward velocity (m/s, +Z = down) + flight
 *  phase. Thresholds are advisory (NAR/TRA recovery bands) — see
 *  APPROXIMATION_REGISTRY::crash_classification. A ≥100 m/s impact is
 *  catastrophic regardless of phase; a Drogue/Recovery-phase
 *  touchdown is a nominal landing regardless of the (sub-catastrophic) speed. */
export function classifyCrash(
  impactVelDownMs: number,
  phase: number,
): CrashKind {
  if (impactVelDownMs >= 100) return "catastrophic";
  if (phase === PHASE_RECOVERY || phase === PHASE_DROGUE)
    return "nominal_landing";
  if (impactVelDownMs >= 30) return "high_speed_impact";
  if (impactVelDownMs >= 10) return "hard_landing";
  return "nominal_landing";
}

/** Phases after which further vertical descent is "normal" and must
 *  NOT be flagged as a crash (parachute descent, recovery, etc.). */
const LANDED_PHASES = new Set<number>([
  PHASE_IMPACT,
  PHASE_CRASHED,
  PHASE_RECOVERY,
]);

// ---------------------------------------------------------------------------
// Flight statistics aggregator
// ---------------------------------------------------------------------------

/** Peak-tracked flight KPIs. Everything is SI (m, m/s, Pa, s, g-units). */
export interface FlightStats {
  /** Maximum altitude above local ground (m). */
  apogeeM: number;
  /** Maximum |velocity| (m/s). */
  maxSpeedMs: number;
  /** Peak Mach number. */
  maxMach: number;
  /** Peak dynamic pressure (Pa). */
  maxDynamicPressurePa: number;
  /** Peak thrust-over-weight proxy for G-load (dimensionless). */
  maxGLoad: number;
  /** Wall-clock flight time (s) — latest snapshot ``t``. */
  flightTimeSec: number;
  /** Latest altitude (m) — exposed so the Summary panel can print
   *  something sensible even before impact. */
  lastAltitudeM: number;
  /** Latest speed magnitude (m/s). */
  lastSpeedMs: number;
  /** Latest downward velocity component (m/s, NED +Z = down). */
  lastVelDownMs: number;
  /** Latest flight-phase enum. */
  lastPhase: number;
}

/** Fresh stat buffer with all peaks at their floor values. */
export function initFlightStats(): FlightStats {
  return {
    apogeeM: 0,
    maxSpeedMs: 0,
    maxMach: 0,
    maxDynamicPressurePa: 0,
    maxGLoad: 0,
    flightTimeSec: 0,
    lastAltitudeM: 0,
    lastSpeedMs: 0,
    lastVelDownMs: 0,
    lastPhase: 0,
  };
}

/** Fold a snapshot into the aggregator (mutates ``stats`` in place).
 *  Safe on ``null`` — returns the stats untouched. */
export function updateFlightStats(
  stats: FlightStats,
  s: SnapshotJs | null,
): FlightStats {
  if (!s) return stats;
  const v = s.velNed;
  const speed = Math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]);
  const sos = speedOfSoundMs(s.altitude);
  const mach = sos > 0 ? speed / sos : 0;
  const q = 0.5 * densityKgM3(s.altitude) * speed * speed;
  const gLoad = s.mass > 0 ? s.thrust / (s.mass * 9.80665) : 0;

  if (s.altitude > stats.apogeeM) stats.apogeeM = s.altitude;
  if (speed > stats.maxSpeedMs) stats.maxSpeedMs = speed;
  if (mach > stats.maxMach) stats.maxMach = mach;
  if (q > stats.maxDynamicPressurePa) stats.maxDynamicPressurePa = q;
  if (gLoad > stats.maxGLoad) stats.maxGLoad = gLoad;

  stats.flightTimeSec = s.t;
  stats.lastAltitudeM = s.altitude;
  stats.lastSpeedMs = speed;
  stats.lastVelDownMs = v[2];
  stats.lastPhase = s.flightPhase;
  return stats;
}

// ---------------------------------------------------------------------------
// Crash detection
// ---------------------------------------------------------------------------

/** Thresholds for the impact detector. Tuned for the default
 *  `default_sim_factory.hpp` rocket; exposed so tests and future
 *  vehicle classes can override them. */
export interface CrashDetectorConfig {
  /** Altitude below which we consider the rocket "on the deck" (m). */
  altitudeFloorM: number;
  /** Minimum downward velocity that distinguishes an impact from a
   *  soft parachute / rover landing (m/s, +Z = down). */
  minImpactVelDownMs: number;
  /** Minimum |velocity| before we look at altitude — filters the
   *  launch-pad idle frames where ``alt=0`` and the rocket is still
   *  sitting still. */
  minImpactSpeedMs: number;
}

export const DEFAULT_CRASH_CONFIG: CrashDetectorConfig = {
  altitudeFloorM: 1.0,
  minImpactVelDownMs: 5.0,
  minImpactSpeedMs: 5.0,
};

/** One-shot event emitted when the rocket transitions from "in flight"
 *  to "on the ground with speed" for the first time. */
export interface CrashEvent {
  /** Time at impact (s, matches SnapshotJs.t). */
  timeSec: number;
  /** |velocity| at impact (m/s). */
  impactSpeedMs: number;
  /** Downward velocity at impact (m/s, +Z = down). */
  impactVelDownMs: number;
  /** Phase enum at the impact frame. */
  phase: number;
  /** J-CINEMA.4.3 — severity classification of this impact. */
  kind: CrashKind;
}

/** Stateful detector — one instance per Cinema. Tracks whether an
 *  impact has already fired so the Cinema doesn't shake every frame. */
export class CrashDetector {
  private armed = false;
  private firedAt: CrashEvent | null = null;

  constructor(
    public readonly config: CrashDetectorConfig = DEFAULT_CRASH_CONFIG,
  ) {}

  /** Feed one snapshot. Returns a ``CrashEvent`` exactly once per
   *  mission run; subsequent calls return ``null`` even if the rocket
   *  is still below the altitude floor. */
  update(s: SnapshotJs | null): CrashEvent | null {
    if (!s || this.firedAt) return null;

    // Arm once the rocket has left the launch pad — prevents the
    // "sitting still at altitude=0" frames from tripping the detector.
    if (!this.armed) {
      if (s.altitude > this.config.altitudeFloorM * 3) this.armed = true;
      return null;
    }

    const v = s.velNed;
    const speed = Math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]);
    const downVel = v[2];
    const landed = LANDED_PHASES.has(s.flightPhase);

    // Impact criteria:
    //   * below altitude floor
    //   * moving downward at ≥ minImpactVelDownMs (rules out a soft
    //     recovery / parachute descent)
    //   * |vel| ≥ minImpactSpeedMs (rules out the pre-launch quiet)
    //   * NOT already in a landed phase (Impact/Crashed/Recovery)
    if (
      s.altitude <= this.config.altitudeFloorM &&
      downVel >= this.config.minImpactVelDownMs &&
      speed >= this.config.minImpactSpeedMs &&
      !landed
    ) {
      this.firedAt = {
        timeSec:         s.t,
        impactSpeedMs:   speed,
        impactVelDownMs: downVel,
        phase:           s.flightPhase,
        kind:            classifyCrash(downVel, s.flightPhase),
      };
      return this.firedAt;
      }
    return null;
  }

  /** Whether a crash has already been detected in this run. */
  get crashed(): boolean {
    return this.firedAt !== null;
  }

  /** The stored crash event, or ``null`` if none yet. */
  get event(): CrashEvent | null {
    return this.firedAt;
  }

  /** Reset to an unarmed, un-fired state. Called when the Cinema
   *  switches data source (Live → Replay, or Run re-triggered). */
  reset(): void {
    this.armed = false;
    this.firedAt = null;
  }
}

// ---------------------------------------------------------------------------
// Camera shake
// ---------------------------------------------------------------------------

/** Shake offset to add to the camera's *computed* position this frame.
 *  Amplitude decays exponentially over ``durationSec`` so the effect
 *  reads as a brief "thud" rather than a persistent wobble. */
export interface ShakeOffset {
  x: number;
  y: number;
  z: number;
}

/** Compute a bounded shake offset at time ``tSinceImpactSec`` past the
 *  ``CrashEvent``. Returns zeros once the shake has fully decayed. */
export function cameraShakeOffset(
  tSinceImpactSec: number,
  intensity: number = 0.15,
  durationSec: number = 1.2,
): ShakeOffset {
  if (tSinceImpactSec < 0 || tSinceImpactSec >= durationSec) {
    return { x: 0, y: 0, z: 0 };
  }
  // Exponential decay envelope — gentler than a linear ramp.
  const envelope = intensity * Math.exp(-3.5 * (tSinceImpactSec / durationSec));
  // High-frequency jitter — three phase-shifted sinusoids so the
  // effect doesn't repeat visibly within the 1 s window.
  const f1 = Math.sin(tSinceImpactSec * 48.0);
  const f2 = Math.sin(tSinceImpactSec * 61.0 + 1.3);
  const f3 = Math.sin(tSinceImpactSec * 77.0 + 2.4);
  return {
    x: envelope * f1,
    y: envelope * f2 * 0.7,  // Less vertical shake — feels more grounded.
    z: envelope * f3,
  };
}
