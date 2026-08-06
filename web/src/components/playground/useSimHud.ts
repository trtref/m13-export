// SPDX-License-Identifier: Apache-2.0
// useSimHud.ts — Pure-logic projection of SnapshotJs into source-backed HUD KPIs.
//
// Extracted out of SimHud.vue so the maths (Mach number, dynamic pressure,
// fuel fraction, phase label, value formatting) can be unit-tested without
// mounting Vue components. The .vue file becomes a thin presentational
// shell over this module.
//
// All functions here are pure (no Vue reactivity, no side effects). They
// take a `SnapshotJs | null` and return primitives — straight to the test
// harness, straight to the template.
//
// @req SR-UX-067 HUD ≥ 8 KPIs synchronised with the 3D scene
import type { SnapshotJs } from "@/lib/wasm/types";
import { EARTH_ISA_1976 } from "@/lib/atmosphere";
import {
  FlightPhase,
  flightPhaseCategory,
  flightPhaseLabel,
} from "@/types/enums/flight_phase.generated";

export const G0 = 9.80665;

/** Default-rocket constants — must mirror `default_sim_factory.hpp`. */
export const DEFAULT_DRY_MASS_KG = 80;
export const DEFAULT_PROPELLANT_KG = 50;

/** Cheap density estimator for the 7-point US Standard 1976 table the
 *  WASM simulator carries. Used for the dynamic-pressure KPI; absolute
 *  accuracy is not critical — operators read trends.
 *
 *  J-CINEMA.3.2 (F-EXPERT-12) — the math lives in the pluggable
 *  `EarthIsa1976` model (web/src/lib/atmosphere); this thin wrapper delegates
 *  to it. F9 (2026-07-13): the model now interpolates the exact 7-point
 *  US-Std-1976 grid (was approximate piecewise math). The wrapper stays
 *  single-argument on purpose so it is safe to
 *  pass to `Array.map`; a future planetary mission supplies its own
 *  `AtmosphereModel` instance directly (Rule #24 YAGNI). */
export function densityKgM3(altitudeM: number): number {
  return EARTH_ISA_1976.density(altitudeM);
}

export function speedOfSoundMs(altitudeM: number): number {
  return EARTH_ISA_1976.soundSpeed(altitudeM);
}

export function speedMagnitudeMs(s: SnapshotJs | null): number {
  if (!s) return 0;
  const v = s.velNed;
  return Math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]);
}

export function machNumber(s: SnapshotJs | null): number {
  if (!s) return 0;
  // J-R7.35.7 — prefer the Mach number the C++ simulator computed (|V_air| /
  // a(altitude) with the full ISA model + per-vehicle aero, accounts for wind)
  // over the client groundspeed estimate. Fall back to the 7-point-table
  // estimate only for older snapshots / replay telemetry samples that don't
  // carry it (Rule #20 backward compat — same pattern as dynamicPressurePa).
  if (typeof s.machNumber === "number" && s.machNumber > 0) {
    return s.machNumber;
  }
  return speedMagnitudeMs(s) / speedOfSoundMs(s.altitude);
}

export function dynamicPressurePa(s: SnapshotJs | null): number {
  if (!s) return 0;
  // J-CINEMA.2.3 (F-EXPERT-8) — prefer the airspeed-based dynamic pressure
  // the C++ aero model computed (0.5·ρ·|V_air|², accounts for wind). Fall
  // back to the groundspeed estimate only for older snapshots / telemetry
  // samples that don't carry it (Rule #20 backward compat).
  if (typeof s.dynamicPressurePa === "number" && s.dynamicPressurePa > 0) {
    return s.dynamicPressurePa;
  }
  const speed = speedMagnitudeMs(s);
  return 0.5 * densityKgM3(s.altitude) * speed * speed;
}

