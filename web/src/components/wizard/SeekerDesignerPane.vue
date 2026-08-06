<script setup lang="ts">
/**
 * J-R11.8.1 — Seeker designer pane (Stage 1.5).
 *
 * Authors the `SeekerOverrideRequest` payload `useSimStore` already
 * forwards to `/api/runs` (see `web/src/api/sim.ts L470-L504`). Every
 * scalar surfaced here lands in that payload via the canonical
 * `useSeekerDesignStore` SSOT — the component is a presentation
 * surface, not a math layer.
 *
 * Backend-First (Rule #1):
 *   The 11 wire-side fields (`kind` + FOV + boresight + range + SNR
 *   group + range_snr_exponent) reach the backend through the
 *   existing endpoint without server changes. The four target-
 *   signature fields and the three gimbal fields are LOCAL only this
 *   session and round-trip into the store — the follow-up session
 *   J-R11.8.4-FOLLOWUP wires them after `SeekerOverrideRequest` is
 *   extended (separate gate, parent agent owns it).
 *
 * Standalone-mount contract:
 *   The pane is import-able and renderable with just the Pinia plugin
 *   installed — no router, no vehicle/mission store dependency. That
 *   keeps the contract-test surface ≤ source-text + store assertions
 *   (matching `propulsion_composer.spec.ts` + `design_reviewer_studio
 *   .spec.ts` — the repo's existing pattern, since `@vue/test-utils`
 *   is intentionally not a dependency).
 *
 * @req SR-UX-SEE-DESIGNER-001
 */
import { computed, watch } from "vue";
import { useDebounceFn } from "@vueuse/core";
import {
  Crosshair,
  Eye,
  Radar,
  RotateCcw,
  Settings,
  Target,
} from "lucide-vue-next";

import type { SeekerKindRequest, SeekerOverrideRequest } from "@/api/sim";
import {
  TARGET_PRESETS,
  useSeekerDesignStore,
} from "@/stores/useSeekerDesignStore";
import { t } from "@/i18n/useI18n";

interface Props {
  /** Optional saved override to hydrate on mount (e.g. resumed mission). */
  initialOverride?: SeekerOverrideRequest | null;
}

const props = withDefaults(defineProps<Props>(), {
  initialOverride: null,
});

const emit = defineEmits<{
  (e: "update:seekerConfig", payload: SeekerOverrideRequest): void;
}>();

const store = useSeekerDesignStore();

if (props.initialOverride) {
  store.loadFromOverride(props.initialOverride);
}

// ───────────────────────────────────────────────────────────────────────
// Kind metadata — labels / hints / icons mirror SeekerReportPanel.vue
// so the same vocabulary appears on both the author side and the
// review side (avoids the "what did I just pick?" UX gap).
// ───────────────────────────────────────────────────────────────────────
interface KindMeta {
  kind: SeekerKindRequest;
  label: string;
  hint: string;
  icon: typeof Eye;
}

const KIND_META = computed<ReadonlyArray<KindMeta>>(() => [
  {
    kind: "IR",
    label: "IR",
    hint: t("seekerDesigner.hintIR"),
    icon: Eye,
  },
  {
    kind: "RFActive",
    label: "RF Active",
    hint: t("seekerDesigner.hintRFActive"),
    icon: Radar,
  },
  {
    kind: "RFSemiActive",
    label: "RF Semi-Active",
    hint: t("seekerDesigner.hintRFSemiActive"),
    icon: Radar,
  },
  {
    kind: "Optical",
    label: "Optical",
    hint: t("seekerDesigner.hintOptical"),
    icon: Eye,
  },
  {
    kind: "Multispectral",
    label: "Multispectral",
    hint: t("seekerDesigner.hintMultispectral"),
    icon: Crosshair,
  },
]);

// ───────────────────────────────────────────────────────────────────────
// Derived view-model
// ───────────────────────────────────────────────────────────────────────
const validationErrors = computed(() => store.validationErrors);
const isValid = computed(() => store.isValid);

/** Pre-formatted JSON for the collapsible preview block. */
const jsonPayload = computed(() =>
  JSON.stringify(store.seekerOverrideRequest, null, 2),
);

const fovRad = computed(() => store.seekerOverrideRequest.fov_half_angle_rad);

/** Defensive lookup so a typo in `target_preset` does not throw. */
const currentPresetHint = computed(() => {
  const p = TARGET_PRESETS.find((x) => x.name === store.target_preset);
  return p?.hint ?? t("seekerDesigner.presetDefaultHint");
});

const isCustomPreset = computed(() => store.target_preset === "Custom");

