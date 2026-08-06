<script setup lang="ts">
/**
 * Stage 2.6 — Environment (DESIGN_VISION §4).
 *
 * Wind profile (alt vs speed/heading), atmosphere model, ambient conditions.
 */
import { computed, inject, ref, watch, watchEffect, type Ref } from "vue";
import { Lock, Plus, Trash2 } from "lucide-vue-next";
import MissionMap from "@/components/cesium/MissionMap.vue";
import WindProfileChart from "@/components/environment/WindProfileChart.vue";
import WizardFooter from "@/components/wizard/WizardFooter.vue";
import AtmosphereProfileRow from "@/components/atmosphere/AtmosphereProfileRow.vue";
import DerivedBadge from "@/components/composer/DerivedBadge.vue";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import { t } from "@/i18n/useI18n";
import {
  SIMULATION_SCENARIO_PAGES,
  SIMULATION_SCENARIO_WIND_PROFILE_STARTER_LAYERS,
  freshSimulationScenarioEnvironment,
} from "@/types/simulationScenario";
// J-ENV-MSIS (Phase 5A) — empirical-atmosphere profile picker + smart defaults.
import {
  atmosphereProfileAllowsSurfaceOverride,
  atmosphereProfileUsesExactLegacyEvaluator,
  deriveAtmosphereProfileId,
  type AtmosphereProfileId,
} from "@/lib/atmosphere/defaults";
// J-ENV-MSIS (Phase 5B) — derive surface temp/pressure from (profile, altitude).
import { useDerivedSurfaceConditions } from "@/composables/useDerivedSurfaceConditions";
import { wrapAzimuthDeg } from "@/lib/launchElevation";
import { WIND_LAYER_SELECTION_KEY } from "@/lib/windProfileSelection";

// View-local authoring shape. Persisted into `SimulationScenarioDraft.environment`
// (opaque `Dict[str, Any]` on the server); the snake_case translation to the
// solver DTO is api/mission.ts `missionEnvironmentFromDraft`. The DEFAULTS live
// in @/types/simulationScenario so the page + that mapper share one source (Rule #23).
interface WindLayer {
  altitude_m: number;
  speed_mps: number;
  heading_deg: number;
}

interface EnvironmentConfig {
  atmosphere: "isa" | "custom";
  // Empirical-atmosphere profile. Generation inputs live in the sealed catalog,
  // not in this authoring object (Rule #16/#36/#99).
  atmosphereProfileId: AtmosphereProfileId | null;
  surface_temp_c: number;
  surface_pressure_hpa: number;
  humidityPct: number;
  windLayers: WindLayer[];
}

// R7.PAGE27 (Rule #32 cross-boundary envelope) — surface-condition bounds.
// These MUST mirror the server's `RunRequest.surface_temperature_c` /
// `surface_pressure_hpa` Pydantic `Field(ge/le)` bounds so a typed value never
// silently 422s (Rule #14 + Rule #13): the UI clamps to the same window the
// wire accepts. The offset profile (constant ΔT hot/cold day + surface-pressure
// ratio) stays well above absolute zero at every atmosphere table row inside
// this window. ISA sea-level (15 °C, 1013.25 hPa) sits inside both ⇒ untouched.
const SURFACE_TEMP_MIN_C = -80;
const SURFACE_TEMP_MAX_C = 60;
const SURFACE_PRESSURE_MIN_HPA = 300;
const SURFACE_PRESSURE_MAX_HPA = 1100;

// R7.PAGE27-WIND (Rule #32 cross-boundary envelope) — wind-layer bounds.
// These MUST mirror the server's `WindProfileNode` Pydantic `Field(ge/le)`
// bounds (schemas.py) so a typed value never silently 422s on /api/runs
// (Rule #14 + #13 — the UI clamps to the same window the wire accepts):
//  - altitude_m ∈ [0, 60000]: the operator-authored wind-profile extent;
//    above 60 km the atmosphere wind table is unmodelled.
//  - The wire bounds each NED component (north_m_s / east_m_s) to [-150, 150].
//    The page authors a wind SPEED magnitude + heading; windLayersToProfile
//    (useSimStore) maps them to N = -speed·cos(hdg), E = -speed·sin(hdg), so
//    |component| ≤ speed. Clamping speed to [0, 150] therefore GUARANTEES the
//    per-axis wire bound (150 m/s ≈ 540 km/h already exceeds any real wind —
//    jet-stream peaks ≈ 100 m/s). down_m_s is always 0 here (not authored).
const WIND_ALT_MAX_M = 60000;
const WIND_SPEED_MAX_MPS = 150;

// R7.PAGE27-WIND-MAXLEN (Rule #31 finding #3) — wind-layer count cap. MUST
// mirror the server's `RunRequest.wind_profile` Pydantic `max_length=64` so the
// operator never authors a profile the wire would 422 (Rule #14 + #13). The C++
// AtmosphereModel resamples every node onto the fixed 7-point standard grid, so
// 64 is generous headroom over a detailed radiosonde sounding (≈20-50 levels).
const WIND_MAX_LAYERS = 64;

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v));
}

