/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
/**
 * Simulation-scenario draft built across Stage 2's design wizard.
 */

// MissionType / TargetType are derived from shared/schemas/enums/mission.yaml.
// Regenerate via: python3 tools/enum_codegen.py. See SR-DSN-ENUMS-001..003.
import type {
  MissionType as _MissionType,
  TargetType as _TargetType,
  IntegrationFrame as _IntegrationFrame,
} from "./enums/mission.generated";
import type { AtmosphereProfileId } from "@/lib/atmosphere/defaults";
// J-MIS-LAUNCHER-BASELINE-DEFAULT (2026-06-05) — typed launcher archetype
// for the optional `RecommendedMissionLaunch.launcher_type` field.
// Imports from `./rocket` (the canonical 10-archetype enum SSOT) so the
// recommendation block + the wizard's launcher picker + the C++ runtime
// registry agree by construction (Rule #14 / Rule #23).
import type { LauncherArchetype } from "./rocket";
import type { LauncherSelection } from "./launcherConfig.generated";
import {
  TARGET_TYPES as _TARGET_TYPES,
  MISSION_TYPE_ALLOWED_TARGETS,
  MISSION_TYPE_DEFAULT_TARGET,
} from "./enums/mission.generated";
export type MissionType = _MissionType;
export type TargetType = _TargetType;
export type IntegrationFrame = _IntegrationFrame;
/** System-owned Earth-model default; rocket catalogs must never author it. */
export const DEFAULT_INTEGRATION_FRAME: IntegrationFrame = "ecef";
// The regime↔target coupling tables (MISSION_TYPE_ALLOWED_TARGETS +
// MISSION_TYPE_DEFAULT_TARGET) are GENERATED from the `couplings` section of
// shared/schemas/enums/mission.yaml so the wizard UI and the backend sign gate
// (missions.py imports the same generated table) share ONE source of truth — no
// hand-mirrored copy that drifts (Rule #14/#15/#23). `enum_codegen.py --check`
// enforces parity by construction. Re-exported here so existing
// `@/types/simulationScenario` consumers are unchanged.
export {
  MISSION_TYPES,
  TARGET_TYPES,
  MISSION_TYPE_ALLOWED_TARGETS,
  MISSION_TYPE_DEFAULT_TARGET,
} from "./enums/mission.generated";

// ── Mission regime ↔ target-type coupling (J-R7.51, GAP D) ───────────────────
//
// The regime↔target contract (which target types each Stage 2.1 regime admits,
// + the preferred auto-fill default) is defined ONCE in the `couplings` section
// of shared/schemas/enums/mission.yaml and code-generated into both
// MISSION_TYPE_ALLOWED_TARGETS / MISSION_TYPE_DEFAULT_TARGET (above, re-exported
// from ./enums/mission.generated) AND the Python mirror missions.py imports.
// The helpers below consume those generated tables; the backend enforces the
// same contract at the sign gate (J-R7.52, GAP E).

/** Target types valid for a regime. `null` regime ⇒ every type (no constraint). */
export function allowedTargetTypesFor(
  mt: MissionType | null,
): readonly TargetType[] {
  return mt === null ? _TARGET_TYPES : MISSION_TYPE_ALLOWED_TARGETS[mt];
}

/** Whether `tt` is admissible for regime `mt`. */
export function isTargetTypeCompatible(
  mt: MissionType | null,
  tt: TargetType,
): boolean {
  return allowedTargetTypesFor(mt).includes(tt);
}

/** The single forced target type when a regime admits exactly one; else null. */
export function forcedTargetTypeFor(mt: MissionType | null): TargetType | null {
  const allowed = allowedTargetTypesFor(mt);
  return allowed.length === 1 ? allowed[0] : null;
}

/**
 * Reconcile a (possibly stale) `targetType` against a regime:
 *   - no regime ⇒ no constraint, keep the current value;
 *   - a compatible current value is kept;
 *   - otherwise the regime's preferred default is applied (data-collection→
 *     none, intercept→moving, ballistic/glide/cruise→stationary) so the
 *     target page always resolves to a valid value the operator can adjust.
 */
export function reconcileTargetType(
  mt: MissionType | null,
  current: TargetType | null,
): TargetType | null {
  if (mt === null) return current;
  if (current !== null && isTargetTypeCompatible(mt, current)) return current;
  return MISSION_TYPE_DEFAULT_TARGET[mt];
}

/**
 * Build the store patch for a `targetType` change that keeps `target`
 * consistent with the new type (Rule #14 / Rule #31 L3b persist-wire).
 *
 * Changing `targetType` (Page 2.1's regime pick, Page 2.4's selector, or the
 * Page 2.4 entry reconcile) WITHOUT invalidating a now-mismatched `target`
 * leaves the draft in a state the backend rejects: `PATCH /api/simulationScenarios/{id}/
 * draft` runs `SimulationScenarioDraft._target_matches_target_type`, which 422s when
 * `target.type` ("stationary") disagrees with `targetType` ("area"). The store
 * swallows that into `serverState='error'` (invisible on Pages 2.1/2.4), so a
 * sign issued before visiting Page 2.5 freezes the *pre-switch* target on the
 * server while localStorage shows the new type — a silent divergence
 * (Rule #13). Page 2.5's bootstrap only reconciles `target` on its OWN mount,
 * so the mismatch survives the persist boundary until then.
 *
 * Clearing the stale `target` is the correct behaviour, not just a 422 dodge:
 * a stationary target's lat/lon/facility is meaningless for an area/moving/none
 * target. `null` ⇒ Page 2.5 re-bootstraps the right shape on entry. The current
 * `target` is kept when it already matches (no needless churn) or when the new
 * type is `null` (no regime ⇒ no constraint, bit-exact legacy — Rule #20).
 */
export function targetTypeChangePatch(
  nextTargetType: TargetType | null,
  currentTarget: TargetSpec | null,
): Partial<UntrustedTargetSelection> {
  if (
    nextTargetType !== null &&
    currentTarget !== null &&
    currentTarget.type !== nextTargetType
  ) {
    return { targetType: nextTargetType, target: null };
  }
  return { targetType: nextTargetType };
}

