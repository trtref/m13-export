/**
 * Vehicle draft — the in-progress `vehicle.yaml` artifact built across
 * Stage 1's 9-page wizard (DESIGN_VISION §3.1).
 *
 * Each page mutates a slice of this draft; the final Page 1.9 (Review)
 * serializes it to YAML and saves it to `data/rocket_models/<name>/`.
 */

// ── Sub-types ────────────────────────────────────────────────────────────────

// Plain enums (VehicleSource, FinConfig, FinLocation, AeroPreset,
// StageRole, StageSeparationMode) come from
// shared/schemas/enums/vehicle.yaml via tools/enum_codegen.py.
// FrameMaterial enum was REMOVED 2026-05-12 — vaporware cleanup, no consumer
// in the simulator (aero/mass/thermal/structural) actually read it.
import type {
  VehicleSource as _VehicleSource,
  FinConfig as _FinConfig,
  FinLocation as _FinLocation,
  AeroPreset as _AeroPreset,
  StageRole as _StageRole,
  StageSeparationMode as _StageSeparationMode,
} from './enums/vehicle.generated'
import { DEFAULT_ENABLE_HIGH_MACH_CORRECTIONS } from './highMachPolicy.generated'
export type VehicleSource = _VehicleSource
export type FinConfig = _FinConfig
export type FinLocation = _FinLocation
export type AeroPreset = _AeroPreset
export type StageRole = _StageRole
export type StageSeparationMode = _StageSeparationMode
export {
  VEHICLE_SOURCES,
  FIN_CONFIGS,
  FIN_LOCATIONS,
  FINLOCATION_META,
  AERO_PRESETS,
  STAGE_ROLES,
  STAGEROLE_META,
  STAGE_SEPARATION_MODES,
  STAGESEPARATIONMODE_META,
} from './enums/vehicle.generated'

// VehicleFamily and MissionClass are derived from the canonical taxonomy
// (shared/schemas/vehicle_taxonomy.yaml) via tools/taxonomy_codegen.py.
// The UI MUST import types from that generated module so drift is impossible.
// See SR-DSN-TAXONOMY-001..003 and docs/system/UNIVERSAL_SCHEMA_V2.md.
import type {
  CanonicalFamily,
  DisplayGroup as _DisplayGroup,
  MissionClass as _MissionClass,
} from './vehicle_taxonomy.generated'
export type VehicleFamily = CanonicalFamily
export type DisplayGroup = _DisplayGroup
export type MissionClass = _MissionClass
export {
  CANONICAL_FAMILIES,
  DISPLAY_GROUPS,
  MISSION_CLASSES,
  FAMILY_META,
  GROUP_META,
  CLASS_META,
  FAMILIES_BY_GROUP,
} from './vehicle_taxonomy.generated'

export interface FrameSpec {
  length_m: number
  diameter_m: number
  /** Derived: `length / diameter`. */
  finenessRatio: number
  /** Wall thickness, mm. */
  wallThicknessMm: number
  /**
   * WING_LIFTING_SURFACE_MODELING_PLAN.md — optional fixed lifting surface
   * (a WING, the lift analogue of the control fin). Geometry means replace;
   * null without a tombstone means inherit the catalog for compatibility.
   * Pure snake_case mirrors the catalog `geometry.wing_set` + Pydantic.
   */
  wingSet?: WingSetSpec | null
  /**
   * Explicit deletion tombstone. Only `true` is meaningful; null/undefined
   * preserves historical "inherit catalog" drafts. It is always changed
   * atomically with `wingSet` through `frameWingPatch`.
   */
  wingRemoved?: true | null
}

/**
 * Fixed lifting surface (wing) geometry. Pure snake_case, mirrors
 * `jihad::design::WingSetGeom`, the catalog `geometry.wing_set` and the
 * Pydantic `WingSetSpec`. Derived area / aspect ratio / MAC are COMPUTED
 * (Rule #37), never stored here.
 */
export interface WingSetSpec {
  /** Number of wing panels (2 = one pair). */
  count: number
  /** Root chord (Cr), m. */
  root_chord_m: number
  /** Tip chord (Ct), m. */
  tip_chord_m: number
  /** Full tip-to-tip span of one pair (b), m. */
  span_m: number
  /** Quarter-chord sweep angle (Lambda), deg. */
  sweep_deg: number
  /** Axial position of the root leading edge from the nose tip, m. */
  position_from_nose_m: number
  /** Fixed wing incidence, deg (reserved). */
  incidence_deg: number
  /**
   * J-WING-AERO-TOGGLE — whether the wing's aerodynamic effect is ADDED by the
   * lifting-surface model (`true`, default) or the wing is SHAPE-ONLY
   * (`false`). Shape-only is for rockets whose base aero deck (ANSYS/CFD CSV)
   * ALREADY includes the wing: injecting the model-wing on top double-counts
   * it. Shape-only keeps the wing in the 3-D geometry but skips the runtime
   * aero increment. Optional so pre-existing drafts round-trip as active
   * (bit-exact, Rule #20). Mirrors the Pydantic `WingSetSpec.aero_active`.
   */
  aero_active?: boolean
}

/**
 * A sensible starting wing for the Stage-1 authoring panel — a modest
 * mid-body trapezoidal pair. Sized relative to the frame so a fresh wing is
 * physically plausible (~40% body length root chord, ~1.8× diameter span).
 */
export function freshWingSet(frame: FrameSpec): WingSetSpec {
  const d = Math.max(0.05, frame.diameter_m || 0.2)
  const L = Math.max(0.1, frame.length_m || 1.0)
  const root = Math.min(0.4 * L, 6 * d)
  return {
    count: 2,
    root_chord_m: Number(root.toFixed(3)),
    tip_chord_m: Number((root * 0.5).toFixed(3)),
    span_m: Number((1.8 * d).toFixed(3)),
    sweep_deg: 25,
    position_from_nose_m: Number((0.5 * L).toFixed(3)),
    incidence_deg: 0,
    // J-WING-AERO-TOGGLE — a freshly authored wing contributes aero by default
    // (the base deck is wingless). Set false only for a wing already baked into
    // the base CSV (shape-only, avoids double-count).
    aero_active: true,
  }
}

