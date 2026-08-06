<script setup lang="ts">
/**
 * Stage 1.7 — Aerodynamics (DESIGN_VISION §3.1, §3.3).
 *
 * Auto-derives the aero preset from family (Page 1.0) + fin location
 * (Page 1.3) via `deriveAeroPreset()`. The operator can override with
 * a custom CSV or empty tables. J-R7.31.1 removed the manual 6-card
 * preset picker (Rule #15 — preset duplicated family + finLocation).
 *
 * R3.8.7 — Hypersonic / real-gas correction toggle. Wired end-to-end to the
 * simulator's `AerodynamicsModel.apply_high_mach_correction` flag via the
 * `RunRequest.enable_high_mach_corrections` field. The toggle is honest: it
 * actually changes the trajectory above Mach 5 (see
 * `test_high_mach_toggle_e2e.py` for the parity contract).
 *
 * @req SR-AER-HMA-003
 */
import {
  computed,
  inject,
  nextTick,
  ref,
  watch,
  watchEffect,
  type Ref,
} from "vue";
import {
  Check,
  FileText,
  Upload,
  Flame,
  Compass,
  RotateCcw,
  Move3D,
  Wind,
  X,
  RotateCw,
  Plus,
  Trash2,
  Table2,
  Lock,
  ChevronUp,
} from "lucide-vue-next";
import WizardPageHeader from "@/components/wizard/WizardPageHeader.vue";
import { t } from "@/i18n/useI18n";
import WizardFooter from "@/components/wizard/WizardFooter.vue";
import CardPicker from "@/components/wizard/CardPicker.vue";
import StageTabPicker from "@/components/wizard/StageTabPicker.vue";
import CatalogDataStatusPanel from "@/views/stage1/CatalogDataStatusPanel.vue";
import AerodynamicReferenceDimensionsCard from "@/views/stage1/AerodynamicReferenceDimensionsCard.vue";
import type { AeroStatus, CatalogCsvStatus } from "@/api/rockets";
import SaveScenarioDialog from "@/components/wizard/SaveScenarioDialog.vue";
import AeroValidationPanel from "@/views/stage1/AeroValidationPanel.vue";
import {
  validateAeroOverride,
  type AeroValidationResult,
} from "@/lib/aero/aeroOverrideValidator";
import {
  AERO_AUTHOR_TABLE_DEFS,
  cloneAeroAuthorTable,
  defaultAeroAuthorTables,
  loadCatalogAeroAuthorTables,
  type AeroAuthorTableDraft,
  type AeroAuthorTableDef,
  type AeroAuthorTableKind,
} from "@/composers/loadCatalogAeroTables";

// J-CAT-DOMAIN-SPLIT (2026-06-21) — Page 1.5 owns the AERODYNAMIC catalog
// CSVs only. `thrust_curve` moved to Page 1.3 where the operator already
// authors thrust + Isp; an operator on the aero page should not be
// wondering why a missing thrust row turned the catalog banner amber.
const AERO_CATALOG_KINDS: ReadonlyArray<CatalogCsvStatus["kind"]> = [
  "aero_coeffs",
  "damping_coeffs",
  "roll_aero",
  "ca_3d_motor_on",
  "ca_3d_motor_off",
  "fin_deflection",
  "fin_deflection_drag",
  "launcher_support_caa",
];
import { useVehicleStore } from "@/stores/useVehicleStore";
import { usePerStageAuthoring } from "@/composables/usePerStageAuthoring";
import {
  SPIN_DEFAULTS,
  WIZARD_PAGES,
  buildDefaultAerodynamics,
} from "@/types/vehicle";
import type {
  AerodynamicsSpec,
  AeroTableOverride,
  AeroTableOverrideKind,
  CaAnglePolicy,
  DampingCoefficientRateUnits,
  ParsedAeroGrid,
  SideslipAnglePolicy,
  StabilizationMode,
} from "@/types/vehicle";
import { AeroCsvParseError, parseAeroCsv } from "@/utils/aeroCsvParser";
import { deriveAeroPreset } from "@/composers/deriveAeroPreset";
import {
  DEFAULT_ENABLE_HIGH_MACH_CORRECTIONS,
  resolveHighMachCorrections,
} from "@/types/highMachPolicy.generated";

const vehicle = useVehicleStore();
const {
  multistage,
  activeStageIdx,
  active: aeroBase,
  stageAuthored,
  patch: patchShared,
} = usePerStageAuthoring<AerodynamicsSpec>("aerodynamics");

// J-R7.31.33 a11y closure (2026-05-25) — signed-draft guard for Page 1.7
// mirroring the Page 1.6 pattern (`page16_a11y.spec.ts` Gap #4 link).
// `signedAt` is a top-level store ref (not a draft property); read via
// `vehicle.signedAt`. Each input + button + the stabilization CardPicker
// honours this via `:disabled="isSigned"`; the bootstrap + diameter-sync
// watchers also bail when `isSigned` (Rule #15 intent-at-source, two-layer
// defense alongside the store-level `update()` guard from J-R7.31.5).
// J-CAT-LIVE §3.5 — honour the central wizard lock (catalog-reference
// mode locks every page); fall back to the legacy signed-draft guard when
// no provider is present. Keeps the `isSigned` name the template binds to.
const injectedWizardLocked = inject<Ref<boolean> | null>("wizardLocked", null);
const isSigned = computed(
  () => injectedWizardLocked?.value ?? vehicle.signedAt != null,
);
const readOnlyCopyPrefix = computed(() =>
  vehicle.signedAt !== null ? "signedReadOnly" : "readOnly",
);

/**
 * J-R7.11.4 Phase E — Per-stage authoring scope on this page.
 *
 * Multi-stage drafts own the preset, primary CSV grid, secondary tables,
 * damping basis, and coefficient policies per stage. High-Mach correction
 * and stabilization settings remain rocket-level because they describe the
 * flight policy rather than one coefficient deck. Single-stage rockets keep
 * the same authoring path through the composable's root fallback.
 *
 * @req SR-DSN-MULTISTAGE-AERO-001
 */

function defaultAeroSpec(): AerodynamicsSpec {
  // Rule #23 single source of truth — `buildDefaultAerodynamics`
  // (vehicle.ts) builds the SAME spec that `vehicleDraftFromSpec`
  // (catalog clone) + `useBaseline` (Sandbox baseline) seed, so the
  // baseline matches the live draft and an untouched clone shows no
  // phantom aero "modification" (Rule #34 / #36). The preset is
  // pre-derived from family + first-stage fin location so the
  // family-watcher below converges immediately (no re-patch).
  return buildDefaultAerodynamics(
    deriveAeroPreset(
      vehicle.draft.family,
      vehicle.draft.stages[0]?.finLocation ?? "tail",
    ),
    vehicle.draft.frame?.diameter_m ?? null,
  );
}

// J-R7.RULE94.BLANK Phase C (2026-06-07) — Operator-explicit aero
// initialisation (Rule #94 condition #1). Pre-fix this was a
// watchEffect that silently wrote a derived `AerodynamicsSpec` whenever
// the operator landed on the page with `aerodynamics === null`. The
// operator's request ("لا اريد ان تظهر اي بيانات افتراضية نهائيا")
// forbids it for SCRATCH drafts. Empty-state button below ⇒ explicit click
// ⇒ initialise. Catalog clones are handled by the rescue watcher below:
// their aero data is catalog-owned, not a blank default invented here.
function initializeAero(): void {
  // J-R7.31.33 Gap C a11y closure — Rule #15 intent-at-source.
  // Signed drafts must not bootstrap defaults (the store-layer guard at
  // useVehicleStore.update() rejects silently; this Vue-side gate bails
  // BEFORE the patch, mirroring Page16Mass.vue:178 Gap B defense-in-depth).
  if (isSigned.value) return;
  if (vehicle.draft.aerodynamics !== null) return; // idempotent
  vehicle.update({ aerodynamics: defaultAeroSpec() });
}

function hasCatalogCloneLineage(): boolean {
  return (
    vehicle.draft.cloneSource != null ||
    vehicle.draft.physicsLineage?.kind === "library-clone"
  );
}

function rescueMissingCatalogCloneAero(): void {
  if (isSigned.value) return;
  if (vehicle.draft.aerodynamics !== null) return;
  if (!hasCatalogCloneLineage()) return;
  vehicle.update({ aerodynamics: defaultAeroSpec() });
}

watch(
  () => [
    isSigned.value,
    vehicle.draft.aerodynamics,
    vehicle.draft.cloneSource,
    vehicle.draft.physicsLineage?.kind,
    vehicle.draft.family,
    vehicle.draft.stages[0]?.finLocation,
    vehicle.draft.frame?.diameter_m,
  ],
  () => rescueMissingCatalogCloneAero(),
  { immediate: true },
);

// F12-B closure (Rule #16) — auto-sync spinBodyDiameterM with frame.
//
// The init watchEffect above seeds `spinBodyDiameterM` from
// `frame.diameter_m` once. If the operator goes back to Page 1.2 and
// changes the diameter, the spin params are invisible (mode != spin)
// but stale. This watch silently syncs the hidden default so the
// value is correct when spin mode is activated later. Once the
// operator is actively editing spin params (mode == 'spin'), we stop
// auto-syncing — the visible "Reset to frame diameter" button
// handles manual resync.
watch(
  () => vehicle.draft.frame?.diameter_m,
  (newDiam) => {
    // J-R7.31.33 Gap C a11y closure — signed drafts must not auto-sync
    // (defense-in-depth: the store-layer guard already rejects, but
    // bailing here matches Page16Mass.vue Gap B's intent-at-source rule).
    if (isSigned.value) return;
    if (!vehicle.draft.aerodynamics || newDiam == null) return;
    if (vehicle.draft.aerodynamics.stabilizationMode === "spin") return;
    vehicle.update({
      aerodynamics: {
        ...vehicle.draft.aerodynamics,
        spinBodyDiameterM: newDiam,
      },
    });
  },
);

const aero = aeroBase;
const effectiveSideslipAnglePolicy = computed<SideslipAnglePolicy>(
  () => aero.value?.sideslipAnglePolicy ?? "three_dimensional_velocity",
);
const effectiveCaAnglePolicy = computed<CaAnglePolicy>(
  () => aero.value?.caAnglePolicy ?? "total_angle",
);

const stageAeroSubLabels = computed(() =>
  vehicle.draft.stages.map((s) => {
    const a = s.aerodynamics as AerodynamicsSpec | null | undefined;
    if (a?.preset === "custom-csv") return t("aeroBody.subCustomCsv");
    if (a?.preset === "empty") return t("aeroBody.subEmpty");
    const finLoc = s.finLocation ?? "tail";
    return deriveAeroPreset(vehicle.draft.family, finLoc);
  }),
);

/**
 * Patch helper — routes every stage-owned coefficient-deck field through the
 * shared composable and rocket-level flight-policy fields (high-Mach and
 * stabilization) directly to `draft.aerodynamics`.
 *
 * J-R7.AERO-CA-PERSTAGE closure (2026-05-23) — `caMultiplier` rejoins
 * `PER_STAGE_KEYS` now that `useSimStore` forwards each stage's value
 * as `stages_override[].ca_multiplier` and `presets.py` consumes it
 * via the per-stage swap branches. This closes
 * `MOCK_DEBT::wizard-per-stage-ca-multiplier`. Single-stage rockets
 * continue to use the rocket-level value (composable falls through
 * to `vehicle.update({ aerodynamics: ... })` when multistage is false).
 *
 * The `preset` per-stage routing closes Rule #16 (J-R7.11.4 Phase E
 * + the 2026-05-23 wire fix in presets.py that adds
 * `_WIZARD_AERO_PRESET_TO_CATALOG`).
 */
function patchAero(p: Partial<AerodynamicsSpec>): void {
  if (isSigned.value) return;
  const PER_STAGE_KEYS = new Set<keyof AerodynamicsSpec>([
    "preset",
    "csvFilename",
    "csvGrid",
    "aeroTableOverrides",
    "dampingUnits",
    "caMultiplier",
    "referenceDiameterM",
    "referenceAreaM2",
    "sideslipAnglePolicy",
    "caAnglePolicy",
  ]);
  const isPerStage = Object.keys(p).every((k) =>
    PER_STAGE_KEYS.has(k as keyof AerodynamicsSpec),
  );
  if (multistage.value && isPerStage) {
    patchShared(p);
  } else {
    vehicle.update({ aerodynamics: { ...vehicle.draft.aerodynamics!, ...p } });
  }
}

function updateReferenceDiameter(value: number): void {
  patchAero({ referenceDiameterM: value });
}

function updateReferenceArea(value: number | null): void {
  patchAero({ referenceAreaM2: value });
}

