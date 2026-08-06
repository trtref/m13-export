<script setup lang="ts">
/**
 * Stage 3 — GNC Sensors Card — `J-GNC-LIVE-LAB.2.B.7`.
 *
 * Fifth real card on the GNC Live Lab dock. Distinct in shape from
 * Control / Navigation / Guidance / Allocation:
 *
 *   * NOT a single-pick chip family — every sensor is independently
 *     enable-toggleable per flight phase (3 phases × 4 sensors = 12
 *     gates) and carries an independent noise multiplier slider (4
 *     sliders). The picker / essentials / advanced shell of
 *     `GncStepCard` doesn't fit, so the card is templated directly.
 *
 * Three subsurfaces:
 *
 *   1. **Realism mode** — `ideal` (truth fed to nav, default) /
 *      `library` (datasheet sigmas) / `custom` (operator overrides).
 *      Library + Custom carry an honest placeholder note that points
 *      to the legacy Page 3.1 — per-chip authoring is out of scope
 *      for the MVP (J-GNC-LIVE-LAB.2.B.7.LIB will host the chip
 *      pickers + custom editors).
 *
 *   2. **Per-phase × per-sensor matrix** (3 × 4 = 12 cells). IMU is
 *      the backbone — locked TRUE in every phase (the simulator
 *      requires IMU to integrate inertial state regardless of the
 *      nav backend). The other 11 cells are operator-tunable. Cells
 *      go inert (visibly faded + tooltip) when the chosen nav
 *      backend doesn't consume the phase × sensor pair — Rule #41
 *      RULE41-EXT extension via the shared `useNavSensorGateInert`
 *      composable (no drift with Page 3.1, Rule #23).
 *
 *   3. **Noise multiplier sliders** (4) — multiplicative scalar
 *      `(0.05, 10]` over each sensor's injected Gaussian noise.
 *      `useNoiseMultiplierInert` (shared, D1 closure) marks
 *      the slider read-only AND warns when the chosen nav backend is
 *      `truth`/`noisy`/Kalman family that doesn't consume the
 *      specific sensor (e.g. `noisy` doesn't consume baro). Rule
 *      #94 — operator sees the inert reason inline rather than
 *      tweaking a slider with no effect.
 *
 * Wire (slice 2.B.7 extension to `GncFlowView.buildCurrentRequest`):
 *
 *   * `sensors` forwards the full `SensorSelectionSpec` (the
 *     C++ runner consumes `mode` + `perPhase` + `noiseMultipliers`
 *     + the chip configs when present). Empty perPhase / null
 *     multipliers stay verbatim — the Pydantic + C++ side
 *     normalise (Rule #13 visible-default rather than UI-side
 *     guessing).
 *
 * Out of scope (intentional, follow-up sub-slices):
 *
 *   * Per-chip Library / Custom config editors (J-GNC-LIVE-LAB.2.B.7.LIB)
 *   * Fault injection scenarios (J-GNC-LIVE-LAB.FAULT)
 *   * `pitot` sensor (legacy default omits it; adding it is a
 *     separate `J-R7.PITOT-SENSORS-EXPANSION` slice)
 *
 * @req Rule #1 Rule #13 Rule #14 Rule #16 Rule #23 Rule #36 Rule #41 Rule #94
 */
import { computed, ref, watch } from "vue";
import { ChevronDown, ChevronRight, SlidersHorizontal } from "lucide-vue-next";

import { useNavSensorGateBackendName } from "@/composables/useNavSensorGateInert";
import {
  useNoiseMultiplierInert,
  useNoiseMultiplierInertForSlider,
} from "@/composables/useNoiseMultiplierInert";
// Rule #31 + AGENTS §6.5 — structuredClone() throws DataCloneError
// on Vue reactive Proxies. Use deepClone instead (proxy-safe, JSON
// round-trip on the draft's pure-data shape).
import { deepClone } from "@/lib/deepClone";
import { t } from "@/i18n/useI18n";
import type {
  SensorKind,
  SensorPhase,
  SensorMode,
  SensorSelectionSpec,
} from "@/types/gnc";
import {
  DEFAULT_SENSOR_NOISE_MULTIPLIERS,
  DEFAULT_SENSOR_PER_PHASE,
  DEFAULT_LIBRARY_SENSOR_CHIP_REFS,
  densifySensorSpec,
} from "@/types/gnc";
import { useGncStore } from "@/stores/useGncStore";
// J-GNC-LIVE-LAB.SENSORS-EXPERT — chip catalog selector + OVERRIDE_FIELDS
// editor (Rule #94 progressive disclosure). The library is fetched lazily
// when the operator flips `mode` away from `ideal` (server `ideal` mode
// rejects chip refs anyway). Same `SensorLibraryResponse` shape Page 3.1
// consumes — Rule #23 single source of truth, no parallel cache.
import { fetchSensorLibrary, type SensorLibraryResponse } from "@/api/sensors";

const gnc = useGncStore();

const props = withDefaults(
  defineProps<{
    /** Marks the card as the currently-focused editing surface. */
    active?: boolean;
    /** Catalog/reference mode: allow inspection, block data mutation. */
    readOnly?: boolean;
  }>(),
  { active: false, readOnly: false },
);

const isReadOnly = computed<boolean>(() => props.readOnly);

// ── Constants (matched to the legacy Page 3.1 surface) ───────────────

const PHASES: readonly SensorPhase[] = ["boost", "coast", "terminal"] as const;
const SENSORS: ReadonlyArray<{ id: SensorKind; label: string }> = [
  { id: "imu", label: "IMU" },
  { id: "gps", label: "GPS" },
  { id: "baro", label: "Baro" },
  { id: "mag", label: "Mag" },
] as const;

const BACKBONE_SENSOR: SensorKind = "imu";

// Min/max guard for the noise multiplier — server-side validator
// (gnc_config.py SensorsConfig) accepts (0.0, 10.0]. UI floor at 0.05
// keeps the slider grid clean while staying strictly positive — a 0
// would produce singular R → Kalman blow-up (Rule #12) and the run
// would 422 (Rule #14 cross-boundary parity).
const MIN_NOISE_MULTIPLIER = 0.05;
const MAX_NOISE_MULTIPLIER = 10.0;
const STEP_NOISE_MULTIPLIER = 0.05;

// Seed defaults — the SHARED canonical constants (Rule #23) so this card,
// the Fault-Injection panel and the server seed (`gnc_config.default_sensors`)
// can never drift into different masks. The spec is always COMPLETE (every
// canonical kind/phase) so it is a valid `SensorsConfig` the instant it is
// written to the store (Rule #14 parity).
const DEFAULT_SENSORS: SensorSelectionSpec = {
  mode: "ideal",
  perPhase: {
    boost: { ...DEFAULT_SENSOR_PER_PHASE.boost },
    coast: { ...DEFAULT_SENSOR_PER_PHASE.coast },
    terminal: { ...DEFAULT_SENSOR_PER_PHASE.terminal },
  } as Record<SensorPhase, Record<SensorKind, boolean>>,
  noiseMultipliers: { ...DEFAULT_SENSOR_NOISE_MULTIPLIERS } as Record<
    SensorKind,
    number
  >,
  imu: null,
  baro: null,
  mag: null,
  gps: null,
  faults: null,
};