/** Atomic three-state wing transition for authoring and persistence. */
export function frameWingPatch(
  wing: WingSetSpec | null,
): Pick<FrameSpec, 'wingSet' | 'wingRemoved'> {
  return wing === null
    ? { wingSet: null, wingRemoved: true }
    : { wingSet: wing, wingRemoved: null }
}

// J-R3.7.4 — Per-stage propulsion spec captured from the
// `PropulsionComposerPane` (kind = solid / liquid / hybrid + masses +
// per-kind sub-spec). Mirror of `propulsionPreview.StagePreviewInput`
// — re-exported here so the vehicle draft owns the canonical copy.
//
// The composer drives the live ΔV preview against
// `/api/propulsion/preview`; the wizard's "Run Simulation" path then
// translates this into `RunRequest.propulsion_override` via
// `lib/propulsionOverride.ts::composerStageToOverride`, so the
// trajectory at `/api/runs` honours the same engine spec.
//
// `null` / `undefined` on a stage ⇒ the run uses the preset's legacy
// solid CSV thrust curve (bit-exact pre-R3.7.4 behaviour).
//
// @req SR-PROP-WIRE-001 SR-PROP-WIRE-002
export type { StagePreviewInput as StagePropulsionSpec } from '@/api/propulsionPreview'
import type { StagePreviewInput } from '@/api/propulsionPreview'

// J-R11.8.4-FOLLOWUP / J-ARCH-SEEKER-MOVE — historical serialized seeker slot.
// Seeker authoring and execution authority live exclusively in Stage 3.3b
// (`Page33bSeeker.vue` → `gnc.draft.seeker`). This field remains in the draft
// only so historical signed records can be read/exported without changing their
// content shape; no run builder consumes it.
//
// @req SR-SEE-WIRE-001 SR-SEE-WIRE-002 SR-R11.8.4-FOLLOWUP-001
import type { SeekerOverrideRequest } from '@/api/sim'

export interface SeparationDeviceSpec {
  enabled: boolean
  thrusterCount: number
  forcePerThrusterN: number
  durationS: number
  axialCantDeg: number
  ringStationFromNoseM: number
  ringRadiusM: number
  clockingOffsetDeg: number
}

export interface StageSpec {
  /** 1-based: 1 is the booster, 2+ are sustainers. */
  index: number
  name: string
  /** X (45°) or + (axis-aligned) layout. */
  finConfig: FinConfig
  finCount: number
  /**
   * Where control fins are mounted: tail-only (passive aft CP),
   * canard (forward control surfaces), or both (tail + canard for
   * blended-allocation guidance). Drives Barrowman CP and §1.6 / §5.4
   * coupling rules in `ROCKET_ENGINEERING_GAPS.md`.
   *
   * Defaults to `tail` for backwards compatibility with existing drafts.
   */
  finLocation: FinLocation
  /**
   * Stable physical-set identity. Reusing the same id on sequential stage
   * snapshots means the hardware is continuous even when its aerodynamic
   * classification changes (canard before separation -> tail afterwards).
  */
  finSetId?: string | null
  /** Physical separation-thruster ring; only valid before another stage. */
  separationDevice?: SeparationDeviceSpec | null
  /**
   * GAPS §5.1 — Canard fin geometry, captured directly from the user
   * when `finLocation === 'canard' || finLocation === 'both'`. When
   * `null` (the default for fresh stages), `draftToSpec.ts` falls back
   * to the legacy 40–60 % heuristic so existing drafts keep producing
   * the same `RocketSpec`. Once the user opens the canard panel and
   * commits a value, `draftToSpec.ts` honours it verbatim — making
   * Sprint-2 control-authority numbers reflect the actual design, not
   * a wizard guess.
   *
   * Defaults are seeded by `freshCanardGeom(frame)` lazily in
   * `Page13Stages.vue` the first time the operator picks `canard` /
   * `both`, so the form fields start with sane initial values rather
   * than zeros.
   */
  canardGeom?: CanardGeomSpec | null
  /**
   * J-R3.7.4 — Composer-side propulsion spec captured on Page 1.3.
   * When non-null and `kind !== 'solid'`, `useSimStore.startMockRun()`
   * forwards it as `RunRequest.propulsion_override` so the simulator
   * burns the real C++ `LiquidEngine` / `HybridEngine` pre-bake (the
   * preset's solid CSV path is the legacy bit-exact fallback).
   *
   * @req SR-PROP-WIRE-001 SR-PROP-WIRE-002
   */
  propulsion?: StagePreviewInput | null
  /**
   * J-R7.11.1 — Functional role in the flight profile.
   *
   * `null` keeps legacy behaviour (the C++ runtime uses the stage's
   * propulsion kind + position to infer behaviour). When set, the
   * runtime honours the explicit role: `coast` skips ignition timing,
   * `payload_bus` activates RCS-only physics, `spacer` only contributes
   * mass at separation, etc.
   *
   * Default `null` so single-stage / pre-J-R7.11.1 drafts round-trip
   * unchanged. Catalog clones populate this from `_v2.stages[].role`
   * once the catalog migration to v3 lands (J-R7.11.6).
   *
   * @req SR-DSN-MULTISTAGE-ROLE-001
   */
  role?: StageRole | null
  /**
   * Physical separation topology only; logical trigger timing lives in GNC.
   *
   * `null` defaults to `cold` for staged vehicles. When explicitly set, the
   * runtime applies the named physical pattern: `hot` (overlapping attached
   * stages; the signed GNC command supplies the actual ignition offset),
   * `fairing` (mass-only event,
   * no stage drop), `mirv` (bus deploys N targets), `parallel`
   * (Atlas/Falcon Heavy strap-on simultaneous drop).
   *
   * @req SR-DSN-MULTISTAGE-SEPARATION-001
   */
  separationMode?: StageSeparationMode | null
  /**
   * J-R7.11.4 Phase E — Per-stage mass properties (wet + dry anchors).
   *
   * When `null` (the default for fresh stages), the wizard's legacy
   * single-rocket `VehicleDraft.massProperties` is the source of
   * truth. For exactly two stages, entry 0 is the complete intact
   * configuration and entry 1 is the post-separation configuration;
   * they are mutually exclusive snapshots, never additive components.
   *
   * When non-null AND the draft has `stages.length >= 2`, the
   * runtime uses per-stage mass for `_apply_stage_overrides`'s
   * StagePreset rebuild (no more slender-cylinder heuristic for
   * Iyy/Izz on multi-stage wizard drafts). The catalog path is
   * untouched — clones still inherit from the YAML `mass:` block.
   *
   * @req SR-DSN-MULTISTAGE-MASS-001
   */
  massProperties?: MassPropertiesSpec | null
  /**
   * J-R7.11.4 Phase E — Per-stage aerodynamic preset.
   *
   * When `null`, the rocket-level `VehicleDraft.aerodynamics` is the
   * source of truth for legacy/single-stage records. When non-null, each
   * stage carries its own preset, primary CSV grid, secondary tables,
   * damping basis, and coefficient policies. The run wire preserves that
   * ownership and the simulator swaps the active model on separation.
   *
   * @req SR-DSN-MULTISTAGE-AERO-001
   */
  aerodynamics?: AerodynamicsSpec | null
  /**
   * J-R7.11.4 Phase E — Per-stage thermal limits + ablation toggle.
   *
   * When `null`, the rocket-level `VehicleDraft.thermal` applies to
   * every stage (legacy). When non-null, each stage carries its own
   * thermal envelope — the warhead can have a graphite TPS while the
   * booster runs bare aluminium, as the heat flux profiles differ
   * by an order of magnitude post-separation. Stage 4 verify still
   * displays the rocket-level summary; per-stage breach detection
   * lands in Phase F (`thermal-multistage-runtime` MOCK_DEBT).
   *
   * @req SR-DSN-MULTISTAGE-THERMAL-001
   */
  thermal?: ThermalSpec | null
  /**
   * Per-stage body length (metres). When `null`, `draftToSpec.ts`
   * derives the split from propulsion mass proportions. When set,
   * the authored value is used verbatim for the 3D preview and the
   * `stage_geometries` emitted to the renderer.
   */
  length_m?: number | null
}

