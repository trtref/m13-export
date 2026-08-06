/**
 * Wire `VehicleRecord.draft` -> wizard `VehicleDraft` adapter.
 *
 * The vehicle backend serializes nested `_AliasModel` fields with
 * Pydantic aliases (`frame.diameterM`, `massProperties.wet.massKg`,
 * `stages[].lengthM`, ...). The Stage-1 Vue draft still reads several
 * physics sub-specs in snake_case (`diameter_m`, `mass_kg`, `length_m`).
 *
 * A raw `draft.value = response.draft` therefore creates a split-brain
 * object: the UI baseline has snake keys, the reloaded server snapshot has
 * camel keys, and the Sandbox diff reports phantom modifications such as
 * `<unset> -> 0.13`. This adapter is the single rehydration boundary.
 */
import {
  buildDefaultAerodynamics,
  buildDefaultThermal,
  freshVehicleDraft,
  makeFreshStage,
  PHYSICS_LINEAGE_KINDS,
  VEHICLE_AUTHORING_PAGE_SLUGS,
} from "@/types/vehicle";
import type {
  AerodynamicsSpec,
  AeroTableOverride,
  AeroTableOverrideKind,
  CanardGeomSpec,
  FrameSpec,
  MassPropertiesSpec,
  PhysicsLineage,
  PhysicsLineageKind,
  StageSpec,
  ThermalSpec,
  VehicleAuthoringPageSlug,
  VehicleDraft,
  WingSetSpec,
} from "@/types/vehicle";
import type { StagePreviewInput } from "@/api/propulsionPreview";

type UnknownRecord = Record<string, unknown>;

const AERO_TABLE_OVERRIDE_KINDS = new Set<AeroTableOverrideKind>([
  "damping_coeffs",
  "roll_aero",
  "ca_3d_motor_on",
  "ca_3d_motor_off",
  "fin_deflection",
]);

function asRecord(value: unknown): UnknownRecord | null {
  return value !== null && typeof value === "object"
    ? (value as UnknownRecord)
    : null;
}

function pick<T>(
  obj: UnknownRecord,
  camel: string,
  snake: string = camel,
): T | undefined {
  if (Object.prototype.hasOwnProperty.call(obj, camel)) return obj[camel] as T;
  if (Object.prototype.hasOwnProperty.call(obj, snake)) return obj[snake] as T;
  return undefined;
}

function hasEither(obj: UnknownRecord, camel: string, snake: string = camel) {
  return (
    Object.prototype.hasOwnProperty.call(obj, camel) ||
    Object.prototype.hasOwnProperty.call(obj, snake)
  );
}

const VEHICLE_AUTHORING_PAGE_SET = new Set<string>(VEHICLE_AUTHORING_PAGE_SLUGS);

function visitedPagesFromRecord(value: unknown): VehicleAuthoringPageSlug[] | null {
  if (!Array.isArray(value)) return null;
  const out = value.filter(
    (slug): slug is VehicleAuthoringPageSlug =>
      typeof slug === "string" && VEHICLE_AUTHORING_PAGE_SET.has(slug),
  );
  return Array.from(new Set(out)).sort() as VehicleAuthoringPageSlug[];
}

function tuple3(
  value: unknown,
  fallback: [number, number, number] = [0, 0, 0],
) {
  if (!Array.isArray(value)) return fallback;
  return [
    Number(value[0] ?? fallback[0]),
    Number(value[1] ?? fallback[1]),
    Number(value[2] ?? fallback[2]),
  ] as [number, number, number];
}

function wingSetFromRecord(src: unknown): WingSetSpec | null {
  const obj = asRecord(src);
  if (!obj) return src === null ? null : null;
  return {
    count: pick<number>(obj, "count") ?? 2,
    root_chord_m: pick<number>(obj, "rootChordM", "root_chord_m") ?? 0,
    tip_chord_m: pick<number>(obj, "tipChordM", "tip_chord_m") ?? 0,
    span_m: pick<number>(obj, "spanM", "span_m") ?? 0,
    sweep_deg: pick<number>(obj, "sweepDeg", "sweep_deg") ?? 0,
    position_from_nose_m:
      pick<number>(obj, "positionFromNoseM", "position_from_nose_m") ?? 0,
    incidence_deg: pick<number>(obj, "incidenceDeg", "incidence_deg") ?? 0,
    aero_active: pick<boolean>(obj, "aeroActive", "aero_active") ?? true,
  };
}

