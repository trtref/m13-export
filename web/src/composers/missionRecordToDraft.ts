/**
 * Wire `SimulationScenarioRecord.draft` → wizard `SimulationScenarioDraft` adapter (J-MIS.4.3).
 *
 * F-MIS-4 closure (latent-bomb trap defused). The server's
 * ``SimulationScenarioRecord.draft`` is serialised through Pydantic ``_AliasModel``
 * with ``by_alias=True``, so its NESTED unit fields come back as
 * camelCase aliases (``launchSite.latDeg``, ``launchSetup.elevationDeg``,
 * ``target.lat_deg → target.latDeg``, …). The TypeScript ``SimulationScenarioDraft``
 * sub-specs (``LaunchSiteSpec``, ``LaunchSetupSpec``, ``LaunchModeSpec``,
 * ``StationaryTargetSpec``, ``MovingTargetSpec``, ``NoneTargetSpec``)
 * read those same fields in snake_case (``lat_deg``, ``elevation_deg``,
 * ``initial_lat_deg``, …) — the in-store shape the Vue components bind
 * to + the localStorage cache persists.
 *
 * Before this composer existed, ``web/src/api/simulationScenarios.ts::SimulationScenarioRecord``
 * carried a "do NOT assign directly into a wizard store" docstring
 * warning — the rehydration path was simply unimplemented + paper-only
 * guarded. A future "Load mission from server" feature that did
 * ``mission.draft = response.draft`` would have silently dropped EVERY
 * nested field (snake-case slots stay undefined while the camelCase
 * payload lands at top-level → the wizard forms read undefined for
 * every input → operator sees an empty form with no error toast).
 *
 * This pure converter (and the matching ``useSimulationScenarioStore.loadFromServer``
 * caller, plus the CI gate ``tools/check_no_raw_record_assign.py``)
 * make the rehydration path SAFE end-to-end:
 *
 *   * Top-level keys (``missionType``, ``launchSite``, ``launchMode``,
 *     ``launchSetup``, ``targetType``, ``target``, ``targetPose``, ``trajectory``,
 *     ``environment``, ``constraints``, ``success``, ``createdAt``,
 *     ``lastEditedAt``) are already camelCase on both sides → pass
 *     through unchanged.
 *   * The five typed sub-specs (``launchSite``, ``launchSetup``,
 *     ``launchMode``, ``target``, ``targetPose``) walk per-field, snake-casing the
 *     known unit names. Schema additions MUST update this adapter in
 *     the same change; Rule #14 catches the TS↔Python drift, and the
 *     adapter tests pin the rehydration contract instead of pretending
 *     unknown typed-subspec keys are safely preserved.
 *   * The four ``Dict[str, Any]`` slots (``trajectory``,
 *     ``environment``, ``constraints``, ``success``) pass
 *     through as-is — they're operator-typed payloads where re-keying
 *     could change semantics (e.g. an existing snake key the operator
 *     authored as ``my_custom_metric`` would survive verbatim; the
 *     server hands these back as the operator wrote them).
 *
 * Mirrors the ``missionSpecToDraft.ts`` composer idiom (Rule #23 —
 * pure, exported, unit-tested) so the rehydration contract is testable
 * without mounting the wizard.
 *
 * @req SR-DSN-MISSION-REHYDRATION-001 Rule #14 + Rule #15 + Rule #23 +
 *      Rule #38 (the warning was honest; the gate was missing).
 */
import { freshSimulationScenarioDraft, reconcileTargetSelection } from "@/types/simulationScenario";
import { reconcileLauncherSelection } from "@/composers/launcherTypeTransition";
import type {
  AreaTargetSpec,
  ElevationProvenance,
  LaunchModeSpec,
  LaunchSetupSpec,
  LaunchSiteSpec,
  SimulationScenarioDraft,
  MovingTargetSpec,
  NoneTargetSpec,
  StationaryTargetSpec,
  TargetSpec,
} from "@/types/simulationScenario";

