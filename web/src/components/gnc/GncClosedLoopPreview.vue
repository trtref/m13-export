<script setup lang="ts">
import { computed, ref } from 'vue'

import type { AcceptanceReport } from '@/api/sim'
import {
  buildClosedLoopSnapshot,
  formatEngineeringValue,
  type VisualValue,
} from '@/lib/gncControlAllocationVisuals'
import type { TelemetryDataset } from '@/lib/mock-telemetry'
import type { AllocationBackend } from '@/types/gnc'

const props = defineProps<{
  dataset: TelemetryDataset | null
  acceptance: AcceptanceReport | null
  allocationBackend: AllocationBackend | null
}>()

const snapshot = computed(() => buildClosedLoopSnapshot(
  props.dataset,
  props.acceptance,
  props.allocationBackend,
))

const nodes = computed(() => [
  { id: 'command', title: 'Command', value: snapshot.value.command },
  { id: 'error', title: 'Error', value: snapshot.value.error },
  { id: 'controller', title: 'Controller', value: snapshot.value.controller },
  { id: 'actuator', title: 'Actuator', value: snapshot.value.actuator },
  { id: 'response', title: 'Response', value: snapshot.value.response },
] as const)

const disclosedNode = ref<string | null>(null)

const disclosedEntry = computed(() => {
  const selected = nodes.value.find((node) => node.id === disclosedNode.value)
  return selected ?? null
})

function primary(entry: VisualValue): string {
  if (!entry.available || entry.value == null) return entry.label
  return `${formatEngineeringValue(entry.value)} ${entry.unit}`.trim()
}

function tooltip(title: string, entry: VisualValue): string {
  const time = snapshot.value.timeS == null
    ? 'No retained run sample.'
    : `Retained sample T+${snapshot.value.timeS.toFixed(2)} s.`
  return `${title}: ${primary(entry)}. Source: ${entry.source}. ${time}`
}

function nodeState(id: string, entry: VisualValue): string {
  if (!entry.available) return 'unavailable'
  if (id === 'controller' && snapshot.value.controllerSaturated) return 'saturated'
  if (id === 'actuator' && (
    snapshot.value.finPositionSaturationCount > 0
    || snapshot.value.finRateSaturationCount > 0
  )) return 'saturated'
  return 'active'
}

function linkState(index: number): 'active' | 'unavailable' | 'not-realized' {
  if (snapshot.value.source !== 'run-trace') return 'unavailable'
  if (index === 3 && props.allocationBackend === 'tvc') return 'not-realized'
  const current = nodes.value[index]
  const next = nodes.value[index + 1]
  if (!current?.value.available || !next?.value.available) return 'unavailable'
  return 'active'
}

function disclose(id: string): void {
  disclosedNode.value = id
}

function marginValue(value: number | null, unit: string): string {
  if (value == null) return '—'
  if (value >= 1e300) return '∞'
  return `${formatEngineeringValue(value, 1)} ${unit}`
}
</script>

