<script setup lang="ts">
/**
 * Stage 3 — GNC Seeker Card — `J-GNC-LIVE-LAB.2.B.8`.
 *
 * Sixth real card on the GNC Live Lab dock. Distinct in shape from
 * Allocation / Sensors:
 *
 *   * **Master toggle first.** A seeker is OPTIONAL — sounding
 *     rockets, ballistic baselines, glide payloads skip it entirely.
 *     The toggle drops the whole config + LOS-noise tree out of the
 *     wire when OFF (Rule #36 — never a fabricated default).
 *   * Once enabled, the card surfaces a single picker (5 kinds —
 *     IR / RFActive / RFSemiActive / Optical / Multispectral, Rule
 *     #84 SSOT mirror of `SeekerKindRequest`), 3 universal scalar
 *     essentials (FOV half-angle / max range / SNR threshold), and
 *     an inner Zarchan Ch.7 sub-toggle (LOS-noise filter + 2
 *     scalars). The post-run analyser shape (smoke screens, gimbal
 *     envelope, daylight gate, ARW/bias, countermeasures) is OUT
 *     of scope — moves to J-GNC-LIVE-LAB.2.B.8.ADV.
 *
 * Wire (slice 2.B.8 extension to `GncFlowView.buildCurrentRequest`):
 *
 *   * `seeker_override` forwards `gnc.seeker.config` ONLY when
 *     `gnc.seeker.enabled === true` AND `gnc.seeker.config != null`.
 *     `target_pose` is the mission card's responsibility (Stage 2);
 *     the server's `_seeker_requires_target` validator rejects with
 *     422 when the operator wires the seeker without a target — the
 *     run-result banner surfaces the validation error inline (Rule
 *     #13 fail-loud).
 *   * `seeker_los_noise` forwards `gnc.seeker.losNoise` independently
 *     of the kind config — set together, validated together.
 *
 * Surfaced via the Advanced `SeekerDesignerPane` collapsible (J-OOSC,
 * 2026-06-23) — all wired through `SeekerOverrideRequest` (each field emitted
 * only when changed from the canonical server default, Rule #20):
 *
 *   * Smoke-screen countermeasure array editor (J-R7.CH8.5)
 *   * Gimbal envelope sliders (J-R7.CH8.4)
 *   * Daylight sun-zenith gate (Optical / Multispectral)
 *   * Countermeasure / illuminator boolean knobs
 *   * Per-seeker ARW / LOS-bias noise overrides (advanced)
 *
 * Out of scope (intentional):
 *
 *   * `sun_zenith_rad` environment hint (expert-only; analyser default).
 *   * Target-pose authoring (lives on Stage 2 / mission card).
 *
 * @req Rule #1 Rule #13 Rule #14 Rule #23 Rule #34 Rule #36 Rule #84 Rule #94
 */
import { computed, defineAsyncComponent, ref } from "vue";
import {
  Activity,
  BookOpen,
  ChevronDown,
  ChevronRight,
  Crosshair,
  Eye,
  Gauge,
  Radio,
  ShieldCheck,
  SlidersHorizontal,
  Target,
} from "lucide-vue-next";

import { deepClone } from "@/lib/deepClone";
import { t } from "@/i18n/useI18n";
import type {
  SeekerKindRequest,
  SeekerLosNoiseRequest,
  SeekerOverrideRequest,
  SeekerReport,
} from "@/api/sim";
import type { SeekerActivationGuard, SeekerSpec } from "@/types/gnc";
import { SEEKER_ACTIVATION_GUARDS_NEEDING_VALUE } from "@/types/gnc";
import { useGncStore } from "@/stores/useGncStore";
import { useGncFieldValidation } from "@/composables/useGncFieldValidation";
import SeekerFovEnvelopeVisualizer from "@/components/gnc/SeekerFovEnvelopeVisualizer.vue";

// J-GNC-LIVE-LAB.SEEKER-EXPERT — embed `SeekerDesignerPane.vue` lazy.
// Rule #23 reuse: the pane is the canonical 11-wire-field + 4-target-
// signature + 3-gimbal authoring surface that Page 3.3b (the legacy
// page we're soft-retiring) uses today. The Card surfaces the 3
// essentials inline for casual operators + reveals the full pane
// under an Advanced collapsible — same `defineAsyncComponent`
// pattern `GncGainSchedulePanel` uses for `Page34bGainSchedule.vue`.
const SeekerDesignerPane = defineAsyncComponent(
  () => import("@/components/wizard/SeekerDesignerPane.vue"),
);

const gnc = useGncStore();

const props = withDefaults(
  defineProps<{
    /** Marks the card as the currently-focused editing surface. */
    active?: boolean;
    /** Locked catalog-reference mode: source/details stay visible; edits freeze. */
    readOnly?: boolean;
    /** Authoritative evidence from the latest current run; never inferred here. */
    runReport?: SeekerReport | null;
  }>(),
  { active: false, readOnly: false, runReport: null },
);

const isReadOnly = computed<boolean>(() => props.readOnly);
const readOnlyControlTitle = computed<string | undefined>(() =>
  isReadOnly.value ? t("gncSeekerCard.readOnlyControl") : undefined,
);

