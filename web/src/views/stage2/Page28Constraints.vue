<script setup lang="ts">
/**
 * Stage 2.7 — Constraints & Safety (DESIGN_VISION §4).
 *
 * Geofence + structural / aerodynamic qualification limits.
 */
import { computed, inject, watchEffect, type Ref } from "vue";
import { Lock } from "lucide-vue-next";
import WizardFooter from "@/components/wizard/WizardFooter.vue";
import ModifiedBadge from "@/components/wizard/ModifiedBadge.vue";
import PageDiffPanel from "@/components/wizard/PageDiffPanel.vue";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import { t } from "@/i18n/useI18n";
import {
  SIMULATION_SCENARIO_PAGES,
  freshSimulationScenarioConstraints,
  withSimulationScenarioConstraintDefaults,
} from "@/types/simulationScenario";

// View-local authoring shape. Persisted into `SimulationScenarioDraft.constraints`
// (opaque `Dict[str, Any]` on the server); the snake_case translation to the
// reference input is api/mission.ts `missionConstraintsFromDraft`. The defaults live
// in @/types/simulationScenario so the page + that mapper share one source (Rule #23).
interface ConstraintsConfig {
  geofence: {
    max_range_km: number;
    max_altitude_m: number;
    lateral_bound_km: number;
  };
  maxG: number;
  max_q_pa: number;
  minFuelRemainingPct: number;
  minBatteryV: number;
  max_temp_c: number;
  noFlyZonesEnabled: boolean;
}

const mission = useSimulationScenarioStore();

// J-R7.PAGE28-SIGNED — signed/frozen read-only state, provided by
// MissionWizardLayout (Rule #23, mirrors Page 2.3 / 2.5 / 2.6 / 2.7). A signed
// mission is frozen: the store's update() guard (J-R7.53, GAP F) already
// rejects edits, but Page 2.7's geofence / structural / reserve inputs + the
// no-fly toggle still LOOKED live and silently no-op'd (Rule #31 category 6 —
// the global "signed and frozen" banner contradicted live-looking controls).
// Same gap Page 2.6 had (R7.PAGE27-SIGNED); closing it here keeps every Stage-2
// authoring page consistent. Disables the controls + bails the single `patch()`
// mutation chokepoint + skips the constraints-seed effect.
const isSigned = inject<Ref<boolean>>(
  "wizardSigned",
  computed(() => false),
);
const isCatalogReferenceReadOnly = computed(
  () => isSigned.value && mission.signedAt === null,
);

// R7.PAGE28-CLAMP — display-side caps that MATCH the run-side RunRequest Field
// bounds (schemas.py) + the useSimStore clamps, so the value the operator sees
// can NEVER exceed what the run uses (no silent display↔run clamp divergence —
// Rule #13 fail-loud / #32 envelope). 0 = no qualification limit
// field, matching g_load_max's "0 disables" semantics (R7.PAGE28-DEFAULT-OFF).
const MAX_G_CAP = 200; // g_load_max le=200
const MAX_Q_PA_CAP = 1.0e7; // max_q_pa le=1e7 Pa
const GEOFENCE_RANGE_KM_CAP = 20_000; // geofence_max_range_m le=2e7 m
const GEOFENCE_ALT_M_CAP = 2.0e6; // geofence_max_altitude_m le=2e6 m
const GEOFENCE_LATERAL_KM_CAP = 20_000; // geofence_lateral_bound_m le=2e7 m

// R7.PAGE28-RESERVE-CLAMP — the Reserves are advisory operational-record
// fields (ui_orphan: persisted to the mission.yaml contract, never an
// in-flight command — Rule #36, MOCK_DEBT::constraints-{min-battery-hw,
// max-temp-structural}). They were still UNBOUNDED, so a typo (e.g. 1e9 V or
// -9999 °C) was saved verbatim into the contract. Bound them to sane physical
// envelopes so the persisted record is always plausible (Rule #32 spirit
// extended to the operational record). Temperature is SIGNED — cold-soak
// environments are legitimate — so it uses [min, max]; battery uses [0, max].
// minFuelRemainingPct is bounded [0, 50] inline.
const MIN_BATTERY_V_CAP = 100; // 12S LiPo ≈ 50 V; 100 V headroom for any avionics pack
const MAX_TEMP_C_MIN = -100; // cold-soak operating floor
const MAX_TEMP_C_MAX = 300; // structural max operating ceiling

/** Clamp a raw input string to [0, max] so the displayed value equals the
 * value the run will use (the run-side clamp becomes a redundant safety net,
 * not a silent corrector). */
