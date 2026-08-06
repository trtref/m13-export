<script setup lang="ts">
/**
 * @req SR-UX-010, SR-UX-011
 * HudOverlay — composite cockpit HUD that mounts the five perceptual
 * primitives in one place.
 *
 * The component is data-driven: `frame` is the most recent telemetry
 * tick; we derive everything from there. When the link goes stale,
 * the values stop changing and every primitive freezes — which is the
 * single point of feedback the operator should rely on.
 *
 * Per Perceptual Plan §3.2 we pin the supplied budgets:
 *   thrustMax = 5_000 N      (typical tactical motor; override per rocket)
 *   qMax       = 80_000 Pa    (Q-bar redline)
 *
 * The component intentionally does *not* import any composable from
 * `useScroll*` / `useMagneticHover` / `useMouseParallax` — that's
 * forbidden by the marketing-composables guard rail.
 */
import { computed } from "vue";
import type { TelemetryFrame } from "@/api/gcs";
import { useI18n } from "@/i18n/useI18n";
import ThrustRing from "./ThrustRing.vue";
import MachIndicator from "./MachIndicator.vue";
import QBarMeter from "./QBarMeter.vue";
import FinGauges from "./FinGauges.vue";
import RatePyramid from "./RatePyramid.vue";
import UnavailableHudMetric from "./UnavailableHudMetric.vue";
import { telemetrySourceOf } from "@/lib/telemetry-source";

const { t } = useI18n();

const props = defineProps<{
  frame: TelemetryFrame | null;
  thrustMax?: number;
  qMax?: number;
  // Flight phase drives the layout choreography (Perceptual Plan F2,
  // SR-UX-011). When omitted we read it off the telemetry frame.
  phase?: string;
}>();

// ── Phase-driven layout choreography (Plan §4 / SR-UX-011) ────────────────
// During boost we want thrust + mach front-and-centre because that's
// what the operator is interrogating ("are we through transonic?").
// During coast / descent the dominant questions become "is the
// airframe stable?" and "where is it falling?" — so we promote the
// rate pyramid + Q-bar instead.
type Cell = "thrust" | "mach" | "qbar" | "fins" | "rates";

const phase = computed(() =>
  (props.phase ?? props.frame?.phase ?? "idle").toLowerCase(),
);

const ORDER_BY_PHASE: Record<string, Cell[]> = {
  idle: ["thrust", "mach", "qbar", "fins", "rates"],
  prelaunch: ["thrust", "mach", "qbar", "fins", "rates"],
  boost: ["thrust", "mach", "qbar", "fins", "rates"],
  coast: ["qbar", "rates", "mach", "fins", "thrust"],
  apogee: ["rates", "qbar", "mach", "fins", "thrust"],
  descent: ["rates", "qbar", "fins", "mach", "thrust"],
  landed: ["thrust", "mach", "qbar", "fins", "rates"],
};

const cellOrder = computed<Record<Cell, number>>(() => {
  const order = ORDER_BY_PHASE[phase.value] ?? ORDER_BY_PHASE.idle;
  return Object.fromEntries(order.map((c, i) => [c, i + 1])) as Record<
    Cell,
    number
  >;
});

const thrustMax = computed(() => props.thrustMax ?? 5_000);
const qMax = computed(() => props.qMax ?? 80_000);

const thrust = computed(() => props.frame?.thrust ?? 0);
const q = computed(() => props.frame?.q ?? 0);
const thrustAvailable = computed(
  () =>
    typeof props.frame?.thrust === "number" &&
    Number.isFinite(props.frame.thrust),
);
const qAvailable = computed(
  () => typeof props.frame?.q === "number" && Number.isFinite(props.frame.q),
);
const sourceText = computed(() => telemetrySourceOf(props.frame).toUpperCase());

const mach = computed<number | null>(() => {
  const value = props.frame?.mach;
  return typeof value === "number" && Number.isFinite(value) ? value : null;
});

const qRatio = computed(() => {
  if (!Number.isFinite(q.value) || qMax.value <= 0) return 0;
  return Math.max(0, Math.min(1.1, q.value / qMax.value));
});