const designerSummary = computed(
  () =>
    `${store.kind} · ${fmt(store.fov_deg, 1)}° FOV · ${fmt(store.max_range_m / 1000, 1)} km`,
);

const designerStatusItems = computed<
  ReadonlyArray<{ label: string; value: string }>
>(() => [
  { label: "FOV", value: `${fmt(store.fov_deg, 1)}°` },
  { label: "Range", value: `${fmt(store.max_range_m / 1000, 1)} km` },
  { label: "SNR", value: `${fmt(store.snr_threshold_db, 1)} dB` },
]);

// ───────────────────────────────────────────────────────────────────────
// Debounced emit — operator drags a slider, parent gets one update
// after 200 ms of stillness. Watches the canonical store getter so
// every dependency (kind / FOV / SNR / …) is covered automatically.
// ───────────────────────────────────────────────────────────────────────
const emitDebounced = useDebounceFn(() => {
  emit("update:seekerConfig", store.seekerOverrideRequest);
}, 200);

watch(
  () => store.seekerOverrideRequest,
  () => {
    void emitDebounced();
  },
  { deep: true, immediate: true },
);

// ───────────────────────────────────────────────────────────────────────
// Actions exposed to the template
// ───────────────────────────────────────────────────────────────────────
function onPickKind(k: SeekerKindRequest): void {
  store.setKind(k);
}

function onPickPreset(event: Event): void {
  const name = (event.target as HTMLSelectElement).value;
  store.applyPreset(name);
}

function onReset(): void {
  store.resetToDefaults();
}

// ───────────────────────────────────────────────────────────────────────
// Display helpers
// ───────────────────────────────────────────────────────────────────────
function fmt(n: number | null | undefined, digits = 2): string {
  if (n === undefined || n === null || !Number.isFinite(n)) return "—";
  if (Math.abs(n) >= 10_000) return n.toExponential(2);
  return n.toFixed(digits);
}
</script>