/** A target selector/payload pair before it has crossed a Rule #115 guard. */
export interface UntrustedTargetSelection {
  targetType?: TargetType | null;
  target?: TargetSpec | null;
}

/**
 * Repair a target selector/payload pair at a persistence boundary.
 *
 * The selector is authoritative during hydration: a payload authored for a
 * different target kind is discarded, because translating (for example) a
 * stationary aim point into a moving target would fabricate physical data.
 * Missing values remain missing/null so partial legacy drafts keep their
 * established semantics.
 */
export function reconcileTargetSelection(
  current: UntrustedTargetSelection,
): TargetSelection {
  const targetType = current.targetType ?? null;
  const target = current.target ?? null;
  if (targetType !== null && target !== null && target.type !== targetType) {
    return { targetType, target: null } as TargetSelection;
  }
  return { targetType, target } as TargetSelection;
}

// ── Sub-specs ────────────────────────────────────────────────────────────────

export interface ElevationProvenance {
  /** DEM/terrain source identifier returned by the backend. */
  source: string;
  sourceTile: string;
  sourceSha256: string;
  datum: "msl";
  resolutionArcsec: number | null;
  resolutionM: number | null;
  authoritative: boolean;
  sampledLatDeg: number;
  sampledLonDeg: number;
  sampledHeightM: number;
  geoidUndulationM: number | null;
  geoidSource: string | null;
}

export interface LaunchSiteSpec {
  /** ISO-3166 country code, optional. */
  country: string | null;
  /** Site display name. */
  siteName: string;
  /** Decimal degrees, north positive. */
  lat_deg: number;
  /** Decimal degrees, east positive. */
  lon_deg: number;
  /** Mean sea level altitude, metres. */
  alt_m: number;
  /** `ground` means alt_m came from the attached authoritative terrain sample;
   * `absolute` means it is an explicit operator-authored altitude. */
  altitudeMode?: "ground" | "absolute";
  elevationProvenance?: ElevationProvenance | null;
}

/**
 * R3.8.4 + R3.8.5 — Launch initial-condition spec.
 *
 * Mirrors `py_glue/m13_py/server/schemas.py::LaunchModeSpec` 1-to-1 so the
 * wizard can serialise to `RunRequest.launch_mode` without a remap layer.
 *
 * @req SR-AER-AIR-LAUNCH-001 SR-AER-SHIP-LAUNCH-001
 */
export type LaunchMode = "ground" | "air" | "ship";

export interface AirLaunchParamsSpec {
  /** Carrier release altitude (m AGL). */
  carrier_altitude_m: number;
  /** Carrier true airspeed (m/s). */
  carrier_speed_mps: number;
  /** Carrier compass heading (deg). 0 = due north. */
  carrier_heading_deg: number;
  /** Carrier pitch (deg). +ve = climb, -ve = dive. */
  carrier_pitch_deg: number;
  /** Carrier bank (deg). +ve = right wing down. */
  carrier_bank_deg: number;
  /** Rocket nose pitch above carrier flight path at release (deg). */
  release_pitch_offset_deg: number;
  /** Rocket nose yaw relative to carrier heading at release (deg). */
  release_heading_offset_deg: number;
  /** Ejector-cartridge / mass-release impulse (m/s along body +Z). */
  release_separation_mps: number;
  /** Free-fall delay before motor ignition (s, informational). */
  drop_delay_s: number;
}

export interface ShipLaunchParamsSpec {
  /** Deck height above MSL (m). */
  deck_altitude_m: number;
  /** Vessel compass heading (deg). 0 = due north. */
  vessel_heading_deg: number;
  /** Vessel surface velocity along its heading (m/s). */
  vessel_speed_mps: number;
  /** Vessel pitch (bow up positive) at canister-fire instant (deg). */
  vessel_pitch_deg: number;
  /** Vessel roll (starboard down positive) at canister-fire (deg). */
  vessel_roll_deg: number;
  /** Cold-launch eject velocity along the launcher body +X (m/s). */
  canister_eject_velocity_mps: number;
  /** Launcher elevation from horizontal (deg). 90 = vertical canister. */
  launcher_elevation_deg: number;
  /** Launcher azimuth from vessel heading (deg). 0 = bow forward. */
  launcher_azimuth_deg: number;
}

/**
 * Discriminated union surfaced as a flat object so the FastAPI server's
 * pydantic schema deserialises 1-to-1.
 *
 * J-R7.21.14 added the `launcher_type` (10-archetype enum) and
 * `launcher_config` (per-archetype config bag) fields introduced by
 * the v2.1 schema. v2.0 documents still validate cleanly because both
 * new fields are optional. The 10-archetype enum mirrors
 * `LAUNCHER_ARCHETYPES` in `web/src/types/rocket.ts` and the runtime
 * registry in `core_cpp/src/sim/launchers/launcher_registrations.cpp`.
 */
export interface LaunchModeFields
  extends AirLaunchParamsSpec, ShipLaunchParamsSpec {
  mode: LaunchMode;
  /**
   * Common wire keys of the generated discriminator union. Keeping these on
   * the base interface lets the cross-language parity gate inspect the full
   * persisted shape while `LaunchModeSpec` below still narrows each payload
   * according to its launcher archetype.
   */
  launcher_type?: LauncherSelection["launcher_type"];
  launcher_config?: LauncherSelection["launcher_config"];
}

/**
 * Rule #115 — a launcher type and its variant payload form one state. The
 * generated `LauncherSelection` union prevents a tube payload from being
 * represented under `free_body`, `rail`, or any other discriminator.
 */
export type LaunchModeSpec = LaunchModeFields & LauncherSelection;