/** True g-load = |specific force| / g0 (J-CINEMA.2.1, F-EXPERT-2).
 *
 *  The body-frame specific force (a_inertial − g_inertial) is what an
 *  accelerometer reads — it EXCLUDES gravity, so a free-fall coast reads ~0 g
 *  and an aero pull-up reads the real load factor. The WASM snapshot carries
 *  it as forces_body/mass (the SAME quantity the simulator's certified
 *  peak_g_load envelope tracks — Rule #23). Older snapshots / telemetry
 *  samples without the field fall back to the legacy `thrust/(mass·g0)` T/W
 *  proxy (which is wrong during coast + aero maneuvers, but matches the
 *  pre-J-CINEMA HUD — Rule #20 backward compat). */
export function gLoad(s: SnapshotJs | null): number {
  if (!s) return 0;
  const a = s.specificForceBodyMS2;
  if (
    Array.isArray(a) &&
    a.length === 3 &&
    (a[0] !== 0 || a[1] !== 0 || a[2] !== 0)
  ) {
    return Math.hypot(a[0], a[1], a[2]) / G0;
  }
  if (s.mass <= 0) return 0;
  return s.thrust / (s.mass * G0);
}

/** Burn-fraction estimator. With `default_sim_factory.hpp` constants
 *  (dry = 80 kg, propellant = 50 kg), this maps 130 → 1.0 and 80 → 0.0. */
export function fuelFraction(
  s: SnapshotJs | null,
  totalPropellantKg: number = DEFAULT_PROPELLANT_KG,
  dryMassKg: number = DEFAULT_DRY_MASS_KG,
): number {
  if (!s) return 0;
  const burned = Math.max(0, dryMassKg + totalPropellantKg - s.mass);
  return Math.max(0, Math.min(1, 1 - burned / totalPropellantKg));
}

/** J-CINEMA.2.2 (F-EXPERT-6) — minimal shape needed to derive the fuel% from
 *  the user's vehicle instead of the 80 kg / 50 kg default factory. Satisfied
 *  by the WASM `DesignSpec` (mass_propellant_kg + mass_dry_kg). */
export interface FuelSpec {
  mass_propellant_kg: number;
  mass_dry_kg: number;
  payload_mass_kg?: number;
}

/** Spec-aware fuel fraction. Derives total propellant + total dry (warhead
 *  included in mass_dry_kg) from the operator's vehicle so a Falcon 9
 *  (25,000 kg prop) shows a smooth burn-down instead of the default-factory
 *  100%→40% jump. Falls back to the default constants when no usable spec
 *  is supplied. */
export function fuelFractionForSpec(
  s: SnapshotJs | null,
  spec?: FuelSpec | null,
): number {
  if (!spec || !(spec.mass_propellant_kg > 0)) {
    return fuelFraction(s);
  }
  const dryMassKg = spec.mass_dry_kg;
  return fuelFraction(s, spec.mass_propellant_kg, dryMassKg);
}

// J-R7.RULE52.1 — D2 closure. Pre-fix `flightPhaseLabel` here was a
// hand-listed 15-name array (`Init`, `Loaded`, `Ignite`, `Liftoff`,
// `Boost`, `Descent`, `Stage`, `Drogue`, `Crashed`, `Recovery`) that
// did NOT exist in the canonical C++ `FlightPhase` enum (the real
// 17 are SafeOnPad..SafeMode). Re-exported from the generated mirror
// so the HUD label matches the wire reality + a new C++ value
// triggers the codegen freshness gate (Rule #52).
export { flightPhaseLabel };

/** Compact numeric formatter that mirrors what the HUD shows.
 *  Returns ``"—"`` for non-finite inputs so the HUD never displays NaN. */
export function fmtCompact(
  v: number,
  digits: number = 1,
  suffix: string = "",
): string {
  if (!Number.isFinite(v)) return "—";
  const abs = Math.abs(v);
  if (abs >= 1e6) return `${(v / 1e6).toFixed(digits)}M${suffix}`;
  if (abs >= 1e3) return `${(v / 1e3).toFixed(digits)}k${suffix}`;
  return `${v.toFixed(digits)}${suffix}`;
}

