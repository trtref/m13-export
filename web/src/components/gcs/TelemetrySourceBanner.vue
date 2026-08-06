<script setup lang="ts">
/**
 * J-TTS Phase 1 (2026-06-23) — Telemetry source provenance banner.
 *
 * Surfaces the server-authoritative transport provenance from telemetry
 * as a persistent, non-dismissible coloured banner on every
 * Live / Cockpit / Diagnostic / Replay view. The operator cannot
 * confuse demo/sim telemetry for live silicon data (Rule #36).
 *
 * Colours (WCAG AA compliant):
 * Hardware is shown only for frames admitted through the board bridge.
 * Legacy frames without explicit provenance remain visibly unknown.
 *
 * @req SR-TTS-001
 * @req Rule #36 Rule #13
 */
import { computed } from "vue";
import {
  Radio,
  Cpu,
  Monitor,
  FlaskConical,
  History,
  TriangleAlert,
} from "lucide-vue-next";
import type { TelemetrySource } from "@/lib/telemetry-source";

const props = defineProps<{
  source: TelemetrySource;
}>();

const config = computed(() => {
  switch (props.source) {
    case "hardware":
      return {
        icon: Cpu,
        label: "HARDWARE",
        subtitle: "BOARD LINK · BRIDGE V2",
        cls: "border-emerald-500/40 bg-emerald-500/[0.06] text-emerald-400",
      };
    case "sim":
      return {
        icon: Monitor,
        label: "SIM",
        subtitle: "SIMULATOR — REPLAYABLE",
        cls: "border-sky-500/40 bg-sky-500/[0.06] text-sky-400",
      };
    case "demo":
      return {
        icon: FlaskConical,
        label: "DEMO",
        subtitle: "SYNTHETIC · NOT FLIGHT EVIDENCE",
        cls: "border-amber-500/50 bg-amber-500/[0.08] text-amber-300",
      };
    case "replay":
      return {
        icon: History,
        label: "REPLAY",
        subtitle: "ARCHIVED RECORDING",
        cls: "border-violet-500/40 bg-violet-500/[0.06] text-violet-300",
      };
    case "unknown":
      return {
        icon: TriangleAlert,
        label: "UNKNOWN",
        subtitle: "UNATTESTED SOURCE",
        cls: "border-warning/50 bg-warning/[0.08] text-warning",
      };
    default:
      return {
        icon: Radio,
        label: "—",
        subtitle: "NO TELEMETRY",
        cls: "border-line bg-graphite-surface/20 text-text-muted",
      };
  }
});
</script>

<template>
  <div
    role="status"
    aria-live="polite"
    :data-testid="`telemetry-source-banner-${source}`"
    :class="[
      'sticky top-0 z-30 flex items-center gap-2.5 rounded-md border px-4 py-2 text-xs font-medium backdrop-blur-sm',
      config.cls,
    ]"
  >
    <component :is="config.icon" :size="14" :stroke-width="1.8" />
    <span class="font-mono tracking-wide">SOURCE: {{ config.label }}</span>
    <span class="text-2xs opacity-70">{{ config.subtitle }}</span>
  </div>
</template>