/**
 * Default launch-site preset — Sanaa, Yemen (J-OPERATOR-PRESETS-YEMEN
 * 2026-06-05 + J-OPERATOR-DEFAULT-SANAA 2026-06-05). The operator's
 * default operational area is Yemen (see Page22LaunchSite.vue PRESETS
 * docblock for the full preset rationale). Sanaa is picked as the
 * universal default because it is the geographic + administrative
 * centre of the operating area — every other Yemeni preset is reachable
 * with a one-click switch.
 *
 * Used by `freshSimulationScenarioDraft()` so a new (or reset) mission lands on a
 * physically meaningful launch point instead of the legacy "Custom site
 * (0°N, 0°E, 0 m)" sentinel — the latter would always render the
 * launchSite row as a diff because no operator actually launches from
 * the equator. Catalog rockets whose `recommended_mission` block does
 * NOT carry a launch site (the typical case — the wizard owns the
 * geographic choice) inherit this default via the merge in
 * `useMissionBaseline.ts`, so the baseline + the live draft start
 * identical and the Page 2.2 diff panel stays clean.
 */
export function freshLaunchSiteSpec(): LaunchSiteSpec {
  return {
    siteName: "Sanaa",
    country: "YE",
    lat_deg: 15.3694,
    lon_deg: 44.191,
    alt_m: 2250,
  };
}

export function freshLaunchModeSpec(): LaunchModeSpec {
  return {
    mode: "ground",
    // Air defaults
    carrier_altitude_m: 6000,
    carrier_speed_mps: 250,
    carrier_heading_deg: 0,
    carrier_pitch_deg: 0,
    carrier_bank_deg: 0,
    release_pitch_offset_deg: 0,
    release_heading_offset_deg: 0,
    release_separation_mps: 0,
    drop_delay_s: 0,
    // Ship defaults
    deck_altitude_m: 20,
    vessel_heading_deg: 0,
    vessel_speed_mps: 0,
    vessel_pitch_deg: 0,
    vessel_roll_deg: 0,
    canister_eject_velocity_mps: 30,
    launcher_elevation_deg: 90,
    launcher_azimuth_deg: 0,
  };
}

export interface LaunchSetupSpec {
  /**
   * Launch elevation, ° FROM HORIZONTAL. 0 = horizontal, 90 = straight up.
   * J-LAUNCH-ELEVATION-UNIFY (2026-06-12) — the WHOLE system now uses the
   * from-horizontal convention end-to-end (catalog YAML, Python
   * the scenario compiler, the run wire, C++ launch ICs/guidance, and the
   * operator UI). The legacy `attitude_deg` (° from vertical) field and every
   * `90 − x` converter were removed: `elevation_deg` flows through unchanged.
   */
  elevation_deg: number;
  /** Persisted azimuth authority. `target` derives a live bearing; `manual` uses azimuth_deg. */
  azimuth_mode: "target" | "manual";
  /** Compass heading the rocket points at, ° (0 = north). */
  azimuth_deg: number;
  /**
   * Signed body-aiming offset inside the firing frame, °.
   * Physical body heading = azimuth_deg − aiming_azimuth_offset_deg.
   */
  aiming_azimuth_offset_deg?: number;
  /**
   * Launch window — ISO timestamp bounds. snake_case (J-R7.21.21-F5) so the
   * whole interface is internally consistent with its `elevation_deg` /
   * `azimuth_deg` siblings and matches the Python `missions.LaunchSetupSpec`
   * field names directly (`populate_by_name`) + the scenario compiler
   * runnable contract (already snake) — no mixed-casing remap (Rule #14).
   * Both optional — operations-layer metadata, see UI_RUNTIME_REACH::
   * mission-launch-window. (Renamed from windowStart/windowEnd; cached drafts
   * are migrated forward in `useSimulationScenarioStore.loadDraft`.)
   */
  window_start: string | null;
  window_end: string | null;
}

export interface StationaryTargetSpec {
  type: "stationary";
  lat_deg: number;
  lon_deg: number;
  alt_m: number;
  altitudeMode?: "ground" | "absolute";
  elevationProvenance?: ElevationProvenance | null;
  facility: string;
  radius_m: number;
  cep_m: number;
  tot_s: number | null;
}

export interface MovingTargetSpec {
  type: "moving";
  vehicle: "aircraft" | "missile" | "ground" | "ship";
  initial_lat_deg: number;
  initial_lon_deg: number;
  initial_alt_m: number;
  altitudeMode?: "ground" | "absolute";
  elevationProvenance?: ElevationProvenance | null;
  speed_mps: number;
  heading_deg: number;
  /**
   * Legacy compatibility metadata. The retired approximate engagement solver
   * was its only consumer, so new UI authoring fixes it at zero and does not
   * expose a dead control. Runtime target motion is commanded by `maneuver_g`.
   */
  maneuverability_g: number;
  /**
   * COMMANDED maneuver magnitude (g) the target executes — the homing-loop
   * forcing function of Zarchan Ch.5 ("Covariance Analysis and the Homing
   * Loop": target maneuver drives miss distance + forces the missile's 3–5×
   * acceleration margin). Distinct from `maneuverability_g` (the ceiling).
   * `0` ⇒ non-maneuvering (constant velocity, bit-exact legacy path).
   * `missionTargetToPose` maps it onto `target_pose.acceleration_ned` (⊥ the
   * initial velocity, left/right turn), which the closed-loop runner's
   * `target_state_at` propagates with constant-acceleration kinematics.
   *
   * `maneuver_g` is the AMPLITUDE; `maneuver_kind` shapes it over time (J-R7.CH6.1).
   */
  maneuver_g: number;
  /** Turn direction of the commanded maneuver, ⊥ to the target velocity. */
  maneuver_dir: "left" | "right";
  /**
   * Zarchan Ch.6 "Practical Evasive Maneuvers" — how `maneuver_g` is shaped
   * over time inside the closed-loop runner's `target_state_at`:
   *   `constant`   — Ch.5 step (fixed accel, the simplest evasive class, legacy
   *                  bit-exact). Reaching only this was the OPTIMISTIC bound.
   *   `weave`      — barrel-roll A·sin(ω·t): the target sweeps ±max-g.
   *   `vertical_s` — square wave A·sign(sin ω·t): always at max-g, sign flips
   *                  every half-period — Ch.6's worst PRACTICAL evasive maneuver.
   * The time-varying kinds induce far more miss than `constant`, closing the
   * Ch.6 audit Conflict #1 over-optimism for realizable evasive targets. (Ramp /
   * parabolic / optimal roll-reversal remain design-only — Ch.6 classes them as
   * analysis disturbances / 'unrealistic'.) Reach: UI_RUNTIME_REACH::
   * mission-target-maneuver-kind.
   */
  maneuver_kind: "constant" | "weave" | "vertical_s";
  /**
   * Angular frequency ω (rad/s) for `weave` / `vertical_s` (ignored for
   * `constant`). Ch.6's example uses ω = 1 rad/s (period ≈ 6.28 s); bounded
   * (0, 10] rad/s to stay physiologically plausible (Rule #32).
   */
  maneuver_freq_rad_s: number;
}