/** Mode-badge palette helper. */
export interface HudBadge {
  text: "LIVE" | "REPLAY" | "IDLE";
  color: string;
  pulse: boolean;
}

export function modeBadge(mode: "live" | "replay" | "idle"): HudBadge {
  switch (mode) {
    case "live":
      return { text: "LIVE", color: "bg-red-500", pulse: true };
    case "replay":
      return { text: "REPLAY", color: "bg-slate-500", pulse: false };
    case "idle":
      return { text: "IDLE", color: "bg-slate-700", pulse: false };
  }
}

/** Adapter: legacy ``TelemetrySample`` (from `lib/mock-telemetry.ts` /
 *  server `/api/runs` payloads) → ``SnapshotJs`` so the SimHud composable
 *  works in both Live (R4.1 WASM) and Replay modes without forking.
 *
 *  Field correspondence (all SI):
 *
 *    TelemetrySample          SnapshotJs
 *    ────────────────────     ──────────────────────────
 *    t                        t
 *    alt                      altitude
 *    speed (scalar)           |velNed| (we synthesise vz, leave horizontal=0)
 *    g (g-load)               (used to back out a thrust/mass ratio for HUD)
 *    thrust                   thrust
 *    phase ('boost'|...)      flightPhase (mapped to enum int)
 *    pitch/roll/yaw (deg)     quat (we leave identity; Cinema 3D already
 *                              drives rocket attitude from Euler angles)
 *
 *  The adapter is lossy on rotation — Cinema renders the rocket pose from
 *  the original `TelemetrySample` Euler angles directly, while SimHud
 *  reads only scalar KPIs from this projection. There's no Cinema-side
 *  consumer that needs ``quat`` / ``omegaBody`` from the adapter.
 */
export interface TelemetryLikeSample {
  t: number;
  alt: number;
  speed: number;
  vz?: number;
  g?: number;
  q?: number;
  mach?: number;
  density?: number;
  temperature?: number;
  speed_of_sound?: number;
  thrust?: number;
  mass_flow?: number;
  // J-R7.RULE52.1 — accepts every UI category from `TelemetrySample.phase`
  // (the canonical 6-bucket categorisation of the C++ FlightPhase enum).
  // `| string` kept open for backward compatibility with any caller still
  // passing the legacy 4-bucket union; `phaseStringToInt` defaults to
  // SafeOnPad for any unknown.
  phase?:
    | "preflight"
    | "boost"
    | "coast"
    | "apogee"
    | "terminal"
    | "safe"
    | string;
  // Optional pose fields, ignored by the adapter:
  pitch?: number;
  roll?: number;
  yaw?: number;
  lat?: number;
  lon?: number;
  north_m?: number;
  east_m?: number;
  /** Optional explicit mass (kg) — when absent we synthesise from default factory + g-load. */
  mass?: number;
  alpha?: number;
  beta?: number;
  CA?: number;
  CN?: number;
  CM?: number;
  drag_force_n?: number;
  forces_body?: [number, number, number];
  moments_body?: [number, number, number];
  omega_body?: [number, number, number];
  vel_ned?: [number, number, number];
  /** Optional saturation flag from the simulator. */
  anySaturated?: boolean;
  /**
   * J-CINEMA.FIN-THRUST-PARITY — real per-fin deflection vector (rad) from the
   * run telemetry. When present the 3D fin visualizer deflects to the run's
   * actual control commands instead of a hardcoded zero vector. Absent ⇒
   * `[0,0,0,0]` fallback (mock preview / datasets without fin telemetry).
   */
  finDeflections?: number[];
}

