<script setup lang="ts">
/**
 * Stage 1.2 — Frame (DESIGN_VISION §3.1).
 *
 * Captures the airframe geometry: length, diameter, wall thickness.
 *
 * Fineness ratio (`length / diameter`) is still derived in `commit()` because
 * `ConstraintBadgeOverlay` consumes it via `VehicleWizardLayout`, but the
 * in-page display + classification chip were REMOVED 2026-05-21 to avoid
 * two-sources-of-truth with the live family-aware badge in the overlay
 * (Rule #3 — Backend = SoT, applied to derived UI values).
 *
 * The material picker was REMOVED 2026-05-12 — vaporware cleanup, no consumer
 * in the simulator actually read it (see comment in shared/schemas/enums/
 * vehicle.yaml).
 */
import { computed, inject, watchEffect, type Ref } from "vue";
import { Lock, Plane, Plus, Trash2 } from "lucide-vue-next";
import WizardPageHeader from "@/components/wizard/WizardPageHeader.vue";
import { t } from "@/i18n/useI18n";
import WizardFooter from "@/components/wizard/WizardFooter.vue";
import EstimateBadge from "@/components/composer/EstimateBadge.vue";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { useToastStore } from "@/stores/useToastStore";
import { WIZARD_PAGES, frameWingPatch, freshWingSet } from "@/types/vehicle";
import type { FrameSpec, MassPropertiesSpec, WingSetSpec } from "@/types/vehicle";
import {
  wingTotalAreaM2,
  wingAspectRatio,
  wingMacM,
  wingContribution,
} from "@/lib/wingLift";

const vehicle = useVehicleStore();
const toast = useToastStore();
const isSigned = inject<Ref<boolean>>(
  "wizardSigned",
  computed(() => false),
);
const readOnlyCopyPrefix = computed(() =>
  vehicle.signedAt !== null ? "signedReadOnly" : "readOnly",
);

/**
 * J-R7.RULE94.BLANK Phase C (2026-06-07) — Operator-explicit
 * initialisation, NOT silent default seeding.
 *
 * Pre-fix this page ran a `watchEffect` that silently wrote
 * `{ length_m: 1.0, diameter_m: 0.13, wallThicknessMm: 2.0 }` into
 * the draft the first time the page mounted on a blank wizard. The
 * operator's literal request ("لا اريد ان تظهر اي بيانات افتراضية
 * نهائيا") rules that out: a "Start blank" entry must stay blank
 * until the operator explicitly asks for inputs.
 *
 * New contract:
 *   * `vehicle.draft.frame === null` ⇒ template renders an empty
 *     state with an "Add frame dimensions" button (Rule #94 #1
 *     reasonable starting point — the operator sees what's missing
 *     and one explicit action to populate).
 *   * The button calls `initializeFrame()` which writes a
 *     ZERO-valued FrameSpec (no typical defaults). The `<input
 *     :value="frame.length_m || ''">` bindings render empty fields
 *     so the operator sees blank inputs + placeholders + canContinue
 *     blocked until they type real values.
 *   * The existing root `<div v-if="frame">` already short-circuits
 *     all the live content + the wing+ wall sections, so no
 *     additional null-guards are needed inside the body.
 *
 * Rule #94 conditions covered:
 *   #1 reasonable starting point — "Start" = blank, "Add" = explicit.
 *   #2 immediate feedback      — `canContinue` reflects validity live.
 *   #3 visible guidance        — empty-state button + placeholder hints.
 *   #4 managed cognitive load  — one explicit action vs surprise defaults.
 *   #5 mental model            — operator owns every value they see.
 */
function initializeFrame(): void {
  if (isSigned.value) return;
  if (vehicle.draft.frame !== null) return; // idempotent
  vehicle.update({
    frame: {
      length_m: 0,
      diameter_m: 0,
      finenessRatio: 0,
      wallThicknessMm: 0,
    },
  });
}

const frame = computed<FrameSpec>(() => vehicle.draft.frame as FrameSpec);

function commit(patch: Partial<FrameSpec>) {
  if (!vehicle.draft.frame || isSigned.value) return;
  const oldLength = vehicle.draft.frame.length_m;
  const next: FrameSpec = { ...vehicle.draft.frame, ...patch };
  next.finenessRatio =
    next.diameter_m > 0 ? next.length_m / next.diameter_m : 0;
  vehicle.update({ frame: next });
  if (patch.length_m != null && oldLength > 0 && next.length_m !== oldLength) {
    _scaleCgToNewLength(oldLength, next.length_m);
  }
}

function _reconcileTransverseInertia(
  anchor: MassPropertiesSpec["wet"],
  massKg: number,
  diameterM: number,
  lengthM: number,
): MassPropertiesSpec["wet"] | null {
  if (
    !Number.isFinite(massKg) ||
    !Number.isFinite(diameterM) ||
    !Number.isFinite(lengthM) ||
    massKg <= 0 ||
    diameterM <= 0 ||
    lengthM <= 0
  ) {
    return null;
  }
  const radiusM = diameterM / 2;
  const transverseInertiaKgM2 = (massKg * (3 * radiusM ** 2 + lengthM ** 2)) / 12;
  return {
    ...anchor,
    inertia_kgm2: [
      anchor.inertia_kgm2[0],
      transverseInertiaKgM2,
      transverseInertiaKgM2,
    ],
  };
}