/**
 * Canonical fresh-stage factory (J-R7.7.5.14).
 *
 * Single source of truth for new `StageSpec` instances across:
 *
 *   * `Page13Stages.vue::addStage()` — operator clicks "+ Add stage"
 *   * `Page13Stages.vue::watchEffect` — initial booster bootstrap
 *   * `useVehicleStore::setMissionClass()` — staging-count
 *     reconciliation when the operator changes mission class
 *
 * The naming convention follows the launch-order tradition used
 * elsewhere in the codebase (`specToDraft.ts::buildStages` mirror):
 *
 *   index 1 → "Booster"
 *   index 2 → "Sustainer"
 *   index N (N ≥ 3) → "Stage N"
 *
 * Defaults match the historical Page13Stages.vue local helper —
 * keeping fin defaults at 4×X tail-mounted preserves bit-exact
 * behaviour for the "Add stage" path and lets the operator override
 * via the per-stage form. Event timing is intentionally absent: the signed
 * GNC discrete-command design owns every logical separation condition and
 * following-stage ignition offset.
 *
 * @req SR-DSN-TAXONOMY-002 SR-DSN-CATALOG-PROP-002
 */
export function makeFreshStage(index: number): StageSpec {
  const name =
    index === 1 ? 'Booster' : index === 2 ? 'Sustainer' : `Stage ${index}`
  return {
    index,
    name,
    finConfig: 'X',
    finCount: 4,
    finLocation: 'tail',
    finSetId: null,
    separationDevice: null,
    // J-R7.11.0.3 — Seed propulsion eagerly so the Page 1.3 propulsion
    // composer always has an authored sub-spec to read (no DEFAULT
    // placeholder fallback). Pre-fix, `setMissionClass('two-stage')`
    // created a sustainer with `propulsion: undefined`, so the composer
    // pane's local copy showed bare `DEFAULT_STAGE_INPUT` (5 kN / 240 s)
    // while the design-feedback badges fell back to the `T/W = 3.0`
    // heuristic — two surfaces showed different numbers for the same
    // un-authored stage. Seeding closes that mismatch at the source.
    //
    // Catalog clones bypass this factory (`specToDraft.buildStages`
    // sets `propulsion: null` and lets `hydrateDraftPropulsion` fill
    // from the real `thrust_curve.csv`), so this only affects wizard-
    // authored stages (`setMissionClass` reconciliation + Page 1.3
    // "+ Add stage" button).
    //
    // @req SR-PROP-WIRE-001 SR-DSN-MULTISTAGE-WIRE-002
    propulsion: {
      name,
      kind: 'solid',
      dry_mass_kg: 50,
      propellant_mass_kg: 200,
      solid: { nominal_thrust_N: 5_000, isp_s: 240, burn_time_s: 30 },
    },
    // J-R7.11.1 — Multi-stage Schema v3 additions. Default `null` so
    // the C++ runtime falls back to legacy implicit behaviour (role
    // inferred from propulsion kind + position; separation defaults
    // to cold staging). Logical separation timing and ignition offsets are
    // authored in GNC, not Vehicle Design.
    //
    // @req SR-DSN-MULTISTAGE-ROLE-001 SR-DSN-MULTISTAGE-SEPARATION-001
    role: null,
    separationMode: null,
    // J-R7.11.4 Phase E — Per-stage authoring blobs default to null so
    // single-stage rockets and pre-Phase-E drafts use the rocket-level
    // VehicleDraft.{massProperties, aerodynamics, thermal} verbatim.
    // Operator opts in to per-stage authoring via the new tab pickers
    // on Page 1.6 / 1.7 / 1.8 only when stages.length >= 2.
    //
    // @req SR-DSN-MULTISTAGE-MASS-001 SR-DSN-MULTISTAGE-AERO-001
    //      SR-DSN-MULTISTAGE-THERMAL-001
    massProperties: null,
    aerodynamics: null,
    thermal: null,
  }
}