// ---------------------------------------------------------------------------
// Per-sub-spec converters — explicit so a server schema addition surfaces
// here (Rule #24 forward-compat) rather than silently dropping the new
// field on rehydration.
//
// Strategy: every field name pair is enumerated. If the server has the
// camelCase form, use that; else fall back to the snake_case form (so
// the converter is symmetric — it accepts EITHER casing on input,
// which makes it robust against future TS-shape edits that flip a
// field's wire casing). Unknown typed-subspec keys are intentionally
// not claimed as preserved here; adding one is a schema/adapter change,
// not a silent pass-through.
// ---------------------------------------------------------------------------

/** camelCase OR snake_case scalar pick. */
function pick<T>(
  obj: Record<string, unknown>,
  camel: string,
  snake: string,
): T | undefined {
  if (camel in obj) return obj[camel] as T;
  if (snake in obj) return obj[snake] as T;
  return undefined;
}

function launchSiteFromRecord(
  src: Record<string, unknown> | null | undefined,
): LaunchSiteSpec | null {
  if (!src || typeof src !== "object") return null;
  const provenance = pick<Record<string, unknown> | null>(
    src,
    "elevationProvenance",
    "elevation_provenance",
  );
  return {
    country: pick<string | null>(src, "country", "country") ?? null,
    siteName: pick<string>(src, "siteName", "site_name") ?? "",
    lat_deg: pick<number>(src, "latDeg", "lat_deg") ?? 0,
    lon_deg: pick<number>(src, "lonDeg", "lon_deg") ?? 0,
    alt_m: pick<number>(src, "altM", "alt_m") ?? 0,
    ...groundLockFromRecord(src, provenance),
  };
}

function launchSetupFromRecord(
  src: Record<string, unknown> | null | undefined,
): LaunchSetupSpec | null {
  if (!src || typeof src !== "object") return null;
  // J-LAUNCH-ELEVATION-UNIFY (2026-06-12) — the field is now elevation_deg (°
  // from HORIZONTAL). A stale cached draft from before the unification stored
  // only the legacy attitude_deg (° from vertical); migrate it ONCE here
  // (elevation = 90 − attitude) so old localStorage is not misread. This is a
  // persistence-migration boundary, NOT a runtime converter.
  const elevation =
    pick<number>(src, "elevationDeg", "elevation_deg") ??
    (() => {
      const legacy = pick<number>(src, "attitudeDeg", "attitude_deg");
      return typeof legacy === "number" ? 90 - legacy : undefined;
    })();
  return {
    elevation_deg: elevation ?? 0,
    azimuth_mode:
      pick<"manual" | "target">(src, "azimuthMode", "azimuth_mode") ??
      "manual",
    azimuth_deg: pick<number>(src, "azimuthDeg", "azimuth_deg") ?? 0,
    window_start:
      pick<string | null>(src, "windowStart", "window_start") ?? null,
    window_end: pick<string | null>(src, "windowEnd", "window_end") ?? null,
  };
}