function _scaleCgToNewLength(oldLen: number, newLen: number) {
  // Rule #31 Gap #4 closure — if the operator manually authored CG on
  // Page 1.6, do NOT overwrite it. Show a warning instead so the
  // operator knows to review CG after the length change. Heuristic-
  // derived CG (the default 55%/50% of body length) is fine to scale
  // automatically — the user never typed a number there.
  const scale = newLen / oldLen;
  const diameterM = vehicle.draft.frame?.diameter_m ?? 0;
  const cgAuthored = vehicle.draft.cgAuthored;
  let scaledCg = false;
  let reconciledInertia = false;

  const reconcileMassProperties = (mp: MassPropertiesSpec): MassPropertiesSpec => ({
    wet: _reconcileMassPropertiesAnchor(mp.wet, mp.wet.mass_kg),
    dry: _reconcileMassPropertiesAnchor(mp.dry, mp.dry.mass_kg),
  });

  function _reconcileMassPropertiesAnchor(
    anchor: MassPropertiesSpec["wet"],
    massKg: number,
  ): MassPropertiesSpec["wet"] {
    const next = {
      ...anchor,
      cg_x_m: cgAuthored ? anchor.cg_x_m : anchor.cg_x_m * scale,
    };
    if (!cgAuthored) {
      scaledCg = true;
    }
    const inertia = _reconcileTransverseInertia(
      next,
      massKg,
      diameterM,
      newLen,
    );
    if (inertia) {
      reconciledInertia = true;
      return inertia;
    }
    return next;
  }

  const mp = vehicle.draft.massProperties;
  if (mp) {
    vehicle.update({
      massProperties: reconcileMassProperties(mp),
    });
  }
  if (vehicle.draft.stages.length >= 2) {
    const updated = vehicle.draft.stages.map((s) => {
      if (!s.massProperties) return s;
      return {
        ...s,
        massProperties: {
          wet: {
            ...s.massProperties.wet,
            cg_x_m: cgAuthored ? s.massProperties.wet.cg_x_m : s.massProperties.wet.cg_x_m * scale,
          },
          dry: {
            ...s.massProperties.dry,
            cg_x_m: cgAuthored ? s.massProperties.dry.cg_x_m : s.massProperties.dry.cg_x_m * scale,
          },
        },
      };
    });
    vehicle.update({ stages: updated });
  }
  if (scaledCg || reconciledInertia) {
    if (cgAuthored) {
      toast.warning(
        "CG preserved",
        `Body length changed (×${scale.toFixed(2)}). ` +
          "CG was manually authored on Page 1.6 — auto-scale skipped. " +
          "Transverse inertia was reconciled for valid mass entries.",
      );
    } else {
      toast.info(
        t("frameBody.massReconciledTitle"),
        t("frameBody.massReconciledBody", { scale: scale.toFixed(2) }),
      );
    }
  }
}

function setLength(value: number) {
  if (Number.isNaN(value)) return;
  commit({ length_m: clamp(value, 0.1, 50) });
}
function setDiameter(value: number) {
  if (Number.isNaN(value)) return;
  commit({ diameter_m: clamp(value, 0.01, 5) });
}
function setWall(value: number) {
  if (Number.isNaN(value)) return;
  commit({ wallThicknessMm: clamp(value, 0.1, 50) });
}

function clamp(n: number, lo: number, hi: number) {
  if (Number.isNaN(n)) return lo;
  return Math.min(Math.max(n, lo), hi);
}

const isMultiStage = computed(() => vehicle.draft.stages.length >= 2);
const stages = computed(() => vehicle.draft.stages);
const usesConfigurationSnapshots = computed(
  () => vehicle.draft.stageMassSemantics === "configuration_snapshots",
);

function setStageLength(stageIndex: number, value: number) {
  if (isSigned.value || Number.isNaN(value)) return;
  const clamped = clamp(value, 0.05, 30);
  const updated = vehicle.draft.stages.map((s, i) =>
    i === stageIndex ? { ...s, length_m: clamped } : s,
  );
  vehicle.update({ stages: updated });

  const stage = updated[stageIndex];
  if (stage?.massProperties) {
    const diameterM = vehicle.draft.frame?.diameter_m ?? 0;
    const wetInertia = _reconcileTransverseInertia(
      stage.massProperties.wet,
      stage.massProperties.wet.mass_kg,
      diameterM,
      clamped,
    );
    const dryInertia = _reconcileTransverseInertia(
      stage.massProperties.dry,
      stage.massProperties.dry.mass_kg,
      diameterM,
      clamped,
    );
    if (wetInertia || dryInertia) {
      vehicle.update({
        stages: updated.map((s, i) => {
          if (i !== stageIndex || !s.massProperties) return s;
          return {
            ...s,
            massProperties: {
              wet: wetInertia ?? s.massProperties.wet,
              dry: dryInertia ?? s.massProperties.dry,
            },
          };
        }),
      });
    }
  }

  if (usesConfigurationSnapshots.value) {
    // Snapshot records are successive intact-vehicle configurations, not
    // axial components. Stage 0 is the launch configuration and therefore
    // owns the vehicle reference length; later snapshots must not be summed.
    if (stageIndex === 0) commit({ length_m: clamped });
  } else {
    const totalStages = updated.reduce((sum, s) => sum + (s.length_m ?? 0), 0);
    if (totalStages > 0) {
      commit({ length_m: totalStages });
    }
  }
}

