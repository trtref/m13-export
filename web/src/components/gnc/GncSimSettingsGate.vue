<script setup lang="ts">
// SPDX-License-Identifier: Apache-2.0
// web/src/components/gnc/GncSimSettingsGate.vue
/**
 * Stage 3 — GNC Simulation Settings Gate (J-GNC-LIVE-LAB.SIM-SETTINGS-GATE).
 *
 * The FIRST thing the operator sees when opening the GNC stage. Per the
 * operator's explicit request (2026-06-09): "أول ما افتح الجي ان سي لا
 * يظهر إلا إعدادات المحاكاة فقط، وعندما أعمل موافق أبدأ بلوحة الجي ان سي"
 * — show ONLY the numerical settings, then start the Live Lab on confirm.
 *
 * Closes three gaps the deeper audit surfaced:
 *   - Fajwa #2: the integration settings (dt / duration / integrator)
 *     were invisible + uncontrollable — the reference + current runs
 *     used silent server defaults. They are now operator-facing.
 *   - Fajwa #3: a long-range flight exceeding the 30 s default was
 *     silently truncated. The operator can now raise the horizon.
 *   - Fajwa #1 is closed in the panel (`<RunWarningsBanner>`), but this
 *     gate is where the operator sets the dt that a dt-adequacy warning
 *     would reference.
 *   - F-ENV-1: Earth-rotation / Coriolis physics is chosen BEFORE the
 *     reference run, so the drawn baseline is not built with hidden defaults.
 *
 * Rule #36 / Rule #38 honesty: the 6-DOF Simulator honours `rk4`,
 * `rk45`, and `fixed-euler` (`SimConfig::integrator_kind`, wired by
 * J-SIM-INTEGRATOR-FIXED-EULER 2026-06-03 + J-SIM-INTEGRATOR-RK45
 * 2026-06-28); only `dop853` still returns HTTP 422
 * `integrator_not_supported`
 * (MOCK_DEBT::simulator-integrator-dop853-pending). The one unsupported
 * option renders DISABLED with a note rather than as a live-but-broken
 * choice.
 *
 * The component is intentionally state-free beyond the local edit
 * buffer: it reads the store's pre-filled `simSettings` as initial
 * values and emits `confirm` with the edited settings. The parent
 * (`GncFlowView`) owns the side effects (persist + start the Lab) so
 * this stays unit-testable in isolation (Rule #23 separation pattern,
 * mirrors `GncLiveComparisonPanel` being a read-only view).
 *
 * @req Rule #13 Rule #23 Rule #36 Rule #38 Rule #94
 */
import { computed, ref, watchEffect } from "vue";
import { Play } from "lucide-vue-next";

import { t } from "@/i18n/useI18n";
import {
  DEFAULT_INTEGRATION_FRAME,
  type IntegrationFrame,
} from "@/types/simulationScenario";
import {
  DEFAULT_ROUND_EARTH_GRAVITY_MODEL,
  resolveEarthRotationMode,
  type RoundEarthGravityModel,
} from "@/types/sim";
import {
  DEFAULT_GNC_SIM_SETTINGS,
  type GncSimSettings,
} from "@/stores/useGncLiveComparison";

const props = defineProps<{
  /** Initial values — typically `lab.simSettings`. */
  initial?: GncSimSettings;
  /**
   * Original dt when scheduler compatibility forced a smaller integration
   * step. The gate is deliberately reopened so the operator sees and
   * explicitly accepts the effective value before a run is dispatched.
   */
  schedulerAdjustedFromS?: number | null;
  /** Fail-loud ParameterStore contract blocker supplied by the parent. */
  schedulerContractError?: string | null;
  /** True when Stage 2.2 supplied a finite launch latitude. */
  hasLaunchLatitude?: boolean;
  /** Authoritative Stage 2.5 Earth model; omitted new work resolves to ECEF. */
  integrationFrame?: IntegrationFrame | null;
}>();

const emit = defineEmits<{
  (e: "confirm", settings: GncSimSettings): void;
  (e: "retry-scheduler"): void;
}>();