// ── Current state (with default seed if absent) ──────────────────────

// J-SENSORS-PERPHASE (2026-06-11) — per-flight-phase aiding-sensor availability
// (boost/midcourse/terminal) is the standard missile flight-phase taxonomy and
// the engine's real model (core_cpp SensorPhaseMask: GPS off in boost, baro+mag
// off terminal). The catalog now projects this `perPhase` honestly, so the card
// shows the rocket's REAL schedule. We still MERGE over DEFAULT_SENSORS so a
// catalog / draft that omits `perPhase` (older presets, partial authoring) can't
// leave it undefined and crash every reader (`perPhase[phase]` → "reading 'boost'
// of undefined") — the default seed is the crash-safe fallback, never an
// override of real catalog data.
const sensors = computed<SensorSelectionSpec>(() => {
  const s = gnc.draft.sensors;
  if (!s) return DEFAULT_SENSORS;
  return {
    ...DEFAULT_SENSORS,
    ...s,
    perPhase: s.perPhase ?? DEFAULT_SENSORS.perPhase,
    noiseMultipliers: {
      ...DEFAULT_SENSORS.noiseMultipliers,
      ...(s.noiseMultipliers ?? {}),
    },
  };
});

function ensureSeed(): SensorSelectionSpec {
  // Lazily write the default into the store on first interaction so
  // the wire actually carries the seed (Rule #94 — never store NaN /
  // partial-author shapes). Returns the current spec for chaining.
  if (gnc.draft.sensors === null || gnc.draft.sensors === undefined) {
    gnc.update({ sensors: deepClone(DEFAULT_SENSORS) });
  }
  return gnc.draft.sensors as SensorSelectionSpec;
}

function normalizeSensorsDraft(): SensorSelectionSpec {
  const normalized = densifySensorSpec(ensureSeed());
  gnc.update({ sensors: normalized });
  return gnc.draft.sensors as SensorSelectionSpec;
}

// ── Realism mode ─────────────────────────────────────────────────────

function selectMode(mode: SensorMode): void {
  if (isReadOnly.value) return;
  // Direct mutation on the Pinia-owned reactive proxy — Vue's deep
  // watcher in the store catches it + triggers persist + validate.
  // Cheaper than clone-replace (no Proxy round-trip pitfalls).
  const seeded = ensureSeed();
  if (seeded.mode === "ideal" && mode !== "ideal") {
    // Ideal mode intentionally stores null slots. On the explicit transition
    // into a physical mode those nulls are initialization state, not an
    // operator-authored "none" choice; seed the active suite once here.
    for (const kind of SENSORS.map((sensor) => sensor.id)) {
      if (kind !== BACKBONE_SENSOR && !PHASES.some((phase) => seeded.perPhase[phase][kind])) {
        continue;
      }
      (seeded as unknown as Record<SensorKind, SlotShape | null>)[kind] = {
        chipRef: DEFAULT_LIBRARY_SENSOR_CHIP_REFS[kind],
      };
    }
  }
  seeded.mode = mode;
  normalizeSensorsDraft();
}

// ── Per-phase × per-sensor matrix ────────────────────────────────────

function togglePhaseSensor(phase: SensorPhase, kind: SensorKind): void {
  if (isReadOnly.value) return;
  // Backbone is locked — the simulator REQUIRES IMU every phase.
  if (kind === BACKBONE_SENSOR) return;
  const seeded = ensureSeed();
  const row = seeded.perPhase[phase] ?? ({} as Record<SensorKind, boolean>);
  row[kind] = !(row[kind] ?? false);
  seeded.perPhase[phase] = row;
  normalizeSensorsDraft();
}

// J-STAGE3-CONSISTENCY.G7 — shared composable so this card + Page 3.1
// agree on the inert reasoning (Rule #23 single source — drift would
// re-open the F36-on-UX-state class). The composable returns a single
// reactive boolean: TRUE iff the operator disabled at least one
// GPS/Baro/Mag cell AND the chosen nav backend is `truth`/`noisy`
// (non-fusing — ignores the per-phase aiding gate). The card surfaces
// this as a single banner above the matrix rather than per-cell
// fading (the composable doesn't compute per-cell inertness).
const inertNavBackendName = useNavSensorGateBackendName();

// H7 (Rule #41 + #88): true when the nav backend is truth/noisy — the
// entire per-phase matrix is inert regardless of cell states. The
// existing `phaseGateInert` only fires when ≥1 cell is disabled AND
// backend is non-fusing, which hides the problem when all cells are
// at their default (enabled) state.
const nonFusingBackend = computed<boolean>(() => {
  const backend = gnc.draft.navigation?.backend ?? null;
  return backend === "truth" || backend === "noisy";
});

function isPhaseSensorActive(phase: SensorPhase, kind: SensorKind): boolean {
  const row = sensors.value.perPhase?.[phase];
  return row?.[kind] ?? false;
}

function isCellInert(kind: SensorKind): boolean {
  if (kind === BACKBONE_SENSOR) return false;
  return nonFusingBackend.value;
}

function phaseCellTitle(
  phase: SensorPhase,
  kind: SensorKind,
  label: string,
): string | undefined {
  if (isReadOnly.value) return t("gncSensorsCard.readOnlyControl");
  if (kind === BACKBONE_SENSOR) return t("gncSensorsCard.backboneLocked");
  if (!isCellInert(kind)) return undefined;
  return t("gncSensorsCard.inertCell", {
    backend: inertNavBackendName.value ?? "?",
    sensor: label,
    phase: t(`gncSensorsCard.phase.${phase}`),
  });
}

// ── Noise multiplier sliders ─────────────────────────────────────────

function updateNoiseMultiplier(kind: SensorKind, value: number): void {
  if (isReadOnly.value) return;
  // Clamp at the UI floor — never let a 0 reach the wire.
  const clamped = Math.max(
    MIN_NOISE_MULTIPLIER,
    Math.min(MAX_NOISE_MULTIPLIER, value),
  );
  ensureSeed().noiseMultipliers[kind] = clamped;
  normalizeSensorsDraft();
}

// J-R7.D1-NOISE-MULT — shared composable so the slider greying logic
// matches the warning summary on Page 3.1 (Rule #23 single source).
const sliderInertForKind = useNoiseMultiplierInertForSlider();
const noiseMultiplierInert = useNoiseMultiplierInert();