export interface AreaTargetSpec {
  type: "area";
  shape: "circle" | "polygon" | "rectangle";
  /** [[lat, lon], ...] for polygon; [center_lat, center_lon, radius_m] for circle. */
  geometry: number[];
  /** Ground/absolute altitude at the area aim point (MSL metres). */
  centerAltM?: number;
  altitudeMode?: "ground" | "absolute";
  elevationProvenance?: ElevationProvenance | null;
}

export interface NoneTargetSpec {
  type: "none";
  testKind: "boost" | "full-envelope" | "endurance";
  measurementGoals: string[];
}

export type TargetSpec =
  | StationaryTargetSpec
  | MovingTargetSpec
  | AreaTargetSpec
  | NoneTargetSpec;

/**
 * Rule #115 — `targetType` and `target` are one correlated state. A selected
 * type may temporarily have no details while Page 2.5 is being authored, but
 * a non-null payload can only inhabit the matching discriminator branch.
 */
export type TargetSelection =
  | { targetType: null; target: TargetSpec | null }
  | { targetType: "stationary"; target: StationaryTargetSpec | null }
  | { targetType: "moving"; target: MovingTargetSpec | null }
  | { targetType: "area"; target: AreaTargetSpec | null }
  | { targetType: "none"; target: NoneTargetSpec | null };

// ── Stage 2.6 / 2.8 authored config defaults (Page 2.6 + Page 2.7) ───────────
//
// Single source of truth for the DEFAULT VALUES of the Environment + Constraints
// pages, shared by Page27Environment.vue / Page28Constraints.vue (the authors)
// AND api/mission.ts `missionEnvironmentFromDraft` / `missionConstraintsFromDraft`
// (the solver mappers). Co-locating the defaults prevents the
// fallback-default-vs-page-default drift the solver-reach fix depends on
// (Rule #14 / Rule #23): if a page default changes, the solver fallback changes
// with it.
//
// These are EXPORTED CONSTS (values), not `export interface` wire contracts: the
// pages persist them into `SimulationScenarioDraft.{environment,constraints}`, which the
// server (missions.py) round-trips as opaque `Dict[str, Any]` — so the inner
// field names are view-local authoring state, NOT a cross-language wire schema.
// The interfaces stay local to the two pages (their declared shape lives where
// it is consumed). The unit/field translation to the snake_case solver DTO is
// the explicit job of the api/mission.ts mappers.

// Rule #14 (Cross-language schema parity) + Rule #25 (self-documenting): field
// names use snake_case + unit suffix (`surface_temp_c`, not `surfaceTemp_c`).
// «شِبه-camelCase» (mix of camelCase prefix + `_<unit>` suffix) is the exact
// anti-pattern that founded Rule #14 after the 2026-05-20 Vehicle wizard 18-bug
// incident (`wallThickness_mm`, `seekerConfig`). Even though this object is
// view-local authoring state (not a wire contract), the consistent snake_case
// matches the dominant TS pattern (`length_m`, `mass_dry_kg`, `altitude_m`)
// and removes the F10 footgun.
export const SIMULATION_SCENARIO_ENVIRONMENT_DEFAULTS = Object.freeze({
  atmosphere: "isa" as "isa" | "custom",
  // J-ENV-MSIS (D8 smart defaults) — the empirical-atmosphere climatology the
  // run consumes. `null` ⇒ the store auto-derives from launch latitude
  // (deriveAtmosphereProfileId), which keeps a fresh mission bit-exact-legacy
  // ISA only until the operator (or latitude) selects a climatology. Kept as a
  // widened union so the picker can Change it (Rule #103 domain_fact + the
  // `as number` widening rationale below).
  atmosphereProfileId: null as AtmosphereProfileId | null,
  // F10.7 / F10.7a / Ap / wind model deliberately do NOT live in the draft.
  // They are sealed generation-time facts of `atmosphereProfileId`, displayed
  // read-only from ATMOSPHERE_PROFILE_META. Persisting editable-looking copies
  // created inert commands that the simulator ignored (Rule #16/#36/#99).
  // `as number` widens the literal default so `freshSimulationScenarioEnvironment()`
  // returns an EDITABLE draft (the factory's whole purpose) — without it TS
  // narrows the field to the literal `15` and rejects `env.surface_temp_c =
  // 40` (custom-atmosphere authoring). Mirrors the `atmosphere` widening
  // above. (J-GNC-LIVELAB-WIRE-GUARD typecheck fix.)
  surface_temp_c: 15 as number,
  surface_pressure_hpa: 1013.25 as number,
  humidityPct: 50 as number,
  // Wind is opt-in. Merely visiting Page 2.6 must not add wind to a run.
  windLayers: [] as Array<{
    altitude_m: number;
    speed_mps: number;
    heading_deg: number;
  }>,
});

/** Starter profile copied only after an explicit operator Enable action. */
export const SIMULATION_SCENARIO_WIND_PROFILE_STARTER_LAYERS = Object.freeze([
  { altitude_m: 0, speed_mps: 3, heading_deg: 270 },
  { altitude_m: 1000, speed_mps: 6, heading_deg: 280 },
  { altitude_m: 5000, speed_mps: 12, heading_deg: 290 },
  { altitude_m: 10000, speed_mps: 25, heading_deg: 300 },
]);

export function freshSimulationScenarioEnvironment() {
  return {
    ...SIMULATION_SCENARIO_ENVIRONMENT_DEFAULTS,
    windLayers: SIMULATION_SCENARIO_ENVIRONMENT_DEFAULTS.windLayers.map((l) => ({ ...l })),
  };
}