interface HudTelemetryExtras {
  betaRad?: number;
  caCoeff?: number;
  cnCoeff?: number;
  cmCoeff?: number;
  densityKgM3?: number;
  temperatureK?: number;
  speedOfSoundMS?: number;
  massFlowKgS?: number;
  forceBodyMagN?: number;
  momentBodyMagNm?: number;
  groundRangeM?: number;
  slantRangeM?: number;
  northM?: number;
  eastM?: number;
}

type HudSnapshot = SnapshotJs & HudTelemetryExtras;

function finiteNumberOrNaN(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value)
    ? value
    : Number.NaN;
}

function finiteNumberOrUndefined(value: unknown): number | undefined {
  return typeof value === "number" && Number.isFinite(value)
    ? value
    : undefined;
}

function vec3OrUndefined(value: unknown): [number, number, number] | undefined {
  if (!Array.isArray(value) || value.length !== 3) return undefined;
  const x = finiteNumberOrUndefined(value[0]);
  const y = finiteNumberOrUndefined(value[1]);
  const z = finiteNumberOrUndefined(value[2]);
  return x !== undefined && y !== undefined && z !== undefined
    ? [x, y, z]
    : undefined;
}

function vecMagnitudeOrNaN(value: unknown): number {
  const v = vec3OrUndefined(value);
  return v ? Math.hypot(v[0], v[1], v[2]) : Number.NaN;
}

/**
 * UI-category → representative integer enum (canonical `FlightPhase`).
 *
 * J-R7.RULE52.1 — D2 closure. Pre-fix this function returned wrong
 * codes (`'boost' → 5` when 5 is `Burnout`, `'coast' → 6` when 6 is
 * `CoastAscent` which is technically correct but inconsistent with
 * the rest of the mapping). The new mapping picks ONE canonical
 * representative per category from the generated `FlightPhase` enum:
 *
 *   preflight → SafeOnPad (0)         — never on the wire from a live run
 *   boost     → PoweredAscent (4)     — the dominant powered phase
 *   coast     → CoastAscent (6)       — the dominant coast phase
 *   apogee    → Apogee (9)
 *   terminal  → Terminal (11)
 *   safe      → SafeMode (255)
 *
 * The TS `TelemetrySample.phase` is the 6-bucket UI category — this
 * inverse adapter lifts it back to an int for the WASM-style
 * `SnapshotJs.flightPhase` consumers (Cinema 3D, HUD tests).
 */
// J-R7.RULE52.1 / F15 — exported so Cinema's top-left phase pill can
// derive the SAME canonical 16-bucket `flightPhaseLabel(...)` string
// that SimHud renders. Pre-fix the pill read `currentSample?.phase`
// (6-bucket UI category — "coast"/"boost"/"apogee"/"terminal") while
// the HUD next to it rendered "CoastAscent"/"PoweredAscent" etc. Same
// data point, different label granularity — F-EXPERT-4 closure.
export function phaseStringToInt(phase: string | undefined): number {
  switch (phase) {
    case "preflight":
      return FlightPhase.SafeOnPad;
    case "boost":
      return FlightPhase.PoweredAscent;
    case "coast":
      return FlightPhase.CoastAscent;
    case "apogee":
      return FlightPhase.Apogee;
    case "terminal":
      return FlightPhase.Terminal;
    case "safe":
      return FlightPhase.SafeMode;
    default:
      return FlightPhase.SafeOnPad;
  }
}

