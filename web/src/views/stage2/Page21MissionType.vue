<script setup lang="ts">
/**
 * Stage 2.1 — Mission type (DESIGN_VISION §4).
 */
import { computed, inject, onMounted, watchEffect, type Ref } from "vue";
import type { Component } from "vue";
import {
  Crosshair,
  PlaneTakeoff,
  Wind,
  Target,
  Database,
  Lock,
} from "lucide-vue-next";
import WizardFooter from "@/components/wizard/WizardFooter.vue";
import ModifiedBadge from "@/components/wizard/ModifiedBadge.vue";
import PageDiffPanel from "@/components/wizard/PageDiffPanel.vue";
import MissionRegimeGeometry from "@/components/mission/MissionRegimeGeometry.vue";
import { t } from "@/i18n/useI18n";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import { useMissionVehicleBindingStore } from "@/stores/useMissionVehicleBindingStore";
import { useRocketStore } from "@/stores/useRocketStore";
import {
  SIMULATION_SCENARIO_PAGES,
  allowedTargetTypesFor,
  reconcileTargetType,
  targetTypeChangePatch,
} from "@/types/simulationScenario";
import type { MissionType } from "@/types/simulationScenario";

const mission = useSimulationScenarioStore();
const rocket = useRocketStore();
const physics = useMissionVehicleBindingStore();

// J-R7.54 (GAP G) — a signed mission is frozen (GAP F store guard); reflect it
// in the UI so the radios are visibly + accessibly disabled, not silently
// no-op on click. Mirrors Page 1.1's `isSigned` gate (Rule #23).
// J-CAT-LIVE §3.5 — honour the central wizard lock (catalog-reference
// mode locks every page); fall back to the legacy signed-draft guard when
// no provider is present. Keeps the `isSigned` name the template binds to.
const injectedWizardLocked = inject<Ref<boolean> | null>("wizardLocked", null);
const isSigned = computed(
  () => injectedWizardLocked?.value ?? mission.signedAt !== null,
);
const isCatalogReferenceReadOnly = computed(
  () => isSigned.value && mission.signedAt === null,
);
const readOnlyCopyPrefix = computed(() =>
  mission.signedAt !== null ? "signedReadOnly" : "readOnly",
);

// J-AIR.6.1 — filter the glide/cruise regimes to the rocket's DERIVED mission
// envelope (Rule #18 physics coupling, mirroring Page 3.4 control filtering).
// A ground tactical rocket (e.g. Qabthah1) cannot glide/cruise, so those cards
// grey out with a tooltip; the air-launch gliders/cruisers keep theirs. The
// backend already warns on an incompatible mission (Rule #18 mission warnings) —
// this is the matching UX so the operator never picks a dead regime.
// J-FIX-FAMILY-AS-ID (2026-06-04) — Pre-fix the fallback was
// `'single_stage_tactical'` (a family alias the server understands ONLY
// as a /api/runs preset alias, NOT as a /api/rockets/<id>/properties id).
// On a blank draft the watchEffect below would issue
// `GET /api/rockets/single_stage_tactical/properties` and earn a silent
// 404 on every wizard mount (Rule #36 fabricated input). The fallback
// is now `null` — the watchEffect skips the fetch until a real rocket
// id resolves (catalog load / operator selection / clone).
// J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — feed `resolveMissionRocketId`
// through the lineage-aware resolver instead of raw `cloneSource`, so
// family-default drafts (cloneSource was silently set pre-plan; null
// post-plan) still resolve to the rep's properties via the
// `physicsLineage.representativeId` channel. Without this fix every
// family-default draft would 404 on `/properties` and surface
// "envelope permissive" on Stage 2 — a §54 hole at a different layer.
// J-GAP18 — envelope filter keys off the Rule #75 bound vehicle's
// catalog ancestor (not raw live cloneSource alone).
const presetId = computed<string | null>(
  () => physics.binding.rocketModelId,
);
watchEffect(() => {
  const id = presetId.value;
  if (!id) return; // no rocket resolved yet (blank draft + catalog loading)
  // Graceful: a failed properties fetch leaves the filter permissive (envelope
  // stays null ⇒ all regimes allowed), never an unhandled rejection (Rule #13).
  rocket.propertiesFor(id).catch(() => {});
});

