<script setup lang="ts">
/**
 * SimHudSourceBadge — Rule #88 Disclosure Proximity Discipline.
 *
 * Founded J-EXPERT-D2.RULE88 (2026-06-05) to close F-EXPERT-D2: «the 3 amber
 * /yellow/blue banners above the Cinema canvas (Rule #85 VisualPhysics +
 * Rule #73 RunStaleness + Rule #75 RunVehicleProvenance) live in a visual
 * region far from where the operator's eye actually lands — the bottom-
 * right KPI grid where Apogee/Speed/G-load are read off. The banners say
 * "default factory rocket", the operator reads "Apogee: 15.2 km" and
 * writes that number in a certification report without ever noticing it
 * is for a different vehicle».
 *
 * This badge sits INSIDE the SimHud KPI grid card — same visual region as
 * every KPI it disclaims. The operator cannot read a KPI without the
 * source label being in their peripheral vision.
 *
 * Rendering contract (5 variants — see `SimHudSource` discriminant):
 *
 *   ┌─────────────────────────────────────────────────────────────┐
 *   │ source         │ colour    │ icon         │ semantic        │
 *   ├─────────────────────────────────────────────────────────────┤
 *   │ live-default   │ amber     │ AlertTriangle│ Rule #85 active │
 *   │                │           │              │ NOT your design │
 *   │ live-spec      │ emerald   │ Sparkles     │ Rule #85 closed │
 *   │                │           │              │ your vehicle    │
 *   │ replay-signed  │ emerald   │ ShieldCheck  │ Rule #75 signed │
 *   │ replay-sandbox │ sky       │ Beaker       │ Rule #75 draft  │
 *   │ replay-stale   │ amber     │ Clock        │ Rule #73 stale  │
 *   │ idle           │ slate     │ (none)       │ no data yet     │
 *   └─────────────────────────────────────────────────────────────┘
 *
 * The amber variants are the loudest — they discriminate the catastrophic
 * "you signed a number for the wrong vehicle" scenario (F-EXPERT-D2 +
 * F-EXPERT-D6 cross-contamination chain). The emerald variants are the
 * positive confirmation that the eyes-on-KPI moment is safe.
 *
 * Self-hides when `source === 'idle'` (no data yet) so the badge does not
 * compete with the operator's attention before there is anything to
 * disclaim.
 *
 * @req SR-RULE88-001 Rule #88 Rule #36 Rule #73 Rule #75 Rule #85
 * @req SR-DSN-RUN-VEHICLE-IDENTITY-001 Rule #80
 */
import { computed } from 'vue'
import {
  AlertOctagon,
  AlertTriangle,
  Beaker,
  Clock,
  ShieldCheck,
  Sparkles,
} from 'lucide-vue-next'

export type SimHudSource =
  | 'mismatch-vehicle' // Vehicle SWITCHED between Run and view (Rule #89 — RED)
  | 'live-default'    // Cinema Live mode + WASM default factory (Rule #85 active)
  | 'live-spec'       // Cinema Live mode + WASM user-spec (Rule #85 closed; future)
  | 'replay-signed'   // Replay /api/runs + signed vehicle (Rule #75 signed)
  | 'replay-sandbox'  // Replay /api/runs + sandbox vehicle (Rule #75 advisory)
  | 'replay-stale'    // Replay + vehicle edited after run (Rule #73 active)
  | 'idle'            // No data yet

interface Props {
  source: SimHudSource
  /**
   * Optional human-readable vehicle name shown on the chip. When omitted,
   * the chip falls back to a generic source phrase. Used by Cinema to
   * surface e.g. "AIM-9 Lite" or "Qabthah1" so the operator confirms
   * the named vehicle, not just the source category.
   */
  vehicleName?: string | null
}

const props = withDefaults(defineProps<Props>(), {
  vehicleName: null,
})