function updateSideslipAnglePolicy(value: string): void {
  if (value !== "three_dimensional_velocity" && value !== "axial_yaw_plane") {
    return;
  }
  patchAero({ sideslipAnglePolicy: value as SideslipAnglePolicy });
}

function updateCaAnglePolicy(value: string): void {
  if (value !== "total_angle" && value !== "pitch_plane_alpha") return;
  patchAero({ caAnglePolicy: value as CaAnglePolicy });
}

const derivedPreset = computed(() => {
  const family = vehicle.draft.family;
  const finLoc =
    vehicle.draft.stages[activeStageIdx.value]?.finLocation ?? "tail";
  return deriveAeroPreset(family, finLoc);
});

const isOverride = computed(
  () => aero.value?.preset === "custom-csv" || aero.value?.preset === "empty",
);

// Rule #16 closure (2026-05-23) — per-stage finLocation reactivity.
//
// Pre-fix this watchEffect only looked at `derivedPreset.value` (which
// pins to the ACTIVE stage). If the operator switched tab to stage #1,
// then went back to Page 1.3 and changed stage #2's finLocation from
// `tail` to `canard`, stage #2's `aerodynamics.preset` stayed at
// `tactical-tail` forever — the wire then sent the stale value to the
// runtime (per-stage aero swap on separation would use the wrong CSV).
//
// The fix iterates over every stage (multistage) or just the rocket-
// level draft (single-stage) and re-syncs the preset against the
// per-stage derived value. Custom-CSV / empty overrides stay untouched
// because they are explicit operator choices.
//
// Single-stage rockets keep bit-exact behaviour: `multistage.value`
// is false, so the loop reads `vehicle.draft.aerodynamics` exactly
// like the pre-fix watchEffect did.
//
// @req SR-DSN-MULTISTAGE-AERO-001 Rule #16 runtime reach
watchEffect(() => {
  if (!aero.value) return;
  const family = vehicle.draft.family;

  if (multistage.value) {
    let dirty = false;
    const nextStages = vehicle.draft.stages.map((s) => {
      const a = s.aerodynamics as AerodynamicsSpec | null | undefined;
      if (!a) return s;
      if (a.preset === "custom-csv" || a.preset === "empty") return s;
      const finLoc = s.finLocation ?? "tail";
      const derivedForStage = deriveAeroPreset(family, finLoc);
      if (a.preset === derivedForStage) return s;
      dirty = true;
      return { ...s, aerodynamics: { ...a, preset: derivedForStage } };
    });
    if (dirty) {
      vehicle.update({ stages: nextStages });
    }
    return;
  }

  if (isOverride.value) return;
  const derived = derivedPreset.value;
  if (aero.value.preset !== derived) {
    patch({ preset: derived });
  }
});

const FAMILY_LABEL: Record<string, string> = {
  hypersonic_glide_vehicle: "Glide vehicle",
};

function familyLabel(family: string | null): string {
  if (!family) return t("aeroBody.unknown");
  return FAMILY_LABEL[family] ?? family.replace(/_/g, " ");
}

const suggestsHighMach = computed(
  () => aero.value && derivedPreset.value === "glide",
);
const showHighMachSuggest = computed(
  () =>
    aero.value &&
    suggestsHighMach.value &&
    !aero.value.enableHighMachCorrections,
);

// ---- R3.8.9 — Stabilization mode picker --------------------------------
// Modal control architecture: the chosen mechanism dictates which
// physics + which control surface dominate the rocket's attitude
// dynamics. Only `'spin'` activates the SpinStabilizationModel; the
// other three modes are wizard-side allocator hints.
const stabilizationCards = computed(() => [
  {
    value: "fin",
    title: t("aeroBody.cardFinTitle"),
    hint: t("aeroBody.cardFinHint"),
    icon: Compass,
  },
  {
    value: "spin",
    title: t("aeroBody.cardSpinTitle"),
    hint: t("aeroBody.cardSpinHint"),
    icon: RotateCcw,
  },
  {
    value: "tvc",
    title: t("aeroBody.cardTvcTitle"),
    hint: t("aeroBody.cardTvcHint"),
    icon: Move3D,
  },
  {
    value: "rcs",
    title: t("aeroBody.cardRcsTitle"),
    hint: t("aeroBody.cardRcsHint"),
    icon: Wind,
  },
]);

// F18-A closure (Rule #18) — Physics-compatible stabilization modes.
//
// spin: Only for unguided / spin-stabilized bodies (artillery, sounding,
//       MANPADS like Stinger). Guided missiles that maneuver (ATGMs, SAMs,
//       AAMs) cannot spin — the seeker/guidance loop needs a non-rotating
//       reference. Lift-dependent vehicles (HGV, cruise) lose their
//       aerodynamic trim surface authority while spinning.
//
// tvc:  Requires a gimbaled nozzle — large vehicles (TBM, launch vehicle,
//       HGV boost phase) and some SAMs. Not available on small tactical
//       rounds (ATGMs, artillery) that lack engine gimbal hardware.
//
// rcs:  Exo-atmospheric pointing (TBM terminal, HGV coast, launch vehicle
//       upper stages). Ineffective in dense atmosphere (no lever arm vs.
//       aero forces), pointless for artillery/sounding.
//
// fin:  Universal — works for everything in atmosphere.
//
// @req SR-AER-SPIN-005 Rule #18
const STABILIZATION_COMPAT: Record<string, Set<string>> = {
  artillery_rocket: new Set(["fin", "spin"]),
  manpads: new Set(["fin", "spin"]),
  single_stage_tactical: new Set(["fin", "spin", "tvc"]),
  anti_tank_atgm: new Set(["fin"]),
  air_to_ground_atgm: new Set(["fin"]),
  surface_to_air_atbm: new Set(["fin", "tvc"]),
  surface_to_air_long_range: new Set(["fin", "tvc"]),
  surface_to_air_multirole: new Set(["fin", "tvc"]),
  air_to_air_short_range: new Set(["fin", "tvc"]),
  air_to_air_medium_range: new Set(["fin", "tvc"]),
  anti_ship_missile: new Set(["fin", "tvc"]),
  anti_radiation_missile: new Set(["fin", "tvc"]),
  cruise_missile: new Set(["fin"]),
  loitering_munition: new Set(["fin"]),
  hypersonic_glide_vehicle: new Set(["fin", "tvc", "rcs"]),
  tactical_ballistic_missile: new Set(["fin", "tvc", "rcs"]),
};

const disabledStabilizationModes = computed(() => {
  // J-R7.31.33 Gap C a11y closure — signed drafts disable ALL stabilization
  // modes. Page 1.5 passes `readOnlyDisabled` to CardPicker so the cards
  // remain readable in catalog-reference mode while clicks are still
  // blocked with the signed/catalog tooltip. The physics-compat filter
  // still applies on UNSIGNED drafts.
  const set = new Set<string>();
  if (isSigned.value) {
    stabilizationCards.value.forEach((c) => set.add(c.value));
    return set;
  }
  const family = vehicle.draft.family;
  if (!family) return set;
  const allowed = STABILIZATION_COMPAT[family];
  if (!allowed) return set;
  stabilizationCards.value
    .map((c) => c.value)
    .filter((v) => !allowed.has(v))
    .forEach((v) => set.add(v));
  return set;
});

const disabledStabilizationTooltip = computed(() => {
  // Signed-draft tooltip wins so the operator sees WHY the cards are
  // disabled even when the family-incompatibility filter would also
  // apply (J-R7.31.33 Gap C a11y closure).
  if (isSigned.value) return t("aeroBody.stabSignedTooltip");
  const family = vehicle.draft.family;
  if (!family) return "";
  return t("aeroBody.stabIncompatTooltip", { family: familyLabel(family) });
});

// Reset to 'fin' if the current mode becomes incompatible after a
// family change (e.g. operator picks spin, then switches family from
// artillery_rocket to cruise_missile on Page 1.0).
watch(disabledStabilizationModes, (disabled) => {
  if (!vehicle.draft.aerodynamics) return;
  if (isSigned.value) return;
  if (disabled.has(vehicle.draft.aerodynamics.stabilizationMode)) {
    patch({ stabilizationMode: "fin" });
  }
});

/** Clamp the spin rate input to the server's Pydantic range [0, 3000]. */
function clampSpinRate(raw: string): number {
  const v = parseFloat(raw);
  if (!Number.isFinite(v)) return 0.0;
  return Math.min(3000, Math.max(0, v));
}

/** Clamp the body diameter to (0, 2]. Falls back to frame diameter. */
function clampDiameter(raw: string): number {
  const v = parseFloat(raw);
  if (!Number.isFinite(v) || v <= 0)
    return vehicle.draft.frame?.diameter_m ?? SPIN_DEFAULTS.bodyDiameterM;
  return Math.min(2.0, v);
}

/** Clamp Magnus coefficient to [0, 1]. */
function clampMagnus(raw: string): number {
  const v = parseFloat(raw);
  if (!Number.isFinite(v)) return SPIN_DEFAULTS.magnusCoefficient;
  return Math.min(1.0, Math.max(0, v));
}

/** Clamp rolling damping coefficient to [-1, 0]. */
function clampDamping(raw: string): number {
  const v = parseFloat(raw);
  if (!Number.isFinite(v)) return SPIN_DEFAULTS.rollingDampingCoefficient;
  return Math.min(0, Math.max(-1, v));
}

function patch(p: Partial<AerodynamicsSpec>) {
  patchAero(p);
}

function selectOverride(next: "custom-csv" | "empty") {
  if (next === "custom-csv") {
    patch({ preset: next });
    return;
  }
  patch({ preset: next, csvFilename: null, csvGrid: null });
  patch({ aeroTableOverrides: null });
  csvParseError.value = "";
}

/**
 * J-AERO-UI-VISIBILITY-FOCUS (2026-06-03) — handle "Upload custom CSV"
 * shortcut from the CatalogDataStatusPanel. Switches the override to
 * `custom-csv` (which renders the upload widget) and scrolls the editor
 * into view so the operator sees the file picker immediately.
 *
 * This closes the gap between "the panel said upload" and "where do I
 * actually upload?" — pre-fix the operator had to scroll down and find
 * the Custom CSV button manually.
 */
function focusCustomCsvOverride() {
  selectOverride("custom-csv");
  // Wait for the v-if'd CSV editor to mount, then scroll it into view.
  nextTick(() => {
    const editor = document.querySelector<HTMLElement>(
      '[data-testid="aero-csv-section"]',
    );
    if (editor) {
      editor.scrollIntoView({ behavior: "smooth", block: "center" });
      // Focus the pick button so keyboard users land on the action.
      const pickButton = editor.querySelector<HTMLButtonElement>(
        '[data-testid="aero-csv-pick"]',
      );
      pickButton?.focus({ preventScroll: true });
    }
  });
}

function resetToDerived() {
  patch({ preset: derivedPreset.value, csvFilename: null, csvGrid: null });
  patch({ aeroTableOverrides: null });
  csvParseError.value = "";
  resetAeroAuthorTables();
}

/** Clamp the cone-angle input to the server's Pydantic range [2, 45]
 *  so the wizard never sends a value that would be rejected with 422. */
function clampCone(raw: string): number {
  const v = parseFloat(raw);
  if (!Number.isFinite(v)) return 12.0;
  return Math.min(45, Math.max(2, v));
}

/**
 * Clamp the CA multiplier to the server's Pydantic range [0.1, 10.0].
 *
 * Rule #23 closure (2026-05-23) — extracted from the inline expression
 * on the @input handler so the file follows the same `clamp*(raw)`
 * pattern as `clampSpinRate`, `clampMagnus`, `clampDamping`, `clampCone`.
 * NaN / blank input falls back to 1.0 (server default).
 */
function clampCaMultiplier(raw: string): number {
  const v = parseFloat(raw);
  if (!Number.isFinite(v)) return 1.0;
  return Math.min(10.0, Math.max(0.1, v));
}

const fileInput = ref<HTMLInputElement | null>(null);

/** Inline parser feedback for the CSV picker. Cleared on every new
 *  upload attempt. Empty string ⇒ no error currently rendered. */
const csvParseError = ref<string>("");

function pickFile() {
  fileInput.value?.click();
}

/**
 * J-AER-OVR — Parse the uploaded CSV synchronously, validate it, and
 * stash the parsed grid in the vehicle store. The presence of
 * `csvGrid` (not just `csvFilename`) is what makes the next run send
 * a non-null `aero_override` to the server.
 *
 * On parse failure we wipe both `csvFilename` and `csvGrid` so the
 * picker visibly returns to the "no file chosen" state — the user
 * cannot accidentally launch a run with a half-loaded grid.
 *
 * @req SR-AER-OVR-001 SR-AER-OVR-002
 */