function frameFromRecord(src: unknown): FrameSpec | null {
  const obj = asRecord(src);
  if (!obj) return null;
  const wing = pick<unknown>(obj, "wingSet", "wing_set");
  const wingRemoved =
    pick<boolean>(obj, "wingRemoved", "wing_removed") === true ? true : null;
  return {
    length_m: pick<number>(obj, "lengthM", "length_m") ?? 0,
    diameter_m: pick<number>(obj, "diameterM", "diameter_m") ?? 0,
    finenessRatio: pick<number>(obj, "finenessRatio", "fineness_ratio") ?? 0,
    wallThicknessMm:
      pick<number>(obj, "wallThicknessMm", "wall_thickness_mm") ?? 0,
    // A removal tombstone outranks stale geometry in old browser snapshots.
    // The backend rejects this mixed state; hydration repairs it before the
    // draft becomes observable or can be autosaved.
    wingSet:
      wingRemoved === true
        ? null
        : wing === undefined
          ? undefined
          : wingSetFromRecord(wing),
    wingRemoved,
  };
}

function massAnchorFromRecord(src: unknown): MassPropertiesSpec["wet"] {
  const obj = asRecord(src) ?? {};
  return {
    mass_kg: pick<number>(obj, "massKg", "mass_kg") ?? 0,
    cg_x_m: pick<number>(obj, "cgXM", "cg_x_m") ?? 0,
    inertia_kgm2: tuple3(pick<unknown>(obj, "inertiaKgm2", "inertia_kgm2")),
  };
}

function massPropertiesFromRecord(src: unknown): MassPropertiesSpec | null {
  const obj = asRecord(src);
  if (!obj) return null;
  return {
    wet: massAnchorFromRecord(pick<unknown>(obj, "wet")),
    dry: massAnchorFromRecord(pick<unknown>(obj, "dry")),
  };
}

function canardGeomFromRecord(src: unknown): CanardGeomSpec | null {
  const obj = asRecord(src);
  if (!obj) return null;
  return {
    root_chord_m: pick<number>(obj, "rootChordM", "root_chord_m") ?? 0,
    tip_chord_m: pick<number>(obj, "tipChordM", "tip_chord_m") ?? 0,
    span_m: pick<number>(obj, "spanM", "span_m") ?? 0,
    sweep_deg: pick<number>(obj, "sweepDeg", "sweep_deg") ?? 0,
    thickness_m: pick<number>(obj, "thicknessM", "thickness_m") ?? 0,
    position_from_tail_m:
      pick<number>(obj, "positionFromTailM", "position_from_tail_m") ?? 0,
  };
}

function aeroTableOverridesFromRecord(src: unknown): AeroTableOverride[] | null {
  if (!Array.isArray(src)) return null;
  const tables: AeroTableOverride[] = [];
  for (const item of src) {
    const obj = asRecord(item);
    if (!obj) continue;
    const kind = pick<string>(obj, "kind");
    if (!AERO_TABLE_OVERRIDE_KINDS.has(kind as AeroTableOverrideKind)) {
      continue;
    }
    const rawHeader = pick<unknown>(obj, "header");
    const rawRows = pick<unknown>(obj, "rows");
    if (!Array.isArray(rawHeader) || !Array.isArray(rawRows)) continue;
    const header = rawHeader.map((cell) => String(cell).trim());
    if (header.length < 2 || header.some((cell) => cell.length === 0)) continue;
    const rows: number[][] = [];
    for (const rawRow of rawRows) {
      if (!Array.isArray(rawRow) || rawRow.length !== header.length) {
        rows.length = 0;
        break;
      }
      const row = rawRow.map((cell) => Number(cell));
      if (row.some((cell) => !Number.isFinite(cell))) {
        rows.length = 0;
        break;
      }
      rows.push(row);
    }
    if (rows.length === 0) continue;
    tables.push({
      kind: kind as AeroTableOverrideKind,
      header,
      rows,
      sourceFilename:
        pick<string | null>(obj, "sourceFilename", "source_filename") ?? null,
    });
  }
  return tables.length > 0 ? tables : null;
}