/**
 * GAPS §5.1 — Canard geometry captured by Page 1.3 when the fin
 * location includes a forward control surface. Field names mirror the
 * `RocketSpec.canardFins` contract emitted by `draftToSpec.ts` so the
 * adapter is a 1:1 forward of the operator's numbers.
 *
 * J-R7.8.4 — Pure snake_case. Pre-J-R7.8.4 this struct carried a lone
 * camelCase outlier (`sweepDeg`) in an otherwise all-snake interface
 * (`root_chord_m`, `tip_chord_m`, `span_m`, `thickness_m`,
 * `position_from_tail_m`). The Rule #14 parity gate could not register
 * the Python ↔ TS pair because of the naming drift. Now every field
 * is snake_case end-to-end (TS interface, store, signed YAML, wire,
 * Pydantic) — matches the `LaunchSiteSpec` good-pattern reference in
 * AGENTS.md §1 Rule #14.
 *
 * localStorage migration: `useVehicleStore::loadDraft` bumps storage
 * key v2→v3 and rewrites legacy `sweepDeg` → `sweep_deg` on read so
 * operator drafts authored pre-J-R7.8.4 keep their canard dimensions.
 */
export interface CanardGeomSpec {
  root_chord_m: number
  tip_chord_m: number
  span_m: number
  sweep_deg: number
  thickness_m: number
  /** Distance from the rocket tail to the canard root, metres. */
  position_from_tail_m: number
}

// ── Mass / Aero / Thermal specs ─────────────────────────────────────────────

/**
 * Mass timeline anchor — captures dry vs wet states + their CG / inertia.
 * Page 1.6 only fills two anchors (initial = wet, burnout = dry); the engine
 * interpolates between them according to the thrust curve.
 */
export interface MassPropertiesSpec {
  /** Wet (fully fueled) values, used as t=0. */
  wet: {
    mass_kg: number
    cg_x_m: number
    /** [Ixx, Iyy, Izz] kg·m². */
    inertia_kgm2: [number, number, number]
  }
  /** Dry (post-burnout) values. */
  dry: {
    mass_kg: number
    cg_x_m: number
    inertia_kgm2: [number, number, number]
  }
}

/**
 * R3.8.9 — Stabilization mode selector. Picks which physics + which
 * control authority dominate the rocket's attitude dynamics:
 *
 *   fin  — Aerodynamic fins (canards / tail). The default; legacy.
 *   spin — Gyroscopic + Magnus stabilisation (artillery shells,
 *          sounding rockets, kick stages). Activates the C++
 *          ``SpinStabilizationModel`` integration.
 *   tvc  — Thrust-vector control via gimbaled engine (FORWARD-DECLARED).
 *          No gimbal physics wired yet — a tvc run flies with the same
 *          fin-only authority as `fin`. Tracked:
 *          MOCK_DEBT::tvc-rcs-stabilization-physics-gap (a
 *          rule-16-stabilization-physics-gap advisory is emitted per run).
 *   rcs  — Cold-gas reaction control thrusters (exo-atmospheric / fine
 *          pointing), forward-declared like `tvc`; also flies fin-only.
 *
 * @req SR-AER-SPIN-005
 */
export type StabilizationMode = 'fin' | 'spin' | 'tvc' | 'rcs'

/**
 * R3.8.9 — Spin stabilization defaults (canonical 5-inch artillery shell).
 *
 * Rule #25 + Rule #23 closure (2026-05-23) — single source of truth for
 * the spin-stabilization defaults, used by:
 *
 *   * Page17Aerodynamics.vue init watchEffect (rocket-level seed)
 *   * Page17Aerodynamics.vue clamp* helpers (NaN fallback)
 *   * Page17Aerodynamics.vue "Reset to frame diameter" button
 *   * usePerStageAuthoring composable (per-stage defaults)
 *
 * Values mirror the server's Pydantic `Field()` defaults in
 * `schemas.py::RunRequest::{spin_body_diameter_m,spin_magnus_coefficient,
 * spin_rolling_damping_coefficient}` — keep both sides aligned so a
 * spec change here surfaces a 422 from the server rather than a silent
 * trajectory drift.
 *
 * @req SR-AER-SPIN-005 Rule #25 Rule #23
 */
export const SPIN_DEFAULTS = {
  /** 5-inch (127 mm) artillery shell — canonical reference diameter. */
  bodyDiameterM: 0.127,
  /** Magnus side-force coefficient C_Yp = C_Zp (typical slender shell). */
  magnusCoefficient: 0.3,
  /** Rolling damping coefficient C_lp (real shells: -0.001 to -0.005). */
  rollingDampingCoefficient: -0.001,
} as const

/**
 * J-AER-OVR — Parsed aerodynamic coefficient grid from a wizard CSV
 * upload. Mirror of `AeroOverrideRequest` in `@/api/sim`; kept as a
 * separate type so the vehicle store does not need to import the API
 * surface.
 *
 * @req SR-AER-OVR-001
 */
export interface ParsedAeroGrid {
  /** Mach axis, strictly ascending. 2–64 points. */
  machAxis: number[]
  /** Angle-of-attack axis (degrees), strictly ascending. 2–64 points. */
  alphaAxisDeg: number[]
  /** CA grid `[len(machAxis)][len(alphaAxisDeg)]`, Mach-major. */
  ca: number[][]
  /** CN grid, same shape as `ca`. */
  cn: number[][]
  /** CM grid, same shape as `ca`. */
  cm: number[][]
}

export type AeroTableOverrideKind =
  | 'damping_coeffs'
  | 'roll_aero'
  | 'ca_3d_motor_on'
  | 'ca_3d_motor_off'
  | 'fin_deflection'