async function onFile(ev: Event) {
  const file = (ev.target as HTMLInputElement).files?.[0];
  if (!file) return;
  csvParseError.value = "";

  let csvText: string;
  try {
    csvText = await file.text();
  } catch (err) {
    csvParseError.value =
      err instanceof Error ? err.message : "Failed to read CSV file.";
    patch({ preset: "custom-csv", csvFilename: null, csvGrid: null });
    // Clear the file input so the user can retry the same name.
    if (fileInput.value) fileInput.value.value = "";
    return;
  }

  try {
    const grid = parseAeroCsv(csvText, file.name);
    patch({
      preset: "custom-csv",
      csvFilename: file.name,
      csvGrid: {
        machAxis: grid.mach_axis,
        alphaAxisDeg: grid.alpha_axis_deg,
        ca: grid.ca,
        cn: grid.cn,
        cm: grid.cm,
      },
    });
  } catch (err) {
    csvParseError.value =
      err instanceof AeroCsvParseError
        ? `Line ${err.lineNumber ?? "?"}: ${err.message}`
        : err instanceof Error
          ? err.message
          : "Unknown parser error.";
    // Wipe the half-loaded state so the simulator never sees it.
    patch({ preset: "custom-csv", csvFilename: null, csvGrid: null });
    if (fileInput.value) fileInput.value.value = "";
  }
}

/**
 * J-CAT-EDIT (2026-06-21) — Catalog-cell edit handler. Mirrors the
 * file-upload `onFile` path: flips preset to `custom-csv`, stores the
 * edited grid in `aerodynamics.csvGrid`, and tags `csvFilename` with
 * the operator-visible provenance `<original>.edited`. The same wire
 * (`vehicle.aerodynamics.csvGrid` → `RunRequest.aero_override`) carries
 * the overlay.
 *
 * J-CAT-VALIDATION (2026-06-21) — `payload.baseline` (optional) is the
 * un-edited catalog grid; stashed for the validator's drift +
 * isolated-edit checks. Upload-CSV path leaves it null and the
 * validator falls back to envelope-only checks honestly.
 */
function applyCatalogAeroOverride(payload: {
  csvGrid: ParsedAeroGrid;
  filename: string;
  baseline?: ParsedAeroGrid | null;
}): void {
  csvParseError.value = "";
  aeroOverrideBaseline.value = payload.baseline ?? null;
  patch({
    preset: "custom-csv",
    csvFilename: payload.filename,
    csvGrid: payload.csvGrid,
  });
}

const CSV_ENVELOPE = {
  mach: [0, 25],
  alphaDeg: [-180, 180],
  deflectionDeg: [-45, 45],
  reynolds: [1.0e2, 1.0e10],
  cdCa: [-2, 10],
  cn: [-50, 50],
  cm: [-150, 150],
  cll: [-20, 20],
  damping: [-200, 200],
  finEff: [-50, 50],
} as const;

const aeroAuthorTables = ref<Record<AeroAuthorTableKind, AeroAuthorTableDraft>>(
  defaultAeroAuthorTables(),
);
const catalogAeroAuthorTables = ref<Record<
  AeroAuthorTableKind,
  AeroAuthorTableDraft
> | null>(null);
const catalogAeroAuthorTablesLoading = ref(false);
const catalogAeroAuthorTablesError = ref("");
let catalogAeroTableRefreshGeneration = 0;
const aeroAuthorTablesSource = ref<"scratch" | "catalog" | "edited">("scratch");
const aeroAuthorDirty = ref(false);
const aeroAuthorError = ref("");
const aeroAuthorSaved = ref(false);
const aeroAuthorPanelOpen = ref(false);

function primaryRowsFromGrid(grid: ParsedAeroGrid): number[][] {
  const rows: number[][] = [];
  grid.machAxis.forEach((mach, i) => {
    grid.alphaAxisDeg.forEach((alpha, j) => {
      rows.push([
        mach,
        alpha,
        grid.ca[i]?.[j] ?? 0,
        grid.cn[i]?.[j] ?? 0,
        grid.cm[i]?.[j] ?? 0,
      ]);
    });
  });
  return rows;
}

function hydrateAeroAuthorTablesFromDraft(
  spec: AerodynamicsSpec | null | undefined,
  stageIndex: number,
): Record<AeroAuthorTableKind, AeroAuthorTableDraft> {
  const tables = defaultAeroAuthorTables();
  const stageId = vehicle.draft.stages[stageIndex]?.name ?? null;
  if (spec?.csvGrid) {
    tables.aero_coeffs = {
      header: ["Mach", "alpha_deg", "CA", "CN", "CM"],
      rows: primaryRowsFromGrid(spec.csvGrid),
      sourceFilename: spec.csvFilename,
      coefficientRateUnits: null,
      coefficientRateUnitsSource: null,
      stageId,
      stageIndex,
    };
  }
  for (const override of spec?.aeroTableOverrides ?? []) {
    tables[override.kind] = {
      header: [...override.header],
      rows: override.rows.map((row) => [...row]),
      sourceFilename: override.sourceFilename ?? null,
      coefficientRateUnits:
        override.kind === "damping_coeffs"
          ? (spec?.dampingUnits ?? "per_radian")
          : null,
      coefficientRateUnitsSource:
        override.kind === "damping_coeffs" ? "custom" : null,
      stageId,
      stageIndex,
    };
  }
  return tables;
}

function tableDef(
  kind: AeroAuthorTableKind,
): (typeof AERO_AUTHOR_TABLE_DEFS)[number] {
  return AERO_AUTHOR_TABLE_DEFS.find((def) => def.kind === kind)!;
}

async function refreshCatalogAeroAuthorTables(
  rocketId: string | null | undefined,
  stageIndex: number,
) {
  const generation = ++catalogAeroTableRefreshGeneration;
  catalogAeroAuthorTablesLoading.value = true;
  catalogAeroAuthorTablesError.value = "";
  try {
    if (!rocketId) {
      catalogAeroAuthorTables.value = null;
      return;
    }
    const tables = await loadCatalogAeroAuthorTables(rocketId, stageIndex);
    if (generation !== catalogAeroTableRefreshGeneration) return;
    if (tables) {
      catalogAeroAuthorTables.value = tables;
      if (!aeroAuthorDirty.value) {
        aeroAuthorTables.value = tables;
        aeroAuthorTablesSource.value = "catalog";
      }
    } else {
      catalogAeroAuthorTables.value = null;
    }
  } catch (err) {
    if (generation !== catalogAeroTableRefreshGeneration) return;
    catalogAeroAuthorTables.value = null;
    catalogAeroAuthorTablesError.value =
      err instanceof Error ? err.message : String(err);
  } finally {
    if (generation === catalogAeroTableRefreshGeneration) {
      catalogAeroAuthorTablesLoading.value = false;
    }
  }
}

watch(
  () =>
    JSON.stringify({
      stage: activeStageIdx.value,
      csvGrid: aero.value?.csvGrid ?? null,
      tables: aero.value?.aeroTableOverrides ?? null,
      dampingUnits: aero.value?.dampingUnits ?? null,
      cloneSource: vehicle.draft.cloneSource ?? null,
      lineage: vehicle.draft.physicsLineage?.kind ?? null,
      preset: aero.value?.preset ?? null,
    }),
  () => {
    if (!aeroAuthorDirty.value) aeroAuthorPanelOpen.value = false;
    if (aeroAuthorDirty.value) return;
    if (
      aero.value?.csvGrid ||
      (aero.value?.aeroTableOverrides?.length ?? 0) > 0
    ) {
      aeroAuthorTables.value = hydrateAeroAuthorTablesFromDraft(
        aero.value,
        activeStageIdx.value,
      );
      aeroAuthorTablesSource.value = "edited";
      return;
    }
    if (
      vehicle.draft.cloneSource != null ||
      vehicle.draft.physicsLineage?.kind === "library-clone"
    ) {
      void refreshCatalogAeroAuthorTables(
        vehicle.draft.cloneSource ??
          vehicle.draft.physicsLineage?.representativeId ??
          null,
        activeStageIdx.value,
      );
      return;
    }
    if (aero.value?.preset === "empty") {
      aeroAuthorTables.value = defaultAeroAuthorTables();
      aeroAuthorTablesSource.value = "scratch";
      return;
    }
    aeroAuthorTables.value = defaultAeroAuthorTables();
    aeroAuthorTablesSource.value = "scratch";
    catalogAeroAuthorTables.value = null;
    catalogAeroAuthorTablesError.value = "";
  },
  { immediate: true },
);

function updateAeroAuthorCell(
  kind: AeroAuthorTableKind,
  rowIdx: number,
  colIdx: number,
  raw: string,
): void {
  const value = Number.parseFloat(raw);
  if (!Number.isFinite(value)) {
    aeroAuthorError.value = t("aeroBody.tableCellError");
    return;
  }
  const table = cloneAeroAuthorTable(aeroAuthorTables.value[kind]);
  table.rows[rowIdx][colIdx] = value;
  table.sourceFilename = null;
  aeroAuthorTables.value = { ...aeroAuthorTables.value, [kind]: table };
  aeroAuthorDirty.value = true;
  aeroAuthorSaved.value = false;
  aeroAuthorTablesSource.value = "edited";
  aeroAuthorError.value = "";
}

function updateDampingCoefficientRateUnits(
  units: DampingCoefficientRateUnits,
): void {
  if (isSigned.value) return;
  const table = cloneAeroAuthorTable(aeroAuthorTables.value.damping_coeffs);
  table.coefficientRateUnits = units;
  table.coefficientRateUnitsSource = "custom";
  aeroAuthorTables.value = {
    ...aeroAuthorTables.value,
    damping_coeffs: table,
  };
  aeroAuthorDirty.value = true;
  aeroAuthorSaved.value = false;
  aeroAuthorTablesSource.value = "edited";
  aeroAuthorError.value = "";
}

function addAeroAuthorRow(kind: AeroAuthorTableKind): void {
  const table = cloneAeroAuthorTable(aeroAuthorTables.value[kind]);
  const last = table.rows[table.rows.length - 1] ?? table.header.map(() => 0);
  const next = [...last];
  next[0] = Number((next[0] + 0.1).toFixed(6));
  table.rows.push(next);
  table.sourceFilename = null;
  aeroAuthorTables.value = { ...aeroAuthorTables.value, [kind]: table };
  aeroAuthorDirty.value = true;
  aeroAuthorSaved.value = false;
  aeroAuthorTablesSource.value = "edited";
}

function removeAeroAuthorRow(kind: AeroAuthorTableKind, rowIdx: number): void {
  const def = tableDef(kind);
  const table = cloneAeroAuthorTable(aeroAuthorTables.value[kind]);
  if (table.rows.length <= def.seed.rows.length) return;
  table.rows.splice(rowIdx, 1);
  table.sourceFilename = null;
  aeroAuthorTables.value = { ...aeroAuthorTables.value, [kind]: table };
  aeroAuthorDirty.value = true;
  aeroAuthorSaved.value = false;
  aeroAuthorTablesSource.value = "edited";
}

function tableToCsv(table: AeroAuthorTableDraft): string {
  return [
    table.header.join(","),
    ...table.rows.map((row) => row.map((value) => `${value}`).join(",")),
  ].join("\n");
}

function valueInRange(
  value: number,
  [lo, hi]: readonly [number, number],
  label: string,
): string | null {
  if (!Number.isFinite(value)) return `${label} must be finite.`;
  if (value < lo || value > hi)
    return `${label}=${value} outside [${lo}, ${hi}].`;
  return null;
}

function uniqueSorted(values: number[]): number[] {
  return [...new Set(values)].sort((a, b) => a - b);
}

function validateRectangularGrid(
  label: string,
  rows: number[][],
  keyCols: number[],
  keyNames: string[],
): string | null {
  const axes = keyCols.map((col) => uniqueSorted(rows.map((row) => row[col])));
  const shortAxis = axes.findIndex((axis) => axis.length < 2);
  if (shortAxis >= 0) {
    return `${label}: ${keyNames[shortAxis]} needs at least 2 unique values.`;
  }
  const expected = axes.reduce((acc, axis) => acc * axis.length, 1);
  const seen = new Set<string>();
  for (const row of rows) {
    const key = keyCols.map((col) => row[col]).join("|");
    if (seen.has(key)) return `${label}: duplicate grid key (${key}).`;
    seen.add(key);
  }
  if (seen.size !== expected) {
    return `${label}: grid is not rectangular (${seen.size}/${expected} cells).`;
  }
  return null;
}