const mission = useSimulationScenarioStore();

// J-R7.PAGE27-SIGNED — signed/frozen read-only state, provided by
// MissionWizardLayout (Rule #23, mirrors Page 2.3 / 2.5 / 2.6). A signed
// mission is frozen: the store's update() guard (J-R7.53, GAP F) already
// rejects edits, but Page 2.6's atmosphere toggle / surface inputs / wind
// add-remove-edit still LOOKED live and silently no-op'd (Rule #31 category 6
// — the global "signed and frozen" banner contradicted live-looking controls).
// Page 2.6 was the lone Stage-2 authoring page still missing this contract
// after the J-R7.76 sweep. This injects the flag to disable the controls + bail
// the single `patch()` mutation chokepoint + skip the environment-seed effect.
const isSigned = inject<Ref<boolean>>(
  "wizardSigned",
  computed(() => false),
);
const isCatalogReferenceReadOnly = computed(
  () => isSigned.value && mission.signedAt === null,
);

watchEffect(() => {
  // Never seed a fresh environment into a frozen draft (the store guard would
  // reject the write anyway, but seeding here would still churn the effect).
  if (isSigned.value) return;
  if (mission.draft.environment === null) {
    mission.update({
      environment: freshSimulationScenarioEnvironment() as unknown as Record<
        string,
        unknown
      >,
    });
  }
});

const env = computed<EnvironmentConfig>(() => {
  const stored = mission.draft.environment as unknown as EnvironmentConfig | null;
  // Two legacy shapes must still render (Rule #103 mode-invariant surface —
  // locked shows the SAME surface as edit, actions disabled, never a blank
  // pane):
  //   1. `null` — a signed/locked mission whose draft never authored an
  //      environment block. The seeding watchEffect above deliberately bails
  //      on signed (the store is server-frozen), so without a fallback the
  //      whole `v-if="env"` template vanished.
  //   2. A PRE-J-ENV-MSIS environment object — persisted drafts authored
  //      before the profile selector existed lack `atmosphereProfileId`.
  // Merging the defaults UNDER the stored object fixes both at the single
  // consumption chokepoint: stored values always win, missing new fields get
  // the documented D8 defaults. Display-only for frozen drafts (inputs are
  // `:disabled="isSigned"`, every `patch*` bails); for editable legacy drafts
  // the first edit persists the forward-migrated shape via `patch()`.
  const defaults = freshSimulationScenarioEnvironment() as unknown as EnvironmentConfig;
  if (!stored) return defaults;

  return { ...defaults, ...stored };
});

const launchForWindMap = computed(() => {
  const launchSite = mission.draft.launchSite;
  if (!launchSite) return null;
  const geoidUndulationM = launchSite.elevationProvenance?.geoidUndulationM;
  return {
    lat: launchSite.lat_deg,
    lon: launchSite.lon_deg,
    alt: launchSite.alt_m,
    heightMode: launchSite.altitudeMode ?? "absolute",
    altHae:
      launchSite.altitudeMode === "ground" && geoidUndulationM != null
        ? launchSite.alt_m + geoidUndulationM
        : undefined,
  };
});

// ── J-ENV-MSIS (Phase 5A) — empirical-atmosphere profile picker ────────────
// The profile is a launch-environment domain_fact (Rule #103): an explicit
// operator selection wins; otherwise it auto-derives from the launch latitude
// (same precedence + pure function as useSimStore, Rule #23/#20). This is a
// LOCAL "Change" toggle — the picker list is UI state, not persisted draft.
const atmosphereChangeOpen = ref(false);
// Read-only disclosure state belongs to the page session, not the signed
// mission artifact. Opening "Advanced" must never change a mission hash.
const atmosphereAdvancedOpen = ref(false);
const selectedWindLayerIndex = inject(WIND_LAYER_SELECTION_KEY, ref(0));

watch(
  () => env.value.windLayers.length,
  (length) => {
    selectedWindLayerIndex.value = Math.max(
      0,
      Math.min(selectedWindLayerIndex.value, Math.max(0, length - 1)),
    );
  },
  { immediate: true },
);

const resolvedAtmosphereProfileId = computed<AtmosphereProfileId>(() => {
  const explicit = env.value?.atmosphereProfileId;
  if (explicit) return explicit;
  return deriveAtmosphereProfileId(mission.draft.launchSite?.lat_deg ?? null);
});
const isLegacyExactAtmosphere = computed(() =>
  atmosphereProfileUsesExactLegacyEvaluator(resolvedAtmosphereProfileId.value),
);
const surfaceOverrideAllowed = computed(() =>
  atmosphereProfileAllowsSurfaceOverride(resolvedAtmosphereProfileId.value),
);
// True only when the operator explicitly picked (vs latitude auto-derive) — the
// row shows the "auto-selected" hint when false (Rule #94).
const atmosphereIsExplicit = computed(
  () => env.value?.atmosphereProfileId != null,
);