onMounted(() => {
  // Direct visits to /stage/mission/mission-type may happen before any other
  // page has loaded the rocket catalog. `defaultRocketId` is intentionally a
  // pure getter, so bootstrap the catalog here; once it lands, `presetId`
  // recomputes and the watchEffect above fetches the envelope.
  void rocket.ensureLoaded().catch(() => {});
});

const envelope = computed(() =>
  presetId.value
    ? (rocket.propertiesById[presetId.value]?.mission_envelope ?? null)
    : null,
);

// glide/cruise are physics-restricted to a capable airframe; ballistic /
// intercept / data-collection are universal. Permissive when the envelope is
// unknown (legacy rocket / not yet derived) — never a false restriction
// (Rule #38). A previously saved/currently selected incompatible value stays
// visible but disabled, and the footer blocks continuation until the operator
// reconciles it with one of the regimes allowed by the prior vehicle choice.
function regimeAllowed(mt: MissionType): boolean {
  const env = envelope.value;
  if (!env) return true;
  const regimes = env.allowed_regimes ?? [];
  const air = env.air_launch_regime;
  if (mt === "glide") return regimes.includes("glide") || air === "glide";
  if (mt === "cruise") {
    return regimes.includes("cruise") || air === "cruise" || air === "loiter";
  }
  return true;
}

function isSelectable(mt: MissionType): boolean {
  return regimeAllowed(mt) && !isSigned.value;
}

function disabledReason(mt: MissionType): string {
  if (isSigned.value && regimeAllowed(mt)) {
    return isCatalogReferenceReadOnly.value
      ? t("missionTypeBody.readOnlyTooltip")
      : t("missionTypeBody.signedReadOnlyTooltip");
  }
  if (regimeAllowed(mt)) return "";
  const id = presetId.value;
  const name = id
    ? (rocket.propertiesById[id]?.display_name ?? id)
    : t("missionTypeBody.thisRocket");
  return t("missionTypeBody.noEnvelope", {
    name,
    regime: mt,
    reach:
      envelope.value?.air_launch_regime ??
      envelope.value?.allowed_regimes?.join("/") ??
      t("missionTypeBody.ground"),
  });
}

// J-R7.51 (GAP D) — picking a regime constrains the target. A regime with a
// single valid target (data-collection→none, intercept→moving) auto-resolves
// it so the Target-type page unlocks downstream; an incompatible prior choice
// is dropped. Multi-target regimes keep a compatible existing pick.
function pickMissionType(value: MissionType) {
  if (isSigned.value) return;
  if (!regimeAllowed(value)) return; // J-AIR.6.1 — dead regime, no-op (greyed)
  // Reconcile the target type to the new regime AND clear a now-mismatched
  // target (e.g. a stationary target left over when switching to
  // data-collection→none), else the persist-wire PATCH 422s on the server's
  // _target_matches_target_type validator (Rule #31 L3b / Rule #15 shared root
  // cause with Page 2.4).
  const nextTargetType = reconcileTargetType(value, mission.draft.targetType);
  mission.update({
    missionType: value,
    ...targetTypeChangePatch(nextTargetType, mission.draft.target),
  });
}

type VisualKind = "arc" | "glide" | "cruise" | "intercept" | "collection";

interface MissionTypeOption {
  value: MissionType;
  title: string;
  summary: string;
  Icon: Component;
  visual: VisualKind;
  phases: string[];
  targetContract: string;
  guidanceContract: string;
  profileContract: string;
  constraintContract: string;
  metricLabel: string;
  metricValue: string;
}