function clampInput(raw: string, max: number): number {
  return Math.max(0, Math.min(max, parseFloat(raw) || 0));
}

/** Clamp a raw input string to [min, max], where `min` may be negative (e.g. a
 * cold-soak temperature). Mirrors clampInput for signed envelopes. */
function clampRange(raw: string, min: number, max: number): number {
  return Math.max(min, Math.min(max, parseFloat(raw) || 0));
}

watchEffect(() => {
  // Never seed fresh constraints into a frozen draft (the store guard would
  // reject the write anyway, but seeding here would still churn the effect).
  if (isSigned.value) return;
  if (mission.draft.constraints === null) {
    mission.update({
      constraints: freshSimulationScenarioConstraints() as unknown as Record<
        string,
        unknown
      >,
    });
  }
});

// R7.PAGE28-DEFAULT-MERGE — read-side merge of the (possibly partial) persisted
// / catalog-projected constraints over SIMULATION_SCENARIO_CONSTRAINTS_DEFAULTS (shared
// helper, Rule #23). The catalog projector emits only the keys it has (geofence
// / maxG / max_q_pa), omitting the Reserves + absent geofence keys, so a
// catalog-loaded mission previously showed BLANK Reserves / geofence inputs
// instead of their defaults. Merging here keeps the load read-only (no store
// mutation ⇒ no diff noise); the first operator edit persists the full object
// (patch spreads cfg.value). An explicit 0 = "disabled" is preserved (Rule #20).
const cfg = computed<ConstraintsConfig>(
  () =>
    withSimulationScenarioConstraintDefaults(
      mission.draft.constraints,
    ) as unknown as ConstraintsConfig,
);

function patch(p: Partial<ConstraintsConfig>) {
  // Single mutation chokepoint — patchGeo routes through here too, so one
  // signed bail freezes every geofence / limit / reserve / toggle edit
  // (Rule #23: one guard, not many). The store update() is the backstop.
  if (isSigned.value) return;
  mission.update({
    constraints: { ...cfg.value, ...p } as unknown as Record<string, unknown>,
  });
}

function patchGeo(p: Partial<ConstraintsConfig["geofence"]>) {
  patch({ geofence: { ...cfg.value.geofence, ...p } });
}

const canContinue = computed(() => cfg.value !== null);

function fieldShellClass(disabled: boolean, readOnlyDisabled = false): string {
  if (disabled) {
    if (readOnlyDisabled) {
      return "border-warning/35 bg-warning/[0.025] shadow-[inset_0_1px_0_rgba(255,255,255,0.03)]";
    }
    return "border-line bg-graphite-panel/25 opacity-50 grayscale shadow-none";
  }
  return "border-line bg-gradient-to-br from-graphite-surface/75 to-graphite-panel/85 shadow-[inset_0_1px_0_rgba(255,255,255,0.035),0_10px_24px_rgba(0,0,0,0.2)] focus-within:border-accent/80 focus-within:ring-2 focus-within:ring-accent/35 focus-within:shadow-[0_0_24px_rgba(77,208,225,0.12)]";
}

const inputClass =
  "w-full border-0 bg-transparent px-0 py-0 font-display text-lg font-light tabular-nums text-text-primary focus:outline-none focus:ring-0 disabled:cursor-not-allowed disabled:opacity-100 disabled:text-text-primary disabled:[-webkit-text-fill-color:var(--color-text-primary)]";

const largeInputClass =
  "w-full border-0 bg-transparent px-0 py-0 font-display text-xl font-light tabular-nums text-text-primary focus:outline-none focus:ring-0 disabled:cursor-not-allowed disabled:opacity-100 disabled:text-text-primary disabled:[-webkit-text-fill-color:var(--color-text-primary)]";
</script>