function initStageLengths() {
  if (isSigned.value) return;
  if (!frame.value || vehicle.draft.stages.length < 2) return;
  const total = frame.value.length_m;
  if (usesConfigurationSnapshots.value) {
    // Only stage 0 has an authoritative value derivable from the frame.
    // Missing later snapshots remain missing so validation can fail loudly.
    // Return without writing when stage 0 is already valid; otherwise a
    // missing later snapshot would retrigger this watchEffect indefinitely.
    const launchSnapshot = vehicle.draft.stages[0];
    if (
      launchSnapshot?.length_m != null &&
      launchSnapshot.length_m > 0
    ) {
      return;
    }
    const updated = vehicle.draft.stages.map((s, index) =>
      index === 0 ? { ...s, length_m: total } : s,
    );
    vehicle.update({ stages: updated });
    return;
  }
  const needsInit = vehicle.draft.stages.some(
    (s) => s.length_m == null || s.length_m <= 0,
  );
  if (!needsInit) return;
  const n = vehicle.draft.stages.length;
  const perStage = Math.max(0.05, total / n);
  const updated = vehicle.draft.stages.map((s) => ({
    ...s,
    length_m: s.length_m != null && s.length_m > 0 ? s.length_m : perStage,
  }));
  vehicle.update({ stages: updated });
}

watchEffect(() => {
  if (isMultiStage.value && frame.value) {
    initStageLengths();
  }
});

const origSetLength = setLength;
function setLengthMultiAware(value: number) {
  if (isSigned.value) return;
  if (Number.isNaN(value)) return;
  const nextLength = clamp(value, 0.1, 50);
  const oldFrameLength = vehicle.draft.frame?.length_m ?? 0;
  // Input/blur events may replay the already-persisted value. Idempotence is
  // essential for catalog forks: a no-edit visit must not rewrite physics.
  if (nextLength === oldFrameLength) return;
  origSetLength(nextLength);
  if (!isMultiStage.value) return;
  if (usesConfigurationSnapshots.value) {
    if (oldFrameLength <= 0) return;
    const scale = nextLength / oldFrameLength;
    const updated = vehicle.draft.stages.map((s, index) => ({
      ...s,
      length_m:
        index === 0
          ? nextLength
          : s.length_m != null && s.length_m > 0
            ? Math.max(0.05, s.length_m * scale)
            : s.length_m,
    }));
    vehicle.update({ stages: updated });
    return;
  }
  const oldTotal = vehicle.draft.stages.reduce(
    (sum, s) => sum + (s.length_m ?? 0),
    0,
  );
  if (oldTotal <= 0) return;
  const scale = nextLength / oldTotal;
  const updated = vehicle.draft.stages.map((s) => ({
    ...s,
    length_m: Math.max(0.05, (s.length_m ?? 0) * scale),
  }));
  vehicle.update({ stages: updated });
}

// Geometry-only section property. This is deliberately NOT a buckling proxy,
// adequacy verdict, or flight clearance: no material, joints, openings,
// internal section-load distribution, or shell-buckling model exists here.
// The ratio only answers "how does I change versus a 2 mm wall at this OD?".
const wallVerdict = computed(() => {
  const f = frame.value;
  if (!f || f.diameter_m <= 0 || f.wallThicknessMm <= 0) {
    return { label: "—", tone: "text-text-muted", ratio: 0, inertia_m4: 0 };
  }
  const R_o = f.diameter_m * 0.5;
  const tw = f.wallThicknessMm * 1e-3;
  if (tw > R_o) {
    return {
      label: t("frameBody.wallInvalid"),
      tone: "text-warning",
      ratio: 0,
      inertia_m4: 0,
    };
  }
  const R_i = R_o - tw;
  // Hollow-cylinder second moment of area (m⁴).
  const I = (Math.PI / 4.0) * (R_o ** 4 - R_i ** 4);
  // Reference: 2 mm wall on the same diameter.
  const t_ref = 0.002;
  const R_i_ref = Math.max(R_o - t_ref, 0);
  const I_ref = (Math.PI / 4.0) * (R_o ** 4 - R_i_ref ** 4);
  const ratio = I_ref > 0 ? I / I_ref : 0;
  const suffix = `· ${ratio.toFixed(2)}${t("frameBody.wallRefSuffix")}`;
  return {
    label: `${t("frameBody.wallRelativeOnly")} ${suffix}`,
    tone: "text-text-muted",
    ratio,
    inertia_m4: I,
  };
});

// J-R7.RULE94.BLANK Phase C — Rule #94 condition #2 (immediate
// feedback). The wall-thickness check joins the length + diameter
// check because the empty-state `initializeFrame()` writes zero on
// ALL THREE scalars; without the third guard a blank wizard could
// satisfy `canContinue` with `length=1, diameter=0.1, wall=0`, which
// the Pydantic envelope (Rule #32) and the C++ structural model
// would later reject with no actionable surface.
const canContinue = computed(
  () =>
    !!frame.value &&
    frame.value.length_m > 0 &&
    frame.value.diameter_m > 0 &&
    frame.value.wallThicknessMm > 0,
);

function fieldShellClass(disabled: boolean): string {
  if (disabled) {
    return "border-warning/35 bg-warning/[0.025] shadow-none";
  }
  return "border-line bg-gradient-to-br from-graphite-surface/75 to-graphite-panel/85 shadow-[inset_0_1px_0_rgba(255,255,255,0.035),0_10px_24px_rgba(0,0,0,0.2)] focus-within:border-accent/80 focus-within:ring-2 focus-within:ring-accent/35 focus-within:shadow-[0_0_24px_rgba(77,208,225,0.12)]";
}

const primaryInputClass =
  "w-full border-0 bg-transparent px-0 py-0 font-display text-2xl font-light tabular-nums text-text-primary placeholder:text-text-muted/40 focus:outline-none focus:ring-0 disabled:cursor-not-allowed";