function isNoiseMultiplierInert(kind: SensorKind): boolean {
  return sliderInertForKind.value(kind);
}

function noiseMultiplierTitle(kind: SensorKind): string | undefined {
  if (isReadOnly.value) return t("gncSensorsCard.readOnlyControl");
  if (!isNoiseMultiplierInert(kind)) return undefined;
  return t("gncSensorsCard.inertSlider", {
    backend: inertNavBackendName.value ?? "?",
  });
}

// ── Summary text (Rule #36 honest) ───────────────────────────────────

const activeSensorsByPhase = computed<Record<SensorPhase, number>>(() => {
  const out: Record<SensorPhase, number> = { boost: 0, coast: 0, terminal: 0 };
  for (const phase of PHASES) {
    let count = 0;
    for (const s of SENSORS) {
      if (isPhaseSensorActive(phase, s.id)) count += 1;
    }
    out[phase] = count;
  }
  return out;
});

const summaryText = computed<string>(() => {
  const m = sensors.value.mode;
  const b = activeSensorsByPhase.value.boost;
  const c = activeSensorsByPhase.value.coast;
  const tt = activeSensorsByPhase.value.terminal;
  return `${m} · B${b}/C${c}/T${tt}`;
});

// ── Inert summary banners (Rule #41 RULE41-EXT) ──────────────────────

const showPhaseGateBanner = computed<boolean>(() => nonFusingBackend.value);

const showNoiseMultiplierBanner = computed<boolean>(
  () => noiseMultiplierInert.value.hasInertSliders,
);

// ── J-GNC-LIVE-LAB.SENSORS-EXPERT — chip catalog + override editor ───
//
// The casual operator can stop at the `mode + matrix + noise` set above.
// When they switch to `library`/`custom` they want to pick the actual
// part + tune its sigmas — that's the `chipRef` + `overrides` layer.
//
// All helpers + OVERRIDE_FIELDS shapes mirror Page31Sensors.vue verbatim
// (Rule #23 reuse — the Pydantic + C++ resolver consumes the same wire
// shape, so any drift between the two surfaces would 422 the run AND
// break Rule #14 cross-language parity). The legacy page is scheduled
// for hard-delete (J-GNC-LIVE-LAB.HARD-DELETE) once all expert tiers
// land, at which point this becomes the single source.

const library = ref<SensorLibraryResponse | null>(null);
const libraryLoading = ref<boolean>(false);
const libraryError = ref<string | null>(null);

async function ensureLibraryLoaded(): Promise<void> {
  if (library.value !== null || libraryLoading.value) return;
  libraryLoading.value = true;
  libraryError.value = null;
  try {
    library.value = await fetchSensorLibrary();
  } catch (err) {
    // Rule #13 fail-loud — operator sees the error instead of an empty
    // dropdown that looks like "no chips available" silently.
    libraryError.value = err instanceof Error ? err.message : String(err);
  } finally {
    libraryLoading.value = false;
  }
}

// Trigger lazy fetch when mode flips off ideal. The mode setter is the
// canonical entry; we wrap it to also kick the fetch.
const _selectModeBase = selectMode;
function selectModeWithLazyFetch(mode: SensorMode): void {
  _selectModeBase(mode);
  if (mode !== "ideal") void ensureLibraryLoaded();
}

// All five Config shapes share `chipRef?: string | null` + `overrides?:
// ... | null`, so we type-erase to the shared slot shape (same trick
// Page31Sensors uses — keeps the type checker happy on the
// discriminated `ImuConfig | BaroConfig | …` union without forcing a
// per-kind switch).
type SlotShape = { chipRef?: string | null; overrides?: unknown };

function readSlot(kind: SensorKind): SlotShape | null {
  return (
    (sensors.value as unknown as Record<SensorKind, SlotShape | null>)[kind] ??
    null
  );
}

function setChipRef(kind: SensorKind, chipId: string | null): void {
  if (isReadOnly.value) return;
  // Every real estimator propagates from the inertial backbone. Do not admit
  // a state the runner would have to replace with an undisclosed generic IMU.
  if (kind === BACKBONE_SENSOR && chipId === null) return;
  const seeded = ensureSeed();
  const slot = ((seeded as unknown as Record<SensorKind, SlotShape | null>)[
    kind
  ] ?? {}) as SlotShape;
  if (chipId === null && sensors.value.mode === "library") {
    (seeded as unknown as Record<SensorKind, SlotShape | null>)[kind] = null;
    for (const phase of PHASES) seeded.perPhase[phase][kind] = false;
  } else {
    (seeded as unknown as Record<SensorKind, SlotShape>)[kind] = {
      ...slot,
      chipRef: chipId,
    };
    if (chipId === null && !slot.overrides) {
      for (const phase of PHASES) seeded.perPhase[phase][kind] = false;
    }
  }
  normalizeSensorsDraft();
}

function selectedChip(kind: SensorKind): Record<string, unknown> | null {
  if (!library.value) return null;
  const slot = readSlot(kind);
  const ref = slot?.chipRef;
  if (!ref) return null;
  const list = (library.value.sensors[kind] ?? []) as ReadonlyArray<{
    id: string;
  }>;
  const hit = list.find((c) => c.id === ref);
  return (hit as unknown as Record<string, unknown>) ?? null;
}

function chipOptionsFor(
  kind: SensorKind,
): ReadonlyArray<{ id: string; name: string }> {
  if (!library.value) return [];
  return library.value.sensors[kind] as unknown as ReadonlyArray<{
    id: string;
    name: string;
  }>;
}

// OVERRIDE_FIELDS — bit-exact mirror of Page31Sensors. Each entry maps
// a number input onto a resolver-consumed field on the `*Overrides` slot.
// `key` matches the TS `*Overrides` field AND its Pydantic alias exactly
// (Rule #14 — verified against gnc_config.py). `chipKey` is the snake_case
// datasheet field used as the placeholder baseline. `min` mirrors the
// Pydantic domain (gt=0 ⇒ small positive, ge=0 ⇒ 0) so a typed value
// can never 422 the run (Rule #32 / Rule #14).
interface SensorTuningField {
  key: string;
  chipKey: string;
  label: string;
  unit: string;
  min: number | null;
  step: number;
}