// Local edit buffer (seeded from the store's pre-filled settings so a
// confirm-without-edits reproduces the canonical baseline). We split the
// fields so each input binds independently.
const seed = props.initial ?? DEFAULT_GNC_SIM_SETTINGS;
const integrator = ref<GncSimSettings["integrator"]>(seed.integrator);
const dtS = ref<number>(seed.dtS);
const durationS = ref<number>(seed.durationS);
const durationValid = computed(
  () => Number.isFinite(durationS.value) && durationS.value > 0,
);
const roundEarthGravityModel = ref<RoundEarthGravityModel>(
  seed.roundEarthGravityModel ?? DEFAULT_ROUND_EARTH_GRAVITY_MODEL,
);
const effectiveIntegrationFrame = computed(
  () => props.integrationFrame ?? DEFAULT_INTEGRATION_FRAME,
);
const isEcef = computed(() => effectiveIntegrationFrame.value === "ecef");
const atmosphereAltitudeConversionLabel = computed(() =>
  t(
    roundEarthGravityModel.value === "firing_frame_j2"
      ? "gncSimGate.atmosphereAltitudeFiringFrame"
      : "gncSimGate.atmosphereAltitudeWgs84",
  ),
);
const earthRotationMode = ref<GncSimSettings["earthRotationMode"]>(
  resolveEarthRotationMode(
    effectiveIntegrationFrame.value,
    seed.earthRotationMode,
  ),
);

// The Earth model is the authority. Keep a reopened gate and any legacy
// localStorage value synchronized even if it still says `off` while the
// mission is ECEF.
watchEffect(() => {
  earthRotationMode.value = resolveEarthRotationMode(
    effectiveIntegrationFrame.value,
    earthRotationMode.value,
  );
  if (
    !isEcef.value &&
    props.hasLaunchLatitude !== true &&
    earthRotationMode.value === "coriolis"
  ) {
    earthRotationMode.value = "off";
  }
});

const fieldShellClass =
  "rounded-lg border border-line/70 bg-gradient-to-br from-graphite-panel/95 via-graphite-surface/90 to-graphite-deeper/95 px-3 py-2 shadow-[inset_0_1px_0_rgba(255,255,255,0.04),0_10px_28px_rgba(0,0,0,0.28)] transition focus-within:border-accent/85 focus-within:ring-2 focus-within:ring-accent/50 focus-within:shadow-[0_0_24px_rgba(76,201,240,0.24),inset_0_1px_0_rgba(255,255,255,0.05)]";
const fieldControlClass =
  "w-full bg-transparent text-sm text-text-primary outline-none placeholder:text-text-muted focus:outline-none";

/**
 * Integrator options. `rk4`, `rk45`, and `fixed-euler` are wired in the
 * C++ Simulator (`SimConfig::integrator_kind`); only `dop853` is still
 * pending (MOCK_DEBT::simulator-integrator-dop853-pending) and renders
 * DISABLED with the backend's own reason (Rule #38). The `supported`
 * flag drives the `disabled` attribute so wiring the last integrator is
 * a one-line flip here (Rule #24 registry).
 */
const INTEGRATORS: ReadonlyArray<{
  id: GncSimSettings["integrator"];
  label: string;
  supported: boolean;
}> = [
  { id: "rk4", label: "Runge–Kutta 4", supported: true },
  { id: "rk45", label: "Runge–Kutta–Merson 4(5)", supported: true },
  { id: "fixed-euler", label: "Fixed-step Euler", supported: true },
  { id: "dop853", label: "Dormand–Prince 8(5,3)", supported: false },
];

type EarthRotationOption = {
  id: "off" | "coriolis" | "full";
  supported: boolean;
};

const earthRotationOptions = computed<ReadonlyArray<EarthRotationOption>>(
  () => [
    { id: "off", supported: !isEcef.value },
    {
      id: "coriolis",
      supported: !isEcef.value && props.hasLaunchLatitude === true,
    },
    { id: "full", supported: isEcef.value },
  ],
);

const ecefLaunchOriginMissing = computed(
  () => isEcef.value && props.hasLaunchLatitude !== true,
);

function earthRotationOptionLabel(opt: EarthRotationOption): string {
  const label = t(
    opt.id === "off"
      ? "gncSimGate.earthRotationOff"
      : opt.id === "coriolis"
        ? "gncSimGate.earthRotationCoriolis"
        : "gncSimGate.earthRotationFull",
  );
  if (opt.supported) return label;
  const reason = t(
    isEcef.value
      ? "gncSimGate.earthRotationOwnedByEcef"
      : opt.id === "coriolis"
        ? "gncSimGate.launchLatitudeRequired"
        : opt.id === "full"
          ? "gncSimGate.earthRotationRequiresEcef"
          : "gncSimGate.earthRotationOwnedByEcef",
  );
  return `${label} — ${reason}`;
}

function onConfirm(): void {
  if (!durationValid.value) return;
  emit("confirm", {
    integrator: integrator.value,
    dtS: dtS.value,
    durationS: durationS.value,
    roundEarthGravityModel: roundEarthGravityModel.value,
    earthRotationMode: resolveEarthRotationMode(
      effectiveIntegrationFrame.value,
      earthRotationMode.value,
    ),
  });
}

function formatSeconds(value: number): string {
  if (value >= 0.001)
    return value.toFixed(6).replace(/0+$/, "").replace(/\.$/, "");
  return value.toExponential(3);
}
</script>