<template>
  <section data-testid="seeker-designer-pane" class="seeker-designer-pane">
    <!-- ── Header ─────────────────────────────────────────────────── -->
    <header class="seeker-designer-header">
      <div class="flex min-w-0 items-center gap-2">
        <span class="seeker-designer-header__icon">
          <Target :size="16" :stroke-width="1.6" />
        </span>
        <div class="min-w-0">
          <div class="seeker-designer-eyebrow">
            {{ t("seekerDesigner.stageLabel") }}
          </div>
          <h3 class="font-display text-sm font-medium text-text-primary">
            {{ t("seekerDesigner.title") }}
          </h3>
          <p class="mt-0.5 truncate font-mono text-[10px] text-text-tertiary">
            {{ designerSummary }}
          </p>
        </div>
      </div>
      <dl class="seeker-designer-status" aria-label="Seeker state">
        <div v-for="item in designerStatusItems" :key="item.label">
          <dt>{{ item.label }}</dt>
          <dd>{{ item.value }}</dd>
        </div>
      </dl>
      <button
        type="button"
        class="seeker-designer-reset"
        data-testid="seeker-designer-reset"
        @click="onReset"
      >
        <RotateCcw :size="12" :stroke-width="1.6" />
        {{ t("seekerDesigner.reset") }}
      </button>
    </header>

    <!-- ── Seeker Type ────────────────────────────────────────────── -->
    <div class="seeker-designer-body">
      <div class="seeker-designer-section seeker-designer-section--type">
        <div class="seeker-designer-section-head">
          <div class="seeker-designer-legend">
            {{ t("seekerDesigner.seekerType") }}
          </div>
          <span class="seeker-kind-badge">
            {{ store.kind }}
          </span>
        </div>
        <div
          role="radiogroup"
          :aria-label="t('seekerDesigner.kindAria')"
          class="seeker-kind-grid"
        >
          <button
            v-for="m in KIND_META"
            :key="m.kind"
            type="button"
            role="radio"
            :aria-checked="store.kind === m.kind"
            :data-testid="`seeker-designer-kind-${m.kind}`"
            class="seeker-kind-card"
            :class="{ 'is-selected': store.kind === m.kind }"
            @click="onPickKind(m.kind)"
          >
            <span class="flex min-w-0 items-center gap-1.5">
              <component :is="m.icon" :size="12" :stroke-width="1.8" />
              <span class="min-w-0 font-display font-medium">{{
                m.label
              }}</span>
            </span>
            <span class="text-text-muted">{{ m.hint }}</span>
          </button>
        </div>
      </div>

      <!-- ── Geometry & Range ───────────────────────────────────────── -->
      <fieldset class="seeker-designer-section">
        <legend class="seeker-designer-legend">
          {{ t("seekerDesigner.geometryRange") }}
        </legend>
        <dl class="seeker-designer-grid seeker-designer-grid--sliders">
          <div>
            <dt class="text-2xs text-text-muted">
              {{ t("seekerDesigner.fovHalfAngle") }}
            </dt>
            <dd class="mt-0.5">
              <input
                v-model.number="store.fov_deg"
                type="range"
                min="1"
                max="30"
                step="0.5"
                class="w-full accent-accent"
                data-testid="seeker-designer-fov-deg"
                :aria-label="t('seekerDesigner.fovAria')"
              />
              <div
                class="mt-1 flex items-center justify-between font-mono text-2xs tabular-nums text-text-secondary"
              >
                <span>{{ fmt(store.fov_deg, 1) }}°</span>
                <span class="text-text-muted">{{ fmt(fovRad, 4) }} rad</span>
              </div>
            </dd>
          </div>
          <div>
            <dt class="text-2xs text-text-muted">
              {{ t("seekerDesigner.boresightAz") }}
            </dt>
            <dd class="mt-0.5">
              <input
                v-model.number="store.boresight_az_deg"
                type="range"
                min="-15"
                max="15"
                step="0.5"
                class="w-full accent-accent"
                data-testid="seeker-designer-boresight-az-deg"
                :aria-label="t('seekerDesigner.boresightAzAria')"
              />
              <div
                class="mt-1 font-mono text-2xs tabular-nums text-text-secondary"
              >
                {{ fmt(store.boresight_az_deg, 1) }}°
              </div>
            </dd>
          </div>
          <div>
            <dt class="text-2xs text-text-muted">
              {{ t("seekerDesigner.boresightEl") }}
            </dt>
            <dd class="mt-0.5">
              <input
                v-model.number="store.boresight_el_deg"
                type="range"
                min="-15"
                max="15"
                step="0.5"
                class="w-full accent-accent"
                data-testid="seeker-designer-boresight-el-deg"
                :aria-label="t('seekerDesigner.boresightElAria')"
              />
              <div
                class="mt-1 font-mono text-2xs tabular-nums text-text-secondary"
              >
                {{ fmt(store.boresight_el_deg, 1) }}°
              </div>
            </dd>
          </div>
        </dl>
        <dl class="seeker-designer-grid">
          <label class="block">
            <span class="text-2xs text-text-muted">{{
              t("seekerDesigner.minRange")
            }}</span>
            <input
              v-model.number="store.min_range_m"
              type="number"
              min="1"
              max="1000"
              step="1"
              class="seeker-designer-input mt-1"
              data-testid="seeker-designer-min-range"
            />
          </label>
          <label class="block">
            <span class="text-2xs text-text-muted">{{
              t("seekerDesigner.maxRange")
            }}</span>
            <input
              v-model.number="store.max_range_m"
              type="number"
              min="100"
              max="200000"
              step="100"
              class="seeker-designer-input mt-1"
              data-testid="seeker-designer-max-range"
            />
          </label>
        </dl>
      </fieldset>

      <!-- ── SNR & Lock ─────────────────────────────────────────────── -->
      <fieldset class="seeker-designer-section">
        <legend class="seeker-designer-legend">
          {{ t("seekerDesigner.snrLock") }}
        </legend>
        <dl class="seeker-designer-grid">
          <label class="block">
            <span class="text-2xs text-text-muted">{{
              t("seekerDesigner.snrThreshold")
            }}</span>
            <input
              v-model.number="store.snr_threshold_db"
              type="number"
              min="0"
              max="40"
              step="0.5"
              class="seeker-designer-input mt-1"
              data-testid="seeker-designer-snr-threshold"
            />
          </label>
          <label class="block">
            <span class="text-2xs text-text-muted">{{
              t("seekerDesigner.snrSaturation")
            }}</span>
            <input
              v-model.number="store.snr_saturation_db"
              type="number"
              min="5"
              max="60"
              step="0.5"
              class="seeker-designer-input mt-1"
              data-testid="seeker-designer-snr-saturation"
            />
          </label>
          <label class="block">
            <span class="text-2xs text-text-muted">{{
              t("seekerDesigner.referenceRange")
            }}</span>
            <input
              v-model.number="store.reference_range_m"
              type="number"
              min="100"
              max="10000"
              step="50"
              class="seeker-designer-input mt-1"
              data-testid="seeker-designer-reference-range"
            />
          </label>
          <label class="block">
            <span class="text-2xs text-text-muted">{{
              t("seekerDesigner.nominalSnr")
            }}</span>
            <input
              v-model.number="store.nominal_snr_db"
              type="number"
              min="0"
              max="60"
              step="0.5"
              class="seeker-designer-input mt-1"
              data-testid="seeker-designer-nominal-snr"
            />
          </label>
          <label class="block">
            <span class="text-2xs text-text-muted">{{
              t("seekerDesigner.rangeExponent")
            }}</span>
            <select
              v-model.number="store.range_snr_exponent"
              class="seeker-designer-input mt-1"
              data-testid="seeker-designer-range-exponent"
            >
              <option :value="2">{{ t("seekerDesigner.rangeExp2") }}</option>
              <option :value="3">{{ t("seekerDesigner.rangeExp3") }}</option>
              <option :value="4">{{ t("seekerDesigner.rangeExp4") }}</option>
            </select>
          </label>
        </dl>
      </fieldset>

      <!-- ── Target Signature Preset (LOCAL — backend wiring deferred) ── -->
      <fieldset class="seeker-designer-section">
        <legend class="seeker-designer-legend">
          {{ t("seekerDesigner.targetSignature") }}
          <span
            class="ml-1 rounded-sm border border-amber-500/30 bg-amber-500/10 px-1 py-px text-[10px] uppercase text-amber-300"
            :title="t('seekerDesigner.localTitle')"
          >
            {{ t("seekerDesigner.localBadge") }}
          </span>
        </legend>
        <label class="block">
          <span class="text-2xs text-text-muted">{{
            t("seekerDesigner.targetPresetLibrary")
          }}</span>
          <select
            :value="store.target_preset"
            class="seeker-designer-input mt-1"
            data-testid="seeker-designer-target-preset"
            @change="onPickPreset"
          >
            <option v-for="p in TARGET_PRESETS" :key="p.name" :value="p.name">
              {{ p.name }}
            </option>
          </select>
          <p class="mt-1 text-2xs text-text-muted">{{ currentPresetHint }}</p>
        </label>
        <dl class="seeker-designer-grid">
          <label class="block">
            <span class="text-2xs text-text-muted">{{
              t("seekerDesigner.rcs")
            }}</span>
            <input
              v-model.number="store.rcs_m2"
              type="number"
              min="0.01"
              max="100000"
              step="0.1"
              :disabled="!isCustomPreset"
              class="seeker-designer-input mt-1 disabled:cursor-not-allowed disabled:opacity-60"
              data-testid="seeker-designer-rcs"
            />
          </label>
          <label class="block">
            <span class="text-2xs text-text-muted">{{
              t("seekerDesigner.thermalSignature")
            }}</span>
            <input
              v-model.number="store.thermal_K"
              type="number"
              min="200"
              max="1500"
              step="1"
              :disabled="!isCustomPreset"
              class="seeker-designer-input mt-1 disabled:cursor-not-allowed disabled:opacity-60"
              data-testid="seeker-designer-thermal-k"
            />
          </label>
          <label class="block">
            <span class="text-2xs text-text-muted">{{
              t("seekerDesigner.visualAlbedo")
            }}</span>
            <input
              v-model.number="store.visual_albedo"
              type="number"
              min="0"
              max="1"
              step="0.05"
              :disabled="!isCustomPreset"
              class="seeker-designer-input mt-1 disabled:cursor-not-allowed disabled:opacity-60"
              data-testid="seeker-designer-visual-albedo"
            />
          </label>
        </dl>
      </fieldset>

      <!-- ── Gimbal Configuration (LOCAL — backend wiring deferred) ── -->
      <fieldset class="seeker-designer-section">
        <legend class="seeker-designer-legend seeker-designer-legend--inline">
          <Settings :size="11" :stroke-width="1.6" />
          {{ t("seekerDesigner.gimbalConfig") }}
          <span
            class="ml-1 rounded-sm border border-amber-500/30 bg-amber-500/10 px-1 py-px text-[10px] uppercase text-amber-300"
            :title="t('seekerDesigner.localTitle')"
          >
            {{ t("seekerDesigner.localBadge") }}
          </span>
        </legend>
        <label class="flex items-center gap-2 text-2xs">
          <input
            v-model="store.is_gimballed"
            type="checkbox"
            class="h-3.5 w-3.5 rounded border-line bg-graphite-panel accent-accent"
            data-testid="seeker-designer-gimbal-toggle"
          />
          <span class="text-text-secondary">{{
            t("seekerDesigner.enableGimbal")
          }}</span>
        </label>
        <div
          v-if="store.is_gimballed"
          class="seeker-designer-grid"
          data-testid="seeker-designer-gimbal-section"
        >
          <label class="block">
            <span class="text-2xs text-text-muted">{{
              t("seekerDesigner.maxSlewRate")
            }}</span>
            <input
              v-model.number="store.max_slew_rate_deg_s"
              type="number"
              min="10"
              max="360"
              step="1"
              class="seeker-designer-input mt-1"
              data-testid="seeker-designer-gimbal-slew-rate"
            />
          </label>
          <label class="block">
            <span class="text-2xs text-text-muted">{{
              t("seekerDesigner.dampingRatio")
            }}</span>
            <input
              v-model.number="store.damping_ratio"
              type="number"
              min="0"
              max="2"
              step="0.05"
              class="seeker-designer-input mt-1"
              data-testid="seeker-designer-gimbal-damping"
            />
          </label>
          <!-- J-R7.CH8.4 — gimbal TRAVEL ENVELOPE: the live acquisition gate -->
          <label class="block">
            <span class="text-2xs text-text-muted">{{
              t("seekerDesigner.azTravelLimit")
            }}</span>
            <input
              v-model.number="store.gimbal_az_limit_deg"
              type="number"
              min="1"
              max="180"
              step="1"
              class="seeker-designer-input mt-1"
              data-testid="seeker-designer-gimbal-az-limit"
            />
          </label>
          <label class="block">
            <span class="text-2xs text-text-muted">{{
              t("seekerDesigner.elTravelLimit")
            }}</span>
            <input
              v-model.number="store.gimbal_el_limit_deg"
              type="number"
              min="1"
              max="90"
              step="1"
              class="seeker-designer-input mt-1"
              data-testid="seeker-designer-gimbal-el-limit"
            />
          </label>
        </div>
      </fieldset>

      <!-- ── Smoke / countermeasure obscuration (J-R7.CH8.5) ──────────── -->
      <fieldset class="seeker-designer-section">
        <legend class="seeker-designer-legend">
          {{ t("seekerDesigner.smokeScreens") }}
        </legend>
        <p class="text-2xs text-text-muted">
          {{ t("seekerDesigner.smokeBlurb") }}
        </p>
        <div
          v-for="(screen, i) in store.smoke_screens"
          :key="i"
          class="seeker-smoke-card"
          :data-testid="`seeker-designer-smoke-screen-${i}`"
        >
          <label class="block">
            <span class="text-2xs text-text-muted">{{
              t("seekerDesigner.obscurant")
            }}</span>
            <select
              v-model="screen.kind"
              class="seeker-designer-input mt-1"
              :data-testid="`seeker-designer-smoke-kind-${i}`"
            >
              <option value="CS">CS</option>
              <option value="WhitePhosphorus">
                {{ t("seekerDesigner.obscWhitePhosphorus") }}
              </option>
              <option value="HC">HC</option>
              <option value="DieselFog">
                {{ t("seekerDesigner.obscDieselFog") }}
              </option>
            </select>
          </label>
          <label class="block">
            <span class="text-2xs text-text-muted">{{
              t("seekerDesigner.density")
            }}</span>
            <input
              v-model.number="screen.initial_density_kg_m3"
              type="number"
              min="0.01"
              max="100"
              step="0.1"
              class="seeker-designer-input mt-1"
              :data-testid="`seeker-designer-smoke-density-${i}`"
            />
          </label>
          <label class="block">
            <span class="text-2xs text-text-muted">{{
              t("seekerDesigner.maxRadius")
            }}</span>
            <input
              v-model.number="screen.max_radius_m"
              type="number"
              min="1"
              max="10000"
              step="5"
              class="seeker-designer-input mt-1"
              :data-testid="`seeker-designer-smoke-radius-${i}`"
            />
          </label>
          <label class="block [grid-column:1/-1]">
            <span class="text-2xs text-text-muted">{{
              t("seekerDesigner.positionNED")
            }}</span>
            <div class="seeker-axis-grid">
              <input
                v-for="axis in [0, 1, 2]"
                :key="axis"
                v-model.number="screen.deploy_position_ned[axis]"
                type="number"
                step="10"
                class="seeker-designer-input"
                :data-testid="`seeker-designer-smoke-pos-${i}-${axis}`"
              />
            </div>
          </label>
          <button
            type="button"
            class="self-end rounded-md border border-amber-500/40 px-2 py-1 text-2xs text-amber-300 hover:bg-amber-500/10"
            :data-testid="`seeker-designer-smoke-remove-${i}`"
            @click="store.removeSmokeScreen(i)"
          >
            {{ t("seekerDesigner.remove") }}
          </button>
        </div>
        <button
          type="button"
          class="rounded-md border border-accent/40 bg-accent/5 px-3 py-1.5 text-2xs text-accent transition-colors hover:bg-accent/10"
          data-testid="seeker-designer-smoke-add"
          @click="store.addSmokeScreen()"
        >
          {{ t("seekerDesigner.deploySmoke") }}
        </button>
        <label v-if="store.smoke_screens.length > 0" class="block">
          <span class="text-2xs text-text-muted">{{
            t("seekerDesigner.lockTransmittance")
          }}</span>
          <input
            v-model.number="store.low_transmittance_threshold"
            type="number"
            min="0.001"
            max="1"
            step="0.01"
            class="seeker-designer-input mt-1 max-w-xs"
            data-testid="seeker-designer-smoke-threshold"
          />
        </label>
      </fieldset>

      <!-- ── Detection environment & LOS noise (J-OOSC) ──────────────── -->
      <fieldset class="seeker-designer-section">
        <legend class="seeker-designer-legend">
          {{ t("seekerDesigner.detectionEnvConfig") }}
        </legend>
        <p class="text-2xs text-text-muted">
          {{ t("seekerDesigner.detectionEnvBlurb") }}
        </p>

        <!-- Countermeasure / jamming — all kinds -->
        <label class="flex items-center gap-2 text-2xs">
          <input
            v-model="store.countermeasure"
            type="checkbox"
            class="h-3.5 w-3.5 rounded border-line bg-graphite-panel accent-accent"
            data-testid="seeker-designer-countermeasure"
          />
          <span class="text-text-secondary">{{
            t("seekerDesigner.countermeasureActive")
          }}</span>
        </label>

        <!-- Illuminator — RFSemiActive only -->
        <label
          v-if="store.kind === 'RFSemiActive'"
          class="flex items-center gap-2 text-2xs"
          data-testid="seeker-designer-illuminator-section"
        >
          <input
            v-model="store.illuminator_on"
            type="checkbox"
            class="h-3.5 w-3.5 rounded border-line bg-graphite-panel accent-accent"
            data-testid="seeker-designer-illuminator"
          />
          <span class="text-text-secondary">{{
            t("seekerDesigner.illuminatorOn")
          }}</span>
        </label>

        <!-- Daylight zenith gate — Optical / Multispectral passive seekers -->
        <label
          v-if="store.kind === 'Optical' || store.kind === 'Multispectral'"
          class="block"
          data-testid="seeker-designer-daylight-section"
        >
          <span class="text-2xs text-text-muted">{{
            t("seekerDesigner.daylightZenithGate")
          }}</span>
          <input
            v-model.number="store.daylight_zenith_max_deg"
            type="number"
            min="0"
            max="180"
            step="1"
            class="seeker-designer-input mt-1 max-w-xs"
            data-testid="seeker-designer-daylight-zenith"
          />
        </label>

        <!-- LOS-noise sigmas (advanced; rad) -->
        <div class="seeker-designer-grid">
          <label class="block">
            <span class="text-2xs text-text-muted">{{
              t("seekerDesigner.arwSigma")
            }}</span>
            <input
              v-model.number="store.arw_sigma_rad"
              type="number"
              min="0"
              max="0.1"
              step="0.0001"
              class="seeker-designer-input mt-1"
              data-testid="seeker-designer-arw-sigma"
            />
          </label>
          <label class="block">
            <span class="text-2xs text-text-muted">{{
              t("seekerDesigner.biasSigma")
            }}</span>
            <input
              v-model.number="store.bias_sigma_rad"
              type="number"
              min="0"
              max="0.1"
              step="0.0001"
              class="seeker-designer-input mt-1"
              data-testid="seeker-designer-bias-sigma"
            />
          </label>
        </div>
      </fieldset>

      <!-- ── Acceptance Banner ──────────────────────────────────────── -->
      <div
        data-testid="seeker-designer-validation"
        class="rounded-md border px-3 py-2 text-2xs"
        :class="
          isValid
            ? 'border-accent/40 bg-accent/10 text-accent'
            : 'border-amber-500/40 bg-amber-500/10 text-amber-300'
        "
      >
        <template v-if="isValid">
          <span class="font-display font-medium">{{
            t("seekerDesigner.validConsistent")
          }}</span>
          <span class="ml-2 text-text-muted">{{
            t("seekerDesigner.validReady")
          }}</span>
        </template>
        <template v-else>
          <span class="font-display font-medium">{{
            t("seekerDesigner.validIssues", { n: validationErrors.length })
          }}</span>
          <ul class="mt-1 list-inside list-disc space-y-0.5">
            <li
              v-for="(err, idx) in validationErrors"
              :key="idx"
              data-testid="seeker-designer-validation-item"
            >
              {{ err }}
            </li>
          </ul>
        </template>
      </div>

      <!-- ── JSON Preview (collapsible) ─────────────────────────────── -->
      <details
        class="rounded-md border border-line bg-graphite-deeper/40 p-3 text-2xs"
      >
        <summary
          class="cursor-pointer text-text-secondary hover:text-text-primary"
        >
          {{ t("seekerDesigner.jsonPreview") }}
        </summary>
        <pre
          data-testid="seeker-designer-json-preview"
          class="mt-2 max-h-56 overflow-auto rounded bg-graphite-panel p-2 font-mono text-[11px] leading-snug tabular-nums text-text-secondary"
          >{{ jsonPayload }}</pre
        >
      </details>
    </div>
  </section>