// R7.PAGE28-DEFAULT-OFF — geofence, max-G, and max-Q evaluations default
// to 0 = "no limit / disabled", matching g_load_max's own semantics. Before
// this they seeded limits (25 g / 100 kPa / 50 km …), so merely VISITING
// Page 2.7 silently enabled checks the operator never chose. An unvisited OR
// visited-but-untouched page leaves the run bit-exact; the operator opts in
// by typing a qualification limit. The Page 2.9 SOLVE
// feasibility gate keeps sensible thresholds via SOLVE_GATE_* in
// api/mission.ts. The
// reserves (fuel / battery / temp) keep their sensible defaults — they are
// operational qualification fields.
// Rule #14 + Rule #25: same convention as SIMULATION_SCENARIO_ENVIRONMENT_DEFAULTS above.
// Fields with a `_<unit>` suffix use snake_case (`max_range_km`, not
// `maxRange_km`) to eliminate the F10 semi-camelCase anti-pattern that founded
// Rule #14. Pure-camelCase fields without unit suffix (`maxG`, `minBatteryV`,
// `minFuelRemainingPct`, `noFlyZonesEnabled`) stay as camelCase — Rule #14
// permits either convention as long as it is internally consistent.
export const SIMULATION_SCENARIO_CONSTRAINTS_DEFAULTS = Object.freeze({
  geofence: { max_range_km: 0, max_altitude_m: 0, lateral_bound_km: 0 },
  maxG: 0,
  max_q_pa: 0,
  minFuelRemainingPct: 5,
  minBatteryV: 11.5,
  max_temp_c: 80,
  noFlyZonesEnabled: false,
});

export function freshSimulationScenarioConstraints() {
  return {
    ...SIMULATION_SCENARIO_CONSTRAINTS_DEFAULTS,
    geofence: { ...SIMULATION_SCENARIO_CONSTRAINTS_DEFAULTS.geofence },
  };
}

// R7.PAGE28-DEFAULT-MERGE — return a fully-populated constraints config by
// overlaying a (possibly PARTIAL) persisted / catalog-projected `constraints`
// object onto SIMULATION_SCENARIO_CONSTRAINTS_DEFAULTS. Root cause it closes (Rule #15):
// the catalog projector (`catalog_scenarios.py::_project_constraints`) emits
// ONLY the geofence / maxG / max_q_pa keys it actually has — omitting the
// Reserves entirely and any absent geofence key — so a catalog-loaded mission
// left Page 2.7's Reserves (battery / temp / fuel) + missing geofence inputs
// BLANK (undefined), not at their defaults. Page 2.7's seed effect only filled
// defaults when the WHOLE object was null, so a non-null-but-partial object was
// never back-filled. This helper is the SINGLE source (Rule #23) that merges
// ANY partial source over the page defaults, so the gap can't recur for a
// different partial producer: an absent field falls back to its default; a
// present finite value (INCLUDING an explicit 0 = "disabled") is kept verbatim
// (Rule #20 — an operator-set 0 stays bit-exact). Used by the read-side `cfg`
// in Page28Constraints.vue, so nothing is mutated at load (no diff noise); the
// first operator edit persists the normalised full object.
export function withSimulationScenarioConstraintDefaults(
  raw: Record<string, unknown> | null | undefined,
) {
  const d = SIMULATION_SCENARIO_CONSTRAINTS_DEFAULTS;
  const c = (raw ?? {}) as Record<string, unknown>;
  const geo = (c.geofence ?? {}) as Record<string, unknown>;
  const num = (v: unknown, fallback: number): number =>
    typeof v === "number" && Number.isFinite(v) ? v : fallback;
  return {
    geofence: {
      max_range_km: num(geo.max_range_km, d.geofence.max_range_km),
      max_altitude_m: num(geo.max_altitude_m, d.geofence.max_altitude_m),
      lateral_bound_km: num(geo.lateral_bound_km, d.geofence.lateral_bound_km),
    },
    maxG: num(c.maxG, d.maxG),
    max_q_pa: num(c.max_q_pa, d.max_q_pa),
    minFuelRemainingPct: num(c.minFuelRemainingPct, d.minFuelRemainingPct),
    minBatteryV: num(c.minBatteryV, d.minBatteryV),
    max_temp_c: num(c.max_temp_c, d.max_temp_c),
    noFlyZonesEnabled:
      typeof c.noFlyZonesEnabled === "boolean"
        ? c.noFlyZonesEnabled
        : d.noFlyZonesEnabled,
  };
}

// ── Aggregate ────────────────────────────────────────────────────────────────

/**
 * J-R7.RULE82.MISSIONS — Rule #82 (Completion-Ratio Transparency) — D-MIS-5.
 *
 * The 9 Stage-2 AUTHORING page slugs whose visit status is captured into
 * the signed manifest. MUST stay in lock-step with the Python constant
 * `MISSION_AUTHORING_PAGES` in `py_glue/m13_py/server/missions.py`
 * (`tools/check_ts_python_schema_parity.py` keeps them aligned).
 *
 * The 10th page (`review`) is intentionally NOT a member — visiting it
 * IS the sign action, so counting it would be tautological. The wizard's
 * `useSimulationScenarioStore.recordVisit` rejects any slug not in this set.
 */
export type SimulationScenarioAuthoringPageSlug =
  | "mission-type"
  | "launch-site"
  | "launch-setup"
  | "target-type"
  | "target-details"
  | "trajectory"
  | "environment"
  | "constraints"
  | "success";

export const SIMULATION_SCENARIO_AUTHORING_PAGE_SLUGS: readonly SimulationScenarioAuthoringPageSlug[] =
  Object.freeze([
    "mission-type",
    "launch-site",
    "launch-setup",
    "target-type",
    "target-details",
    "environment",
    "constraints",
    "success",
    "trajectory",
  ]);

export interface SimulationScenarioDraftFields {
  // 2.1 Mission type
  missionType: MissionType | null;

