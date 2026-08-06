<script setup lang="ts">
/**
 * Stage 3 — GNC Live Lab — Monte Carlo dispersion panel.
 *
 * Implements `J-GNC-LIVE-LAB.TUNING-B`. Sibling to the Smart
 * Auto-Design panel: Auto-Design picks the GNC stack, MC verifies
 * how robust that stack is against physical dispersion (wind, launch
 * angles, mass/CG, aero drag) over N trials.
 *
 * Reuses the SAME `buildCurrentRequest` builder the live-comparison
 * watcher uses (Rule #23 — single SSOT for the wire payload). The
 * panel doesn't author its own RunRequest; it asks the parent for
 * the current one + wraps it with `n_runs` + `base_seed` + dispersions.
 *
 * UX states (Rule #94 — explicit, no opaque spinners):
 *   * idle — N picker + seed + dispersion sigmas + "Run dispersion"
 *   * running — progress message (n_runs, can't poll mid-batch yet)
 *   * completed — 4 KPIs (radial-p50 + bivariate CEP + min/max +
 *     intercept rate) + CI bounds + honest "unavailable" sentinels
 *   * error — fail-loud message + retry
 *
 * Rule #36 — every KPI tracks to `MonteCarloResponse` direct. The
 * legacy `miss_cep_m` alias is intentionally NOT rendered; the
 * panel exposes the honest `miss_radial_p50_m` (median radial)
 * + the parametric `miss_cep_bivariate_m` separately, per
 * Rule #54 (KPI name = industry formula).
 *
 * Rule #38 — when MC returns `n_valid < n_runs`, the difference is
 * shown explicitly so the operator knows the percentile sample is
 * smaller than the requested batch (degenerate trials filtered out
 * server-side).
 *
 * @req Rule #1 Rule #13 Rule #23 Rule #36 Rule #38 Rule #54 Rule #94
 */
import { computed, ref } from "vue";
import { Loader2, ScatterChart } from "lucide-vue-next";

import { t } from "@/i18n/useI18n";
import {
  runMonteCarlo,
  type MCDispersionsRequest,
  type MonteCarloResponse,
  type RunRequest,
} from "@/api/sim";
// J-CATALOG-WIRE.5.VALIDATION-CEP-MC-WIRE-UI — Phase 5 closure follow-up
// (Rule #88 disclosure proximity). The MC harness now ships catalog-
// reference CEP drift advisories on `MonteCarloResponse.warnings`. The
// shared `<RunWarningsBanner>` (Rule #23 reuse — same component the
// single-run pipeline uses on `RunResponse.warnings`) renders them
// inside this panel BELOW the KPI grid + ABOVE the reset button, so
// the advisory shares the visual region with the CEP it qualifies.
import RunWarningsBanner from "@/components/verify/RunWarningsBanner.vue";
// J-REPORT-DISP Work A — dispersion visuals (scatter + CEP ellipse +
// radial histogram + per-variable stats table). Consumes the raw
// per-trial data already on `MonteCarloResponse` (impact_xy_m +
// per_run_miss_m); zero backend (Rule #16 — the consumer was the gap).
// Self-hides every surface when its source data is absent (Rule #36).
import McDispersionPlots from "@/components/gnc/McDispersionPlots.vue";

const props = defineProps<{
  /**
   * Closure that returns the CURRENT live-comparison RunRequest
   * (same builder the `useGncLiveComparison` store uses for live
   * runs). Passing the builder by reference — not by value —
   * means we re-evaluate at the moment of the Run click, so the
   * MC batch reflects whatever knobs the operator most recently
   * tuned (no stale snapshot at panel mount).
   */
  buildRequest: () => RunRequest | null;
  /**
   * A locked catalog reference is inspection-only across Stage 3. The
   * panel may still execute transient analysis because it does not mutate
   * the catalog artifact; the inline note makes that distinction explicit.
   */
  catalogReferenceLocked?: boolean;
}>();

// ── Operator knobs (Rule #94 — sensible defaults + clear bounds) ─────

const nRuns = ref<number>(20);
const baseSeed = ref<number>(42);

