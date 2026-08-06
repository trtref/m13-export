<script setup lang="ts">
/**
 * R4.5.1 — Live HUD overlay for the Cinema viewer.
 *
 * Reads from the snapshot of either ``useSimLoop`` (Live mode) or the
 * trajectory scrubber (Replay mode) and renders the source-backed HUD KPIs
 * over the 3D canvas.
 * The component is data-source-agnostic: pass a ``snapshot`` prop and it
 * does the rest. Glassmorphism styling sits cleanly over Three.js scenes
 * without stealing focus from the rocket itself.
 *
 * KPIs: core flight state plus source-backed propulsion/aero/atmosphere
 * diagnostics when the replay sample carries them. Missing legacy/mock
 * fields render the shared `—` sentinel instead of fabricated zeros.
 *   1. t            — sim time (s)
 *   2. altitude     — m
 *   3. speed        — m/s (|vel_ned|)
 *   4. mach         — dimensionless (estimated from altitude band)
 *   5. g-load       — body acceleration / 9.80665
 *   6. mass         — kg
 *   7. q            — dynamic pressure (Pa, ½·ρ·v²)
 *   8. flight-phase — string label
 *   9+. propulsion/aero/atmosphere diagnostics when present on the sample
 *
 * The HUD is *passive* — it never mutates the simulator. Operator
 * override is intentionally not surfaced (per the 2026-05-10 design
 * pivot: the autopilot is the sole controller).
 *
 * @req SR-UX-067 HUD ≥ 8 KPIs synchronised with the 3D scene
 */
import { computed } from "vue";
import {
  Activity,
  AlertTriangle,
  ChevronLeft,
  ChevronRight,
  Clock,
  Compass,
  Droplet,
  Flag,
  Gauge,
  MapPin,
  Move,
  Mountain,
  RotateCcw,
  Route,
  Wind,
  Zap,
} from "lucide-vue-next";

import type { DesignSpec, SnapshotJs } from "@/lib/wasm/types";
import type { SchedulerRatesRequest } from "@/api/sim";
import { fmtCompact, modeBadge, projectHud } from "./useSimHud";
import SimHudSourceBadge, { type SimHudSource } from "./SimHudSourceBadge.vue";
import RunSchedulerRatesChip from "@/components/verify/RunSchedulerRatesChip.vue";
import { t } from "@/i18n/useI18n";

interface Props {
  /** Latest sim snapshot, or null when no run has produced data yet. */
  snapshot: SnapshotJs | null;
  /** Liveness badge — controls the colour of the top-left "LIVE" pill.
   *  ``replay`` shows a neutral grey; ``live`` shows pulsing red. */
  mode?: "live" | "replay" | "idle";
  /** When the autopilot is in saturation, dim the fin icons. */
  highlightSaturation?: boolean;
  /**
   * J-EXPERT-D2.RULE88 (2026-06-05) — Rule #88 Disclosure Proximity
   * Discipline. The parent (Cinema) computes which source variant
   * applies to the CURRENT snapshot and passes it here so the badge
   * lives INSIDE the same KPI grid card as the KPI blocks. The
   * pre-fix HUD was `data-source-agnostic` (its own docstring said so),
   * which is exactly the F-EXPERT-D2 root cause: numbers without a
   * source tag in the same visual region.
   *
   * `'idle'` (default) hides the badge entirely so a fresh mount with
   * no data does not show a stale source claim.
   */
  source?: SimHudSource;
  /** Optional human-readable vehicle name shown on the source badge. */
  sourceVehicleName?: string | null;
  // J-CINEMA.2.2 — the user's vehicle so the fuel% KPI derives total
  // propellant + dry mass from it instead of the default-factory constants.
  vehicleSpec?: DesignSpec | null;
  /**
   * J-PIPELINE.E2E.13.3 - echoed scheduler cadence for the run that
   * produced the HUD KPIs. Rendered in-card beside the source badge so
   * Cinema keeps Rule #88 disclosure proximity.
   */
  schedulerRates?: SchedulerRatesRequest | null;
  /** Opt-in instrument drawer controls. Other SimHud consumers stay static. */
  collapsible?: boolean;
  /** Controlled collapsed state so Cinema can preserve it across view swaps. */
  collapsed?: boolean;
  collapseLabel?: string;
  expandLabel?: string;
  panelId?: string;
  /** Hide the mode/phase header when the host already exposes that status. */
  showHeaderBadges?: boolean;
  /** Reserve the lower-center transport lane and bound the KPI card height. */
  transportSafeArea?: boolean;
}

