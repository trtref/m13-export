<script setup lang="ts">
/**
 * Stage 1.6 — Mass properties (DESIGN_VISION §3.1).
 *
 * Captures two anchors of the mass timeline (wet / dry). The engine
 * interpolates between them following the thrust curve in 1.3.
 *
 * J-R7.11.4 Phase E — Per-stage authoring.
 *
 *   - Single-stage rockets (draft.stages.length <= 1) render the
 *     legacy single rocket-level wet/dry anchor (bit-exact).
 *   - Multi-stage rockets show a StageTabPicker at the top + author
 *     `stage.massProperties` per stage. The rocket-level
 *     `draft.massProperties` is mirrored from the booster's anchors
 *     so legacy single-blob consumers (the badges, the WASM design
 *     estimator) keep working until Phase F migrates them.
 *
 * Per-stage defaults are seeded from the stage's `propulsion`
 * blob when present (`dry_mass_kg` + `propellant_mass_kg` give wet
 * = dry + propellant). When the propulsion field is null we fall
 * back to the historical 12.5 / 11.1 defaults for parity with
 * pre-Phase-E drafts.
 *
 * @req SR-DSN-MULTISTAGE-MASS-001
 */
import { computed, inject, ref, type Ref } from "vue";
import { Fuel, Lock, Weight } from "lucide-vue-next";

import WizardPageHeader from "@/components/wizard/WizardPageHeader.vue";
import MassPropertiesEvolution from "@/components/vehicle/MassPropertiesEvolution.vue";
import { t } from "@/i18n/useI18n";
import WizardFooter from "@/components/wizard/WizardFooter.vue";
import StageTabPicker from "@/components/wizard/StageTabPicker.vue";
import {
  isStageMassComplete,
  isStageUnpowered,
  stageWetMassLabelKg,
  withPropulsionMass,
} from "@/composers/stageMassReadiness";
import { extractPropulsionFromStage } from "@/composers/draftToDesignSpec";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { WIZARD_PAGES } from "@/types/vehicle";
import type { MassPropertiesSpec, StagePropulsionSpec } from "@/types/vehicle";

const vehicle = useVehicleStore();

// J-R7.34.MASS (2026-05-25) — Signed-draft guard, mirrors Page 1.2's
// pattern. `useVehicleStore.update()` already enforces this at the
// store layer (returns silently on signed drafts), but disabling the
// inputs at the DOM level prevents the operator from typing into a
// frozen draft and watching their edits vanish without feedback.
// `signedAt` is a top-level store ref (not a draft property), so we
// read it via `vehicle.signedAt` rather than `vehicle.draft.signedAt`.
// Pairs with `page16_a11y.spec.ts` (Rule #31 Gap #4 regression guard).
// J-CAT-LIVE §3.5 — honour the central wizard lock (catalog-reference
// mode locks every page, not just the signed-draft case). Falls back to
// the legacy signed-draft guard when no provider is present (standalone
// mounts / unit tests). Keeps the `isSigned` name the template binds to.
const injectedWizardLocked = inject<Ref<boolean> | null>("wizardLocked", null);
const isSigned = computed(
  () => injectedWizardLocked?.value ?? vehicle.signedAt != null,
);
const readOnlyCopyPrefix = computed(() =>
  vehicle.signedAt !== null ? "signedReadOnly" : "readOnly",
);

// J-R7.34.MASS (2026-05-25) — Numeric defaults extracted to named
// constants (Rule #25 self-documenting). Pre-fix these lived inline
// in `defaultStageMass`; pulling them out makes them grep-able and
// gives the comment a single source of truth.
//
// Values are the historical 12.5/11.1 kg pair that pre-Phase-E
// drafts seeded into single-stage rockets — kept for bit-exact
// parity with legacy autosaves. The CG ratios (0.55 wet, 0.50 dry)
// place the centre of gravity slightly aft of mid-body for the wet
// anchor (propellant dominates) and forward for dry (warhead
// dominates), matching the canonical slender-rocket profile.
const LEGACY_DEFAULT_WET_KG = 12.5;
const LEGACY_DEFAULT_DRY_KG = 11.1;
const DEFAULT_WET_CG_RATIO = 0.55;
const DEFAULT_DRY_CG_RATIO = 0.5;
const DEFAULT_WET_INERTIA: readonly [number, number, number] = [0.05, 1.4, 1.4];
const DEFAULT_DRY_INERTIA: readonly [number, number, number] = [0.04, 1.1, 1.1];

