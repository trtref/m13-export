// SPDX-License-Identifier: Apache-2.0
// web/src/composers/buildSharedRunContext.ts
//
// J-LIVELAB-SHARED-RUN-CONTEXT (2026-06-12) — shared composer that
// projects the mission + vehicle wizard state into the SUBSET of
// `RunRequest` fields every run-wire consumer must forward identically.
//
// ## Founding incident (Qabthah1, 2026-06-12)
//
// Three independent builders each assemble a `RunRequest` from the
// same wizard stores:
//
//   * `useGncLiveComparison.buildReferenceRequestImpl` — the gray
//     "naked simulated" baseline drawn behind the live cyan curve.
//   * `useGncStore` / `GncFlowView.buildCurrentRequest` — the cyan
//     live-tuning curve in the GNC Live Lab.
//   * `useSimStore.startMockRun` — the Stage 4 Verify run.
//
// The reference and the Verify run carried the operator's mission +
// vehicle propagation (launch_pitch_deg, launch_heading_deg,
// launch_altitude_m, launch_latitude_deg, launch_mode, mass_override,
// geometry_override, wing_override, stages_override,
// vehicle_id, target_pose). The Live Lab's `buildCurrentRequest`
// forwarded NONE of these. The cyan run therefore launched the rocket
// at the server's Pydantic default `launch_pitch_deg = 90.0` (perfectly
// vertical) regardless of what Page 2.3 said — when the operator
// engaged the locked Qabthah1 catalog reference (catalog elevation =
// 33° from horizontal, hits 3000 m at 16 s with 1.6 m miss via the
// persisted-scenario compiler), the Live Lab cyan instead climbed
// vertically to apogee 2.56 km and reported a Mach-envelope advisory
// (Rule 13, Jackson §VII fidelity nail-load) because the trajectory
// strayed off the catalog's tabulated aero envelope. The catalog
// elevation never reached the wire (Rule #18 source-of-truth divergence
// + Rule #36 silent overrule of operator input).
//
// ## Why a shared composer (Rule #23)
//
// Triple-implementing a 50-line projection is the textbook conditions
// for divergence. The first divergence (target_pose vs seeker) was
// papered over with `buildTargetPoseForRun`; this composer pulls the
// FULL propagation into one file so the next future builder cannot
// regress to "GNC backend ids only" and silently shadow Stage 2/Stage 1
// authoring with server defaults.
//
// ## Scope
//
// This composer projects ONLY the wizard-authored mission + vehicle
// fields that EVERY builder must forward identically (the operator's
// rocket, launched at the operator's pad, aimed at the operator's
// target). Builder-specific behavior — GNC backend ids, fault
// injection, simulation-settings overrides, signing/cert chain,
// per-build Stage 2.9 trajectory-solver overrides — stays in the
// caller. The composer is a PURE function over the inputs (no Pinia
// store coupling) so it round-trips cleanly through unit tests
// (Rule #20 bit-exact).
//
// @req SR-RUN-WIRE-001 SR-LAUNCH-UI-001 Rule #14 Rule #15 Rule #18
// @req Rule #20 Rule #23 Rule #36 Rule #41

import type {
  AblationMaterial,
  DampingCoefficientRateUnits,
  StabilizationMode,
  VehicleDraft,
} from "@/types/vehicle";
import {
  DEFAULT_INTEGRATION_FRAME,
  type IntegrationFrame,
  type SimulationScenarioDraft,
} from "@/types/simulationScenario";
import type {
  AeroOverrideRequest,
  AeroTableOverrideRequest,
  GeometryOverrideRequest,
  GeodeticTargetRequest,
  LaunchModeRequest,
  MassOverrideRequest,
  PropulsionOverrideRequest,
  StageOverrideRequest,
  TargetPoseRequest,
  WindProfileNode,
  WingOverrideWireRequest,
} from "@/api/sim";
import { composerStageToOverride } from "@/lib/propulsionOverride";
import { windLayersToProfile, type MissionWindLayer } from "@/lib/windProfile";
import {
  atmosphereProfileAllowsSurfaceOverride,
  type AtmosphereProfileId,
} from "@/lib/atmosphere/defaults";
import { buildTargetPoseForRun } from "./buildTargetPoseForRun";
import { buildVehicleRunOverrides } from "./buildVehicleRunOverrides";
import { resolveLineagePresetIdWithSource } from "./lineage";
import {
  physicalLaunchHeadingDeg,
  resolveLaunchAzimuth,
} from "@/lib/launchAzimuth";
import { resolveHighMachCorrections } from "@/types/highMachPolicy.generated";