function onSelectProfile(id: AtmosphereProfileId): void {
  patch({
    atmosphereProfileId: id,
    ...(atmosphereProfileUsesExactLegacyEvaluator(id)
      ? {
          atmosphere: "isa" as const,
        }
      : {}),
  });
}

// ── J-ENV-MSIS (Phase 5B) — derived surface conditions ─────────────────────
// The surface temperature + pressure are DERIVED from the resolved profile at
// the launch altitude (Rule #37 + #74): a hand-typed value could contradict the
// selected climatology. In ISA/reference mode the derived values are the truth
// the run flies (the store forwards null ⇒ the server uses the profile column);
// switching the ISA/custom toggle to "custom" is the explicit Override that lets
// the operator deviate — with a "may not match the profile" warning.
const launchAltitudeM = computed<number | null>(
  () => mission.draft.launchSite?.alt_m ?? null,
);
const derivedSurface = useDerivedSurfaceConditions(
  resolvedAtmosphereProfileId,
  launchAltitudeM,
);
// Formatted derived readouts (null ⇒ "—", honest while the table loads / fails).
const derivedSurfaceTempText = computed(() =>
  derivedSurface.surfaceTempC.value == null
    ? "—"
    : derivedSurface.surfaceTempC.value.toFixed(1),
);
const derivedSurfacePressureText = computed(() =>
  derivedSurface.surfacePressureHpa.value == null
    ? "—"
    : derivedSurface.surfacePressureHpa.value.toFixed(1),
);
// The short "profile @ <alt>" source string the DerivedBadge tooltip shows.
const derivedSurfaceSource = computed(() => {
  const altM = launchAltitudeM.value ?? 0;
  return `${resolvedAtmosphereProfileId.value} @ ${Math.round(altM)} m`;
});

// R7.PAGE27 — the isa/custom toggle is the master switch for the THERMODYNAMIC
// surface conditions (temp / pressure / humidity). In ISA mode those values are
// the reference display only — the run + the Page 2.9 solve use pure dry
// US-Standard-1976 (useSimStore / missionEnvironmentFromDraft forward null /
// ISA). So the inputs are disabled in ISA mode to make the toggle's effect
// VISIBLE (Rule #31 category-6: a control must not look live when it is inert),
// and the header's "switch to custom when surface conditions deviate" becomes
// literally true. Wind is NOT gated (separate section below, always applied).
const isCustom = computed(
  () => env.value.atmosphere === "custom" && surfaceOverrideAllowed.value,
);

watchEffect(() => {
  if (isSigned.value) return;
  if (!isLegacyExactAtmosphere.value) return;
  if (env.value.atmosphere === "custom") patch({ atmosphere: "isa" });
});

function setSurfaceSource(mode: "isa" | "custom"): void {
  if (mode === "custom" && !surfaceOverrideAllowed.value) return;
  patch({ atmosphere: mode });
}

function patch(p: Partial<EnvironmentConfig>) {
  // Single mutation chokepoint — patchLayer / addLayer / removeLayer all route
  // through here, so one signed bail freezes every wind + atmosphere edit
  // (Rule #23: one guard, not five). The store update() is the backstop.
  if (isSigned.value) return;
  const next: Record<string, unknown> = {
    ...(env.value as unknown as Record<string, unknown>),
    ...p,
  };
  // Pre-fix drafts may contain these accepted legacy keys. They never reached
  // runtime physics; remove them on the next real edit while signed artifacts
  // remain byte-stable (the signed guard above bails before this migration).
  for (const key of [
    "atmosphereAdvancedEnabled",
    "f107",
    "f107a",
    "ap",
    "windModel",
  ] as const) {
    delete next[key];
  }
  mission.update({ environment: next });
}

function patchLayer(idx: number, p: Partial<WindLayer>) {
  const layers = env.value.windLayers.map((l, i) =>
    i === idx ? { ...l, ...p } : l,
  );
  patch({ windLayers: layers });
}

function selectWindLayer(idx: number): void {
  if (idx < 0 || idx >= env.value.windLayers.length) return;
  selectedWindLayerIndex.value = idx;
}

const canAddLayer = computed(
  () => !isSigned.value && env.value.windLayers.length < WIND_MAX_LAYERS,
);

function addLayer() {
  // Cap at WIND_MAX_LAYERS (mirrors the Pydantic wind_profile max_length so a
  // typed-up profile never 422s on /api/runs — Rule #14 + #13).
  if (env.value.windLayers.length >= WIND_MAX_LAYERS) return;
  const last = env.value.windLayers[env.value.windLayers.length - 1] ?? {
    altitude_m: 0,
    speed_mps: 0,
    heading_deg: 270,
  };
  const nextIndex = env.value.windLayers.length;
  patch({
    windLayers: [
      ...env.value.windLayers,
      {
        altitude_m: last.altitude_m + 1000,
        speed_mps: last.speed_mps,
        heading_deg: last.heading_deg,
      },
    ],
  });
  selectedWindLayerIndex.value = nextIndex;
}