  /**
   * J-R7.RULE75.MISSIONS — Cross-Stage Pin Discipline (D-MIS-2).
   * The Stage-1 vehicle this mission was authored against. The mission
   * sign endpoint captures the referenced vehicle's `signedHash` as
   * `signedManifest.vehiclePin` so a post-sign vehicle edit invalidates
   * the chain on `GET /api/simulationScenarios/{id}/verify-chain`.
   *
   * Optional in the schema (so PATCH / unsigned-draft round-trips work
   * without a vehicle yet picked) but required at sign time — the
   * server raises HTTP 422 (Rule #75) when this is null.
   *
   * Wizard UI to pick a vehicle is a follow-up session — see
   * `MOCK_DEBT.yaml::ui-orphan-stage2-vehicle-picker`.
   */
  vehicleId: string | null;

  // 2.2 Launch site
  launchSite: LaunchSiteSpec | null;

  /**
   * 2.2.b — Launch mode (R3.8.4 Air launch + R3.8.5 Ship launch).
   *
   * `null` ⇒ legacy ground-launch path (uses launchSetup.elevation_deg +
   * launchSetup.azimuth_deg). Non-null ⇒ wired through to
   * `RunRequest.launch_mode` so the server's C++ pipeline picks the right
   * initial-condition derivation.
   *
   * @req SR-AER-AIR-LAUNCH-001 SR-AER-SHIP-LAUNCH-001
   */
  launchMode: LaunchModeSpec | null;

  // 2.3 Launch setup
  launchSetup: LaunchSetupSpec | null;

  /**
   * 2.5 Earth model — operator-selected integration frame
   * (GEODETIC_TARGET_ECEF_MASTER_PLAN §5.1 / Phase 2). A pure operator
   * choice: no `auto`, no range threshold, no curvature warning (§5.2).
   *
   * `'ecef'` is the system-owned default for new work. `'flat_ned'` is a
   * deliberate legacy-compatibility choice. `null` is retained only as a
   * persistence sentinel for records authored before this field existed;
   * unsigned/new work resolves it to `DEFAULT_INTEGRATION_FRAME`.
   */
  integrationFrame: IntegrationFrame | null;

  /**
   * Rule #117 — canonical launch-frame execution target retained when a
   * catalog reference becomes an editable fork. The coexisting `target`
   * coordinate may be a derived map seed and must not silently replace this
   * physical authority. `useSimulationScenarioStore.update()` clears it on the first
   * operator-authored target/targetType edit.
   */
  targetPose: {
    position_ned: [number, number, number];
    velocity_ned: [number, number, number];
    acceleration_ned: [number, number, number];
    moving: boolean;
    maneuver_kind?: "constant" | "weave" | "vertical_s";
    maneuver_freq_rad_s?: number;
  } | null;

  // 2.6-2.9 — placeholders, populated by their respective pages
  trajectory: Record<string, unknown> | null;
  environment: Record<string, unknown> | null;
  constraints: Record<string, unknown> | null;
  success: Record<string, unknown> | null;

  /**
   * J-R7.RULE82.MISSIONS — Rule #82 (Completion-Ratio Transparency) —
   * D-MIS-5 closure. Slugs of the Stage-2 authoring pages the operator
   * actually opened before signing.
   *
   * Frontend writes via `useSimulationScenarioStore.recordVisit(slug)` from each
   * page's `onMounted`. Backend captures the sorted-uniq projection
   * into `SimulationScenarioSignManifest.completionRatio` at sign time + refuses
   * a partial sign (ratio < 1) unless the caller passes
   * `acknowledgePartial: true` to `signSimulationScenario`.
   *
   * Subset of `SIMULATION_SCENARIO_AUTHORING_PAGE_SLUGS` (the validator rejects
   * any slug not in that set). `null` on legacy drafts from before
   * Rule #82 — wizard rehydrates an empty array on next mount.
   */
  visitedPages: SimulationScenarioAuthoringPageSlug[] | null;

  /**
   * J-NCS.B3 (2026-06-05) — template provenance marker.
   *
   * Set to the template id (e.g. `"ballistic-baseline"`) when this
   * draft was loaded from a pre-built template scenario via the
   * `Try ballistic baseline` button (J-NCS.B2). Operator-authored
   * drafts leave this `null` — pre-Rev 3 stored drafts also load with
   * `null` (Rule #20 bit-exact backward compat).
   *
   * The backend forwards this verbatim through `_build_completion_ratio`
   * into `SimulationScenarioSignManifest.completionRatio.autoVisitedVia` so the
   * signed_hash binds it (Rule #67 tampering protection) and into the
   * audit row notes so the certification reviewer can distinguish
   * "operator skipped pages by accident" from "operator accepted a
   * vetted baseline" by grep alone (Rule #82 spirit preservation —
   * the ratio stays 0/N honest, the acknowledgement is explicit, the
   * provenance is recorded).
   */
  autoVisitedVia: string | null;

  // Authoring metadata
  createdAt: string | null;
  lastEditedAt: string | null;
}

export type SimulationScenarioDraft = SimulationScenarioDraftFields & TargetSelection;

/** Mutable patch shape before the target discriminator pair is reconciled. */
export type SimulationScenarioDraftPatch =
  Partial<SimulationScenarioDraftFields> & UntrustedTargetSelection;

/** Construct a correlated draft after any partial/hydrated merge. */
export function reconcileSimulationScenarioDraft(
  current: SimulationScenarioDraftFields & UntrustedTargetSelection,
): SimulationScenarioDraft {
  return {
    ...current,
    ...reconcileTargetSelection(current),
  } as SimulationScenarioDraft;
}