const OVERRIDE_FIELDS = computed<Record<SensorKind, SensorTuningField[]>>(() => ({
  imu: [
    {
      key: "gyroNoiseDensityDpsRtHz",
      chipKey: "gyro_noise_density_dps_rthz",
      label: t("gncSensorsCard.ovGyroNoise"),
      unit: "dps/√Hz",
      min: 1e-4,
      step: 1e-4,
    },
    {
      key: "accelNoiseDensityUgRtHz",
      chipKey: "accel_noise_density_ug_rthz",
      label: t("gncSensorsCard.ovAccelNoise"),
      unit: "µg/√Hz",
      min: 1,
      step: 1,
    },
    {
      key: "gyroBiasStabilityDph",
      chipKey: "gyro_bias_stability_dph",
      label: t("gncSensorsCard.ovGyroBias"),
      unit: "deg/h",
      min: 0,
      step: 0.1,
    },
    {
      key: "accelBiasStabilityMg",
      chipKey: "accel_bias_stability_mg",
      label: t("gncSensorsCard.ovAccelBias"),
      unit: "mg",
      min: 0,
      step: 0.1,
    },
    // J-IMU-UI (2026-07-10) — the 4 remaining operator-tagged IMU fields
    // (`audience('operator')` in gnc_config.py:159–166) that were wireable
    // end-to-end but silently absent from the wizard. Adding them here closes
    // the primary Rule #47 gap; the 16 expert-tagged fields (scale factor,
    // non-orthogonality, g-sensitivity, thermal, random-walk) stay in the
    // dedicated expert pane so a naive operator never sees them.
    {
      key: "gyroDynamicRangeDps",
      chipKey: "gyro_dynamic_range_dps",
      label: t("gncSensorsCard.ovGyroDynRange"),
      unit: "dps",
      min: 1,
      step: 50,
    },
    {
      key: "accelDynamicRangeG",
      chipKey: "accel_dynamic_range_g",
      label: t("gncSensorsCard.ovAccelDynRange"),
      unit: "g",
      min: 1,
      step: 1,
    },
    {
      key: "bandwidthHz",
      chipKey: "bandwidth_hz",
      label: t("gncSensorsCard.ovBandwidth"),
      unit: "Hz",
      min: 1,
      step: 10,
    },
    {
      key: "updateRateHz",
      chipKey: "update_rate_hz",
      label: t("gncSensorsCard.ovUpdateRate"),
      unit: "Hz",
      min: 1,
      step: 10,
    },
  ],
  gps: [
    {
      key: "posNoiseM",
      chipKey: "pos_noise_m",
      label: t("gncSensorsCard.ovPosNoise"),
      unit: "m",
      min: 0,
      step: 0.1,
    },
    {
      key: "velNoiseMps",
      chipKey: "vel_noise_mps",
      label: t("gncSensorsCard.ovVelNoise"),
      unit: "m/s",
      min: 0,
      step: 0.01,
    },
    {
      key: "updateRateHz",
      chipKey: "update_rate_hz",
      label: t("gncSensorsCard.ovUpdateRate"),
      unit: "Hz",
      min: 0.1,
      step: 0.1,
    },
    // J-SENSOR-CALIB-WIRE — GPS fix latency + antenna lever-arm. Latency
    // is a magnitude (min 0); lever-arm components are signed offsets from
    // the CG (min null). All ride the collapsed override pane (opt-in).
    {
      key: "latencyMs",
      chipKey: "latency_ms",
      label: t("gncSensorsCard.ovLatency"),
      unit: "ms",
      min: 0,
      step: 10,
    },
    {
      key: "leverArmXM",
      chipKey: "lever_arm_x_m",
      label: t("gncSensorsCard.ovLeverArmX"),
      unit: "m",
      min: null,
      step: 0.05,
    },
    {
      key: "leverArmYM",
      chipKey: "lever_arm_y_m",
      label: t("gncSensorsCard.ovLeverArmY"),
      unit: "m",
      min: null,
      step: 0.05,
    },
    {
      key: "leverArmZM",
      chipKey: "lever_arm_z_m",
      label: t("gncSensorsCard.ovLeverArmZ"),
      unit: "m",
      min: null,
      step: 0.05,
    },
  ],
  baro: [
    {
      key: "noiseRmsPa",
      chipKey: "noise_rms_pa",
      label: t("gncSensorsCard.ovNoise"),
      unit: "Pa",
      min: 0,
      step: 0.5,
    },
  ],
  mag: [
    {
      key: "noiseRmsNt",
      chipKey: "noise_rms_nt",
      label: t("gncSensorsCard.ovNoise"),
      unit: "nT",
      min: 0,
      step: 1,
    },
    // J-SENSOR-CALIB-WIRE — hard-iron body-frame DC bias (signed, nT) +
    // soft-iron 3x3 distortion matrix (signed, dimensionless; identity =
    // no distortion). Renaudin et al. 2010 calibration model. Collapsed
    // override pane keeps the 12 calibration knobs opt-in (Rule #94).
    {
      key: "hardIronXNt",
      chipKey: "hard_iron_x_nt",
      label: t("gncSensorsCard.ovHardIronX"),
      unit: "nT",
      min: null,
      step: 100,
    },
    {
      key: "hardIronYNt",
      chipKey: "hard_iron_y_nt",
      label: t("gncSensorsCard.ovHardIronY"),
      unit: "nT",
      min: null,
      step: 100,
    },
    {
      key: "hardIronZNt",
      chipKey: "hard_iron_z_nt",
      label: t("gncSensorsCard.ovHardIronZ"),
      unit: "nT",
      min: null,
      step: 100,
    },
    {
      key: "softIronXx",
      chipKey: "soft_iron_xx",
      label: t("gncSensorsCard.ovSoftIronXx"),
      unit: "",
      min: null,
      step: 0.01,
    },
    {
      key: "softIronXy",
      chipKey: "soft_iron_xy",
      label: t("gncSensorsCard.ovSoftIronXy"),
      unit: "",
      min: null,
      step: 0.01,
    },
    {
      key: "softIronXz",
      chipKey: "soft_iron_xz",
      label: t("gncSensorsCard.ovSoftIronXz"),
      unit: "",
      min: null,
      step: 0.01,
    },
    {
      key: "softIronYx",
      chipKey: "soft_iron_yx",
      label: t("gncSensorsCard.ovSoftIronYx"),
      unit: "",
      min: null,
      step: 0.01,
    },
    {
      key: "softIronYy",
      chipKey: "soft_iron_yy",
      label: t("gncSensorsCard.ovSoftIronYy"),
      unit: "",
      min: null,
      step: 0.01,
    },
    {
      key: "softIronYz",
      chipKey: "soft_iron_yz",
      label: t("gncSensorsCard.ovSoftIronYz"),
      unit: "",
      min: null,
      step: 0.01,
    },
    {
      key: "softIronZx",
      chipKey: "soft_iron_zx",
      label: t("gncSensorsCard.ovSoftIronZx"),
      unit: "",
      min: null,
      step: 0.01,
    },
    {
      key: "softIronZy",
      chipKey: "soft_iron_zy",
      label: t("gncSensorsCard.ovSoftIronZy"),
      unit: "",
      min: null,
      step: 0.01,
    },
    {
      key: "softIronZz",
      chipKey: "soft_iron_zz",
      label: t("gncSensorsCard.ovSoftIronZz"),
      unit: "",
      min: null,
      step: 0.01,
    },
  ],
}));