</template>

<style scoped>
.seeker-designer-pane {
  overflow: hidden;
  border: 1px solid rgb(79 184 214 / 0.18);
  border-radius: 8px;
  background:
    linear-gradient(180deg, rgb(35 35 38 / 0.5), rgb(8 9 10 / 0.76)), #08090a;
  box-shadow:
    inset 0 1px 0 rgb(255 255 255 / 0.04),
    0 12px 34px rgb(0 0 0 / 0.22);
}

.seeker-designer-header {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto;
  gap: 0.75rem;
  align-items: center;
  padding: 0.8rem 0.9rem;
  border-bottom: 1px solid rgb(255 255 255 / 0.07);
  background:
    linear-gradient(135deg, rgb(79 184 214 / 0.11), transparent 44%),
    linear-gradient(180deg, rgb(15 16 17 / 0.9), rgb(1 1 2 / 0.55));
}

.seeker-designer-header__icon {
  display: grid;
  width: 2rem;
  height: 2rem;
  place-items: center;
  border: 1px solid rgb(79 184 214 / 0.28);
  border-radius: 6px;
  color: #7ac9df;
  background: rgb(15 31 37 / 0.76);
}

.seeker-designer-eyebrow {
  color: #8f98a6;
  font-size: 0.625rem;
  line-height: 0.82rem;
  text-transform: uppercase;
  letter-spacing: 0;
}

