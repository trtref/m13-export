<script setup lang="ts">
import { computed, ref } from "vue";
import { AlertTriangle, Database, Loader2, Navigation2 } from "lucide-vue-next";
import type { ExpectedRunSpec, RecordedLaunchPose } from "@/api/gcs";
import { t } from "@/i18n/useI18n";

const props = defineProps<{
  pose: RecordedLaunchPose | null;
  expected: ExpectedRunSpec;
  loading?: boolean;
  error?: string | null;
}>();

type FocusKey = "heading" | "pitch" | "roll" | "speed" | "vector" | null;
const focusKey = ref<FocusKey>(null);
const hasPose = computed(() => props.pose?.available === true);
const heading = computed(() => props.pose?.heading_deg ?? 0);
const pitch = computed(() => props.pose?.pitch_deg ?? 0);
const roll = computed(() => props.pose?.roll_deg ?? 0);
const vector = computed(() => props.pose?.release_vector_ned_m_s ?? null);
const provenanceClasses: Record<RecordedLaunchPose["provenance"], string> = {
  hardware: "border-success/30 bg-success/[0.06] text-success",
  sim: "border-warning/30 bg-warning/[0.06] text-warning",
  demo: "border-danger/30 bg-danger/[0.06] text-danger",
  replay: "border-violet-500/30 bg-violet-500/[0.06] text-violet-300",
  unknown: "border-line bg-graphite-deeper/50 text-text-muted",
};
const provenanceClass = computed(
  () => provenanceClasses[props.pose?.provenance ?? "unknown"],
);
const headingTransform = computed(() => `rotate(${heading.value} 90 90)`);
const bodyTransform = computed(
  () =>
    `translate(90 90) rotate(${roll.value}) translate(0 ${-pitch.value * 0.35})`,
);
const vectorEnd = computed(() => {
  const value = vector.value;
  if (!value) return { x: 82, y: 82, down: 0 };
  const max = Math.max(1, Math.abs(value.north_m_s), Math.abs(value.east_m_s));
  return {
    x: 82 + (value.east_m_s / max) * 48,
    y: 82 - (value.north_m_s / max) * 48,
    down: value.down_m_s,
  };
});
const expectedHeadingDelta = computed(() => {
  const recordedHeadingDeg = props.pose?.heading_deg;
  if (
    !hasPose.value ||
    recordedHeadingDeg === null ||
    recordedHeadingDeg === undefined
  )
    return null;
  const raw = recordedHeadingDeg - (props.expected.launch_heading_deg ?? 0);
  return ((raw + 540) % 360) - 180;
});
const expectedPitchDelta = computed(() => {
  const recordedPitchDeg = props.pose?.pitch_deg;
  if (
    !hasPose.value ||
    recordedPitchDeg === null ||
    recordedPitchDeg === undefined
  )
    return null;
  return recordedPitchDeg - (props.expected.launch_pitch_deg ?? 90);
});

function signed(value: number | null, digits = 1): string {
  if (value === null) return "—";
  return `${value >= 0 ? "+" : ""}${value.toFixed(digits)}`;
}

function activate(key: FocusKey) {
  focusKey.value = key;
}
function deactivate() {
  focusKey.value = null;
}
</script>