<template>
  <section
    class="closed-loop"
    data-testid="gnc-closed-loop-preview"
    :data-source="snapshot.source"
  >
    <header class="closed-loop__header">
      <div>
        <span class="closed-loop__eyebrow">Closed-loop evidence</span>
        <strong>
          {{ snapshot.domain?.replaceAll('_', ' ') ?? 'No selected command domain' }}
        </strong>
      </div>
      <div class="closed-loop__provenance">
        <span>{{ snapshot.timeS == null ? 'T+—' : `T+${snapshot.timeS.toFixed(2)} s` }}</span>
        <b :data-live="snapshot.source === 'run-trace'">
          {{ snapshot.source === 'run-trace' ? 'RUN TRACE' : 'NO TRACE' }}
        </b>
      </div>
    </header>

    <div class="closed-loop__stage" aria-label="Closed-loop signal route">
      <svg
        class="closed-loop__feedback"
        :class="{ 'is-muted': snapshot.source !== 'run-trace' || allocationBackend === 'tvc' }"
        viewBox="0 0 100 24"
        preserveAspectRatio="none"
        aria-hidden="true"
      >
        <path d="M94 5 V20 H18 V15" />
        <path d="M15 16 L18 12 L21 16" />
      </svg>

      <ol class="closed-loop__nodes">
        <li v-for="(node, index) in nodes" :key="node.id" class="closed-loop__node-slot">
          <button
            type="button"
            class="closed-loop__node"
            :class="`is-${nodeState(node.id, node.value)}`"
            :data-node="node.id"
            :data-state="nodeState(node.id, node.value)"
            :aria-label="tooltip(node.title, node.value)"
            :title="tooltip(node.title, node.value)"
            :aria-expanded="disclosedNode === node.id"
            @mouseenter="disclosedNode = node.id"
            @focus="disclosedNode = node.id"
            @click="disclose(node.id)"
          >
            <span>{{ node.title }}</span>
            <strong>{{ primary(node.value) }}</strong>
            <small
              v-if="!node.value.contextual && !(node.id === 'actuator' && allocationBackend === 'tvc')"
              class="closed-loop__node-source"
            >{{ node.value.source }}</small>
            <em v-if="node.value.contextual" class="closed-loop__context-only">CONTEXT ONLY</em>
            <em
              v-if="node.id === 'actuator' && allocationBackend === 'tvc'"
              class="closed-loop__not-realized"
            >COMMAND ONLY · NOT REALIZED</em>
          </button>
          <span
            v-if="index < nodes.length - 1"
            class="closed-loop__arrow"
            :class="`is-${linkState(index)}`"
            :data-link-state="linkState(index)"
            aria-hidden="true"
          >{{ linkState(index) === 'not-realized' ? '×' : '→' }}</span>
        </li>
      </ol>

      <p class="closed-loop__disclosure" aria-live="polite">
        <template v-if="disclosedEntry">
          <b>{{ disclosedEntry.title }}</b>
          {{ primary(disclosedEntry.value) }} · {{ disclosedEntry.value.source }} ·
          {{ snapshot.timeS == null ? 'no retained sample' : `retained T+${snapshot.timeS.toFixed(2)} s` }}
        </template>
        <template v-else>Focus or tap a node to inspect its retained source.</template>
      </p>
      <div
        class="closed-loop__mobile-feedback"
        :class="{ 'is-muted': snapshot.source !== 'run-trace' || allocationBackend === 'tvc' }"
        aria-hidden="true"
      >↖ FEEDBACK RETURN</div>
    </div>

    <footer class="closed-loop__footer">
      <div class="closed-loop__saturation" data-testid="control-saturation-summary">
        <span :class="{ 'is-alert': snapshot.controllerSaturated }">
          CTRL {{ snapshot.controllerSaturated ? 'SATURATED' : snapshot.source === 'run-trace' ? 'WITHIN LIMIT' : '—' }}
        </span>
        <span :class="{ 'is-alert': snapshot.finPositionSaturationCount > 0 }">
          POS SAT {{ snapshot.source === 'run-trace' ? snapshot.finPositionSaturationCount : '—' }}
        </span>
        <span :class="{ 'is-alert': snapshot.finRateSaturationCount > 0 }">
          RATE SAT {{ snapshot.source === 'run-trace' ? snapshot.finRateSaturationCount : '—' }}
        </span>
      </div>

      <div class="closed-loop__margin-group">
        <small class="closed-loop__margin-source">{{ snapshot.margins.source.toUpperCase() }}</small>
        <div class="closed-loop__margins">
        <span
          data-margin="gain"
          :data-state="snapshot.margins.gainPass == null ? 'unavailable' : snapshot.margins.gainPass ? 'pass' : 'fail'"
        >
          GM <b>{{ marginValue(snapshot.margins.gainDb, 'dB') }}</b><small> ≥ 6 dB</small>
        </span>
        <span
          data-margin="phase"
          :data-state="snapshot.margins.phasePass == null ? 'unavailable' : snapshot.margins.phasePass ? 'pass' : 'fail'"
        >
          PM <b>{{ marginValue(snapshot.margins.phaseDeg, '°') }}</b><small> ≥ 30°</small>
        </span>
        </div>
      </div>
    </footer>
  </section>
</template>

<style scoped>
.closed-loop {
  overflow: hidden;
  border: 1px solid rgb(255 255 255 / 0.09);
  border-radius: 8px;
  background: #080a0d;
  color: #f4f7f8;
}