.seeker-designer-status {
  display: grid;
  grid-template-columns: repeat(3, minmax(3.2rem, auto));
  gap: 0.4rem;
  margin: 0;
}

.seeker-designer-status div {
  min-width: 3.2rem;
  padding: 0.36rem 0.5rem;
  border: 1px solid rgb(255 255 255 / 0.07);
  border-radius: 6px;
  background: rgb(1 1 2 / 0.48);
}

.seeker-designer-status dt {
  color: #8f98a6;
  font-size: 0.6rem;
  line-height: 0.75rem;
  text-transform: uppercase;
  letter-spacing: 0;
}

.seeker-designer-status dd {
  margin: 0.05rem 0 0;
  color: #f7f8f8;
  font-family: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.72rem;
  line-height: 0.95rem;
  font-variant-numeric: tabular-nums;
}

.seeker-designer-reset {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 0;
  height: 2rem;
  gap: 0.35rem;
  padding: 0 0.65rem;
  border: 1px solid rgb(255 255 255 / 0.1);
  border-radius: 6px;
  color: #c2c9d8;
  background: rgb(15 16 17 / 0.74);
  font-size: 0.6875rem;
  transition:
    background-color 180ms ease,
    border-color 180ms ease,
    color 180ms ease;
}

.seeker-designer-reset:hover {
  border-color: rgb(79 184 214 / 0.45);
  color: #f7f8f8;
  background: rgb(35 35 38 / 0.82);
}

