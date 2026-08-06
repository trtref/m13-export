/**
 * Catalog `recommended_mission` → wizard `SimulationScenarioDraft` fragment (J-MIS.2.3).
 *
 * Pure forward converter for the "apply recommended mission" action: a rocket
 * may ship a catalog-derived mission recommendation (`RocketProperties
 * .recommended_mission`); this maps it onto the Stage 2 draft sections it
 * addresses (regime / launch setup / launch mode / target) so
 * `useSimulationScenarioStore.update()` can shallow-merge it into the operator's draft.
 * Mirrors the `gncSpecToDraft.ts` composer idiom — pure, exported, unit-tested
 * — so the merge contract is testable without mounting the wizard (Rule #22 /
 * Rule #23).
 *
 * Mapping contract
 * ─────────────────────────────────────────────────────────────────────────
 * The recommendation is the "core v1" mission slice (DESIGN plan Q1): regime +
 * launch + a target aim-point. It carries NO Stage 2.6-2.9 detail (environment,
 * constraints, success criteria, trajectory) — those stay at the wizard defaults
 * the operator authors. So the returned `Partial<SimulationScenarioDraft>` touches ONLY
 * the five sections the recommendation actually supplies:
 *
 *   missionType : rec.regime (cast to MissionType — catalog-authoritative)
 *   launchSetup : rec.launch.elevation_deg / azimuth_deg (window left null)
 *   launchMode  : rec.launch.mode  (ground ⇒ null legacy path; air/ship ⇒ a
 *                 freshLaunchModeSpec() seeded with the recommended mode)
 *   targetType  : reconcileTargetType(regime, 'stationary') — see below
 *   target      : a stationary aim-point marker (or null for a 'none' regime)
 *
 * Launch mode
 * ─────────────────────────────────────────────────────────────────────────
 * EVERY mode (`'ground'` / `'air'` / `'ship'`) materialises a full
 * `LaunchModeSpec` spread from `freshLaunchModeSpec()` with `mode` overridden.
 * The detailed carrier/vessel params (carrier_altitude_m, vessel_heading_deg,
 * …) are NOT in the recommendation, so they fall through to the canonical
 * factory defaults — the same default-seeding discipline as `gncSpecToDraft`
 * seeding EKF Q/R from `defaultNavigationSpec()` (Rule #23). An unknown mode
 * string is carried verbatim (catalog may name a mode ahead of the UI union,
 * Rule #14).
 *
 * **J-MIS-LAUNCHMODE-DIFF-SYMMETRY (2026-06-05)** — Rule #15 root-cause
 * closure for the operator-facing diff hazard. Pre-fix `'ground'` returned
 * `null` (a "legacy sentinel" for the bit-exact server path). The baseline
 * was therefore `null`, but Page 2.2's `selectMode('ground')` always
 * materialised a FULL `freshLaunchModeSpec()` because `patchLaunchMode`
 * spreads `mission.draft.launchMode ?? freshLaunchModeSpec()`. The diff
 * engine saw `null vs {17-field object}` and emitted ONE path (`launchMode`)
 * carrying the WHOLE object as JSON. The user clicked the already-selected
 * "Ground" button and saw a dishonest 17-field "modification" splatted
 * across the per-page diff panel.
 *
 * The fix symmetrises BOTH sides: the baseline now matches the live-draft
 * shape, so the diff engine recurses per-field and emits ONLY the fields
 * the operator actually edited. WIRE-SAFE: the server treats `None` and
 * `mode == "ground"` identically (`app.py::_resolve_initial_state` line
 * 271) and `useSimStore.startMockRun` already collapses
 * `{ mode: 'ground', ...defaults }` to `null` on the wire when no
 * `launcher_type` is set (`launch_mode_wireup.spec.ts:101-127`). The
 * persisted PATCH (`MissionLaunchModeSpec`) accepts the wizard defaults
 * (every scalar is within its bounds — verified 2026-06-05).
 *
 * Target type ↔ regime coupling
 * ─────────────────────────────────────────────────────────────────────────
 * The draft requires `targetType` and `target.type` to agree, else the
 * persist-wire `PATCH /api/simulationScenarios/{id}/draft` 422s on
 * `_target_matches_target_type` (the trap `targetTypeChangePatch` exists to
 * avoid — Rule #14 L3b). We therefore seed the target type from `'stationary'`
 * (the recommendation models the aim-point as a single fixed point) and run it
 * through the canonical `reconcileTargetType` (Rule #23 — reuse the generated
 * regime↔target coupling table, never a hand-mirrored regime check):
 *   - ballistic / glide / cruise / intercept admit 'stationary' ⇒ kept;
 *   - data-collection admits only 'none' ⇒ reconciled to 'none', and we emit
 *     `target = null` (a no-target test sortie — Page 2.5 bootstraps the
 *     NoneTargetSpec; we do NOT fabricate test goals, Rule #36).
 * (`reconcileTargetType` never yields 'moving'/'area' for a 'stationary' seed,
 * since those regimes already admit 'stationary'.) An unknown regime is guarded
 * to `null` (no constraint ⇒ 'stationary' marker) so the table lookup cannot
 * crash on a catalog regime the UI union does not yet name (Rule #14).
 *
 * Target placement — honest limitation (Rule #38)
 * ─────────────────────────────────────────────────────────────────────────
 * `rec.target` is a launch-site-relative LOCAL OFFSET (range/cross/altitude in
 * metres). The SimulationScenarioDraft stationary target is GEOGRAPHIC (lat/lon/alt).
 * Converting the offset to lat/lon requires the launch-site geodetic origin +
 * a projection — out of scope for a pure type converter. So the stationary
 * marker's geo fields (lat_deg/lon_deg/alt_m) stay at neutral defaults and the
 * offset is NOT projected here; the operator places the real coordinates on
 * Page 2.5. Acceptance and physical geometry remain distinct: the catalog's
 * `acceptance.success_radius_m` is an accuracy threshold, so it seeds `cep_m`;
 * `radius_m` stays zero unless the catalog eventually carries an explicit
 * physical target footprint. Mapping the acceptance radius into `radius_m`
 * makes the simulator stop on that sphere and turns the grade into the
 * tautology `entry radius <= success radius` (Rule #54 name = definition).
 * No inverse geographic projection is attempted here; catalog persistence is
 * owned by the backend campaign tooling.
 *
 * @req Rule #14 Rule #20 Rule #22 Rule #23 Rule #36 Rule #38
 */