export function telemetrySampleToSnapshot(s: TelemetryLikeSample): SnapshotJs {
  // Convention conversion: TelemetrySample uses up-positive vz (matches
  // the altitude-chart UX), but ``SnapshotJs.velNed`` is NED (+Z = down).
  // Flip sign on explicit input; fall back to "all speed climbs" when
  // vz is missing so the default stays a climbing rocket.
  const explicitVelNed = vec3OrUndefined(s.vel_ned);
  const northM = finiteNumberOrUndefined(s.north_m);
  const eastM = finiteNumberOrUndefined(s.east_m);
  const hasHorizontalPosition = northM !== undefined && eastM !== undefined;
  const vz = s.vz !== undefined ? -s.vz : -s.speed;
  const horizontal = Math.max(0, s.speed * s.speed - vz * vz);
  const horizSpeed = Math.sqrt(horizontal);

  // Mass back-out from g-load: g_load ≈ thrust / (mass · g0). We only
  // need this when the dataset doesn't carry an explicit mass.
  let mass = s.mass ?? NaN;
  if (!Number.isFinite(mass)) {
    if ((s.g ?? 0) > 0 && (s.thrust ?? 0) > 0) {
      mass = (s.thrust ?? 0) / Math.max((s.g ?? 0) * G0, 1e-6);
    } else {
      mass = DEFAULT_DRY_MASS_KG + DEFAULT_PROPELLANT_KG; // full-tank default
    }
  }

  // J-CINEMA.2.1/2.3 — carry the server-run's real g-load + dynamic pressure
  // through to the HUD so Replay shows the canonical values, not TS proxies.
  // The g-load is axial-approximated into the body-X specific force (its
  // dominant component); q comes straight from the telemetry sample. When the
  // sample omits g, specificForceBodyMS2 stays [0,0,0] so `gLoad` falls back
  // to the legacy T/W proxy.
  const explicitForcesBody = vec3OrUndefined(s.forces_body);
  const specificForceBodyMS2: number[] =
    explicitForcesBody && mass > 0
      ? explicitForcesBody.map((componentN) => componentN / mass)
      : (s.g ?? 0) !== 0
        ? [(s.g ?? 0) * G0, 0, 0]
        : [0, 0, 0];
  const dynamicPressurePa = s.q ?? 0;

  const snapshot: HudSnapshot = {
    t: s.t,
    posNed: [northM ?? 0, eastM ?? 0, -s.alt],
    velNed: explicitVelNed ?? [horizSpeed, 0, vz],
    quat: [1, 0, 0, 0],
    omegaBody: vec3OrUndefined(s.omega_body) ?? [0, 0, 0],
    mass,
    thrust: s.thrust ?? 0,
    altitude: s.alt,
    specificForceBodyMS2,
    dynamicPressurePa,
    // J-R7.35.7 — prefer backend Mach when replay telemetry carries it; leave
    // 0 for legacy/mock samples so machNumber() falls back to the client
    // speed/altitude estimate.
    machNumber: finiteNumberOrUndefined(s.mach) ?? 0,
    flightPhase: phaseStringToInt(s.phase),
    // J-CINEMA.FIN-THRUST-PARITY — carry the run's real fin deflections when
    // the sample supplies them (Replay mode); fall back to the neutral vector
    // for datasets without fin telemetry (mock preview). Pre-fix this was an
    // unconditional [0,0,0,0], so even a real closed-loop control run rendered
    // motionless fins.
    finDeflections: s.finDeflections ?? [0, 0, 0, 0],
    anySaturated: Boolean(s.anySaturated),
    motorAnomaly: false,
    // J-MOC Phase 2 — replay telemetry now carries the same C++ aero
    // diagnostics as the REST history. Missing legacy/mock fields remain NaN
    // so the HUD shows the `—` sentinel instead of fabricated zeros.
    alpha: finiteNumberOrNaN(s.alpha),
    dragForceN: finiteNumberOrNaN(s.drag_force_n),
  };
  snapshot.betaRad = finiteNumberOrNaN(s.beta);
  snapshot.caCoeff = finiteNumberOrNaN(s.CA);
  snapshot.cnCoeff = finiteNumberOrNaN(s.CN);
  snapshot.cmCoeff = finiteNumberOrNaN(s.CM);
  snapshot.densityKgM3 = finiteNumberOrUndefined(s.density);
  snapshot.temperatureK = finiteNumberOrUndefined(s.temperature);
  snapshot.speedOfSoundMS = finiteNumberOrUndefined(s.speed_of_sound);
  snapshot.massFlowKgS = finiteNumberOrUndefined(s.mass_flow);
  snapshot.forceBodyMagN = vecMagnitudeOrNaN(s.forces_body);
  snapshot.momentBodyMagNm = vecMagnitudeOrNaN(s.moments_body);
  snapshot.groundRangeM = hasHorizontalPosition
    ? Math.hypot(northM, eastM)
    : Number.NaN;
  snapshot.slantRangeM = hasHorizontalPosition
    ? Math.hypot(northM, eastM, s.alt)
    : Number.NaN;
  snapshot.northM = hasHorizontalPosition ? northM : Number.NaN;
  snapshot.eastM = hasHorizontalPosition ? eastM : Number.NaN;
  return snapshot;
}