.seeker-designer-body {
  display: grid;
  gap: 0.75rem;
  padding: 0.85rem;
}

.seeker-designer-section {
  position: relative;
  display: grid;
  gap: 0.72rem;
  min-width: 0;
  padding: 0.9rem 0.95rem;
  overflow: hidden;
  border: 1px solid rgb(255 255 255 / 0.08);
  border-radius: 8px;
  background:
    linear-gradient(180deg, rgb(15 16 17 / 0.7), rgb(1 1 2 / 0.28)),
    rgb(8 9 10 / 0.42);
}

.seeker-designer-section::before {
  position: absolute;
  inset: 0 auto 0 0;
  width: 2px;
  background: linear-gradient(180deg, rgb(79 184 214 / 0.55), transparent 72%);
  content: "";
}

.seeker-designer-section--type {
  background:
    linear-gradient(135deg, rgb(79 184 214 / 0.08), transparent 42%),
    linear-gradient(180deg, rgb(15 16 17 / 0.72), rgb(1 1 2 / 0.3));
}

.seeker-designer-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
  min-width: 0;
}

.seeker-designer-legend {
  width: max-content;
  max-width: 100%;
  margin: 0;
  padding: 0;
  color: #a8b0bd;
  font-size: 0.6875rem;
  font-weight: 590;
  line-height: 1rem;
  text-transform: uppercase;
  letter-spacing: 0;
}