// ── Constants (Rule #84 SSOT mirror of the wire enum) ────────────────

const KINDS: ReadonlyArray<{ id: SeekerKindRequest; label: string }> = [
  { id: "IR", label: "IR" },
  { id: "RFActive", label: "RF active" },
  { id: "RFSemiActive", label: "RF semi-active" },
  { id: "Optical", label: "Optical" },
  { id: "Multispectral", label: "Multispectral" },
] as const;

// Sensible kind defaults — pulled from the Python `SeekerConfig`
// canonical bounds. Operator can override every value via the
// essentials sliders; these only seed the initial pick (Rule #94 —
// never NaN). Mirrors the C++ `SeekerModel::SeekerConfig` defaults
// (datasheet typical for a tactical IR seeker).
const DEFAULT_CONFIG: SeekerOverrideRequest = {
  kind: "IR",
  fov_half_angle_rad: 0.0524, // ≈ 3°
  max_range_m: 5000,
  snr_threshold_db: 10,
};

// Zarchan Ch.7 seeker LOS-noise default. β = 0.8 (Table 7.1 nominal —
// best balance of noise rejection vs lag). σ = 0.5 mrad ≈ datasheet
// typical for a tactical IR seeker. Bias = 0 (no estimator bias on
// boresight by default).
const DEFAULT_LOS_NOISE: SeekerLosNoiseRequest = {
  angle_noise_sigma_mrad: 0.5,
  angle_bias_sigma_mrad: 0,
  filter_beta: 0.8,
};

// UI-side angle clamp on the FOV slider. The server-side validator
// `SeekerConfig._fov_bounds` accepts (0, π/2]; the UI floor at 0.5°
// keeps the slider readable while staying strictly positive.
const MIN_FOV_DEG = 0.5;
const MAX_FOV_DEG = 60;
const MIN_RANGE_KM = 0.1;
const MAX_RANGE_KM = 200;
const MIN_SNR_DB = 0;
const MAX_SNR_DB = 40;
const MIN_NOISE_MRAD = 0;
const MAX_NOISE_MRAD = 10;
const MIN_BETA = 0;
const MAX_BETA = 0.99;

// ── Current state (with default seed if absent) ──────────────────────

const seeker = computed<SeekerSpec | null>(() => gnc.draft.seeker ?? null);

const isEnabled = computed<boolean>(() => seeker.value?.enabled === true);
const hasConfig = computed<boolean>(() => seeker.value?.config != null);

const sourceDisclosureText = computed<string | null>(() => {
  if (!isReadOnly.value) return null;
  if (!isEnabled.value) return t("gncSeekerCard.sourceCatalogNoSeeker");
  if (!hasConfig.value) return t("gncSeekerCard.sourceCatalogPresenceOnly");
  return t("gncSeekerCard.sourceCatalogConfig");
});

const sourceDisclosureDataSource = computed<string>(() => {
  if (!isReadOnly.value) return "draft.seeker";
  if (!isEnabled.value || !hasConfig.value) return "catalog.seekers[]";
  return "catalog.gnc_draft.seeker";
});

const disabledNoteText = computed<string>(() =>
  isReadOnly.value
    ? t("gncSeekerCard.disabledCatalogNote")
    : t("gncSeekerCard.disabledNote"),
);

const readOnlyWireJson = computed<string>(() =>
  JSON.stringify(
    {
      enabled: isEnabled.value,
      config: seeker.value?.config ?? null,
      losNoise: seeker.value?.losNoise ?? null,
    },
    null,
    2,
  ),
);

function ensureSeed(): SeekerSpec {
  // Lazily seed the SeekerSpec the first time the operator interacts.
  // Direct mutation pattern (Rule #31 — never structuredClone on
  // reactive proxies); deepClone only the constant defaults.
  if (gnc.draft.seeker === null || gnc.draft.seeker === undefined) {
    gnc.update({
      seeker: {
        enabled: false,
        config: null,
        losNoise: null,
      },
    });
  }
  return gnc.draft.seeker as SeekerSpec;
}

// ── Master toggle ────────────────────────────────────────────────────

function toggleEnabled(): void {
  if (isReadOnly.value) return;
  const seeded = ensureSeed();
  const next = !seeded.enabled;
  seeded.enabled = next;
  // Seed the config the first time enabled flips ON — operator never
  // sees an empty essentials section (Rule #94 — starting point).
  if (next && seeded.config === null) {
    seeded.config = deepClone(DEFAULT_CONFIG);
  }
}

// ── Kind picker ──────────────────────────────────────────────────────

const currentKind = computed<SeekerKindRequest | null>(
  () => seeker.value?.config?.kind ?? null,
);

function selectKind(kind: SeekerKindRequest): void {
  if (isReadOnly.value) return;
  const seeded = ensureSeed();
  if (seeded.config === null) {
    seeded.config = { ...deepClone(DEFAULT_CONFIG), kind };
  } else {
    seeded.config.kind = kind;
  }
}