function aerodynamicsFromRecord(
  src: unknown,
): Required<AerodynamicsSpec> | null {
  const obj = asRecord(src);
  if (!obj) return null;
  const defaults = buildDefaultAerodynamics();
  return {
    preset: pick<AerodynamicsSpec["preset"]>(obj, "preset") ?? defaults.preset,
    csvFilename:
      pick<string | null>(obj, "csvFilename", "csv_filename") ??
      defaults.csvFilename,
    csvGrid:
      pick<AerodynamicsSpec["csvGrid"]>(obj, "csvGrid", "csv_grid") ??
      defaults.csvGrid,
    aeroTableOverrides:
      aeroTableOverridesFromRecord(
        pick<unknown>(obj, "aeroTableOverrides", "aero_table_overrides"),
      ) ?? defaults.aeroTableOverrides,
    dampingUnits:
      pick<AerodynamicsSpec["dampingUnits"]>(
        obj,
        "dampingUnits",
        "damping_units",
      ) ?? defaults.dampingUnits,
    caMultiplier:
      pick<number>(obj, "caMultiplier", "ca_multiplier") ??
      defaults.caMultiplier,
    referenceDiameterM:
      pick<number | null>(
        obj,
        "referenceDiameterM",
        "reference_diameter_m",
      ) ?? defaults.referenceDiameterM,
    referenceAreaM2:
      pick<number | null>(obj, "referenceAreaM2", "reference_area_m2") ??
      defaults.referenceAreaM2,
    sideslipAnglePolicy:
      pick<AerodynamicsSpec["sideslipAnglePolicy"]>(
        obj,
        "sideslipAnglePolicy",
        "sideslip_angle_policy",
      ) ?? defaults.sideslipAnglePolicy,
    caAnglePolicy:
      pick<AerodynamicsSpec["caAnglePolicy"]>(
        obj,
        "caAnglePolicy",
        "ca_angle_policy",
      ) ?? defaults.caAnglePolicy,
    enableHighMachCorrections:
      pick<boolean>(
        obj,
        "enableHighMachCorrections",
        "enable_high_mach_corrections",
      ) ?? defaults.enableHighMachCorrections,
    highMachConeHalfAngleDeg:
      pick<number>(
        obj,
        "highMachConeHalfAngleDeg",
        "high_mach_cone_half_angle_deg",
      ) ?? defaults.highMachConeHalfAngleDeg,
    stabilizationMode:
      pick<AerodynamicsSpec["stabilizationMode"]>(
        obj,
        "stabilizationMode",
        "stabilization_mode",
      ) ?? defaults.stabilizationMode,
    initialSpinRateRadS:
      pick<number>(obj, "initialSpinRateRadS", "initial_spin_rate_rad_s") ??
      defaults.initialSpinRateRadS,
    spinBodyDiameterM:
      pick<number>(obj, "spinBodyDiameterM", "spin_body_diameter_m") ??
      defaults.spinBodyDiameterM,
    spinMagnusCoefficient:
      pick<number>(obj, "spinMagnusCoefficient", "spin_magnus_coefficient") ??
      defaults.spinMagnusCoefficient,
    spinRollingDampingCoefficient:
      pick<number>(
        obj,
        "spinRollingDampingCoefficient",
        "spin_rolling_damping_coefficient",
      ) ?? defaults.spinRollingDampingCoefficient,
  };
}

function thermalFromRecord(src: unknown): ThermalSpec | null {
  const obj = asRecord(src);
  if (!obj) return null;
  const defaults = buildDefaultThermal();
  return {
    enableAblation:
      pick<boolean>(obj, "enableAblation", "enable_ablation") ??
      defaults.enableAblation,
    ablationMaterial:
      pick<ThermalSpec["ablationMaterial"]>(
        obj,
        "ablationMaterial",
        "ablation_material",
      ) ?? defaults.ablationMaterial,
    tpsThicknessMm:
      pick<number>(obj, "tpsThicknessMm", "tps_thickness_mm") ??
      defaults.tpsThicknessMm,
    noseRadiusM:
      pick<number>(obj, "noseRadiusM", "nose_radius_m") ?? defaults.noseRadiusM,
  };
}