// ---------------------------------------------------------------------------
// J-MOC Phase 2 — physics scalars for the operator HUD tiles. Closes pattern
// P3 from [[seven-systemic-gap-patterns]]: ω-mag + lat-accel-peak derive from
// already-bound SnapshotJs fields; AoA + drag_force read the dedicated
// `alpha` / `dragForceN` fields the WASM binding now ships (the deferred half
// closed in J-MOC.PHASE2.BROWSER once the Emscripten rebuild landed).
// ---------------------------------------------------------------------------

/** Magnitude of body-frame angular rate, in rad/s. Reads omegaBody directly
 *  from SnapshotJs (Hz binding shipped pre-J-MOC). Defensive against
 *  non-array shape or non-finite entries. */
export function omegaBodyMagRadS(s: SnapshotJs | null): number {
  if (!s) return 0;
  const w = s.omegaBody;
  if (!Array.isArray(w) || w.length !== 3) return 0;
  const wx = Number.isFinite(w[0]) ? w[0] : 0;
  const wy = Number.isFinite(w[1]) ? w[1] : 0;
  const wz = Number.isFinite(w[2]) ? w[2] : 0;
  return Math.hypot(wx, wy, wz);
}

/** Peak lateral specific force magnitude in g0 — the body-frame
 *  components ORTHOGONAL to the rocket's nose axis (+X in this codebase).
 *  Reads SnapshotJs.specificForceBodyMS2[0..2] and returns √(ay² + az²) / g0.
 *
 *  Operationally meaningful: structural safety + seeker pointing budgets
 *  both bound on lateral g. The "peak" label on the HUD tile is the
 *  CURRENT-instant lateral g; the time-series peak tracking is the
 *  J-MOC.PHASE2.LIVE half (deferred — needs a `usePeakTracker` ref). */
export function lateralAccelG(s: SnapshotJs | null): number {
  if (!s) return 0;
  const a = s.specificForceBodyMS2;
  if (!Array.isArray(a) || a.length !== 3) return 0;
  const ay = Number.isFinite(a[1]) ? a[1] : 0;
  const az = Number.isFinite(a[2]) ? a[2] : 0;
  return Math.hypot(ay, az) / G0;
}

/** Wind-axis drag force in newtons. Reads `SnapshotJs.dragForceN` — the genuine
 *  drag the C++ aero model computed this tick (D = -forces·v̂, forwarded
 *  verbatim from `AeroState::drag_force_n`; Rule #36, not a client recompute).
 *  Closed J-MOC Phase 2 (was the deferred half — WASM binding now ships the
 *  field). A stale module without the field reads `undefined` → NaN → the HUD
 *  renders the `—` sentinel, so a downgrade never shows a fabricated zero. */
export function dragForceN(s: SnapshotJs | null): number {
  if (!s) return Number.NaN;
  const d = (s as SnapshotJs).dragForceN;
  return typeof d === "number" && Number.isFinite(d) ? d : Number.NaN;
}