/** Rate basis used by the damping-derivative table (Cmq/Cnq/Clp). */
export type DampingCoefficientRateUnits = 'per_radian' | 'per_degree'

/** Angle basis used to query axial-force (CA) coefficient tables. */
export type CaAnglePolicy = 'total_angle' | 'pitch_plane_alpha'

export interface AeroTableOverride {
  kind: AeroTableOverrideKind
  header: string[]
  rows: number[][]
  sourceFilename: string | null
}

export interface AerodynamicsSpec {
  preset: AeroPreset
  /** When `preset === 'custom-csv'`, holds the original filename. */
  csvFilename: string | null
  /**
   * J-AER-OVR — Parsed CSV content from the Page 1.7 upload. Populated
   * synchronously after `parseAeroCsv` succeeds; `null` when the
   * picker is on a preset that does not use a CSV. The presence of
   * this object — not the `preset` field — is what makes the
   * `RunRequest.aero_override` payload non-null on the next run.
   *
   * @req SR-AER-OVR-001
   */
  csvGrid: ParsedAeroGrid | null
  /**
   * J-AERO-TABLE-AUTHORING — row-oriented secondary aero CSV tables
   * authored in Page 1.5. Primary `aero_coeffs` stays in `csvGrid`
   * because the runtime wire for it is tensor-shaped; these five
   * tables flow to `RunRequest.aero_table_overrides`.
   */
  aeroTableOverrides: AeroTableOverride[] | null
  /**
   * Effective derivative-rate basis for an authored `damping_coeffs` table.
   * Optional for compatibility with drafts serialized before this semantic
   * was exposed; those drafts retain the historical per-radian default.
   */
  dampingUnits?: DampingCoefficientRateUnits
  /** Multiplier on CA/CN — Stage 1.7 advanced field (defaults to 1.0). */
  caMultiplier: number
  /**
   * Aerodynamic coefficient reference diameter D_body (m). This is separate
   * from the physical frame diameter: null means inherit the catalog/default
   * effective value; a number is an explicit fork/operator override.
   */
  referenceDiameterM?: number | null
  /** Explicit S_ref override (m²); null inherits the active catalog stage. */
  referenceAreaM2?: number | null
  /**
   * Definition of aerodynamic sideslip β used when reducing the body
   * velocity into the yaw plane. The 3-D policy uses sqrt(u²+w²) as the
   * longitudinal component; the axial/yaw policy uses u directly so pitch
   * and yaw are reduced as independent planes.
   *
   * This is a generic per-stage aerodynamic-model contract, not a
   * rocket-name compatibility switch.
   */
  sideslipAnglePolicy?: SideslipAnglePolicy
  /**
   * Angle used to query CA tables. Catalog/source decks that were reduced
   * against pitch-plane alpha retain that basis; all other decks use the
   * combined total angle.
   */
  caAnglePolicy?: CaAnglePolicy
  /**
   * R3.8.7 — when `true`, the simulator blends the table CA with a
   * modified-Newtonian estimate above Mach 5 (R3.8.1 `HighMachAero`).
   * Default `true` matches the backend's effective safety default. Catalog
   * clones materialize their own explicit value so a no-edit fork cannot
   * change this policy. Backed by
   * `RunRequest.enable_high_mach_corrections`.
   *
   * @req SR-AER-HMA-003
   */
  enableHighMachCorrections: boolean
  /**
   * R3.8.7 — equivalent Newtonian half-cone angle in degrees. Only
   * consulted when `enableHighMachCorrections === true`. Valid range
   * [2°, 45°]; defaults to 12° (tactical-missile slender body).
   */
  highMachConeHalfAngleDeg: number
  /**
   * R3.8.9 — Stabilization mechanism. Defaults to `'fin'` so existing
   * runs are bit-exact. Backed by `RunRequest.stabilization_mode`.
   *
   * @req SR-AER-SPIN-005
   */
  stabilizationMode: StabilizationMode
  /**
   * R3.8.9 — Initial roll-axis spin rate (rad/s). Only consumed when
   * `stabilizationMode === 'spin'`. Typical artillery shells:
   * 100–1500 rad/s (≈16–240 Hz). Backed by
   * `RunRequest.initial_spin_rate_rad_s`.
   */
  initialSpinRateRadS: number
  /**
   * R3.8.9 — Body diameter (m) used by the Magnus + Sg formulas. Only
   * consumed when `stabilizationMode === 'spin'`. Default 0.127 m
   * matches a 5-inch shell. Backed by `RunRequest.spin_body_diameter_m`.
   */
  spinBodyDiameterM: number
  /**
   * R3.8.9 — Magnus side-force coefficient (typical 0.1–0.5 for
   * slender shells). Only consumed when `stabilizationMode === 'spin'`.
   * Backed by `RunRequest.spin_magnus_coefficient`.
   */
  spinMagnusCoefficient: number
  /**
   * R3.8.9 — Rolling damping coefficient C_lp (must be ≤ 0; real
   * shells: -0.001 to -0.005). Only consumed when
   * `stabilizationMode === 'spin'`. Backed by
   * `RunRequest.spin_rolling_damping_coefficient`.
   */
  spinRollingDampingCoefficient: number
}

export type SideslipAnglePolicy =
  | 'three_dimensional_velocity'
  | 'axial_yaw_plane'

/**
 * R3.8.8 — TPS material preset key.
 *
 * Mirror of the ``Literal[...]`` on the server's ``RunRequest``;
 * keep the union strictly aligned so a typo in the wizard surfaces
 * as a compile error rather than a 422 from FastAPI.
 */
export type AblationMaterial =
  | 'carbon-carbon'
  | 'pica'
  | 'silica-phenolic'
  | 'cork'