// J-R7.34.MASS-RULE25 (2026-05-25) — Rule #25 magic-number extraction
// closure. The constants below were inline literals scattered through
// `defaultStageMass`, `propellantFraction`, and the cg-shift display
// computeds. Pulling them out makes them grep-able + lets the
// `tools/check_magic_numbers.py` ruff PLR2004 gate (J-R7.14.1) stay
// quiet over Page 1.6 once it ships.
//
// `MIN_STAGE_DRY_KG` mirrors the Pydantic floor on
// `_MassAnchorOverride.mass_kg` (`ge=0.1` — PHYSICAL_ENVELOPE
// `vehicle-mass-dry-kg`); using the same literal across both layers
// would surface as a parity drift in `tools/check_physical_envelope.py`
// if either side bumped without the other.
//
// `PERCENT_FACTOR` + `METRES_TO_MM` are unit-conversion factors used
// only by the display computeds; they don't need an `_si` suffix
// because they're not stored values.

/** Minimum positive dry-mass floor (kg). Matches Pydantic `_MassAnchorOverride.mass_kg ge=0.1`. */
const MIN_STAGE_DRY_KG = 0.1;
/** Fraction-to-percentage conversion factor. */
const PERCENT_FACTOR = 100;
/** SI metres-to-millimetres conversion factor. */
const METRES_TO_MM = 1000;
/** Sentinel body length used in `defaultStageMass` when frame is un-authored (m). */
const FALLBACK_BODY_LENGTH_M = 1.0;
/** Decimal places when displaying metric length values (CG warning banner). */
const METRES_DISPLAY_PRECISION = 3;

const multistage = computed(() => vehicle.draft.stages.length >= 2);

const activeStageIdx = ref(0);

const activeStage = computed(() => {
  const idx = multistage.value ? activeStageIdx.value : 0;
  return vehicle.draft.stages[idx] ?? null;
});

// J-MASS-SINGLE-SOURCE (2026-06-28) — wet/dry mass are NOT authored on
// this page. They are derived from the active stage's propulsion spec
// (Page 1.3: dry_mass_kg + propellant_mass_kg), so the two pages can
// never disagree (Rule #3 single-source + Rule #15 root-cause). This
// page authors only CG + inertia. The mass inputs below are read-only
// mirrors with a provenance caption (Rule #36 + Rule #88).
const activeStagePropulsion = computed<StagePropulsionSpec | null>(() => {
  return (
    (activeStage.value?.propulsion as StagePropulsionSpec | null) ??
    null
  );
});

const activeStageUnpowered = computed(() => {
  const stage = activeStage.value;
  return stage != null && isStageUnpowered(stage);
});

/**
 * Default wet/dry anchors for a freshly opened stage tab. When the
 * stage has authored `propulsion`, propellant_mass_kg + dry_mass_kg
 * carry through; otherwise we fall back to the rocket-level legacy
 * defaults so pre-Phase-E behaviour is bit-exact.
 */
function defaultStageMass(stageIdx: number): MassPropertiesSpec {
  const len = vehicle.draft.frame?.length_m ?? FALLBACK_BODY_LENGTH_M;
  const stage = vehicle.draft.stages[stageIdx];
  const propulsion = stage?.propulsion;
  if (propulsion) {
    const dry = Math.max(MIN_STAGE_DRY_KG, propulsion.dry_mass_kg ?? 0);
    const prop = Math.max(0, propulsion.propellant_mass_kg ?? 0);
    return {
      wet: {
        mass_kg: dry + prop,
        cg_x_m: len * DEFAULT_WET_CG_RATIO,
        inertia_kgm2: [...DEFAULT_WET_INERTIA],
      },
      dry: {
        mass_kg: dry,
        cg_x_m: len * DEFAULT_DRY_CG_RATIO,
        inertia_kgm2: [...DEFAULT_DRY_INERTIA],
      },
    };
  }
  return {
    wet: {
      mass_kg: LEGACY_DEFAULT_WET_KG,
      cg_x_m: len * DEFAULT_WET_CG_RATIO,
      inertia_kgm2: [...DEFAULT_WET_INERTIA],
    },
    dry: {
      mass_kg: LEGACY_DEFAULT_DRY_KG,
      cg_x_m: len * DEFAULT_DRY_CG_RATIO,
      inertia_kgm2: [...DEFAULT_DRY_INERTIA],
    },
  };
}

/**
 * Bootstrap the legacy rocket-level blob whenever it is missing — this
 * keeps single-stage drafts and pre-Phase-E behaviour bit-exact.
 *
 * Rule #15 + Rule #13 defense-in-depth (J-R7.34.MASS-GUARDB closure
 * of Rule #31 audit Gap B, 2026-05-25):
 *
 * Pre-fix the watchEffect relied SOLELY on `vehicle.update()`'s
 * signed-draft guard (useVehicleStore.ts:268-281) to reject the
 * bootstrap on signed drafts — silent rejection in production, only
 * a console.warn in DEV. That's defense-in-depth at the WRITE site,
 * but the watchEffect itself had no awareness of the signed state.
 * A future weakening of the store guard (e.g. accidental removal of
 * the check, race condition during signing) would let the watchEffect
 * silently overwrite a signed draft's null massProperties with
 * heuristic defaults — a Rule #11 invariant violation (signed drafts
 * are immutable by contract).
 *
 * Post-fix the watchEffect explicitly bails on `isSigned.value` BEFORE
 * touching the store. Two layers of defense:
 *   1. This explicit gate (intent-at-source)
 *   2. The store-layer `update()` guard (defense-in-depth backstop)
 *
 * Regression locked by `page16_a11y.spec.ts::watchEffect bootstrap
 * does not escape signed-draft guard`.
 *
 * @req Rule #11 + Rule #13 + Rule #15 (intent-at-source) signed-draft invariant
 */