const props = withDefaults(defineProps<Props>(), {
  mode: "idle",
  highlightSaturation: true,
  source: "idle",
  sourceVehicleName: null,
  vehicleSpec: null,
  schedulerRates: null,
  collapsible: false,
  collapsed: false,
  collapseLabel: "Hide flight instruments",
  expandLabel: "Show flight instruments",
  panelId: "sim-hud-instrument-panel",
  showHeaderBadges: true,
  transportSafeArea: false,
});

const emit = defineEmits<{
  (e: "update:collapsed", collapsed: boolean): void;
}>();

const kpis = computed(() => projectHud(props.snapshot, props.vehicleSpec));
const liveBadge = computed(() => modeBadge(props.mode));
const fmt = fmtCompact;
</script>

<template>
  <div
    class="pointer-events-none absolute inset-0 z-10 flex flex-col"
    :data-testid="props.collapsible ? 'cinema-hud-shell' : undefined"
    :data-collapsed="props.collapsible ? String(props.collapsed) : undefined"
  >
    <!-- Top-left mode badge + flight phase. -->
    <div
      v-if="props.showHeaderBadges"
      class="flex items-start justify-between p-4"
      data-testid="sim-hud-header-badges"
    >
      <div class="flex items-center gap-2">
        <span
          class="rounded-full px-2.5 py-1 text-xs font-semibold tracking-wider text-white shadow-lg"
          :class="[liveBadge.color, liveBadge.pulse ? 'animate-pulse' : '']"
          data-testid="sim-hud-mode-badge"
        >
          ● {{ liveBadge.text }}
        </span>
        <span
          class="rounded-md bg-slate-900/70 px-2.5 py-1 text-xs font-medium text-slate-200 backdrop-blur-md"
        >
          <Flag class="mr-1 inline h-3.5 w-3.5" />
          {{ kpis.phaseLabel }}
        </span>
        <span
          v-if="kpis.saturated && highlightSaturation"
          class="rounded-md bg-amber-500/20 px-2.5 py-1 text-xs font-medium text-amber-300 backdrop-blur-md"
        >
          <AlertTriangle class="mr-1 inline h-3.5 w-3.5" />
          {{ t("simHud.finSaturated") }}
        </span>
      </div>
    </div>

    <!-- Bottom KPI grid, plus the Rule #88 source badge in the same card so every KPI the
         operator reads has the source disclosure in their peripheral
         vision (F-EXPERT-D2 closure). -->
    <div
      class="relative mt-auto p-4"
      :class="
        props.transportSafeArea
          ? 'absolute inset-0 flex items-end pb-28'
          : ''
      "
    >
      <div
        :id="props.panelId"
        class="relative flex w-fit transform-gpu flex-col gap-2 rounded-lg bg-slate-900/65 p-4 text-slate-100 shadow-2xl backdrop-blur-md transition-[transform,opacity,visibility] duration-200 ease-out motion-reduce:transition-none"
        :class="[
          props.transportSafeArea
            ? 'max-h-full overflow-y-auto overscroll-contain'
            : '',
          props.collapsible && props.collapsed
            ? 'invisible -translate-x-[calc(100%+1rem)] opacity-0'
            : 'visible translate-x-0 opacity-100',
        ]"
        :aria-hidden="props.collapsible && props.collapsed ? 'true' : undefined"
      >
        <button
          v-if="props.collapsible && !props.collapsed"
          type="button"
          class="pointer-events-auto absolute -right-3 top-2 z-20 grid h-7 w-7 place-items-center rounded-md border border-white/10 bg-graphite text-text-secondary shadow-sm transition-colors hover:border-accent/50 hover:text-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:ring-offset-1 focus-visible:ring-offset-graphite"
          data-testid="cinema-hud-toggle"
          :aria-expanded="true"
          :aria-controls="props.panelId"
          :aria-label="props.collapseLabel"
          :title="props.collapseLabel"
          @click="emit('update:collapsed', true)"
        >
          <ChevronLeft
            :size="14"
            :stroke-width="1.8"
            aria-hidden="true"
          />
        </button>

        <!-- J-EXPERT-D2.RULE88 — source badge spans the full card width
             ABOVE the KPI grid so it is the first thing in the same
             visual region as Apogee / Speed / G-load. Self-hides on
             `source: 'idle'` (no data yet). -->
        <SimHudSourceBadge :source="source" :vehicle-name="sourceVehicleName" />
        <RunSchedulerRatesChip :rates="schedulerRates" compact />

        <div
          class="grid w-fit grid-cols-2 gap-x-6 gap-y-2 pointer-events-auto lg:grid-cols-3"
        >
          <div class="hud-field">
            <Clock class="hud-icon" />
            <span class="hud-label">t</span>
            <span class="hud-value">{{ fmt(kpis.t, 2) }}</span>
            <span class="hud-unit">s</span>
          </div>
          <div class="hud-field">
            <Mountain class="hud-icon" />
            <span class="hud-label">{{ t("simHud.alt") }}</span>
            <span class="hud-value">{{ fmt(kpis.altitudeM, 0) }}</span>
            <span class="hud-unit">m</span>
          </div>
          <div class="hud-field" data-testid="hud-ground-range">
            <Route class="hud-icon" />
            <span class="hud-label">{{ t("simHud.range") }}</span>
            <span class="hud-value">{{ fmt(kpis.groundRangeM, 0) }}</span>
            <span class="hud-unit">m</span>
          </div>

          <div class="hud-field">
            <Gauge class="hud-icon" />
            <span class="hud-label">{{ t("simHud.speed") }}</span>
            <span class="hud-value">{{ fmt(kpis.speedMs, 1) }}</span>
            <span class="hud-unit">m/s</span>
          </div>
          <div class="hud-field" data-testid="hud-slant-range">
            <MapPin class="hud-icon" />
            <span class="hud-label">{{ t("simHud.slantRange") }}</span>
            <span class="hud-value">{{ fmt(kpis.slantRangeM, 0) }}</span>
            <span class="hud-unit">m</span>
          </div>
          <div class="hud-field">
            <Wind class="hud-icon" />
            <span class="hud-label">Mach</span>
            <span class="hud-value">{{ kpis.mach.toFixed(2) }}</span>
          </div>

          <div class="hud-field">
            <Activity class="hud-icon" />
            <span class="hud-label">G</span>
            <span class="hud-value">{{ kpis.gLoad.toFixed(2) }}</span>
          </div>
          <div class="hud-field" data-testid="hud-north-offset">
            <Compass class="hud-icon" />
            <span class="hud-label">{{ t("simHud.north") }}</span>
            <span class="hud-value">{{ fmt(kpis.northM, 0) }}</span>
            <span class="hud-unit">m</span>
          </div>
          <div class="hud-field">
            <Zap class="hud-icon" />
            <span class="hud-label">Q</span>
            <span class="hud-value">{{ fmt(kpis.dynamicPressurePa, 1) }}</span>
            <span class="hud-unit">Pa</span>
          </div>
          <div class="hud-field" data-testid="hud-east-offset">
            <Compass class="hud-icon" />
            <span class="hud-label">{{ t("simHud.east") }}</span>
            <span class="hud-value">{{ fmt(kpis.eastM, 0) }}</span>
            <span class="hud-unit">m</span>
          </div>

          <div class="hud-field">
            <Droplet class="hud-icon" />
            <span class="hud-label">{{ t("simHud.mass") }}</span>
            <span class="hud-value">{{ fmt(kpis.massKg, 1) }}</span>
            <span class="hud-unit">kg</span>
          </div>
          <div class="hud-field">
            <Droplet class="hud-icon text-orange-400" />
            <span class="hud-label">{{ t("simHud.fuel") }}</span>
            <div class="flex items-center gap-1">
              <span class="hud-value">{{
                (kpis.fuelFraction * 100).toFixed(0)
              }}</span>
              <span class="hud-unit">%</span>
            </div>
          </div>

          <!-- J-MOC Phase 2 STATIC half: body-frame angular rate magnitude
             (rad/s). Derived from SnapshotJs.omegaBody (already on the
             embind binding). Tile closes part of P3 (observe-only metrics)
             from [[seven-systemic-gap-patterns]]. -->
          <div class="hud-field" data-testid="hud-omega-mag">
            <RotateCcw class="hud-icon" />
            <span class="hud-label">ω</span>
            <span class="hud-value">{{
              kpis.omegaBodyMagRadS.toFixed(2)
            }}</span>
            <span class="hud-unit">rad/s</span>
          </div>

          <!-- J-MOC Phase 2 STATIC half: lateral specific-force magnitude
             in g0. Derived from SnapshotJs.specificForceBodyMS2 (body +X is
             nose; lateral = √(ay² + az²) / g0). Critical for structural
             safety + seeker pointing budgets. -->
          <div class="hud-field" data-testid="hud-lat-g">
            <Move class="hud-icon" />
            <span class="hud-label">{{ t("simHud.lateralG") }}</span>
            <span class="hud-value">{{ kpis.lateralAccelG.toFixed(2) }}</span>
            <span class="hud-unit">g</span>
          </div>

          <!-- J-MOC Phase 2: angle of attack (deg), from the C++ aero model's
             genuine `alpha` (rad → deg). Reads NaN → `—` only on a stale WASM
             module that predates the binding (Rule #36 graceful degrade).
             GAP-31: on the pad (pre-liftoff) the wind-relative α is not a
             flight angle of attack, so the tile shows `—` there instead of a
             phantom angle next to a `speed 0` KPI (frame-honesty). -->
          <div
            class="hud-field"
            data-testid="hud-aoa"
            :title="!kpis.aeroAnglesMeaningful ? t('simHud.aeroPadHint') : undefined"
          >
            <Compass class="hud-icon" />
            <span class="hud-label">α</span>
            <span class="hud-value">{{ kpis.aeroAnglesMeaningful ? fmt(kpis.angleOfAttackDeg, 2) : "—" }}</span>
            <span class="hud-unit">°</span>
          </div>

          <!-- J-MOC Phase 2: wind-axis drag force (N), forwarded verbatim from
             the C++ aero model (D = -forces·v̂). NaN → `—` on a stale module
             or in Replay mode (telemetry samples carry no drag). -->
          <div class="hud-field" data-testid="hud-drag">
            <Wind class="hud-icon" />
            <span class="hud-label">{{ t("simHud.drag") }}</span>
            <span class="hud-value">{{ fmt(kpis.dragForceN, 0) }}</span>
            <span class="hud-unit">N</span>
          </div>

          <div class="hud-field" data-testid="hud-thrust">
            <Zap class="hud-icon" />
            <span class="hud-label">{{ t("simHud.thrust") }}</span>
            <span class="hud-value">{{ fmt(kpis.thrustN, 0) }}</span>
            <span class="hud-unit">N</span>
          </div>
          <div class="hud-field" data-testid="hud-mass-flow">
            <Droplet class="hud-icon text-orange-400" />
            <span class="hud-label">{{ t("simHud.massFlow") }}</span>
            <span class="hud-value">{{ fmt(kpis.massFlowKgS, 2) }}</span>
            <span class="hud-unit">kg/s</span>
          </div>
          <div
            class="hud-field"
            data-testid="hud-beta"
            :title="!kpis.aeroAnglesMeaningful ? t('simHud.aeroPadHint') : undefined"
          >
            <Compass class="hud-icon" />
            <span class="hud-label">β</span>
            <span class="hud-value">{{ kpis.aeroAnglesMeaningful ? fmt(kpis.betaSideslipDeg, 2) : "—" }}</span>
            <span class="hud-unit">°</span>
          </div>
          <div class="hud-field" data-testid="hud-density">
            <Wind class="hud-icon" />
            <span class="hud-label">{{ t("simHud.density") }}</span>
            <span class="hud-value">{{ fmt(kpis.densityKgM3, 3) }}</span>
            <span class="hud-unit">kg/m³</span>
          </div>
          <div class="hud-field" data-testid="hud-temperature">
            <Activity class="hud-icon" />
            <span class="hud-label">{{ t("simHud.temperature") }}</span>
            <span class="hud-value">{{ fmt(kpis.temperatureK, 1) }}</span>
            <span class="hud-unit">K</span>
          </div>
          <div class="hud-field" data-testid="hud-sound-speed">
            <Wind class="hud-icon" />
            <span class="hud-label">{{ t("simHud.soundSpeed") }}</span>
            <span class="hud-value">{{ fmt(kpis.speedOfSoundMS, 1) }}</span>
            <span class="hud-unit">m/s</span>
          </div>
          <div
            class="hud-field"
            data-testid="hud-ca"
            :title="!kpis.aeroAnglesMeaningful ? t('simHud.aeroPadHint') : undefined"
          >
            <Gauge class="hud-icon" />
            <span class="hud-label">CA</span>
            <span class="hud-value">{{ kpis.aeroAnglesMeaningful ? fmt(kpis.caCoeff, 3) : "—" }}</span>
          </div>
          <div
            class="hud-field"
            data-testid="hud-cn"
            :title="!kpis.aeroAnglesMeaningful ? t('simHud.aeroPadHint') : undefined"
          >
            <Gauge class="hud-icon" />
            <span class="hud-label">CN</span>
            <span class="hud-value">{{ kpis.aeroAnglesMeaningful ? fmt(kpis.cnCoeff, 3) : "—" }}</span>
          </div>
          <div
            class="hud-field"
            data-testid="hud-cm"
            :title="!kpis.aeroAnglesMeaningful ? t('simHud.aeroPadHint') : undefined"
          >
            <Gauge class="hud-icon" />
            <span class="hud-label">CM</span>
            <span class="hud-value">{{ kpis.aeroAnglesMeaningful ? fmt(kpis.cmCoeff, 3) : "—" }}</span>
          </div>
        </div>
      </div>

      <button
        v-if="props.collapsible && props.collapsed"
        type="button"
        class="pointer-events-auto absolute bottom-4 left-0 z-20 flex h-20 w-8 flex-col items-center justify-center gap-1 rounded-r-md border-y border-r border-white/10 bg-graphite/90 text-text-secondary shadow-lg backdrop-blur-md transition-colors hover:border-accent/50 hover:text-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent/70"
        data-testid="cinema-hud-toggle"
        :aria-expanded="false"
        :aria-controls="props.panelId"
        :aria-label="props.expandLabel"
        :title="props.expandLabel"
        @click="emit('update:collapsed', false)"
      >
        <ChevronRight
          :size="13"
          :stroke-width="1.8"
          aria-hidden="true"
        />
        <Gauge
          :size="14"
          :stroke-width="1.8"
          aria-hidden="true"
        />
      </button>
    </div>
  </div>
</template>

<style scoped>
.hud-field {
  @apply flex items-center gap-1.5 font-mono text-sm;
}
.hud-icon {
  @apply h-4 w-4 text-cyan-400;
}
.hud-label {
  @apply text-xs uppercase tracking-wider text-slate-400;
}
.hud-value {
  @apply font-semibold text-white tabular-nums;
}
.hud-unit {
  @apply text-xs text-slate-400;
}
</style>
