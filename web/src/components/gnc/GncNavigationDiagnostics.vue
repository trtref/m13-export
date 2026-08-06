<script setup lang="ts">
import { computed, ref } from "vue";
import { useStorage } from "@vueuse/core";

import { t } from "@/i18n/useI18n";
import type { GncTraceSample } from "@/lib/mock-telemetry";
import {
  covarianceEllipse,
  formatScaleRadiusM,
  navigationCounterEvents,
  niceScaleRadiusM,
  type CovarianceEllipse,
  type NavigationConfidence,
  type NavigationCounterEvent,
  type NavigationPlane,
} from "@/lib/navigationDiagnostics";
import { closestSampleIndex } from "@/lib/telemetry-index";

const props = defineProps<{
  currentTrace: readonly GncTraceSample[];
  referenceTrace: readonly GncTraceSample[];
  referenceLabel: string;
  selectedTimeS: number | null;
  /**
   * Whether a baseline RUN exists at all. Distinct from `referenceTrace`,
   * which is that run's navigation trace: a baseline can be loaded and drawn
   * on the trajectory chart while publishing no nav diagnostics.
   */
  hasReferenceRun?: boolean;
}>();

const emit = defineEmits<{
  (event: "preview", timeS: number): void;
  (event: "clearPreview"): void;
  (event: "pin", timeS: number): void;
}>();

type SourceId = "current" | "reference";
type ProjectionState = "ready" | "unavailable" | "invalid";

interface ProjectionSource {
  state: ProjectionState;
  ellipse: CovarianceEllipse | null;
}

interface ProjectionView {
  plane: NavigationPlane;
  current: ProjectionSource;
  reference: ProjectionSource;
}

interface TimelineMarker extends NavigationCounterEvent {
  source: SourceId;
  leftPercent: number;
}

const PLANES: readonly NavigationPlane[] = ["NE", "ND", "ED"];
// J-GNC-NAV-COLLAPSE — the confidence band an operator reads covariance at is a
// standing preference, not per-run state; a plain `ref` silently reset it to 1σ
// on every remount, so the card contradicted the operator's last decision.
const confidence = useStorage<NavigationConfidence>(
  "jihad.gnc.nav-diagnostics.confidence.v1",
  "1sigma",
);
const activeTimelineMarkerKey = ref<string | null>(null);

const diagnosticTimeS = computed<number | null>(() => {
  if (props.selectedTimeS !== null && Number.isFinite(props.selectedTimeS)) {
    return props.selectedTimeS;
  }
  const currentLast = props.currentTrace[props.currentTrace.length - 1];
  if (currentLast && Number.isFinite(currentLast.t)) return currentLast.t;
  const referenceLast = props.referenceTrace[props.referenceTrace.length - 1];
  return referenceLast && Number.isFinite(referenceLast.t)
    ? referenceLast.t
    : null;
});

function sampleAt(trace: readonly GncTraceSample[]): GncTraceSample | null {
  const timeS = diagnosticTimeS.value;
  if (trace.length === 0 || timeS === null) return null;
  return trace[closestSampleIndex(trace, timeS)] ?? null;
}

const currentSample = computed(() => sampleAt(props.currentTrace));
const referenceSample = computed(() => sampleAt(props.referenceTrace));

// J-GNC-REF-LABEL — `ellipseReadout` collapsed TWO different facts into one
// word, then repeated it once per plane (3×) plus once in the header:
//
//   * there is no reference run at all — the operator must generate a baseline;
//   * a reference run exists but published no position covariance — the
//     operator must enable covariance output.
//
// Same label, opposite remedies. The absence of a baseline is a property of the
// CARD, not of each plane, so it is stated once at the top and the per-plane
// reference rows simply do not render — there is no R series to describe.
const hasReferenceTrace = computed(() => props.referenceTrace.length > 0);

// A THIRD state the card previously folded into "no baseline": the baseline run
// exists (the toolbar names it, the trajectory chart draws it) but carries no
// navigation trace. Telling that operator to "generate one" is a false
// instruction — the baseline is already there; what is missing is nav
// diagnostics on it (Rule #94 — name the remedy that actually applies).
const baselineRunWithoutNavTrace = computed(
  () => props.hasReferenceRun === true && !hasReferenceTrace.value,
);

function projectionSource(
  sample: GncTraceSample | null,
  plane: NavigationPlane,
): ProjectionSource {
  if (!sample || sample.nav.has_position_covariance !== true) {
    return { state: "unavailable", ellipse: null };
  }
  const ellipse = covarianceEllipse(
    sample.nav.position_covariance_ned_m2,
    plane,
    confidence.value,
  );
  return ellipse
    ? { state: "ready", ellipse }
    : { state: "invalid", ellipse: null };
}