// J-R7.RULE94.BLANK Phase C (2026-06-07) — Operator-explicit mass
// initialisation, NOT silent default seeding.
//
// Pre-fix this watchEffect silently wrote `defaultStageMass(0)`
// (heuristic wet/dry/CG/inertia values derived from a 1m body) into
// the draft the first time the page mounted on a blank wizard. The
// operator's literal request ("لا اريد ان تظهر اي بيانات افتراضية
// نهائيا") rules that out. New contract: `massProperties === null`
// ⇒ template renders empty-state `<div v-else>` with an explicit
// "Add mass properties" button that calls `initializeMass()` below.
// The defaults the button writes are operator-acknowledged (single
// click = "I want a starting point I can tune") rather than silent.
function initializeMass(): void {
  if (isSigned.value) return;
  if (vehicle.draft.massProperties !== null) return; // idempotent
  vehicle.update({ massProperties: defaultStageMass(0) });
}

/**
 * The currently-edited mass blob.
 *
 *   - Multi-stage path: reads `draft.stages[activeStageIdx].massProperties`
 *     (or the auto-seeded defaults if the operator has not opened
 *     this tab before).
 *   - Single-stage path: reads `draft.massProperties` (legacy).
 */
const mp = computed<MassPropertiesSpec | null>(() => {
  if (multistage.value) {
    const stage = vehicle.draft.stages[activeStageIdx.value];
    const base =
      (stage?.massProperties as MassPropertiesSpec | null | undefined) ??
      defaultStageMass(activeStageIdx.value);
    return withPropulsionMass(base, activeStagePropulsion.value);
  }
  const base = vehicle.draft.massProperties as MassPropertiesSpec | null;
  if (base == null) return null;
  return withPropulsionMass(base, activeStagePropulsion.value);
});

/**
 * J-STAGE1-CONSISTENCY.6 (2026-06-04) — Rule #36 / F30-adjacent fix.
 *
 * Pre-fix `cgWarning` was declared before `mp` and read directly from
 * `vehicle.draft.massProperties` (the rocket-level mirror). For a
 * multi-stage draft the rocket-level blob is the booster's mass
 * (Page16Mass.vue:240 `const rocketLevel = ...` mirror). So when the
 * operator switched to the sustainer tab and authored a CG that
 * exceeded the body length, the warning banner kept showing the
 * BOOSTER's stale comparison and went quiet on the active tab — the
 * operator could break the invariant without any UI feedback.
 *
 * Post-fix the warning reads `mp.value` (the same tab-aware computed
 * the inputs already use). `mp` is
 * always non-null because `defaultStageMass(activeStageIdx)` provides
 * a baseline whenever the active stage hasn't been authored yet, so
 * the null-guard collapses to a `len <= 0` early return.
 *
 * The body-length reference (`vehicle.draft.frame?.length_m`) stays
 * the TOTAL rocket length because per-stage `cg_x_m` is in
 * rocket-nose-relative coordinates (see `defaultStageMass:130`
 * — `len * DEFAULT_DRY_CG_RATIO` uses the same `len`).
 *
 * Regression locked by `page16_a11y.spec.ts::cg warning follows the
 * active stage tab in multi-stage drafts`.
 *
 * @req Rule #36 (output provenance) + Rule #15 (root-cause, no band-aid)
 */
const cgWarning = computed<string | null>(() => {
  const len = vehicle.draft.frame?.length_m ?? 0;
  if (len <= 0) return null;
  const m = mp.value;
  if (!m) return null;
  if (m.wet.cg_x_m > len)
    return t("massBody.wetCgExceeds", {
      cg: m.wet.cg_x_m.toFixed(METRES_DISPLAY_PRECISION),
      len: len.toFixed(METRES_DISPLAY_PRECISION),
    });
  if (m.dry.cg_x_m > len)
    return t("massBody.dryCgExceeds", {
      cg: m.dry.cg_x_m.toFixed(METRES_DISPLAY_PRECISION),
      len: len.toFixed(METRES_DISPLAY_PRECISION),
    });
  return null;
});