.seeker-designer-legend--inline {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
}

.seeker-kind-badge {
  flex: 0 0 auto;
  max-width: 9rem;
  padding: 0.18rem 0.5rem;
  overflow: hidden;
  border: 1px solid rgb(79 184 214 / 0.28);
  border-radius: 6px;
  color: #7ac9df;
  background: rgb(15 31 37 / 0.64);
  font-family: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.625rem;
  text-overflow: ellipsis;
  text-transform: uppercase;
  white-space: nowrap;
}

.seeker-kind-grid,
.seeker-designer-grid,
.seeker-smoke-card {
  display: grid;
  gap: 0.65rem;
  min-width: 0;
}

.seeker-kind-grid {
  grid-template-columns: repeat(auto-fit, minmax(9.2rem, 1fr));
}

.seeker-designer-grid {
  grid-template-columns: repeat(auto-fit, minmax(10rem, 1fr));
}

.seeker-designer-grid--sliders {
  grid-template-columns: repeat(auto-fit, minmax(9.5rem, 1fr));
  align-items: start;
}

.seeker-kind-card {
  display: flex;
  min-width: 0;
  min-height: 4.8rem;
  flex-direction: column;
  align-items: flex-start;
  gap: 0.3rem;
  padding: 0.72rem 0.75rem;
  overflow: hidden;
  border: 1px solid rgb(255 255 255 / 0.09);
  border-radius: 7px;
  color: #c2c9d8;
  background: rgb(15 16 17 / 0.7);
  text-align: left;
  font-size: 0.75rem;
  transition:
    background-color 180ms ease,
    border-color 180ms ease,
    color 180ms ease,
    box-shadow 180ms ease;
}

