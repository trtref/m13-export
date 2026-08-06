<script setup lang="ts">
import { computed } from 'vue'

import {
  buildAllocationSnapshot,
  formatEngineeringValue,
} from '@/lib/gncControlAllocationVisuals'
import type { TelemetryDataset } from '@/lib/mock-telemetry'
import type { AllocationBackend } from '@/types/gnc'

const props = defineProps<{
  dataset: TelemetryDataset | null
  backend: AllocationBackend | null
  selectedLabel: string | null
  routeLabel: string
  overviewItems: ReadonlyArray<{ label: string; value: string }>
  finMaxDeg: number | null
  finQFloorPa: number | null
  tvcMaxDeg: number | null
  rcsMomentPerThrusterNm: number | null
  qLowPa: number | null
  qHighPa: number | null
  finLayout: string
  finLocation: string
}>()

const snapshot = computed(() => buildAllocationSnapshot(
  props.dataset,
  props.backend,
  {
    finMaxDeg: props.finMaxDeg,
    tvcMaxDeg: props.tvcMaxDeg,
    qLowPa: props.qLowPa,
    qHighPa: props.qHighPa,
  },
))

const finAnchors = [
  { x: 90, y: 20, rotation: -90 },
  { x: 145, y: 74, rotation: 0 },
  { x: 90, y: 128, rotation: 90 },
  { x: 35, y: 74, rotation: 180 },
]

function finTransform(index: number, kind: 'command' | 'actual'): string {
  const anchor = finAnchors[index]
  if (!anchor) return ''
  const values = kind === 'command' ? snapshot.value.finCommandDeg : snapshot.value.finActualDeg
  const angle = Number.isFinite(values[index]) ? values[index] : 0
  return `rotate(${anchor.rotation + angle} ${anchor.x} ${anchor.y})`
}

function finState(index: number): string {
  if (snapshot.value.finPositionSaturated[index]) return 'POS SAT'
  if (snapshot.value.finRateSaturated[index]) return 'RATE SAT'
  if (snapshot.value.source === 'run-trace') return 'OK'
  return '—'
}

function fmt(value: number | null, digits = 1): string {
  return formatEngineeringValue(value, digits)
}

function usage(value: number | null): string {
  return value == null ? '—' : `${fmt(value * 100, 0)}%`
}

function axisValue(index: number): string {
  const value = snapshot.value.requestedMomentBodyNm?.[index]
  return Number.isFinite(value) ? fmt(value!, 2) : '—'
}

function crossoverLeft(): string {
  const position = snapshot.value.qCrossoverPosition
  return position == null ? '0%' : `${Math.max(0, Math.min(100, position * 100))}%`
}

const hasTvcCommand = computed(() => snapshot.value.activeChannels.includes('tvc-command'))
</script>