function patchAnchor(
  anchor: "wet" | "dry",
  patch: Partial<MassPropertiesSpec["wet"]>,
) {
  const current = mp.value;
  if (current == null) return;
  // J-MASS-SINGLE-SOURCE — `current` already carries propulsion-derived
  // mass (via `withPropulsionMass`), so spreading it persists the synced
  // mass alongside the operator's CG / inertia edit. Mass is never an
  // input on this page, so `patch` only ever touches cg_x_m / inertia.
  const next: MassPropertiesSpec = {
    ...current,
    [anchor]: { ...current[anchor], ...patch },
  };
  // Rule #31 Gap #4 closure — mark CG as manually authored so
  // Page 1.2's auto-scale knows to SKIP instead of overwriting.
  const cgTouched = "cg_x_m" in patch;
  const cgFlag = cgTouched || vehicle.draft.cgAuthored;
  if (multistage.value) {
    const nextStages = vehicle.draft.stages.map((s, i) =>
      i === activeStageIdx.value ? { ...s, massProperties: next } : s,
    );
    // Booster's mass becomes the rocket-level mirror so legacy badges
    // (WASM design estimator + Page 1.9 review snapshot) keep showing
    // numbers a single-blob consumer can read. Phase F migrates them
    // to read `draft.stages[].massProperties` directly.
    const rocketLevel =
      activeStageIdx.value === 0
        ? next
        : ((vehicle.draft.massProperties as MassPropertiesSpec | null) ?? next);
    vehicle.update({
      stages: nextStages,
      massProperties: rocketLevel,
      cgAuthored: cgFlag,
    });
  } else {
    vehicle.update({ massProperties: next, cgAuthored: cgFlag });
  }
}

const propellantMass = computed(() =>
  mp.value ? mp.value.wet.mass_kg - mp.value.dry.mass_kg : 0,
);

/**
 * Realized design burn from the same canonical projection consumed by the
 * design-feedback badges. Air-breathing/coast/invalid cases deliberately
 * remain null so the visualizer uses normalized Wet→Dry progress without
 * inventing a duration (Rules #23, #36 and #88).
 */
const realizedBurnDurationS = computed<number | null>(() => {
  if (activeStageUnpowered.value) return null;
  const realized = extractPropulsionFromStage(
    activeStagePropulsion.value,
    Math.max(0, propellantMass.value),
  );
  const duration = realized?.burn_time_s;
  return duration != null && Number.isFinite(duration) && duration > 0
    ? duration
    : null;
});

const activeStageNumber = computed(
  () => activeStage.value?.index ?? activeStageIdx.value + 1,
);
const activeStageName = computed(
  () =>
    activeStage.value?.name ||
    t("massBody.evolution.stageFallback", {
      number: activeStageNumber.value,
    }),
);
const activeStageIdentity = computed(
  () =>
    `${activeStageIdx.value}:${activeStageNumber.value}:${activeStageName.value}`,
);
const propellantFraction = computed(() =>
  mp.value && mp.value.wet.mass_kg > 0
    ? propellantMass.value / mp.value.wet.mass_kg
    : 0,
);

const cgShift = computed(() =>
  mp.value ? mp.value.wet.cg_x_m - mp.value.dry.cg_x_m : 0,
);

/**
 * Per-stage authoring flags — used by `StageTabPicker` to show which
 * stages have their mass authored AND by Page 1.9 + WizardNav to
 * gate the green checkmark on "every stage authored".
 */
// J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — the "draft has catalog
// mass backing?" predicate now reads `physicsLineage.kind !== 'scratch'`.
// Pre-plan it was `cloneSource != null`, which missed the family-default
// arm (cloneSource is null on that arm post-plan; the family-default
// draft DID borrow mass shape from a rep so catalog backing IS
// available via `physicsLineage.representativeId`). Without this fix
// every family-default draft would render "stage mass not authored"
// even though the catalog provides a valid mass curve to display.
const hasLineagePhysicsBacking = computed(
  () => (vehicle.draft.physicsLineage?.kind ?? "scratch") !== "scratch",
);

const stageAuthoredFlags = computed(() =>
  vehicle.draft.stages.map((s) =>
    isStageMassComplete(s, hasLineagePhysicsBacking.value),
  ),
);

const stageSubLabels = computed(() =>
  vehicle.draft.stages.map((s) => {
    const wetKg = stageWetMassLabelKg(s, hasLineagePhysicsBacking.value);
    if (wetKg == null) return t("massBody.notAuthored");
    return t("massBody.wetSubLabel", { kg: wetKg.toFixed(1) });
  }),
);

const canContinue = computed(() => {
  if (multistage.value) {
    // Every stage must have a non-degenerate mass anchor.
    return stageAuthoredFlags.value.every(Boolean);
  }
  const m = mp.value;
  if (m == null) return false;
  return (
    m.wet.mass_kg > 0 &&
    m.dry.mass_kg > 0 &&
    (activeStageUnpowered.value
      ? propellantMass.value === 0
      : propellantMass.value > 0)
  );
});
</script>