/** Angle of attack in degrees — converted from the C++ `SnapshotJs.alpha`
 *  (radians; physics truth exposed raw and transformed for display per the
 *  codebase convention). Closed J-MOC Phase 2. Stale module → undefined → NaN
 *  → `—` sentinel (graceful degrade, no fabricated zero). */
export function angleOfAttackDeg(s: SnapshotJs | null): number {
  if (!s) return Number.NaN;
  const a = (s as SnapshotJs).alpha;
  return typeof a === "number" && Number.isFinite(a)
    ? a * (180 / Math.PI)
    : Number.NaN;
}

function hudExtraNumber(
  s: SnapshotJs | null,
  key: keyof HudTelemetryExtras,
): number {
  if (!s) return Number.NaN;
  return finiteNumberOrNaN((s as HudSnapshot)[key]);
}

export function betaSideslipDeg(s: SnapshotJs | null): number {
  const betaRad = hudExtraNumber(s, "betaRad");
  return Number.isFinite(betaRad) ? betaRad * (180 / Math.PI) : Number.NaN;
}

/**
 * GAP-31 (frame-honesty) — are the aerodynamic angle / coefficient tiles
 * (α, β, CA, CN, CM) meaningful FLIGHT quantities for this snapshot?
 *
 * Root cause: the C++ aero model derives α/β from the WIND-RELATIVE velocity
 * (`v_air = v − wind`), so a vehicle still clamped on the launcher at zero
 * GROUND speed reports a large angle of attack (e.g. α = −135°) and non-zero
 * CN/CM the instant a ≥ 5 m/s crosswind defeats the low-airspeed guard. Those
 * are legitimate for the FORCE integration (a vertical body in a crosswind
 * does see side-load) but presenting them next to a `speed 0` ground-speed
 * KPI mixes frames — the operator reads a flight angle of attack that does not
 * exist yet.
 *
 * The angles only become a meaningful flight AoA once the vehicle has lifted
 * off the pad. `FlightPhase` SafeOnPad / Preflight / Armed (the `preflight`
 * UI category) are the pre-liftoff phases; in those the HUD renders the shared
 * `—` sentinel for the aero tiles instead of the wind-induced angle (Rule #36
 * output provenance — never present a pad-hold aero angle as flight state).
 *
 * The raw projection values (`angleOfAttackDeg` etc.) stay UNCHANGED so the
 * force-path diagnostics + history charts keep the physics truth; only the
 * live-HUD DISPLAY gates on this flag (Rule #20 — same value, honest label).
 */
export function areAeroAnglesMeaningful(s: SnapshotJs | null): boolean {
  if (!s) return false;
  return flightPhaseCategory(s.flightPhase) !== "preflight";
}

function distanceMetric(
  s: SnapshotJs | null,
  key: keyof Pick<
    HudTelemetryExtras,
    "groundRangeM" | "slantRangeM" | "northM" | "eastM"
  >,
  fallback: (posNed: [number, number, number]) => number,
): number {
  if (!s) return Number.NaN;
  const explicit = (s as HudSnapshot)[key];
  if (typeof explicit === "number") {
    return Number.isFinite(explicit) ? explicit : Number.NaN;
  }
  const posNed = vec3OrUndefined(s.posNed);
  return posNed ? fallback(posNed) : Number.NaN;
}

/** Horizontal ground range from the launch origin, √(north² + east²), in m. */
export function groundRangeM(s: SnapshotJs | null): number {
  return distanceMetric(s, "groundRangeM", ([north, east]) =>
    Math.hypot(north, east),
  );
}

/** True 3-D distance from launch origin, √(north² + east² + down²), in m. */
export function slantRangeM(s: SnapshotJs | null): number {
  return distanceMetric(s, "slantRangeM", ([north, east, down]) =>
    Math.hypot(north, east, down),
  );
}

export function northOffsetM(s: SnapshotJs | null): number {
  return distanceMetric(s, "northM", ([north]) => north);
}