const types = computed<MissionTypeOption[]>(() => [
  {
    value: "ballistic",
    title: t("missionTypeBody.ballisticTitle"),
    summary: t("missionTypeBody.ballisticSummary"),
    Icon: Crosshair,
    visual: "arc",
    phases: [
      t("missionTypeBody.ballisticPhaseBoost"),
      t("missionTypeBody.ballisticPhaseCoast"),
      t("missionTypeBody.ballisticPhaseTerminal"),
    ],
    targetContract: t("missionTypeBody.ballisticTarget"),
    guidanceContract: t("missionTypeBody.ballisticGuidance"),
    profileContract: t("missionTypeBody.ballisticProfile"),
    constraintContract: t("missionTypeBody.ballisticConstraint"),
    metricLabel: t("missionTypeBody.metricApogee"),
    metricValue: t("missionTypeBody.metricHighArc"),
  },
  {
    value: "glide",
    title: t("missionTypeBody.glideTitle"),
    summary: t("missionTypeBody.glideSummary"),
    Icon: PlaneTakeoff,
    visual: "glide",
    phases: [
      t("missionTypeBody.glidePhaseBoost"),
      t("missionTypeBody.glidePhaseSkip"),
      t("missionTypeBody.glidePhaseApproach"),
    ],
    targetContract: t("missionTypeBody.glideTarget"),
    guidanceContract: t("missionTypeBody.glideGuidance"),
    profileContract: t("missionTypeBody.glideProfile"),
    constraintContract: t("missionTypeBody.glideConstraint"),
    metricLabel: t("missionTypeBody.metricLD"),
    metricValue: t("missionTypeBody.metricLiftCorridor"),
  },
  {
    value: "cruise",
    title: t("missionTypeBody.cruiseTitle"),
    summary: t("missionTypeBody.cruiseSummary"),
    Icon: Wind,
    visual: "cruise",
    phases: [
      t("missionTypeBody.cruisePhaseIngress"),
      t("missionTypeBody.cruisePhaseHold"),
      t("missionTypeBody.cruisePhaseTerminal"),
    ],
    targetContract: t("missionTypeBody.cruiseTarget"),
    guidanceContract: t("missionTypeBody.cruiseGuidance"),
    profileContract: t("missionTypeBody.cruiseProfile"),
    constraintContract: t("missionTypeBody.cruiseConstraint"),
    metricLabel: t("missionTypeBody.metricAltitude"),
    metricValue: t("missionTypeBody.metricLevelHold"),
  },
  {
    value: "intercept",
    title: t("missionTypeBody.interceptTitle"),
    summary: t("missionTypeBody.interceptSummary"),
    Icon: Target,
    visual: "intercept",
    phases: [
      t("missionTypeBody.interceptPhaseDetect"),
      t("missionTypeBody.interceptPhaseLead"),
      t("missionTypeBody.interceptPhaseEndgame"),
    ],
    targetContract: t("missionTypeBody.interceptTarget"),
    guidanceContract: t("missionTypeBody.interceptGuidance"),
    profileContract: t("missionTypeBody.interceptProfile"),
    constraintContract: t("missionTypeBody.interceptConstraint"),
    metricLabel: t("missionTypeBody.metricClosing"),
    metricValue: t("missionTypeBody.metricLeadGeometry"),
  },
  {
    value: "data-collection",
    title: t("missionTypeBody.dataTitle"),
    summary: t("missionTypeBody.dataSummary"),
    Icon: Database,
    visual: "collection",
    phases: [
      t("missionTypeBody.dataPhaseAscent"),
      t("missionTypeBody.dataPhaseSample"),
      t("missionTypeBody.dataPhaseRecover"),
    ],
    targetContract: t("missionTypeBody.dataTarget"),
    guidanceContract: t("missionTypeBody.dataGuidance"),
    profileContract: t("missionTypeBody.dataProfile"),
    constraintContract: t("missionTypeBody.dataConstraint"),
    metricLabel: t("missionTypeBody.metricCoverage"),
    metricValue: t("missionTypeBody.metricSensorSwath"),
  },
]);

const selectedType = computed<MissionTypeOption>(
  () =>
    types.value.find((mt) => mt.value === mission.draft.missionType) ??
    types.value[0]!,
);