// Per-trial physical dispersions. Default 0 (no scatter) so a casual
// run produces a smoke-test batch. Operator dials up to taste.
//
// The complete operator catalog is 38 sigmas across 7 groups (founding +
// mass/inertia + initial conditions + propulsion + aero + atmosphere).
// Each sigma applies only when its override surface is present (Rule #16);
// the server discloses skip honestly via the response note (Rule #36).
const windSigmaMps = ref<number>(0);
const pitchSigmaDeg = ref<number>(0);
const headingSigmaDeg = ref<number>(0);
const massSigmaPct = ref<number>(0);
const cgSigmaM = ref<number>(0);
const aeroDragPct = ref<number>(0);
// L — mass + inertia
const inertiaSigmaPct = ref<number>(0);
const propellantMassSigmaPct = ref<number>(0);
// J-MC.15-PHASE17-LN — CG asymmetry (#1 control-loss source per AIAA-S-120A §5.2.3)
const cgOffsetLateralSigmaM = ref<number>(0);
const cgOffsetVerticalSigmaM = ref<number>(0);
// M — initial conditions
const launchAltitudeSigmaM = ref<number>(0);
const initialVelocitySigmaMps = ref<number>(0);
// N — thrust vector (Tier 1)
const thrustMagnitudeSigmaPct = ref<number>(0);
const ispSigmaPct = ref<number>(0);
const burnDurationSigmaPct = ref<number>(0);
// J-MC.15-PHASE17-LN — Thrust misalignment (#2 control-loss source per AIAA-S-120A §5.2.4)
const thrustMisalignmentPitchSigmaDeg = ref<number>(0);
const thrustMisalignmentYawSigmaDeg = ref<number>(0);
// J-MC.15-PHASE16-K — Aero CN + CM multiplier dispersions (±15% wind-tunnel vs CFD)
const cnAlphaSigmaPct = ref<number>(0);
const cmQSigmaPct = ref<number>(0);
// J-MC.AERO.TIER2 — derivative + correction dispersions
const cyBetaSigmaPct = ref<number>(0);
const clPSigmaPct = ref<number>(0);
const cnRSigmaPct = ref<number>(0);
const cnDeltaSigmaPct = ref<number>(0);
const cmDeltaSigmaPct = ref<number>(0);
const cpShiftSigmaM = ref<number>(0);
const magnusSigmaPct = ref<number>(0);
const baseDragSigmaPct = ref<number>(0);
const compressibilitySigmaPct = ref<number>(0);
const finEffectivenessSigmaPct = ref<number>(0);
// O — atmosphere (founding Phase 15)
const surfaceTemperatureSigmaC = ref<number>(0);
const surfacePressureSigmaHpa = ref<number>(0);
// J-MC.15-PHASE18 — 7 atmospheric Tier-1 dispersions
const windDirectionSigmaDeg = ref<number>(0);
const windVerticalSigmaMps = ref<number>(0);
const headwindBiasSigmaMps = ref<number>(0);
const windProfileMagnitudeSigmaPct = ref<number>(0);
const windProfileDirectionSigmaDeg = ref<number>(0);
const windShearSigmaPct = ref<number>(0);
const launchLatitudeSigmaDeg = ref<number>(0);

// ── State machine ────────────────────────────────────────────────────

type LocalState = "idle" | "running" | "completed" | "error";

const state = ref<LocalState>("idle");
const result = ref<MonteCarloResponse | null>(null);
const errorMessage = ref<string | null>(null);

const canStart = computed<boolean>(
  () =>
    state.value !== "running" && nRuns.value >= 2,
);

async function start(): Promise<void> {
  if (!canStart.value) return;
  const baseRun = props.buildRequest();
  if (baseRun === null) {
    state.value = "error";
    errorMessage.value = t("gncMc.errorNoRun");
    return;
  }
  state.value = "running";
  result.value = null;
  errorMessage.value = null;
  try {
    // Build dispersions object — only forward sigmas the operator
    // actually authored (> 0). The server's MCDispersions allows
    // every field optional + defaults to 0 ⇒ untouched draft is
    // bit-exact with a zero-dispersion batch (Rule #20).
    const dispersions: MCDispersionsRequest = {};
    if (windSigmaMps.value > 0) dispersions.wind_sigma_mps = windSigmaMps.value;
    if (pitchSigmaDeg.value > 0)
      dispersions.launch_pitch_sigma_deg = pitchSigmaDeg.value;
    if (headingSigmaDeg.value > 0)
      dispersions.launch_heading_sigma_deg = headingSigmaDeg.value;
    if (massSigmaPct.value > 0) dispersions.mass_sigma_pct = massSigmaPct.value;
    if (cgSigmaM.value > 0) dispersions.cg_sigma_m = cgSigmaM.value;
    if (aeroDragPct.value > 0) dispersions.aero_drag_pct = aeroDragPct.value;
    // J-MC.15-PHASE15 — 7 new sigmas
    if (inertiaSigmaPct.value > 0)
      dispersions.inertia_sigma_pct = inertiaSigmaPct.value;
    if (propellantMassSigmaPct.value > 0)
      dispersions.propellant_mass_sigma_pct = propellantMassSigmaPct.value;
    if (launchAltitudeSigmaM.value > 0)
      dispersions.launch_altitude_sigma_m = launchAltitudeSigmaM.value;
    if (initialVelocitySigmaMps.value > 0)
      dispersions.initial_velocity_sigma_mps = initialVelocitySigmaMps.value;
    if (thrustMagnitudeSigmaPct.value > 0)
      dispersions.thrust_magnitude_sigma_pct = thrustMagnitudeSigmaPct.value;
    if (ispSigmaPct.value > 0)
      dispersions.isp_sigma_pct = ispSigmaPct.value;
    if (burnDurationSigmaPct.value > 0)
      dispersions.burn_duration_sigma_pct = burnDurationSigmaPct.value;
    if (surfaceTemperatureSigmaC.value > 0)
      dispersions.surface_temperature_sigma_c = surfaceTemperatureSigmaC.value;
    if (surfacePressureSigmaHpa.value > 0)
      dispersions.surface_pressure_sigma_hpa = surfacePressureSigmaHpa.value;
    // J-MC.15-PHASE17-LN — CG asymmetry + thrust misalignment (4 sigmas)
    if (cgOffsetLateralSigmaM.value > 0)
      dispersions.cg_offset_lateral_sigma_m = cgOffsetLateralSigmaM.value;
    if (cgOffsetVerticalSigmaM.value > 0)
      dispersions.cg_offset_vertical_sigma_m = cgOffsetVerticalSigmaM.value;
    if (thrustMisalignmentPitchSigmaDeg.value > 0)
      dispersions.thrust_misalignment_pitch_sigma_deg =
        thrustMisalignmentPitchSigmaDeg.value;
    if (thrustMisalignmentYawSigmaDeg.value > 0)
      dispersions.thrust_misalignment_yaw_sigma_deg =
        thrustMisalignmentYawSigmaDeg.value;
    // J-MC.15-PHASE16-K — Aero multiplier dispersions (always applies, no override needed)
    if (cnAlphaSigmaPct.value > 0)
      dispersions.cn_alpha_sigma_pct = cnAlphaSigmaPct.value;
    if (cmQSigmaPct.value > 0) dispersions.cm_q_sigma_pct = cmQSigmaPct.value;
    // J-MC.AERO.TIER2 — all ten fields reach their matching RunRequest
    // multiplier/offset. Magnus is physically consumed by the spin model.
    if (cyBetaSigmaPct.value > 0)
      dispersions.cy_beta_sigma_pct = cyBetaSigmaPct.value;
    if (clPSigmaPct.value > 0)
      dispersions.cl_p_sigma_pct = clPSigmaPct.value;
    if (cnRSigmaPct.value > 0)
      dispersions.cn_r_sigma_pct = cnRSigmaPct.value;
    if (cnDeltaSigmaPct.value > 0)
      dispersions.cn_delta_sigma_pct = cnDeltaSigmaPct.value;
    if (cmDeltaSigmaPct.value > 0)
      dispersions.cm_delta_sigma_pct = cmDeltaSigmaPct.value;
    if (cpShiftSigmaM.value > 0)
      dispersions.cp_shift_sigma_m = cpShiftSigmaM.value;
    if (magnusSigmaPct.value > 0)
      dispersions.magnus_sigma_pct = magnusSigmaPct.value;
    if (baseDragSigmaPct.value > 0)
      dispersions.base_drag_sigma_pct = baseDragSigmaPct.value;
    if (compressibilitySigmaPct.value > 0)
      dispersions.compressibility_sigma_pct = compressibilitySigmaPct.value;
    if (finEffectivenessSigmaPct.value > 0)
      dispersions.fin_effectiveness_sigma_pct = finEffectivenessSigmaPct.value;
    // J-MC.15-PHASE18 — 7 atmospheric Tier-1 sigmas
    if (windDirectionSigmaDeg.value > 0)
      dispersions.wind_direction_sigma_deg = windDirectionSigmaDeg.value;
    if (windVerticalSigmaMps.value > 0)
      dispersions.wind_vertical_sigma_mps = windVerticalSigmaMps.value;
    if (headwindBiasSigmaMps.value > 0)
      dispersions.headwind_bias_sigma_mps = headwindBiasSigmaMps.value;
    if (windProfileMagnitudeSigmaPct.value > 0)
      dispersions.wind_profile_magnitude_sigma_pct =
        windProfileMagnitudeSigmaPct.value;
    if (windProfileDirectionSigmaDeg.value > 0)
      dispersions.wind_profile_direction_sigma_deg =
        windProfileDirectionSigmaDeg.value;
    if (windShearSigmaPct.value > 0)
      dispersions.wind_shear_sigma_pct = windShearSigmaPct.value;
    if (launchLatitudeSigmaDeg.value > 0)
      dispersions.launch_latitude_sigma_deg = launchLatitudeSigmaDeg.value;
    result.value = await runMonteCarlo({
      run: baseRun,
      n_runs: nRuns.value,
      base_seed: baseSeed.value,
      dispersions: Object.keys(dispersions).length > 0 ? dispersions : null,
    });
    state.value = "completed";
  } catch (err) {
    state.value = "error";
    const detail = (err as { response?: { data?: { detail?: string } } })
      .response?.data?.detail;
    errorMessage.value =
      detail ?? (err as Error).message ?? t("gncMc.errorGeneric");
  }
}