<template>
  <section
    class="allocation-visual"
    data-testid="gnc-allocation-geometry"
    :data-backend="backend ?? 'unset'"
    :data-source="snapshot.source"
  >
    <header class="allocation-visual__header">
      <div>
        <span>Actuator allocation</span>
        <strong>{{ selectedLabel ?? 'Allocator not selected' }}</strong>
        <small>{{ routeLabel }}</small>
      </div>
      <div class="allocation-visual__source">
        <span>{{ snapshot.timeS == null ? 'T+—' : `T+${snapshot.timeS.toFixed(2)} s` }}</span>
        <b :data-live="snapshot.source === 'run-trace'">
          {{ snapshot.source === 'run-trace' ? 'RUN TRACE' : 'CONFIGURATION' }}
        </b>
      </div>
    </header>

    <div class="allocation-visual__body">
      <div class="allocation-visual__geometry">
        <!-- Fins — rear view; cyan is command, white is retained actual. -->
        <svg
          v-if="backend === 'fins'"
          class="allocation-schematic"
          :class="{ 'is-unavailable': snapshot.source !== 'run-trace' }"
          viewBox="0 0 180 148"
          role="img"
          :aria-label="`Four-fin ${finLayout} rear view. Cyan command and white actual deflection.`"
        >
          <circle cx="90" cy="74" r="36" class="body-ring" />
          <circle cx="90" cy="74" r="8" class="body-core" />
          <path d="M90 32V116M48 74H132" class="axis" />
          <g v-for="(anchor, index) in finAnchors" :key="index">
            <rect :x="anchor.x - 7" :y="anchor.y - 7" width="14" height="14" rx="2" class="fin-base" />
            <line :x1="anchor.x" :y1="anchor.y" :x2="anchor.x + 22" :y2="anchor.y" class="fin-command" :transform="finTransform(index, 'command')" />
            <line :x1="anchor.x" :y1="anchor.y" :x2="anchor.x + 17" :y2="anchor.y" class="fin-actual" :class="{ saturated: finState(index) !== 'OK' && finState(index) !== '—' }" :transform="finTransform(index, 'actual')" />
            <text :x="anchor.x" :y="anchor.y + 3" text-anchor="middle">{{ index + 1 }}</text>
          </g>
          <text x="8" y="12" class="legend-command">CMD</text>
          <text x="44" y="12" class="legend-actual">ACTUAL</text>
          <text x="172" y="142" text-anchor="end" class="layout-label">{{ finLayout }} · {{ finLocation }}</text>
        </svg>

        <!-- TVC — command geometry only; plant realization is deliberately absent. -->
        <svg
          v-else-if="backend === 'tvc'"
          class="allocation-schematic"
          :class="{ 'is-unavailable': snapshot.source !== 'run-trace' }"
          viewBox="0 0 180 148"
          role="img"
          aria-label="TVC nozzle command crosshair. Command only, not realized by the plant."
        >
          <path d="M56 22H124L113 82H67Z" class="nozzle-body" />
          <ellipse cx="90" cy="84" rx="27" ry="12" class="nozzle-ring" />
          <path d="M90 84V132M44 104H136" class="axis" />
          <circle cx="90" cy="104" r="27" class="travel-ring" />
          <line x1="90" y1="104" :x2="90 + ((snapshot.tvcCommandDeg[1] ?? 0) / Math.max(tvcMaxDeg ?? 1, 1)) * 24" :y2="104 - ((snapshot.tvcCommandDeg[0] ?? 0) / Math.max(tvcMaxDeg ?? 1, 1)) * 24" class="gimbal-vector" />
          <circle :cx="90 + ((snapshot.tvcCommandDeg[1] ?? 0) / Math.max(tvcMaxDeg ?? 1, 1)) * 24" :cy="104 - ((snapshot.tvcCommandDeg[0] ?? 0) / Math.max(tvcMaxDeg ?? 1, 1)) * 24" r="3" class="gimbal-point" />
          <text x="90" y="143" text-anchor="middle" class="layout-label">PITCH / YAW COMMAND</text>
        </svg>

        <!-- RCS — fixed convention only; no individual thruster is claimed active. -->
        <svg
          v-else-if="backend === 'rcs'"
          class="allocation-schematic"
          :class="{ 'is-unavailable': snapshot.source !== 'run-trace' }"
          viewBox="0 0 180 148"
          role="img"
          aria-label="Fixed six-thruster RCS direction convention. Aggregate activity only; no individual firing identity."
        >
          <rect x="66" y="19" width="48" height="110" rx="20" class="vehicle-body" />
          <path d="M90 8L80 23H100Z" class="vehicle-nose" />
          <g v-for="index in 6" :key="index" :transform="`translate(${index % 2 === 0 ? 54 : 126} ${34 + Math.floor(index / 2) * 36})`">
            <circle r="5" class="thruster" />
            <path :d="index % 2 === 0 ? 'M-5 0H-22M-22 0L-16-4M-22 0L-16 4' : 'M5 0H22M22 0L16-4M22 0L16 4'" class="thruster-arrow" />
          </g>
          <text x="90" y="71" text-anchor="middle" class="rcs-count">{{ snapshot.rcsPulseCount ?? '—' }}</text>
          <text x="90" y="84" text-anchor="middle" class="layout-label">AGG PULSES</text>
          <text x="90" y="143" text-anchor="middle" class="layout-label">NO PER-THRUSTER IDENTITY</text>
        </svg>

        <!-- Blended — the only exact distribution datum is q-crossover position. -->
        <div v-else-if="backend === 'blended'" class="blend-schematic" role="img" aria-label="Blended allocator q-crossover position and channels present in retained trace">
          <div class="blend-schematic__rocket">
            <span class="blend-schematic__nose" />
            <span class="blend-schematic__body" />
            <span class="blend-schematic__fin left" />
            <span class="blend-schematic__fin right" />
          </div>
          <div class="blend-schematic__channels">
            <span :data-active="snapshot.activeChannels.includes('rcs')">RCS aggregate</span>
            <span :data-active="snapshot.activeChannels.includes('fins')">Fins</span>
            <span v-if="hasTvcCommand" data-active="true" data-command-only="true">TVC cmd only</span>
          </div>
          <div class="crossover" data-testid="q-crossover-position">
            <div class="crossover__labels"><span>q low</span><span>transition</span><span>q high</span></div>
            <div class="crossover__track"><i :style="{ left: crossoverLeft() }" /></div>
            <p>{{ snapshot.qbarPa == null ? 'No retained q̄' : `q̄ ${fmt(snapshot.qbarPa, 0)} Pa` }}</p>
          </div>
        </div>

        <svg
          v-else
          class="allocation-schematic"
          :class="{ 'is-unavailable': snapshot.source !== 'run-trace' }"
          viewBox="0 0 180 148"
          role="img"
          aria-label="Neutral vehicle geometry with no active allocation"
        >
          <path d="M90 11L74 38V117L63 133H117L106 117V38Z" class="neutral-vehicle" />
          <path d="M74 103L49 124H74M106 103L131 124H106" class="neutral-fin" />
          <text x="90" y="72" text-anchor="middle" class="neutral-label">NO ACTIVE</text>
          <text x="90" y="84" text-anchor="middle" class="neutral-label">ALLOCATION</text>
        </svg>
      </div>

      <aside class="allocation-visual__evidence">
        <div class="requested-strip" data-testid="requested-moment-strip">
          <span>REQUESTED · N·m</span>
          <dl>
            <div><dt>Mx</dt><dd>{{ axisValue(0) }}</dd></div>
            <div><dt>My</dt><dd>{{ axisValue(1) }}</dd></div>
            <div><dt>Mz</dt><dd>{{ axisValue(2) }}</dd></div>
          </dl>
        </div>

        <div v-if="backend === 'fins'" class="authority" data-authority="fin-travel">
          <span>FIN TRAVEL</span><strong>{{ usage(snapshot.finTravelUsage) }}</strong>
          <small>command / {{ finMaxDeg == null ? '—' : `${fmt(finMaxDeg)}°` }} mechanical limit</small>
          <div class="fin-states">
            <i v-for="index in 4" :key="index" :data-saturated="finState(index - 1) !== 'OK' && finState(index - 1) !== '—'">F{{ index }} {{ finState(index - 1) }}</i>
          </div>
          <small>q̄ {{ fmt(snapshot.qbarPa, 0) }} / floor {{ fmt(finQFloorPa, 0) }} Pa</small>
        </div>

        <div v-else-if="backend === 'tvc'" class="authority" data-authority="gimbal-travel-command">
          <span>GIMBAL TRAVEL COMMAND</span><strong>{{ usage(snapshot.tvcTravelUsage) }}</strong>
          <small>command / {{ tvcMaxDeg == null ? '—' : `${fmt(tvcMaxDeg)}°` }} authored max</small>
          <em>COMMAND ONLY · NOT REALIZED</em>
        </div>

        <div v-else-if="backend === 'rcs'" class="authority" data-authority="configured-rcs-moment">
          <span>CONFIGURED RCS MOMENT</span><strong>{{ fmt(rcsMomentPerThrusterNm, 2) }} N·m</strong>
          <small>per thruster configuration · pulse L1 {{ fmt(snapshot.rcsPulseL1, 2) }}</small>
          <em class="neutral">AGGREGATE ACTIVITY · NO FIRING IDENTITY</em>
        </div>

        <div v-else-if="backend === 'blended'" class="authority" data-authority="q-crossover-position">
          <span>Q-CROSSOVER POSITION</span><strong>{{ usage(snapshot.qCrossoverPosition) }}</strong>
          <small>{{ fmt(qLowPa, 0) }} → {{ fmt(qHighPa, 0) }} Pa · not an inferred exact split</small>
          <em v-if="hasTvcCommand">TVC COMMAND ONLY · NOT REALIZED</em>
        </div>

        <div v-else class="authority is-muted" data-authority="none">
          <span>ACTUATOR AUTHORITY</span><strong>—</strong>
          <small>{{ snapshot.source === 'run-trace' ? 'No active allocation' : 'No retained run telemetry' }}</small>
        </div>

        <dl class="allocation-visual__facts">
          <div v-for="item in overviewItems" :key="item.label">
            <dt>{{ item.label }}</dt><dd>{{ item.value }}</dd>
          </div>
        </dl>
      </aside>
    </div>
  </section>