<template>
  <div
    v-if="cfg"
    class="space-y-12"
    :class="
      isCatalogReferenceReadOnly
        ? 'rounded-lg bg-warning/[0.015] outline outline-1 outline-offset-4 outline-warning/35'
        : ''
    "
    data-testid="constraints-readonly-surface"
  >
    <header class="space-y-3">
      <div class="text-2xs text-text-muted">
        {{ t("wizardChrome.pageLabel", { page: "2.7" }) }}
      </div>
      <h2
        class="font-display font-light text-text-primary"
        style="
          font-size: clamp(1.6rem, 3vw, 2.25rem);
          line-height: 1.1;
          letter-spacing: -0.025em;
        "
      >
        {{ t("stage2.page28.title") }}
      </h2>
      <p
        class="max-w-md text-sm font-light leading-relaxed text-text-secondary"
      >
        {{ t("stage2.page28.subtitle") }}
      </p>
    </header>

    <div
      v-if="isCatalogReferenceReadOnly"
      data-testid="constraints-readonly-notice"
      class="flex max-w-3xl items-start gap-3 rounded-md border border-warning/35 bg-warning/[0.035] px-4 py-3 text-sm text-text-secondary shadow-[0_0_0_1px_rgba(255,255,255,0.02)]"
      role="status"
      aria-live="polite"
    >
      <Lock
        :size="16"
        :stroke-width="1.8"
        class="mt-0.5 shrink-0 text-warning"
        aria-hidden="true"
      />
      <div class="space-y-1">
        <div class="font-medium text-warning">
          {{ t("constraintsBody.readOnlyTitle") }}
        </div>
        <p class="leading-relaxed">
          {{ t("constraintsBody.readOnlyBody") }}
        </p>
      </div>
    </div>

    <!-- ── Geofence ───────────────────────────────────────────── -->
    <section class="space-y-4">
      <div class="space-y-1">
        <div class="text-2xs text-text-muted">
          {{ t("constraintsBody.geofence") }}
        </div>
        <p class="text-2xs leading-relaxed text-text-muted">
          {{ t("constraintsBody.geofenceHint") }}
        </p>
      </div>
      <div class="grid grid-cols-1 gap-4 sm:grid-cols-3 sm:gap-6">
        <div class="space-y-1.5">
          <label for="cons-max-range" class="text-2xs text-text-muted">{{
            t("constraintsBody.maxRange")
          }}</label>
          <div
            data-testid="constraints-max-range-shell"
            class="flex min-h-14 items-baseline gap-2 rounded-lg border px-4 py-3 transition-all"
            :class="fieldShellClass(isSigned, isCatalogReferenceReadOnly)"
          >
            <ModifiedBadge
              style="display: block"
              class="flex-1"
              field-path="constraints.geofence.max_range_km"
              :label="t('constraintsBody.maxRange')"
            >
              <input
                id="cons-max-range"
                type="number"
                step="1"
                min="0"
                :max="GEOFENCE_RANGE_KM_CAP"
                :value="cfg.geofence.max_range_km"
                :disabled="isSigned"
                :class="inputClass"
                @input="
                  patchGeo({
                    max_range_km: clampInput(
                      ($event.target as HTMLInputElement).value,
                      GEOFENCE_RANGE_KM_CAP,
                    ),
                  })
                "
              />
            </ModifiedBadge>
            <span class="font-mono text-sm text-text-muted">km</span>
          </div>
        </div>
        <div class="space-y-1.5">
          <label for="cons-max-altitude" class="text-2xs text-text-muted">{{
            t("constraintsBody.maxAltitude")
          }}</label>
          <div
            class="flex min-h-14 items-baseline gap-2 rounded-lg border px-4 py-3 transition-all"
            :class="fieldShellClass(isSigned, isCatalogReferenceReadOnly)"
          >
            <ModifiedBadge
              style="display: block"
              class="flex-1"
              field-path="constraints.geofence.max_altitude_m"
              :label="t('constraintsBody.maxAltitude')"
            >
              <input
                id="cons-max-altitude"
                type="number"
                step="100"
                min="0"
                :max="GEOFENCE_ALT_M_CAP"
                :value="cfg.geofence.max_altitude_m"
                :disabled="isSigned"
                :class="inputClass"
                @input="
                  patchGeo({
                    max_altitude_m: clampInput(
                      ($event.target as HTMLInputElement).value,
                      GEOFENCE_ALT_M_CAP,
                    ),
                  })
                "
              />
            </ModifiedBadge>
            <span class="font-mono text-sm text-text-muted">m</span>
          </div>
        </div>
        <div class="space-y-1.5">
          <label for="cons-lateral-bound" class="text-2xs text-text-muted">{{
            t("constraintsBody.lateralBound")
          }}</label>
          <div
            class="flex min-h-14 items-baseline gap-2 rounded-lg border px-4 py-3 transition-all"
            :class="fieldShellClass(isSigned, isCatalogReferenceReadOnly)"
          >
            <ModifiedBadge
              style="display: block"
              class="flex-1"
              field-path="constraints.geofence.lateral_bound_km"
              :label="t('constraintsBody.lateralBound')"
            >
              <input
                id="cons-lateral-bound"
                type="number"
                step="0.5"
                min="0"
                :max="GEOFENCE_LATERAL_KM_CAP"
                :value="cfg.geofence.lateral_bound_km"
                :disabled="isSigned"
                :class="inputClass"
                @input="
                  patchGeo({
                    lateral_bound_km: clampInput(
                      ($event.target as HTMLInputElement).value,
                      GEOFENCE_LATERAL_KM_CAP,
                    ),
                  })
                "
              />
            </ModifiedBadge>
            <span class="font-mono text-sm text-text-muted">km</span>
          </div>
        </div>
      </div>
    </section>

    <!-- ── Structural / Aero limits ───────────────────────────── -->
    <section class="space-y-4 border-t border-line pt-6">
      <div class="space-y-1">
        <div class="text-2xs text-text-muted">
          {{ t("constraintsBody.structuralEnvelope") }}
        </div>
        <p class="text-2xs leading-relaxed text-text-muted">
          {{ t("constraintsBody.structuralHint") }}
        </p>
      </div>
      <div class="grid grid-cols-1 gap-4 sm:grid-cols-2 sm:gap-6">
        <div class="space-y-1.5">
          <label for="cons-max-g" class="text-2xs text-text-muted">{{
            t("constraintsBody.maxGStructural")
          }}</label>
          <div
            class="flex min-h-14 max-w-[12rem] items-baseline gap-2 rounded-lg border px-4 py-3 transition-all"
            :class="fieldShellClass(isSigned, isCatalogReferenceReadOnly)"
          >
            <ModifiedBadge
              style="display: block"
              class="flex-1"
              field-path="constraints.maxG"
              :label="t('constraintsBody.maxGStructural')"
            >
              <input
                id="cons-max-g"
                type="number"
                step="0.5"
                min="0"
                :max="MAX_G_CAP"
                :value="cfg.maxG"
                :disabled="isSigned"
                :class="largeInputClass"
                @input="
                  patch({
                    maxG: clampInput(
                      ($event.target as HTMLInputElement).value,
                      MAX_G_CAP,
                    ),
                  })
                "
              />
            </ModifiedBadge>
            <span class="font-mono text-sm text-text-muted">g</span>
          </div>
        </div>
        <div class="space-y-1.5">
          <label for="cons-max-q" class="text-2xs text-text-muted">{{
            t("constraintsBody.maxQDynamic")
          }}</label>
          <div
            class="flex min-h-14 max-w-[16rem] items-baseline gap-2 rounded-lg border px-4 py-3 transition-all"
            :class="fieldShellClass(isSigned, isCatalogReferenceReadOnly)"
          >
            <ModifiedBadge
              style="display: block"
              class="flex-1"
              field-path="constraints.max_q_pa"
              :label="t('constraintsBody.maxQDynamic')"
            >
              <input
                id="cons-max-q"
                type="number"
                step="500"
                min="0"
                :max="MAX_Q_PA_CAP"
                :value="cfg.max_q_pa"
                :disabled="isSigned"
                :class="largeInputClass"
                @input="
                  patch({
                    max_q_pa: clampInput(
                      ($event.target as HTMLInputElement).value,
                      MAX_Q_PA_CAP,
                    ),
                  })
                "
              />
            </ModifiedBadge>
            <span class="font-mono text-sm text-text-muted">Pa</span>
          </div>
        </div>
      </div>
    </section>

    <!-- ── Reserves ───────────────────────────────────────────── -->
    <section class="space-y-4 border-t border-line pt-6">
      <div class="space-y-1">
        <div class="text-2xs text-text-muted">
          {{ t("constraintsBody.reserves") }}
        </div>
        <p class="text-2xs leading-relaxed text-text-muted">
          {{ t("constraintsBody.reservesHint") }}
        </p>
      </div>
      <div class="grid grid-cols-1 gap-4 sm:grid-cols-3 sm:gap-6">
        <div class="space-y-1.5">
          <label for="cons-fuel-reserve" class="text-2xs text-text-muted">{{
            t("constraintsBody.minFuelRemaining")
          }}</label>
          <div
            class="flex min-h-14 items-baseline gap-2 rounded-lg border px-4 py-3 transition-all"
            :class="fieldShellClass(isSigned, isCatalogReferenceReadOnly)"
          >
            <input
              id="cons-fuel-reserve"
              type="number"
              step="0.5"
              min="0"
              max="50"
              :value="cfg.minFuelRemainingPct"
              :disabled="isSigned"
              :class="inputClass"
              @input="
                patch({
                  minFuelRemainingPct: clampInput(
                    ($event.target as HTMLInputElement).value,
                    50,
                  ),
                })
              "
            />
            <span class="font-mono text-sm text-text-muted">%</span>
          </div>
        </div>
        <div class="space-y-1.5">
          <label for="cons-min-battery" class="text-2xs text-text-muted">{{
            t("constraintsBody.minBattery")
          }}</label>
          <div
            class="flex min-h-14 items-baseline gap-2 rounded-lg border px-4 py-3 transition-all"
            :class="fieldShellClass(isSigned, isCatalogReferenceReadOnly)"
          >
            <input
              id="cons-min-battery"
              type="number"
              step="0.1"
              min="0"
              :max="MIN_BATTERY_V_CAP"
              :value="cfg.minBatteryV"
              :disabled="isSigned"
              :class="inputClass"
              @input="
                patch({
                  minBatteryV: clampInput(
                    ($event.target as HTMLInputElement).value,
                    MIN_BATTERY_V_CAP,
                  ),
                })
              "
            />
            <span class="font-mono text-sm text-text-muted">V</span>
          </div>
        </div>
        <div class="space-y-1.5">
          <label for="cons-max-temp" class="text-2xs text-text-muted">{{
            t("constraintsBody.maxTemp")
          }}</label>
          <div
            class="flex min-h-14 items-baseline gap-2 rounded-lg border px-4 py-3 transition-all"
            :class="fieldShellClass(isSigned, isCatalogReferenceReadOnly)"
          >
            <input
              id="cons-max-temp"
              type="number"
              step="1"
              :min="MAX_TEMP_C_MIN"
              :max="MAX_TEMP_C_MAX"
              :value="cfg.max_temp_c"
              :disabled="isSigned"
              :class="inputClass"
              @input="
                patch({
                  max_temp_c: clampRange(
                    ($event.target as HTMLInputElement).value,
                    MAX_TEMP_C_MIN,
                    MAX_TEMP_C_MAX,
                  ),
                })
              "
            />
            <span class="font-mono text-sm text-text-muted">°C</span>
          </div>
        </div>
      </div>
    </section>

    <!-- ── No-fly zones ───────────────────────────────────────── -->
    <section class="space-y-3 border-t border-line pt-6">
      <label
        class="flex items-start gap-3 rounded-lg border px-4 py-4 text-sm transition-all"
        :class="
          isSigned
            ? isCatalogReferenceReadOnly
              ? 'cursor-not-allowed border-warning/35 bg-warning/[0.025] shadow-[inset_0_1px_0_rgba(255,255,255,0.03)]'
              : 'cursor-not-allowed border-line bg-graphite-panel/25 opacity-50 grayscale shadow-none'
            : 'cursor-pointer border-line bg-gradient-to-br from-graphite-surface/70 to-graphite-panel/85 shadow-[inset_0_1px_0_rgba(255,255,255,0.035),0_10px_24px_rgba(0,0,0,0.18)] hover:border-accent/40 hover:shadow-[0_0_18px_rgba(77,208,225,0.08)]'
        "
      >
        <input
          type="checkbox"
          :checked="cfg.noFlyZonesEnabled"
          :disabled="isSigned"
          class="mt-0.5 h-3.5 w-3.5 cursor-pointer accent-accent disabled:cursor-not-allowed disabled:opacity-50"
          @change="
            patch({
              noFlyZonesEnabled: ($event.target as HTMLInputElement).checked,
            })
          "
        />
        <span>
          <span class="font-display font-medium text-text-primary">{{
            t("constraintsBody.noFlyZones")
          }}</span>
          <span class="mt-0.5 block text-2xs leading-relaxed text-text-muted">
            {{ t("constraintsBody.noFlyHint") }}
          </span>
          <span
            class="mt-2 block text-[10px] leading-relaxed"
            :class="cfg.noFlyZonesEnabled ? 'text-warning' : 'text-text-muted'"
            data-testid="no-fly-availability"
            role="status"
          >
            {{
              cfg.noFlyZonesEnabled
                ? t("constraintsBody.noFlyIntentOnly")
                : t("constraintsBody.noFlyDisabled")
            }}
          </span>
        </span>
      </label>
    </section>

    <!-- J-MIS.4.3 — per-page diff panel (Rule #23 reuse of the Page12Frame /
         Page32Navigation pattern). Self-hides when no baseline / no diff is
         present, so safe to add unconditionally. -->
    <PageDiffPanel page-prefix="constraints" />

    <WizardFooter :pages="SIMULATION_SCENARIO_PAGES" :can-continue="canContinue" />
  </div>
</template>