export function freshSimulationScenarioDraft(): SimulationScenarioDraft {
  return {
    missionType: null,
    vehicleId: null,
    launchSite: null,
    // J-MIS-LAUNCHMODE-DIFF-SYMMETRY (2026-06-05) — Rule #15 root-cause
    // closure. Pre-fix this was `null`, the "legacy ground-launch path
    // sentinel" the server's `_resolve_initial_state` (app.py:271)
    // treats identically to `mode == 'ground'`. But Page 2.2's
    // `selectMode` always materialised a FULL `freshLaunchModeSpec()`
    // on click (via `patchLaunchMode` spreading `launchMode.value ??
    // freshLaunchModeSpec()`), so `null vs {17-field object}` made the
    // diff engine emit ONE path (`launchMode`) carrying the WHOLE
    // object as JSON in the per-page diff panel — the user clicked the
    // already-selected "Ground" button and saw a 17-field "modification".
    // The symmetric seed makes the baseline + the live-draft initial
    // state share a shape; the diff engine then compares per-field and
    // only fields the operator actually edited surface. Wire-safe: the
    // TS layer (`useSimStore.startMockRun`) collapses
    // `{ mode: 'ground', ...defaults }` back to `null` on POST `/api/runs`
    // when no `launcher_type` is set (bit-exact with the pre-fix
    // payload — see `launch_mode_wireup.spec.ts:101-127`); the
    // persist-PATCH `MissionLaunchModeSpec` accepts the defaults (every
    // scalar within its Pydantic bounds — verified 2026-06-05). Type
    // stays `LaunchModeSpec | null` so legacy file loads + tests that
    // assert `null` after a manual reset still type-check.
    launchMode: freshLaunchModeSpec(),
    launchSetup: null,
    targetType: null,
    target: null,
    targetPose: null,
    // System/operator policy, never catalog physics. New drafts explicitly
    // carry ECEF so the selected UI state and the run wire cannot diverge.
    integrationFrame: DEFAULT_INTEGRATION_FRAME,
    trajectory: null,
    environment: null,
    constraints: null,
    success: null,
    visitedPages: [],
    autoVisitedVia: null,
    createdAt: null,
    lastEditedAt: null,
  };
}

// ── Wizard pages ─────────────────────────────────────────────────────────────

export interface SimulationScenarioPageMeta {
  slug: string;
  routeName: string;
  number: string;
  title: string;
  shortLabel: string;
  hint: string;
  alwaysAccessible?: boolean;
}

export const SIMULATION_SCENARIO_PAGES: readonly SimulationScenarioPageMeta[] = Object.freeze([
  {
    slug: "mission-type",
    routeName: "stage.mission.mission-type",
    number: "2.1",
    title: "Mission type",
    shortLabel: "Type",
    hint: "Ballistic, glide, cruise, intercept, or data collection.",
    alwaysAccessible: true,
  },
  {
    slug: "launch-site",
    routeName: "stage.mission.launch-site",
    number: "2.2",
    title: "Launch site",
    shortLabel: "Site",
    hint: "Geographic launch point — lat / lon / altitude.",
  },
  {
    slug: "launch-setup",
    routeName: "stage.mission.launch-setup",
    number: "2.3",
    title: "Launch setup",
    shortLabel: "Setup",
    hint: "Tower attitude, azimuth, launch window.",
  },
  {
    slug: "target-type",
    routeName: "stage.mission.target-type",
    number: "2.4",
    title: "Target type",
    shortLabel: "Target",
    hint: "Stationary, moving, area, or none.",
  },
  {
    slug: "target-details",
    routeName: "stage.mission.target-details",
    number: "2.5",
    title: "Target details",
    shortLabel: "Details",
    hint: "Coordinates, motion model, or test goals.",
  },
  {
    slug: "environment",
    routeName: "stage.mission.environment",
    number: "2.6",
    title: "Environment",
    shortLabel: "Env",
    hint: "Wind profile, atmosphere model, humidity.",
  },
  {
    slug: "constraints",
    routeName: "stage.mission.constraints",
    number: "2.7",
    title: "Constraints",
    shortLabel: "Limits",
    hint: "No-fly zones, geofence, max-G, max-Q.",
  },
  {
    slug: "success",
    routeName: "stage.mission.success",
    number: "2.8",
    title: "Success",
    shortLabel: "Outcome",
    hint: "Success criteria + recovery search zone.",
  },
  {
    slug: "trajectory",
    routeName: "stage.mission.trajectory",
    number: "2.9",
    title: "Trajectory",
    shortLabel: "Path",
    hint: "Generate the trajectory from the completed mission inputs.",
  },
  {
    slug: "review",
    routeName: "stage.mission.review",
    number: "2.10",
    title: "Review & sign",
    shortLabel: "Review",
    hint: "Final sign-off — saves mission.yaml.",
  },
] as const);

export const SIMULATION_SCENARIO_PAGE_BY_SLUG: Readonly<Record<string, SimulationScenarioPageMeta>> =
  Object.freeze(
    Object.fromEntries(SIMULATION_SCENARIO_PAGES.map((p) => [p.slug, p])) as Record<
      string,
      SimulationScenarioPageMeta
    >,
  );

// ── Catalog recommended mission (J-MIS.2.x) ──────────────────────────────────
//
// The per-rocket verified mission saved in `rocket_properties.yaml`
// (`recommended_mission:`) by `tools/mission_design_campaign.py` after the
// design+verify campaign. snake_case to mirror the catalog / `RocketProperties`
// API EXACTLY (Rule #14 parity vs the Python `RecommendedMission` model in
// rockets.py / missions.py — DO NOT camelCase these fields). The wizard loads
// this via `missionSpecToDraft` to seed the Stage 2 draft when a rocket is
// selected, and `useMissionBaseline` (J-MIS.4.1) uses it as the per-rocket
// ModifiedBadge baseline. Mirrors the `recommended_gnc` idiom in gnc.ts so the
// two campaigns share one converter/baseline pattern (Rule #23).

export type RecommendedMissionStatus = "pass" | "partial" | "fail";

/**
 * Target placement as a launch-site-relative LOCAL OFFSET (NED-style), metres:
 * `range_m` downrange, `cross_m` cross-range, `altitude_m` above the launch
 * site. This is NOT a geographic lat/lon — the campaign sizes the aim-point
 * inside the rocket's derived range envelope, independent of where the operator
 * later places the launch site. Projecting it to lat/lon needs the launch-site
 * geodetic origin + a projection, which is out of scope for the pure type
 * converter (`missionSpecToDraft` documents the limitation — Rule #38).
 */