<template>
  <div v-if="mp" class="space-y-12">
    <WizardPageHeader page="1.4" :title="t('stage1.page16.title')">
      {{ t("stage1.page16.subtitleLong") }}
    </WizardPageHeader>
    <div
      v-if="isSigned"
      class="flex items-start gap-2 rounded border border-warning/40 bg-warning/[0.07] px-3 py-2 text-2xs leading-relaxed text-warning"
      data-testid="mass-readonly-notice"
    >
      <Lock :size="13" :stroke-width="1.8" class="mt-0.5 shrink-0" />
      <div class="min-w-0">
        <div class="font-medium">
          {{ t(`massBody.${readOnlyCopyPrefix}Title`) }}
        </div>
        <p class="mt-0.5 text-warning/85">
          {{ t(`massBody.${readOnlyCopyPrefix}Body`) }}
        </p>
      </div>
    </div>
    <!--
      J-R7.34.MASS (2026-05-25) — a11y pattern reference for live
      validation banners (mirrors Page 1.2 wall-verdict).

        * `role="alert"` + `aria-live="polite"` makes screen readers
          announce the CG warning after the operator stops typing.
        * `aria-atomic="true"` ensures the entire message is replayed
          (not just the changed token).
        * `data-testid` lets `page16_a11y.spec.ts` lock the wiring.
    -->
    <div
      v-if="cgWarning"
      role="alert"
      aria-live="polite"
      aria-atomic="true"
      data-testid="cg-warning"
      class="rounded-md border border-warning/30 bg-warning/[0.06] p-3 text-2xs text-warning"
    >
      {{ cgWarning }} {{ t("massBody.cgExceedsSuffix") }}
    </div>

    <!-- ── J-R7.11.4 Phase E — Per-stage tabs (multi-stage only) ─── -->
    <StageTabPicker
      v-model="activeStageIdx"
      :stages="vehicle.draft.stages"
      :authored-flags="stageAuthoredFlags"
      :sub-labels="stageSubLabels"
    />

    <!-- ── Two-anchor grid ───────────────────────────────────── -->
    <section
      class="grid grid-cols-1 gap-6 sm:grid-cols-2"
      :class="
        isSigned
          ? 'rounded-lg bg-warning/[0.015] outline outline-1 outline-offset-4 outline-warning/35'
          : ''
      "
      data-testid="mass-readonly-surface"
    >
      <!-- WET anchor -->
      <div
        class="group/anchor space-y-5 rounded-lg border border-accent/45 bg-gradient-to-b from-accent/[0.14] via-graphite-elevated/45 to-graphite-surface/20 p-5 shadow-[inset_0_1px_0_rgba(255,255,255,0.10),0_2px_16px_rgba(0,0,0,0.45),0_0_28px_rgba(79,184,214,0.16)] transition-all duration-200 focus-within:border-accent focus-within:ring-2 focus-within:ring-accent/50 focus-within:shadow-[inset_0_1px_0_rgba(255,255,255,0.12),0_2px_18px_rgba(0,0,0,0.50),0_0_34px_rgba(79,184,214,0.26)] hover:border-accent/70 hover:shadow-[inset_0_1px_0_rgba(255,255,255,0.12),0_2px_18px_rgba(0,0,0,0.48),0_0_32px_rgba(79,184,214,0.22)]"
      >
        <div class="flex items-start justify-between gap-3">
          <div class="flex items-center gap-3">
            <span
              class="grid h-10 w-10 shrink-0 place-items-center rounded-md bg-graphite-deeper text-accent ring-1 ring-accent/40 shadow-[0_0_18px_rgba(79,184,214,0.18)]"
            >
              <Fuel :size="20" :stroke-width="1.75" aria-hidden="true" />
            </span>
            <div>
              <span class="block text-xs font-medium text-accent">{{
                t("massBody.wetAnchor")
              }}</span>
              <span class="mt-0.5 block text-xs text-text-secondary">{{
                t("massBody.fullyFuelled")
              }}</span>
            </div>
          </div>
        </div>
        <div class="space-y-1.5">
          <label class="text-xs font-medium text-text-secondary">{{
            t("massBody.mass")
          }}</label>

            <div class="flex items-baseline gap-2">
              <input
                type="number"
                step="0.01"
                min="0"
                readonly
                aria-readonly="true"
                :value="mp.wet.mass_kg"
                :disabled="isSigned"
                :aria-label="t('massBody.wetMassAria')"
                data-testid="wet-mass-input"
                class="w-full max-w-[8rem] cursor-not-allowed rounded-md border border-accent/15 bg-graphite-deeper/30 px-3 py-2 font-display text-xl font-light tabular-nums text-text-secondary shadow-[inset_0_1px_0_rgba(255,255,255,0.04)] focus:outline-none disabled:cursor-not-allowed disabled:border-warning/35 disabled:bg-warning/[0.025]"
              />
              <span class="font-mono text-sm text-text-secondary">kg</span>
            </div>

          <p
            class="text-2xs text-text-secondary/80"
            data-testid="wet-mass-derived-hint"
          >
            {{ t("massBody.derivedFromPropulsion") }}
          </p>
        </div>
        <div class="space-y-1.5">
          <label class="text-xs font-medium text-text-secondary">{{
            t("massBody.cgAxial")
          }}</label>

            <div class="flex items-baseline gap-2">
              <input
                type="number"
                step="0.001"
                min="0"
                :value="mp.wet.cg_x_m"
                :disabled="isSigned"
                :aria-label="t('massBody.wetCgAria')"
                data-testid="wet-cg-input"
                class="w-full max-w-[8rem] rounded-md border border-accent/25 bg-graphite-deeper/50 px-3 py-2 font-display text-xl font-light tabular-nums text-text-primary shadow-[inset_0_1px_0_rgba(255,255,255,0.04)] transition-all duration-200 focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/30 disabled:cursor-not-allowed disabled:border-warning/35 disabled:bg-warning/[0.025]"
                @change="
                  patchAnchor('wet', {
                    cg_x_m: Math.max(
                      0,
                      parseFloat(($event.target as HTMLInputElement).value) ||
                        0,
                    ),
                  })
                "
              />
              <span class="font-mono text-sm text-text-secondary">{{
                t("massBody.fromNose")
              }}</span>
            </div>

        </div>
        <div class="space-y-1.5">
          <label class="text-xs font-medium text-text-secondary">{{
            t("massBody.inertiaLabel")
          }}</label>
          <div class="flex gap-2">
            <input
              v-for="(_, i) in mp.wet.inertia_kgm2"
              :key="i"
              type="number"
              step="0.001"
              min="0"
              :value="mp.wet.inertia_kgm2[i]"
              :disabled="isSigned"
              :aria-label="`Wet inertia ${['Ixx (roll)', 'Iyy (pitch)', 'Izz (yaw)'][i]} in kilogram metres squared`"
              :data-testid="`wet-inertia-${['xx', 'yy', 'zz'][i]}-input`"
              class="w-full rounded-md border border-accent/20 bg-graphite-deeper/50 px-2 py-1.5 font-mono text-xs tabular-nums text-text-primary shadow-[inset_0_1px_0_rgba(255,255,255,0.04)] transition-all duration-200 focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/25 disabled:cursor-not-allowed disabled:border-warning/35 disabled:bg-warning/[0.025]"
              @change="
                patchAnchor('wet', {
                  inertia_kgm2: mp.wet.inertia_kgm2.map((v, j) =>
                    j === i
                      ? Math.max(
                          0,
                          parseFloat(
                            ($event.target as HTMLInputElement).value,
                          ) || 0,
                        )
                      : v,
                  ) as [number, number, number],
                })
              "
            />
          </div>
          <p class="text-xs text-text-secondary">
            {{ t("massBody.inertiaUnits") }}
          </p>
        </div>
      </div>

      <!-- DRY anchor -->
      <div
        class="group/anchor space-y-5 rounded-lg border border-success/35 bg-gradient-to-b from-success/[0.10] via-graphite-elevated/45 to-graphite-surface/20 p-5 shadow-[inset_0_1px_0_rgba(255,255,255,0.08),0_2px_16px_rgba(0,0,0,0.42),0_0_26px_rgba(39,166,68,0.10)] transition-all duration-200 focus-within:border-success/70 focus-within:ring-2 focus-within:ring-success/35 focus-within:shadow-[inset_0_1px_0_rgba(255,255,255,0.10),0_2px_18px_rgba(0,0,0,0.48),0_0_32px_rgba(39,166,68,0.20)] hover:border-success/55 hover:shadow-[inset_0_1px_0_rgba(255,255,255,0.10),0_2px_18px_rgba(0,0,0,0.46),0_0_30px_rgba(39,166,68,0.16)]"
      >
        <div class="flex items-start justify-between gap-3">
          <div class="flex items-center gap-3">
            <span
              class="grid h-10 w-10 shrink-0 place-items-center rounded-md bg-graphite-deeper text-success ring-1 ring-success/35 shadow-[0_0_16px_rgba(39,166,68,0.14)]"
            >
              <Weight :size="20" :stroke-width="1.75" aria-hidden="true" />
            </span>
            <div>
              <span class="block text-xs font-medium text-success">{{
                t("massBody.dryAnchor")
              }}</span>
              <span class="mt-0.5 block text-xs text-text-secondary">{{
                t("massBody.postBurn")
              }}</span>
            </div>
          </div>
        </div>
        <div class="space-y-1.5">
          <label class="text-xs font-medium text-text-secondary">{{
            t("massBody.mass")
          }}</label>

            <div class="flex items-baseline gap-2">
              <input
                type="number"
                step="0.01"
                min="0"
                readonly
                aria-readonly="true"
                :value="mp.dry.mass_kg"
                :disabled="isSigned"
                :aria-label="t('massBody.dryMassAria')"
                data-testid="dry-mass-input"
                class="w-full max-w-[8rem] cursor-not-allowed rounded-md border border-success/15 bg-graphite-deeper/30 px-3 py-2 font-display text-xl font-light tabular-nums text-text-secondary shadow-[inset_0_1px_0_rgba(255,255,255,0.04)] focus:outline-none disabled:cursor-not-allowed disabled:border-warning/35 disabled:bg-warning/[0.025]"
              />
              <span class="font-mono text-sm text-text-secondary">kg</span>
            </div>

          <p
            class="text-2xs text-text-secondary/80"
            data-testid="dry-mass-derived-hint"
          >
            {{ t("massBody.derivedFromPropulsion") }}
          </p>
        </div>
        <div class="space-y-1.5">
          <label class="text-xs font-medium text-text-secondary">{{
            t("massBody.cgAxial")
          }}</label>

            <div class="flex items-baseline gap-2">
              <input
                type="number"
                step="0.001"
                min="0"
                :value="mp.dry.cg_x_m"
                :disabled="isSigned"
                :aria-label="t('massBody.dryCgAria')"
                data-testid="dry-cg-input"
                class="w-full max-w-[8rem] rounded-md border border-success/20 bg-graphite-deeper/50 px-3 py-2 font-display text-xl font-light tabular-nums text-text-primary shadow-[inset_0_1px_0_rgba(255,255,255,0.04)] transition-all duration-200 focus:border-success/70 focus:outline-none focus:ring-2 focus:ring-success/25 disabled:cursor-not-allowed disabled:border-warning/35 disabled:bg-warning/[0.025]"
                @change="
                  patchAnchor('dry', {
                    cg_x_m: Math.max(
                      0,
                      parseFloat(($event.target as HTMLInputElement).value) ||
                        0,
                    ),
                  })
                "
              />
              <span class="font-mono text-sm text-text-secondary">{{
                t("massBody.fromNose")
              }}</span>
            </div>

        </div>
        <div class="space-y-1.5">
          <label class="text-xs font-medium text-text-secondary">{{
            t("massBody.inertiaLabel")
          }}</label>
          <div class="flex gap-2">
            <input
              v-for="(_, i) in mp.dry.inertia_kgm2"
              :key="i"
              type="number"
              step="0.001"
              min="0"
              :value="mp.dry.inertia_kgm2[i]"
              :disabled="isSigned"
              :aria-label="`Dry inertia ${['Ixx (roll)', 'Iyy (pitch)', 'Izz (yaw)'][i]} in kilogram metres squared`"
              :data-testid="`dry-inertia-${['xx', 'yy', 'zz'][i]}-input`"
              class="w-full rounded-md border border-success/20 bg-graphite-deeper/50 px-2 py-1.5 font-mono text-xs tabular-nums text-text-primary shadow-[inset_0_1px_0_rgba(255,255,255,0.04)] transition-all duration-200 focus:border-success/70 focus:outline-none focus:ring-2 focus:ring-success/25 disabled:cursor-not-allowed disabled:border-warning/35 disabled:bg-warning/[0.025]"
              @change="
                patchAnchor('dry', {
                  inertia_kgm2: mp.dry.inertia_kgm2.map((v, j) =>
                    j === i
                      ? Math.max(
                          0,
                          parseFloat(
                            ($event.target as HTMLInputElement).value,
                          ) || 0,
                        )
                      : v,
                  ) as [number, number, number],
                })
              "
            />
          </div>
          <p class="text-xs text-text-secondary">
            {{ t("massBody.inertiaUnits") }}
          </p>
        </div>
      </div>
    </section>

    <!--
      Read-only decision aid: one synchronized Wet→Dry projection for the
      active stage. The horizontal schematic complements (and never replaces)
      the untouched vertical 3D vehicle preview owned by the wizard layout.
      Intermediate values are explicitly disclosed as deterministic
      design-time interpolation, not Stage-4 runtime telemetry.
    -->
    <MassPropertiesEvolution
      :key="activeStageIdentity"
      :mass-properties="mp"
      :stage-identity="activeStageIdentity"
      :stage-name="activeStageName"
      :stage-number="activeStageNumber"
      :body-length-m="vehicle.draft.frame?.length_m"
      :burn-duration-s="realizedBurnDurationS"
      :unpowered="activeStageUnpowered"
    />

    <!-- ── Derived KPIs ──────────────────────────────────────── -->
    <section class="grid grid-cols-3 gap-x-6 gap-y-3 border-t border-line pt-6">
      <div>
        <div class="text-xs font-medium text-text-secondary">
          {{ t("massBody.propellantMass") }}
        </div>
        <div
          class="mt-1.5 font-display text-2xl font-light tabular-nums text-text-primary"
        >
          {{ propellantMass.toFixed(2) }}
          <span class="font-mono text-sm text-text-secondary">kg</span>
        </div>
      </div>
      <div>
        <div class="text-xs font-medium text-text-secondary">
          {{ t("massBody.propellantFraction") }}
        </div>
        <div
          class="mt-1.5 font-display text-2xl font-light tabular-nums text-text-primary"
        >
          {{ (propellantFraction * PERCENT_FACTOR).toFixed(1)
          }}<span class="font-mono text-sm text-text-secondary">%</span>
        </div>
      </div>
      <div>
        <div class="text-xs font-medium text-text-secondary">
          {{ t("massBody.cgShift") }}
        </div>
        <div
          class="mt-1.5 font-display text-2xl font-light tabular-nums"
          :class="
            activeStageUnpowered || cgShift > 0
              ? 'text-text-primary'
              : 'text-warning'
          "
        >
          {{ cgShift > 0 ? "+" : "" }}{{ (cgShift * METRES_TO_MM).toFixed(0) }}
          <span class="font-mono text-sm text-text-secondary">mm</span>
        </div>
      </div>
    </section>

    <p
      v-if="propellantMass <= 0 && !activeStageUnpowered"
      role="alert"
      aria-live="polite"
      aria-atomic="true"
      data-testid="propellant-warning"
      class="rounded-md border border-warning/30 bg-warning/[0.06] p-3 text-2xs text-warning"
    >
      {{ t("massBody.propellantWarning") }}
    </p>

    <p
      v-if="activeStageUnpowered && propellantMass === 0"
      role="status"
      aria-live="polite"
      data-testid="passive-stage-mass-note"
      class="rounded-md border border-success/30 bg-success/[0.06] p-3 text-2xs text-success"
    >
      {{ t("massBody.passiveStageMassNote") }}
    </p>

    <WizardFooter :pages="WIZARD_PAGES" :can-continue="canContinue" />
  </div>

  <!--
    J-R7.RULE94.BLANK Phase C (2026-06-07) — Empty state for a blank
    draft. Pre-fix a watchEffect silently wrote heuristic mass / CG /
    inertia (defaults derived from a 1m body). The button below calls
    `initializeMass()` which shares the same factory `defaultStageMass(0)`
    (Rule #23) but EXPLICIT operator intent. Rule #88 disclosure
    proximity — the rationale + action live in the same card.
  -->
  <div v-else class="space-y-8" data-testid="mass-empty-state">
    <WizardPageHeader page="1.4" :title="t('stage1.page16.title')">
      {{ t("stage1.page16.subtitle") }}
    </WizardPageHeader>
    <div
      class="rounded-lg border border-accent/35 bg-gradient-to-b from-accent/[0.10] via-graphite-elevated/45 to-graphite-surface/20 px-6 py-10 text-center shadow-[inset_0_1px_0_rgba(255,255,255,0.08),0_2px_16px_rgba(0,0,0,0.45),0_0_28px_rgba(79,184,214,0.14)]"
    >
      <p class="text-sm text-text-secondary">
        {{ t("massBody.emptyStateTitle") }}
      </p>
      <p class="mx-auto mt-2 max-w-md text-xs leading-relaxed text-text-muted">
        {{ t("massBody.emptyStateBody") }}
      </p>
      <button
        type="button"
        class="mt-6 inline-flex items-center justify-center gap-2 rounded-md border border-accent bg-gradient-to-b from-accent to-accent-dim px-6 py-2.5 text-sm font-medium text-graphite-deeper shadow-[inset_0_1px_0_rgba(255,255,255,0.28),0_4px_24px_rgba(79,184,214,0.24),0_0_30px_rgba(79,184,214,0.18)] transition-all duration-200 hover:shadow-[inset_0_1px_0_rgba(255,255,255,0.32),0_8px_34px_rgba(79,184,214,0.34),0_0_40px_rgba(79,184,214,0.26)] focus:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 disabled:cursor-not-allowed disabled:opacity-50"
        :disabled="isSigned"
        data-testid="mass-init-button"
        @click="initializeMass"
      >
        <Fuel :size="16" :stroke-width="2" aria-hidden="true" />
        {{ t("massBody.emptyStateCta") }}
      </button>
    </div>
    <WizardFooter :pages="WIZARD_PAGES" :can-continue="false" />
  </div>
</template>