/**
 * Thermal protection (TPS) spec — authored on Page 1.8.
 *
 * J-R7.31.36 — Pruned to the 4 ablation fields that actually wire
 * end-to-end through `RunRequest`. The historical `enableSoakModel`
 * toggle + `limits[]` per-component table were deleted as silent
 * vaporware (Rule #16 / #13 closure): the C++ ThermalModel exists
 * (`core_cpp/src/dynamics/thermal_model.cpp`) but was never reached
 * via the run pipeline, so the UI was lying about Stage 4 breach
 * detection that did not happen. Component thermal envelope check is
 * tracked as a deferred feature (`thermal-envelope-check-deferred`).
 */
export interface ThermalSpec {
  /**
   * R3.8.8 — TPS ablation toggle.
   *
   * When true, the simulator attaches an `AblationModel` (R3.8.2) that
   * integrates mass loss + nose recession + CG shift each tick. Honest
   * end-to-end: the toggle reaches `RunRequest.enable_ablation` and is
   * tested in `test_ablation_toggle_e2e.py`.
   */
  enableAblation: boolean
  /** TPS material preset (R3.8.8). Only consulted when enableAblation. */
  ablationMaterial: AblationMaterial
  /** Initial TPS thickness in millimetres [1, 50]. */
  tpsThicknessMm: number
  /** Nose-tip radius in metres for Sutton-Graves heat flux. (0, 1] */
  noseRadiusM: number
}

// ── Canonical default factories (Rule #23 single source of truth) ────────────
//
// These build the SAME `AerodynamicsSpec` / `ThermalSpec` that Page 1.7 /
// Page 1.8 bootstrap on first visit AND that `vehicleDraftFromSpec`
// (catalog clone) seeds at clone time. Co-locating them here closes the
// Sandbox-diff drift (Rule #34 / #36) where the lazily-derived baseline
// (`useBaseline` → `vehicleDraftFromSpec`) left aero/thermal `null` while
// the live draft picked up the page-bootstrap defaults on navigation, so
// an UNTOUCHED clone reported phantom "modifications". With both the draft
// and the baseline running through these factories the values agree, and
// the diff only flags real operator edits.
//
// Values mirror the server's `RunRequest` Pydantic defaults (schemas.py)
// so a missing field on either side never silently flips a toggle.

/**
 * Canonical default `AerodynamicsSpec`. `preset` is supplied by the caller
 * (computed via `deriveAeroPreset(family, finLocation)`) so the seeded
 * value already equals what the Page 1.7 family watcher would converge to
 * — no post-seed correction, no phantom diff. `bodyDiameterM` seeds the
 * Magnus/Sg body diameter from the real frame bore when known, else the
 * SPIN_DEFAULTS 5-inch reference.
 */
export function buildDefaultAerodynamics(
  preset: AeroPreset = 'tactical-tail',
  bodyDiameterM: number | null = null,
): Required<AerodynamicsSpec> {
  return {
    preset,
    csvFilename: null,
    csvGrid: null,
    aeroTableOverrides: null,
    dampingUnits: 'per_radian',
    caMultiplier: 1.0,
    referenceDiameterM: null,
    referenceAreaM2: null,
    sideslipAnglePolicy: 'three_dimensional_velocity',
    caAnglePolicy: 'total_angle',
    enableHighMachCorrections: DEFAULT_ENABLE_HIGH_MACH_CORRECTIONS,
    highMachConeHalfAngleDeg: 12.0,
    stabilizationMode: 'fin',
    initialSpinRateRadS: 0.0,
    spinBodyDiameterM:
      bodyDiameterM != null && bodyDiameterM > 0
        ? bodyDiameterM
        : SPIN_DEFAULTS.bodyDiameterM,
    spinMagnusCoefficient: SPIN_DEFAULTS.magnusCoefficient,
    spinRollingDampingCoefficient: SPIN_DEFAULTS.rollingDampingCoefficient,
  }
}

/** Canonical default `ThermalSpec` (mirrors `RunRequest` thermal defaults). */
export function buildDefaultThermal(): ThermalSpec {
  return {
    enableAblation: false,
    ablationMaterial: 'carbon-carbon',
    tpsThicknessMm: 5.0,
    noseRadiusM: 0.05,
  }
}

// ── PhysicsLineage (J-CLONESOURCE-SEMANTIC-SPLIT) ────────────────────────────
//
// Founding context — 2026-06-22 (J-CLONESOURCE-SEMANTIC-SPLIT). Operators
// hit a §54-class silent-data-leak when a blank vehicle named "d" displayed
// QABTHAH1 catalog data on Page 1.5 / 2.x / GNC because
// `IdentityFamilyPicker → Reset physics to family defaults` wrote
// `cloneSource: representativeId` into the draft to power one banner — and
// 12 downstream consumers silently misread that synthetic value as
// "operator explicitly chose to clone QABTHAH1." The split below restores
// honest provenance: `cloneSource` carries operator intent (library
// picker / product-page clone), `physicsLineage` carries the physics
// origin (scratch / family-default / library-clone) without conflating
// the two semantics.
//
// Invariant (enforced server-side by the 3-arm cross-validator in
// vehicles.py): a draft with `physicsLineage.kind === 'library-clone'`
// MUST have `source === 'clone'` AND `cloneSource === representativeId`;
// a draft with `kind === 'family-default'` MUST have `source === 'new'`
// AND `cloneSource === null`; a scratch draft MUST have both null.

/**
 * The three honest sources of a draft's physics shape.
 *
 *   * `scratch`        — operator started blank; no inherited physics.
 *   * `family-default` — `IdentityFamilyPicker → Reset physics to family
 *                        defaults` seeded frame/stages/mass from the
 *                        canonical family representative. The
 *                        representative is recorded for the audit
 *                        chain; the draft is NOT a clone of it.
 *   * `library-clone`  — operator explicitly cloned a library rocket
 *                        via the catalog picker. Aero/thermal/seeker/
 *                        components/pyrotechnics carry the catalog
 *                        values verbatim.
 */
export type PhysicsLineageKind = 'scratch' | 'library-clone' | 'family-default'

export const PHYSICS_LINEAGE_KINDS: readonly PhysicsLineageKind[] =
  Object.freeze(['scratch', 'library-clone', 'family-default'])