function reset(): void {
  state.value = "idle";
  result.value = null;
  errorMessage.value = null;
}

// ── Display helpers — Rule #36 + Rule #54 honest names ───────────────

function _fmt(v: number | null, unit: string, digits = 1): string {
  if (v === null || !isFinite(v)) return "—";
  return `${v.toFixed(digits)} ${unit}`;
}

const radialP50Text = computed<string>(() =>
  _fmt(result.value?.miss_radial_p50_m ?? null, "m"),
);
const bivariateCepText = computed<string>(() =>
  _fmt(result.value?.miss_cep_bivariate_m ?? null, "m"),
);
const missMinText = computed<string>(() =>
  _fmt(result.value?.miss_min_m ?? null, "m"),
);
const missMaxText = computed<string>(() =>
  _fmt(result.value?.miss_max_m ?? null, "m"),
);
const ciText = computed<string>(() => {
  const lo = result.value?.miss_radial_p50_ci_low_m;
  const hi = result.value?.miss_radial_p50_ci_high_m;
  if (lo === null || lo === undefined || !isFinite(lo)) return "—";
  if (hi === null || hi === undefined || !isFinite(hi)) return "—";
  return `[${lo.toFixed(1)} … ${hi.toFixed(1)}] m`;
});
const interceptText = computed<string>(() => {
  const v = result.value?.intercept_rate;
  if (v === null || v === undefined || !isFinite(v)) return "—";
  return `${(v * 100).toFixed(1)} %`;
});
const noiseSourcesText = computed<string>(() => {
  const sources = result.value?.noise_sources_configured ?? [];
  if (sources.length === 0) return t("gncMc.noNoiseSources");
  return sources.map((source) => t(`gncMc.noiseSource.${source}`)).join(" + ");
});

// Rule #38 — explicit "k of N" badge when some trials were filtered out.
const nValidBadge = computed<string | null>(() => {
  const r = result.value;
  if (r === null) return null;
  if (r.n_valid >= r.n_runs) return null; // every trial valid — no caveat
  return t("gncMc.nValidBadge", { valid: r.n_valid, total: r.n_runs });
});