export interface SharedRunContextInputs {
  /** Vehicle wizard draft (Page 1.x). */
  vehicleDraft: VehicleDraft;
  /** Server cert id when the vehicle is signed; `null` for sandbox. */
  signedVehicleId: string | null;
  /** Mission wizard draft (Page 2.x). */
  missionDraft: SimulationScenarioDraft;
  /**
   * Immutable catalog projection for copy-on-write vehicle drafts.
   * Supplying it makes a no-edit fork emit no physical overrides while the
   * first real operator edit emits only the changed authority.
   */
  catalogVehicleBaseline?: Readonly<VehicleDraft> | null;
}

/**
 * Subset of `RunRequest` shared by every run-wire builder. Every field
 * is `null` / `undefined` when the operator hasn't authored it yet so
 * the server's Pydantic defaults take over (Rule #20 bit-exact for
 * untouched drafts).
 */
export interface SharedRunContext {
  // Vehicle identity + cert chain (Rule #75 + #80).
  vehicle_id: string | null;

  // Vehicle overrides (Page 1.2 / 1.4).
  geometry_override: GeometryOverrideRequest | null;
  wing_override: WingOverrideWireRequest | null;
  mass_override: MassOverrideRequest | null;
  stages_override: StageOverrideRequest[] | null;
  stage_mass_semantics: VehicleDraft["stageMassSemantics"];

  // Mission propagation (Page 2.2 / 2.3).
  launch_mode: LaunchModeRequest | null;
  /** ° from HORIZONTAL — flows through unchanged from `launchSetup.elevation_deg`. */
  launch_pitch_deg: number | undefined;
  /** Physical body heading after compiling firing azimuth − aiming offset. */
  launch_heading_deg: number | undefined;
  launch_altitude_m: number;
  launch_latitude_deg: number | null;
  /**
   * GEODETIC_TARGET_ECEF §6 (item 10) — launch longitude → per-sample geodetic
   * history anchor (display-only; never reaches the EOM). `null` ⇒ the server
   * omits `geodetic_lla` (no fabricated origin). Mirrors `launch_latitude_deg`;
   * Stage 4 (`useSimStore.startMockRun`) forwards BOTH lat + lon, but pre-
   * J-GNC-LIVELAB-WIRE-GUARD (2026-06-29) the shared context produced only the
   * latitude, so the Live-Lab map drew the operator's pad at a DEFAULT
   * longitude. Now both builders forward it (Rule #23 SSOT).
   */
  launch_longitude_deg: number | null;
  /**
   * GEODETIC_TARGET_ECEF §6 (Phase 3) — operator Earth-model selector (Stage
   * 2.5). `"ecef"` ⇒ the server's round-earth path (J2 + Coriolis + centrifugal,
   * requires a complete launch origin); `"flat_ned"` ⇒ legacy flat-NED
   * (bit-exact). `null` resolves to the system ECEF default.
   */
  integration_frame: IntegrationFrame | null;

  // Engagement geometry (Page 2.4 / 2.5).
  target_pose: TargetPoseRequest | null;
  target_geodetic: GeodeticTargetRequest | null;
  /** Physical target footprint; unlike CEP this changes first-contact termination. */
  target_radius_m: number | null;

  // ── Trajectory-shaping physics (Stage 4 parity, Rule #23) ────────────
  //
  // The operator's rocket flying through the operator's air. Every field
  // below shapes the TRAJECTORY identically for the reference + cyan run
  // (only the GNC stack differs between them), so it belongs in the shared
  // context — NOT qualification thresholds (g_load_max / geofence / max_q_pa), which
  // stay caller-side because the naked reference must not abort early.
  //
  // Scalars carry the SAME Pydantic-default fallbacks `useSimStore` uses,
  // so an untouched draft is bit-exact with the server defaults (Rule #20).
  // Object channels (aero CSV / aero tables / propulsion) stay `null` until
  // the operator authors Page 1.7 / Page 1.3.