function readOverride(kind: SensorKind, key: string): number | null {
  const ov = (readSlot(kind)?.overrides ?? null) as Record<
    string,
    unknown
  > | null;
  const v = ov?.[key];
  return typeof v === "number" ? v : null;
}

function overridePlaceholder(kind: SensorKind, f: SensorTuningField): string {
  // Rule #36 honest provenance — show the datasheet value behind the
  // placeholder so the operator sees what they're overriding (not a
  // blank input that hides the baseline).
  const base = selectedChip(kind)?.[f.chipKey];
  return typeof base === "number"
    ? String(base)
    : t("gncSensorsCard.ovBaseline");
}

function baselineSourceText(kind: SensorKind): string {
  const chip = selectedChip(kind);
  const ref = readSlot(kind)?.chipRef;
  if (chip || ref) {
    return t("gncSensorsCard.baselineSourceLibrary", {
      chip: String(chip?.name ?? ref),
    });
  }
  return t("gncSensorsCard.baselineSourceDefault");
}

function setOverride(
  kind: SensorKind,
  key: string,
  raw: string,
  min: number | null,
): void {
  if (isReadOnly.value) return;
  const seeded = ensureSeed();
  if (seeded.mode === "library") seeded.mode = "custom";
  const slot = ((seeded as unknown as Record<SensorKind, SlotShape | null>)[
    kind
  ] ?? {}) as SlotShape;
  const overrides = { ...((slot.overrides ?? {}) as Record<string, number>) };
  const n = parseFloat(raw);
  if (!Number.isFinite(n)) {
    // Empty / invalid ⇒ unset so the resolver falls through to the chip
    // baseline (or the C++ canonical default), not a fabricated value
    // (Rule #36 / Rule #13).
    delete overrides[key];
  } else {
    // Floor to the Pydantic domain so a typed value never 422s the run.
    // `min === null` ⇒ field unbounded below (signed error term).
    overrides[key] = min === null ? n : Math.max(min, n);
  }
  (seeded as unknown as Record<SensorKind, SlotShape>)[kind] = {
    ...slot,
    overrides: Object.keys(overrides).length > 0 ? overrides : null,
  };
  normalizeSensorsDraft();
}

// Per-sensor advanced collapse — defaults all-closed. The chip dropdown
// shows always (when mode != ideal); the OVERRIDE_FIELDS editor lives
// behind the chevron so the casual operator with just a part pick is
// not staring at 4-19 number inputs.
const overrideOpen = ref<Record<SensorKind, boolean>>({
  imu: false,
  gps: false,
  baro: false,
  mag: false,
});

function toggleOverride(kind: SensorKind): void {
  overrideOpen.value[kind] = !overrideOpen.value[kind];
}

// ── J-IMU-UI (2026-07-10) ─— Expert calibration pane for the IMU ───────
// The 16 `audience('expert')` IMU fields in `gnc_config.py::ImuOverrides`
// (scale-factor ×6, non-orthogonality ×6, g-sensitivity ×3, thermal drift
// ×2, bias random-walk ×2) close the audit's SEVERE reach gap. They live
// behind a distinct collapse (default-closed) with an explicit lab-bench
// warning, so a naive operator never encounters them by accident but a
// researcher can reach them without leaving the card (Rule #47 audience
// discipline + Rule #49 UI surface reach).
const EXPERT_OVERRIDE_FIELDS_IMU: ReadonlyArray<SensorTuningField> = [
  // Scale factors (unitless)
  { key: "accelScaleFactorX", chipKey: "accel_scale_factor_x", label: "Accel scale X", unit: "–", min: null, step: 0.0001 },
  { key: "accelScaleFactorY", chipKey: "accel_scale_factor_y", label: "Accel scale Y", unit: "–", min: null, step: 0.0001 },
  { key: "accelScaleFactorZ", chipKey: "accel_scale_factor_z", label: "Accel scale Z", unit: "–", min: null, step: 0.0001 },
  { key: "gyroScaleFactorX", chipKey: "gyro_scale_factor_x", label: "Gyro scale X", unit: "–", min: null, step: 0.0001 },
  { key: "gyroScaleFactorY", chipKey: "gyro_scale_factor_y", label: "Gyro scale Y", unit: "–", min: null, step: 0.0001 },
  { key: "gyroScaleFactorZ", chipKey: "gyro_scale_factor_z", label: "Gyro scale Z", unit: "–", min: null, step: 0.0001 },
  // Non-orthogonality (radians, small-angle)
  { key: "accelNonorthoXy", chipKey: "accel_nonortho_xy", label: "Accel non-orth XY", unit: "rad", min: null, step: 1e-5 },
  { key: "accelNonorthoXz", chipKey: "accel_nonortho_xz", label: "Accel non-orth XZ", unit: "rad", min: null, step: 1e-5 },
  { key: "accelNonorthoYz", chipKey: "accel_nonortho_yz", label: "Accel non-orth YZ", unit: "rad", min: null, step: 1e-5 },
  { key: "gyroNonorthoXy", chipKey: "gyro_nonortho_xy", label: "Gyro non-orth XY", unit: "rad", min: null, step: 1e-5 },
  { key: "gyroNonorthoXz", chipKey: "gyro_nonortho_xz", label: "Gyro non-orth XZ", unit: "rad", min: null, step: 1e-5 },
  { key: "gyroNonorthoYz", chipKey: "gyro_nonortho_yz", label: "Gyro non-orth YZ", unit: "rad", min: null, step: 1e-5 },
  // Gyroscope g-sensitivity (rad/s per g)
  { key: "gyroGSensX", chipKey: "gyro_g_sens_x", label: "Gyro g-sens X", unit: "rad/s/g", min: null, step: 1e-5 },
  { key: "gyroGSensY", chipKey: "gyro_g_sens_y", label: "Gyro g-sens Y", unit: "rad/s/g", min: null, step: 1e-5 },
  { key: "gyroGSensZ", chipKey: "gyro_g_sens_z", label: "Gyro g-sens Z", unit: "rad/s/g", min: null, step: 1e-5 },
  // Thermal bias drift (per °C)
  { key: "accelBiasDriftPerC", chipKey: "accel_bias_drift_per_c", label: "Accel drift/°C", unit: "m/s²/°C", min: null, step: 1e-5 },
  { key: "gyroBiasDriftPerC", chipKey: "gyro_bias_drift_per_c", label: "Gyro drift/°C", unit: "rad/s/°C", min: null, step: 1e-5 },
  // Bias random-walk amplitude spectral density
  { key: "gyroBiasRwDensity", chipKey: "gyro_bias_rw_density", label: "Gyro bias RW", unit: "(rad/s)/√s", min: 0, step: 1e-6 },
  { key: "accelBiasRwDensity", chipKey: "accel_bias_rw_density", label: "Accel bias RW", unit: "(m/s²)/√s", min: 0, step: 1e-6 },
];