function validateAuthorTable(
  def: AeroAuthorTableDef,
  table: AeroAuthorTableDraft,
): string[] {
  const errors: string[] = [];
  if (table.rows.length < 1) {
    errors.push(`${def.label}: at least one data row is required.`);
    return errors;
  }
  if (table.rows.length > 4096) {
    errors.push(`${def.label}: row count exceeds 4096.`);
  }
  table.rows.forEach((row, rowIdx) => {
    if (row.length !== table.header.length) {
      errors.push(
        `${def.label}: row ${rowIdx + 1} width does not match header.`,
      );
      return;
    }
    row.forEach((value, colIdx) => {
      if (!Number.isFinite(value)) {
        errors.push(
          `${def.label}: row ${rowIdx + 1} col ${colIdx + 1} is not finite.`,
        );
      }
    });
  });
  if (errors.length > 0) return errors;

  const check = (
    value: number,
    bounds: readonly [number, number],
    label: string,
    rowIdx: number,
  ) => {
    const err = valueInRange(
      value,
      bounds,
      `${def.label} row ${rowIdx + 1} ${label}`,
    );
    if (err) errors.push(err);
  };

  table.rows.forEach((row, rowIdx) => {
    if (def.kind === "aero_coeffs") {
      check(row[0], CSV_ENVELOPE.mach, "Mach", rowIdx);
      check(row[1], CSV_ENVELOPE.alphaDeg, "alpha_deg", rowIdx);
      check(row[2], CSV_ENVELOPE.cdCa, "CA", rowIdx);
      check(row[3], CSV_ENVELOPE.cn, "CN", rowIdx);
      check(row[4], CSV_ENVELOPE.cm, "CM", rowIdx);
    } else if (def.kind === "damping_coeffs") {
      check(row[0], CSV_ENVELOPE.mach, "Mach", rowIdx);
      check(row[1], CSV_ENVELOPE.alphaDeg, "alpha_deg", rowIdx);
      row
        .slice(2)
        .forEach((value, idx) =>
          check(value, CSV_ENVELOPE.damping, table.header[idx + 2], rowIdx),
        );
    } else if (def.kind === "roll_aero") {
      check(row[0], CSV_ENVELOPE.mach, "Mach", rowIdx);
      check(row[1], CSV_ENVELOPE.alphaDeg, "alpha_deg", rowIdx);
      check(row[2], CSV_ENVELOPE.deflectionDeg, "def_roll", rowIdx);
      check(row[3], CSV_ENVELOPE.cll, "Cll", rowIdx);
    } else if (
      def.kind === "ca_3d_motor_on" ||
      def.kind === "ca_3d_motor_off"
    ) {
      check(row[0], CSV_ENVELOPE.mach, "Mach", rowIdx);
      check(row[1], CSV_ENVELOPE.alphaDeg, "alpha_deg", rowIdx);
      check(row[2], CSV_ENVELOPE.reynolds, "Reynolds", rowIdx);
      check(row[3], CSV_ENVELOPE.cdCa, "CA", rowIdx);
    } else if (def.kind === "fin_deflection") {
      check(row[0], CSV_ENVELOPE.mach, "Mach", rowIdx);
      check(row[1], CSV_ENVELOPE.deflectionDeg, "delta_deg", rowIdx);
      check(row[2], CSV_ENVELOPE.finEff, "Cnd", rowIdx);
      check(row[3], CSV_ENVELOPE.finEff, "Cmd", rowIdx);
    }
  });
  if (errors.length > 0) return errors;

  const rectangular =
    def.kind === "aero_coeffs"
      ? validateRectangularGrid(
          def.label,
          table.rows,
          [0, 1],
          ["Mach", "alpha_deg"],
        )
      : def.kind === "damping_coeffs"
        ? validateRectangularGrid(
            def.label,
            table.rows,
            [0, 1],
            ["Mach", "alpha_deg"],
          )
        : def.kind === "roll_aero"
          ? validateRectangularGrid(
              def.label,
              table.rows,
              [0, 1, 2],
              ["Mach", "alpha_deg", "def_roll"],
            )
          : def.kind === "ca_3d_motor_on" || def.kind === "ca_3d_motor_off"
            ? validateRectangularGrid(
                def.label,
                table.rows,
                [0, 1, 2],
                ["Mach", "alpha_deg", "Reynolds"],
              )
            : validateRectangularGrid(
                def.label,
                table.rows,
                [0, 1],
                ["Mach", "delta_deg"],
              );
  if (rectangular) errors.push(rectangular);

  if (def.kind === "fin_deflection") {
    const authority = table.rows.some(
      (row) => Math.abs(row[2]) > 1e-12 || Math.abs(row[3]) > 1e-12,
    );
    if (!authority) {
      errors.push(`${def.label}: Cnd/Cmd cannot be all zero.`);
    }
  }

  return errors;
}

function axesSignature(table: AeroAuthorTableDraft, keyCols: number[]): string {
  return keyCols
    .map((col) => uniqueSorted(table.rows.map((row) => row[col])).join(","))
    .join("|");
}

function validateAllAuthorTables(): string[] {
  const errors = AERO_AUTHOR_TABLE_DEFS.flatMap((def) =>
    validateAuthorTable(def, aeroAuthorTables.value[def.kind]),
  );
  const onSig = axesSignature(aeroAuthorTables.value.ca_3d_motor_on, [0, 1, 2]);
  const offSig = axesSignature(
    aeroAuthorTables.value.ca_3d_motor_off,
    [0, 1, 2],
  );
  if (onSig !== offSig) {
    errors.push(
      "ca_3d_motor_on/off must share identical Mach, alpha, and Reynolds axes.",
    );
  }
  if (
    aeroAuthorTables.value.damping_coeffs.coefficientRateUnits !==
      "per_radian" &&
    aeroAuthorTables.value.damping_coeffs.coefficientRateUnits !== "per_degree"
  ) {
    errors.push(t("aeroBody.dampingUnitsMissing"));
  }
  return errors;
}

const aeroAuthorValidationErrors = computed(validateAllAuthorTables);

const hasAppliedAeroAuthorTables = computed(
  () =>
    aero.value?.csvFilename === "aero_coeffs.authored.csv" ||
    (aero.value?.aeroTableOverrides?.length ?? 0) > 0,
);

const hasExplicitAeroAuthoring = computed(
  () =>
    aero.value?.preset === "empty" ||
    aeroAuthorDirty.value ||
    aeroAuthorSaved.value ||
    hasAppliedAeroAuthorTables.value,
);

// J-AERO-EDIT-UPLIFT — the comprehensive aero-table editor is opened on demand
// from the upper CatalogDataStatusPanel (or stays open once the operator has
// explicit authoring). There is no separate lower "catalog tables ready"
// summary that duplicated the panel and flipped the display on every edit.
const showAeroAuthoringPanel = computed(
  () => hasExplicitAeroAuthoring.value || aeroAuthorPanelOpen.value,
);

const canCollapseAeroAuthoringPanel = computed(
  () => aeroAuthorPanelOpen.value && !hasExplicitAeroAuthoring.value,
);

function openAeroAuthoringPanel(): void {
  aeroAuthorPanelOpen.value = true;
}

// J-AERO-EDIT-UPLIFT — opened from the upper CatalogDataStatusPanel's
// "Edit tables" affordance; scroll the editor into view so the operator
// sees the surface they just requested.
function openAeroTableEditor(): void {
  openAeroAuthoringPanel();
  nextTick(() => {
    document
      .querySelector('[data-testid="aero-table-authoring-panel"]')
      ?.scrollIntoView({ behavior: "smooth", block: "start" });
  });
}

function collapseAeroAuthoringPanel(): void {
  if (canCollapseAeroAuthoringPanel.value) aeroAuthorPanelOpen.value = false;
}

function resetAeroAuthorTables(): void {
  if (catalogAeroAuthorTables.value) {
    aeroAuthorTables.value = catalogAeroAuthorTables.value;
    aeroAuthorTablesSource.value = "catalog";
  } else {
    aeroAuthorTables.value = defaultAeroAuthorTables();
    aeroAuthorTablesSource.value = "scratch";
  }
  aeroAuthorDirty.value = false;
  aeroAuthorSaved.value = false;
  aeroAuthorError.value = "";
}

function applyAeroAuthorTables(): void {
  try {
    const tableErrors = validateAllAuthorTables();
    if (tableErrors.length > 0) {
      aeroAuthorError.value = tableErrors[0];
      return;
    }
    const primary = parseAeroCsv(
      tableToCsv(aeroAuthorTables.value.aero_coeffs),
      "aero_coeffs.authored.csv",
    );
    const secondary = AERO_AUTHOR_TABLE_DEFS.filter(
      (def) => def.kind !== "aero_coeffs",
    ).map((def): AeroTableOverride => {
      const table = aeroAuthorTables.value[def.kind];
      return {
        kind: def.kind as AeroTableOverrideKind,
        header: [...table.header],
        rows: table.rows.map((row) => [...row]),
        sourceFilename: table.sourceFilename ?? def.filename,
      };
    });
    patch({
      preset: "custom-csv",
      csvFilename: "aero_coeffs.authored.csv",
      csvGrid: {
        machAxis: primary.mach_axis,
        alphaAxisDeg: primary.alpha_axis_deg,
        ca: primary.ca,
        cn: primary.cn,
        cm: primary.cm,
      },
      aeroTableOverrides: secondary,
      dampingUnits: aeroAuthorTables.value.damping_coeffs.coefficientRateUnits!,
    });
    aeroAuthorDirty.value = false;
    aeroAuthorSaved.value = true;
    aeroAuthorError.value = "";
  } catch (err) {
    aeroAuthorError.value =
      err instanceof AeroCsvParseError
        ? `Line ${err.lineNumber ?? "?"}: ${err.message}`
        : err instanceof Error
          ? err.message
          : t("aeroBody.tableApplyError");
  }
}

// ── J-CAT-SAVE (2026-06-21) ───────────────────────────────────────────
// Contextual "Save edited grid as scenario" — visible when an override
// grid exists, opens the shared SaveScenarioDialog with a contextual
// default name (cloneSource + filename) so the library card shows the
// fork lineage.

const saveDialogOpen = ref<boolean>(false);

// J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — only library-clone drafts
// get the "cloneId — filename" default; family-default and scratch fall
// back to the operator-typed name to keep saved scenarios from claiming
// "Qabthah1 fork" when the operator never clicked Qabthah1.
const isLibraryClone = computed(
  () => vehicle.draft.physicsLineage?.kind === "library-clone",
);
const highMachPolicySource = computed<"catalog" | "default" | "custom">(() => {
  const effective = resolveHighMachCorrections(
    aero.value?.enableHighMachCorrections,
  );
  if (isLibraryClone.value) {
    // Every catalog authors this value under Rule #117. During the short
    // interval before the async baseline resolves, use the generated server
    // default rather than a page-local literal.
    const catalogValue = resolveHighMachCorrections(
      vehicle.baseline?.aerodynamics?.enableHighMachCorrections,
    );
    return effective === catalogValue ? "catalog" : "custom";
  }
  return effective === DEFAULT_ENABLE_HIGH_MACH_CORRECTIONS
    ? "default"
    : "custom";
});
// Rule #103 (Mode-Invariant Domain Surface) — the catalog aero provenance is a
// domain FACT (units / references / interpolation policies + their source),
// not a catalog-reference-only view. It must be visible in every mode whenever
// a real catalog origin exists (library-clone), read-only when locked/signed
// and editable after fork — the `:editable="!isSigned"` binding already encodes
// that. Gating on `catalog-reference` alone hid the facts in fork/edit mode
// (the founding J-RULE103.CATALOG-SURFACE gap). Hydration guarantees a
// catalog-reference draft is a library-clone, so this strictly widens reach.
const showCatalogDataPanel = computed(() => isLibraryClone.value);
const catalogAeroStatus = ref<AeroStatus | null>(null);
const catalogAeroStatusLoading = ref(false);
const catalogAeroStatusError = ref<string | null>(null);
const sideslipPolicySource = computed<"catalog" | "default" | "custom">(() => {
  const effective = effectiveSideslipAnglePolicy.value;
  if (isLibraryClone.value) {
    const catalogValue =
      catalogAeroStatus.value?.sideslip_angle_policy ??
      vehicle.baseline?.aerodynamics?.sideslipAnglePolicy ??
      "three_dimensional_velocity";
    return effective === catalogValue ? "catalog" : "custom";
  }
  return effective === "three_dimensional_velocity" ? "default" : "custom";
});
const caAnglePolicySource = computed<"catalog" | "default" | "custom">(() => {
  const effective = effectiveCaAnglePolicy.value;
  if (isLibraryClone.value) {
    const catalogValue =
      vehicle.baseline?.aerodynamics?.caAnglePolicy ?? "total_angle";
    return effective === catalogValue ? "catalog" : "custom";
  }
  return effective === "total_angle" ? "default" : "custom";
});