  // Aerodynamics (Page 1.7).
  enable_high_mach_corrections: boolean;
  high_mach_cone_half_angle_deg: number;
  stabilization_mode: StabilizationMode;
  initial_spin_rate_rad_s: number;
  spin_body_diameter_m: number;
  spin_magnus_coefficient: number;
  spin_rolling_damping_coefficient: number;
  ca_multiplier: number;
  sideslip_angle_policy: "three_dimensional_velocity" | "axial_yaw_plane";
  aero_override: AeroOverrideRequest | null;
  aero_table_overrides: AeroTableOverrideRequest[] | null;
  aero_damping_units: DampingCoefficientRateUnits | null;
  reference_diameter_m: number | null;
  reference_area_m2: number | null;
  ca_angle_policy: "total_angle" | "pitch_plane_alpha" | null;

  // Thermal / TPS ablation (Page 1.8).
  enable_ablation: boolean;
  ablation_material: AblationMaterial;
  tps_thickness_mm: number;
  nose_radius_m: number;

  // Environment (Page 2.4). `wind_profile` is `[]` (no wind) until authored;
  // surface conditions are `null` unless the custom-atmosphere toggle is on.
  wind_profile: WindProfileNode[];
  surface_temperature_c: number | null;
  surface_pressure_hpa: number | null;
  humidity_pct: number | null;
  /**
   * Explicit Stage 2.6/catalog atmosphere. Null is intentional authority:
   * every run path then uses the backend default instead of one frontend path
   * silently deriving a latitude climatology that the catalog never authored.
   */
  atmosphere_profile_id: AtmosphereProfileId | null;

  // Liquid/hybrid propulsion override (Page 1.3 composer, stage 0).
  propulsion_override: PropulsionOverrideRequest | null;

  // Optional: only set when authored.
  preset?: string;
  // J-CLONESOURCE-SEMANTIC-SPLIT Workstream C Lane C3 (2026-06-22) —
  // provenance enum mirroring `RunRequest.preset_source`. Only emitted
  // when `preset` is set; the channel that resolved the preset names
  // itself here so the Stage-2.10 server-run audit boundary carries
  // the same §54 provenance the main /api/runs path carries.
  preset_source?:
    | "operator-clone"
    | "family-default"
    | "rocket-store-explicit"
    | "rocket-store-default"
    | "hardcoded-fallback";
}

/**
 * Resolve the wizard drafts into the wire-forwarding context. Pure: no
 * store calls, no time, no I/O — every input is explicit so the
 * composer round-trips through unit tests (Rule #20).
 */