// ── Activation policy (uncage: LOBL 'immediate' vs LOAL) ─────────────
// Reuses the GuidanceGuard primitive + adds 'range_to_go_below' (valid for the
// seeker — its tick has slant range to target). Mirrors the guard picker in
// GncGuidanceCard. The runner ANDs `armed` with the physical FOV/range/SNR gates.
const SEEKER_GUARD_OPTIONS: ReadonlyArray<{
  id: SeekerActivationGuard;
  labelKey: string;
}> = [
  { id: "immediate", labelKey: "gncSeekerCard.guardImmediate" },
  { id: "time_since_start", labelKey: "gncGuidanceCard.guardTimeSinceStart" },
  {
    id: "time_since_ignition",
    labelKey: "gncGuidanceCard.guardTimeSinceIgnition",
  },
  { id: "altitude_above", labelKey: "gncGuidanceCard.guardAltitudeAbove" },
  { id: "altitude_below", labelKey: "gncGuidanceCard.guardAltitudeBelow" },
  { id: "velocity_above", labelKey: "gncGuidanceCard.guardVelocityAbove" },
  { id: "velocity_below", labelKey: "gncGuidanceCard.guardVelocityBelow" },
  { id: "burnout", labelKey: "gncGuidanceCard.guardBurnout" },
  {
    id: "flight_phase_reached",
    labelKey: "gncGuidanceCard.guardFlightPhaseReached",
  },
  { id: "range_to_go_below", labelKey: "gncSeekerCard.guardRangeToGoBelow" },
  { id: "manual", labelKey: "gncGuidanceCard.guardManual" },
];

const activationGuard = computed<SeekerActivationGuard>(
  () =>
    (seeker.value?.config?.activation_guard as SeekerActivationGuard) ??
    "immediate",
);
const activationGuardValue = computed<number | null>(
  () => seeker.value?.config?.activation_guard_value ?? null,
);
const activationGuardNeedsValue = computed<boolean>(() =>
  SEEKER_ACTIVATION_GUARDS_NEEDING_VALUE.has(activationGuard.value),
);

function setActivationGuard(g: SeekerActivationGuard): void {
  if (isReadOnly.value) return;
  const cfg = ensureConfig();
  cfg.activation_guard = g;
  // Drop a stale threshold when switching to a no-threshold guard.
  if (!SEEKER_ACTIVATION_GUARDS_NEEDING_VALUE.has(g))
    cfg.activation_guard_value = null;
}

function setActivationGuardValue(raw: string): void {
  if (isReadOnly.value) return;
  const num = raw.trim() === "" ? null : Number(raw);
  ensureConfig().activation_guard_value =
    num !== null && Number.isFinite(num) ? num : null;
}

// H8 (Rule #13 + #94): validation for the activation guard threshold.
const activationGuardValueValid = useGncFieldValidation(
  () => activationGuardValue.value ?? NaN,
  { min: 0 },
);

// ── Essentials (FOV deg / max range km / SNR dB) ─────────────────────

function ensureConfig(): SeekerOverrideRequest {
  const seeded = ensureSeed();
  if (seeded.config === null) seeded.config = deepClone(DEFAULT_CONFIG);
  return seeded.config;
}

const fovDeg = computed<number>(() => {
  const rad = seeker.value?.config?.fov_half_angle_rad;
  if (typeof rad !== "number" || !isFinite(rad)) return MIN_FOV_DEG;
  return rad * (180 / Math.PI);
});

function updateFovDeg(value: number): void {
  if (isReadOnly.value) return;
  const clamped = Math.max(MIN_FOV_DEG, Math.min(MAX_FOV_DEG, value));
  ensureConfig().fov_half_angle_rad = clamped * (Math.PI / 180);
}

const maxRangeKm = computed<number>(() => {
  const m = seeker.value?.config?.max_range_m;
  if (typeof m !== "number" || !isFinite(m)) return MIN_RANGE_KM;
  return m / 1000;
});

function updateMaxRangeKm(value: number): void {
  if (isReadOnly.value) return;
  const clamped = Math.max(MIN_RANGE_KM, Math.min(MAX_RANGE_KM, value));
  ensureConfig().max_range_m = clamped * 1000;
}

const snrThresholdDb = computed<number>(
  () => seeker.value?.config?.snr_threshold_db ?? MIN_SNR_DB,
);

function updateSnrThresholdDb(value: number): void {
  if (isReadOnly.value) return;
  ensureConfig().snr_threshold_db = Math.max(
    MIN_SNR_DB,
    Math.min(MAX_SNR_DB, value),
  );
}

// ── LOS-noise sub-toggle (Zarchan Ch.7) ──────────────────────────────

const losNoiseEnabled = computed<boolean>(() => seeker.value?.losNoise != null);

function toggleLosNoise(): void {
  if (isReadOnly.value) return;
  const seeded = ensureSeed();
  if (seeded.losNoise === null || seeded.losNoise === undefined) {
    seeded.losNoise = deepClone(DEFAULT_LOS_NOISE);
  } else {
    seeded.losNoise = null;
  }
}

const angleNoiseSigmaMrad = computed<number>(
  () =>
    seeker.value?.losNoise?.angle_noise_sigma_mrad ??
    DEFAULT_LOS_NOISE.angle_noise_sigma_mrad,
);