function updateCatalogAeroStatusState(value: {
  status: AeroStatus | null;
  loading: boolean;
  error: string | null;
}): void {
  catalogAeroStatus.value = value.status;
  catalogAeroStatusLoading.value = value.loading;
  catalogAeroStatusError.value = value.error;
}
watch(isLibraryClone, (nextIsLibraryClone) => {
  if (nextIsLibraryClone) return;
  catalogAeroStatus.value = null;
  catalogAeroStatusLoading.value = false;
  catalogAeroStatusError.value = null;
});

const saveDialogDefaultName = computed<string>(() => {
  const filename = aero.value?.csvFilename;
  // J-CLONESOURCE-OPT-OUT: gated on isLibraryClone; bare cloneSource only on the library-clone arm
  const cloneSource = isLibraryClone.value ? vehicle.draft.cloneSource : null;
  const vehicleName = vehicle.draft.name || "Untitled vehicle";
  const candidate =
    cloneSource && filename
      ? `${cloneSource} — ${filename}`
      : `${vehicleName} — ${filename ?? "aero override"}`;
  return candidate.slice(0, 128);
});

function openSaveDialog(): void {
  // J-CAT-VALIDATION — defense-in-depth (mirrors `disabled` on the
  // button). A stale event queue could fire a last click; bail here so
  // Tier 1 refusal stays correct under all timings.
  if (isSaveBlockedByValidation.value) return;
  saveDialogOpen.value = true;
}

function onScenarioSaved(): void {
  saveDialogOpen.value = false;
}

// ── J-CAT-VALIDATION (2026-06-21) ─────────────────────────────────────
// Three-tier physical validator over the override grid. Same computed
// drives BOTH the AeroValidationPanel and the save-trigger gate so
// displayed state and gating state can never diverge.

const aeroOverrideBaseline = ref<ParsedAeroGrid | null>(null);

const aeroValidation = computed<AeroValidationResult | null>(() => {
  const grid = aero.value?.csvGrid ?? null;
  if (!grid) return null;
  return validateAeroOverride(grid, aeroOverrideBaseline.value);
});

const isSaveBlockedByValidation = computed<boolean>(
  () => aeroValidation.value?.blockSave ?? false,
);

const canContinue = computed(() => aero.value !== null);
</script>