type BodyRates = [number, number, number];
type FinDeflections = [number, number, number, number];

function finiteVector(value: unknown, length: number): number[] | null {
  if (!Array.isArray(value) || value.length !== length) return null;
  return value.every(
    (component) => typeof component === "number" && Number.isFinite(component),
  )
    ? value
    : null;
}

const fins = computed<FinDeflections | null>(() => {
  const value = finiteVector(props.frame?.fin_deflections, 4);
  return value
    ? (value.map((component) => (component * 180) / Math.PI) as FinDeflections)
    : null;
});
const omegaBody = computed<BodyRates | null>(() => {
  const value = finiteVector(props.frame?.omega_body, 3);
  return value
    ? (value.map((component) => (component * 180) / Math.PI) as BodyRates)
    : null;
});
</script>

<template>
  <!--
    The flex order shifts under us as `phase` changes — the layout is
    therefore "choreographed" by the same telemetry signal that drives
    the values themselves. Operators see the most-relevant cell move
    leftward as the rocket transitions through its profile.
  -->
  <section
    class="flex flex-wrap gap-3 transition-all"
    :class="`hud-phase-${phase}`"
    :aria-label="t('hudOverlay.aria')"
    data-sr="SR-UX-010 SR-UX-011"
    :data-phase="phase"
  >
    <ThrustRing
      v-if="thrustAvailable"
      class="grow basis-32 transition-[order,opacity] duration-300"
      :style="{ order: cellOrder.thrust }"
      :thrust="thrust"
      :thrust-max="thrustMax"
    />
    <UnavailableHudMetric
      v-else
      class="grow basis-32 transition-[order,opacity] duration-300"
      :style="{ order: cellOrder.thrust }"
      metric="Thrust"
      reason="Not carried by this telemetry frame"
      :source="sourceText"
    />
    <MachIndicator
      v-if="mach !== null"
      class="grow basis-32 transition-[order,opacity] duration-300"
      :style="{ order: cellOrder.mach }"
      :mach="mach"
    />
    <UnavailableHudMetric
      v-else
      class="grow basis-32 transition-[order,opacity] duration-300"
      :style="{ order: cellOrder.mach }"
      :metric="t('hudOverlay.mach')"
      :reason="t('hudOverlay.machUnavailableReason')"
      :source="t('hudOverlay.machSource')"
    />
    <QBarMeter
      v-if="qAvailable"
      class="grow basis-40 transition-[order,opacity] duration-300"
      :style="{ order: cellOrder.qbar }"
      :q="q"
      :q-max="qMax"
    />
    <UnavailableHudMetric
      v-else
      class="grow basis-40 transition-[order,opacity] duration-300"
      :style="{ order: cellOrder.qbar }"
      metric="Dynamic pressure"
      reason="Not carried by this telemetry frame"
      :source="sourceText"
    />
    <FinGauges
      v-if="fins !== null"
      class="grow basis-56 transition-[order,opacity] duration-300"
      :style="{ order: cellOrder.fins }"
      :fins="fins"
      :q-ratio="qRatio"
    />
    <UnavailableHudMetric
      v-else
      class="grow basis-56 transition-[order,opacity] duration-300"
      :style="{ order: cellOrder.fins }"
      :metric="t('hudOverlay.finDeflections')"
      :reason="t('hudOverlay.finsUnavailableReason')"
      :source="t('hudOverlay.finsSource')"
    />
    <RatePyramid
      v-if="omegaBody !== null"
      class="grow basis-32 transition-[order,opacity] duration-300"
      :style="{ order: cellOrder.rates }"
      :omega-body="omegaBody"
    />
    <UnavailableHudMetric
      v-else
      class="grow basis-32 transition-[order,opacity] duration-300"
      :style="{ order: cellOrder.rates }"
      :metric="t('hudOverlay.bodyRates')"
      :reason="t('hudOverlay.ratesUnavailableReason')"
      :source="t('hudOverlay.ratesSource')"
    />
  </section>
</template>