// ── Collapse state (Rule #94). Monte Carlo opens by default so the operator
// can inspect the surface; catalog-reference mode disables the controls.
const isOpen = ref<boolean>(true);
function onToggle(event: Event): void {
  isOpen.value = (event.target as HTMLDetailsElement).open;
}
</script>

<template>
  <section
    class="mc-panel"
    data-rule94-surface="gnc-monte-carlo"
    data-testid="gnc-monte-carlo-panel"
  >
    <details
      :open="isOpen"
      @toggle="onToggle"
      data-state="root"
      class="mc-root"
    >
      <!-- ── Header (summary — open by default; user may collapse) ───── -->
      <summary class="mc-summary" data-state="header">
        <span class="mc-summary-icon">
          <ScatterChart :size="14" aria-hidden="true" />
        </span>
        <span class="mc-summary-copy">
          <h4 class="mc-summary-title">
            {{ t("gncMc.title") }}
          </h4>
          <span class="mc-summary-sub">{{ t("gncMc.summary") }}</span>
        </span>
        <span class="mc-summary-pills" aria-hidden="true">
          <span class="mc-pill">N {{ nRuns }}</span>
          <span class="mc-pill">seed {{ baseSeed }}</span>
        </span>
        <span v-if="nValidBadge" class="mc-valid-badge" data-state="n-valid">{{
          nValidBadge
        }}</span>
        <span class="mc-collapse">
          {{ isOpen ? t("gncMc.collapse") : t("gncMc.expand") }}
        </span>
      </summary>

      <!-- ── Idle — knobs + start CTA ─────────────────────────────────── -->
      <div v-if="state === 'idle'" class="mc-idle" data-state="idle">
        <p
          v-if="props.catalogReferenceLocked"
          class="mc-catalog-note"
          data-state="catalog-analysis-note"
        >
          {{ t("gncMc.catalogReferenceAnalysisNote") }}
        </p>

        <!-- Batch knobs -->
        <div class="mc-runbar">
          <p class="mc-copy">
            {{ t("gncMc.idleNote") }}
          </p>
          <div class="mc-batch-row">
            <label class="mc-batch-field">
              <span class="text-text-muted">{{ t("gncMc.nRunsLabel") }}</span>
              <input
                v-model.number="nRuns"
                type="number"
                step="10"
                min="2"
                max="1000"
                data-field="n-runs"
                class="mc-number-input"
              />
            </label>
            <label class="mc-batch-field">
              <span class="text-text-muted">{{
                t("gncMc.baseSeedLabel")
              }}</span>
              <input
                v-model.number="baseSeed"
                type="number"
                step="1"
                min="0"
                data-field="base-seed"
                class="mc-number-input"
              />
            </label>
          </div>
        </div>

        <!--
        Seven grouped expandable panels for all 38 server-authoritative sigmas.
        Rule #94 operator-decision-support: cognitive load managed via
        progressive disclosure (≤7 fields visible at once, Miller 7±2),
        Aero+Atmosphere group expanded by default (most-tuned dimension).
      -->

        <!-- Group 1 — Atmosphere & winds (most common, expanded by default) -->
        <details class="mc-group" data-section="dispersions-atmosphere" open>
          <summary>{{ t("gncMc.dispersionsAtmosphereLabel") }}</summary>
          <div class="mc-field-grid">
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_wind (m/s)</span>
              <input
                v-model.number="windSigmaMps"
                type="number"
                step="0.5"
                min="0"
                max="100"
                data-field="wind-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_drag (%)</span>
              <input
                v-model.number="aeroDragPct"
                type="number"
                step="1"
                min="0"
                max="50"
                data-field="drag-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_temp (°C)</span>
              <input
                v-model.number="surfaceTemperatureSigmaC"
                type="number"
                step="1"
                min="0"
                max="20"
                data-field="surface-temp-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_press (hPa)</span>
              <input
                v-model.number="surfacePressureSigmaHpa"
                type="number"
                step="1"
                min="0"
                max="50"
                data-field="surface-pressure-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
          </div>
        </details>

        <!-- Group 2 — Initial conditions (launch geometry + velocity) -->
        <details class="mc-group" data-section="dispersions-ic">
          <summary>{{ t("gncMc.dispersionsICLabel") }}</summary>
          <div class="mc-field-grid">
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_pitch (°)</span>
              <input
                v-model.number="pitchSigmaDeg"
                type="number"
                step="0.1"
                min="0"
                max="30"
                data-field="pitch-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_heading (°)</span>
              <input
                v-model.number="headingSigmaDeg"
                type="number"
                step="0.1"
                min="0"
                max="30"
                data-field="heading-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_alt (m)</span>
              <input
                v-model.number="launchAltitudeSigmaM"
                type="number"
                step="10"
                min="0"
                max="500"
                data-field="launch-altitude-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_v0 (m/s)</span>
              <input
                v-model.number="initialVelocitySigmaMps"
                type="number"
                step="1"
                min="0"
                max="100"
                data-field="initial-velocity-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
          </div>
        </details>

        <!-- Group 3 — Mass + inertia (requires mass_override or stages_override.mass_properties) -->
        <details class="mc-group" data-section="dispersions-mass">
          <summary>{{ t("gncMc.dispersionsMassLabel") }}</summary>
          <div class="mc-field-grid">
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_mass (%)</span>
              <input
                v-model.number="massSigmaPct"
                type="number"
                step="0.5"
                min="0"
                max="50"
                data-field="mass-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_CG (m)</span>
              <input
                v-model.number="cgSigmaM"
                type="number"
                step="0.01"
                min="0"
                max="1"
                data-field="cg-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_I (%)</span>
              <input
                v-model.number="inertiaSigmaPct"
                type="number"
                step="0.5"
                min="0"
                max="50"
                data-field="inertia-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <!--
            J-MC.15-PHASE17-LN — CG asymmetry (Y/Z offsets). The #1 source
            of control-loss in tactical missiles (AIAA-S-120A §5.2.3 —
            permanent roll-torque + asymmetric drag). Envelope ±0.1 m σ
            covers the realistic build-tolerance band.
          -->
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_CG_Y (m)</span>
              <input
                v-model.number="cgOffsetLateralSigmaM"
                type="number"
                step="0.005"
                min="0"
                max="0.1"
                data-field="cg-offset-lateral-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_CG_Z (m)</span>
              <input
                v-model.number="cgOffsetVerticalSigmaM"
                type="number"
                step="0.005"
                min="0"
                max="0.1"
                data-field="cg-offset-vertical-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
          </div>
        </details>

        <!-- Group 4 — Thrust + propulsion (requires propulsion_override) -->
        <details class="mc-group" data-section="dispersions-thrust">
          <summary>{{ t("gncMc.dispersionsThrustLabel") }}</summary>
          <div class="mc-field-grid">
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_prop (%)</span>
              <input
                v-model.number="propellantMassSigmaPct"
                type="number"
                step="0.5"
                min="0"
                max="20"
                data-field="propellant-mass-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_thrust (%)</span>
              <input
                v-model.number="thrustMagnitudeSigmaPct"
                type="number"
                step="0.5"
                min="0"
                max="10"
                data-field="thrust-magnitude-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_ISP (%)</span>
              <input
                v-model.number="ispSigmaPct"
                type="number"
                step="0.5"
                min="0"
                max="20"
                data-field="isp-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_burn (%)</span>
              <input
                v-model.number="burnDurationSigmaPct"
                type="number"
                step="0.5"
                min="0"
                max="15"
                data-field="burn-duration-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <!--
            J-MC.15-PHASE17-LN — Thrust vector misalignment (pitch/yaw).
            The #2 source of control-loss in tactical missiles
            (AIAA-S-120A §5.2.4 — rocket flies in an arc instead of
            straight). Envelope ±1° σ per axis covers tactical build
            tolerance + adversarial range.
          -->
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_T-pitch (°)</span>
              <input
                v-model.number="thrustMisalignmentPitchSigmaDeg"
                type="number"
                step="0.05"
                min="0"
                max="1"
                data-field="thrust-misalignment-pitch-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_T-yaw (°)</span>
              <input
                v-model.number="thrustMisalignmentYawSigmaDeg"
                type="number"
                step="0.05"
                min="0"
                max="1"
                data-field="thrust-misalignment-yaw-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
          </div>
        </details>

        <!--
        Group 5 — Aero CN + CM multiplier dispersions (J-MC.15-PHASE16-K).
        Always-applies (no override surface required — the multipliers
        are top-level RunRequest fields with default 1.0). Models the
        ±15% wind-tunnel vs CFD vs flight-test uncertainty on CN_alpha
        + CM_q (the dominant components of the aero pitch-moment).
      -->
        <details class="mc-group" data-section="dispersions-aero">
          <summary>{{ t("gncMc.dispersionsAeroLabel") }}</summary>
          <div class="mc-field-grid mc-field-grid-compact">
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_CN (%)</span>
              <input
                v-model.number="cnAlphaSigmaPct"
                type="number"
                step="1"
                min="0"
                max="30"
                data-field="cn-alpha-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_CM (%)</span>
              <input
                v-model.number="cmQSigmaPct"
                type="number"
                step="1"
                min="0"
                max="30"
                data-field="cm-q-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
          </div>
        </details>

        <!--
        Group 6 — Aero Tier-2 derivative / correction dispersions.
        These reach the matching C++ aero multiplier or CP offset. Magnus
        applies through SpinStabilizationModel when a spin model is active.
      -->
        <details class="mc-group" data-section="dispersions-aero-tier2">
          <summary>{{ t("gncMc.dispersionsAeroTier2Label") }}</summary>
          <div class="mc-field-grid">
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_CYβ (%)</span>
              <input
                v-model.number="cyBetaSigmaPct"
                type="number"
                step="1"
                min="0"
                max="50"
                data-field="cy-beta-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_Clp (%)</span>
              <input
                v-model.number="clPSigmaPct"
                type="number"
                step="1"
                min="0"
                max="50"
                data-field="cl-p-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_Cnr (%)</span>
              <input
                v-model.number="cnRSigmaPct"
                type="number"
                step="1"
                min="0"
                max="50"
                data-field="cn-r-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_CNδ (%)</span>
              <input
                v-model.number="cnDeltaSigmaPct"
                type="number"
                step="1"
                min="0"
                max="50"
                data-field="cn-delta-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_CMδ (%)</span>
              <input
                v-model.number="cmDeltaSigmaPct"
                type="number"
                step="1"
                min="0"
                max="50"
                data-field="cm-delta-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_CP (m)</span>
              <input
                v-model.number="cpShiftSigmaM"
                type="number"
                step="0.01"
                min="0"
                max="0.5"
                data-field="cp-shift-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label
              class="flex items-center justify-between gap-1.5"
              :title="t('gncMc.magnusHint')"
            >
              <span class="text-text-muted">σ_Magnus (%)</span>
              <input
                v-model.number="magnusSigmaPct"
                type="number"
                step="1"
                min="0"
                max="50"
                data-field="magnus-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_base drag (%)</span>
              <input
                v-model.number="baseDragSigmaPct"
                type="number"
                step="1"
                min="0"
                max="50"
                data-field="base-drag-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_compress. (%)</span>
              <input
                v-model.number="compressibilitySigmaPct"
                type="number"
                step="1"
                min="0"
                max="50"
                data-field="compressibility-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_fin eff. (%)</span>
              <input
                v-model.number="finEffectivenessSigmaPct"
                type="number"
                step="1"
                min="0"
                max="50"
                data-field="fin-effectiveness-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
          </div>
        </details>

        <!--
        Group 7 — Atmospheric Tier-1 dispersions (J-MC.15-PHASE18).
        Wind direction + vertical + headwind bias always-apply (rotate /
        offset the wind_ned vector). Wind-profile magnitude / direction /
        shear apply only when a wind_profile is authored (Rule #36 honest
        skip otherwise). Launch latitude always applies with ISA 24.5°
        pre-fill on legacy None.
      -->
        <details class="mc-group" data-section="dispersions-atmosphere-extra">
          <summary>{{ t("gncMc.dispersionsAtmosphereExtraLabel") }}</summary>
          <div class="mc-field-grid">
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_winddir (°)</span>
              <input
                v-model.number="windDirectionSigmaDeg"
                type="number"
                step="1"
                min="0"
                max="90"
                data-field="wind-direction-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_w_vert (m/s)</span>
              <input
                v-model.number="windVerticalSigmaMps"
                type="number"
                step="0.5"
                min="0"
                max="30"
                data-field="wind-vertical-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_headwind (m/s)</span>
              <input
                v-model.number="headwindBiasSigmaMps"
                type="number"
                step="0.5"
                min="0"
                max="30"
                data-field="headwind-bias-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_w_prof (%)</span>
              <input
                v-model.number="windProfileMagnitudeSigmaPct"
                type="number"
                step="1"
                min="0"
                max="50"
                data-field="wind-profile-magnitude-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_w_dir (°)</span>
              <input
                v-model.number="windProfileDirectionSigmaDeg"
                type="number"
                step="1"
                min="0"
                max="90"
                data-field="wind-profile-direction-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_shear (%)</span>
              <input
                v-model.number="windShearSigmaPct"
                type="number"
                step="1"
                min="0"
                max="100"
                data-field="wind-shear-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">σ_lat (°)</span>
              <input
                v-model.number="launchLatitudeSigmaDeg"
                type="number"
                step="0.1"
                min="0"
                max="5"
                data-field="launch-latitude-sigma"
                class="w-14 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
          </div>
        </details>

        <div class="mc-actions">
          <button
            type="button"
            class="mc-start-button"
            data-action="start"
            :disabled="!canStart"
            @click="start"
          >
            {{ t("gncMc.start") }}
          </button>
        </div>
      </div>

      <!-- ── Running — explicit progress message ─────────────────────── -->
      <div v-if="state === 'running'" class="mc-running" data-state="running">
        <Loader2 :size="12" class="mc-spinner" aria-hidden="true" />
        <span>{{ t("gncMc.runningNote", { n: nRuns }) }}</span>
      </div>

      <!-- ── Completed — KPI grid (Rule #36 honest) ──────────────────── -->
      <div
        v-if="state === 'completed' && result"
        class="mc-results"
        data-state="completed"
      >
        <div class="mc-kpi-grid">
          <div class="mc-kpi-card">
            <div class="mc-kpi-label">{{ t("gncMc.radialP50Label") }}</div>
            <div class="mc-kpi-value" data-kpi="radial-p50">
              {{ radialP50Text }}
            </div>
          </div>
          <div class="mc-kpi-card">
            <div class="mc-kpi-label">{{ t("gncMc.bivariateCepLabel") }}</div>
            <div class="mc-kpi-value" data-kpi="bivariate-cep">
              {{ bivariateCepText }}
            </div>
          </div>
          <div class="mc-kpi-card">
            <div class="mc-kpi-label">{{ t("gncMc.interceptLabel") }}</div>
            <div class="mc-kpi-value" data-kpi="intercept">
              {{ interceptText }}
            </div>
          </div>
          <div class="mc-kpi-card">
            <div class="mc-kpi-label">{{ t("gncMc.minMaxLabel") }}</div>
            <div class="mc-kpi-value" data-kpi="min-max">
              {{ missMinText }} / {{ missMaxText }}
            </div>
          </div>
        </div>
        <p class="mc-result-note" data-state="ci">
          {{ t("gncMc.ciLabel") }}: <span>{{ ciText }}</span>
        </p>
        <p
          v-if="result.sampling_advisory"
          class="mc-advisory"
          data-state="advisory"
        >
          {{ result.sampling_advisory }}
        </p>
        <p v-if="result.note" class="mc-result-note" data-state="note">
          {{ result.note }}
        </p>
        <p class="mc-result-note" data-state="noise-sources">
          {{ t("gncMc.noiseSourcesLabel") }}: {{ noiseSourcesText }}
        </p>
        <!--
        J-REPORT-DISP Work A — dispersion visuals. The 4 KPIs above are
        the aggregate; these plots expose the raw per-trial distribution
        (impact scatter + 50% CEP ellipse + radial-miss histogram +
        per-variable stats table) from `impact_xy_m` + `per_run_miss_m`.
        Every surface self-hides when its source is absent (Rule #36);
        no backend change (Rule #16 — the data was always on the wire).
      -->
        <McDispersionPlots :result="result" />
        <!--
        J-CATALOG-WIRE.5.VALIDATION-CEP-MC-WIRE-UI — Phase 5 closure
        follow-up. Catalog-reference CEP drift advisories surfaced by
        the new `MonteCarloResponse.warnings` field (Rule #98 + #19
        + #34). Renders inline with the CEP KPI grid (Rule #88
        disclosure proximity — the operator sees the published-spec
        comparison next to the measured value, not in a separate
        page-level banner). Empty array ⇒ banner self-hides (the
        component's `v-if="hasAny"` short-circuits) so a healthy MC
        produces no visual clutter. Same `<RunWarningsBanner>` used
        by `SimWizardLayout.vue` on `RunResponse.warnings` (Rule #23
        single component, two surfaces).
      -->
        <RunWarningsBanner
          v-if="result.warnings && result.warnings.length > 0"
          :warnings="result.warnings"
          :title="t('gncMc.warningsTitle')"
          data-testid="gnc-mc-warnings"
        />
        <div class="mc-actions mc-actions-left">
          <button
            type="button"
            class="mc-reset-button"
            data-action="reset"
            @click="reset"
          >
            {{ t("gncMc.reset") }}
          </button>
        </div>
      </div>

      <!-- ── Error — fail-loud (Rule #13) ────────────────────────────── -->
      <div
        v-if="state === 'error'"
        class="mc-error"
        role="alert"
        data-state="error"
      >
        <p>
          {{ t("gncMc.errorLabel") }}
          <span class="opacity-70">({{ errorMessage }})</span>
        </p>
        <button
          type="button"
          class="mc-reset-button"
          data-action="retry"
          @click="reset"
        >
          {{ t("gncMc.retry") }}
        </button>
      </div>
    </details>
  </section>
</template>

<style scoped>
.mc-panel {
  container-type: inline-size;
  width: min(100%, 46rem);
  margin-inline: auto;
}

.mc-root {
  display: block;
  overflow: hidden;
  border: 1px solid rgb(55 178 207 / 0.3);
  border-radius: 8px;
  background:
    linear-gradient(180deg, rgb(255 255 255 / 0.025), transparent 7rem),
    rgb(11 12 14 / 0.94);
}

.mc-summary {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto auto auto;
  align-items: center;
  gap: 0.65rem;
  min-height: 3.75rem;
  padding: 0.75rem 0.9rem;
  cursor: pointer;
  list-style: none;
  border-bottom: 1px solid rgb(255 255 255 / 0.06);
}

.mc-summary::-webkit-details-marker {
  display: none;
}

.mc-summary-icon {
  display: grid;
  width: 1.75rem;
  height: 1.75rem;
  place-items: center;
  border: 1px solid rgb(71 207 238 / 0.32);
  border-radius: 7px;
  color: rgb(103 221 244);
  background: rgb(71 207 238 / 0.09);
}

.mc-summary-copy {
  min-width: 0;
}

.mc-summary-title {
  margin: 0;
  color: rgb(239 244 248);
  font-size: 0.82rem;
  font-weight: 650;
  line-height: 1.2;
  letter-spacing: 0;
}

.mc-summary-sub {
  display: block;
  margin-top: 0.15rem;
  overflow: hidden;
  color: rgb(154 164 178);
  font-size: 0.68rem;
  letter-spacing: 0;
  line-height: 1.35;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mc-summary-pills {
  display: flex;
  gap: 0.35rem;
}

.mc-pill,
.mc-valid-badge {
  display: inline-flex;
  align-items: center;
  min-height: 1.45rem;
  padding: 0 0.45rem;
  border: 1px solid rgb(255 255 255 / 0.1);
  border-radius: 999px;
  color: rgb(196 205 216);
  background: rgb(255 255 255 / 0.035);
  font-family:
    ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono",
    monospace;
  font-size: 0.66rem;
  letter-spacing: 0;
  white-space: nowrap;
}

.mc-valid-badge {
  border-color: rgb(245 199 69 / 0.42);
  color: rgb(251 215 101);
  background: rgb(245 199 69 / 0.09);
}

.mc-collapse {
  color: rgb(128 139 153);
  font-size: 0.68rem;
  letter-spacing: 0;
  white-space: nowrap;
}

.mc-idle,
.mc-results,
.mc-running,
.mc-error {
  padding: 0.85rem 0.9rem 0.95rem;
}

.mc-idle {
  display: grid;
  gap: 0.72rem;
}

.mc-catalog-note {
  margin: 0;
  border-left: 2px solid rgb(245 199 69);
  border-radius: 0 7px 7px 0;
  background: rgb(245 199 69 / 0.08);
  color: rgb(239 220 162);
  padding: 0.58rem 0.75rem;
  font-size: 0.69rem;
  line-height: 1.5;
  letter-spacing: 0;
}

.mc-runbar {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(14rem, 18rem);
  gap: 0.8rem;
  align-items: end;
  padding: 0.78rem;
  border: 1px solid rgb(255 255 255 / 0.075);
  border-radius: 7px;
  background:
    linear-gradient(90deg, rgb(71 207 238 / 0.055), transparent 58%),
    rgb(255 255 255 / 0.025);
}

.mc-copy {
  margin: 0;
  max-width: 43rem;
  color: rgb(168 178 191);
  font-size: 0.7rem;
  line-height: 1.58;
  letter-spacing: 0;
}

.mc-batch-row {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.55rem;
}

.mc-batch-field {
  display: grid;
  min-width: 0;
  gap: 0.24rem;
  color: rgb(148 160 174);
  font-size: 0.66rem;
  letter-spacing: 0;
}

.mc-number-input,
.mc-field-grid input {
  width: 100%;
  min-width: 0;
  height: 1.75rem;
  border: 1px solid rgb(255 255 255 / 0.1);
  border-radius: 6px;
  background: rgb(3 5 7 / 0.75);
  color: rgb(242 247 250);
  font-family:
    ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono",
    monospace;
  font-size: 0.73rem;
  letter-spacing: 0;
  text-align: right;
}

.mc-number-input {
  padding-inline: 0.55rem;
}

.mc-field-grid input {
  padding-inline: 0.45rem;
}

.mc-number-input:focus,
.mc-field-grid input:focus {
  outline: none;
  border-color: rgb(71 207 238 / 0.72);
  box-shadow: 0 0 0 1px rgb(71 207 238 / 0.18);
}

.mc-group {
  overflow: hidden;
  border: 1px solid rgb(255 255 255 / 0.085);
  border-radius: 7px;
  background: rgb(255 255 255 / 0.025);
}

.mc-group summary {
  display: flex;
  align-items: center;
  min-height: 2.35rem;
  padding: 0.55rem 0.68rem;
  cursor: pointer;
  color: rgb(166 177 191);
  font-size: 0.68rem;
  line-height: 1.35;
  letter-spacing: 0;
  list-style: none;
}

.mc-group summary::-webkit-details-marker {
  display: none;
}

.mc-group[open] summary {
  border-bottom: 1px solid rgb(255 255 255 / 0.065);
  color: rgb(220 229 237);
  background: rgb(255 255 255 / 0.022);
}

.mc-field-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(9rem, 1fr));
  gap: 0.55rem 0.65rem;
  padding: 0.65rem 0.68rem 0.72rem;
}

.mc-field-grid-compact {
  grid-template-columns: repeat(2, minmax(9rem, 1fr));
}

.mc-field-grid label {
  display: grid !important;
  grid-template-columns: minmax(0, 1fr) 4.35rem;
  align-items: center;
  min-width: 0;
  gap: 0.55rem;
  font-size: 0.67rem;
  letter-spacing: 0;
}

.mc-field-grid span {
  min-width: 0;
  overflow: hidden;
  color: rgb(148 160 174) !important;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mc-actions {
  display: flex;
  justify-content: flex-end;
  padding-top: 0.1rem;
}

.mc-actions-left {
  justify-content: flex-start;
  padding-top: 0.25rem;
}

.mc-start-button {
  min-height: 2rem;
  border: 1px solid rgb(71 207 238 / 0.45);
  border-radius: 7px;
  background: rgb(71 207 238 / 0.12);
  color: rgb(143 234 250);
  padding: 0 0.8rem;
  font-size: 0.72rem;
  font-weight: 650;
  letter-spacing: 0;
  transition:
    border-color 140ms ease,
    background 140ms ease,
    color 140ms ease;
}

.mc-start-button:hover {
  border-color: rgb(71 207 238 / 0.7);
  background: rgb(71 207 238 / 0.18);
}

.mc-start-button:disabled {
  cursor: not-allowed;
  opacity: 0.42;
}

.mc-running {
  display: flex;
  align-items: center;
  gap: 0.55rem;
  color: rgb(184 195 207);
  font-size: 0.72rem;
}

.mc-spinner {
  color: rgb(103 221 244);
  animation: mc-spin 1s linear infinite;
}

.mc-results {
  display: grid;
  gap: 0.72rem;
}

.mc-kpi-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 0.55rem;
}

.mc-kpi-card {
  min-width: 0;
  border: 1px solid rgb(255 255 255 / 0.085);
  border-radius: 7px;
  background: rgb(255 255 255 / 0.025);
  padding: 0.62rem 0.68rem;
}

.mc-kpi-label {
  overflow: hidden;
  color: rgb(143 155 169);
  font-size: 0.65rem;
  letter-spacing: 0;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mc-kpi-value {
  margin-top: 0.25rem;
  color: rgb(240 246 250);
  font-family:
    ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono",
    monospace;
  font-size: 0.9rem;
  letter-spacing: 0;
}

.mc-result-note,
.mc-advisory {
  margin: 0;
  color: rgb(151 163 178);
  font-size: 0.69rem;
  line-height: 1.45;
  letter-spacing: 0;
}

.mc-result-note span {
  color: rgb(221 230 238);
  font-family:
    ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono",
    monospace;
}

.mc-advisory {
  color: rgb(242 204 101);
}

.mc-reset-button {
  border: 0;
  background: transparent;
  color: rgb(125 210 230);
  padding: 0;
  font-size: 0.7rem;
  letter-spacing: 0;
}

.mc-reset-button:hover {
  color: rgb(169 235 248);
  text-decoration: underline;
}

.mc-error {
  display: grid;
  gap: 0.42rem;
  color: rgb(255 133 133);
  font-size: 0.72rem;
  line-height: 1.45;
}

.mc-error p {
  margin: 0;
}

@container (max-width: 42rem) {
  .mc-summary {
    grid-template-columns: auto minmax(0, 1fr) auto;
  }

  .mc-summary-pills,
  .mc-valid-badge {
    display: none;
  }

  .mc-runbar {
    grid-template-columns: 1fr;
  }

  .mc-field-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .mc-kpi-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@container (max-width: 30rem) {
  .mc-summary {
    gap: 0.5rem;
    padding-inline: 0.75rem;
  }

  .mc-collapse {
    display: none;
  }

  .mc-idle,
  .mc-results,
  .mc-running,
  .mc-error {
    padding-inline: 0.72rem;
  }

  .mc-batch-row,
  .mc-field-grid,
  .mc-field-grid-compact,
  .mc-kpi-grid {
    grid-template-columns: 1fr;
  }

  .mc-field-grid label {
    grid-template-columns: minmax(0, 1fr) 4.75rem;
  }
}

@keyframes mc-spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