function launchModeFromRecord(
  src: Record<string, unknown> | null | undefined,
): LaunchModeSpec | null {
  if (!src || typeof src !== "object") return null;
  // The mode discriminator is single-word camelCase = snake_case identical.
  const mode = pick<"ground" | "air" | "ship">(src, "mode", "mode") ?? "ground";
  // Air-launch params (all snake on the TS side).
  const air = {
    carrier_altitude_m:
      pick<number>(src, "carrierAltitudeM", "carrier_altitude_m") ?? 0,
    carrier_speed_mps:
      pick<number>(src, "carrierSpeedMps", "carrier_speed_mps") ?? 0,
    carrier_heading_deg:
      pick<number>(src, "carrierHeadingDeg", "carrier_heading_deg") ?? 0,
    carrier_pitch_deg:
      pick<number>(src, "carrierPitchDeg", "carrier_pitch_deg") ?? 0,
    carrier_bank_deg:
      pick<number>(src, "carrierBankDeg", "carrier_bank_deg") ?? 0,
    release_pitch_offset_deg:
      pick<number>(src, "releasePitchOffsetDeg", "release_pitch_offset_deg") ??
      0,
    release_heading_offset_deg:
      pick<number>(
        src,
        "releaseHeadingOffsetDeg",
        "release_heading_offset_deg",
      ) ?? 0,
    release_separation_mps:
      pick<number>(src, "releaseSeparationMps", "release_separation_mps") ?? 0,
    drop_delay_s: pick<number>(src, "dropDelayS", "drop_delay_s") ?? 0,
  };
  // Ship-launch params (all snake on the TS side).
  const ship = {
    deck_altitude_m: pick<number>(src, "deckAltitudeM", "deck_altitude_m") ?? 0,
    vessel_heading_deg:
      pick<number>(src, "vesselHeadingDeg", "vessel_heading_deg") ?? 0,
    vessel_speed_mps:
      pick<number>(src, "vesselSpeedMps", "vessel_speed_mps") ?? 0,
    vessel_pitch_deg:
      pick<number>(src, "vesselPitchDeg", "vessel_pitch_deg") ?? 0,
    vessel_roll_deg: pick<number>(src, "vesselRollDeg", "vessel_roll_deg") ?? 0,
    canister_eject_velocity_mps:
      pick<number>(
        src,
        "canisterEjectVelocityMps",
        "canister_eject_velocity_mps",
      ) ?? 0,
    launcher_elevation_deg:
      pick<number>(src, "launcherElevationDeg", "launcher_elevation_deg") ?? 0,
    launcher_azimuth_deg:
      pick<number>(src, "launcherAzimuthDeg", "launcher_azimuth_deg") ?? 0,
  };
  // v2.1 launcher selector (snake on both sides — single word + bag).
  const launcherType = pick<LaunchModeSpec["launcher_type"]>(
    src,
    "launcherType",
    "launcher_type",
  );
  const launcherConfig = pick<Record<string, unknown>>(
    src,
    "launcherConfig",
    "launcher_config",
  );
  const candidate = {
    mode,
    ...air,
    ...ship,
    ...(launcherType !== undefined ? { launcher_type: launcherType } : {}),
    ...(launcherConfig !== undefined
      ? { launcher_config: launcherConfig }
      : {}),
  };
  // Rule #115: server records may predate atomic discriminator transitions.
  // Repair them at the adapter boundary before the store watcher can PATCH.
  return reconcileLauncherSelection(candidate);
}

// ── Target discriminator dispatchers ─────────────────────────────────────────

function elevationProvenanceFromRecord(
  src: Record<string, unknown> | null | undefined,
): ElevationProvenance | null {
  if (!src || typeof src !== "object") return null;
  const source = pick<string>(src, "source", "source");
  const sourceTile = pick<string>(src, "sourceTile", "source_tile");
  const sourceSha256 = pick<string>(src, "sourceSha256", "source_sha256");
  // Legacy records predating terrain provenance may carry null placeholders.
  // They cannot be promoted to an authoritative ground lock: downgrade them
  // to absolute altitude at the adapter boundary instead of fabricating source
  // identity that the backend's checksum revalidation will reject.
  if (
    !source ||
    !sourceTile ||
    !sourceSha256 ||
    !/^[0-9a-f]{64}$/i.test(sourceSha256)
  ) {
    return null;
  }
  return {
    source,
    sourceTile,
    sourceSha256,
    datum: "msl",
    resolutionArcsec:
      pick<number | null>(src, "resolutionArcsec", "resolution_arcsec") ?? null,
    resolutionM:
      pick<number | null>(src, "resolutionM", "resolution_m") ?? null,
    authoritative:
      pick<boolean>(src, "authoritative", "authoritative") ?? false,
    sampledLatDeg: pick<number>(src, "sampledLatDeg", "sampled_lat_deg") ?? 0,
    sampledLonDeg: pick<number>(src, "sampledLonDeg", "sampled_lon_deg") ?? 0,
    sampledHeightM:
      pick<number>(src, "sampledHeightM", "sampled_height_m") ?? 0,
    geoidUndulationM:
      pick<number | null>(src, "geoidUndulationM", "geoid_undulation_m") ??
      null,
    geoidSource:
      pick<string | null>(src, "geoidSource", "geoid_source") ?? null,
  };
}