export function eastOffsetM(s: SnapshotJs | null): number {
  return distanceMetric(s, "eastM", ([, east]) => east);
}

/** Aggregate projection — used by templates that just want the whole
 *  rendered KPI set without re-deriving each value individually. */
export interface HudKpis {
  t: number;
  altitudeM: number;
  speedMs: number;
  mach: number;
  gLoad: number;
  dynamicPressurePa: number;
  massKg: number;
  fuelFraction: number;
  phaseLabel: string;
  saturated: boolean;
  // J-MOC Phase 2 STATIC half — 3 new tiles ship today.
  omegaBodyMagRadS: number;
  lateralAccelG: number;
  // J-MOC Phase 2 — AoA (deg) + wind-axis drag (N) from the C++ aero model;
  // NaN only when a stale module omits the field (→ `—` sentinel).
  angleOfAttackDeg: number;
  dragForceN: number;
  thrustN: number;
  massFlowKgS: number;
  betaSideslipDeg: number;
  caCoeff: number;
  cnCoeff: number;
  cmCoeff: number;
  /** GAP-31 — false in the pre-liftoff phases (on the pad); the SimHud aero
   *  tiles (α/β/CA/CN/CM) render the `—` sentinel then so a wind-induced
   *  pad-hold angle is never shown as a flight angle of attack. */
  aeroAnglesMeaningful: boolean;
  densityKgM3: number;
  temperatureK: number;
  speedOfSoundMS: number;
  forceBodyMagN: number;
  momentBodyMagNm: number;
  groundRangeM: number;
  slantRangeM: number;
  northM: number;
  eastM: number;
}

export function projectHud(
  s: SnapshotJs | null,
  fuelSpec?: FuelSpec | null,
): HudKpis {
  return {
    t: s?.t ?? 0,
    altitudeM: s?.altitude ?? 0,
    speedMs: speedMagnitudeMs(s),
    mach: machNumber(s),
    gLoad: gLoad(s),
    dynamicPressurePa: dynamicPressurePa(s),
    massKg: s?.mass ?? 0,
    // J-CINEMA.2.2 — fuel% tracks the user's vehicle when a spec is supplied.
    fuelFraction: fuelFractionForSpec(s, fuelSpec),
    phaseLabel: flightPhaseLabel(s?.flightPhase),
    saturated: Boolean(s?.anySaturated),
    // J-MOC Phase 2 STATIC half — derived from already-bound SnapshotJs fields.
    omegaBodyMagRadS: omegaBodyMagRadS(s),
    lateralAccelG: lateralAccelG(s),
    // J-MOC Phase 2 — genuine AoA + wind-axis drag from the C++ aero model.
    angleOfAttackDeg: angleOfAttackDeg(s),
    dragForceN: dragForceN(s),
    thrustN: s?.thrust ?? 0,
    massFlowKgS: hudExtraNumber(s, "massFlowKgS"),
    betaSideslipDeg: betaSideslipDeg(s),
    caCoeff: hudExtraNumber(s, "caCoeff"),
    cnCoeff: hudExtraNumber(s, "cnCoeff"),
    cmCoeff: hudExtraNumber(s, "cmCoeff"),
    // GAP-31 — pad-hold aero angles are wind-relative, not flight AoA.
    aeroAnglesMeaningful: areAeroAnglesMeaningful(s),
    densityKgM3: hudExtraNumber(s, "densityKgM3"),
    temperatureK: hudExtraNumber(s, "temperatureK"),
    speedOfSoundMS: hudExtraNumber(s, "speedOfSoundMS"),
    forceBodyMagN: hudExtraNumber(s, "forceBodyMagN"),
    momentBodyMagNm: hudExtraNumber(s, "momentBodyMagNm"),
    groundRangeM: groundRangeM(s),
    slantRangeM: slantRangeM(s),
    northM: northOffsetM(s),
    eastM: eastOffsetM(s),
  };
}