<template>
  <div v-if="aero" class="space-y-12">
    <WizardPageHeader page="1.5" :title="t('stage1.page17.title')">
      {{ t("stage1.page17.subtitleLong") }}
    </WizardPageHeader>

    <div
      v-if="isSigned"
      class="flex items-start gap-3 rounded-md border border-warning/35 bg-warning/[0.045] px-4 py-3 text-sm text-text-secondary"
      data-testid="aero-readonly-notice"
      role="status"
      aria-live="polite"
    >
      <Lock
        :size="16"
        :stroke-width="1.8"
        class="mt-0.5 shrink-0 text-warning"
      />
      <div class="space-y-1">
        <div class="font-display text-sm font-medium text-text-primary">
          {{ t(`aeroBody.${readOnlyCopyPrefix}Title`) }}
        </div>
        <p class="text-xs leading-relaxed text-text-muted">
          {{ t(`aeroBody.${readOnlyCopyPrefix}Body`) }}
        </p>
      </div>
    </div>

    <!--
      J-AERO-UI-VISIBILITY (2026-06-03) — Catalog aero data pre-flight panel.

      Surfaces the load state of every catalog CSV the runtime will consume
      BEFORE the operator presses Run. Closes the Rule #36 + Rule #16 gap
      where Page 1.7 had no UI affordance for "the catalog CSV is loaded
      and ready" (the only visible feedback was the post-run AeroReportPanel
      in Stage 4). Three states drive the banner colour:

        * catalog_ready  → emerald (all 7 files loaded; verbatim consumption)
        * partial        → amber (some optional missing or ≥1 malformed)
        * synthetic_only → red (no aero_coeffs.csv; synthetic fall-back)

      For scratch authoring (no `cloneSource`), the panel renders a neutral
      "synthetic mode" notice instead of attempting a fetch.

      J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — pre-plan this panel
      fetched whenever `cloneSource` was set; that included the §54-
      leaked write from `IdentityFamilyPicker → Reset physics to family
      defaults` (cloneSource was set to the family rep without the
      operator clicking the library). Post-plan we gate the fetch on
      `physicsLineage.kind === 'library-clone'` so family-default and
      scratch drafts both render the neutral synthetic notice. The
      `:clone-source` prop receives null for non-library-clone drafts —
      which the panel already handles as "scratch, no catalog data."

      @req SR-AERO-UI-VISIBILITY-001
    -->
    <StageTabPicker
      v-model="activeStageIdx"
      :stages="vehicle.draft.stages"
      :authored-flags="stageAuthored"
      :sub-labels="stageAeroSubLabels"
    />

    <AerodynamicReferenceDimensionsCard
      :status="catalogAeroStatus"
      :stage-index="activeStageIdx"
      :reference-diameter-override="aero?.referenceDiameterM ?? null"
      :reference-area-override="aero?.referenceAreaM2 ?? null"
      :fallback-geometry-diameter="vehicle.draft.frame?.diameter_m ?? null"
      :catalog-expected="showCatalogDataPanel"
      :loading="catalogAeroStatusLoading"
      :error="catalogAeroStatusError"
      :editable="!isSigned"
      @update-reference-diameter="updateReferenceDiameter"
      @update-reference-area="updateReferenceArea"
    />

    <!-- J-CLONESOURCE-OPT-OUT: gated on isLibraryClone; bare cloneSource only on the library-clone arm -->
    <CatalogDataStatusPanel
      v-if="showCatalogDataPanel"
      :clone-source="isLibraryClone ? vehicle.draft.cloneSource : null"
      :stage-index="activeStageIdx"
      :kinds="AERO_CATALOG_KINDS"
      :editable="!isSigned"
      @focus-override="focusCustomCsvOverride"
      @apply-aero-override="applyCatalogAeroOverride"
      @request-table-edit="openAeroTableEditor"
      @status-state="updateCatalogAeroStatusState"
    />

    <div
      v-if="multistage"
      data-testid="aero-perstage-banner"
      class="rounded-md border border-accent/25 bg-accent/[0.05] px-3 py-2 text-2xs text-text-secondary"
      role="status"
    >
      {{ t("aeroBody.perStageBanner") }}
    </div>

    <div
      class="space-y-12"
      :class="
        isSigned
          ? 'rounded-lg bg-warning/[0.015] outline outline-1 outline-offset-4 outline-warning/35'
          : ''
      "
      data-testid="aero-readonly-surface"
    >
      <!-- ── Derived preset ────────────────────────────────────── -->
      <section class="space-y-3">
        <div class="text-2xs text-text-muted">
          {{ t("aeroBody.aeroPreset") }}
        </div>

        <div
          class="flex items-center gap-3 rounded-md border border-line bg-graphite-surface/30 px-4 py-3"
          data-testid="aero-derived-preset"
        >
          <div class="flex-1 space-y-0.5">
            <div class="font-display text-sm font-medium text-text-primary">
              {{ derivedPreset }}
            </div>
            <div class="text-2xs text-text-muted">
              {{
                t("aeroBody.derivedFrom", {
                  family: familyLabel(vehicle.draft.family),
                  fin:
                    vehicle.draft.stages[activeStageIdx]?.finLocation ?? "tail",
                })
              }}
            </div>
          </div>

          <div v-if="isOverride" class="flex items-center gap-2">
            <span
              class="rounded bg-accent/10 px-2 py-0.5 text-2xs font-medium text-accent"
            >
              {{ t("aeroBody.override", { preset: aero.preset }) }}
            </span>
            <button
              data-testid="aero-reset-derived"
              class="inline-flex items-center gap-1 rounded-md border border-line px-2.5 py-1 text-2xs text-text-secondary transition-colors hover:border-accent hover:text-accent disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="isSigned"
              :aria-label="t('aeroBody.resetDerivedAria')"
              @click="resetToDerived"
            >
              <RotateCw :size="11" :stroke-width="1.6" />
              {{ t("aeroBody.resetToDerived") }}
            </button>
          </div>
        </div>

        <div class="flex items-center gap-2">
            <button
              data-testid="aero-override-csv"
              class="inline-flex items-center gap-2 rounded-md border border-line bg-graphite-surface/40 px-3 py-1.5 text-2xs font-medium text-text-secondary transition-colors hover:border-accent hover:text-accent disabled:cursor-not-allowed disabled:opacity-50"
              :class="{
                'border-accent text-accent': aero.preset === 'custom-csv',
              }"
              :disabled="isSigned"
              :aria-label="t('aeroBody.switchCsvAria')"
              @click="selectOverride('custom-csv')"
            >
              <Upload :size="12" :stroke-width="1.6" />
              {{ t("aeroBody.customCsv") }}
            </button>
            <button
              data-testid="aero-override-empty"
              class="inline-flex items-center gap-2 rounded-md border border-line bg-graphite-surface/40 px-3 py-1.5 text-2xs font-medium text-text-secondary transition-colors hover:border-accent hover:text-accent disabled:cursor-not-allowed disabled:opacity-50"
              :class="{ 'border-accent text-accent': aero.preset === 'empty' }"
              :disabled="isSigned"
              :aria-label="t('aeroBody.switchEmptyAria')"
              @click="selectOverride('empty')"
            >
              <FileText :size="12" :stroke-width="1.6" />
              {{ t("aeroBody.emptyTables") }}
            </button>
          </div>


        <div
          v-if="aero.preset === 'empty'"
          class="rounded-md border border-text-muted/30 bg-graphite-surface/20 px-3 py-2.5 text-2xs leading-relaxed text-text-muted"
          data-testid="aero-empty-hint"
          role="status"
          aria-live="polite"
          aria-atomic="true"
        >
          {{ t("aeroBody.blankHint") }}
        </div>
      </section>

      <!-- ── Operator-authored aero tables ─────────────────────── -->
      <section
        v-if="showAeroAuthoringPanel"
        class="space-y-4 border-t border-line pt-6"
        data-testid="aero-table-authoring-panel"
      >
        <div class="flex flex-wrap items-center justify-between gap-3">
          <div class="flex items-center gap-2">
            <Table2 :size="15" :stroke-width="1.7" class="text-accent" />
            <div>
              <div class="font-display text-sm font-medium text-text-primary">
                {{ t("aeroBody.tableEditorTitle") }}
              </div>
              <div class="text-2xs text-text-muted">
                {{ t("aeroBody.tableEditorSubtitle") }}
              </div>
            </div>
          </div>
          <div class="flex items-center gap-2">
            <span
              v-if="aeroAuthorSaved"
              class="rounded bg-emerald-600/10 px-2 py-1 text-2xs font-medium text-emerald-500"
              data-testid="aero-table-authoring-saved"
            >
              {{ t("aeroBody.tableApplied") }}
            </span>
            <button
              v-if="canCollapseAeroAuthoringPanel"
              type="button"
              data-testid="aero-table-authoring-collapse"
              class="inline-flex items-center gap-1.5 rounded-md border border-emerald-500/30 px-2.5 py-1.5 text-2xs font-medium text-emerald-400 transition-colors hover:border-emerald-500/60 hover:bg-emerald-500/[0.06]"
              :aria-expanded="true"
              @click="collapseAeroAuthoringPanel"
            >
              <ChevronUp :size="12" :stroke-width="1.7" />
              {{ t("aeroBody.tableHide") }}
            </button>
            <button
              type="button"
              data-testid="aero-table-authoring-reset"
              class="inline-flex items-center gap-1.5 rounded-md border border-line px-2.5 py-1.5 text-2xs font-medium text-text-secondary transition-colors hover:border-accent hover:text-accent disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="isSigned"
              @click="resetAeroAuthorTables"
            >
              <RotateCw :size="12" :stroke-width="1.7" />
              {{ t("aeroBody.tableReset") }}
            </button>
            <button
              type="button"
              data-testid="aero-table-authoring-apply"
              class="inline-flex items-center gap-1.5 rounded-md border border-accent/40 bg-accent/[0.08] px-3 py-1.5 text-2xs font-medium text-accent transition-colors hover:border-accent hover:bg-accent/[0.16] disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="isSigned || aeroAuthorValidationErrors.length > 0"
              :title="aeroAuthorValidationErrors[0]"
              @click="applyAeroAuthorTables"
            >
              <Check :size="12" :stroke-width="1.8" />
              {{ t("aeroBody.tableApply") }}
            </button>
          </div>
        </div>

        <div
          v-if="
            catalogAeroAuthorTablesLoading &&
            !catalogAeroAuthorTables &&
            !aeroAuthorDirty &&
            !aeroAuthorSaved &&
            !hasAppliedAeroAuthorTables &&
            aero?.preset !== 'empty'
          "
          class="rounded-md border border-line bg-graphite-surface/20 px-3 py-2.5 text-2xs text-text-secondary"
          data-testid="aero-table-authoring-loading"
          role="status"
          aria-live="polite"
        >
          {{ t("catalogDataStatus.loading") }}
        </div>
        <div
          v-else-if="
            catalogAeroAuthorTablesError &&
            !catalogAeroAuthorTables &&
            !aeroAuthorDirty &&
            !aeroAuthorSaved &&
            !hasAppliedAeroAuthorTables &&
            aero?.preset !== 'empty'
          "
          class="flex items-start gap-2.5 rounded-md border border-red-500/30 bg-red-500/[0.05] px-3 py-2.5 text-2xs text-text-secondary"
          data-testid="aero-table-authoring-error"
          role="alert"
          aria-live="polite"
          aria-atomic="true"
        >
          <X
            :size="13"
            :stroke-width="1.8"
            class="mt-0.5 shrink-0 text-red-500"
          />
          <div class="font-mono leading-relaxed text-text-muted">
            {{ catalogAeroAuthorTablesError }}
          </div>
        </div>
        <template v-else>
          <div
            v-if="aeroAuthorError || aeroAuthorValidationErrors.length > 0"
            class="flex items-start gap-2.5 rounded-md border border-red-500/30 bg-red-500/[0.05] px-3 py-2.5 text-2xs text-text-secondary"
            data-testid="aero-table-authoring-error"
            role="alert"
            aria-live="polite"
            aria-atomic="true"
          >
            <X
              :size="13"
              :stroke-width="1.8"
              class="mt-0.5 shrink-0 text-red-500"
            />
            <div class="font-mono leading-relaxed text-text-muted">
              {{ aeroAuthorError || aeroAuthorValidationErrors[0] }}
            </div>
          </div>

          <div class="grid gap-4 xl:grid-cols-2">
            <div
              v-for="def in AERO_AUTHOR_TABLE_DEFS"
              :key="def.kind"
              class="rounded-md border border-line bg-graphite-surface/20"
              :data-testid="`aero-table-authoring-${def.kind}`"
            >
              <div
                class="flex items-center justify-between gap-3 border-b border-line px-3 py-2.5"
              >
                <div>
                  <div class="font-mono text-xs text-text-primary">
                    {{ def.label }}
                  </div>
                  <div class="font-mono text-[10px] text-text-muted">
                    {{ def.filename }}
                  </div>
                  <div
                    v-if="aeroAuthorTables[def.kind].sourceFilename"
                    class="font-mono text-[10px] text-text-muted"
                    data-testid="aero-table-authoring-source"
                  >
                    source:
                    {{ aeroAuthorTables[def.kind].sourceFilename }}
                  </div>
                </div>
                <span
                  class="rounded bg-graphite-elevated/60 px-2 py-1 font-mono text-[10px] text-text-muted"
                >
                  {{ aeroAuthorTables[def.kind].rows.length }} rows
                </span>
              </div>

              <div
                v-if="def.kind === 'damping_coeffs'"
                class="flex flex-wrap items-center justify-between gap-3 border-b border-line/70 bg-graphite-deeper/35 px-3 py-2.5"
                data-testid="aero-table-damping-semantics"
              >
                <div class="min-w-0">
                  <div
                    class="font-mono text-[10px] uppercase tracking-wider text-text-secondary"
                  >
                    {{ t("aeroBody.dampingUnits") }}
                  </div>
                  <div class="mt-0.5 text-2xs text-text-muted">
                    {{
                      t("aeroBody.dampingStage", {
                        stage:
                          aeroAuthorTables[def.kind].stageId ??
                          vehicle.draft.stages[activeStageIdx]?.name ??
                          activeStageIdx + 1,
                      })
                    }}
                    ·
                    {{ t("aeroBody.dampingSource") }}
                    <span
                      class="font-mono"
                      data-testid="aero-table-damping-source"
                    >
                      {{
                        aeroAuthorTables[def.kind].coefficientRateUnitsSource ??
                        t("aeroBody.dampingUnknown")
                      }}
                    </span>
                  </div>
                </div>
                <span
                  v-if="isSigned"
                  class="rounded border border-line bg-graphite-elevated/60 px-2 py-1 font-mono text-[10px] text-text-secondary"
                  data-testid="aero-table-damping-units-readonly"
                >
                  {{
                    aeroAuthorTables[def.kind].coefficientRateUnits ??
                    t("aeroBody.dampingUnknown")
                  }}
                </span>
                <select
                  v-else
                  class="h-8 rounded border border-line bg-graphite-deeper px-2 font-mono text-[10px] text-text-primary outline-none transition-colors focus:border-accent focus:ring-1 focus:ring-accent/30"
                  :value="aeroAuthorTables[def.kind].coefficientRateUnits ?? ''"
                  :aria-label="t('aeroBody.dampingUnitsAria')"
                  data-testid="aero-table-damping-units-select"
                  @change="
                    updateDampingCoefficientRateUnits(
                      ($event.target as HTMLSelectElement)
                        .value as DampingCoefficientRateUnits,
                    )
                  "
                >
                  <option value="" disabled>
                    {{ t("aeroBody.dampingChooseUnits") }}
                  </option>
                  <option value="per_radian">per_radian</option>
                  <option value="per_degree">per_degree</option>
                </select>
              </div>

              <div class="overflow-x-auto">
                <table class="min-w-full table-fixed border-collapse text-left">
                  <thead>
                    <tr class="border-b border-line/70">
                      <th
                        v-for="head in aeroAuthorTables[def.kind].header"
                        :key="head"
                        class="w-28 px-2 py-2 font-mono text-[10px] font-medium uppercase text-text-muted"
                      >
                        {{ head }}
                      </th>
                      <th class="w-10 px-2 py-2" />
                    </tr>
                  </thead>
                  <tbody>
                    <tr
                      v-for="(row, rowIdx) in aeroAuthorTables[def.kind].rows"
                      :key="`${def.kind}-${rowIdx}`"
                      class="border-b border-line/40 last:border-0"
                    >
                      <td
                        v-for="(cell, colIdx) in row"
                        :key="`${def.kind}-${rowIdx}-${colIdx}`"
                        class="px-2 py-1.5"
                      >
                        <input
                          type="number"
                          step="any"
                          class="h-8 w-full min-w-20 border-0 border-b border-line bg-transparent px-0 font-mono text-xs tabular-nums text-text-primary focus:border-accent focus:outline-none focus:ring-0 disabled:cursor-not-allowed disabled:border-warning/35 disabled:bg-warning/[0.025]"
                          :value="cell"
                          :disabled="isSigned"
                          :aria-label="`${def.label} ${aeroAuthorTables[def.kind].header[colIdx]} row ${rowIdx + 1}`"
                          :data-testid="`aero-table-authoring-input-${def.kind}-${rowIdx}-${colIdx}`"
                          @input="
                            updateAeroAuthorCell(
                              def.kind,
                              rowIdx,
                              colIdx,
                              ($event.target as HTMLInputElement).value,
                            )
                          "
                        />
                      </td>
                      <td class="px-2 py-1.5">
                        <button
                          type="button"
                          class="inline-flex h-7 w-7 items-center justify-center rounded border border-line text-text-muted transition-colors hover:border-red-500 hover:text-red-500 disabled:cursor-not-allowed disabled:opacity-40"
                          :disabled="
                            isSigned ||
                            aeroAuthorTables[def.kind].rows.length <=
                              def.seed.rows.length
                          "
                          :aria-label="t('aeroBody.tableRemoveRow')"
                          :data-testid="`aero-table-authoring-remove-${def.kind}-${rowIdx}`"
                          @click="removeAeroAuthorRow(def.kind, rowIdx)"
                        >
                          <Trash2 :size="12" :stroke-width="1.7" />
                        </button>
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>

              <div class="flex justify-end px-3 py-2.5">
                <button
                  type="button"
                  class="inline-flex items-center gap-1.5 rounded-md border border-line px-2.5 py-1 text-2xs font-medium text-text-secondary transition-colors hover:border-accent hover:text-accent disabled:cursor-not-allowed disabled:opacity-50"
                  :disabled="isSigned"
                  :data-testid="`aero-table-authoring-add-${def.kind}`"
                  @click="addAeroAuthorRow(def.kind)"
                >
                  <Plus :size="12" :stroke-width="1.7" />
                  {{ t("aeroBody.tableAddRow") }}
                </button>
              </div>
            </div>
          </div>
        </template>
      </section>

      <!-- ── CSV slot ──────────────────────────────────────────── -->
      <section
        v-if="aero.preset === 'custom-csv'"
        class="space-y-3 border-t border-line pt-6"
        data-testid="aero-csv-section"
      >
        <div class="text-2xs text-text-muted">
          {{ t("aeroBody.customCsv") }}
        </div>
        <div class="flex items-center gap-3">
          <button
            data-testid="aero-csv-pick"
            class="inline-flex items-center gap-2 rounded-md border border-line bg-graphite-surface/40 px-4 py-2 text-sm font-medium text-text-secondary transition-colors hover:border-accent hover:text-accent disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="isSigned"
            :aria-label="t('aeroBody.chooseFileAria')"
            @click="pickFile"
          >
            <Upload :size="13" :stroke-width="1.6" />
            <span>{{
              aero.csvFilename
                ? t("aeroBody.replaceFile")
                : t("aeroBody.chooseFile")
            }}</span>
          </button>
          <span
            v-if="aero.csvFilename"
            data-testid="aero-csv-filename"
            class="font-mono text-2xs text-text-secondary"
          >
            {{ aero.csvFilename }}
          </span>
        </div>
        <input
          ref="fileInput"
          type="file"
          accept=".csv,text/csv"
          class="hidden"
          data-testid="aero-csv-input"
          :disabled="isSigned"
          :aria-label="t('aeroBody.csvUploadAria')"
          @change="onFile"
        />

        <!-- Success badge: the parser succeeded and the grid is now in
           the store; the next run will send aero_override to the server. -->
        <div
          v-if="aero.csvGrid && !csvParseError"
          data-testid="aero-csv-success"
          class="flex items-start gap-2.5 rounded-md border border-emerald-600/30 bg-emerald-600/[0.05] px-3 py-2.5 text-2xs text-text-secondary"
          role="status"
          aria-live="polite"
          aria-atomic="true"
        >
            <Check
              :size="13"
              :stroke-width="1.8"
              class="mt-0.5 shrink-0 text-emerald-500"
            />
            <div class="space-y-1">
              <div class="font-display font-medium text-emerald-500">
                {{
                  t("aeroBody.gridParsed", {
                    mach: aero.csvGrid.machAxis.length,
                    alpha: aero.csvGrid.alphaAxisDeg.length,
                  })
                }}
              </div>
              <div class="leading-relaxed text-text-muted">
                {{ t("aeroBody.gridConsumeHint") }}
              </div>
            </div>
          </div>


        <!--
        J-CAT-VALIDATION (2026-06-21) — three-tier physical validator
        over the override grid. Same `aeroValidation` result drives
        `isSaveBlockedByValidation` below, so the panel and the save
        gate can never disagree. Hidden when no override exists.
      -->
        <AeroValidationPanel v-if="aeroValidation" :result="aeroValidation" />

        <!--
        J-CAT-SAVE (2026-06-21) — contextual "Save edited grid as
        scenario" trigger. Visible whenever the operator has produced a
        valid override grid (uploaded a CSV or applied catalog-cell
        edits). Disabled when Tier 1 issues block save.
      -->
        <div
          v-if="aero.csvGrid && !csvParseError && !isSigned"
          class="flex items-center justify-end"
          data-testid="aero-save-as-scenario-row"
        >
          <button
            type="button"
            data-testid="aero-save-as-scenario-trigger"
            :aria-label="t('aeroBody.saveEditedGridAria')"
            :disabled="isSaveBlockedByValidation"
            :title="
              isSaveBlockedByValidation
                ? t('aeroValidation.blockSaveNotice')
                : undefined
            "
            class="inline-flex items-center gap-2 rounded-md border border-accent/40 bg-accent/[0.08] px-3 py-1.5 text-2xs font-medium text-accent transition-colors hover:border-accent hover:bg-accent/[0.16] focus-visible:ring-1 focus-visible:ring-accent disabled:cursor-not-allowed disabled:border-red-500/40 disabled:bg-red-500/[0.05] disabled:text-red-500/70 disabled:hover:border-red-500/40 disabled:hover:bg-red-500/[0.05]"
            @click="openSaveDialog"
          >
            <Check :size="12" :stroke-width="1.8" />
            {{ t("aeroBody.saveEditedGrid") }}
          </button>
        </div>

        <!-- Error: parser rejected the file; the wizard is back in the
           "no file" state so the user can't accidentally launch a run
           with a half-loaded grid. -->
        <div
          v-if="csvParseError"
          data-testid="aero-csv-error"
          class="flex items-start gap-2.5 rounded-md border border-red-500/30 bg-red-500/[0.05] px-3 py-2.5 text-2xs text-text-secondary"
          role="alert"
          aria-live="polite"
          aria-atomic="true"
        >
          <X
            :size="13"
            :stroke-width="1.8"
            class="mt-0.5 shrink-0 text-red-500"
          />
          <div class="space-y-1">
            <div class="font-display font-medium text-red-500">
              {{ t("aeroBody.csvRejected") }}
            </div>
            <div class="font-mono leading-relaxed text-text-muted">
              {{ csvParseError }}
            </div>
          </div>
        </div>

        <p class="text-2xs text-text-muted">
          {{ t("aeroBody.csvFormatHint1") }}
          <code class="font-mono">Mach, alpha_deg, CA, CN, CM</code>
          {{ t("aeroBody.csvFormatHint2") }}
        </p>
      </section>

      <!-- CA table angle basis — signed, authored, and executed per stage. -->
      <section
        class="space-y-4 border-t border-line pt-6"
        data-testid="ca-angle-policy-section"
        aria-labelledby="ca-angle-policy-title"
      >
        <div class="flex flex-wrap items-baseline justify-between gap-2">
          <div>
            <h2 id="ca-angle-policy-title" class="text-2xs text-text-muted">
              {{ t("aeroBody.caAnglePolicyTitle") }}
            </h2>
            <p
              id="ca-angle-policy-description"
              class="mt-1 max-w-3xl text-2xs leading-relaxed text-text-muted"
            >
              {{ t("aeroBody.caAnglePolicyBody") }}
            </p>
          </div>
          <div class="flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <code class="font-mono text-[10px] text-text-secondary">
              ca_angle_policy
            </code>
            <span
              class="font-mono text-[10px] text-text-muted"
              data-testid="ca-angle-policy-source"
              role="status"
            >
              source: {{ caAnglePolicySource }}
            </span>
          </div>
        </div>


          <fieldset
            class="grid gap-3 lg:grid-cols-2"
            aria-describedby="ca-angle-policy-description ca-angle-policy-warning"
          >
            <legend class="sr-only">
              {{ t("aeroBody.caAnglePolicyTitle") }}
            </legend>
            <label
              v-for="policy in [
                'total_angle',
                'pitch_plane_alpha',
              ] as const"
              :key="policy"
              class="group rounded-lg border p-4 transition-colors focus-within:ring-2 focus-within:ring-accent/45"
              :class="[
                effectiveCaAnglePolicy === policy
                  ? 'border-accent bg-accent/[0.055]'
                  : 'border-line bg-graphite-surface/25',
                isSigned
                  ? 'cursor-not-allowed opacity-75'
                  : 'cursor-pointer hover:border-accent/50',
              ]"
              :data-testid="`ca-angle-policy-${policy}`"
            >
              <div class="flex items-start gap-3">
                <input
                  type="radio"
                  name="ca-angle-policy"
                  :value="policy"
                  :checked="effectiveCaAnglePolicy === policy"
                  :disabled="isSigned"
                  :aria-describedby="`ca-angle-policy-${policy}-description`"
                  class="mt-1 h-3.5 w-3.5 accent-accent disabled:cursor-not-allowed"
                  @change="updateCaAnglePolicy(policy)"
                />
                <div class="min-w-0 flex-1">
                  <div
                    class="font-display text-sm font-medium text-text-primary"
                  >
                    {{ t(`aeroBody.caAnglePolicy.${policy}`) }}
                  </div>
                  <div
                    :id="`ca-angle-policy-${policy}-description`"
                    class="mt-1 text-2xs leading-relaxed text-text-muted"
                  >
                    {{ t(`aeroBody.caAnglePolicyDescription.${policy}`) }}
                  </div>
                </div>
              </div>
            </label>
          </fieldset>


        <p
          id="ca-angle-policy-warning"
          class="text-2xs leading-relaxed text-warning"
        >
          {{ t("aeroBody.caAnglePolicyWarning") }}
        </p>
      </section>

      <!-- Generic aerodynamic-angle model — authored per stage. -->
      <section
        class="space-y-4 border-t border-line pt-6"
        data-testid="sideslip-angle-policy-section"
        aria-labelledby="sideslip-model-title"
      >
        <div class="flex flex-wrap items-baseline justify-between gap-2">
          <div>
            <h2 id="sideslip-model-title" class="text-2xs text-text-muted">
              {{ t("aeroBody.sideslipModelTitle") }}
            </h2>
            <p
              id="sideslip-model-description"
              class="mt-1 max-w-3xl text-2xs leading-relaxed text-text-muted"
            >
              {{ t("aeroBody.sideslipModelBody") }}
            </p>
          </div>
          <div class="flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <code class="font-mono text-[10px] text-text-secondary">
              sideslip_angle_policy
            </code>
            <span
              class="font-mono text-[10px] text-text-muted"
              data-testid="sideslip-angle-policy-source"
              role="status"
            >
              source: {{ sideslipPolicySource }}
            </span>
          </div>
        </div>


          <fieldset
            class="grid gap-3 lg:grid-cols-2"
            aria-describedby="sideslip-model-description sideslip-model-warning"
          >
            <legend class="sr-only">
              {{ t("aeroBody.sideslipModelTitle") }}
            </legend>
            <label
              v-for="policy in [
                'three_dimensional_velocity',
                'axial_yaw_plane',
              ] as const"
              :key="policy"
              class="group rounded-lg border p-4 transition-colors focus-within:ring-2 focus-within:ring-accent/45"
              :class="[
                effectiveSideslipAnglePolicy === policy
                  ? 'border-accent bg-accent/[0.055]'
                  : 'border-line bg-graphite-surface/25',
                isSigned
                  ? 'cursor-not-allowed opacity-75'
                  : 'cursor-pointer hover:border-accent/50',
              ]"
              :data-testid="`sideslip-policy-${policy}`"
            >
              <div class="flex items-start gap-3">
                <input
                  type="radio"
                  name="sideslip-angle-policy"
                  :value="policy"
                  :checked="effectiveSideslipAnglePolicy === policy"
                  :disabled="isSigned"
                  :aria-describedby="`sideslip-policy-${policy}-description sideslip-policy-${policy}-formula`"
                  class="mt-1 h-3.5 w-3.5 accent-accent disabled:cursor-not-allowed"
                  @change="updateSideslipAnglePolicy(policy)"
                />
                <div class="min-w-0 flex-1">
                  <div
                    class="font-display text-sm font-medium text-text-primary"
                  >
                    {{ t(`aeroBody.sideslipAnglePolicy.${policy}`) }}
                  </div>
                  <div
                    :id="`sideslip-policy-${policy}-description`"
                    class="mt-1 text-2xs leading-relaxed text-text-muted"
                  >
                    {{ t(`aeroBody.sideslipAnglePolicyDescription.${policy}`) }}
                  </div>
                </div>
              </div>

              <svg
                class="mt-4 h-32 w-full rounded-md border border-line/70 bg-graphite-deeper/55"
                viewBox="0 0 360 132"
                role="img"
                :aria-label="t(`aeroBody.sideslipAnglePolicyDiagram.${policy}`)"
              >
                <defs>
                  <marker
                    :id="`sideslip-arrow-${policy}`"
                    viewBox="0 0 10 10"
                    refX="8"
                    refY="5"
                    markerWidth="6"
                    markerHeight="6"
                    orient="auto-start-reverse"
                  >
                    <path d="M 0 0 L 10 5 L 0 10 z" fill="#55c6e8" />
                  </marker>
                </defs>
                <line x1="52" y1="86" x2="306" y2="86" stroke="#64748b" />
                <line x1="52" y1="86" x2="52" y2="18" stroke="#64748b" />
                <line
                  x1="52"
                  y1="86"
                  x2="238"
                  y2="38"
                  stroke="#55c6e8"
                  stroke-width="3"
                  :marker-end="`url(#sideslip-arrow-${policy})`"
                />
                <path
                  d="M 91 86 A 39 39 0 0 0 89 76"
                  fill="none"
                  stroke="#a78bfa"
                  stroke-width="2"
                />
                <text x="42" y="18" fill="#94a3b8" font-size="11">v</text>
                <text x="91" y="73" fill="#a78bfa" font-size="12">β</text>
                <text
                  x="176"
                  y="103"
                  text-anchor="middle"
                  fill="#94a3b8"
                  font-size="10"
                >
                  {{
                    policy === "three_dimensional_velocity"
                      ? "longitudinal projection = √(u²+w²)"
                      : "axial projection = u"
                  }}
                </text>

                <!-- Denominator inset: make the physical distinction visible
                     instead of labelling both horizontal axes as plain u. -->
                <g v-if="policy === 'three_dimensional_velocity'">
                  <path
                    d="M 268 55 L 334 55 L 334 23 Z"
                    fill="none"
                    stroke="#f59e0b"
                    stroke-width="1.5"
                  />
                  <text x="299" y="68" fill="#94a3b8" font-size="9">u</text>
                  <text x="339" y="41" fill="#f59e0b" font-size="9">w</text>
                  <text
                    x="287"
                    y="31"
                    fill="#55c6e8"
                    font-size="9"
                    transform="rotate(-26 287 31)"
                  >
                    √(u²+w²)
                  </text>
                </g>
                <g v-else>
                  <text x="286" y="42" fill="#64748b" font-size="10">
                    {{ t("aeroBody.sideslipPitchExcluded") }}
                  </text>
                  <line
                    x1="282"
                    y1="48"
                    x2="342"
                    y2="28"
                    stroke="#f59e0b"
                    stroke-width="1.5"
                  />
                </g>
                <text
                  :id="`sideslip-policy-${policy}-formula`"
                  x="176"
                  y="121"
                  text-anchor="middle"
                  fill="#cbd5e1"
                  font-size="10"
                >
                  {{
                    policy === "three_dimensional_velocity"
                      ? "β = atan2(v, √(u²+w²))"
                      : "β = atan2(v, u)"
                  }}
                </text>
              </svg>
            </label>
          </fieldset>


        <p
          id="sideslip-model-warning"
          class="text-2xs leading-relaxed text-warning"
        >
          {{ t("aeroBody.sideslipModelWarning") }}
        </p>
      </section>

      <!-- ── Advanced ──────────────────────────────────────────── -->
      <section
        class="space-y-3 border-t border-line pt-6"
        data-testid="aero-advanced-section"
      >
        <div class="text-2xs text-text-muted">{{ t("aeroBody.advanced") }}</div>
        <div class="flex items-baseline gap-3">
          <label class="text-2xs text-text-muted">{{
            t("aeroBody.caMultiplier")
          }}</label>

            <input
              type="number"
              step="0.05"
              min="0.1"
              max="10.0"
              data-testid="aero-ca-multiplier"
              :value="aero.caMultiplier"
              :disabled="isSigned"
              :aria-label="t('aeroBody.caMultiplierAria')"
              class="w-24 border-0 border-b border-line bg-transparent px-0 py-1 font-mono text-sm tabular-nums text-text-primary focus:border-accent focus:outline-none focus:ring-0 disabled:cursor-not-allowed disabled:border-warning/35 disabled:bg-warning/[0.025]"
              @input="
                patch({
                  caMultiplier: clampCaMultiplier(
                    ($event.target as HTMLInputElement).value,
                  ),
                })
              "
            />

          <span class="text-2xs text-text-muted">
            {{ t("aeroBody.caTuningHint") }}
          </span>
        </div>
      </section>

      <!-- R3.8.7 ── Hypersonic / real-gas correction toggle ───────── -->
      <section
        class="space-y-3 border-t border-line pt-6"
        data-testid="high-mach-section"
      >
        <div class="flex items-baseline justify-between">
          <div class="text-2xs text-text-muted">
            {{ t("aeroBody.hypersonicRegime") }}
            <code
              class="ml-2 font-mono text-[10px] text-text-secondary"
              data-testid="high-mach-policy-key"
            >
              enable_high_mach_corrections
            </code>
          </div>
          <div class="flex items-center gap-3">
            <span
              class="font-mono text-2xs text-text-muted"
              data-testid="high-mach-policy-source"
            >
              source: {{ highMachPolicySource }}
            </span>
            <a
              class="text-2xs text-text-muted hover:text-accent"
              href="https://ntrs.nasa.gov/citations/19890017801"
              target="_blank"
              rel="noopener"
            >
              Anderson §3.4 ↗
            </a>
          </div>
        </div>

        <!-- Auto-suggest banner (only when the picked preset hints at
           a hypersonic trajectory and the toggle is still off). -->
        <div
          v-if="showHighMachSuggest"
          data-testid="high-mach-suggest-banner"
          class="flex items-start gap-2.5 rounded-md border border-accent/30 bg-accent/[0.05] px-3 py-2.5 text-2xs text-text-secondary"
          role="status"
          aria-live="polite"
          aria-atomic="true"
        >
          <Flame
            :size="13"
            :stroke-width="1.6"
            class="mt-0.5 shrink-0 text-accent"
          />
          <div class="space-y-1">
            <div class="font-display font-medium text-accent">
              {{ t("aeroBody.suggestTitle") }}
            </div>
            <div class="leading-relaxed text-text-muted">
              <code class="font-mono text-text-secondary">{{
                derivedPreset
              }}</code>
              {{ t("aeroBody.suggestBody") }}
            </div>
          </div>
        </div>

        <!-- Toggle + cone-angle knob -->
        <label
          class="flex cursor-pointer items-start gap-3 rounded-md border border-line bg-graphite-surface/30 p-3"
        >

            <input
              type="checkbox"
              data-testid="high-mach-toggle"
              :checked="aero.enableHighMachCorrections"
              :disabled="isSigned"
              :aria-label="t('aeroBody.highMachAria')"
              class="mt-0.5 h-3.5 w-3.5 cursor-pointer accent-accent disabled:cursor-not-allowed disabled:ring-1 disabled:ring-warning/50"
              @change="
                patch({
                  enableHighMachCorrections: ($event.target as HTMLInputElement)
                    .checked,
                })
              "
            />

          <span class="flex-1 space-y-1">
            <span class="font-display text-sm font-medium text-text-primary">
              {{ t("aeroBody.newtonianTitle") }}
            </span>
            <span class="block text-2xs leading-relaxed text-text-muted">
              {{ t("aeroBody.newtonianBody") }}
              <code class="font-mono">C<sub>p,max</sub>(M, γ) · sin²(θ)</code>.
              {{ t("aeroBody.newtonianBodyTail") }}
            </span>
          </span>
        </label>

        <div
          v-if="aero.enableHighMachCorrections"
          class="flex items-baseline gap-3 pl-7"
        >
          <label class="text-2xs text-text-muted">{{
            t("aeroBody.coneHalfAngle")
          }}</label>

            <input
              type="number"
              step="1"
              min="2"
              max="45"
              data-testid="high-mach-cone-angle"
              :value="aero.highMachConeHalfAngleDeg"
              :disabled="isSigned"
              :aria-label="t('aeroBody.coneAria')"
              class="w-20 border-0 border-b border-line bg-transparent px-0 py-1 font-mono text-sm tabular-nums text-text-primary focus:border-accent focus:outline-none focus:ring-0 disabled:cursor-not-allowed disabled:border-warning/35 disabled:bg-warning/[0.025]"
              @input="
                patch({
                  highMachConeHalfAngleDeg: clampCone(
                    ($event.target as HTMLInputElement).value,
                  ),
                })
              "
            />

          <span class="text-2xs text-text-muted">
            {{ t("aeroBody.coneHint") }}
          </span>
        </div>
      </section>

      <!-- R3.8.9 — Stabilization mechanism picker --------------------- -->
      <section
        class="space-y-3 border-t border-line pt-6"
        data-testid="stabilization-section"
      >
        <div class="flex items-baseline justify-between">
          <div class="text-2xs text-text-muted">
            {{ t("aeroBody.stabMechanism") }}
          </div>
          <a
            class="text-2xs text-text-muted hover:text-accent"
            href="https://apps.dtic.mil/sti/citations/AD0009837"
            target="_blank"
            rel="noopener"
          >
            Murphy BRL-1216 ↗
          </a>
        </div>
        <p class="text-2xs leading-relaxed text-text-muted">
          {{ t("aeroBody.stabIntro1") }} <code class="font-mono">spin</code>
          {{ t("aeroBody.stabIntro2") }} <code class="font-mono">fin</code>
          {{ t("aeroBody.stabIntro3") }}
        </p>
        <CardPicker
          :items="stabilizationCards"
          :selected="aero.stabilizationMode"
          :disabled="disabledStabilizationModes"
          :disabled-tooltip="disabledStabilizationTooltip"
          :read-only-disabled="isSigned"
          @select="patch({ stabilizationMode: $event as StabilizationMode })"
        />


        <!-- Per-mode params: only Spin needs them. -->
        <div
          v-if="aero.stabilizationMode === 'spin'"
          class="space-y-3 rounded-md border border-line bg-graphite-surface/20 p-4"
          data-testid="spin-params"
        >
          <div class="text-2xs uppercase tracking-wide text-text-muted">
            {{ t("aeroBody.spinParams") }}
          </div>
          <div class="flex items-baseline gap-3">
            <label class="w-44 text-2xs text-text-muted">{{
              t("aeroBody.initialSpinRate")
            }}</label>

              <input
                type="number"
                step="50"
                min="0"
                max="3000"
                data-testid="spin-rate"
                :value="aero.initialSpinRateRadS"
                :disabled="isSigned"
                :aria-label="t('aeroBody.spinRateAria')"
                class="w-24 border-0 border-b border-line bg-transparent px-0 py-1 font-mono text-sm tabular-nums text-text-primary focus:border-accent focus:outline-none focus:ring-0 disabled:cursor-not-allowed disabled:border-warning/35 disabled:bg-warning/[0.025]"
                @input="
                  patch({
                    initialSpinRateRadS: clampSpinRate(
                      ($event.target as HTMLInputElement).value,
                    ),
                  })
                "
              />

            <span class="text-2xs text-text-muted">
              {{ t("aeroBody.spinRateHint") }}
            </span>
          </div>
          <div class="flex items-baseline gap-3">
            <label class="w-44 text-2xs text-text-muted">{{
              t("aeroBody.bodyDiameter")
            }}</label>

              <input
                type="number"
                step="0.005"
                min="0.01"
                max="2.0"
                data-testid="spin-diameter"
                :value="aero.spinBodyDiameterM"
                :disabled="isSigned"
                :aria-label="t('aeroBody.spinDiamAria')"
                class="w-24 border-0 border-b border-line bg-transparent px-0 py-1 font-mono text-sm tabular-nums text-text-primary focus:border-accent focus:outline-none focus:ring-0 disabled:cursor-not-allowed disabled:border-warning/35 disabled:bg-warning/[0.025]"
                @input="
                  patch({
                    spinBodyDiameterM: clampDiameter(
                      ($event.target as HTMLInputElement).value,
                    ),
                  })
                "
              />

            <span class="text-2xs text-text-muted">{{
              t("aeroBody.spinDiamHint")
            }}</span>
            <button
              v-if="
                aero.spinBodyDiameterM !==
                (vehicle.draft.frame?.diameter_m ?? SPIN_DEFAULTS.bodyDiameterM)
              "
              type="button"
              data-testid="spin-diameter-reset"
              class="ml-1 rounded px-1.5 py-0.5 text-2xs text-accent hover:bg-accent/10 disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="isSigned"
              :aria-label="t('aeroBody.resetFrameDiamAria')"
              @click="
                patch({
                  spinBodyDiameterM:
                    vehicle.draft.frame?.diameter_m ??
                    SPIN_DEFAULTS.bodyDiameterM,
                })
              "
            >
              {{ t("aeroBody.resetFrameDiam") }}
            </button>
          </div>
          <p class="ml-[calc(11rem+0.75rem)] text-2xs text-text-muted/70">
            {{ t("aeroBody.spinDiamNote") }}
          </p>
          <div class="flex items-baseline gap-3">
            <label class="w-44 text-2xs text-text-muted">{{
              t("aeroBody.magnusCoeff")
            }}</label>

              <input
                type="number"
                step="0.05"
                min="0"
                max="1"
                data-testid="spin-magnus"
                :value="aero.spinMagnusCoefficient"
                :disabled="isSigned"
                :aria-label="t('aeroBody.magnusAria')"
                class="w-24 border-0 border-b border-line bg-transparent px-0 py-1 font-mono text-sm tabular-nums text-text-primary focus:border-accent focus:outline-none focus:ring-0 disabled:cursor-not-allowed disabled:border-warning/35 disabled:bg-warning/[0.025]"
                @input="
                  patch({
                    spinMagnusCoefficient: clampMagnus(
                      ($event.target as HTMLInputElement).value,
                    ),
                  })
                "
              />

            <span class="text-2xs text-text-muted">{{
              t("aeroBody.magnusHint")
            }}</span>
          </div>
          <div class="flex items-baseline gap-3">
            <label class="w-44 text-2xs text-text-muted">{{
              t("aeroBody.rollingDamping")
            }}</label>

              <input
                type="number"
                step="0.0005"
                min="-1"
                max="0"
                data-testid="spin-damping"
                :value="aero.spinRollingDampingCoefficient"
                :disabled="isSigned"
                :aria-label="t('aeroBody.rollingAria')"
                class="w-24 border-0 border-b border-line bg-transparent px-0 py-1 font-mono text-sm tabular-nums text-text-primary focus:border-accent focus:outline-none focus:ring-0 disabled:cursor-not-allowed disabled:border-warning/35 disabled:bg-warning/[0.025]"
                @input="
                  patch({
                    spinRollingDampingCoefficient: clampDamping(
                      ($event.target as HTMLInputElement).value,
                    ),
                  })
                "
              />

            <span class="text-2xs text-text-muted">{{
              t("aeroBody.rollingHint")
            }}</span>
          </div>
        </div>

        <!-- TVC / RCS hint: no extra physics, just allocator routing. -->
        <div
          v-if="
            aero.stabilizationMode === 'tvc' || aero.stabilizationMode === 'rcs'
          "
          class="rounded-md border border-text-muted/30 bg-graphite-surface/20 px-3 py-2.5 text-2xs leading-relaxed text-text-muted"
          data-testid="stabilization-hint"
          role="status"
          aria-live="polite"
          aria-atomic="true"
        >
          <strong class="text-text-secondary">{{
            t("aeroBody.stabHintPrefix")
          }}</strong>
          {{ t("aeroBody.stabHintBody") }}
          <code class="font-mono">{{ aero.stabilizationMode }}</code
          >؛
          {{ t("aeroBody.stabHintTail") }}
          <code class="font-mono">FinAllocator</code>
          {{ t("aeroBody.stabHintTail2") }}
        </div>
      </section>
    </div>

    <WizardFooter :pages="WIZARD_PAGES" :can-continue="canContinue" />
  </div>

  <!--
    J-R7.RULE94.BLANK Phase C (2026-06-07) — Empty state for a blank
    draft. Pre-fix a watchEffect silently wrote a derived
    `AerodynamicsSpec` (preset from family + fin-location). The button
    below calls `initializeAero()` which shares the same factory
    `buildDefaultAerodynamics` (Rule #23) but EXPLICIT operator intent.
  -->
  <div v-else class="space-y-8" data-testid="aero-empty-state">
    <WizardPageHeader page="1.5" :title="t('stage1.page17.title')">
      {{ t("stage1.page17.subtitle") }}
    </WizardPageHeader>
    <div
      class="rounded-lg border border-line bg-graphite-elevated/30 px-6 py-10 text-center"
    >
      <p class="text-sm text-text-secondary">
        {{ t("aeroBody.emptyStateTitle") }}
      </p>
      <p class="mx-auto mt-2 max-w-md text-xs leading-relaxed text-text-muted">
        {{ t("aeroBody.emptyStateBody") }}
      </p>
      <button
        type="button"
        class="mt-6 rounded-full bg-accent px-6 py-2.5 text-sm font-medium text-graphite-deeper shadow-[0_4px_24px_rgba(79,184,214,0.18)] transition-shadow duration-300 hover:shadow-[0_8px_36px_rgba(79,184,214,0.30)] disabled:cursor-not-allowed disabled:opacity-50"
        :disabled="isSigned"
        data-testid="aero-init-button"
        @click="initializeAero"
      >
        {{ t("aeroBody.emptyStateCta") }}
      </button>
    </div>
    <WizardFooter :pages="WIZARD_PAGES" :can-continue="false" />
  </div>

  <!--
    J-CAT-SAVE (2026-06-21) — shared scenario-save dialog. Mounted at
    template root so it works in both branches of the `v-if="aero"`
    split. `defaultName` seeds the input with cloneSource + filename.
  -->
  <SaveScenarioDialog
    :open="saveDialogOpen"
    :default-name="saveDialogDefaultName"
    @close="saveDialogOpen = false"
    @saved="onScenarioSaved"
  />
</template>