const imuExpertOpen = ref<boolean>(false);
function toggleImuExpert(): void {
  imuExpertOpen.value = !imuExpertOpen.value;
}

// Show the chip + override section only when mode != 'ideal'. The
// `ideal` mode rejects chip refs server-side (sensor_resolver returns
// truth values), so showing the picker would be UI theatre (Rule #16).
const showChipSection = computed<boolean>(() => sensors.value.mode !== "ideal");
const explicitMeasurementCovariance = computed<boolean>(() => {
  const diag = gnc.draft.navigation?.ekfRDiag;
  return Array.isArray(diag) && diag.length > 0;
});

// J-GNC-LIVE-LAB.SENSORS-EXPERT — eager library fetch when the draft ALREADY
// arrives in a chip-bearing mode (library/custom) without the operator ever
// clicking the mode button. The lazy `selectModeWithLazyFetch` only fires on a
// click, so a CATALOG-loaded draft (e.g. Qabthah1's `library` reference suite,
// chipRef=bmi088 …) would render empty chip dropdowns: the bound chipRef has
// no matching <option> until the library resolves. Watch the resolved mode
// (immediate) so the fetch kicks the moment a non-ideal mode is present from
// any source — click, catalog projection, or persisted draft rehydrate.
watch(
  () => sensors.value.mode,
  (mode) => {
    if (mode !== "ideal") void ensureLibraryLoaded();
  },
  { immediate: true },
);
</script>