function enableWindProfile() {
  if (isSigned.value || env.value.windLayers.length > 0) return;
  patch({
    windLayers: SIMULATION_SCENARIO_WIND_PROFILE_STARTER_LAYERS.map((layer) => ({
      ...layer,
    })),
  });
  selectedWindLayerIndex.value = 0;
}

function removeLayer(idx: number) {
  if (env.value.windLayers.length <= 1) return;
  patch({ windLayers: env.value.windLayers.filter((_, i) => i !== idx) });
  if (selectedWindLayerIndex.value > idx) {
    selectedWindLayerIndex.value -= 1;
  } else if (selectedWindLayerIndex.value === idx) {
    selectedWindLayerIndex.value = Math.min(
      idx,
      env.value.windLayers.length - 2,
    );
  }
}

const windLayerAriaLabels = computed(() =>
  env.value.windLayers.map(
    (_, idx) =>
      `${t("environmentBody.layerAltAria", { n: idx + 1 })}; ${t("environmentBody.layerSpeedAria", { n: idx + 1 })}; ${t("environmentBody.layerHeadingAria", { n: idx + 1 })}`,
  ),
);

const canContinue = computed(() => env.value !== null);

function atmosphereButtonClass(
  active: boolean,
  disabled: boolean,
  readOnlyDisabled = false,
): string {
  // Selection wins over the disabled/locked grey so a locked catalog
  // reference still SHOWS which atmosphere model is active (J-CAT-LOCKED-
  // SELECT — same fix as LauncherTypePicker / EnumPickerCard).
  if (active) {
    if (disabled && readOnlyDisabled) {
      return "cursor-not-allowed border-accent/80 bg-gradient-to-br from-accent/14 via-graphite-surface/85 to-graphite-panel/95 text-accent ring-2 ring-accent/50 shadow-[0_0_28px_rgba(77,208,225,0.16)]";
    }
    return disabled
      ? "cursor-not-allowed border-accent/70 bg-gradient-to-br from-accent/10 via-graphite-surface/85 to-graphite-panel/95 text-accent ring-2 ring-accent/40 opacity-80 shadow-none"
      : "border-accent/80 bg-gradient-to-br from-accent/14 via-graphite-surface/85 to-graphite-panel/95 text-accent ring-2 ring-accent/50 shadow-[0_0_28px_rgba(77,208,225,0.16)]";
  }
  if (disabled) {
    if (readOnlyDisabled) {
      return "cursor-not-allowed border-line/90 bg-gradient-to-br from-graphite-surface/70 to-graphite-panel/85 text-text-secondary shadow-[inset_0_1px_0_rgba(255,255,255,0.035),0_10px_24px_rgba(0,0,0,0.18)]";
    }
    return "cursor-not-allowed border-line bg-graphite-surface/25 text-text-muted opacity-45 grayscale shadow-none";
  }
  return "border-line bg-gradient-to-br from-graphite-surface/70 to-graphite-panel/85 text-text-secondary shadow-[inset_0_1px_0_rgba(255,255,255,0.035),0_10px_24px_rgba(0,0,0,0.18)] hover:border-accent/40 hover:text-text-primary hover:shadow-[0_0_18px_rgba(77,208,225,0.08)]";
}

function fieldShellClass(enabled: boolean, readOnlyDisabled = false): string {
  if (!enabled) {
    if (readOnlyDisabled) {
      return "border-warning/35 bg-warning/[0.025] shadow-[inset_0_1px_0_rgba(255,255,255,0.03)]";
    }
    return "border-line bg-graphite-panel/25 opacity-50 grayscale shadow-none";
  }
  return "border-line bg-gradient-to-br from-graphite-surface/75 to-graphite-panel/85 shadow-[inset_0_1px_0_rgba(255,255,255,0.035),0_10px_24px_rgba(0,0,0,0.2)] focus-within:border-accent/80 focus-within:ring-2 focus-within:ring-accent/35 focus-within:shadow-[0_0_24px_rgba(77,208,225,0.12)]";
}

const surfaceInputClass =
  "w-full border-0 bg-transparent px-0 py-0 font-display text-lg font-light tabular-nums text-text-primary focus:outline-none focus:ring-0 disabled:cursor-not-allowed disabled:opacity-100 disabled:text-text-primary disabled:[-webkit-text-fill-color:var(--color-text-primary)]";

const windInputShellClass =
  "min-w-0 rounded-md border border-line/80 bg-black/18 px-3 py-2 transition-all focus-within:border-accent/70 focus-within:ring-2 focus-within:ring-accent/30";

const windInputClass =
  "min-w-[7ch] flex-1 border-0 bg-transparent px-0 py-0.5 font-mono text-sm tabular-nums text-text-primary focus:outline-none focus:ring-0 disabled:cursor-not-allowed disabled:opacity-100 disabled:text-text-primary disabled:[-webkit-text-fill-color:var(--color-text-primary)]";
</script>