const projections = computed<ProjectionView[]>(() =>
  PLANES.map((plane) => ({
    plane,
    current: projectionSource(currentSample.value, plane),
    reference: projectionSource(referenceSample.value, plane),
  })),
);

/** Outer drawable radius in viewBox units; the scale ring sits here. */
const PLOT_RADIUS = 28;

/**
 * ONE metres-per-unit scale shared by all three planes and both runs.
 *
 * Each plane used to normalise to its OWN largest semi-axis, so every ellipse
 * filled its box no matter its magnitude: a 0.24 m NE ellipse and a 0.12 m ND
 * ellipse were drawn the same size. That made the only reason to show the three
 * together — comparing them — impossible, and turned the picture into decoration
 * beside the numeric readout (Rule #114 — the drawing must encode the data).
 *
 * A single scale across all six ellipses means relative size on screen IS
 * relative uncertainty in metres.
 */
const scaleRadiusM = computed<number | null>(() => {
  let maxMajorM = 0;
  for (const projection of projections.value) {
    for (const source of [projection.current, projection.reference]) {
      const major = source.ellipse?.majorM;
      if (typeof major === "number" && Number.isFinite(major)) {
        maxMajorM = Math.max(maxMajorM, major);
      }
    }
  }
  return niceScaleRadiusM(maxMajorM);
});

const scaleLabel = computed<string>(() =>
  scaleRadiusM.value === null
    ? "—"
    : `${formatScaleRadiusM(scaleRadiusM.value)} m`,
);

/** Semi-axes in viewBox units under the shared scale. */
function ellipseRadii(source: ProjectionSource): { rx: number; ry: number } {
  const scale = scaleRadiusM.value;
  if (!source.ellipse || scale === null || scale <= 0) return { rx: 0, ry: 0 };
  return {
    rx: (source.ellipse.majorM / scale) * PLOT_RADIUS,
    // Floored so a near-degenerate minor axis stays visible as a line rather
    // than vanishing — the ellipse is still drawn to scale on its major axis.
    ry: Math.max(0.75, (source.ellipse.minorM / scale) * PLOT_RADIUS),
  };
}

const timelineEndS = computed(() => diagnosticTimeS.value);
const timelineStartS = computed(() =>
  timelineEndS.value === null ? null : Math.max(0, timelineEndS.value - 10),
);

function eventMarkers(
  trace: readonly GncTraceSample[],
  source: SourceId,
): TimelineMarker[] {
  const startS = timelineStartS.value;
  const endS = timelineEndS.value;
  if (startS === null || endS === null) return [];
  const durationS = Math.max(endS - startS, Number.EPSILON);
  return navigationCounterEvents(trace, startS, endS).map((event) => ({
    ...event,
    source,
    leftPercent: Math.min(
      100,
      Math.max(0, ((event.timeS - startS) / durationS) * 100),
    ),
  }));
}

const timelineMarkers = computed(() => [
  ...eventMarkers(props.referenceTrace, "reference"),
  ...eventMarkers(props.currentTrace, "current"),
]);

function timelineMarkerKey(marker: TimelineMarker): string {
  return `${marker.source}-${marker.kind}-${marker.timeS}`;
}

const orderedTimelineMarkers = computed(() =>
  [...timelineMarkers.value].sort(
    (left, right) =>
      left.timeS - right.timeS ||
      timelineMarkerKey(left).localeCompare(timelineMarkerKey(right)),
  ),
);

function activateTimelineMarker(marker: TimelineMarker): void {
  activeTimelineMarkerKey.value = timelineMarkerKey(marker);
  emit("preview", marker.timeS);
}

function focusTimelineSelection(): void {
  const markers = orderedTimelineMarkers.value;
  if (markers.length === 0) return;
  const active = markers.find(
    (marker) => timelineMarkerKey(marker) === activeTimelineMarkerKey.value,
  );
  activateTimelineMarker(active ?? markers[markers.length - 1]!);
}