function missionTypeButtonClass(mt: MissionTypeOption): string[] {
  const selectable = isSelectable(mt.value);
  const selected = mission.draft.missionType === mt.value;
  const allowed = regimeAllowed(mt.value);
  const selectedClass =
    "border-accent bg-graphite-panel ring-2 ring-accent/45 shadow-[inset_0_1px_0_rgba(255,255,255,0.08),0_0_32px_rgba(79,184,214,0.16)]";
  return [
    "group relative flex min-h-[14rem] w-full flex-col overflow-hidden rounded-md border p-0 text-left transition-all duration-200",
    selected
      ? `${selectedClass}${selectable ? "" : " cursor-not-allowed"}`
      : selectable
        ? "border-line/90 bg-graphite-panel/70 hover:border-text-muted/70 hover:bg-graphite-elevated/60 hover:shadow-panel"
        : allowed
          ? "cursor-not-allowed border-line/90 bg-graphite-panel/70"
          : "cursor-not-allowed border-warning/35 bg-warning/[0.035]",
  ];
}

function missionIconClass(mt: MissionTypeOption): string[] {
  const selected = mission.draft.missionType === mt.value;
  return [
    "grid h-10 w-10 shrink-0 place-items-center rounded-md border bg-graphite-deeper transition-colors",
    selected
      ? "border-accent/50 text-accent shadow-[0_0_18px_rgba(79,184,214,0.14)]"
      : "border-line text-text-secondary group-hover:border-text-muted/60 group-hover:text-text-primary",
  ];
}

function allowedTargetsLabel(mt: MissionType): string {
  return allowedTargetTypesFor(mt)
    .map((target) => t(`missionTypeBody.target_${target}`))
    .join(" / ");
}

function regimeStatusLabel(mt: MissionType): string {
  if (!regimeAllowed(mt)) return t("missionTypeBody.statusRestricted");
  if (mission.draft.missionType === mt) {
    return t("missionTypeBody.statusSelected");
  }
  return t("missionTypeBody.statusAvailable");
}

function regimeStatusClass(mt: MissionType): string[] {
  if (!regimeAllowed(mt)) {
    return ["border-warning/30 bg-warning/[0.08] text-warning"];
  }
  if (mission.draft.missionType === mt) {
    return ["border-accent/40 bg-accent/[0.15] text-accent"];
  }
  return ["border-line/80 bg-graphite-deeper/75 text-text-secondary"];
}

const currentSelectionAllowed = computed(() =>
  mission.draft.missionType === null
    ? false
    : regimeAllowed(mission.draft.missionType),
);

const selectedStatusLabel = computed(() => {
  if (mission.draft.missionType === null) {
    return t("missionTypeBody.statusAwaiting");
  }
  return currentSelectionAllowed.value
    ? t("missionTypeBody.statusSelected")
    : t("missionTypeBody.statusRestricted");
});

const canContinue = computed(
  () => mission.draft.missionType !== null && currentSelectionAllowed.value,
);
</script>