import {
  freshLaunchModeSpec,
  reconcileTargetType,
  MISSION_TYPES,
  SIMULATION_SCENARIO_ENVIRONMENT_DEFAULTS,
} from "@/types/simulationScenario";
import {
  replaceLauncherConfig,
  switchLauncherArchetype,
} from "@/composers/launcherTypeTransition";
import { clampElevationDeg, wrapAzimuthDeg } from "@/lib/launchElevation";
import type {
  LaunchMode,
  LaunchModeSpec,
  LaunchSetupSpec,
  LaunchSiteSpec,
  SimulationScenarioDraftPatch,
  MissionType,
  RecommendedMission,
  StationaryTargetSpec,
} from "@/types/simulationScenario";

/**
 * Convert a catalog `RecommendedMission` into the `SimulationScenarioDraft` fragment the
 * wizard applies. Pure: no store access, no side effects, deterministic given
 * the same input (Rule #20). The result is a partial — the five Stage 2
 * sections the recommendation addresses, ready for `useSimulationScenarioStore.update()`.
 */
export function missionSpecToDraft(
  rec: RecommendedMission,
): SimulationScenarioDraftPatch {
  // Regime carried verbatim onto the draft (catalog-authoritative, Rule #14).
  const missionType = rec.regime as MissionType;

  // Launch setup: tower attitude/azimuth from the recommendation; the launch
  // window is operations metadata the recommendation does not carry → null.
  const launchSetup: LaunchSetupSpec = {
    // LaunchSetupSpec is the persisted ground-setup surface and therefore
    // requires [1, 90]. Air/ship level attitude remains represented by the
    // mode-specific LaunchModeSpec fields; do not leak its valid 0° release
    // attitude into this stricter companion object (AGM-88 catalog closure).
    elevation_deg: clampElevationDeg(rec.launch.elevation_deg),
    // Catalog recommendations carry an authored scalar. Preserve that authority
    // rather than silently replacing it with a target-derived bearing.
    azimuth_mode: "manual",
    // Catalog campaigns may legitimately fly a signed carrier heading
    // (for example -0.06°). LaunchSetupSpec is the canonical compass
    // representation and only accepts [0, 360), so normalise the circular
    // value at the catalog→draft boundary instead of sending an equivalent
    // negative heading to the persistence API and producing a stale 422.
    azimuth_deg: wrapAzimuthDeg(rec.launch.azimuth_deg),
    aiming_azimuth_offset_deg:
      typeof rec.launch.aiming_azimuth_offset_deg === "number" &&
      Number.isFinite(rec.launch.aiming_azimuth_offset_deg)
        ? rec.launch.aiming_azimuth_offset_deg
        : 0,
    window_start: null,
    window_end: null,
  };

  // Launch mode: ALL modes materialise a full default-seeded spec so the
  // baseline + the live draft share a shape (J-MIS-LAUNCHMODE-DIFF-SYMMETRY,
  // 2026-06-05). Pre-fix `'ground'` returned null and the operator's first
  // click on Page 2.2 produced a 17-field "modification" splatted as JSON in
  // the diff panel — see docblock above.
  //
  // J-MIS-LAUNCHER-BASELINE-DEFAULT (2026-06-05) — when the recommendation
  // carries `launcher_type` (the rocket's verified default, sourced by
  // `tools/write_recommended_mission.py` from the top-level
  // `launch.launcher_type` YAML block per Rule #18), seed it onto the
  // baseline `launchMode` so the Stage-2 sandbox knows what the operator
  // would pick as the no-op default. Without this, every operator click
  // on the rocket's actual default produces a false-positive
  // `<unset> → free_body` modification badge in Page 2.3's diff panel
  // (the user's 2026-06-05 screenshot — they clicked Free body, the
  // rocket's actual catalog default, and the panel asked them to revert
  // it). The omitted-when-absent branch keeps the legacy shape for
  // YAMLs that pre-date the field (no regression — same as before).
  const mode = rec.launch.mode as LaunchMode;
  let launchMode: LaunchModeSpec = {
    ...freshLaunchModeSpec(),
    mode,
  };
  if (mode === "air") {
    launchMode = {
      ...launchMode,
      carrier_altitude_m:
        rec.launch.carrier_altitude_m ?? launchMode.carrier_altitude_m,
      carrier_speed_mps:
        rec.launch.carrier_speed_mps ?? launchMode.carrier_speed_mps,
      carrier_heading_deg:
        rec.launch.carrier_heading_deg ?? launchMode.carrier_heading_deg,
      carrier_pitch_deg:
        rec.launch.carrier_pitch_deg ?? launchMode.carrier_pitch_deg,
      carrier_bank_deg:
        rec.launch.carrier_bank_deg ?? launchMode.carrier_bank_deg,
      release_pitch_offset_deg:
        rec.launch.release_pitch_offset_deg ??
        launchMode.release_pitch_offset_deg,
      release_heading_offset_deg:
        rec.launch.release_heading_offset_deg ??
        launchMode.release_heading_offset_deg,
      release_separation_mps:
        rec.launch.release_separation_mps ?? launchMode.release_separation_mps,
      drop_delay_s: rec.launch.drop_delay_s ?? launchMode.drop_delay_s,
    };
  }
  if (
    rec.launch.launcher_type !== undefined &&
    rec.launch.launcher_type !== null
  ) {
    launchMode = switchLauncherArchetype(launchMode, rec.launch.launcher_type);
    if (
      rec.launch.launcher_config !== undefined &&
      rec.launch.launcher_config !== null
    ) {
      launchMode = replaceLauncherConfig(
        launchMode,
        rec.launch.launcher_type,
        rec.launch.launcher_config,
      );
    }
  }

  // Launch site (J-OPERATOR-QABTHAH1-SANAA 2026-06-05) — propagate the
  // catalog's per-rocket geographic launch site when present. Backward-
  // compatible: rockets whose `recommended_mission.launch.site` block is
  // absent (the typical case) fall back to the wizard's existing
  // freshSimulationScenarioDraft.launchSite = null path → operator picks a site from
  // the Page 2.2 Yemen presets manually. Rockets that DO carry a site
  // (the operator-pinned default for that specific rocket, e.g. Qabthah1
  // → Sanaa) land on Page 2.2 with the site pre-selected + the diff
  // panel clean (the baseline + the live draft both start at the catalog
  // site value). Rule #38 honesty: only emit a launchSite when ALL five
  // required scalars are present + finite — partially-filled blocks fall
  // through to null so the operator authors a complete one manually.
  const siteRaw = rec.launch.site;
  const launchSite: LaunchSiteSpec | null =
    siteRaw &&
    typeof siteRaw.siteName === "string" &&
    siteRaw.siteName.length > 0 &&
    typeof siteRaw.lat_deg === "number" &&
    Number.isFinite(siteRaw.lat_deg) &&
    typeof siteRaw.lon_deg === "number" &&
    Number.isFinite(siteRaw.lon_deg) &&
    typeof siteRaw.alt_m === "number" &&
    Number.isFinite(siteRaw.alt_m)
      ? {
          siteName: siteRaw.siteName,
          country: siteRaw.country ?? null,
          lat_deg: siteRaw.lat_deg,
          lon_deg: siteRaw.lon_deg,
          alt_m: siteRaw.alt_m,
          altitudeMode:
            siteRaw.altitude_mode === "ground" &&
            siteRaw.elevation_provenance?.authoritative === true
              ? "ground"
              : "absolute",
          elevationProvenance:
            siteRaw.altitude_mode === "ground" &&
            siteRaw.elevation_provenance?.authoritative === true
              ? siteRaw.elevation_provenance
              : null,
        }
      : null;

  // Regime-compatible target type via the canonical coupling table. Guard the
  // lookup against a catalog regime the UI union does not name yet (→ null = no
  // constraint ⇒ stays 'stationary'); the regime itself is still carried
  // verbatim onto `missionType` above.
  const knownRegime: MissionType | null = (
    MISSION_TYPES as readonly string[]
  ).includes(rec.regime)
    ? (rec.regime as MissionType)
    : null;
  const targetType = reconcileTargetType(knownRegime, "stationary");

  // A 'none' regime (data-collection) carries no target → leave it null for
  // Page 2.5 to bootstrap (no fabricated test goals — Rule #36). Otherwise a
  // stationary aim-point marker: geo fields at neutral defaults (offset NOT
  // projected — Rule #38). The physical footprint is unknown, while the
  // catalog acceptance radius is the required accuracy/CEP threshold.
  const target: StationaryTargetSpec | null =
    targetType === "none"
      ? null
      : {
          type: "stationary",
          lat_deg: 0,
          lon_deg: 0,
          alt_m: 0,
          facility: "",
          radius_m: 0,
          cep_m: rec.acceptance?.success_radius_m ?? 0,
          tot_s: null,
        };

  // Only include `launchSite` in the partial when the catalog carries one
  // (Rule #14 + Rule #38) so the `{...freshSimulationScenarioDraft(), ...missionSpec}`
  // spread in useMissionBaseline.ts doesn't clobber a fresh-draft default
  // with `null` for rockets that don't pin a default launch site.
  const partial: SimulationScenarioDraftPatch = {
    missionType,
    launchSetup,
    launchMode,
    targetType,
    target,
  };
  const exactTargetPosition = rec.target.position_ned_m;
  if (
    exactTargetPosition?.length === 3 &&
    exactTargetPosition.every(
      (value) => typeof value === "number" && Number.isFinite(value),
    )
  ) {
    partial.targetPose = {
      position_ned: [...exactTargetPosition],
      velocity_ned: [0, 0, 0],
      acceleration_ned: [0, 0, 0],
      moving: false,
    };
  }
  if (launchSite !== null) {
    partial.launchSite = launchSite;
  }
  // J-RAJ-ATM-PIN (2026-07-17) — when the catalog pins a per-rocket atmosphere
  // climatology, seed the whole Environment section from the shared defaults
  // with that profile pre-selected (same default-seeding discipline as
  // `launchMode` spreading `freshLaunchModeSpec()`). Absent ⇒ the section is
  // left untouched and the store auto-derives the profile from launch latitude
  // (no regression). The Raj reference vehicle pins `raj_v4_bl5t1_legacy` so it
  // flies the EXACT legacy Raj v4 atmosphere.
  if (
    rec.launch.atmosphere_profile_id !== undefined &&
    rec.launch.atmosphere_profile_id !== null
  ) {
    partial.environment = {
      ...SIMULATION_SCENARIO_ENVIRONMENT_DEFAULTS,
      atmosphereProfileId: rec.launch.atmosphere_profile_id,
    };
  }
  return partial;
}