function onTimelineKeydown(event: KeyboardEvent): void {
  const markers = orderedTimelineMarkers.value;
  if (markers.length === 0) return;
  const currentIndex = Math.max(
    0,
    markers.findIndex(
      (marker) => timelineMarkerKey(marker) === activeTimelineMarkerKey.value,
    ),
  );
  let nextIndex = currentIndex;
  if (event.key === "ArrowLeft" || event.key === "ArrowUp") {
    nextIndex = Math.max(0, currentIndex - 1);
  } else if (event.key === "ArrowRight" || event.key === "ArrowDown") {
    nextIndex = Math.min(markers.length - 1, currentIndex + 1);
  } else if (event.key === "Home") {
    nextIndex = 0;
  } else if (event.key === "End") {
    nextIndex = markers.length - 1;
  } else if (event.key === "Enter" || event.key === " ") {
    event.preventDefault();
    emit("pin", markers[currentIndex]!.timeS);
    return;
  } else if (event.key === "Escape") {
    emit("clearPreview");
    activeTimelineMarkerKey.value = null;
    return;
  } else {
    return;
  }
  event.preventDefault();
  activateTimelineMarker(markers[nextIndex]!);
}

const timelineLanes = [
  { kind: "accepted", label: "FUSED" },
  { kind: "rejected", label: "REJECT" },
  { kind: "imu", label: "IMU" },
] as const;

function sourceTime(sample: GncTraceSample | null): string {
  return sample ? `T+${sample.t.toFixed(3)} s` : t("gncLiveLab.navNoSample");
}

function ellipseReadout(source: ProjectionSource): string {
  // Only reachable while a reference trace exists, so "unavailable" here can
  // only mean the sample carried no covariance — name that cause exactly.
  if (source.state === "unavailable") return t("gncLiveLab.navNoCovariance");
  if (source.state === "invalid") return t("gncLiveLab.navInvalidCovariance");
  const ellipse = source.ellipse!;
  // The confidence band travels WITH the number. "0.24 × 0.24 m" alone does not
  // say whether it is a 1σ or a 95% extent — two readings that differ by ×2.45
  // and mean different things (Rule #88 — the qualifier must not detach).
  return `${confidenceLabel.value} ${ellipse.majorM.toFixed(2)} × ${ellipse.minorM.toFixed(2)} m`;
}

const confidenceLabel = computed<string>(() =>
  confidence.value === "1sigma"
    ? t("gncLiveLab.navConfidence1Sigma")
    : t("gncLiveLab.navConfidence95"),
);

function projectionAriaLabel(projection: ProjectionView): string {
  return t("gncLiveLab.navProjectionAria", {
    plane: projection.plane,
    scale: scaleLabel.value,
    current: ellipseReadout(projection.current),
  });
}

function ellipseTransform(source: ProjectionSource): string {
  return `rotate(${source.ellipse?.angleDeg ?? 0} 50 36)`;
}

function markerTitle(marker: TimelineMarker): string {
  const source = marker.source === "current" ? "Current" : props.referenceLabel;
  return `${source} · ${marker.sensors.join(", ")} ×${marker.count}; observed between T+${marker.intervalStartS.toFixed(3)} and T+${marker.timeS.toFixed(3)} s`;
}
</script>