<template>
  <section
    class="space-y-3 rounded-lg border border-line/80 bg-graphite-surface/85 p-3 shadow-[0_14px_32px_rgba(0,0,0,0.22)] transition-colors"
    :class="{
      'border-accent/45 shadow-[0_16px_38px_rgba(0,0,0,0.28)]': active,
    }"
    :data-card="'sensors'"
    :data-active-edge="active ? 'true' : 'false'"
  >
    <!-- ── Header ─────────────────────────────────────────────────── -->
    <header
      class="flex items-center justify-between gap-2 border-b border-line/60 pb-2"
    >
      <h3
        class="text-xs font-semibold uppercase tracking-wide text-text-secondary"
      >
        {{ t("gncSensorsCard.title") }}
      </h3>
      <span
        class="shrink-0 rounded border border-line/70 bg-graphite-panel px-2 py-0.5 font-mono text-3xs text-text-secondary"
        data-state="summary"
      >
        {{ summaryText }}
      </span>
    </header>

    <!-- ── Realism mode picker (3 chips) ──────────────────────────── -->
    <div
      class="space-y-1.5"
      data-section="mode"
    >
      <p class="text-3xs leading-relaxed text-text-secondary">
        {{ t("gncSensorsCard.modeHelp") }}
      </p>
      <div class="flex flex-wrap gap-1.5">
        <button
          v-for="mode in ['ideal', 'library', 'custom'] as SensorMode[]"
          :key="mode"
          type="button"
          class="rounded-md border px-2.5 py-1 text-3xs font-medium transition-colors hover:border-accent hover:text-accent disabled:cursor-not-allowed disabled:opacity-100"
          :class="
            sensors.mode === mode
              ? 'border-accent bg-accent/[0.18] text-accent shadow-[0_0_0_1px_rgba(77,208,225,0.34),0_0_18px_rgba(77,208,225,0.12)] disabled:border-accent disabled:bg-accent/[0.18] disabled:text-accent'
              : 'border-line bg-graphite-panel text-text-secondary disabled:border-line disabled:bg-graphite-panel disabled:text-text-secondary'
          "
          :aria-pressed="sensors.mode === mode"
          :data-mode="mode"
          :data-selected="sensors.mode === mode ? 'true' : 'false'"
          :disabled="isReadOnly"
          :title="isReadOnly ? t('gncSensorsCard.readOnlyControl') : undefined"
          @click="selectModeWithLazyFetch(mode)"
        >
          {{ t(`gncSensorsCard.mode.${mode}`) }}
        </button>
      </div>
    </div>

    <!--
      J-GNC-LIVE-LAB.SENSORS-EXPERT — chip catalog picker + override
      editor. Shown only when mode != 'ideal' (`ideal` rejects chip
      refs server-side, so the picker would be UI theatre — Rule #16).
      Per-sensor block: chip dropdown (always visible when the section
      is on) + OVERRIDE_FIELDS editor (collapsed by default — Rule #94
      progressive disclosure).
    -->
    <div
      v-if="showChipSection"
      class="space-y-2 border-t border-line/60 pt-3"
      data-section="chip-catalog"
      data-layout-section="sensor-parts"
      data-rule94-surface="sensors-chip-catalog"
    >
      <div class="flex items-center justify-between gap-2">
        <h4
          class="text-3xs font-semibold uppercase tracking-wide text-text-secondary"
        >
          {{ t("gncSensorsCard.partsTitle") }}
        </h4>
        <span class="font-mono text-3xs text-text-secondary">
          {{ summaryText }}
        </span>
      </div>
      <p class="text-3xs leading-relaxed text-text-secondary">
        {{ t("gncSensorsCard.chipCatalogHelp") }}
      </p>
      <p
        v-if="explicitMeasurementCovariance"
        class="rounded border border-warning/35 bg-warning/[0.06] px-2 py-1 text-3xs leading-relaxed text-warning"
        data-state="measurement-covariance-precedence"
      >
        {{ t("gncSensorsCard.measurementCovariancePrecedence") }}
      </p>
      <p
        class="rounded border border-line/70 bg-graphite-deeper/55 px-2 py-1 text-3xs leading-relaxed text-text-secondary"
        data-state="deterministic-trial-disclosure"
      >
        {{ t("gncSensorsCard.deterministicTrialDisclosure") }}
      </p>
      <p
        v-if="libraryLoading"
        class="text-3xs text-text-secondary"
        data-state="library-loading"
      >
        {{ t("gncSensorsCard.libraryLoading") }}
      </p>
      <p
        v-if="libraryError"
        class="text-3xs text-error"
        data-state="library-error"
      >
        {{ t("gncSensorsCard.libraryError") }}: {{ libraryError }}
      </p>
      <div
        class="space-y-1.5"
        data-list="sensor-parts"
      >
        <div
          v-for="s in SENSORS"
          :key="s.id"
          class="overflow-hidden rounded-md border border-line/70 bg-graphite-deeper/55"
          :data-chip-row="s.id"
        >
          <div
            class="grid grid-cols-[3rem_minmax(0,1fr)_2rem] items-center gap-2 px-2 py-1.5"
          >
            <label
              :for="`chip-${s.id}`"
              class="text-3xs font-medium text-text-primary"
            >
              {{ s.label }}
            </label>
            <select
              :id="`chip-${s.id}`"
              :value="readSlot(s.id)?.chipRef || ''"
              :disabled="isReadOnly || libraryLoading || library === null"
              :data-field="`chip-${s.id}`"
              class="min-w-0 rounded-md border border-line bg-graphite-surface px-2 py-1 text-3xs text-text-primary disabled:cursor-not-allowed disabled:border-warning-foreground/30 disabled:bg-warning-foreground/[0.04] disabled:text-text-primary disabled:opacity-100 disabled:[-webkit-text-fill-color:var(--color-text-primary)]"
              @change="
                (ev) =>
                  setChipRef(
                    s.id,
                    (ev.target as HTMLSelectElement).value || null,
                  )
              "
            >
              <option v-if="s.id !== BACKBONE_SENSOR" value="">
                {{ t("gncSensorsCard.chipNone") }}
              </option>
              <option
                v-for="chip in chipOptionsFor(s.id)"
                :key="chip.id"
                :value="chip.id"
              >
                {{ chip.name }}
              </option>
            </select>
            <button
              type="button"
              class="grid h-7 w-7 place-items-center rounded-md border border-line bg-graphite-surface text-text-secondary transition-colors hover:border-accent hover:bg-accent/10 hover:text-accent focus:outline-none focus-visible:ring-1 focus-visible:ring-accent disabled:cursor-not-allowed disabled:border-warning-foreground/30 disabled:bg-warning-foreground/[0.04] disabled:text-text-primary disabled:opacity-100"
              :aria-expanded="overrideOpen[s.id]"
              :aria-label="`${isReadOnly ? t('gncSensorsCard.inspectOverrides') : t('gncSensorsCard.overrides')} · ${s.label}`"
              :title="isReadOnly ? t('gncSensorsCard.inspectOverrides') : t('gncSensorsCard.overrides')"
              :data-action="`toggle-override-${s.id}`"
              :data-readonly-inspect="isReadOnly ? 'true' : undefined"
              @click="toggleOverride(s.id)"
            >
              <component
                :is="overrideOpen[s.id] ? ChevronDown : SlidersHorizontal"
                :size="12"
                :stroke-width="1.7"
                aria-hidden="true"
              />
              <span class="sr-only">{{ t("gncSensorsCard.overrides") }}</span>
            </button>
          </div>
          <div
            v-if="overrideOpen[s.id]"
            class="grid grid-cols-2 gap-1.5 border-t border-line/60 bg-graphite-panel/60 px-2 py-2"
            :data-state="`override-open-${s.id}`"
          >
            <p
              class="col-span-2 rounded border border-line/70 bg-graphite-deeper/55 px-2 py-1 text-3xs leading-relaxed text-text-secondary"
              :data-state="`baseline-source-${s.id}`"
            >
              {{ baselineSourceText(s.id) }}
            </p>
            <div
              v-for="f in OVERRIDE_FIELDS[s.id]"
              :key="f.key"
              class="flex min-w-0 flex-col gap-0.5"
            >
              <label
                :for="`ov-${s.id}-${f.key}`"
                class="truncate text-3xs text-text-secondary"
              >
                {{ f.label }}
                <span class="text-text-secondary">({{ f.unit }})</span>
              </label>
              <input
                :id="`ov-${s.id}-${f.key}`"
                type="number"
                :placeholder="overridePlaceholder(s.id, f)"
                :step="f.step"
                :min="f.min ?? undefined"
                :value="readOverride(s.id, f.key) ?? ''"
                :data-field="`override-${s.id}-${f.key}`"
                :disabled="isReadOnly"
                :title="isReadOnly ? t('gncSensorsCard.readOnlyControl') : undefined"
                class="min-w-0 rounded-md border border-line bg-graphite-surface px-2 py-1 font-mono text-3xs text-text-primary placeholder:text-text-secondary disabled:cursor-not-allowed disabled:border-warning-foreground/30 disabled:bg-warning-foreground/[0.04] disabled:text-text-primary disabled:opacity-100 disabled:[-webkit-text-fill-color:var(--color-text-primary)]"
                @input="
                  (ev) =>
                    setOverride(
                      s.id,
                      f.key,
                      (ev.target as HTMLInputElement).value,
                      f.min,
                    )
                "
              >
            </div>
            <!-- J-IMU-UI — Expert calibration pane. Renders only for the
                 IMU row; default-closed with an explicit lab-bench warning.
                 Rule #47 audience discipline: the 16 expert-tagged fields
                 stay reachable but visually gated so a naive operator does
                 not stumble into scale-factor / non-orthogonality knobs. -->
            <div
              v-if="s.id === 'imu'"
              class="col-span-2 mt-1 rounded-md border border-line/70 bg-graphite-deeper/60"
              data-state="imu-expert-pane"
            >
              <button
                type="button"
                class="flex w-full items-center justify-between gap-2 px-2 py-1 text-3xs text-text-secondary transition-colors hover:text-accent"
                :aria-expanded="imuExpertOpen"
                data-action="toggle-imu-expert"
                @click="toggleImuExpert"
              >
                <span class="font-semibold uppercase tracking-wide">
                  {{ t('gncSensorsCard.imuExpertTitle') }}
                </span>
                <component
                  :is="imuExpertOpen ? ChevronDown : ChevronRight"
                  :size="12"
                  :stroke-width="1.7"
                  aria-hidden="true"
                />
              </button>
              <div
                v-if="imuExpertOpen"
                class="grid grid-cols-2 gap-1.5 border-t border-line/60 px-2 py-2"
                data-state="imu-expert-open"
              >
                <p
                  class="col-span-2 rounded border border-warning-foreground/40 bg-warning-foreground/[0.06] px-2 py-1 text-3xs leading-relaxed text-warning-foreground"
                  data-state="imu-expert-warning"
                >
                  {{ t('gncSensorsCard.imuExpertWarning') }}
                </p>
                <div
                  v-for="f in EXPERT_OVERRIDE_FIELDS_IMU"
                  :key="f.key"
                  class="flex min-w-0 flex-col gap-0.5"
                >
                  <label
                    :for="`ov-imu-expert-${f.key}`"
                    class="truncate text-3xs text-text-secondary"
                  >
                    {{ f.label }}
                    <span class="text-text-secondary">({{ f.unit }})</span>
                  </label>
                  <input
                    :id="`ov-imu-expert-${f.key}`"
                    type="number"
                    :placeholder="overridePlaceholder('imu', f)"
                    :step="f.step"
                    :min="f.min ?? undefined"
                    :value="readOverride('imu', f.key) ?? ''"
                    :data-field="`override-imu-${f.key}`"
                    :disabled="isReadOnly"
                    :title="isReadOnly ? t('gncSensorsCard.readOnlyControl') : undefined"
                    class="min-w-0 rounded-md border border-line bg-graphite-surface px-2 py-1 font-mono text-3xs text-text-primary placeholder:text-text-secondary disabled:cursor-not-allowed disabled:border-warning-foreground/30 disabled:bg-warning-foreground/[0.04]"
                    @input="
                      (ev) =>
                        setOverride(
                          'imu',
                          f.key,
                          (ev.target as HTMLInputElement).value,
                          f.min,
                        )
                    "
                  >
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- ── Per-phase × per-sensor matrix (3 × 4) ──────────────────── -->
    <div
      class="space-y-2 border-t border-line/60 pt-3"
      data-section="matrix"
      data-layout-section="phase-use"
    >
      <div class="flex items-center justify-between gap-2">
        <h4
          class="text-3xs font-semibold uppercase tracking-wide text-text-secondary"
        >
          {{ t("gncSensorsCard.phaseUseTitle") }}
        </h4>
        <span
          v-if="nonFusingBackend"
          class="inline-flex items-center rounded border border-warning-foreground/40 bg-warning-foreground/10 px-1 py-0.5 text-[9px] font-mono uppercase tracking-wide text-warning-foreground"
          data-rule88-banner
          data-audience="inert"
          :aria-label="
            t('gncSensorsCard.matrixInertBadgeAria', {
              backend: inertNavBackendName ?? '?',
            })
          "
        >{{ t("gncSensorsCard.matrixInertBadge") }}</span>
      </div>
      <p class="text-3xs leading-relaxed text-text-secondary">
        {{ t("gncSensorsCard.matrixHelp") }}
      </p>
      <div
        v-if="showPhaseGateBanner"
        class="rounded-md border border-warning-foreground/30 bg-warning-foreground/5 px-2 py-1 text-3xs leading-snug text-warning-foreground"
        data-state="phase-gate-banner"
      >
        {{
          t("gncSensorsCard.phaseGateBanner", {
            backend: inertNavBackendName ?? "?",
          })
        }}
      </div>
      <table
        class="w-full table-fixed overflow-hidden rounded-md border border-line/70 bg-graphite-deeper/55 text-3xs"
        data-table="matrix"
      >
        <thead>
          <tr class="border-b border-line/60">
            <th class="px-2 py-1.5 text-left font-normal text-text-secondary">
              &nbsp;
            </th>
            <th
              v-for="s in SENSORS"
              :key="s.id"
              class="px-1 py-1.5 text-center font-normal text-text-secondary"
            >
              {{ s.label }}
            </th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="phase in PHASES"
            :key="phase"
            class="border-b border-line/40 last:border-b-0"
          >
            <td class="px-2 py-1.5 text-left text-text-primary">
              {{ t(`gncSensorsCard.phase.${phase}`) }}
            </td>
            <td
              v-for="s in SENSORS"
              :key="s.id"
              class="px-1 py-1.5 text-center"
            >
              <button
                type="button"
                class="mx-auto grid h-6 w-6 place-items-center rounded-md border text-[10px] leading-none transition-colors"
                :class="[
                  isPhaseSensorActive(phase, s.id)
                    ? 'border-accent bg-accent/10 text-accent'
                    : 'border-line bg-graphite-panel text-text-secondary',
                  s.id === BACKBONE_SENSOR
                    ? 'cursor-not-allowed border-accent/45 bg-accent/[0.08] text-accent opacity-100'
                    : isCellInert(s.id)
                      ? 'cursor-not-allowed border-warning-foreground/45 bg-warning-foreground/[0.08] text-warning-foreground opacity-100'
                      : 'cursor-pointer hover:border-accent/60',
                ]"
                :disabled="
                  isReadOnly || s.id === BACKBONE_SENSOR || isCellInert(s.id)
                "
                :data-cell="`${phase}-${s.id}`"
                :data-active="
                  isPhaseSensorActive(phase, s.id) ? 'true' : 'false'
                "
                :data-inert="isCellInert(s.id) ? 'true' : undefined"
                :title="phaseCellTitle(phase, s.id, s.label)"
                @click="togglePhaseSensor(phase, s.id)"
              >
                {{ isPhaseSensorActive(phase, s.id) ? "●" : "○" }}
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- ── Noise multiplier sliders (4) ───────────────────────────── -->
    <div
      class="space-y-2 border-t border-line/60 pt-3"
      data-section="multipliers"
      data-layout-section="noise-injection"
    >
      <h4
        class="text-3xs font-semibold uppercase tracking-wide text-text-secondary"
      >
        {{ t("gncSensorsCard.noiseTitle") }}
      </h4>
      <p class="text-3xs leading-relaxed text-text-secondary">
        {{ t("gncSensorsCard.multipliersHelp") }}
      </p>
      <div
        v-if="showNoiseMultiplierBanner"
        class="rounded-md border border-warning-foreground/30 bg-warning-foreground/5 px-2 py-1 text-3xs leading-snug text-warning-foreground"
        data-state="multiplier-inert-banner"
      >
        {{
          t("gncSensorsCard.inertBanner", {
            backend: inertNavBackendName ?? "?",
          })
        }}
      </div>
      <div
        v-for="s in SENSORS"
        :key="s.id"
        class="grid grid-cols-[3rem_minmax(0,1fr)_3.25rem] items-center gap-2 rounded-md border px-1 py-1 transition-colors"
        :class="
          isNoiseMultiplierInert(s.id)
            ? 'border-warning-foreground/25 bg-warning-foreground/[0.04]'
            : 'border-transparent bg-transparent'
        "
        :data-multiplier-row="s.id"
        :data-inert-row="isNoiseMultiplierInert(s.id) ? 'true' : undefined"
      >
        <label
          class="text-3xs"
          :class="
            isNoiseMultiplierInert(s.id)
              ? 'text-warning-foreground'
              : 'text-text-primary'
          "
        >
          {{ s.label }}
        </label>
        <input
          type="range"
          :min="MIN_NOISE_MULTIPLIER"
          :max="MAX_NOISE_MULTIPLIER"
          :step="STEP_NOISE_MULTIPLIER"
          :value="sensors.noiseMultipliers[s.id] ?? 1.0"
          :disabled="isReadOnly || isNoiseMultiplierInert(s.id)"
          :title="noiseMultiplierTitle(s.id)"
          :data-field="`multiplier-${s.id}`"
          :data-inert="isNoiseMultiplierInert(s.id) ? 'true' : undefined"
          class="min-w-0 accent-accent disabled:cursor-not-allowed disabled:opacity-100"
          @input="
            (ev) =>
              updateNoiseMultiplier(
                s.id,
                Number((ev.target as HTMLInputElement).value),
              )
          "
        >
        <span
          class="text-right font-mono text-3xs"
          :class="
            isNoiseMultiplierInert(s.id)
              ? 'text-warning-foreground'
              : 'text-text-primary'
          "
        >
          ×{{ (sensors.noiseMultipliers[s.id] ?? 1.0).toFixed(2) }}
        </span>
      </div>
    </div>
  </section>
</template>