function groundLockFromRecord(
  src: Record<string, unknown>,
  rawProvenance: Record<string, unknown> | null | undefined,
): {
  altitudeMode: "ground" | "absolute";
  elevationProvenance: ElevationProvenance | null;
} {
  const requestedMode =
    pick<"ground" | "absolute">(src, "altitudeMode", "altitude_mode") ??
    "absolute";
  const parsed = elevationProvenanceFromRecord(rawProvenance);
  return requestedMode === "ground" && parsed !== null
    ? { altitudeMode: "ground", elevationProvenance: parsed }
    : { altitudeMode: "absolute", elevationProvenance: null };
}

function stationaryFromRecord(
  src: Record<string, unknown>,
): StationaryTargetSpec {
  const provenance = pick<Record<string, unknown> | null>(
    src,
    "elevationProvenance",
    "elevation_provenance",
  );
  return {
    type: "stationary",
    lat_deg: pick<number>(src, "latDeg", "lat_deg") ?? 0,
    lon_deg: pick<number>(src, "lonDeg", "lon_deg") ?? 0,
    alt_m: pick<number>(src, "altM", "alt_m") ?? 0,
    ...groundLockFromRecord(src, provenance),
    facility: pick<string>(src, "facility", "facility") ?? "",
    radius_m: pick<number>(src, "radiusM", "radius_m") ?? 0,
    cep_m: pick<number>(src, "cepM", "cep_m") ?? 0,
    tot_s: pick<number | null>(src, "totS", "tot_s") ?? null,
  };
}

function movingFromRecord(src: Record<string, unknown>): MovingTargetSpec {
  const provenance = pick<Record<string, unknown> | null>(
    src,
    "elevationProvenance",
    "elevation_provenance",
  );
  return {
    type: "moving",
    vehicle:
      pick<MovingTargetSpec["vehicle"]>(src, "vehicle", "vehicle") ??
      "aircraft",
    initial_lat_deg: pick<number>(src, "initialLatDeg", "initial_lat_deg") ?? 0,
    initial_lon_deg: pick<number>(src, "initialLonDeg", "initial_lon_deg") ?? 0,
    initial_alt_m: pick<number>(src, "initialAltM", "initial_alt_m") ?? 0,
    ...groundLockFromRecord(src, provenance),
    speed_mps: pick<number>(src, "speedMps", "speed_mps") ?? 0,
    heading_deg: pick<number>(src, "headingDeg", "heading_deg") ?? 0,
    maneuverability_g:
      pick<number>(src, "maneuverabilityG", "maneuverability_g") ?? 0,
    maneuver_g: pick<number>(src, "maneuverG", "maneuver_g") ?? 0,
    maneuver_dir:
      pick<MovingTargetSpec["maneuver_dir"]>(
        src,
        "maneuverDir",
        "maneuver_dir",
      ) ?? "right",
    maneuver_kind:
      pick<MovingTargetSpec["maneuver_kind"]>(
        src,
        "maneuverKind",
        "maneuver_kind",
      ) ?? "constant",
    maneuver_freq_rad_s:
      pick<number>(src, "maneuverFreqRadS", "maneuver_freq_rad_s") ?? 0,
  };
}

function areaFromRecord(src: Record<string, unknown>): AreaTargetSpec {
  const provenance = pick<Record<string, unknown> | null>(
    src,
    "elevationProvenance",
    "elevation_provenance",
  );
  return {
    type: "area",
    shape: pick<AreaTargetSpec["shape"]>(src, "shape", "shape") ?? "circle",
    geometry: pick<number[]>(src, "geometry", "geometry") ?? [],
    centerAltM: pick<number>(src, "centerAltM", "center_alt_m"),
    ...groundLockFromRecord(src, provenance),
  };
}

function noneFromRecord(src: Record<string, unknown>): NoneTargetSpec {
  return {
    type: "none",
    testKind:
      pick<NoneTargetSpec["testKind"]>(src, "testKind", "test_kind") ?? "boost",
    measurementGoals:
      pick<string[]>(src, "measurementGoals", "measurement_goals") ?? [],
  };
}

function targetFromRecord(
  src: Record<string, unknown> | null | undefined,
): TargetSpec | null {
  if (!src || typeof src !== "object") return null;
  const type = pick<string>(src, "type", "type");
  switch (type) {
    case "stationary":
      return stationaryFromRecord(src);
    case "moving":
      return movingFromRecord(src);
    case "area":
      return areaFromRecord(src);
    case "none":
      return noneFromRecord(src);
    default:
      // Unknown discriminator: pass through as a structural null rather
      // than fabricating a typed shape. The wizard's Page 2.5 + the
      // backend's `_validate_target_shape` will catch the drift loudly.
      return null;
  }
}