export interface PhysicsLineage {
  kind: PhysicsLineageKind
  /** Rocket id of the representative; null when kind='scratch'. */
  representativeId: string | null
  /** ISO-8601 timestamp; written when the kind first transitioned to its current value. */
  recordedAt: string
}

/**
 * Canonical scratch lineage. Used by `freshVehicleDraft()` and by the
 * v3→v4 migrator when the operator's localStorage carried neither a
 * cloneSource nor a poisoned shape.
 */
export function freshPhysicsLineage(): PhysicsLineage {
  return {
    kind: 'scratch',
    representativeId: null,
    recordedAt: new Date().toISOString(),
  }
}

// ── Aggregate ────────────────────────────────────────────────────────────────

export interface VehicleDraft {
  // 1.0 Entry
  name: string
  family: VehicleFamily | null
  source: VehicleSource
  /**
   * J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — TIGHTENED semantics.
   * Only non-null when the operator EXPLICITLY clones a library rocket
   * via the library picker (`RocketLibraryView.openRocket`) or the
   * product page (`RocketProductPageView.cloneRocket`). NEVER written
   * by the retired family-default reset path.
   * If you reach for this field to drive a "where did this rocket come
   * from" banner, you almost certainly want `physicsLineage` instead.
   */
  cloneSource: string | null

  /**
   * J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — answers "where did
   * frame/mass/stages come from" without conflating it with the
   * operator's intent. Initialised to `scratch` in `freshVehicleDraft()`;
   * written by `specToDraft.vehicleDraftFromSpec` for active library clones;
   * persisted legacy family-default drafts retain their historical lineage. The
   * Page 1.5 banner, the Stage 2 mode chips, the GNC/mission baseline
   * composables, the catalog-data-status panel, and the audit-chain
   * envelope all read THIS field — not `cloneSource` — to render
   * honest provenance.
   *
   * See PLANS/J_CLONESOURCE_SEMANTIC_SPLIT.md for the full 12-consumer
   * migration inventory.
   */
  physicsLineage: PhysicsLineage

  // 1.1 Mission class
  missionClass: MissionClass | null

  // 1.2 Frame
  frame: FrameSpec | null

  // 1.3 Stages
  stages: StageSpec[]
  /** Physical meaning of stage records; never inferred from their count. */
  stageMassSemantics?: StageMassSemantics

  // Historical opaque hardware metadata. Retained for signed-record
  // read/export compatibility; run request assembly must not read seeker,
  // RCS, or engagement-target values from it.
  components: Record<string, unknown> | null

  // 1.5 Pyrotechnics — schema landed in Page 1.5
  pyrotechnics: Record<string, unknown> | null

  // Historical Stage 1.5b seeker payload. Read/export only; Stage 3.3b owns
  // the sole runtime seeker configuration.
  //
  // @req SR-SEE-WIRE-001 SR-SEE-WIRE-002 SR-SEE-WIRE-003 SR-R11.8.4-FOLLOWUP-001
  seekerConfig: SeekerOverrideRequest | null

  // Legacy payload metadata. The UI no longer authors it and no run builder
  // emits it because catalog/vehicle dry mass already includes the warhead.
  // Retained solely to read and export historical signed VehicleDrafts.
  //
  // @req SR-DSN-PAYLOAD-WIRE-001
  payloadMassKg: number | null

  // 1.6 Mass properties
  massProperties: MassPropertiesSpec | null

  // Rule #31 Gap #4 closure — tracks whether the operator manually
  // edited CG on Page 1.6 (as opposed to the heuristic default seeded
  // by `specToDraft.ts` or `defaultStageMass`). When true,
  // Page 1.2's `_scaleCgToNewLength` will SKIP auto-scaling and show
  // a warning toast instead of silently overwriting the authored value.
  cgAuthored?: boolean

  // 1.7 Aerodynamics
  aerodynamics: AerodynamicsSpec | null

  // 1.8 Thermal
  thermal: ThermalSpec | null

  /**
   * J-R7.RULE82.WIDER-SWEEP — Rule #82 (Completion-Ratio Transparency).
   * Slugs of the Stage-1 authoring pages the operator actually opened
   * before signing. Mirrors the mission wizard's `visitedPages` pattern.
   *
   * The VehicleWizardLayout asks `useVehicleStore.recordVisit(slug)` to send
   * one dedicated route-open event. The backend owns the durable sorted-uniq
   * projection; create/PATCH payloads cannot write this field. The backend
   * freezes that evidence into `VehicleSignManifest.completionRatio` at sign.
   *
   * Subset of `VEHICLE_AUTHORING_PAGE_SLUGS` (the validator rejects any
   * slug not in that set). `null` on legacy drafts from before Rule #82.
   */
  visitedPages: VehicleAuthoringPageSlug[] | null

  // Authoring metadata
  createdAt: string | null
  lastEditedAt: string | null
}

export function freshVehicleDraft(): VehicleDraft {
  return {
    name: '',
    family: null,
    source: 'new',
    cloneSource: null,
    // J-CLONESOURCE-SEMANTIC-SPLIT — every fresh draft starts as scratch
    // (no inherited physics). The kind transitions to 'family-default'
    // when `IdentityFamilyPicker → Reset physics to family defaults`
    // runs, and to 'library-clone' when `RocketLibraryView.openRocket`
    // / `RocketProductPageView.cloneRocket` runs.
    physicsLineage: freshPhysicsLineage(),
    missionClass: null,
    frame: null,
    stages: [],
    stageMassSemantics: 'component_stack',
    components: null,
    pyrotechnics: null,
    seekerConfig: null,
    payloadMassKg: null,
    massProperties: null,
    aerodynamics: null,
    thermal: null,
    visitedPages: null,
    createdAt: null,
    lastEditedAt: null,
  }
}

export type StageMassSemantics =
  | 'component_stack'
  | 'configuration_snapshots'