const frameInputClass =
  "w-full border-0 bg-transparent px-0 py-0 font-display text-xl font-light tabular-nums text-text-primary placeholder:text-text-muted/40 focus:outline-none focus:ring-0 disabled:cursor-not-allowed";

const compactInputClass =
  "w-full border-0 bg-transparent px-0 py-0.5 font-display text-lg font-light tabular-nums text-text-primary focus:outline-none focus:ring-0 disabled:cursor-not-allowed";

// ── Wing (fixed lifting surface) — WING_LIFTING_SURFACE_MODELING_PLAN.md ──
//
// The wing is the LIFT surface (it holds a cruise / anti-ship missile up);
// the tail fin is the CONTROL surface. Authoring it here makes the
// lifting-surface lift reach the simulator (Rule #16) and re-derives the
// static-margin stability class (Rule #18). The live preview below uses the
// TS mirror of the C++ wing-lift estimator (web/src/lib/wingLift.ts), which is
// parity-tested against the same frozen Helmbold/Polhamus baseline as the C++
// (MOCK_DEBT::wing-lift-wasm-rebuild). It is a Tier-A ESTIMATE, NOT CFD.
const wing = computed<WingSetSpec | null>(() => frame.value?.wingSet ?? null);
// Visibility is a pure authoring-state toggle: if a wing object exists, show
// the editor even when its numeric fields are temporarily degenerate. The
// physics/run path still gates on count/span/root > 0; hiding the editor on
// invalid values traps the operator with an "added" wing they cannot repair.
const hasWing = computed(() => wing.value !== null);

// Cruise Mach used for the live lift readout (subsonic cruise band).
const PREVIEW_MACH = 0.85;

const wingArea = computed(() => wingTotalAreaM2(wing.value));
const wingAr = computed(() => wingAspectRatio(wing.value));
const wingMac = computed(() => wingMacM(wing.value));
const wingCnAlpha = computed(() => {
  const w = wing.value;
  if (!w || !frame.value || frame.value.diameter_m <= 0) return 0;
  return wingContribution(w, PREVIEW_MACH, frame.value.diameter_m)
    .CN_alpha_per_rad;
});

function addWing() {
  if (!frame.value || isSigned.value) return;
  commit(frameWingPatch(freshWingSet(frame.value)));
}

function removeWing() {
  if (!frame.value || isSigned.value) return;
  commit(frameWingPatch(null));
}

type NumericWingField = Exclude<keyof WingSetSpec, "aero_active">;

function setWingField(field: NumericWingField, value: number) {
  if (!frame.value || isSigned.value || Number.isNaN(value)) return;
  const base = wing.value ?? freshWingSet(frame.value);
  // Clamp to the same envelope the run-path Pydantic (WingSetSpec) enforces
  // (docs/system/PHYSICAL_ENVELOPE.yaml::vehicle-wing-*) so the operator never
  // authors a value the /api/runs wire would 422-reject (Rule #32 + Rule #13).
  const limits: Record<NumericWingField, [number, number]> = {
    count: [1, 8],
    root_chord_m: [0.001, 20],
    tip_chord_m: [0, 20],
    span_m: [0.001, 30],
    sweep_deg: [0, 80],
    position_from_nose_m: [0, 60],
    incidence_deg: [-15, 15],
  };
  const [lo, hi] = limits[field];
  const v = field === "count" ? Math.round(value) : value;
  commit(frameWingPatch({ ...base, [field]: clamp(v, lo, hi) }));
}

// J-WING-AERO-TOGGLE — flip the wing between AERO-ACTIVE (the lifting-surface
// model adds its CN/CA/CM, for a wingless base deck) and SHAPE-ONLY (aero
// already baked into the base CSV; the model must not re-inject it, else it
// double-counts). Shape-only keeps the wing in the 3-D geometry + design-time
// stack; only the runtime aero increment is skipped.
function setWingAeroActive(active: boolean) {
  if (!frame.value || isSigned.value) return;
  const base = wing.value ?? freshWingSet(frame.value);
  commit(frameWingPatch({ ...base, aero_active: active }));
}

// A wing defaults to aero-active when the flag is absent (bit-exact legacy).
const wingAeroActive = computed<boolean>(() => wing.value?.aero_active !== false);
</script>