<template>
  <div
    v-if="env"
    class="space-y-12"
    :class="
      isCatalogReferenceReadOnly
        ? 'rounded-lg bg-warning/[0.015] outline outline-1 outline-offset-4 outline-warning/35'
        : ''
    "
    data-testid="environment-readonly-surface"
  >
    <header class="space-y-3">
      <div class="text-2xs text-text-muted">
        {{ t("wizardChrome.pageLabel", { page: "2.6" }) }}
      </div>
      <h2
        class="font-display font-light text-text-primary"
        style="
          font-size: clamp(1.6rem, 3vw, 2.25rem);
          line-height: 1.1;
          letter-spacing: -0.025em;
        "
      >
        {{ t("stage2.page27.title") }}
      </h2>
      <p
        class="max-w-md text-sm font-light leading-relaxed text-text-secondary"
      >
        {{ t("stage2.page27.subtitle") }}
      </p>
    </header>

    <div
      v-if="isCatalogReferenceReadOnly"
      data-testid="environment-readonly-notice"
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
          {{ t("environmentBody.readOnlyTitle") }}
        </div>
        <p class="leading-relaxed">
          {{ t("environmentBody.readOnlyBody") }}
        </p>
      </div>
    </div>

    <!-- ── Empirical-atmosphere climatology (J-ENV-MSIS, Rule #103) ──
         The profile is a launch-environment domain_fact: a stable summary row
         + a `Change` action + provenance disclosure + a collapsed read-only
         panel (sealed F10.7 / Ap / wind facts). It sits ABOVE the ISA/custom
         surface-offset toggle because it selects the whole density column the
         surface conditions then perturb. -->
    <section class="space-y-3">
      <AtmosphereProfileRow
        :profile-id="resolvedAtmosphereProfileId"
        :is-explicit="atmosphereIsExplicit"
        :advanced-enabled="atmosphereAdvancedOpen"
        :manual-wind-layer-count="env.windLayers.length"
        :change-open="atmosphereChangeOpen"
        :signed="isSigned"
        :read-only-locked="isCatalogReferenceReadOnly"
        @update:profile-id="onSelectProfile"
        @update:advanced-enabled="atmosphereAdvancedOpen = $event"
        @update:change-open="atmosphereChangeOpen = $event"
      />
    </section>

    <!-- ── Surface conditions source (from-profile / custom override) ──
         J-ENV-MSIS-CLARITY — this is NOT a second atmosphere-model choice
         (the density column is picked ENTIRELY by the AtmosphereProfileRow
         above). It only chooses how the LAUNCH-POINT surface temperature,
         pressure and humidity are set: derived from that profile (default),
         or a manual override layered on top. The pre-fix "Atmosphere model /
         ISA standard" copy duplicated the picker's meaning and made the
         operator think ISA-vs-MSIS was chosen here (Rule #94 decision-support
         + Rule #56 label semantics). "custom" enables a constant ΔT hot/cold
         day + surface-pressure ratio + humidity factor. -->
    <section class="space-y-3 border-t border-line pt-6">
      <div class="space-y-1">
        <div class="text-2xs text-text-muted">
          {{ t("environmentBody.surfaceConditionsTitle") }}
        </div>
        <p class="max-w-lg text-3xs leading-relaxed text-text-tertiary">
          {{ t("environmentBody.surfaceConditionsSub") }}
        </p>
      </div>
      <div
        class="flex gap-2"
        role="radiogroup"
        :aria-label="t('environmentBody.surfaceConditionsTitle')"
      >
        <button
          v-for="m in ['isa', 'custom'] as const"
          :key="m"
          type="button"
          role="radio"
          :aria-checked="m === 'custom' ? isCustom : !isCustom"
          :aria-label="
            m === 'isa'
              ? t('environmentBody.surfaceSourceProfileAria')
              : t('environmentBody.surfaceSourceCustomAria')
          "
          :disabled="isSigned || (m === 'custom' && !surfaceOverrideAllowed)"
          :data-testid="`surface-source-${m}`"
          class="flex-1 rounded-lg border px-4 py-3 text-center font-display text-sm font-medium transition-all duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60"
          :class="
            atmosphereButtonClass(
              m === 'custom' ? isCustom : !isCustom,
              isSigned || (m === 'custom' && !surfaceOverrideAllowed),
              isCatalogReferenceReadOnly,
            )
          "
          @click="setSurfaceSource(m)"
        >
          {{
            m === "isa"
              ? t("environmentBody.surfaceSourceProfile")
              : t("environmentBody.surfaceSourceCustom")
          }}
        </button>
      </div>
      <p
        class="text-2xs leading-relaxed text-text-muted"
        role="status"
        aria-live="polite"
      >
        <template v-if="isCustom">
          {{ t("environmentBody.customNote") }}
        </template>
        <template v-else>
          <span v-if="isLegacyExactAtmosphere" data-testid="surface-legacy-exact-note">
            {{ t("environmentBody.surfaceLegacyExactNote") }}
          </span>
          <template v-else>
          {{ t("environmentBody.surfaceProfileNotePre") }}
          <span class="text-text-secondary">{{
            t("environmentBody.surfaceSourceCustom")
          }}</span>
          {{ t("environmentBody.surfaceProfileNotePost") }}
          </template>
        </template>
      </p>
    </section>

    <!-- ── Surface conditions ─────────────────────────────────── -->
    <section class="grid grid-cols-3 gap-4 border-t border-line pt-6">
      <div class="space-y-1.5">
        <div class="flex items-center gap-1.5">
          <!-- The label binds `for` only in override mode (where a real input
               exists); in reference mode it labels the read-only value via
               `aria-labelledby` so WCAG 1.3.1 holds without a dangling `for`. -->
          <label
            id="env-surface-temp-label"
            :for="isCustom ? 'env-surface-temp' : undefined"
            class="text-2xs text-text-muted"
            >{{ t("environmentBody.surfaceTemp") }}</label
          >
          <!-- Derived-from-profile marker (Rule #37) shown in reference mode. -->
          <DerivedBadge
            v-if="!isCustom"
            :source="derivedSurfaceSource"
            data-testid="surface-temp-derived-badge"
          />
        </div>
        <!-- Reference mode: DERIVED read-only from (profile, launch altitude). -->
        <div
          v-if="!isCustom"
          class="flex min-h-14 items-baseline gap-2 rounded-lg border border-line bg-black/15 px-4 py-3"
          data-testid="surface-temp-derived"
          role="group"
          aria-labelledby="env-surface-temp-label"
        >
          <span class="font-mono text-sm tabular-nums text-text-primary">{{
            derivedSurfaceTempText
          }}</span>
          <span class="font-mono text-sm text-text-muted">°C</span>
        </div>
        <!-- Override mode (custom): manual input (may deviate from the profile). -->
        <div
          v-else
          class="flex min-h-14 items-baseline gap-2 rounded-lg border px-4 py-3 transition-all"
          :class="
            fieldShellClass(
              !isSigned,
              isCatalogReferenceReadOnly,
            )
          "
        >
          <input
            id="env-surface-temp"
            type="number"
            step="0.5"
            :min="SURFACE_TEMP_MIN_C"
            :max="SURFACE_TEMP_MAX_C"
            :disabled="isSigned"
            :value="env.surface_temp_c"
            :class="surfaceInputClass"
            @input="
              patch({
                surface_temp_c: clamp(
                  parseFloat(($event.target as HTMLInputElement).value) || 0,
                  SURFACE_TEMP_MIN_C,
                  SURFACE_TEMP_MAX_C,
                ),
              })
            "
          />
          <span class="font-mono text-sm text-text-muted">°C</span>
        </div>
      </div>
      <div class="space-y-1.5">
        <div class="flex items-center gap-1.5">
          <label
            id="env-surface-pressure-label"
            :for="isCustom ? 'env-surface-pressure' : undefined"
            class="text-2xs text-text-muted"
            >{{ t("environmentBody.pressure") }}</label
          >
          <DerivedBadge
            v-if="!isCustom"
            :source="derivedSurfaceSource"
            data-testid="surface-pressure-derived-badge"
          />
        </div>
        <div
          v-if="!isCustom"
          class="flex min-h-14 items-baseline gap-2 rounded-lg border border-line bg-black/15 px-4 py-3"
          data-testid="surface-pressure-derived"
          role="group"
          aria-labelledby="env-surface-pressure-label"
        >
          <span class="font-mono text-sm tabular-nums text-text-primary">{{
            derivedSurfacePressureText
          }}</span>
          <span class="font-mono text-sm text-text-muted">hPa</span>
        </div>
        <div
          v-else
          class="flex min-h-14 items-baseline gap-2 rounded-lg border px-4 py-3 transition-all"
          :class="fieldShellClass(!isSigned, isCatalogReferenceReadOnly)"
        >
          <input
            id="env-surface-pressure"
            type="number"
            step="0.5"
            :min="SURFACE_PRESSURE_MIN_HPA"
            :max="SURFACE_PRESSURE_MAX_HPA"
            :disabled="isSigned"
            :value="env.surface_pressure_hpa"
            :class="surfaceInputClass"
            @input="
              patch({
                surface_pressure_hpa: clamp(
                  parseFloat(($event.target as HTMLInputElement).value) || 0,
                  SURFACE_PRESSURE_MIN_HPA,
                  SURFACE_PRESSURE_MAX_HPA,
                ),
              })
            "
          />
          <span class="font-mono text-sm text-text-muted">hPa</span>
        </div>
      </div>
      <div class="space-y-1.5">
        <label for="env-humidity" class="text-2xs text-text-muted">{{
          t("environmentBody.humidity")
        }}</label>
        <div
          class="flex min-h-14 items-baseline gap-2 rounded-lg border px-4 py-3 transition-all"
          :class="
            fieldShellClass(
              isCustom && !isSigned,
              isCatalogReferenceReadOnly && isCustom,
            )
          "
        >
          <input
            id="env-humidity"
            type="number"
            step="1"
            min="0"
            max="100"
            :disabled="!isCustom || isSigned"
            :value="env.humidityPct"
            :class="surfaceInputClass"
            @input="
              patch({
                humidityPct: Math.max(
                  0,
                  Math.min(
                    100,
                    parseFloat(($event.target as HTMLInputElement).value) || 0,
                  ),
                ),
              })
            "
          />
          <span class="font-mono text-sm text-text-muted">%</span>
        </div>
      </div>
    </section>

    <!-- Derived vs override note (Rule #37 + #74). Reference mode explains the
         surface state is computed from the profile; custom mode warns the manual
         offset may not agree with the selected climatology. -->
    <p
      v-if="!isCustom"
      class="-mt-3 text-2xs leading-relaxed text-text-muted"
      data-testid="surface-derived-note"
    >
      {{ t("environmentBody.surfaceDerivedNote") }}
    </p>
    <p
      v-else
      class="-mt-3 text-2xs leading-relaxed text-warning/90"
      data-testid="surface-override-warning"
    >
      {{ t("environmentBody.surfaceOverrideWarning") }}
    </p>

    <!-- ── Wind profile ───────────────────────────────────────── -->
    <section class="space-y-3 border-t border-line pt-6">
      <div class="flex items-baseline justify-between">
        <div class="text-2xs text-text-muted">
          {{ t("environmentBody.windProfile") }}
        </div>
        <div class="text-2xs text-text-muted">
          {{ t("environmentBody.layers", { n: env.windLayers.length }) }}
        </div>
      </div>

      <div
        class="grid items-start gap-4 xl:grid-cols-[minmax(0,1.15fr)_minmax(340px,0.85fr)]"
        data-testid="wind-visual-workspace"
      >
        <WindProfileChart
          v-if="env.windLayers.length > 0"
          :layers="env.windLayers"
          :selected-index="selectedWindLayerIndex"
          :title="t('environmentBody.windProfile')"
          :layers-label="t('environmentBody.layers', { n: env.windLayers.length })"
          :altitude-label="t('environmentBody.altitude')"
          :speed-label="t('environmentBody.speed')"
          :heading-label="t('environmentBody.heading')"
          :from-label="t('environmentBody.from')"
          :toward-label="t('environmentBody.toward')"
          :calm-label="t('environmentBody.calm')"
          :chart-aria-label="t('environmentBody.windChartAria')"
          :layer-aria-labels="windLayerAriaLabels"
          @select="selectWindLayer"
        />

        <div
          v-else
          class="grid min-h-[290px] place-items-center rounded-xl border border-dashed border-line bg-black/15 px-5 py-8 text-center"
          data-testid="wind-profile-off"
        >
          <div>
            <div class="text-xs font-medium text-text-secondary">
              {{ t("environmentBody.windProfileOff") }}
            </div>
            <p
              class="mx-auto mt-2 max-w-md text-2xs leading-relaxed text-text-muted"
            >
              {{ t("environmentBody.windProfileOffHint") }}
            </p>
          </div>
        </div>

        <div
          class="overflow-hidden rounded-lg border border-line/90 bg-graphite-panel/45"
          data-testid="environment-atmospheric-map"
        >
          <div
            class="flex items-center justify-between border-b border-line/70 px-3 py-2"
          >
            <span class="text-2xs text-text-muted">
              {{ t("environmentBody.atmosphericColumn") }}
            </span>
            <span class="text-2xs text-accent">
              <template v-if="env.windLayers.length === 0">
                ○ {{ t("environmentBody.windOff") }}
              </template>
              <template v-else-if="launchForWindMap">● live</template>
              <template v-else>○ waiting</template>
            </span>
          </div>
          <MissionMap
            :launch="launchForWindMap"
            :show-trajectory="false"
            :atmospheric-mode="true"
            :wind-layers="env.windLayers"
            :selected-wind-layer-index="selectedWindLayerIndex"
            height="clamp(300px, 42vw, 380px)"
            @select-wind-layer="selectWindLayer"
          />
        </div>
      </div>

      <ol class="space-y-2">
        <li
          v-for="(l, idx) in env.windLayers"
          :key="idx"
          :data-wind-layer-index="idx"
          class="grid grid-cols-1 items-center gap-3 rounded-lg border px-4 py-3 transition-all sm:grid-cols-2 xl:grid-cols-12"
          :class="
            selectedWindLayerIndex === idx
              ? isSigned && !isCatalogReferenceReadOnly
                ? 'border-accent/45 bg-accent/[0.025] opacity-60 grayscale shadow-[inset_3px_0_0_rgba(77,208,225,0.7)]'
                : 'border-accent/65 bg-accent/[0.045] shadow-[inset_3px_0_0_rgba(77,208,225,0.8),0_0_20px_rgba(77,208,225,0.08)]'
              : isSigned
              ? isCatalogReferenceReadOnly
                ? 'border-warning/35 bg-warning/[0.02] shadow-[inset_0_1px_0_rgba(255,255,255,0.03)]'
                : 'border-line bg-graphite-panel/25 opacity-50 grayscale shadow-none'
              : 'border-line/90 bg-gradient-to-br from-graphite-surface/70 to-graphite-panel/85 shadow-[inset_0_1px_0_rgba(255,255,255,0.035),0_10px_24px_rgba(0,0,0,0.18)] hover:border-accent/35 hover:shadow-[0_0_18px_rgba(77,208,225,0.07)]'
          "
          @focusin="selectWindLayer(idx)"
          @click="selectWindLayer(idx)"
        >
          <div class="space-y-0.5 xl:col-span-3" :class="windInputShellClass">
            <div class="text-2xs text-text-muted" aria-hidden="true">
              {{ t("environmentBody.altitude") }}
            </div>
            <div class="flex min-w-0 items-baseline gap-1">
              <input
                type="number"
                step="100"
                min="0"
                :max="WIND_ALT_MAX_M"
                :aria-label="t('environmentBody.layerAltAria', { n: idx + 1 })"
                :value="l.altitude_m"
                :disabled="isSigned"
                :class="windInputClass"
                @input="
                  patchLayer(idx, {
                    altitude_m: clamp(
                      parseFloat(($event.target as HTMLInputElement).value) ||
                        0,
                      0,
                      WIND_ALT_MAX_M,
                    ),
                  })
                "
              />
              <span class="font-mono text-3xs text-text-muted">m</span>
            </div>
          </div>
          <div class="space-y-0.5 xl:col-span-3" :class="windInputShellClass">
            <div class="text-2xs text-text-muted" aria-hidden="true">
              {{ t("environmentBody.speed") }}
            </div>
            <div class="flex min-w-0 items-baseline gap-1">
              <input
                type="number"
                step="0.5"
                min="0"
                :max="WIND_SPEED_MAX_MPS"
                :aria-label="
                  t('environmentBody.layerSpeedAria', { n: idx + 1 })
                "
                :value="l.speed_mps"
                :disabled="isSigned"
                :class="windInputClass"
                @input="
                  patchLayer(idx, {
                    speed_mps: clamp(
                      parseFloat(($event.target as HTMLInputElement).value) ||
                        0,
                      0,
                      WIND_SPEED_MAX_MPS,
                    ),
                  })
                "
              />
              <span class="font-mono text-3xs text-text-muted">m/s</span>
            </div>
          </div>
          <div class="space-y-0.5 xl:col-span-3" :class="windInputShellClass">
            <div class="text-2xs text-text-muted" aria-hidden="true">
              {{ t("environmentBody.heading") }}
            </div>
            <div class="flex min-w-0 items-baseline gap-1">
              <input
                type="number"
                step="1"
                :aria-label="
                  t('environmentBody.layerHeadingAria', { n: idx + 1 })
                "
                :value="l.heading_deg"
                :disabled="isSigned"
                :class="windInputClass"
                @input="
                  patchLayer(idx, {
                    heading_deg: wrapAzimuthDeg(
                      parseFloat(($event.target as HTMLInputElement).value) ||
                        0,
                    ),
                  })
                "
              />
              <span class="font-mono text-3xs text-text-muted">°</span>
            </div>
          </div>
          <div class="flex justify-end sm:col-span-2 xl:col-span-3">
            <button
              type="button"
              :aria-label="t('environmentBody.removeLayerAria', { n: idx + 1 })"
              class="grid h-8 w-8 place-items-center rounded-md border border-line bg-black/20 text-text-muted transition-all hover:border-danger/50 hover:text-danger hover:shadow-[0_0_16px_rgba(248,113,113,0.12)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 disabled:cursor-not-allowed disabled:opacity-30 disabled:grayscale disabled:shadow-none"
              :disabled="env.windLayers.length <= 1 || isSigned"
              @click="removeLayer(idx)"
            >
              <Trash2 :size="13" :stroke-width="1.6" aria-hidden="true" />
            </button>
          </div>
        </li>
      </ol>

      <button
        type="button"
        :disabled="!canAddLayer"
        :title="
          env.windLayers.length >= WIND_MAX_LAYERS
            ? t('environmentBody.maxLayersTitle', { max: WIND_MAX_LAYERS })
            : undefined
        "
        class="inline-flex items-center gap-2 rounded-full border border-dashed border-line bg-graphite-surface/45 px-4 py-2 text-2xs font-medium text-text-secondary shadow-[0_10px_24px_rgba(0,0,0,0.16)] transition-all hover:border-accent hover:text-accent hover:shadow-[0_0_18px_rgba(77,208,225,0.1)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 disabled:cursor-not-allowed disabled:opacity-40 disabled:grayscale disabled:shadow-none"
        @click="env.windLayers.length === 0 ? enableWindProfile() : addLayer()"
      >
        <Plus :size="12" :stroke-width="1.6" aria-hidden="true" />
        <span>{{
          env.windLayers.length === 0
            ? t("environmentBody.enableWindProfile")
            : t("environmentBody.addLayer")
        }}</span>
      </button>
    </section>

    <WizardFooter :pages="SIMULATION_SCENARIO_PAGES" :can-continue="canContinue" />
  </div>
</template>