function stageFromRecord(src: unknown, fallbackIndex: number): StageSpec {
  const obj = asRecord(src) ?? {};
  const defaults = makeFreshStage(fallbackIndex);
  const stage: StageSpec = {
    index: pick<number>(obj, "index") ?? defaults.index,
    name: pick<string>(obj, "name") ?? defaults.name,
    finConfig:
      pick<StageSpec["finConfig"]>(obj, "finConfig", "fin_config") ??
      defaults.finConfig,
    finCount: pick<number>(obj, "finCount", "fin_count") ?? defaults.finCount,
    finLocation:
      pick<StageSpec["finLocation"]>(obj, "finLocation", "fin_location") ??
      defaults.finLocation,
    // Physical continuity identity for a fin set shared by sequential
    // configuration snapshots.  Dropping this field on the server-record
    // rehydrate path made an untouched catalog fork look different from the
    // YAML-derived baseline and forced a full stages_override.
    finSetId: hasEither(obj, "finSetId", "fin_set_id")
      ? (pick<string | null>(obj, "finSetId", "fin_set_id") ?? null)
      : defaults.finSetId,
    separationDevice: (() => {
      const raw = asRecord(
        pick<unknown>(obj, "separationDevice", "separation_device"),
      );
      if (!raw) return null;
      const numberField = (camel: string, snake: string): number =>
        Number(pick<unknown>(raw, camel, snake));
      return {
        enabled: pick<boolean>(raw, "enabled") ?? true,
        thrusterCount: numberField("thrusterCount", "thruster_count"),
        forcePerThrusterN: numberField(
          "forcePerThrusterN",
          "force_per_thruster_n",
        ),
        durationS: numberField("durationS", "duration_s"),
        axialCantDeg: numberField("axialCantDeg", "axial_cant_deg"),
        ringStationFromNoseM: numberField(
          "ringStationFromNoseM",
          "ring_station_from_nose_m",
        ),
        ringRadiusM: numberField("ringRadiusM", "ring_radius_m"),
        clockingOffsetDeg: numberField(
          "clockingOffsetDeg",
          "clocking_offset_deg",
        ),
      };
    })(),
    canardGeom: hasEither(obj, "canardGeom", "canard_geom")
      ? canardGeomFromRecord(pick<unknown>(obj, "canardGeom", "canard_geom"))
      : null,
    propulsion: hasEither(obj, "propulsion")
      ? (pick<StagePreviewInput | null>(obj, "propulsion") ?? null)
      : null,
    massProperties: hasEither(obj, "massProperties", "mass_properties")
      ? massPropertiesFromRecord(
          pick<unknown>(obj, "massProperties", "mass_properties"),
        )
      : null,
    aerodynamics: hasEither(obj, "aerodynamics")
      ? aerodynamicsFromRecord(pick<unknown>(obj, "aerodynamics"))
      : null,
    thermal: hasEither(obj, "thermal")
      ? thermalFromRecord(pick<unknown>(obj, "thermal"))
      : null,
    length_m: hasEither(obj, "lengthM", "length_m")
      ? (pick<number | null>(obj, "lengthM", "length_m") ?? null)
      : null,
  };

  if (hasEither(obj, "role")) {
    stage.role = pick<StageSpec["role"]>(obj, "role") ?? null;
  }
  if (hasEither(obj, "separationMode", "separation_mode")) {
    stage.separationMode =
      pick<StageSpec["separationMode"]>(
        obj,
        "separationMode",
        "separation_mode",
      ) ?? null;
  }
  return stage;
}

/**
 * J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — derive `PhysicsLineage`
 * from a server / localStorage record.
 *
 * Order of precedence:
 *   1. An explicit `physicsLineage` block on the record — believe it
 *      when it is internally consistent (post-plan records always carry one).
 *   2. Legacy fallback for records that pre-date this plan:
 *      `source==='clone' + cloneSource non-null` → `library-clone`
 *      (preserves the only honest inference from the old shape).
 *      Anything else → `scratch`.
 *
 * NEVER infers `'family-default'` from a legacy record. That requires
 * the explicit `physicsLineage` signal — without it we cannot tell
 * apart a real catalog clone from a `buildPatchFromSpec` poisoning, so
 * we conservatively call it scratch and let the operator re-pick the
 * family if they want a fresh seed. (The v3→v4 localStorage migration
 * in useVehicleStore.ts handles the poisoned-shape rescue separately.)
 */