<template>
  <section
    class="overflow-hidden rounded-xl border border-line bg-graphite-surface/30"
    data-testid="recorded-launch-pose"
    :aria-label="t('gcs.recordedLaunchPose')"
  >
    <header
      class="flex flex-wrap items-start justify-between gap-3 border-b border-line px-5 py-4"
    >
      <div>
        <div class="flex items-center gap-2 text-2xs text-text-muted">
          <Navigation2 :size="12" :stroke-width="1.6" />
          <span>{{ t("gcs.recordedLaunchPose") }}</span>
        </div>
        <p class="mt-1 text-xs text-text-secondary">
          {{ t("gcs.recordedLaunchPoseHelp") }}
        </p>
      </div>
      <div
        v-if="pose?.available"
        class="text-right font-mono text-3xs tabular-nums text-text-muted"
      >
        <div class="flex items-center justify-end gap-1.5">
          <Database :size="10" />
          <span
            data-testid="launch-pose-provenance"
            class="rounded border px-1.5 py-0.5"
            :class="provenanceClass"
            >{{ pose.provenance }}</span
          >
          <span dir="ltr" style="unicode-bidi: isolate"
            >· #{{ pose.sample_index }} · T+{{
              pose.sample_time_s?.toFixed(3)
            }}
            s</span
          >
        </div>
        <div class="mt-1" dir="ltr" style="unicode-bidi: isolate">
          {{ pose.flight_id }}
        </div>
      </div>
    </header>

    <div
      v-if="loading"
      class="grid min-h-64 place-items-center text-text-muted"
    >
      <div class="flex items-center gap-2 text-xs">
        <Loader2 :size="16" class="animate-spin" />
        {{ t("gcs.loadingRecordedPose") }}
    </div>
    </div>
    <div
      v-else-if="error"
      class="grid min-h-56 place-items-center px-6 text-center"
    >
      <div class="max-w-md text-xs text-warning">
        <AlertTriangle :size="18" class="mx-auto mb-2" />{{ error }}
      </div>
    </div>
    <div
      v-else-if="!hasPose"
      class="grid min-h-56 place-items-center px-6 text-center"
    >
      <div class="max-w-md">
        <Database :size="20" class="mx-auto text-text-muted" />
        <div class="mt-3 text-sm text-text-primary">
          {{ t("gcs.recordedPoseUnavailable") }}
        </div>
        <p class="mt-1 text-xs leading-relaxed text-text-muted">
          {{ pose?.reason ?? t("gcs.noRecordedPose") }}
        </p>
      </div>
    </div>

    <div
      v-else
      class="grid gap-0 lg:grid-cols-[minmax(260px,0.9fr)_minmax(380px,1.35fr)]"
    >
      <div
        class="grid place-items-center border-b border-line p-5 lg:border-b-0 lg:border-r"
      >
        <svg
          viewBox="0 0 180 180"
          class="w-full max-w-[270px]"
          role="img"
          :aria-label="t('gcs.releaseAttitudeGraphic')"
        >
          <circle cx="90" cy="90" r="76" fill="#0f1114" stroke="#30343a" />
          <circle
            cx="90"
            cy="90"
            r="60"
            fill="none"
            stroke="#252a2f"
            stroke-dasharray="2 5"
          />
          <g
            fill="#8d969f"
            font-size="8"
            text-anchor="middle"
            font-family="ui-monospace, monospace"
          >
            <text x="90" y="9">N</text>
            <text x="171" y="93">E</text>
            <text x="90" y="177">S</text>
            <text x="9" y="93">W</text>
          </g>
          <g
            :transform="headingTransform"
            :class="
              focusKey === 'heading' ? 'text-accent' : 'text-text-secondary'
            "
          >
            <line
              x1="90"
              y1="91"
              x2="90"
              y2="28"
              stroke="currentColor"
              stroke-width="1.4"
            />
            <path d="M90 20 L84 33 L90 30 L96 33 Z" fill="currentColor" />
          </g>
          <g
            :transform="bodyTransform"
            :class="
              focusKey === 'pitch' || focusKey === 'roll'
                ? 'text-warning'
                : 'text-text-primary'
            "
          >
            <path
              d="M0 -26 L5 -14 L5 18 L11 25 L3 23 L0 29 L-3 23 L-11 25 L-5 18 L-5 -14 Z"
              fill="none"
              stroke="currentColor"
              stroke-width="1.8"
            />
            <line
              x1="-17"
              y1="0"
              x2="17"
              y2="0"
              stroke="currentColor"
              stroke-width="1"
            />
          </g>
          <circle cx="90" cy="90" r="2.5" fill="#4fb8d6" />
        </svg>
      </div>

      <div class="p-5">
        <div class="grid grid-cols-2 gap-x-5 gap-y-1 sm:grid-cols-4">
          <button
            v-for="item in [
              {
                key: 'heading',
                label: t('gcs.poseHeading'),
                value: `${pose!.heading_deg!.toFixed(1)}°`,
                delta: expectedHeadingDelta,
              },
              {
                key: 'pitch',
                label: t('gcs.posePitch'),
                value: `${signed(pose!.pitch_deg)}°`,
                delta: expectedPitchDelta,
              },
              {
                key: 'roll',
                label: t('gcs.poseRoll'),
                value: `${signed(pose!.roll_deg)}°`,
                delta: null,
              },
              {
                key: 'speed',
                label: t('gcs.poseSpeed'),
                value: `${pose!.speed_m_s!.toFixed(1)} m/s`,
                delta: null,
              },
            ]"
            :key="item.key"
            type="button"
            class="border-b border-line py-3 text-left outline-none transition-colors hover:border-accent focus-visible:border-accent"
            @mouseenter="activate(item.key as FocusKey)"
            @mouseleave="deactivate"
            @focus="activate(item.key as FocusKey)"
            @blur="deactivate"
          >
            <span class="block text-3xs text-text-muted">{{ item.label }}</span>
            <span
              class="mt-1 block font-mono text-sm tabular-nums text-text-primary"
              dir="ltr"
              style="unicode-bidi: isolate"
              >{{ item.value }}</span
            >
            <span
              v-if="item.delta !== null"
              class="mt-0.5 block font-mono text-3xs text-text-muted"
            >
              {{ t("gcs.expectedDelta") }}
              <span dir="ltr" style="unicode-bidi: isolate"
                >{{ signed(item.delta as number) }}°</span
              >
            </span>
          </button>
        </div>

        <button
          type="button"
          class="mt-5 grid w-full grid-cols-[150px_1fr] items-center gap-4 text-left outline-none"
          @mouseenter="activate('vector')"
          @mouseleave="deactivate"
          @focus="activate('vector')"
          @blur="deactivate"
        >
          <svg
            viewBox="0 0 164 164"
            class="w-full"
            role="img"
            :aria-label="t('gcs.releaseVectorNed')"
          >
            <defs>
              <marker
                id="releaseArrow"
                markerWidth="6"
                markerHeight="6"
                refX="5"
                refY="3"
                orient="auto"
              >
                <path d="M0 0 L6 3 L0 6 Z" fill="currentColor" />
              </marker>
            </defs>
            <circle cx="82" cy="82" r="62" fill="#0f1114" stroke="#30343a" />
            <line x1="82" y1="20" x2="82" y2="144" stroke="#293038" />
            <line x1="20" y1="82" x2="144" y2="82" stroke="#293038" />
            <text
              x="82"
              y="14"
              text-anchor="middle"
              fill="#8d969f"
              font-size="8"
            >
              N
            </text>
            <text x="151" y="85" fill="#8d969f" font-size="8">E</text>
            <line
              v-if="vector"
              x1="82"
              y1="82"
              :x2="vectorEnd.x"
              :y2="vectorEnd.y"
              :class="
                focusKey === 'vector' ? 'text-accent' : 'text-text-primary'
              "
              stroke="currentColor"
              stroke-width="2"
              marker-end="url(#releaseArrow)"
            />
            <circle cx="82" cy="82" r="3" fill="#4fb8d6" />
          </svg>
          <div v-if="vector" class="space-y-2 font-mono text-xs tabular-nums">
            <div class="flex justify-between gap-4" dir="ltr">
              <span class="text-text-muted">N</span
              ><span
                class="text-text-primary"
                dir="ltr"
                style="unicode-bidi: isolate"
                >{{ signed(vector.north_m_s) }} m/s</span
              >
            </div>
            <div class="flex justify-between gap-4" dir="ltr">
              <span class="text-text-muted">E</span
              ><span
                class="text-text-primary"
                dir="ltr"
                style="unicode-bidi: isolate"
                >{{ signed(vector.east_m_s) }} m/s</span
              >
            </div>
            <div class="flex justify-between gap-4" dir="ltr">
              <span class="text-text-muted">D</span
              ><span
                class="text-text-primary"
                dir="ltr"
                style="unicode-bidi: isolate"
                >{{ signed(vector.down_m_s) }} m/s</span
              >
            </div>
          </div>
          <div v-else class="text-xs leading-relaxed text-text-muted">
            <div class="text-text-primary">
              {{ t("gcs.releaseVectorUnavailable") }}
            </div>
            <div class="mt-1">{{ pose?.release_vector_reason }}</div>
          </div>
        </button>
        <p
          class="mt-4 border-t border-line pt-3 font-mono text-3xs leading-relaxed text-text-muted"
        >
          {{ pose?.derivation }}
        </p>
      </div>
    </div>
  </section>
</template>