export interface RecommendedMissionTarget {
  range_m: number;
  cross_m: number;
  altitude_m: number;
  /** Exact launch-origin [north, east, down] execution coordinate, metres. */
  position_ned_m?: [number, number, number] | null;
}

/**
 * Geographic launch site the recommended mission was verified from
 * (J-OPERATOR-QABTHAH1-SANAA 2026-06-05 — operator-requested per-rocket
 * launch-site default). All fields nullable so the wizard can fall back
 * to its existing `freshSimulationScenarioDraft().launchSite = null` legacy path
 * when a catalog YAML omits this block. The TS mirror of
 * `py_glue.m13_py.server.rockets.RecommendedMissionLaunchSite`.
 */
export interface RecommendedMissionLaunchSite {
  siteName: string | null;
  country: string | null;
  lat_deg: number | null;
  lon_deg: number | null;
  alt_m: number | null;
  /** Effective vertical authority resolved by the catalog API. */
  altitude_mode?: "ground" | "absolute" | null;
  /** Authoritative DEM seal when altitude_mode is ground. */
  elevation_provenance?: ElevationProvenance | null;
}

/** Launch initial-condition summary: mode + tower attitude/azimuth + site. */
export interface RecommendedMissionLaunch {
  /** One of `LaunchMode` ('ground' | 'air' | 'ship'); typed `string` on the
   * wire so the catalog may name a mode ahead of the UI union (cast at the
   * boundary, Rule #14). */
  mode: string;
  /** Launch elevation, ° from HORIZONTAL (mirrors `LaunchSetupSpec.elevation_deg`). */
  elevation_deg: number;
  /** Compass heading, ° (mirrors `LaunchSetupSpec.azimuth_deg`). */
  azimuth_deg: number;
  /** Signed firing-frame aiming offset; positive is subtracted from azimuth. */
  aiming_azimuth_offset_deg?: number | null;
  /**
   * Optional geographic launch site (J-OPERATOR-QABTHAH1-SANAA 2026-06-05).
   * When present, `missionSpecToDraft` propagates it onto
   * `SimulationScenarioDraft.launchSite`; when absent, the wizard's `freshSimulationScenarioDraft`
   * default applies (legacy null path) — backward-compatible.
   */
  site?: RecommendedMissionLaunchSite | null;
  /**
   * Optional per-rocket atmosphere climatology the recommended mission flies
   * (J-RAJ-ATM-PIN 2026-07-17). When present, `missionSpecToDraft` seeds
   * `SimulationScenarioDraft.environment.atmosphereProfileId` so the rocket lands on
   * Stage 2.6 with its verified atmosphere pre-selected instead of the
   * latitude-auto-derived climatology. The Raj reference vehicle pins
   * `raj_v4_bl5t1_legacy` (the EXACT legacy Raj v4 atmosphere) so the run
   * matches the source simulator. Optional + undefined on legacy YAMLs; the
   * wizard then falls through to the auto-derive path (no regression).
   * Mirrors the Python `rockets.RecommendedMissionLaunch.atmosphere_profile_id`
   * field one-to-one (Rule #14).
   */
  atmosphere_profile_id?: AtmosphereProfileId | null;
  /**
   * Optional verified launcher archetype (J-MIS-LAUNCHER-BASELINE-DEFAULT
   * 2026-06-05). Sourced by `tools/write_recommended_mission.py` from the
   * rocket's top-level `launch.launcher_type` YAML block (the per-rocket
   * default declared alongside `meta.applicable_launcher_types` — Rule
   * #18). Carrying it in the recommendation block makes the Stage-2
   * sandbox baseline aware of "this rocket's verified launcher", so an
   * operator clicking the rocket's actual default does NOT trigger a
   * false-positive `<unset> → free_body` modification badge in Page
   * 2.3's diff panel (the founding F12-like operator-facing bug — the
   * user's screenshot 2026-06-05). Mirrors the Python
   * `rockets.RecommendedMissionLaunch.launcher_type` Literal one-to-one
   * (Rule #14 cross-language schema parity). Optional + undefined on
   * legacy YAMLs that pre-date the field; the wizard then falls through
   * to the existing `launcher_type=undefined` baseline shape (no
   * regression, same as before this field landed).
   */
  launcher_type?: LauncherArchetype;
  /** Exact validated parameter bag used by the catalog campaign run. */
  launcher_config?: Record<string, unknown> | null;
  /** Complete air-release state; optional only for legacy catalog blocks. */
  carrier_altitude_m?: number | null;
  carrier_speed_mps?: number | null;
  carrier_heading_deg?: number | null;
  carrier_pitch_deg?: number | null;
  carrier_bank_deg?: number | null;
  release_pitch_offset_deg?: number | null;
  release_heading_offset_deg?: number | null;
  release_separation_mps?: number | null;
  drop_delay_s?: number | null;
}

/** Rule #17 verify-stage acceptance summary for the recommended mission. */
export interface RecommendedMissionAcceptance {
  /** Acceptance metric name, e.g. 'miss_distance'. */
  metric: string;
  /** Measured miss (m); `null`/omitted when not evaluated (Rule #36). */
  miss_m?: number | null;
  /** Success radius (m) — the pass threshold. */
  success_radius_m: number;
  /** Whether the mission stays inside the rocket's derived envelope. */
  within_envelope: boolean;
}

/** Exact simulator inputs used to grade this catalog recommendation. */
export interface RecommendedMissionSimulation {
  dt_s: number;
  duration_s: number;
  history_min_dt_s: number;
}

export interface RecommendedMission {
  derived: boolean;
  derived_at?: string | null;
  derived_by?: string | null;
  status: RecommendedMissionStatus;
  /** Mission archetype id from MISSION_ARCHETYPES (catalog metadata). */
  archetype: string;
  /** Mission regime — mirrors `MissionType` (typed `string` on the wire so the
   * catalog may name a regime ahead of the UI union; cast at the boundary). */
  regime: string;
  target: RecommendedMissionTarget;
  launch: RecommendedMissionLaunch;
  simulation?: RecommendedMissionSimulation | null;
  acceptance: RecommendedMissionAcceptance | null;
}