function physicsLineageFromRecord(
  obj: UnknownRecord,
  fallbackRecordedAt: string,
): PhysicsLineage {
  const source = pick<string>(obj, "source") ?? null;
  const cloneSource =
    pick<string | null>(obj, "cloneSource", "clone_source") ?? null;
  if (hasEither(obj, "physicsLineage", "physics_lineage")) {
    const raw = asRecord(pick<unknown>(obj, "physicsLineage", "physics_lineage"));
    if (raw) {
      const kindRaw = pick<unknown>(raw, "kind");
      const kind: PhysicsLineageKind = PHYSICS_LINEAGE_KINDS.includes(
        kindRaw as PhysicsLineageKind,
      )
        ? (kindRaw as PhysicsLineageKind)
        : "scratch";
      const representativeId =
        pick<string | null>(raw, "representativeId", "representative_id") ??
        null;
      const recordedAt =
        pick<string>(raw, "recordedAt", "recorded_at") ?? fallbackRecordedAt;
      if (kind === "scratch" && source === "clone" && cloneSource) {
        return {
          kind: "library-clone",
          representativeId: cloneSource,
          recordedAt,
        };
      }
      return {
        kind,
        representativeId: kind === "scratch" ? null : representativeId,
        recordedAt,
      };
    }
  }
  // Legacy fallback — derive from source+cloneSource pair only.
  if (source === "clone" && cloneSource) {
    return {
      kind: "library-clone",
      representativeId: cloneSource,
      recordedAt: fallbackRecordedAt,
    };
  }
  return {
    kind: "scratch",
    representativeId: null,
    recordedAt: fallbackRecordedAt,
  };
}

export function vehicleRecordToDraft(recordOrDraft: unknown): VehicleDraft {
  const record = asRecord(recordOrDraft);
  const src =
    record && Object.prototype.hasOwnProperty.call(record, "draft")
      ? asRecord(record.draft)
      : record;
  const obj = src ?? {};
  const base = freshVehicleDraft();
  const stagesRaw = pick<unknown>(obj, "stages");

  const draft: VehicleDraft = {
    ...base,
    name: pick<string>(obj, "name") ?? base.name,
    family: pick<VehicleDraft["family"]>(obj, "family") ?? base.family,
    source: pick<VehicleDraft["source"]>(obj, "source") ?? base.source,
    cloneSource:
      pick<string | null>(obj, "cloneSource", "clone_source") ??
      base.cloneSource,
    // J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — explicit-field-first;
    // legacy records fall back to `source+cloneSource` inference. See
    // `physicsLineageFromRecord` above.
    physicsLineage: physicsLineageFromRecord(obj, base.physicsLineage.recordedAt),
    missionClass:
      pick<VehicleDraft["missionClass"]>(
        obj,
        "missionClass",
        "mission_class",
      ) ?? base.missionClass,
    frame: hasEither(obj, "frame")
      ? frameFromRecord(pick<unknown>(obj, "frame"))
      : null,
    stages: Array.isArray(stagesRaw)
      ? stagesRaw.map((stage, index) => stageFromRecord(stage, index + 1))
      : base.stages,
    stageMassSemantics:
      pick<VehicleDraft["stageMassSemantics"]>(
        obj,
        "stageMassSemantics",
        "stage_mass_semantics",
      ) ?? base.stageMassSemantics,
    components:
      pick<VehicleDraft["components"]>(obj, "components") ?? base.components,
    pyrotechnics:
      pick<VehicleDraft["pyrotechnics"]>(obj, "pyrotechnics") ??
      base.pyrotechnics,
    seekerConfig:
      pick<VehicleDraft["seekerConfig"]>(
        obj,
        "seekerConfig",
        "seeker_config",
      ) ?? base.seekerConfig,
    payloadMassKg:
      pick<number | null>(obj, "payloadMassKg", "payload_mass_kg") ??
      base.payloadMassKg,
    massProperties: hasEither(obj, "massProperties", "mass_properties")
      ? massPropertiesFromRecord(
          pick<unknown>(obj, "massProperties", "mass_properties"),
        )
      : base.massProperties,
    aerodynamics: hasEither(obj, "aerodynamics")
      ? aerodynamicsFromRecord(pick<unknown>(obj, "aerodynamics"))
      : base.aerodynamics,
    thermal: hasEither(obj, "thermal")
      ? thermalFromRecord(pick<unknown>(obj, "thermal"))
      : base.thermal,
    visitedPages:
      visitedPagesFromRecord(pick<unknown>(obj, "visitedPages", "visited_pages")) ??
      base.visitedPages,
    createdAt:
      pick<string | null>(obj, "createdAt", "created_at") ?? base.createdAt,
    lastEditedAt:
      pick<string | null>(obj, "lastEditedAt", "last_edited_at") ??
      base.lastEditedAt,
  };

  if (hasEither(obj, "cgAuthored", "cg_authored")) {
    draft.cgAuthored = pick<boolean>(obj, "cgAuthored", "cg_authored") ?? false;
  }
  return draft;
}