// ── Rule #82 authoring-page slugs ───────────────────────────────────────────
//
// J-R7.RULE82.WIDER-SWEEP — the 7 Stage-1 authoring pages whose visits
// are tracked for completion-ratio transparency. The `review` slug is
// intentionally excluded — visiting it IS the sign action.
//
// Mirrors `SIMULATION_SCENARIO_AUTHORING_PAGE_SLUGS` in `types/simulationScenario.ts`.
// Cross-language parity: `VEHICLE_AUTHORING_PAGES` in
// `py_glue/m13_py/server/vehicles.py` (kept aligned by
// `tools/check_ts_python_schema_parity.py`).
export type VehicleAuthoringPageSlug =
  | 'entry'
  | 'mission-class'
  | 'frame'
  | 'stages'
  | 'mass'
  | 'aerodynamics'
  | 'thermal'

export const VEHICLE_AUTHORING_PAGE_SLUGS: readonly VehicleAuthoringPageSlug[] =
  Object.freeze([
    'entry',
    'mission-class',
    'frame',
    'stages',
    'mass',
    'aerodynamics',
    'thermal',
  ] as const)

// ── Wizard pages ─────────────────────────────────────────────────────────────

export interface WizardPageMeta {
  /** Sub-step id used in URL: `/stage/vehicle/<slug>`. */
  slug: string
  /** Vue-router name. */
  routeName: string
  /** Display number per DESIGN_VISION (1.0, 1.1, ...). */
  number: string
  title: string
  /** i18n key consumed by shared navigation chrome such as WizardFooter. */
  titleKey: string
  shortLabel: string
  /** Brief description shown in side rail. */
  hint: string
  /** True if this page can be reached without prior pages. */
  alwaysAccessible?: boolean
}

export const WIZARD_PAGES: readonly WizardPageMeta[] = Object.freeze([
  {
    slug: 'entry',
    routeName: 'stage.vehicle.entry',
    number: '1.0',
    title: 'Identity',
    titleKey: 'stage1.pages.entry.title',
    shortLabel: 'Identity',
    hint: 'Name the rocket; pick a class.',
    alwaysAccessible: true,
  },
  {
    slug: 'mission-class',
    routeName: 'stage.vehicle.mission-class',
    number: '1.1',
    title: 'Mission class',
    titleKey: 'stage1.pages.mission-class.title',
    shortLabel: 'Class',
    // J-R7.7.5.13 — Hint kept in sync with the SR-DSN-TAXONOMY-002
    // refactor that split the dynamics regime (glide / cruise /
    // interceptor) onto `family` and reduced mission class to a
    // staging-only choice. The legacy phrasing leaked from the
    // pre-J-R3.1.7 taxonomy and misled operators on the wizard nav.
    hint: 'Single-stage, two-stage, or multi-stage staging structure.',
  },
  {
    slug: 'frame',
    routeName: 'stage.vehicle.frame',
    number: '1.2',
    title: 'Frame',
    titleKey: 'stage1.pages.frame.title',
    shortLabel: 'Frame',
    hint: 'Length, diameter, fineness ratio, materials.',
  },
  {
    slug: 'stages',
    routeName: 'stage.vehicle.stages',
    number: '1.3',
    title: 'Stages',
    titleKey: 'stage1.pages.stages.title',
    shortLabel: 'Stages',
    hint: 'Per-stage motor, fins, separation timing.',
  },
  // J-FIX-WIZARD-NUMBERING (2026-06-08, Rule #94) — pages 1.4–1.7 are
  // numbered SEQUENTIALLY (no historical jump). The page list lost its
  // original Page 1.4 (Components → Stage 6.0, J-ARCH-HARDWARE-MOVE)
  // and Page 1.5 (Pyrotechnics → Stage 6.5, J-ARCH-PYRO-MOVE) +
  // Page 1.5b (Seeker → Stage 3.3b, J-ARCH-SEEKER-MOVE) to architecture
  // refactors; the remaining 4 surfaces were left numbered 1.6/1.7/1.8/
  // 1.9 verbatim and the operator saw a 1.3→1.6 jump on the wizard tabs
  // (Rule #94 mental-model violation: «where did 1.4 and 1.5 go?»). The
  // fix renumbers the visible `number` field on the META so the wizard
  // tabs read 1.0/1.1/1.2/1.3/1.4/1.5/1.6/1.7 contiguously. The internal
  // slugs + route names + Vue file names (`Page16Mass.vue` etc.) are
  // kept verbatim to avoid breaking ~50 doc + test + import references;
  // only the operator-visible numbering changes.
  {
    slug: 'mass',
    routeName: 'stage.vehicle.mass',
    number: '1.4',
    title: 'Mass properties',
    titleKey: 'stage1.pages.mass.title',
    shortLabel: 'Mass',
    hint: 'Time-history of mass / CG / inertia.',
  },
  {
    slug: 'aerodynamics',
    routeName: 'stage.vehicle.aerodynamics',
    number: '1.5',
    title: 'Aerodynamics',
    titleKey: 'stage1.pages.aerodynamics.title',
    shortLabel: 'Aero',
    hint: 'CFD tables — preset or upload.',
  },
  {
    slug: 'thermal',
    routeName: 'stage.vehicle.thermal',
    number: '1.6',
    title: 'Thermal Protection',
    titleKey: 'stage1.pages.thermal.title',
    shortLabel: 'TPS',
    hint: 'TPS material + thickness + nose geometry (ablation).',
  },
  {
    slug: 'review',
    routeName: 'stage.vehicle.review',
    number: '1.7',
    title: 'Review & sign',
    titleKey: 'stage1.pages.review.title',
    shortLabel: 'Review',
    hint: 'Final sign-off — saves vehicle.yaml.',
  },
] as const)

export const WIZARD_PAGE_BY_SLUG: Readonly<Record<string, WizardPageMeta>> =
  Object.freeze(
    Object.fromEntries(WIZARD_PAGES.map((p) => [p.slug, p])) as Record<
      string,
      WizardPageMeta
    >,
  )