.seeker-kind-card:hover {
  border-color: rgb(79 184 214 / 0.42);
  color: #f7f8f8;
  background: rgb(28 28 31 / 0.74);
}

.seeker-kind-card.is-selected {
  border-color: rgb(79 184 214 / 0.74);
  color: #f7f8f8;
  background:
    linear-gradient(135deg, rgb(79 184 214 / 0.16), rgb(39 166 68 / 0.05)),
    rgb(15 31 37 / 0.68);
  box-shadow:
    inset 0 1px 0 rgb(255 255 255 / 0.05),
    0 0 0 1px rgb(79 184 214 / 0.08);
}

.seeker-designer-input {
  width: 100%;
  min-height: 2.05rem;
  padding: 0.38rem 0.55rem;
  border: 1px solid rgb(255 255 255 / 0.1);
  border-radius: 6px;
  color: #f7f8f8;
  background: rgb(15 16 17 / 0.76);
  font-family: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.75rem;
  font-variant-numeric: tabular-nums;
  outline: none;
  transition:
    background-color 180ms ease,
    border-color 180ms ease,
    box-shadow 180ms ease;
}

.seeker-designer-input:focus {
  border-color: rgb(79 184 214 / 0.72);
  background: rgb(20 21 22 / 0.9);
  box-shadow: 0 0 0 2px rgb(79 184 214 / 0.12);
}

.seeker-designer-pane input[type="range"] {
  min-height: 1.25rem;
  accent-color: #4fb8d6;
}

.seeker-smoke-card {
  grid-template-columns: repeat(auto-fit, minmax(9rem, 1fr));
  padding: 0.7rem;
  border: 1px solid rgb(255 255 255 / 0.08);
  border-radius: 7px;
  background: rgb(15 16 17 / 0.56);
}

.seeker-axis-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(4.6rem, 1fr));
  gap: 0.5rem;
  margin-top: 0.25rem;
}

@media (max-width: 760px) {
  .seeker-designer-header {
    grid-template-columns: minmax(0, 1fr);
  }

  .seeker-designer-status {
    grid-template-columns: repeat(3, minmax(0, 1fr));
    width: 100%;
  }

  .seeker-designer-reset {
    width: 100%;
  }
}

@media (max-width: 520px) {
  .seeker-designer-body {
    padding: 0.65rem;
  }

  .seeker-designer-section {
    padding: 0.78rem;
  }

  .seeker-kind-grid,
  .seeker-designer-grid,
  .seeker-designer-grid--sliders,
  .seeker-smoke-card {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