<template>
  <div class="space-y-12">
    <header class="space-y-3">
      <div class="text-2xs text-text-muted">
        {{ t("wizardChrome.pageLabel", { page: "2.1" }) }}
      </div>
      <h2
        class="font-display font-light text-text-primary"
        style="
          font-size: clamp(1.6rem, 3vw, 2.25rem);
          line-height: 1.1;
          letter-spacing: -0.025em;
        "
      >
        {{ t("stage2.page21.title") }}
      </h2>
      <p
        class="max-w-md text-sm font-light leading-relaxed text-text-secondary"
      >
        {{ t("stage2.page21.subtitle") }}
      </p>
    </header>

    <!-- J-MIS.RESIDUAL.STAGE2-ENUM (2026-06-02) — the radio chosen here
         maps to SimulationScenarioDraft.missionType; the per-rocket `recommended_mission`
         carries `regime` which `missionSpecToDraft` lifts onto the baseline as
         `missionType`. Diverging from the rocket's verified recommended regime
         surfaces the same 6 px amber dot + revert affordance the numeric knobs
         already use (Rule #23 — reuse-without-coupling, the badge handles
         string enums natively). The companion <PageDiffPanel> rolls the same
         diff into the per-page footer. Honest scope: the badge only fires when
         a baseline exists (cloneSource ≠ null AND the rocket carries a
         recommended_mission); scratch authoring (no clone) shows the radio
         plain — there is no recommendation to diverge from (Rule #36).

         J-MIS-PAGE21-PAGE24-DEDUP (Finding #6 closure, 2026-06-04 night):
         the ~90 lines of duplicated `<button>` template (v-if wrapped in
         <ModifiedBadge> + v-else plain) collapsed into a single
         <EnumPickerCard> instantiation. The card encapsulates the
         radiogroup-cell visual contract + the field-path-keyed badge
         conditional (Rule #23 — one component, two callers, the same shape
         applies to Page 2.4 below). The `disabled` flag here folds BOTH
         `isSigned` (Sandbox freeze) AND `!regimeAllowed` (Rule #18 physics
         filter) into a single disabled behavior, but the visual treatment now
         separates catalog read-only from physics restriction so readable
         catalog data is not dimmed. The tooltip carries the specific reason
         from `disabledReason(mt.value)`.
    -->
    <div
      v-if="isSigned"
      class="flex max-w-3xl items-start gap-3 rounded-md border border-warning/35 bg-warning/[0.035] px-4 py-3 text-sm text-text-secondary shadow-[0_0_0_1px_rgba(255,255,255,0.02)]"
      data-testid="mission-type-readonly-notice"
      role="status"
      aria-live="polite"
    >
      <Lock
        class="mt-0.5 h-4 w-4 shrink-0 text-warning"
        :stroke-width="1.8"
        aria-hidden="true"
      />
      <div class="space-y-1">
        <div class="font-medium text-warning">
          {{ t(`missionTypeBody.${readOnlyCopyPrefix}Title`) }}
        </div>
        <p class="leading-relaxed">
          {{ t(`missionTypeBody.${readOnlyCopyPrefix}Body`) }}
        </p>
      </div>
    </div>

    <section
      class="grid gap-4 xl:grid-cols-[minmax(0,1.15fr)_minmax(22rem,0.85fr)]"
      :class="
        isSigned
          ? 'rounded-lg bg-warning/[0.015] outline outline-1 outline-offset-4 outline-warning/35'
          : ''
      "
      data-testid="mission-type-readonly-surface"
    >
      <ul
        class="grid grid-cols-1 gap-3 lg:grid-cols-2"
        role="radiogroup"
        :aria-label="t('missionTypeBody.ariaLabel')"
        data-testid="mission-type-section"
      >
        <li
          v-for="mt in types"
          :key="mt.value"
        >
          <component
            :is="
              mission.draft.missionType === mt.value ? ModifiedBadge : 'span'
            "
            v-bind="
              mission.draft.missionType === mt.value
                ? {
                  fieldPath: 'missionType',
                  label: t('missionTypeBody.badgeLabel'),
                  placement: 'top-right',
                }
                : {}
            "
            class="block"
          >
            <button
              :class="missionTypeButtonClass(mt)"
              role="radio"
              :aria-checked="mission.draft.missionType === mt.value"
              :aria-disabled="!isSelectable(mt.value)"
              :disabled="!isSelectable(mt.value)"
              :title="disabledReason(mt.value) || undefined"
              :data-testid="`mission-type-${mt.value}`"
              @click="pickMissionType(mt.value)"
            >
              <span
                v-if="mission.draft.missionType === mt.value"
                class="absolute inset-y-0 left-0 z-10 w-1 bg-accent"
                aria-hidden="true"
              />
              <span
                class="absolute left-3 top-3 z-10 rounded-full border px-2.5 py-1 text-[0.65rem] font-medium leading-none shadow-[0_8px_24px_rgba(0,0,0,0.28)] backdrop-blur"
                :class="regimeStatusClass(mt.value)"
                :data-testid="`mission-type-${mt.value}-status`"
              >
                {{ regimeStatusLabel(mt.value) }}
              </span>
              <MissionRegimeGeometry
                :kind="mt.visual"
                class="h-32 border-b border-line/70"
                :data-testid="`mission-type-${mt.value}-geometry`"
              />

              <div class="flex flex-1 flex-col gap-4 p-4">
                <div class="flex items-start gap-3">
                  <span :class="missionIconClass(mt)">
                    <component
                      :is="mt.Icon"
                      :size="18"
                      :stroke-width="1.7"
                    />
                  </span>
                  <div class="min-w-0 flex-1">
                    <div class="flex items-center justify-between gap-3">
                      <h3
                        class="font-display text-sm font-semibold"
                        :class="
                          mission.draft.missionType === mt.value
                            ? 'text-accent'
                            : 'text-text-primary'
                        "
                      >
                        {{ mt.title }}
                      </h3>
                      <span
                        class="shrink-0 text-2xs uppercase tracking-[0.14em] text-text-muted"
                      >
                        {{ mt.metricLabel }}
                      </span>
                    </div>
                    <p
                      class="mt-1 text-2xs leading-relaxed text-text-secondary"
                    >
                      {{ mt.summary }}
                    </p>
                  </div>
                </div>

                <div class="flex flex-wrap gap-1.5">
                  <span
                    v-for="phase in mt.phases"
                    :key="phase"
                    class="rounded-full border border-line/90 bg-graphite-deeper/80 px-2 py-1 text-[0.65rem] leading-none text-text-secondary"
                  >
                    {{ phase }}
                  </span>
                </div>

                <div
                  class="grid gap-2 border-t border-line/70 pt-3 text-2xs leading-relaxed text-text-tertiary sm:grid-cols-2"
                >
                  <div>
                    <div class="text-text-muted">
                      {{ t("missionTypeBody.targetContractLabel") }}
                    </div>
                    <div class="mt-0.5 text-text-secondary">
                      {{ mt.targetContract }}
                    </div>
                  </div>
                  <div>
                    <div class="text-text-muted">
                      {{ t("missionTypeBody.flightProfileLabel") }}
                    </div>
                    <div class="mt-0.5 text-text-secondary">
                      {{ mt.metricValue }}
                    </div>
                  </div>
                </div>

                <div
                  v-if="!regimeAllowed(mt.value)"
                  class="text-2xs leading-relaxed text-warning/85"
                >
                  {{ disabledReason(mt.value) }}
                </div>
              </div>
            </button>
          </component>
        </li>
      </ul>

      <aside
        class="self-start xl:sticky xl:top-28"
        data-testid="mission-type-visual-brief"
      >
        <div
          class="scroll-mt-36 overflow-hidden rounded-md border border-line/80 bg-graphite-panel shadow-panel"
          data-testid="mission-type-dossier"
        >
          <div class="relative">
            <MissionRegimeGeometry
              :kind="selectedType.visual"
              variant="readout"
              class="pointer-events-none h-56"
              data-testid="mission-type-selected-geometry"
            />
            <div
              class="absolute inset-x-0 bottom-0 h-20 bg-gradient-to-t from-graphite-panel via-graphite-panel/88 to-transparent"
              aria-hidden="true"
            />
            <div class="absolute bottom-4 left-4 right-4">
              <div
                class="mb-2 text-2xs uppercase tracking-[0.16em] text-text-muted/90"
              >
                {{ t("missionTypeBody.visualBriefEyebrow") }}
              </div>
              <div class="flex items-end justify-between gap-4">
                <div class="min-w-0">
                  <h3
                    class="truncate font-display text-2xl font-light text-text-primary"
                  >
                    {{ selectedType?.title }}
                  </h3>
                  <p class="mt-1 text-sm leading-relaxed text-text-secondary">
                    {{ selectedType?.summary }}
                  </p>
                </div>
                <span
                  class="shrink-0 rounded-full border px-2.5 py-1 text-[0.65rem] font-medium leading-none"
                  :class="
                    currentSelectionAllowed ||
                      mission.draft.missionType === null
                      ? 'border-accent/35 bg-accent/[0.12] text-accent'
                      : 'border-warning/35 bg-warning/[0.08] text-warning'
                  "
                  data-testid="mission-type-selected-status"
                >
                  {{ selectedStatusLabel }}
                </span>
              </div>
            </div>
          </div>

          <div class="border-t border-line/70 p-5">
            <dl
              class="grid grid-cols-1 divide-y divide-line/60 border-y border-line/50 text-left sm:grid-cols-3 sm:divide-x sm:divide-y-0 sm:text-center"
            >
              <div class="px-3 py-3">
                <dt
                  class="text-2xs uppercase tracking-[0.14em] text-text-muted"
                >
                  {{ selectedType.metricLabel }}
                </dt>
                <dd class="mt-1 text-sm font-medium text-text-primary">
                  {{ selectedType.metricValue }}
                </dd>
              </div>
              <div class="px-3 py-3">
                <dt
                  class="text-2xs uppercase tracking-[0.14em] text-text-muted"
                >
                  {{ t("missionTypeBody.allowedTargetsLabel") }}
                </dt>
                <dd class="mt-1 text-sm font-medium text-text-primary">
                  {{ allowedTargetsLabel(selectedType.value) }}
                </dd>
              </div>
              <div class="px-3 py-3">
                <dt
                  class="text-2xs uppercase tracking-[0.14em] text-text-muted"
                >
                  {{ t("missionTypeBody.compatibilityLabel") }}
                </dt>
                <dd class="mt-1 text-sm font-medium text-text-primary">
                  {{ selectedStatusLabel }}
                </dd>
              </div>
            </dl>

            <div class="mt-5 border-b border-line/50 pb-5">
              <div class="text-2xs uppercase tracking-[0.14em] text-text-muted">
                {{ t("missionTypeBody.phaseChainLabel") }}
              </div>
              <div
                class="mt-3 grid grid-cols-[auto_minmax(0,1fr)] items-center gap-x-3 gap-y-2"
                data-testid="mission-type-phase-chain"
              >
                <template
                  v-for="(phase, index) in selectedType.phases"
                  :key="phase"
                >
                  <span
                    class="grid h-6 w-6 place-items-center rounded-full border border-accent/35 bg-accent/10 text-[0.65rem] font-semibold text-accent"
                  >
                    {{ index + 1 }}
                  </span>
                  <span class="min-w-0 text-sm text-text-primary">
                    {{ phase }}
                  </span>
                </template>
              </div>
            </div>

            <dl class="divide-y divide-line/45">
              <div class="grid gap-1 py-4">
                <dt
                  class="text-2xs uppercase tracking-[0.14em] text-text-muted"
                >
                  {{ t("missionTypeBody.guidanceContractLabel") }}
                </dt>
                <dd class="text-sm leading-relaxed text-text-primary">
                  {{ selectedType?.guidanceContract }}
                </dd>
              </div>
              <div class="grid gap-1 py-4">
                <dt
                  class="text-2xs uppercase tracking-[0.14em] text-text-muted"
                >
                  {{ t("missionTypeBody.profileContractLabel") }}
                </dt>
                <dd class="text-sm leading-relaxed text-text-primary">
                  {{ selectedType?.profileContract }}
                </dd>
              </div>
              <div class="grid gap-1 py-4">
                <dt
                  class="text-2xs uppercase tracking-[0.14em] text-text-muted"
                >
                  {{ t("missionTypeBody.constraintContractLabel") }}
                </dt>
                <dd class="text-sm leading-relaxed text-text-primary">
                  {{ selectedType?.constraintContract }}
                </dd>
              </div>
              <div class="grid gap-1 py-4">
                <dt
                  class="text-2xs uppercase tracking-[0.14em] text-text-muted"
                >
                  {{ t("missionTypeBody.targetContractLabel") }}
                </dt>
                <dd class="text-sm leading-relaxed text-text-primary">
                  {{ selectedType?.targetContract }}
                </dd>
              </div>
            </dl>
          </div>
        </div>
      </aside>
    </section>

    <!-- Per-page diff panel — collapses cleanly when nothing differs from
         the rocket's verified recommended_mission regime (Rule #23 sibling of
         the panels on Pages 2.2/2.3/2.5/2.6/2.8/2.9). -->
    <PageDiffPanel page-prefix="missionType" />

    <WizardFooter
      :pages="SIMULATION_SCENARIO_PAGES"
      :can-continue="canContinue"
    />
  </div>
</template>