</template>

<style scoped>
.allocation-visual {
  overflow: hidden;
  border-top: 1px solid rgb(79 184 214 / 0.22);
  border-bottom: 1px solid rgb(255 255 255 / 0.08);
  background: #080a0d;
  color: #f4f7f8;
}

.allocation-visual__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
  border-bottom: 1px solid rgb(255 255 255 / 0.07);
  padding: 0.42rem 0.62rem;
}

.allocation-visual__header > div:first-child {
  display: grid;
  min-width: 0;
  grid-template-columns: auto auto minmax(0, 1fr);
  align-items: center;
  gap: 0.5rem;
}

.allocation-visual__header > div:first-child {
  display: grid;
  min-width: 0;
  gap: 0.04rem;
}

.allocation-visual__header span,
.allocation-visual__header small,
.allocation-visual__source,
.requested-strip,
.authority,
.allocation-visual__facts,
.allocation-schematic text,
.blend-schematic {
  font-family: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace;
}

.allocation-visual__header span {
  color: #7d8794;
  font-size: 0.625rem;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.allocation-visual__header strong {
  color: #f4f7f8;
  font-family: "JetBrains Mono", ui-monospace, monospace;
  font-size: 0.82rem;
  font-weight: 550;
}

.allocation-visual__header small {
  color: #929ca6;
  font-size: 0.625rem;
  line-height: 0.8rem;
  white-space: normal;
}

.allocation-visual__source {
  display: flex;
  flex: none;
  gap: 0.45rem;
  color: #7c8792;
  font-size: 0.625rem;
}

.allocation-visual__source b {
  border-left: 2px solid #65707a;
  color: #929ca6;
  padding-left: 0.42rem;
}

.allocation-visual__source b[data-live="true"] {
  border-color: #4fb8d6;
  color: #78cbe3;
}

.allocation-visual__body {
  display: grid;
  grid-template-columns: minmax(9.5rem, 0.78fr) minmax(13rem, 1.22fr);
  min-height: 10.2rem;
}

.allocation-visual__geometry {
  display: grid;
  min-width: 0;
  place-items: center;
  border-right: 1px solid rgb(255 255 255 / 0.07);
  background-image:
    linear-gradient(rgb(255 255 255 / 0.025) 1px, transparent 1px),
    linear-gradient(90deg, rgb(255 255 255 / 0.025) 1px, transparent 1px);
  background-position: center;
  background-size: 20px 20px;
}

.allocation-schematic {
  width: min(100%, 10.8rem);
  height: 7.4rem;
  overflow: visible;
}

.body-ring,
.body-core,
.fin-base,
.nozzle-body,
.nozzle-ring,
.vehicle-body,
.neutral-vehicle {
  fill: #10151a;
  stroke: #65717b;
  stroke-width: 1;
}

.body-core {
  fill: #171e24;
}

.axis,
.travel-ring {
  fill: none;
  stroke: rgb(129 143 155 / 0.35);
  stroke-dasharray: 3 3;
  stroke-width: 0.8;
}

.fin-command,
.gimbal-vector {
  stroke: #55bddc;
  stroke-linecap: round;
  stroke-width: 2.4;
}

.fin-actual {
  stroke: #f4f7f8;
  stroke-linecap: round;
  stroke-width: 1.5;
}

.fin-actual.saturated {
  stroke: #ff6674;
}

.allocation-schematic.is-unavailable .fin-command,
.allocation-schematic.is-unavailable .fin-actual,
.allocation-schematic.is-unavailable .gimbal-vector {
  stroke: #5f6972;
  stroke-dasharray: 3 3;
}

.allocation-schematic.is-unavailable .gimbal-point {
  fill: #5f6972;
}

.allocation-schematic text {
  fill: #a8b1b9;
  font-size: 10px;
}

.legend-command { fill: #63c6e3 !important; }
.legend-actual { fill: #eef2f4 !important; }
.layout-label { fill: #8b959e !important; font-size: 9.5px !important; }

.gimbal-point {
  fill: #55bddc;
}

.vehicle-nose,
.neutral-fin {
  fill: #161c21;
  stroke: #65717b;
}

.thruster {
  fill: #11171c;
  stroke: #778590;
}

.thruster-arrow {
  fill: none;
  stroke: #7e8993;
  stroke-linecap: round;
  stroke-linejoin: round;
}

.rcs-count {
  fill: #6cc6df !important;
  font-size: 14px !important;
  font-weight: 600;
}

.neutral-label {
  fill: #7c8790 !important;
  font-size: 10px !important;
  letter-spacing: 0.08em;
}

.allocation-visual__evidence {
  display: grid;
  min-width: 0;
  align-content: center;
  gap: 0.32rem;
  padding: 0.42rem 0.56rem;
}

.requested-strip > span,
.authority > span {
  color: #77838e;
  font-size: 0.625rem;
  letter-spacing: 0.06em;
}

.requested-strip dl {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 1px;
  margin: 0.16rem 0 0;
  overflow: hidden;
  border: 1px solid rgb(255 255 255 / 0.07);
  border-radius: 5px;
  background: rgb(255 255 255 / 0.07);
}

.requested-strip dl div {
  display: flex;
  justify-content: space-between;
  gap: 0.3rem;
  background: #0c1014;
  padding: 0.23rem 0.32rem;
}

.requested-strip dt { color: #8a949d; font-size: 0.625rem; }
.requested-strip dd { margin: 0; color: #dce3e6; font-size: 0.625rem; }

.authority {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 0.12rem 0.5rem;
  border-left: 2px solid #4fb8d6;
  background: rgb(79 184 214 / 0.055);
  padding: 0.3rem 0.42rem;
}

.authority strong {
  color: #eaf0f2;
  font-size: 0.76rem;
  font-weight: 550;
}

.authority small {
  grid-column: 1 / -1;
  color: #84909a;
  font-size: 0.625rem;
}

.authority em {
  grid-column: 1 / -1;
  margin-top: 0.15rem;
  color: #e4a958;
  font-size: 0.625rem;
  font-style: normal;
  font-weight: 600;
  letter-spacing: 0.05em;
}

.authority em.neutral { color: #a3adb6; }
.authority.is-muted { border-color: #626c75; background: rgb(255 255 255 / 0.025); }

.fin-states {
  display: flex;
  grid-column: 1 / -1;
  flex-wrap: wrap;
  gap: 0.25rem;
}

.fin-states i {
  color: #7fc59e;
  font-size: 0.625rem;
  font-style: normal;
}

.fin-states i[data-saturated="true"] { color: #ff7180; }

.allocation-visual__facts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.45rem;
  margin: 0;
}

.allocation-visual__facts div { min-width: 0; }
.allocation-visual__facts dt { color: #89939c; font-size: 0.625rem; text-transform: uppercase; }
.allocation-visual__facts dd { margin: 0.04rem 0 0; overflow: hidden; color: #c1c9ce; font-size: 0.625rem; text-overflow: ellipsis; white-space: nowrap; }

.blend-schematic {
  display: grid;
  width: min(100%, 13rem);
  gap: 0.38rem;
  padding: 0.38rem;
}

.blend-schematic__rocket {
  position: relative;
  width: 5.8rem;
  height: 2rem;
  margin: auto;
}

.blend-schematic__body {
  position: absolute;
  top: 0.65rem;
  right: 0.7rem;
  left: 0.7rem;
  height: 0.7rem;
  border: 1px solid #65717b;
  background: #11171c;
}

.blend-schematic__nose {
  position: absolute;
  top: 0.65rem;
  right: 0;
  border-top: 0.35rem solid transparent;
  border-bottom: 0.35rem solid transparent;
  border-left: 0.7rem solid #65717b;
}

.blend-schematic__fin {
  position: absolute;
  left: 1rem;
  border-right: 0.6rem solid transparent;
  border-bottom: 0.62rem solid #65717b;
}

.blend-schematic__fin.left { top: 0; }
.blend-schematic__fin.right { bottom: 0; transform: rotate(180deg); }

.blend-schematic__channels {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 0.3rem;
}

.blend-schematic__channels span {
  border: 1px dashed #56616b;
  color: #6f7a84;
  padding: 0.18rem 0.3rem;
  font-size: 0.625rem;
}

.blend-schematic__channels span[data-active="true"] {
  border-style: solid;
  border-color: #4fb8d6;
  color: #78cbe3;
}

.blend-schematic__channels span[data-command-only="true"] {
  border-color: #ae8348;
  color: #d9a65e;
}

.crossover__labels {
  display: flex;
  justify-content: space-between;
  color: #76818b;
  font-size: 0.625rem;
}

.crossover__track {
  position: relative;
  height: 3px;
  margin-top: 0.25rem;
  background: #313b43;
}

.crossover__track i {
  position: absolute;
  top: 50%;
  width: 7px;
  height: 11px;
  border: 1px solid #9fe4f6;
  background: #4fb8d6;
  transform: translate(-50%, -50%);
}

.crossover p {
  margin: 0.25rem 0 0;
  color: #a6b0b8;
  font-size: 0.625rem;
  text-align: center;
}

@media (max-width: 560px) {
  .allocation-visual__header {
    align-items: start;
  }

  .allocation-visual__header > div:first-child {
    grid-template-columns: minmax(0, 1fr);
    gap: 0.06rem;
  }

  .allocation-visual__header > div:first-child small {
    grid-column: 1;
  }

  .allocation-visual__body {
    grid-template-columns: minmax(5.6rem, 0.55fr) minmax(0, 1.45fr);
  }

  .allocation-visual__geometry {
    min-height: 10.2rem;
    border-right: 1px solid rgb(255 255 255 / 0.07);
    border-bottom: 0;
  }

  .allocation-schematic {
    height: 7rem;
  }

  .allocation-visual__evidence {
    padding: 0.32rem;
  }

  .allocation-visual__facts {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 0.2rem;
  }

  .authority {
    grid-template-columns: minmax(0, 1fr) auto;
  }

  .fin-states {
    gap: 0.14rem;
  }

  .blend-schematic {
    width: 100%;
    padding: 0.2rem;
  }
}
</style>