export function buildSharedRunContext(
  inputs: SharedRunContextInputs,
): SharedRunContext {
  const {
    vehicleDraft,
    signedVehicleId,
    missionDraft,
    catalogVehicleBaseline,
  } = inputs;
  const usesSignedVehicleAuthority = signedVehicleId !== null;

  // ── Vehicle propagation ──────────────────────────────────────────────

  // Catalog forks are copy-on-write views. A fully hydrated draft is not an
  // override merely because the UI can display every catalog value. Compare
  // against the immutable catalog projection and emit only real edits.
  const vehicleOverrides = usesSignedVehicleAuthority
    ? {
        geometry_override: null,
        wing_override: null,
        mass_override: null,
        stages_override: null,
        stage_mass_semantics: "component_stack" as const,
      }
    : buildVehicleRunOverrides(vehicleDraft, catalogVehicleBaseline);
  // ── Mission propagation ──────────────────────────────────────────────

  const launchSite = missionDraft.launchSite;
  const launchMode = missionDraft.launchMode;
  const launchSetup = missionDraft.launchSetup;

  // Launch elevation: Stage 2.3 stores `elevation_deg` (° from
  // HORIZONTAL) and RunRequest expects `launch_pitch_deg` (also °
  // from horizontal), so the value flows through UNCHANGED with no
  // converter (J-LAUNCH-ELEVATION-UNIFY 2026-06-12).
  const launchPitchDeg =
    launchSetup && Number.isFinite(launchSetup.elevation_deg)
      ? launchSetup.elevation_deg
      : undefined;
  const aimingOffsetDeg =
    launchSetup && Number.isFinite(launchSetup.aiming_azimuth_offset_deg)
      ? (launchSetup.aiming_azimuth_offset_deg as number)
      : 0;
  const resolvedFiringAzimuth =
    launchSetup?.azimuth_mode === "target"
      ? resolveLaunchAzimuth(
          launchSetup,
          missionDraft.launchSite,
          missionDraft.target,
        ).azimuthDeg
      : launchSetup && Number.isFinite(launchSetup.azimuth_deg)
        ? launchSetup.azimuth_deg
        : null;
  const launchHeadingDeg =
    resolvedFiringAzimuth !== null &&
    (launchSetup?.azimuth_mode !== "target" || aimingOffsetDeg !== 0)
      ? physicalLaunchHeadingDeg(resolvedFiringAzimuth, aimingOffsetDeg)
      : undefined;

  // Launch altitude: site MSL → server atmosphere offset. Defaults to
  // sea level (0) when the operator hasn't reached Stage 2.2 yet.
  const launchAltitudeM =
    launchSite && Number.isFinite(launchSite.alt_m) ? launchSite.alt_m : 0;

  // Launch latitude: WGS84 Somigliana gravity. `null` ⇒ server keeps
  // its default Constant gravity model (the legacy default is NOT 0,
  // so we send the null sentinel rather than a 0 fallback).
  const launchLatitudeDeg =
    launchSite && Number.isFinite(launchSite.lat_deg)
      ? launchSite.lat_deg
      : null;

  // Launch longitude: per-sample geodetic history anchor (display-only;
  // never reaches the EOM). `null` ⇒ server omits geodetic_lla. Mirrors the
  // latitude finite-guard so a corrupt cached draft can't reach the wire.
  const launchLongitudeDeg =
    launchSite && Number.isFinite(launchSite.lon_deg)
      ? launchSite.lon_deg
      : null;

  // System/operator Earth-model policy. A missing editable draft value
  // resolves to ECEF; flat_ned is forwarded only when explicitly authored.
  const integrationFrame: IntegrationFrame =
    missionDraft.integrationFrame ?? DEFAULT_INTEGRATION_FRAME;

  // Launch mode: forward when the operator authored a non-ground mode
  // (air/ship) OR a non-free launcher archetype on ground (the launcher-
  // model attaches to the early flight phase).
  const hasLauncherArchetype =
    launchMode != null &&
    launchMode.launcher_type != null &&
    launchMode.launcher_type !== "free_body";
  const forwardedLaunchMode: LaunchModeRequest | null =
    launchMode && (launchMode.mode !== "ground" || hasLauncherArchetype)
      ? (launchMode as unknown as LaunchModeRequest)
      : null;

  // Target pose via the dedicated composer. seekerOverride passed `null`
  // here — caller decides whether to project a seeker override (it's a
  // GNC-backend concern, not a shared one). The composer drops the seeker
  // silently when no target is resolvable; we ignore that channel here.
  const { targetPose, targetGeodetic } = buildTargetPoseForRun({
    missionTargetPose: missionDraft.targetPose,
    missionTarget: missionDraft.target,
    missionLaunchSite: missionDraft.launchSite,
    seekerOverride: null,
  });
  const targetRadiusM =
    missionDraft.target?.type === "stationary" &&
    Number.isFinite(missionDraft.target.radius_m) &&
    missionDraft.target.radius_m > 0
      ? missionDraft.target.radius_m
      : missionDraft.target?.type === "area" &&
          missionDraft.target.shape === "circle" &&
          Number.isFinite(missionDraft.target.geometry[2]) &&
          missionDraft.target.geometry[2] > 0
        ? missionDraft.target.geometry[2]
        : null;

  // ── Trajectory-shaping physics (Rule #23 — same cluster Stage 4 sends) ──
  //
  // J-GNC-LIVELAB-PHYSICS-PARITY (2026-06-29) — pre-fix the Live-Lab
  // reference + cyan builders dropped this whole cluster (environment / aero
  // / thermal / propulsion) that `useSimStore.startMockRun` forwards. The
  // operator tuned + signed the GNC against a trajectory that ignored the
  // authored wind, CA multiplier, high-Mach corrections, ablation TPS, spin,
  // and liquid/hybrid propulsion. Inside the Lab the reference + cyan stayed
  // mutually consistent (both dropped the same fields), so the GNC delta
  // itself was valid — but the trajectory diverged from Stage 4 Verify /
  // real flight (F100/F101 on the TS layer). Computing the cluster here
  // converges all three builders onto one source (Rule #15 root-cause).
  // A signed run carries vehicle identity, not a browser-authored duplicate
  // of the sealed physics. The server materialises the verified artifact.
  // Mission/environment inputs remain caller-owned and continue below.
  const aero = usesSignedVehicleAuthority ? null : vehicleDraft.aerodynamics;
  const thermal = usesSignedVehicleAuthority ? null : vehicleDraft.thermal;
  const env = missionDraft.environment as {
    atmosphere?: "isa" | "custom";
    atmosphereProfileId?: AtmosphereProfileId | null;
    windLayers?: MissionWindLayer[];
    surface_temp_c?: number;
    surface_pressure_hpa?: number;
    humidityPct?: number;
  } | null;

  const windProfile = windLayersToProfile(env?.windLayers ?? null);

  // Surface conditions gated on the custom-atmosphere toggle (the master
  // switch): ISA mode forwards null (pure US-Standard-1976 → bit-exact)
  // even when the draft still holds reference values; custom mode forwards
  // the authored deviations. Finite-guarded so a corrupt cached draft can't
  // poison the wire (the server 422s on out-of-envelope values regardless).
  const surfaceOverrideAllowed =
    env?.atmosphereProfileId != null
      ? atmosphereProfileAllowsSurfaceOverride(env.atmosphereProfileId)
      : true;
  const isCustomAtmosphere =
    env?.atmosphere === "custom" && surfaceOverrideAllowed;
  const finiteOrNull = (v: unknown): number | null =>
    typeof v === "number" && Number.isFinite(v) ? v : null;
  const surfaceTemperatureC = isCustomAtmosphere
    ? finiteOrNull(env?.surface_temp_c)
    : null;
  const surfacePressureHpa = isCustomAtmosphere
    ? finiteOrNull(env?.surface_pressure_hpa)
    : null;
  const humidityPct = isCustomAtmosphere
    ? finiteOrNull(env?.humidityPct)
    : null;

  // Atmosphere is mission/catalog authority. A missing profile remains null
  // so the backend's canonical default applies; deriving a latitude profile
  // only in the UI made a no-edit fork fly different air than its catalog.
  const atmosphereProfileId: AtmosphereProfileId | null =
    env?.atmosphereProfileId ?? null;

  // Aero CSV upload + secondary table overrides (Page 1.7). null ⇒ catalog
  // CSV / synthetic (bit-exact). Repackages camelCase draft → snake_case wire.
  const aeroOverride: AeroOverrideRequest | null =
    aero?.csvGrid != null
      ? {
          mach_axis: aero.csvGrid.machAxis,
          alpha_axis_deg: aero.csvGrid.alphaAxisDeg,
          ca: aero.csvGrid.ca,
          cn: aero.csvGrid.cn,
          cm: aero.csvGrid.cm,
          source_filename: aero.csvFilename,
        }
      : null;
  const aeroTableOverrides: AeroTableOverrideRequest[] | null =
    aero?.aeroTableOverrides && aero.aeroTableOverrides.length > 0
      ? aero.aeroTableOverrides.map((table) => ({
          kind: table.kind,
          header: [...table.header],
          rows: table.rows.map((row) => [...row]),
          source_filename: table.sourceFilename,
        }))
      : null;
  const aeroDampingUnits: DampingCoefficientRateUnits | null =
    aeroTableOverrides?.some((table) => table.kind === "damping_coeffs") ===
    true
      ? (aero?.dampingUnits ?? "per_radian")
      : null;

  // Liquid/hybrid propulsion override from the Page 1.3 composer (stage 0).
  // null ⇒ legacy solid CSV path (bit-exact). `composerStageToOverride`
  // returns null for the solid path, so a solid rocket stays bit-exact.
  const firstStagePropulsion = usesSignedVehicleAuthority
    ? null
    : (vehicleDraft.stages[0]?.propulsion ?? null);
  const propulsionOverride: PropulsionOverrideRequest | null =
    firstStagePropulsion ? composerStageToOverride(firstStagePropulsion) : null;

  const ctx: SharedRunContext = {
    vehicle_id: signedVehicleId,
    geometry_override: vehicleOverrides.geometry_override,
    wing_override: vehicleOverrides.wing_override,
    mass_override: vehicleOverrides.mass_override as MassOverrideRequest | null,
    stages_override: vehicleOverrides.stages_override,
    stage_mass_semantics: vehicleOverrides.stage_mass_semantics,
    launch_mode: forwardedLaunchMode,
    launch_pitch_deg: launchPitchDeg,
    launch_heading_deg: launchHeadingDeg,
    launch_altitude_m: launchAltitudeM,
    launch_latitude_deg: launchLatitudeDeg,
    launch_longitude_deg: launchLongitudeDeg,
    integration_frame: integrationFrame,
    target_pose: targetPose,
    target_geodetic: targetGeodetic,
    target_radius_m: targetRadiusM,
    // Trajectory-shaping physics cluster (Rule #23 — Stage 4 parity). Scalars
    // mirror `useSimStore.startMockRun`'s Pydantic-default fallbacks so an
    // untouched draft is byte-exact with the server defaults (Rule #20).
    enable_high_mach_corrections: resolveHighMachCorrections(
      aero?.enableHighMachCorrections,
    ),
    high_mach_cone_half_angle_deg: aero?.highMachConeHalfAngleDeg ?? 12.0,
    stabilization_mode: aero?.stabilizationMode ?? "fin",
    initial_spin_rate_rad_s: aero?.initialSpinRateRadS ?? 0.0,
    spin_body_diameter_m: aero?.spinBodyDiameterM ?? 0.127,
    spin_magnus_coefficient: aero?.spinMagnusCoefficient ?? 0.3,
    spin_rolling_damping_coefficient:
      aero?.spinRollingDampingCoefficient ?? -0.001,
    ca_multiplier: aero?.caMultiplier ?? 1.0,
    sideslip_angle_policy:
      aero?.sideslipAnglePolicy ?? "three_dimensional_velocity",
    aero_override: aeroOverride,
    aero_table_overrides: aeroTableOverrides,
    aero_damping_units: aeroDampingUnits,
    reference_diameter_m: aero?.referenceDiameterM ?? null,
    reference_area_m2: aero?.referenceAreaM2 ?? null,
    ca_angle_policy: aero?.caAnglePolicy ?? null,
    enable_ablation: thermal?.enableAblation ?? false,
    ablation_material: thermal?.ablationMaterial ?? "carbon-carbon",
    tps_thickness_mm: thermal?.tpsThicknessMm ?? 5.0,
    nose_radius_m: thermal?.noseRadiusM ?? 0.05,
    wind_profile: windProfile,
    surface_temperature_c: surfaceTemperatureC,
    surface_pressure_hpa: surfacePressureHpa,
    humidity_pct: humidityPct,
    atmosphere_profile_id: atmosphereProfileId,
    propulsion_override: propulsionOverride,
  };
  // J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — preset id now flows
  // through the shared lineage resolver instead of raw cloneSource.
  // Pre-plan a family-default draft (cloneSource silently set to the
  // family rep) would populate Stage 2.10 server-run preset with the
  // rep id, so the run carried over to Stage 4 still ran the rep's
  // physics — same §54 leak the run wire in `useSimStore` closes. The
  // helper returns null for scratch (no preset emitted) and the rep
  // id for both library-clone and family-default (the run honestly
  // uses the rep's physics either way; the channel difference is
  // recorded by the signed envelope in Workstream D).
  if (!usesSignedVehicleAuthority) {
    // J-CLONESOURCE-SEMANTIC-SPLIT Workstream C Lane C3 (2026-06-22) —
    // resolve through the with-source variant so we carry the channel
    // tag (operator-clone vs family-default) to the Stage-2.10 server-
    // run audit boundary alongside the preset id. Scratch drafts emit
    // neither field (legacy bit-exact for the no-preset path).
    const { presetId, source } = resolveLineagePresetIdWithSource(vehicleDraft);
    if (presetId) {
      ctx.preset = presetId;
      ctx.preset_source =
        source === "library-clone" ? "operator-clone" : "family-default";
    }
  }
  return ctx;
}