.closed-loop__header,
.closed-loop__footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
  padding: 0.42rem 0.62rem;
}

.closed-loop__header {
  border-bottom: 1px solid rgb(255 255 255 / 0.07);
}

.closed-loop__header > div:first-child {
  display: grid;
  min-width: 0;
  grid-template-columns: auto minmax(0, 1fr);
  align-items: center;
  column-gap: 0.5rem;
  gap: 0.08rem;
}

.closed-loop__eyebrow,
.closed-loop__header strong,
.closed-loop__provenance,
.closed-loop__node span,
.closed-loop__node small,
.closed-loop__footer {
  font-family: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace;
}

.closed-loop__eyebrow {
  color: #7f8995;
  font-size: 0.625rem;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.closed-loop__header strong {
  overflow: hidden;
  color: #d9e0e4;
  font-size: 0.68rem;
  font-weight: 500;
  text-overflow: ellipsis;
  text-transform: uppercase;
  white-space: nowrap;
}

.closed-loop__provenance {
  display: flex;
  flex: none;
  align-items: center;
  gap: 0.45rem;
  color: #8a949f;
  font-size: 0.625rem;
}

.closed-loop__provenance b {
  border-left: 2px solid #66717c;
  color: #8f99a3;
  padding-left: 0.42rem;
  font-weight: 600;
}

.closed-loop__provenance b[data-live="true"] {
  border-color: #4fb8d6;
  color: #79cce4;
}

.closed-loop__stage {
  position: relative;
  min-height: 7rem;
  padding: 0.55rem 0.62rem 0.18rem;
}

.closed-loop__feedback {
  position: absolute;
  inset: 0.42rem 0.6rem 0.1rem;
  z-index: 0;
  width: calc(100% - 1.2rem);
  height: calc(100% - 0.52rem);
  fill: none;
  stroke: rgb(79 184 214 / 0.35);
  stroke-width: 0.65;
  vector-effect: non-scaling-stroke;
}

.closed-loop__feedback.is-muted {
  stroke: rgb(124 136 146 / 0.32);
  stroke-dasharray: 3 3;
}

.closed-loop__nodes {
  position: relative;
  z-index: 1;
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 0.72rem;
  margin: 0;
  padding: 0;
  list-style: none;
}

.closed-loop__node-slot {
  position: relative;
  min-width: 0;
}

.closed-loop__node {
  display: grid;
  width: 100%;
  min-width: 0;
  min-height: 3.8rem;
  align-content: center;
  gap: 0.16rem;
  border: 1px solid rgb(79 184 214 / 0.4);
  border-radius: 6px;
  background: #0d1115;
  padding: 0.48rem;
  text-align: left;
  transition: border-color 140ms ease, background-color 140ms ease;
}

.closed-loop__node:hover,
.closed-loop__node:focus-visible {
  border-color: #79cce4;
  background: #10171c;
  outline: none;
}

.closed-loop__node:focus-visible {
  box-shadow: 0 0 0 2px rgb(79 184 214 / 0.25);
}

.closed-loop__node > span {
  color: #77c9e1;
  font-size: 0.625rem;
  letter-spacing: 0.06em;
  text-transform: uppercase;
}

.closed-loop__node strong {
  overflow: hidden;
  color: #f4f7f8;
  font-family: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.69rem;
  font-weight: 500;
  line-height: 1rem;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.closed-loop__node small {
  overflow: visible;
  color: #919ca6;
  font-size: 0.625rem;
  line-height: 0.8rem;
  white-space: normal;
}

.closed-loop__not-realized {
  color: #dca95f;
  font-family: "JetBrains Mono", ui-monospace, monospace;
  font-size: 0.625rem;
  font-style: normal;
  font-weight: 600;
  line-height: 0.8rem;
}

.closed-loop__context-only {
  color: #9aa4ad;
  font-family: "JetBrains Mono", ui-monospace, monospace;
  font-size: 0.625rem;
  font-style: normal;
  line-height: 0.8rem;
}

.closed-loop__node.is-unavailable {
  border-style: dashed;
  border-color: rgb(146 156 166 / 0.26);
}

.closed-loop__node.is-unavailable > span,
.closed-loop__node.is-unavailable strong {
  color: #828c96;
}

.closed-loop__node.is-saturated {
  border-color: rgb(248 93 105 / 0.85);
  background: rgb(91 20 28 / 0.18);
}

.closed-loop__node.is-saturated > span {
  color: #ff7d88;
}

.closed-loop__arrow {
  position: absolute;
  top: 1.65rem;
  right: -0.62rem;
  color: #5fc1df;
  font-family: "JetBrains Mono", ui-monospace, monospace;
  font-size: 0.72rem;
}

.closed-loop__arrow.is-unavailable,
.closed-loop__arrow.is-not-realized {
  color: #606a74;
}

.closed-loop__arrow.is-not-realized {
  text-decoration: line-through;
}

.closed-loop__disclosure {
  min-height: 1.1rem;
  margin: 0.38rem 0 0;
  overflow: hidden;
  color: #919ca6;
  font-family: "JetBrains Mono", ui-monospace, monospace;
  font-size: 0.625rem;
  line-height: 1rem;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.closed-loop__disclosure b {
  color: #b9e7f3;
  font-weight: 500;
}

.closed-loop__mobile-feedback {
  display: none;
}

.closed-loop__footer {
  border-top: 1px solid rgb(255 255 255 / 0.07);
  color: #7f8995;
  font-size: 0.625rem;
}

.closed-loop__saturation,
.closed-loop__margins {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.4rem;
}

.closed-loop__saturation span,
.closed-loop__margins > span {
  border-left: 2px solid #58636d;
  padding-left: 0.34rem;
}

.closed-loop__saturation span:not(.is-alert) {
  color: #77b99a;
}

.closed-loop__saturation span.is-alert,
.closed-loop__margins > span[data-state="fail"] {
  border-color: #f45f6d;
  color: #ff7884;
}

.closed-loop__margins > span[data-state="pass"] {
  border-color: #4da978;
  color: #83cda5;
}

.closed-loop__margins > span[data-state="unavailable"] {
  border-color: #58636d;
  color: #7f8995;
}

.closed-loop__margins b {
  color: currentColor;
  font-weight: 600;
}

.closed-loop__margin-group {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 0.15rem;
}

.closed-loop__margin-source {
  color: #7e8993;
  font-family: "JetBrains Mono", ui-monospace, monospace;
  font-size: 0.625rem;
}

.closed-loop__margins small {
  color: #68737d;
}

@media (max-width: 560px) {
  .closed-loop__header > div:first-child {
    grid-template-columns: minmax(0, 1fr);
  }

  .closed-loop__nodes {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }

  .closed-loop__node-slot:nth-child(4) {
    grid-column: 2;
  }

  .closed-loop__node-slot:nth-child(5) {
    grid-column: 3;
  }

  .closed-loop__feedback {
    display: none;
  }

  .closed-loop__node-slot:nth-child(3) .closed-loop__arrow {
    top: auto;
    right: 42%;
    bottom: -1rem;
    transform: rotate(135deg);
  }

  .closed-loop__mobile-feedback {
    display: block;
    margin-top: 0.35rem;
    border-top: 1px solid rgb(79 184 214 / 0.34);
    color: #68bfd9;
    padding-top: 0.25rem;
    font-family: "JetBrains Mono", ui-monospace, monospace;
    font-size: 0.625rem;
    text-align: right;
  }

  .closed-loop__mobile-feedback.is-muted {
    border-top-style: dashed;
    border-top-color: rgb(124 136 146 / 0.35);
    color: #6e7881;
  }

  .closed-loop__disclosure {
    white-space: normal;
  }

  .closed-loop__node-source {
    display: none;
  }

  .closed-loop__node {
    min-height: 3.6rem;
  }

  .closed-loop__footer {
    align-items: center;
    flex-flow: row wrap;
  }

  .closed-loop__margin-group {
    display: flex;
    width: 100%;
    align-items: center;
    justify-content: space-between;
    gap: 0.4rem;
  }
}

@media (prefers-reduced-motion: reduce) {
  .closed-loop__node {
    transition: none;
  }
}
</style>