<template>
  <!--
    Centred, single-purpose panel. It keeps the one-step gate contract but
    uses the same raised / focus-glow control language as the wizard pages.
  -->
  <section
    class="mx-auto max-w-2xl space-y-7 rounded-lg border border-accent/25 bg-gradient-to-br from-graphite-surface/80 via-graphite-panel/88 to-graphite-deeper/95 p-7 shadow-[0_0_48px_rgba(76,201,240,0.09),0_22px_70px_rgba(0,0,0,0.45),inset_0_1px_0_rgba(255,255,255,0.045)]"
    data-rule94-surface="gnc-sim-settings-gate"
    data-testid="gnc-sim-settings-gate"
    role="form"
    :aria-label="t('gncSimGate.title')"
  >
    <header class="space-y-2">
      <h2
        class="font-display font-light text-text-primary"
        style="
          font-size: clamp(1.2rem, 2.2vw, 1.6rem);
          line-height: 1.2;
          letter-spacing: 0;
        "
      >
        {{ t("gncSimGate.title") }}
      </h2>
      <p class="text-sm font-light leading-relaxed text-text-secondary">
        {{ t("gncSimGate.subtitle") }}
      </p>
    </header>

    <div
      v-if="typeof props.schedulerAdjustedFromS === 'number'"
      class="rounded border border-warning/35 bg-warning/[0.08] p-3 text-xs leading-relaxed text-warning"
      data-testid="gnc-sim-gate-scheduler-dt-adjustment"
      role="alert"
    >
      {{
        t("gncSimGate.schedulerDtAdjusted", {
          from: formatSeconds(props.schedulerAdjustedFromS),
          to: formatSeconds(dtS),
        })
      }}
    </div>

    <div
      v-if="props.schedulerContractError"
      class="flex flex-wrap items-center justify-between gap-3 rounded border border-error/35 bg-error/[0.08] p-3 text-xs leading-relaxed text-error"
      data-testid="gnc-sim-gate-scheduler-contract-error"
      role="alert"
    >
      <span>
        {{
          t("gncSimGate.schedulerContractError", {
            detail: props.schedulerContractError,
          })
        }}
      </span>
      <button
        type="button"
        class="rounded border border-error/50 px-2 py-1 text-2xs font-medium text-error transition hover:bg-error/10 focus:outline-none focus-visible:ring-2 focus-visible:ring-error/50"
        data-testid="gnc-sim-gate-scheduler-retry"
        @click="emit('retry-scheduler')"
      >
        {{ t("gncSimGate.schedulerRetry") }}
      </button>
    </div>

    <div class="space-y-5">
      <!-- ── Integrator ─────────────────────────────────────────────── -->
      <label class="block space-y-1.5">
        <span class="text-3xs uppercase tracking-wide text-text-muted">
          {{ t("gncSimGate.integrator") }}
        </span>
        <span
          :class="fieldShellClass"
          data-testid="gnc-sim-gate-integrator-shell"
        >
          <select
            v-model="integrator"
            :class="[fieldControlClass, 'cursor-pointer']"
            data-testid="gnc-sim-gate-integrator"
          >
            <option
              v-for="opt in INTEGRATORS"
              :key="opt.id"
              :value="opt.id"
              :disabled="!opt.supported"
            >
              {{ opt.label
              }}{{
                opt.supported
                  ? ""
                  : ` — ${t("gncSimGate.integratorUnsupported")}`
              }}
            </option>
          </select>
        </span>
        <span class="block text-3xs leading-relaxed text-text-tertiary">
          {{ t("gncSimGate.integratorHint") }}
        </span>
      </label>

      <!-- ── Timestep (dt) ──────────────────────────────────────────── -->
      <label class="block space-y-1.5">
        <span class="text-3xs uppercase tracking-wide text-text-muted">
          {{ t("gncSimGate.dt") }}
        </span>
        <span :class="fieldShellClass" data-testid="gnc-sim-gate-dt-shell">
          <input
            v-model.number="dtS"
            type="number"
            min="0.0001"
            max="0.1"
            step="0.001"
            :class="[fieldControlClass, 'tabular-nums']"
            data-testid="gnc-sim-gate-dt"
          />
        </span>
        <span class="block text-3xs leading-relaxed text-text-tertiary">
          {{ t("gncSimGate.dtHint") }}
        </span>
      </label>

      <!-- ── Duration (horizon) ─────────────────────────────────────── -->
      <label class="block space-y-1.5">
        <span class="text-3xs uppercase tracking-wide text-text-muted">
          {{ t("gncSimGate.duration") }}
        </span>
        <span
          :class="fieldShellClass"
          data-testid="gnc-sim-gate-duration-shell"
        >
          <input
            v-model.number="durationS"
            type="number"
            min="0.000001"
            step="0.1"
            :aria-invalid="!durationValid"
            :class="[fieldControlClass, 'tabular-nums']"
            data-testid="gnc-sim-gate-duration"
          />
        </span>
        <span class="block text-3xs leading-relaxed text-text-tertiary">
          {{ t("gncSimGate.durationHint") }}
        </span>
        <span
          v-if="!durationValid"
          class="block text-3xs leading-relaxed text-error"
          data-testid="gnc-sim-gate-duration-error"
          role="alert"
        >
          {{ t("gncSimGate.durationPositiveRequired") }}
        </span>
      </label>

      <!-- ── Round-Earth gravity law (ECEF) ──────────────────────────── -->
      <label class="block space-y-1.5">
        <span class="text-3xs uppercase tracking-wide text-text-muted">
          {{ t("gncSimGate.gravityModelLabel") }}
        </span>
        <span
          :class="fieldShellClass"
          data-testid="gnc-sim-gate-gravity-model-shell"
        >
          <select
            v-model="roundEarthGravityModel"
            :disabled="!isEcef"
            :class="[
              fieldControlClass,
              isEcef ? 'cursor-pointer' : 'cursor-not-allowed',
            ]"
            data-testid="gnc-sim-gate-gravity-model"
          >
            <option value="firing_frame_j2">
              {{ t("gncSimGate.gravityModelFiringFrame") }}
            </option>
            <option value="wgs84_j2">
              {{ t("gncSimGate.gravityModelWgs84") }}
            </option>
          </select>
        </span>
        <span class="block text-3xs leading-relaxed text-text-tertiary">
          {{
            t(
              isEcef
                ? "gncSimGate.gravityModelHint"
                : "gncSimGate.gravityModelRequiresEcef",
            )
          }}
        </span>
        <span
          v-if="isEcef"
          class="block text-3xs leading-relaxed text-accent"
          data-testid="gnc-sim-gate-atmosphere-altitude-conversion"
        >
          {{ atmosphereAltitudeConversionLabel }}
        </span>
      </label>

      <!-- ── Earth rotation mode ─────────────────────────────────────── -->
      <label class="block space-y-1.5">
        <span class="text-3xs uppercase tracking-wide text-text-muted">
          {{ t("gncSimGate.earthRotationLabel") }}
        </span>
        <span
          :class="fieldShellClass"
          data-testid="gnc-sim-gate-earth-rotation-shell"
        >
          <select
            v-model="earthRotationMode"
            :disabled="isEcef"
            :class="fieldControlClass"
            data-testid="gnc-sim-gate-earth-rotation"
            :data-integration-frame="effectiveIntegrationFrame"
          >
            <option
              v-for="opt in earthRotationOptions"
              :key="opt.id"
              :value="opt.id"
              :disabled="!opt.supported"
            >
              {{ earthRotationOptionLabel(opt) }}
            </option>
          </select>
        </span>
        <span class="block text-3xs leading-relaxed text-text-tertiary">
          {{
            t(
              isEcef
                ? "gncSimGate.earthRotationEcefHint"
                : "gncSimGate.earthRotationFlatHint",
            )
          }}
        </span>
        <span
          v-if="ecefLaunchOriginMissing"
          class="block text-3xs text-warning"
          role="alert"
          data-testid="gnc-sim-gate-earth-rotation-blocker"
        >
          {{ t("gncSimGate.earthRotationLaunchRequired") }}
        </span>
      </label>
    </div>

    <!-- ── Confirm ("موافق") — starts the Live Lab ──────────────────── -->
    <div class="flex justify-end pt-2">
      <button
        type="button"
        class="inline-flex items-center gap-2 rounded-lg border border-accent/60 bg-accent px-5 py-2.5 text-sm font-medium text-graphite-deeper shadow-[0_0_30px_rgba(76,201,240,0.28),0_12px_34px_rgba(0,0,0,0.28)] transition hover:-translate-y-0.5 hover:bg-accent/90 hover:shadow-[0_0_38px_rgba(76,201,240,0.34),0_16px_40px_rgba(0,0,0,0.34)] focus:outline-none focus-visible:ring-2 focus-visible:ring-accent/70 disabled:cursor-not-allowed disabled:opacity-50"
        data-testid="gnc-sim-gate-confirm"
        :disabled="Boolean(props.schedulerContractError) || !durationValid"
        @click="onConfirm"
      >
        <Play :size="15" :stroke-width="1.8" aria-hidden="true" />
        {{ t("gncSimGate.confirm") }}
      </button>
    </div>
  </section>
</template>