<template>
  <section
    class="flex min-h-0 flex-col overflow-hidden rounded border border-line/50 bg-graphite-deeper/60"
    data-testid="gnc-navigation-diagnostics"
  >
    <header
      class="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-line/40 px-3 py-2"
    >
      <div>
        <div class="text-xs font-semibold tracking-wide text-text-primary">
          Navigation uncertainty
        </div>
        <div class="mt-0.5 flex flex-wrap gap-x-3 text-[9px] text-text-muted">
          <span data-testid="gnc-nav-current-time">
            Current · {{ sourceTime(currentSample) }}
          </span>
          <span
            v-if="hasReferenceTrace"
            data-testid="gnc-nav-reference-time"
          >
            {{ referenceLabel }} · {{ sourceTime(referenceSample) }}
          </span>
          <!--
            J-GNC-REF-LABEL — ONE statement of the missing baseline for the whole
            card, replacing the header restatement plus one "unavailable" per
            plane. The remedy is named, so the operator knows what to do rather
            than only that something is absent (Rule #94). Two distinct causes,
            two distinct remedies: no baseline run at all vs a baseline run that
            published no navigation trace.
          -->
          <span
            v-else-if="baselineRunWithoutNavTrace"
            class="text-warning"
            data-testid="gnc-nav-reference-no-nav-trace"
          >
            {{ t("gncLiveLab.navBaselineNoNavTrace") }}
          </span>
          <span
            v-else
            class="text-warning"
            data-testid="gnc-nav-no-reference"
          >
            {{ t("gncLiveLab.navNoBaseline") }}
          </span>
        </div>
      </div>
      <div
        class="flex h-8 items-center rounded border border-line/60 bg-black/20 p-0.5"
        :aria-label="t('gncLiveLab.navConfidenceLabel')"
        role="group"
      >
        <button
          v-for="option in ['1sigma', '95'] as const"
          :key="option"
          type="button"
          :aria-pressed="confidence === option"
          :class="[
            'h-7 min-w-12 rounded px-2 text-[10px] font-semibold transition-colors',
            confidence === option
              ? 'bg-accent/15 text-accent'
              : 'text-text-muted hover:text-text-secondary',
          ]"
          :data-testid="`gnc-nav-confidence-${option}`"
          @click="confidence = option"
        >
          {{
            option === "1sigma"
              ? t("gncLiveLab.navConfidence1Sigma")
              : t("gncLiveLab.navConfidence95")
          }}
        </button>
      </div>
    </header>

    <div class="min-h-0 flex-1 overflow-y-auto p-3">
      <div class="grid grid-cols-1 gap-2 sm:grid-cols-3">
        <article
          v-for="projection in projections"
          :key="projection.plane"
          class="rounded border border-line/40 bg-black/15 p-2"
          :data-nav-projection="projection.plane"
        >
          <div class="mb-1 flex items-center justify-between">
            <span
              class="font-display text-[10px] font-semibold text-text-secondary"
            >
              {{ projection.plane }} plane
            </span>
            <span class="text-[8px] uppercase tracking-wider text-text-muted">
              position · m
            </span>
          </div>
          <svg
            class="h-[5.5rem] w-full"
            viewBox="0 0 100 72"
            role="img"
            :aria-label="projectionAriaLabel(projection)"
          >
            <path d="M8 36H92M50 5V67" stroke="rgba(138,146,158,.18)" />
            <!--
              A METRIC scale reference, not decoration. The dashed rules that
              used to sit here were a fixed lattice at no particular distance —
              they looked like axis ticks while meaning nothing, so magnitude was
              readable only from the caption. This ring is drawn at a stated
              number of metres, shared by all three planes (Rule #114, Rule #88).
            -->
            <template v-if="scaleRadiusM !== null">
              <circle
                cx="50"
                cy="36"
                :r="PLOT_RADIUS"
                fill="none"
                stroke="rgba(138,146,158,.22)"
                stroke-dasharray="2 3"
                data-testid="gnc-nav-scale-ring"
              />
              <circle
                cx="50"
                cy="36"
                :r="PLOT_RADIUS / 2"
                fill="none"
                stroke="rgba(138,146,158,.12)"
                stroke-dasharray="2 3"
              />
              <text
                x="50"
                y="70"
                fill="#6f7883"
                font-size="6"
                text-anchor="middle"
                data-testid="gnc-nav-scale-label"
              >
                {{ scaleLabel }}
              </text>
            </template>
            <ellipse
              v-if="hasReferenceTrace && projection.reference.state === 'ready'"
              cx="50"
              cy="36"
              :rx="ellipseRadii(projection.reference).rx"
              :ry="ellipseRadii(projection.reference).ry"
              fill="rgba(138,146,158,.04)"
              stroke="#8a929e"
              stroke-dasharray="4 3"
              :transform="ellipseTransform(projection.reference)"
              data-covariance-source="reference"
            />
            <ellipse
              v-if="projection.current.state === 'ready'"
              cx="50"
              cy="36"
              :rx="ellipseRadii(projection.current).rx"
              :ry="ellipseRadii(projection.current).ry"
              fill="rgba(79,184,214,.10)"
              stroke="#4fb8d6"
              stroke-width="1.4"
              :transform="ellipseTransform(projection.current)"
              data-covariance-source="current"
            />
            <circle cx="50" cy="36" r="1.5" fill="#d8e1e8" />
            <text x="91" y="33" fill="#6f7883" font-size="6" text-anchor="end">
              {{
                projection.current.ellipse?.axisX ??
                projection.reference.ellipse?.axisX ??
                projection.plane[0]
              }}
            </text>
            <text x="53" y="9" fill="#6f7883" font-size="6">
              {{
                projection.current.ellipse?.axisY ??
                projection.reference.ellipse?.axisY ??
                projection.plane[1]
              }}
            </text>
          </svg>
          <div class="space-y-1 text-[9px] tabular-nums">
            <div class="flex items-center justify-between gap-2">
              <span class="flex items-center gap-1 text-accent">
                <span class="h-px w-3 bg-accent" />C
              </span>
              <span
                :class="
                  projection.current.state === 'invalid'
                    ? 'text-danger'
                    : 'text-text-secondary'
                "
                data-projection-readout="current"
                >{{ ellipseReadout(projection.current) }}</span
              >
            </div>
            <div
              v-if="hasReferenceTrace"
              class="flex items-center justify-between gap-2"
            >
              <span class="flex items-center gap-1 text-text-muted">
                <span class="w-3 border-t border-dashed border-text-muted" />R
              </span>
              <span
                :class="
                  projection.reference.state === 'invalid'
                    ? 'text-danger'
                    : 'text-text-muted'
                "
                data-projection-readout="reference"
                >{{ ellipseReadout(projection.reference) }}</span
              >
            </div>
          </div>
        </article>
      </div>

      <div class="mt-3 rounded border border-line/40 bg-black/15 p-2">
        <div class="mb-2 flex flex-wrap items-center justify-between gap-2">
          <div>
            <div class="text-[10px] font-semibold text-text-secondary">
              Measurement activity
            </div>
            <div class="text-[8px] text-text-muted">
              retained counter deltas · exact event time not inferred
            </div>
          </div>
          <div class="flex items-center gap-3 text-[8px] text-text-muted">
            <span class="flex items-center gap-1"
              ><i class="h-1.5 w-1.5 rounded-full bg-accent" />Current</span
            >
            <span class="flex items-center gap-1"
              ><i class="h-1.5 w-1.5 rounded-full border border-text-muted" />{{
                referenceLabel
              }}</span
            >
          </div>
        </div>

        <div
          v-if="timelineStartS !== null && timelineEndS !== null"
          class="space-y-1.5"
          data-testid="gnc-nav-event-timeline"
          tabindex="0"
          role="group"
          aria-label="Measurement activity timeline. Use arrow keys to inspect retained counter intervals and Enter to pin the selected time."
          :aria-activedescendant="
            activeTimelineMarkerKey
              ? `gnc-nav-event-${activeTimelineMarkerKey}`
              : undefined
          "
          @focus="focusTimelineSelection"
          @blur="emit('clearPreview')"
          @keydown="onTimelineKeydown"
        >
          <div
            v-for="lane in timelineLanes"
            :key="lane.kind"
            class="grid grid-cols-[3.5rem_minmax(0,1fr)] items-center gap-2"
            :data-event-lane="lane.kind"
          >
            <span
              :class="[
                'text-[8px] font-semibold tracking-wider',
                lane.kind === 'accepted'
                  ? 'text-success'
                  : lane.kind === 'rejected'
                    ? 'text-danger'
                    : 'text-accent',
              ]"
              >{{ lane.label }}</span
            >
            <div
              class="relative h-7 rounded-sm border border-line/30 bg-black/20"
            >
              <div
                class="absolute inset-x-0 top-1/2 border-t border-dashed border-line/35"
              />
              <button
                v-for="marker in timelineMarkers.filter(
                  (item) => item.kind === lane.kind,
                )"
                :key="`${marker.source}-${marker.kind}-${marker.timeS}`"
                type="button"
                tabindex="-1"
                :id="`gnc-nav-event-${timelineMarkerKey(marker)}`"
                :title="markerTitle(marker)"
                :aria-label="markerTitle(marker)"
                :class="[
                  'absolute top-1/2 flex -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full font-display text-[7px] tabular-nums focus:outline-none focus:ring-1 focus:ring-accent',
                  marker.source === 'current'
                    ? lane.kind === 'accepted'
                      ? 'h-4 min-w-4 bg-success px-1 text-black'
                      : lane.kind === 'rejected'
                        ? 'h-4 min-w-4 bg-danger px-1 text-white'
                        : 'h-4 min-w-4 bg-accent px-1 text-black'
                    : 'h-4 min-w-4 border border-dashed border-text-muted bg-graphite-deeper px-1 text-text-muted',
                ]"
                :style="{ left: `${marker.leftPercent}%` }"
                :data-event-kind="marker.kind"
                :data-event-source="marker.source"
                :data-event-count="marker.count"
                :data-event-time="marker.timeS"
                @mouseenter="emit('preview', marker.timeS)"
                @mouseleave="emit('clearPreview')"
                @click="emit('pin', marker.timeS)"
              >
                ×{{ marker.count }}
              </button>
            </div>
          </div>
          <div
            class="ml-[4rem] flex justify-between text-[8px] tabular-nums text-text-muted"
          >
            <span>T+{{ timelineStartS.toFixed(2) }} s</span>
            <span>T+{{ timelineEndS.toFixed(2) }} s</span>
          </div>
        </div>
        <div v-else class="py-6 text-center text-[9px] text-text-muted">
          Navigation diagnostics unavailable — no retained GNC trace.
        </div>
      </div>
    </div>
  </section>
</template>