type MissionTargetPose = NonNullable<SimulationScenarioDraft["targetPose"]>;
type Vector3 = [number, number, number];

function targetVector3FromRecord(
  value: unknown,
  field: string,
  fallback?: Vector3,
): Vector3 {
  if (value === undefined || value === null) {
    if (fallback !== undefined) return [...fallback];
    throw new Error(`Mission record targetPose.${field} is required`);
  }
  if (
    !Array.isArray(value) ||
    value.length !== 3 ||
    value.some(
      (component) =>
        typeof component !== "number" || !Number.isFinite(component),
    )
  ) {
    throw new Error(
      `Mission record targetPose.${field} must contain exactly three finite numbers`,
    );
  }
  return [value[0], value[1], value[2]];
}

/**
 * Restore the canonical launch-frame target saved by the backend.
 *
 * A catalog may also carry a geodetic map seed, but that seed is derived and
 * cannot replace the exact NED execution authority. Presence with malformed
 * content fails loudly; returning null is reserved for genuine absence.
 */
function targetPoseFromRecord(
  src: Record<string, unknown> | null | undefined,
): MissionTargetPose | null {
  if (src === null || src === undefined) return null;
  if (typeof src !== "object" || Array.isArray(src)) {
    throw new Error("Mission record targetPose must be an object");
  }

  const position = targetVector3FromRecord(
    pick<unknown>(src, "positionNed", "position_ned"),
    "position_ned",
  );
  const velocity = targetVector3FromRecord(
    pick<unknown>(src, "velocityNed", "velocity_ned"),
    "velocity_ned",
    [0, 0, 0],
  );
  const acceleration = targetVector3FromRecord(
    pick<unknown>(src, "accelerationNed", "acceleration_ned"),
    "acceleration_ned",
    [0, 0, 0],
  );
  const rawMoving = pick<unknown>(src, "moving", "moving");
  if (rawMoving !== undefined && typeof rawMoving !== "boolean") {
    throw new Error("Mission record targetPose.moving must be boolean");
  }
  const moving =
    typeof rawMoving === "boolean"
      ? rawMoving
      : velocity.some((component) => component !== 0) ||
        acceleration.some((component) => component !== 0);

  const rawManeuverKind = pick<unknown>(src, "maneuverKind", "maneuver_kind");
  if (
    rawManeuverKind !== undefined &&
    rawManeuverKind !== "constant" &&
    rawManeuverKind !== "weave" &&
    rawManeuverKind !== "vertical_s"
  ) {
    throw new Error(
      "Mission record targetPose.maneuver_kind must be constant, weave, or vertical_s",
    );
  }
  const rawManeuverFrequency = pick<unknown>(
    src,
    "maneuverFreqRadS",
    "maneuver_freq_rad_s",
  );
  if (
    rawManeuverFrequency !== undefined &&
    (typeof rawManeuverFrequency !== "number" ||
      !Number.isFinite(rawManeuverFrequency))
  ) {
    throw new Error(
      "Mission record targetPose.maneuver_freq_rad_s must be finite",
    );
  }

  return {
    position_ned: position,
    velocity_ned: velocity,
    acceleration_ned: acceleration,
    moving,
    ...(rawManeuverKind !== undefined
      ? { maneuver_kind: rawManeuverKind }
      : {}),
    ...(rawManeuverFrequency !== undefined
      ? { maneuver_freq_rad_s: rawManeuverFrequency }
      : {}),
  };
}

// ---------------------------------------------------------------------------
// Top-level converter
// ---------------------------------------------------------------------------