const variant = computed(() => {
  switch (props.source) {
    case 'mismatch-vehicle':
      return {
        icon: AlertOctagon,
        color: 'bg-red-600/30 text-red-100 border-red-400/60',
        ringColor: 'ring-red-400/50',
        label: props.vehicleName
          ? `wrong rocket — KPIs NOT for ${props.vehicleName}`
          : 'wrong rocket — KPIs for a different vehicle',
        ariaLabel: 'CRITICAL: KPIs were computed for a different vehicle than the one currently open in the wizard. Re-run before pinning a downstream decision.',
        tag: 'rule-89',
      }
    case 'live-default':
      return {
        icon: AlertTriangle,
        color: 'bg-amber-500/25 text-amber-200 border-amber-400/50',
        ringColor: 'ring-amber-400/40',
        label: props.vehicleName
          ? `default factory — NOT ${props.vehicleName}`
          : 'default factory rocket — NOT your design',
        ariaLabel: 'WARNING: KPIs are from the default factory rocket, NOT the vehicle you authored. See banner above for remediation.',
        tag: 'rule-85',
      }
    case 'live-spec':
      return {
        icon: Sparkles,
        color: 'bg-emerald-500/25 text-emerald-200 border-emerald-400/50',
        ringColor: 'ring-emerald-400/40',
        label: props.vehicleName
          ? `live sim — ${props.vehicleName}`
          : 'live sim — your authored vehicle',
        ariaLabel: 'KPIs are computed from the in-browser simulator wired to your authored vehicle spec.',
        tag: 'live-spec',
      }
    case 'replay-signed':
      return {
        icon: ShieldCheck,
        color: 'bg-emerald-500/25 text-emerald-200 border-emerald-400/50',
        ringColor: 'ring-emerald-400/40',
        label: props.vehicleName
          ? `signed ${props.vehicleName}`
          : 'signed vehicle',
        ariaLabel: 'KPIs are from a /api/runs replay computed against a signed vehicle record. Reproducible.',
        tag: 'rule-75-signed',
      }
    case 'replay-sandbox':
      return {
        icon: Beaker,
        color: 'bg-sky-500/25 text-sky-200 border-sky-400/50',
        ringColor: 'ring-sky-400/40',
        label: props.vehicleName
          ? `sandbox ${props.vehicleName}`
          : 'sandbox draft',
        ariaLabel: 'KPIs are from a /api/runs replay computed against an unsigned sandbox draft. Sign the vehicle before pinning a downstream decision.',
        tag: 'rule-75-sandbox',
      }
    case 'replay-stale':
      return {
        icon: Clock,
        color: 'bg-amber-500/25 text-amber-200 border-amber-400/50',
        ringColor: 'ring-amber-400/40',
        label: 'stale run — vehicle edited',
        ariaLabel: 'WARNING: the vehicle draft has been edited since this run was computed. The KPIs may not reflect the current design.',
        tag: 'rule-73-stale',
      }
    case 'idle':
    default:
      return null
  }
})

const isAmber = computed(
  () => props.source === 'live-default' || props.source === 'replay-stale',
)

const isCritical = computed(() => props.source === 'mismatch-vehicle')
</script>

<template>
  <!--
    Self-hides on idle so the badge never clutters the Cinema canvas
    before there is anything to disclaim. When visible, it ALWAYS sits
    inside the KPI grid card (parent component's responsibility) so the
    Rule #88 proximity contract holds: every KPI the operator reads is
    in the same visual region as the source label.
  -->
  <div
    v-if="variant"
    data-rule-88-source-badge
    :data-source="source"
    :data-tag="variant.tag"
    role="status"
    :aria-label="variant.ariaLabel"
    :class="[
      'flex w-full items-center gap-1.5 rounded-md border px-2 py-1 text-2xs font-medium tracking-tight backdrop-blur-sm',
      variant.color,
      isCritical ? 'animate-pulse-fast border-2 font-semibold' : isAmber ? 'animate-pulse-slow' : '',
    ]"
  >
    <component
      :is="variant.icon"
      class="h-3 w-3 shrink-0"
      :stroke-width="2"
      aria-hidden="true"
    />
    <span class="truncate" data-testid="sim-hud-source-label">
      {{ variant.label }}
    </span>
  </div>
</template>

<style scoped>
/* Slow pulse for amber (catastrophic) variants — fast enough to draw the
   eye, slow enough not to annoy. The default Tailwind `animate-pulse` is
   too fast for a persistent disclosure. */
@keyframes pulse-slow {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.75; }
}
.animate-pulse-slow {
  animation: pulse-slow 2.4s cubic-bezier(0.4, 0, 0.6, 1) infinite;
}

/* Faster + deeper pulse for the RED catastrophic-class `mismatch-vehicle`
   variant (Rule #89). Louder than the amber slow-pulse because vehicle
   SWITCH ⊃ version bump on the confusion-severity scale: with a version
   bump the rocket family is at least right; with a switch nothing is. */
@keyframes pulse-fast {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.6; }
}
.animate-pulse-fast {
  animation: pulse-fast 1.4s cubic-bezier(0.4, 0, 0.6, 1) infinite;
}
</style>