<template>
  <div v-if="frame" class="space-y-12">
    <WizardPageHeader page="1.2" :title="t('stage1.page12.title')">
      {{ t("stage1.page12.subtitleLong") }}
    </WizardPageHeader>

    <div
      v-if="isSigned"
      class="flex items-start gap-2 rounded border border-warning/40 bg-warning/[0.07] px-3 py-2 text-2xs leading-relaxed text-warning"
      data-testid="frame-readonly-notice"
    >
      <Lock :size="13" :stroke-width="1.8" class="mt-0.5 shrink-0" />
      <div class="min-w-0">
        <div class="font-medium">
          {{ t(`frameBody.${readOnlyCopyPrefix}Title`) }}
        </div>
        <p class="mt-0.5 text-warning/85">
          {{ t(`frameBody.${readOnlyCopyPrefix}Body`) }}
        </p>
      </div>
    </div>

    <div
      class="space-y-12"
      :class="isSigned ? 'rounded-lg bg-warning/[0.015] outline outline-1 outline-offset-4 outline-warning/35' : ''"
      data-testid="frame-readonly-surface"
    >
    <!-- ── Length / Diameter ──────────────────────────────────── -->
    <section class="grid grid-cols-2 gap-6">
      <div class="space-y-2">
        <label class="text-2xs text-text-muted" for="frame-length">
          {{ t("frameBody.length") }}
        </label>

          <div
            data-testid="frame-length-shell"
            class="flex min-h-16 max-w-[14rem] items-baseline gap-2 rounded-lg border px-4 py-3 transition-all"
            :class="fieldShellClass(isSigned)"
          >
            <!--
              J-R7.RULE94.BLANK Phase C — `:value="frame.length_m || ''"`
              renders an empty `<input>` when the operator just clicked
              "Add frame dimensions" (zero-valued FrameSpec). Pre-fix
              the typical default 1.0m was painted in the field so the
              operator saw a number they never typed. The empty state
              forces explicit authorship while keeping `placeholder` as
              a hint for typical values.
            -->
            <input
              id="frame-length"
              type="number"
              step="0.001"
              min="0.1"
              max="50"
              :value="frame.length_m || ''"
              :disabled="isSigned"
              placeholder="e.g. 1.0"
              :class="primaryInputClass"
              @change="
                setLengthMultiAware(
                  parseFloat(($event.target as HTMLInputElement).value),
                )
              "
            />
            <span class="font-mono text-sm text-text-muted">m</span>
          </div>

      </div>

      <div class="space-y-2">
        <label class="text-2xs text-text-muted" for="frame-diameter">
          {{ t("frameBody.diameter") }}
        </label>

          <div
            data-testid="frame-diameter-shell"
            class="flex min-h-16 max-w-[14rem] items-baseline gap-2 rounded-lg border px-4 py-3 transition-all"
            :class="fieldShellClass(isSigned)"
          >
            <input
              id="frame-diameter"
              type="number"
              step="0.001"
              min="0.01"
              max="5"
              :value="frame.diameter_m || ''"
              :disabled="isSigned"
              placeholder="e.g. 0.13"
              :class="primaryInputClass"
              @change="
                setDiameter(
                  parseFloat(($event.target as HTMLInputElement).value),
                )
              "
            />
            <span class="font-mono text-sm text-text-muted">m</span>
          </div>

        <p v-if="frame.diameter_m > 0" class="text-2xs text-text-muted">
          {{ (frame.diameter_m * 1000).toFixed(0) }} mm
        </p>
      </div>
    </section>

    <!-- ── Per-stage lengths (multi-stage only) ─────────────── -->
    <section v-if="isMultiStage" class="space-y-4">
      <h3 class="text-2xs font-medium uppercase tracking-wider text-text-muted">
        {{ t("frameBody.stageLengths") }}
      </h3>
      <div
        class="grid gap-4"
        :style="{
          gridTemplateColumns: `repeat(${Math.min(stages.length, 4)}, 1fr)`,
        }"
      >
        <div v-for="(stage, idx) in stages" :key="idx" class="space-y-1">
          <label class="text-2xs text-text-muted" :for="`stage-len-${idx}`">
            {{ stage.name || t("frameBody.stageFallback", { n: idx + 1 }) }}
          </label>

            <div
              class="flex min-h-12 items-baseline gap-1.5 rounded-lg border px-3 py-2 transition-all"
              :class="fieldShellClass(isSigned)"
            >
              <input
                :id="`stage-len-${idx}`"
                type="number"
                step="0.01"
                min="0.05"
                max="30"
                :value="stage.length_m ?? ''"
                :disabled="isSigned"
                :class="compactInputClass"
                :placeholder="
                  frame.length_m > 0
                    ? (frame.length_m / stages.length).toFixed(2)
                    : '—'
                "
                @change="
                  setStageLength(
                    idx,
                    parseFloat(($event.target as HTMLInputElement).value),
                  )
                "
              />
              <span class="font-mono text-xs text-text-muted">m</span>
            </div>

        </div>
      </div>
    </section>

    <!-- ── Wall thickness ─────────────────────────────────────── -->
    <!--
      J-R31-Page12-a11y (2026-05-24) — a11y pattern reference for
      "input ↔ live-feedback output" associations in JIHAD wizards.

      Rule #15 root-cause closure for Gap #3 ("a11y minor (DAL D)"):

        * `aria-describedby` on the input names the IDs of the two
          downstream readouts (relative geometry + inertia). Screen readers
          announce them after the input label so the operator hears the
          authored thickness, relative section value, and inertia together.
        * `role="status"` + `aria-live="polite"` on the readout makes
          the relative section value announce when it changes
          (after the user stops typing — polite, not assertive).
        * `aria-atomic="true"` ensures screen readers replay the whole
          line, not just the changed ratio token.
        * `aria-invalid="true"` is reserved for impossible annular geometry
          (wall thickness greater than the authored outer radius); it is not
          a material-strength or flight-safety verdict.

      Future wizard pages that ship a live-feedback output below an
      input MUST mirror this pattern. Regression guard:
      `page12_a11y.spec.ts`.
    -->
    <section class="space-y-3">
      <label class="text-2xs text-text-muted" for="frame-wall">
        {{ t("frameBody.wallThickness") }}
      </label>

        <div
          data-testid="frame-wall-shell"
          class="flex min-h-14 max-w-[12rem] items-baseline gap-2 rounded-lg border px-4 py-3 transition-all"
          :class="fieldShellClass(isSigned)"
        >
          <input
            id="frame-wall"
            type="number"
            step="0.1"
            min="0.1"
            placeholder="e.g. 2.0"
            max="50"
            :value="frame.wallThicknessMm || ''"
            :disabled="isSigned"
            aria-describedby="wall-verdict-status wall-inertia-readout"
            :aria-invalid="frame.wallThicknessMm * 1e-3 > frame.diameter_m * 0.5"
            :class="frameInputClass"
            @change="
              setWall(parseFloat(($event.target as HTMLInputElement).value))
            "
          />
          <span class="font-mono text-sm text-text-muted">mm</span>
        </div>

      <!--
        J-R7.7.5.24 — Live bending-stiffness badge (Rule #16 closes the F12
        runtime-reach gap). Same hollow-tube inertia formula the simulator
        uses server-side; gives the operator immediate visual feedback as
        the slider moves. Reference baseline = 2 mm wall on the same OD.
      -->
      <div
        id="wall-verdict-status"
        role="status"
        aria-live="polite"
        aria-atomic="true"
        :class="['text-2xs', wallVerdict.tone]"
        data-testid="wall-verdict"
      >
        {{ t("frameBody.sectionInertia") }} {{ wallVerdict.label }}
      </div>
      <div
        v-if="wallVerdict.inertia_m4 > 0"
        id="wall-inertia-readout"
        class="text-2xs text-text-muted"
      >
        I = {{ (wallVerdict.inertia_m4 * 1e8).toFixed(2) }} ×10⁻⁸ m⁴
      </div>
      <p
        class="max-w-xl text-2xs leading-relaxed text-warning"
        data-testid="wall-structural-advisory"
      >
        {{ t("frameBody.structuralAdvisory") }}
      </p>
    </section>

    <!-- ── Wings (fixed lifting surface) ──────────────────────── -->
    <!--
      WING_LIFTING_SURFACE_MODELING_PLAN.md — the wing is the LIFT surface
      (a cruise / anti-ship missile uses it to hold itself up); the tail fin
      is the CONTROL surface. Optional: a wingless airframe stays bit-exact.
      The live area / AR / MAC / CL_α readouts come from the TS mirror of the
      C++ lifting-surface estimator and are Tier-A ESTIMATES (DATCOM / Polhamus,
      not CFD) — hence the EstimateBadge (Rule #34).
    -->
    <section
      class="space-y-4 border-y border-line/80 py-4"
      data-testid="wing-panel"
    >
      <div class="flex flex-wrap items-start justify-between gap-3">
        <div class="flex min-w-0 items-start gap-3">
          <span
            class="grid h-9 w-9 shrink-0 place-items-center rounded-md border border-accent/35 bg-accent/[0.08] text-accent shadow-[0_0_18px_rgba(77,208,225,0.08)]"
            aria-hidden="true"
          >
            <Plane :size="17" :stroke-width="1.8" />
          </span>
          <div class="min-w-0">
            <div class="flex flex-wrap items-center gap-2">
              <h3
                class="font-display text-sm font-medium leading-tight text-text-primary"
              >
                {{ t("frameBody.wingHeading") }}
              </h3>
              <span
                class="rounded border border-line bg-graphite-surface/45 px-2 py-0.5 font-mono text-3xs uppercase tracking-wider text-text-muted"
                data-testid="wing-state-badge"
              >
                {{
                  hasWing
                    ? t("frameBody.wingStateAdded")
                    : t("frameBody.wingStateNone")
                }}
              </span>
              <EstimateBadge
                :label="t('frameBody.datcomEstimate')"
                :budget-pct="20"
                :truth-source="t('frameBody.truthSource')"
              />
            </div>
            <p class="mt-1 max-w-xl text-2xs leading-relaxed text-text-muted">
              {{
                hasWing
                  ? t("frameBody.wingActiveBody")
                  : t("frameBody.wingEmptyBody")
              }}
            </p>
          </div>
        </div>

        <button
          v-if="hasWing"
          type="button"
          :disabled="isSigned"
          data-testid="wing-remove"
          class="inline-flex min-h-9 shrink-0 items-center gap-2 rounded-md border border-line bg-graphite-surface/45 px-3 text-2xs font-medium text-text-muted shadow-[0_8px_18px_rgba(0,0,0,0.14)] transition-all hover:border-red-400/60 hover:text-red-400 hover:shadow-[0_0_16px_rgba(248,113,113,0.1)] disabled:cursor-not-allowed disabled:opacity-50 disabled:grayscale disabled:shadow-none"
          @click="removeWing"
        >
          <Trash2 :size="13" :stroke-width="1.8" aria-hidden="true" />
          <span>{{ t("frameBody.removeWing") }}</span>
        </button>
      </div>

      <div
        v-if="!hasWing"
        class="flex flex-col gap-3 rounded-md border border-accent/35 bg-accent/[0.055] p-4 sm:flex-row sm:items-center sm:justify-between"
        data-testid="wing-empty"
      >
        <div class="min-w-0">
          <div class="font-display text-sm font-medium text-text-primary">
            {{ t("frameBody.wingEmptyTitle") }}
          </div>
          <div class="mt-1 text-2xs leading-relaxed text-text-muted">
            {{ t("frameBody.wingEmptySummary") }}
          </div>
        </div>
        <button
          type="button"
          :disabled="isSigned"
          data-testid="wing-add"
          class="inline-flex min-h-10 shrink-0 items-center justify-center gap-2 rounded-md border border-accent/65 bg-accent px-4 text-2xs font-semibold text-graphite-deeper shadow-[0_0_22px_rgba(77,208,225,0.16)] transition-all hover:bg-accent/90 focus:outline-none focus-visible:ring-2 focus-visible:ring-accent/50 disabled:cursor-not-allowed disabled:border-line disabled:bg-graphite-surface disabled:text-text-muted disabled:opacity-60 disabled:shadow-none"
          @click="addWing"
        >
          <Plus :size="14" :stroke-width="2" aria-hidden="true" />
          <span>{{ t("frameBody.addWing") }}</span>
        </button>
      </div>

      <template v-else>
        <div class="grid grid-cols-2 gap-x-6 gap-y-4 md:grid-cols-3">
          <div class="space-y-1">
            <label class="text-2xs text-text-muted" for="wing-count">{{
              t("frameBody.panels")
            }}</label>

              <div
                class="flex min-h-12 items-center rounded-lg border px-3 py-2 transition-all"
                :class="fieldShellClass(isSigned)"
              >
                <input
                  id="wing-count"
                  type="number"
                  step="1"
                  min="1"
                  max="8"
                  :value="wing!.count"
                  :disabled="isSigned"
                  :class="compactInputClass"
                  @change="
                    setWingField(
                      'count',
                      parseFloat(($event.target as HTMLInputElement).value),
                    )
                  "
                />
              </div>

          </div>
          <div class="space-y-1">
            <label class="text-2xs text-text-muted" for="wing-span">{{
              t("frameBody.spanLabel")
            }}</label>

              <div
                data-testid="wing-span-shell"
                class="flex min-h-12 items-baseline gap-1.5 rounded-lg border px-3 py-2 transition-all"
                :class="fieldShellClass(isSigned)"
              >
                <input
                  id="wing-span"
                  type="number"
                  step="0.01"
                  min="0.001"
                  max="30"
                  :value="wing!.span_m"
                  :disabled="isSigned"
                  :class="compactInputClass"
                  @change="
                    setWingField(
                      'span_m',
                      parseFloat(($event.target as HTMLInputElement).value),
                    )
                  "
                />
                <span class="font-mono text-xs text-text-muted">m</span>
              </div>

          </div>
          <div class="space-y-1">
            <label class="text-2xs text-text-muted" for="wing-root">{{
              t("frameBody.rootChord")
            }}</label>

              <div
                class="flex min-h-12 items-baseline gap-1.5 rounded-lg border px-3 py-2 transition-all"
                :class="fieldShellClass(isSigned)"
              >
                <input
                  id="wing-root"
                  type="number"
                  step="0.01"
                  min="0.001"
                  max="20"
                  :value="wing!.root_chord_m"
                  :disabled="isSigned"
                  :class="compactInputClass"
                  @change="
                    setWingField(
                      'root_chord_m',
                      parseFloat(($event.target as HTMLInputElement).value),
                    )
                  "
                />
                <span class="font-mono text-xs text-text-muted">m</span>
              </div>

          </div>
          <div class="space-y-1">
            <label class="text-2xs text-text-muted" for="wing-tip">{{
              t("frameBody.tipChord")
            }}</label>

              <div
                class="flex min-h-12 items-baseline gap-1.5 rounded-lg border px-3 py-2 transition-all"
                :class="fieldShellClass(isSigned)"
              >
                <input
                  id="wing-tip"
                  type="number"
                  step="0.01"
                  min="0"
                  max="20"
                  :value="wing!.tip_chord_m"
                  :disabled="isSigned"
                  :class="compactInputClass"
                  @change="
                    setWingField(
                      'tip_chord_m',
                      parseFloat(($event.target as HTMLInputElement).value),
                    )
                  "
                />
                <span class="font-mono text-xs text-text-muted">m</span>
              </div>

          </div>
          <div class="space-y-1">
            <label class="text-2xs text-text-muted" for="wing-sweep">{{
              t("frameBody.sweep")
            }}</label>

              <div
                class="flex min-h-12 items-baseline gap-1.5 rounded-lg border px-3 py-2 transition-all"
                :class="fieldShellClass(isSigned)"
              >
                <input
                  id="wing-sweep"
                  type="number"
                  step="1"
                  min="0"
                  max="80"
                  :value="wing!.sweep_deg"
                  :disabled="isSigned"
                  :class="compactInputClass"
                  @change="
                    setWingField(
                      'sweep_deg',
                      parseFloat(($event.target as HTMLInputElement).value),
                    )
                  "
                />
                <span class="font-mono text-xs text-text-muted">°</span>
              </div>

          </div>
          <div class="space-y-1">
            <label class="text-2xs text-text-muted" for="wing-pos">{{
              t("frameBody.rootLeFromNose")
            }}</label>

              <div
                class="flex min-h-12 items-baseline gap-1.5 rounded-lg border px-3 py-2 transition-all"
                :class="fieldShellClass(isSigned)"
              >
                <input
                  id="wing-pos"
                  type="number"
                  step="0.01"
                  min="0"
                  max="60"
                  :value="wing!.position_from_nose_m"
                  :disabled="isSigned"
                  :class="compactInputClass"
                  @change="
                    setWingField(
                      'position_from_nose_m',
                      parseFloat(($event.target as HTMLInputElement).value),
                    )
                  "
                />
                <span class="font-mono text-xs text-text-muted">m</span>
              </div>

          </div>
        </div>

        <!-- J-WING-AERO-TOGGLE — aero-effect vs shape-only selector. A wing
             whose aero is already in the base deck (ANSYS/CFD CSV) must be
             SHAPE-ONLY so the model does not double-count it. -->
        <div
          class="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-line/80 bg-graphite-surface/40 px-4 py-3"
          data-testid="wing-aero-mode"
        >
          <div class="min-w-0">
            <div class="text-2xs font-medium text-text-secondary">
              {{ t("frameBody.wingAeroModeLabel") }}
            </div>
            <div class="mt-0.5 text-3xs leading-relaxed text-text-muted">
              {{
                wingAeroActive
                  ? t("frameBody.wingAeroActiveHint")
                  : t("frameBody.wingShapeOnlyHint")
              }}
            </div>
          </div>
          <div
            class="inline-flex shrink-0 overflow-hidden rounded-md border border-line"
            role="group"
            :aria-label="t('frameBody.wingAeroModeLabel')"
          >
            <button
              type="button"
              class="px-3 py-1.5 text-2xs font-semibold transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-accent disabled:cursor-not-allowed disabled:opacity-50"
              :class="
                wingAeroActive
                  ? 'bg-accent text-graphite-deeper'
                  : 'bg-graphite-deeper text-text-secondary hover:bg-line/40 hover:text-text-primary'
              "
              :disabled="isSigned"
              :aria-pressed="wingAeroActive"
              data-testid="wing-aero-active"
              @click="setWingAeroActive(true)"
            >
              {{ t("frameBody.wingAeroActive") }}
            </button>
            <button
              type="button"
              class="border-l border-line px-3 py-1.5 text-2xs font-semibold transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-accent disabled:cursor-not-allowed disabled:opacity-50"
              :class="
                !wingAeroActive
                  ? 'bg-accent text-graphite-deeper'
                  : 'bg-graphite-deeper text-text-secondary hover:bg-line/40 hover:text-text-primary'
              "
              :disabled="isSigned"
              :aria-pressed="!wingAeroActive"
              data-testid="wing-shape-only"
              @click="setWingAeroActive(false)"
            >
              {{ t("frameBody.wingShapeOnly") }}
            </button>
          </div>
        </div>

        <!-- Live derived geometry + lift preview (Rule #37 derive). -->
        <div
          class="flex flex-wrap gap-x-6 gap-y-1 rounded-lg border border-line/80 bg-gradient-to-br from-graphite-surface/55 to-graphite-panel/80 px-4 py-3 text-2xs text-text-muted shadow-[inset_0_1px_0_rgba(255,255,255,0.025),0_8px_18px_rgba(0,0,0,0.14)]"
          role="status"
          aria-live="polite"
          data-testid="wing-preview"
        >
          <span
            >{{ t("frameBody.area") }}
            <span class="text-text-secondary tabular-nums"
              >{{ wingArea.toFixed(3) }} m²</span
            ></span
          >
          <span
            >{{ t("frameBody.ar") }}
            <span class="text-text-secondary tabular-nums">{{
              wingAr.toFixed(2)
            }}</span></span
          >
          <span
            >{{ t("frameBody.mac") }}
            <span class="text-text-secondary tabular-nums"
              >{{ wingMac.toFixed(3) }} m</span
            ></span
          >
          <span
            >CN<sub>α</sub> @ M{{ PREVIEW_MACH }}:
            <span class="text-text-secondary tabular-nums"
              >{{ wingCnAlpha.toFixed(2) }} /rad</span
            ></span
          >
        </div>
      </template>
    </section>
    </div>

    <!-- ── Footer ─────────────────────────────────────────────── -->
    <WizardFooter :pages="WIZARD_PAGES" :can-continue="canContinue" />
  </div>

  <!--
    J-R7.RULE94.BLANK Phase C (2026-06-07) — Empty state for a blank
    draft.

    The pre-fix watchEffect silently bootstrapped { length=1.0m,
    diameter=0.13m, wall=2mm } whenever `frame === null`. Operators
    who chose "Start blank" never saw the empty state — they saw a
    pre-filled rocket and assumed the wizard had cloned something
    from the library. This `v-else` is the operator-explicit empty
    state: zero hidden writes, one clear button that calls
    `initializeFrame()` (zero-valued FrameSpec, NOT typical defaults).
    The body's inputs render as empty (`:value="frame.X || ''"`) so
    the operator types real numbers; `canContinue` stays false until
    all three required scalars are positive.

    Rule #88 Disclosure Proximity — the rationale text sits IN the
    same card as the action button, not above the fold.
  -->
  <div v-else class="space-y-8" data-testid="frame-empty-state">
    <WizardPageHeader page="1.2" :title="t('stage1.page12.title')">
      {{ t("stage1.page12.subtitleLong") }}
    </WizardPageHeader>
    <div
      class="rounded-lg border border-line bg-graphite-elevated/30 px-6 py-10 text-center"
    >
      <p class="text-sm text-text-secondary">
        {{ t("frameBody.emptyStateTitle") }}
      </p>
      <p class="mx-auto mt-2 max-w-md text-xs leading-relaxed text-text-muted">
        {{ t("frameBody.emptyStateBody") }}
      </p>
      <button
        type="button"
        class="mt-6 rounded-full bg-accent px-6 py-2.5 text-sm font-medium text-graphite-deeper shadow-[0_4px_24px_rgba(79,184,214,0.18)] transition-shadow duration-300 hover:shadow-[0_8px_36px_rgba(79,184,214,0.30)] disabled:cursor-not-allowed disabled:opacity-50"
        :disabled="isSigned"
        data-testid="frame-init-button"
        @click="initializeFrame"
      >
        {{ t("frameBody.emptyStateCta") }}
      </button>
    </div>
    <WizardFooter :pages="WIZARD_PAGES" :can-continue="false" />
  </div>
</template>
