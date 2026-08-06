<script setup lang="ts">
// @req SR-BRIDGE-TELEM-006
import { computed } from "vue";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  CircleHelp,
} from "lucide-vue-next";
import type { TelemetryFrame } from "@/api/gcs";
import { telemetrySourceOf } from "@/lib/telemetry-source";

const props = defineProps<{
  frame: TelemetryFrame | null;
}>();

const source = computed(() => telemetrySourceOf(props.frame));
const health = computed(() => props.frame?.nav_health ?? null);
const stateValid = computed(() => props.frame?.nav_state_valid ?? null);
const expectedPreflightUninitialized = computed(
  () =>
    health.value === "uninitialized" &&
    (props.frame?.phase === "safe_on_pad" ||
      props.frame?.phase === "preflight"),
);
const isCritical = computed(
  () =>
    health.value === "failed" ||
    props.frame?.phase === "safe_mode" ||
    (stateValid.value === false && !expectedPreflightUninitialized.value),
);
const available = computed(
  () => health.value !== null || stateValid.value !== null,
);
const icon = computed(() => {
  if (!available.value) return CircleHelp;
  if (isCritical.value) return AlertTriangle;
  if (health.value === "healthy") return CheckCircle2;
  return Activity;
});
const tone = computed(() => {
  if (!available.value) return "border-line text-text-muted";
  if (isCritical.value) return "border-danger/60 bg-danger/[0.08] text-danger";
  if (health.value === "degraded" || health.value === "uninitialized") {
    return "border-warning/50 bg-warning/[0.06] text-warning";
  }
  return "border-emerald-500/40 bg-emerald-500/[0.05] text-emerald-400";
});
const reason = computed(() =>
  (props.frame?.nav_failure_reason ?? "unavailable").replaceAll("_", " "),
);
const sourceLabel = computed(() => {
  if (source.value === "hardware") {
    return `BOARD NAV · BRIDGE V${props.frame?.bridge_schema_version ?? "—"}`;
  }
  return `${source.value.toUpperCase()} NAV`;
});
const sampleTime = computed(() => {
  const value = props.frame?.board_sample_time_us;
  return value == null ? "—" : `${(value / 1_000_000).toFixed(3)} s`;
});
const phaseStartTime = computed(() => {
  const value = props.frame?.phase_start_time_s;
  return value == null ? "—" : `${value.toFixed(3)} s`;
});
const transitionReason = computed(() =>
  (props.frame?.phase_transition_reason ?? "unavailable").replaceAll("_", " "),
);
const burnoutEvidence = computed(() =>
  (props.frame?.burnout_evidence ?? "unavailable").replaceAll("_", " "),
);
const burnoutAcceleration = computed(() => {
  const observed = props.frame?.burnout_accel_body_x_m_s2;
  const threshold = props.frame?.burnout_threshold_m_s2;
  if (observed == null) return threshold == null ? "—" : `— / ${threshold.toFixed(2)}`;
  return `${observed.toFixed(2)} / ${threshold?.toFixed(2) ?? "—"}`;
});
</script>

<template>
  <section
    :role="isCritical ? 'alert' : 'status'"
    :aria-live="isCritical ? 'assertive' : 'polite'"
    data-testid="navigation-health-card"
    :class="['rounded-lg border p-5', tone]"
  >
    <div class="flex flex-wrap items-start justify-between gap-3">
      <div class="flex items-center gap-2">
        <component
          :is="icon"
          :size="16"
          :stroke-width="1.8"
        />
        <div>
          <div class="text-2xs uppercase tracking-[0.16em] opacity-70">
            Navigation health
          </div>
          <div class="mt-1 font-display text-lg uppercase">
            {{ available ? (health ?? "state invalid") : "unavailable" }}
          </div>
        </div>
      </div>
      <span
        data-testid="navigation-health-source"
        class="rounded border border-current/30 px-2.5 py-1 font-mono text-2xs"
      >
        {{ sourceLabel }}
      </span>
    </div>

    <div class="mt-5 grid grid-cols-2 gap-4 sm:grid-cols-5">
      <div>
        <div class="text-2xs uppercase opacity-60">
          State
        </div>
        <div
          class="mt-1 font-mono text-xs"
          data-testid="navigation-state-valid"
        >
          {{
            stateValid === true
              ? "VALID"
              : stateValid === false
                ? "INVALID"
                : "—"
          }}
        </div>
      </div>
      <div>
        <div class="text-2xs uppercase opacity-60">
          Reason
        </div>
        <div
          class="mt-1 text-xs capitalize"
          data-testid="navigation-failure-reason"
        >
          {{ reason }}
        </div>
      </div>
      <div>
        <div class="text-2xs uppercase opacity-60">
          Resets
        </div>
        <div class="mt-1 font-mono text-xs tabular-nums">
          {{ frame?.nav_reset_count ?? "—" }}
        </div>
      </div>
      <div>
        <div class="text-2xs uppercase opacity-60">
          Failed ticks
        </div>
        <div class="mt-1 font-mono text-xs tabular-nums">
          {{ frame?.nav_failed_ticks ?? "—" }}
        </div>
      </div>
      <div>
        <div class="text-2xs uppercase opacity-60">
          Board sample
        </div>
        <div class="mt-1 font-mono text-xs tabular-nums">
          {{ sampleTime }}
        </div>
      </div>
    </div>

    <div class="mt-5 border-t border-current/20 pt-4">
      <div class="text-2xs uppercase tracking-[0.14em] opacity-60">
        Authoritative phase evidence
      </div>
      <div class="mt-3 grid grid-cols-2 gap-4 sm:grid-cols-5">
        <div>
          <div class="text-2xs uppercase opacity-60">
            Phase / epoch
          </div>
          <div
            class="mt-1 font-mono text-xs"
            data-testid="phase-epoch"
          >
            {{ frame?.phase ?? "—" }} / {{ frame?.phase_epoch ?? "—" }}
          </div>
        </div>
        <div>
          <div class="text-2xs uppercase opacity-60">
            Phase started
          </div>
          <div
            class="mt-1 font-mono text-xs"
            data-testid="phase-start-time"
          >
            {{ phaseStartTime }}
          </div>
        </div>
        <div>
          <div class="text-2xs uppercase opacity-60">
            Transition cause
          </div>
          <div
            class="mt-1 text-xs capitalize"
            data-testid="phase-transition-reason"
          >
            {{ transitionReason }}
          </div>
        </div>
        <div>
          <div class="text-2xs uppercase opacity-60">
            Burnout evidence
          </div>
          <div
            class="mt-1 text-xs capitalize"
            data-testid="burnout-evidence"
          >
            {{ burnoutEvidence }}
          </div>
        </div>
        <div>
          <div class="text-2xs uppercase opacity-60">
            Accel / threshold (m/s²)
          </div>
          <div
            class="mt-1 font-mono text-xs"
            data-testid="burnout-acceleration"
          >
            {{ burnoutAcceleration }}
          </div>
        </div>
      </div>
    </div>
  </section>
</template>