function updateAngleNoiseSigmaMrad(value: number): void {
  if (isReadOnly.value) return;
  const seeded = ensureSeed();
  if (seeded.losNoise === null || seeded.losNoise === undefined) return;
  seeded.losNoise.angle_noise_sigma_mrad = Math.max(
    MIN_NOISE_MRAD,
    Math.min(MAX_NOISE_MRAD, value),
  );
}

const filterBeta = computed<number>(
  () =>
    seeker.value?.losNoise?.filter_beta ?? DEFAULT_LOS_NOISE.filter_beta ?? 0.8,
);

function updateFilterBeta(value: number): void {
  if (isReadOnly.value) return;
  const seeded = ensureSeed();
  if (seeded.losNoise === null || seeded.losNoise === undefined) return;
  seeded.losNoise.filter_beta = Math.max(MIN_BETA, Math.min(MAX_BETA, value));
}

// ── Summary (Rule #36 honest) ────────────────────────────────────────

const summaryText = computed<string>(() => {
  if (!isEnabled.value) return t("gncSeekerCard.summaryDisabled");
  if (!hasConfig.value) return t("gncSeekerCard.summaryPresenceOnly");
  const kind = currentKind.value ?? "?";
  const fov = fovDeg.value.toFixed(1);
  const range = maxRangeKm.value.toFixed(1);
  return `${kind} · ${fov}° · ${range} km`;
});

const statusText = computed<string>(() => {
  if (!isEnabled.value) {
    return isReadOnly.value
      ? t("gncSeekerCard.stateOffCatalog")
      : t("gncSeekerCard.stateOff");
  }
  if (!hasConfig.value) {
    return isReadOnly.value
      ? t("gncSeekerCard.statePresenceOnlyCatalog")
      : t("gncSeekerCard.statePresenceOnly");
  }
  return isReadOnly.value
    ? t("gncSeekerCard.stateOnCatalog", { summary: summaryText.value })
    : t("gncSeekerCard.stateOn", { summary: summaryText.value });
});

const toggleActionText = computed<string>(() => {
  if (isReadOnly.value) return t("gncSeekerCard.readOnlyBadge");
  return isEnabled.value
    ? t("gncSeekerCard.disableAction")
    : t("gncSeekerCard.enableAction");
});

// ── J-GNC-LIVE-LAB.SEEKER-EXPERT — Advanced (SeekerDesignerPane) ─────
//
// The 3 essentials above (kind chip + FOV + max range + SNR threshold +
// LOS noise) cover the casual operator. The Advanced collapsible
// embeds the full SeekerDesignerPane — 11 wire-side fields + 4 target-
// signature + 3 gimbal envelope (target presets, boresight az/el,
// min_range_m, snr_saturation_db, reference_range_m, gimbal limits).
// Rule #94 progressive disclosure — collapsed by default so the heavy
// pane only loads when the operator wants the expert depth.
//
// Wire: the pane takes `initialOverride` on mount + emits
// `update:seekerConfig` on every internal change. The Card converts
// the emit into a `gnc.update({seeker:{config: payload}})` write so
// the run wire sees the full payload (Rule #14 schema parity — wire
// shape is the same `SeekerOverrideRequest` the existing essentials
// edit).

const advancedOpen = ref<boolean>(false);
const initialOverrideForPane = computed<SeekerOverrideRequest | null>(
  () => seeker.value?.config ?? null,
);

function onPaneUpdate(payload: SeekerOverrideRequest): void {
  if (isReadOnly.value) return;
  // The pane authors the full payload; we merge it through ensureConfig
  // so the Card's seed-on-first-touch semantics stay consistent (Rule
  // #20 bit-exact — pre-EXPERT runs that never opened the pane see
  // identical writes).
  const slot = ensureConfig();
  Object.assign(slot, payload);
}
</script>