/**
 * Convert a server-side ``SimulationScenarioRecord.draft`` (wire camelCase nested
 * keys) into the canonical wizard ``SimulationScenarioDraft`` (snake_case nested
 * keys inside the four typed sub-specs).
 *
 * Pure: no store access, no side effects, deterministic for the same
 * input (Rule #20). Symmetric: accepts EITHER casing on input so the
 * future tooling that flips a field's wire casing doesn't break this
 * converter.
 *
 * The four ``Dict[str, Any]`` slots (``trajectory``, ``environment``,
 * ``constraints``, ``success``) pass through untouched — they're
 * operator-typed payloads where re-keying could change semantics
 * (Rule #79 opaque-field discipline).
 *
 * Unknown ``record.draft`` (null / undefined / non-object) returns
 * ``freshSimulationScenarioDraft()`` so the caller never has to null-check.
 */
export function missionRecordToDraft(
  record: { draft?: unknown; signedAt?: string | null } | null | undefined,
): SimulationScenarioDraft {
  const src =
    record &&
    typeof record === "object" &&
    "draft" in record &&
    record.draft &&
    typeof record.draft === "object"
      ? (record.draft as Record<string, unknown>)
      : null;
  if (src === null) return freshSimulationScenarioDraft();

  // Top-level fields are camelCase on BOTH sides → carry verbatim with
  // a freshSimulationScenarioDraft() floor so missing keys land at canonical
  // defaults instead of TypeScript-undefined.
  const fresh = freshSimulationScenarioDraft();
  const targetSelection = reconcileTargetSelection({
    targetType:
      (src.targetType as SimulationScenarioDraft["targetType"] | undefined) ??
      fresh.targetType,
    target: targetFromRecord(
      src.target as Record<string, unknown> | null | undefined,
    ),
  });
  return {
    missionType:
      (src.missionType as SimulationScenarioDraft["missionType"]) ?? fresh.missionType,
    // J-R7.RULE75.MISSIONS — top-level camelCase (matches snake_case
    // on the Python side via the alias generator). null on legacy or
    // unsigned drafts.
    vehicleId: (src.vehicleId as SimulationScenarioDraft["vehicleId"]) ?? fresh.vehicleId,
    launchSite: launchSiteFromRecord(
      src.launchSite as Record<string, unknown> | null | undefined,
    ),
    launchMode: launchModeFromRecord(
      src.launchMode as Record<string, unknown> | null | undefined,
    ),
    launchSetup: launchSetupFromRecord(
      src.launchSetup as Record<string, unknown> | null | undefined,
    ),
    ...targetSelection,
    // Rule #117 — the server persists the catalog's exact launch-frame target
    // as targetPose. Keep it authoritative across reload; the coexisting
    // geodetic target is a derived map seed and must not replace these bytes.
    targetPose: targetPoseFromRecord(
      pick<Record<string, unknown> | null>(src, "targetPose", "target_pose"),
    ),
    // GEODETIC_TARGET_ECEF_MASTER_PLAN §5.1 — Earth model. camelCase on both
    // sides. An unsigned legacy record adopts the current ECEF system default.
    // A sealed legacy artifact keeps its historical flat-NED meaning so the UI
    // never relabels old signed evidence as if it flew with round-earth physics.
    integrationFrame:
      (src.integrationFrame as SimulationScenarioDraft["integrationFrame"] | undefined) ??
      (record?.signedAt ? "flat_ned" : fresh.integrationFrame),
    // Dict[str, Any] slots — pass through verbatim (Rule #79 — opaque
    // fields preserve operator-authored casing). null + missing both
    // map to null so the wizard pages see the canonical "absent"
    // sentinel.
    trajectory: (src.trajectory as SimulationScenarioDraft["trajectory"]) ?? null,
    environment: (src.environment as SimulationScenarioDraft["environment"]) ?? null,
    constraints: (src.constraints as SimulationScenarioDraft["constraints"]) ?? null,
    success: (src.success as SimulationScenarioDraft["success"]) ?? null,
    // Authoring metadata: camelCase on both sides + nullable.
    createdAt: (src.createdAt as string | null) ?? null,
    visitedPages:
      (src.visitedPages as SimulationScenarioDraft["visitedPages"] | undefined) ??
      fresh.visitedPages,
    autoVisitedVia:
      (src.autoVisitedVia as SimulationScenarioDraft["autoVisitedVia"] | undefined) ??
      fresh.autoVisitedVia,
    lastEditedAt: (src.lastEditedAt as string | null) ?? null,
  };
}