<template>
  <section
    class="overflow-hidden rounded-lg border border-line bg-graphite-surface/95 shadow-[0_0_0_1px_rgba(255,255,255,0.02)] transition-colors"
    :class="{
      'border-accent/50 shadow-[0_0_0_1px_rgba(85,199,223,0.12)]': active,
    }"
    :data-card="'seeker'"
    :data-active-edge="active ? 'true' : 'false'"
  >
    <!-- ── Header ─────────────────────────────────────────────────── -->
    <header class="border-b border-line/70 bg-graphite-deeper/35 px-4 py-3">
      <div class="flex flex-wrap items-start justify-between gap-3">
        <div class="flex min-w-0 items-start gap-3">
          <span
            class="grid h-9 w-9 shrink-0 place-items-center rounded-md border border-accent/30 bg-accent/10 text-accent"
            aria-hidden="true"
          >
            <Target :size="17" :stroke-width="1.7" />
          </span>
          <div class="min-w-0">
            <div class="flex flex-wrap items-center gap-2">
              <h3 class="font-display text-sm font-medium text-text-primary">
                {{ t("gncSeekerCard.title") }}
              </h3>
              <span
                class="inline-flex items-center gap-1 rounded border border-line bg-graphite-panel px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wide text-text-muted"
              >
                <Activity :size="10" :stroke-width="1.8" aria-hidden="true" />
                {{ t("gncSeekerCard.statusLiveWire") }}
              </span>
            </div>
            <p class="mt-1 max-w-2xl text-3xs leading-relaxed text-text-muted">
              {{ t("gncSeekerCard.enableHelp") }}
            </p>
          </div>
        </div>
        <div class="flex shrink-0 flex-wrap items-center justify-end gap-1.5">
          <span
            class="inline-flex items-center gap-1 rounded border px-2 py-1 font-mono text-3xs font-semibold uppercase tracking-wide"
            :class="
              isEnabled
                ? 'border-accent/60 bg-accent/10 text-accent'
                : 'border-warning/60 bg-warning/10 text-warning'
            "
            data-state="summary"
            :data-seeker-status="isEnabled ? 'on' : 'off'"
          >
            <Crosshair :size="11" :stroke-width="1.7" aria-hidden="true" />
            {{ statusText }}
          </span>
          <button
            type="button"
            class="inline-flex h-7 items-center gap-1.5 rounded-md border px-2.5 text-3xs font-medium transition-colors"
            :class="
              isEnabled
                ? 'border-accent/70 bg-accent/10 text-accent'
                : isReadOnly
                  ? 'border-line bg-graphite-panel text-text-secondary'
                  : 'border-line bg-graphite-panel text-text-secondary hover:border-accent/60 hover:text-accent'
            "
            :disabled="isReadOnly"
            :title="readOnlyControlTitle"
            :data-action="'toggle-enabled'"
            :data-enabled="isEnabled ? 'true' : 'false'"
            @click="toggleEnabled"
          >
            <ShieldCheck
              v-if="isEnabled"
              :size="12"
              :stroke-width="1.7"
              aria-hidden="true"
            />
            <Eye v-else :size="12" :stroke-width="1.7" aria-hidden="true" />
            {{ toggleActionText }}
          </button>
        </div>
      </div>
    </header>

    <!-- ── Master toggle (always visible) ─────────────────────────── -->
    <div class="sr-only" data-section="enable" aria-hidden="true" />

    <div
      v-if="sourceDisclosureText"
      class="m-4 mb-0 rounded-md border border-accent/35 bg-accent/10 p-3"
      data-rule88-source="seeker-state"
      :data-source="sourceDisclosureDataSource"
    >
      <div class="flex items-start gap-2">
        <span
          class="mt-0.5 grid h-6 w-6 shrink-0 place-items-center rounded border border-accent/30 bg-graphite-panel text-accent"
          aria-hidden="true"
        >
          <BookOpen :size="13" :stroke-width="1.7" />
        </span>
        <div class="min-w-0">
          <div
            class="font-mono text-[10px] uppercase tracking-wide text-accent"
          >
            {{ t("gncSeekerCard.sourceLabel") }}
          </div>
          <p class="mt-1 text-3xs leading-relaxed text-text-secondary">
            {{ sourceDisclosureText }}
          </p>
        </div>
      </div>
    </div>

    <!-- ── Disabled note (Rule #94 — honest about what doesn't reach the run) -->
    <div
      v-if="!isEnabled"
      class="m-4 rounded-md border border-line bg-graphite-deeper/45 p-3"
      data-state="disabled-note"
    >
      <div class="flex items-start gap-2">
        <span
          class="mt-0.5 grid h-6 w-6 shrink-0 place-items-center rounded border border-line bg-graphite-panel text-text-muted"
          aria-hidden="true"
        >
          <Eye :size="13" :stroke-width="1.7" />
        </span>
        <p class="min-w-0 text-3xs leading-relaxed text-text-tertiary">
          {{ disabledNoteText }}
        </p>
      </div>
    </div>

    <div v-if="!isEnabled || !hasConfig" class="m-4">
      <SeekerFovEnvelopeVisualizer
        :enabled="isEnabled"
        :config="seeker?.config ?? null"
        :read-only="isReadOnly"
        :run-report="runReport"
      />
    </div>

    <!-- ── Kind picker + essentials (visible only when enabled) ──── -->
    <template v-if="isEnabled">
      <div class="space-y-3 p-4">
        <div
          v-if="!hasConfig"
          class="rounded-md border border-warning/35 bg-warning/10 p-3"
          data-state="presence-only-note"
        >
          <div class="flex items-start gap-2">
            <span
              class="mt-0.5 grid h-6 w-6 shrink-0 place-items-center rounded border border-warning/40 bg-graphite-panel text-warning"
              aria-hidden="true"
            >
              <Eye :size="13" :stroke-width="1.7" />
            </span>
            <p class="min-w-0 text-3xs leading-relaxed text-warning">
              {{ t("gncSeekerCard.presenceOnlyNote") }}
            </p>
          </div>
        </div>
        <template v-else>
          <div
            class="rounded-md border border-line bg-graphite-deeper/30 p-3"
            data-section="kind"
          >
            <div class="mb-2 flex items-center justify-between gap-2">
              <div class="flex min-w-0 items-center gap-2">
                <Radio
                  class="shrink-0 text-text-muted"
                  :size="13"
                  :stroke-width="1.7"
                  aria-hidden="true"
                />
                <p
                  class="min-w-0 text-3xs uppercase tracking-wide text-text-muted"
                >
                  {{ t("gncSeekerCard.kindHelp") }}
                </p>
              </div>
              <span
                class="shrink-0 rounded border border-accent/30 bg-accent/10 px-1.5 py-0.5 font-mono text-[10px] uppercase text-accent"
              >
                {{ currentKind ?? "—" }}
              </span>
            </div>
            <div
              class="grid grid-cols-[repeat(auto-fit,minmax(6.25rem,1fr))] gap-1.5"
            >
              <button
                v-for="chip in KINDS"
                :key="chip.id"
                type="button"
                class="min-h-8 rounded-md border bg-graphite-panel px-2 py-1 text-center text-3xs leading-tight text-text-secondary transition-colors hover:border-accent hover:text-accent"
                :class="
                  currentKind === chip.id
                    ? 'border-accent bg-accent/10 text-accent'
                    : 'border-line'
                "
                :data-chip="chip.id"
                :disabled="isReadOnly"
                :title="readOnlyControlTitle"
                @click="selectKind(chip.id)"
              >
                {{ chip.label }}
              </button>
            </div>
          </div>

          <!-- ── Activation policy (uncage: LOBL vs LOAL) ──── -->
          <div
            class="rounded-md border border-line bg-graphite-deeper/30 p-3"
            data-section="activation"
          >
            <div class="mb-2 flex items-start gap-2">
              <Activity
                class="mt-0.5 shrink-0 text-text-muted"
                :size="13"
                :stroke-width="1.7"
                aria-hidden="true"
              />
              <p class="min-w-0 text-3xs leading-relaxed text-text-muted">
                {{ t("gncSeekerCard.activationHelp") }}
              </p>
            </div>
            <div class="grid grid-cols-1 gap-2" data-field-row="activation">
              <label class="self-center text-3xs text-text-muted">
                {{ t("gncSeekerCard.activationLabel") }}
              </label>
              <select
                class="w-full min-w-0 rounded-md border border-line bg-graphite-panel px-2 py-1.5 text-xs text-text-primary outline-none transition-colors focus:border-accent"
                :value="activationGuard"
                data-field="activation-guard"
                :disabled="isReadOnly"
                :title="readOnlyControlTitle"
                @change="
                  setActivationGuard(
                    ($event.target as HTMLSelectElement)
                      .value as SeekerActivationGuard,
                  )
                "
              >
                <option
                  v-for="g in SEEKER_GUARD_OPTIONS"
                  :key="g.id"
                  :value="g.id"
                >
                  {{ t(g.labelKey) }}
                </option>
              </select>
              <input
                v-if="activationGuardNeedsValue"
                type="number"
                class="w-full min-w-0 rounded-md border border-line bg-graphite-panel px-2 py-1.5 text-xs text-text-primary outline-none transition-colors focus:border-accent"
                :value="activationGuardValue ?? ''"
                data-field="activation-guard-value"
                :disabled="isReadOnly"
                :title="readOnlyControlTitle"
                :placeholder="t('gncSeekerCard.activationThreshold')"
                :aria-invalid="activationGuardValueValid.ariaInvalid"
                :aria-errormessage="
                  activationGuardNeedsValue &&
                  activationGuardValueValid.errorMessage
                    ? 'seeker-guard-val-error'
                    : undefined
                "
                @input="
                  setActivationGuardValue(
                    ($event.target as HTMLInputElement).value,
                  )
                "
              />
              <span
                v-else
                class="rounded-md border border-line/70 bg-graphite-panel px-2 py-1.5 font-mono text-3xs text-text-tertiary"
              >
                {{ t("gncSeekerCard.armed") }}
              </span>
              <p
                v-if="
                  activationGuardNeedsValue &&
                  activationGuardValueValid.errorMessage
                "
                :id="'seeker-guard-val-error'"
                class="[grid-column:1/-1] text-3xs text-danger"
                role="alert"
                data-error="seeker-guard-value"
              >
                {{ activationGuardValueValid.errorMessage }}
              </p>
            </div>
          </div>

          <div
            class="space-y-2 rounded-md border border-line bg-graphite-deeper/30 p-3"
            data-section="essentials"
          >
            <div class="flex items-center justify-between gap-2">
              <div class="flex min-w-0 items-center gap-2">
                <Gauge
                  class="shrink-0 text-text-muted"
                  :size="13"
                  :stroke-width="1.7"
                  aria-hidden="true"
                />
                <p
                  class="min-w-0 text-3xs uppercase tracking-wide text-text-muted"
                >
                  {{ t("gncSeekerCard.essentialsTitle") }}
                </p>
              </div>
              <span
                class="font-mono text-[10px] uppercase tracking-wide text-text-tertiary"
              >
                {{ fovDeg.toFixed(1) }}° · {{ maxRangeKm.toFixed(1) }} km
              </span>
            </div>
            <!-- FOV half-angle (deg) -->
            <div
              class="grid grid-cols-[minmax(5.75rem,7.25rem)_minmax(5rem,1fr)_minmax(3.75rem,4.75rem)] items-center gap-1.5"
              data-field-row="fov"
            >
              <label class="min-w-0 text-3xs text-text-muted">
                {{ t("gncSeekerCard.fovLabel") }}
              </label>
              <input
                type="range"
                :min="MIN_FOV_DEG"
                :max="MAX_FOV_DEG"
                step="0.5"
                :value="fovDeg"
                data-field="fov-deg"
                class="min-w-0 accent-accent"
                :disabled="isReadOnly"
                :title="readOnlyControlTitle"
                @input="
                  (ev) =>
                    updateFovDeg(Number((ev.target as HTMLInputElement).value))
                "
              />
              <span
                class="min-w-0 text-right font-mono text-3xs tabular-nums text-text-tertiary"
              >
                {{ fovDeg.toFixed(1) }}°
              </span>
            </div>

            <!-- Max range (km) -->
            <div
              class="grid grid-cols-[minmax(5.75rem,7.25rem)_minmax(5rem,1fr)_minmax(3.75rem,4.75rem)] items-center gap-1.5"
              data-field-row="max-range"
            >
              <label class="min-w-0 text-3xs text-text-muted">
                {{ t("gncSeekerCard.maxRangeLabel") }}
              </label>
              <input
                type="range"
                :min="MIN_RANGE_KM"
                :max="MAX_RANGE_KM"
                step="0.5"
                :value="maxRangeKm"
                data-field="max-range-km"
                class="min-w-0 accent-accent"
                :disabled="isReadOnly"
                :title="readOnlyControlTitle"
                @input="
                  (ev) =>
                    updateMaxRangeKm(
                      Number((ev.target as HTMLInputElement).value),
                    )
                "
              />
              <span
                class="min-w-0 text-right font-mono text-3xs tabular-nums text-text-tertiary"
              >
                {{ maxRangeKm.toFixed(1) }} km
              </span>
            </div>

            <!-- SNR threshold (dB) -->
            <div
              class="grid grid-cols-[minmax(5.75rem,7.25rem)_minmax(5rem,1fr)_minmax(3.75rem,4.75rem)] items-center gap-1.5"
              data-field-row="snr-threshold"
            >
              <label class="min-w-0 text-3xs text-text-muted">
                {{ t("gncSeekerCard.snrThresholdLabel") }}
              </label>
              <input
                type="range"
                :min="MIN_SNR_DB"
                :max="MAX_SNR_DB"
                step="1"
                :value="snrThresholdDb"
                data-field="snr-threshold-db"
                class="min-w-0 accent-accent"
                :disabled="isReadOnly"
                :title="readOnlyControlTitle"
                @input="
                  (ev) =>
                    updateSnrThresholdDb(
                      Number((ev.target as HTMLInputElement).value),
                    )
                "
              />
              <span
                class="min-w-0 text-right font-mono text-3xs tabular-nums text-text-tertiary"
              >
                {{ snrThresholdDb.toFixed(0) }} dB
              </span>
            </div>
          </div>

          <SeekerFovEnvelopeVisualizer
            :enabled="isEnabled"
            :config="seeker?.config ?? null"
            :read-only="isReadOnly"
            :run-report="runReport"
          />

          <!-- ── LOS-noise sub-toggle (Zarchan Ch.7) ─────────────────── -->
          <div
            class="rounded-md border border-line bg-graphite-deeper/30 p-3"
            data-section="los-noise"
          >
            <div class="flex flex-wrap items-start justify-between gap-2">
              <div class="flex min-w-0 items-start gap-2">
                <SlidersHorizontal
                  class="mt-0.5 shrink-0 text-text-muted"
                  :size="13"
                  :stroke-width="1.7"
                  aria-hidden="true"
                />
                <label class="min-w-0 text-3xs leading-relaxed text-text-muted">
                  {{ t("gncSeekerCard.losNoiseHelp") }}
                </label>
              </div>
              <button
                type="button"
                class="inline-flex h-6 items-center rounded-md border px-2 text-3xs font-medium transition-colors"
                :class="
                  losNoiseEnabled
                    ? 'border-accent/70 bg-accent/10 text-accent'
                    : 'border-line bg-graphite-panel text-text-secondary hover:border-accent/60 hover:text-accent'
                "
                :data-action="'toggle-los-noise'"
                :data-enabled="losNoiseEnabled ? 'true' : 'false'"
                :disabled="isReadOnly"
                :title="readOnlyControlTitle"
                @click="toggleLosNoise"
              >
                {{
                  losNoiseEnabled
                    ? t("gncSeekerCard.losOn")
                    : t("gncSeekerCard.losOff")
                }}
              </button>
            </div>

            <template v-if="losNoiseEnabled">
              <div class="mt-3 space-y-2">
                <!-- Angle noise sigma (mrad) -->
                <div
                  class="grid grid-cols-[minmax(5.75rem,7.25rem)_minmax(5rem,1fr)_minmax(4.25rem,5.5rem)] items-center gap-1.5"
                  data-field-row="angle-noise"
                >
                  <label class="min-w-0 text-3xs text-text-muted">
                    {{ t("gncSeekerCard.angleNoiseLabel") }}
                  </label>
                  <input
                    type="range"
                    :min="MIN_NOISE_MRAD"
                    :max="MAX_NOISE_MRAD"
                    step="0.1"
                    :value="angleNoiseSigmaMrad"
                    data-field="angle-noise-sigma-mrad"
                    class="min-w-0 accent-accent"
                    :disabled="isReadOnly"
                    :title="readOnlyControlTitle"
                    @input="
                      (ev) =>
                        updateAngleNoiseSigmaMrad(
                          Number((ev.target as HTMLInputElement).value),
                        )
                    "
                  />
                  <span
                    class="min-w-0 text-right font-mono text-3xs tabular-nums text-text-tertiary"
                  >
                    {{ angleNoiseSigmaMrad.toFixed(2) }} mrad
                  </span>
                </div>

                <!-- Filter β (Zarchan Table 7.1) -->
                <div
                  class="grid grid-cols-[minmax(5.75rem,7.25rem)_minmax(5rem,1fr)_minmax(4.25rem,5.5rem)] items-center gap-1.5"
                  data-field-row="filter-beta"
                >
                  <label class="min-w-0 text-3xs text-text-muted">
                    {{ t("gncSeekerCard.filterBetaLabel") }}
                  </label>
                  <input
                    type="range"
                    :min="MIN_BETA"
                    :max="MAX_BETA"
                    step="0.01"
                    :value="filterBeta"
                    data-field="filter-beta"
                    class="min-w-0 accent-accent"
                    :disabled="isReadOnly"
                    :title="readOnlyControlTitle"
                    @input="
                      (ev) =>
                        updateFilterBeta(
                          Number((ev.target as HTMLInputElement).value),
                        )
                    "
                  />
                  <span
                    class="min-w-0 text-right font-mono text-3xs tabular-nums text-text-tertiary"
                  >
                    β={{ filterBeta.toFixed(2) }}
                  </span>
                </div>
                <p
                  class="rounded border border-line/70 bg-graphite-panel/70 px-2 py-1.5 text-3xs leading-relaxed text-text-tertiary"
                >
                  {{ t("gncSeekerCard.losNoiseNote") }}
                </p>
              </div>
            </template>
          </div>

          <!--
          J-GNC-LIVE-LAB.SEEKER-EXPERT — Advanced (SeekerDesignerPane embed).
          Collapsed by default — the pane mounts the full expert surface
          (11 wire fields + 4 target signatures + 3 gimbal envelope) which
          is heavier than the casual operator needs. The chevron + label
          mirror the GncStepCard "Advanced" pattern (Rule #23 shared
          progressive-disclosure language).
        -->
        </template>
        <div
          class="overflow-hidden rounded-md border border-accent/20 bg-graphite-deeper/35 shadow-[inset_0_1px_0_rgba(255,255,255,0.04)]"
        >
          <button
            type="button"
            class="flex w-full items-center justify-between gap-3 px-3 py-2.5 text-left text-3xs text-text-secondary transition-colors hover:bg-graphite-panel/45 hover:text-text-primary"
            :aria-expanded="advancedOpen"
            data-action="toggle-advanced"
            @click="advancedOpen = !advancedOpen"
          >
            <span class="flex min-w-0 items-center gap-2">
              <SlidersHorizontal
                :size="13"
                :stroke-width="1.7"
                aria-hidden="true"
              />
              <span class="min-w-0">
                {{
                  advancedOpen
                    ? t("gncSeekerCard.advancedHide")
                    : t("gncSeekerCard.advanced")
                }}
              </span>
            </span>
            <span
              class="flex shrink-0 items-center gap-1 font-mono text-[10px] uppercase tracking-wide text-text-tertiary"
            >
              {{ t("gncSeekerCard.fullWire") }}
              <component
                :is="advancedOpen ? ChevronDown : ChevronRight"
                :size="12"
                :stroke-width="1.7"
                aria-hidden="true"
              />
            </span>
          </button>
          <div
            v-if="advancedOpen"
            class="space-y-3 border-t border-line/60 bg-black/10 p-2.5 sm:p-3"
            data-state="advanced-open"
            data-rule94-surface="seeker-designer-pane-embed"
          >
            <p
              v-if="!isReadOnly"
              class="rounded-md border border-accent/20 bg-accent/[0.05] px-3 py-2 text-3xs leading-relaxed text-text-tertiary"
            >
              {{ t("gncSeekerCard.advancedNote") }}
            </p>
            <template v-if="isReadOnly">
              <p
                class="mb-3 rounded border border-accent/30 bg-accent/10 px-2 py-1.5 text-3xs leading-relaxed text-text-secondary"
                data-state="advanced-readonly-note"
              >
                {{ t("gncSeekerCard.advancedReadOnlyNote") }}
              </p>
              <pre
                class="max-h-64 overflow-auto rounded-md border border-line/70 bg-black/40 p-3 font-mono text-[11px] leading-relaxed text-text-secondary"
                data-state="advanced-readonly-wire"
                >{{ readOnlyWireJson }}</pre
              >
            </template>
            <SeekerDesignerPane
              v-else
              :initial-override="initialOverrideForPane"
              @update:seeker-config="onPaneUpdate"
            />
          </div>
        </div>
      </div>
    </template>
  </section>
</template>
