<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { t } from '@/i18n/useI18n'

const props = withDefaults(
  defineProps<{
    active?: boolean
  }>(),
  { active: true },
)

type StationIndex = 0 | 1 | 2

const rootEl = ref<HTMLDivElement | null>(null)
const canvasEl = ref<HTMLCanvasElement | null>(null)
const activeStation = ref<StationIndex>(1)

const stations = computed(() => [
  {
    index: 0 as StationIndex,
    label: t('home.discipline.visual.page'),
    x: 22,
    y: 66,
  },
  {
    index: 1 as StationIndex,
    label: t('home.discipline.visual.decision'),
    x: 50,
    y: 73,
  },
  {
    index: 2 as StationIndex,
    label: t('home.discipline.visual.signature'),
    x: 78,
    y: 66,
  },
])

const pointer = {
  x: 0.5,
  y: 0.5,
  targetX: 0.5,
  targetY: 0.5,
}

interface Packet {
  t: number
  lane: number
  speed: number
  size: number
}

interface Contact {
  x: number
  y: number
  size: number
  phase: number
  hostile: boolean
}

const packets: Packet[] = Array.from({ length: 46 }, (_, i) => ({
  t: (i * 0.071) % 1,
  lane: (i % 13) - 6,
  speed: 0.038 + (i % 7) * 0.006,
  size: 1.2 + (i % 4) * 0.45,
}))

const contacts: Contact[] = [
  { x: 0.17, y: 0.4, size: 15, phase: 0.12, hostile: false },
  { x: 0.29, y: 0.62, size: 12, phase: 0.46, hostile: false },
  { x: 0.68, y: 0.36, size: 18, phase: 0.77, hostile: true },
  { x: 0.82, y: 0.58, size: 14, phase: 0.31, hostile: true },
]

let ctx: CanvasRenderingContext2D | null = null
let frameId = 0
let resizeObserver: ResizeObserver | null = null
let width = 0
let height = 0
let lastMs = 0
let sealPulse = 0

function stationClass(index: StationIndex): string {
  return index === activeStation.value ? 'is-active' : ''
}

function activateStation(index: StationIndex): void {
  activeStation.value = index
  sealPulse = 1
}

function resizeCanvas(): void {
  const canvas = canvasEl.value
  const root = rootEl.value
  if (canvas === null || root === null) return
  const rect = root.getBoundingClientRect()
  const dpr = Math.min(2, window.devicePixelRatio || 1)
  width = Math.max(1, rect.width)
  height = Math.max(1, rect.height)
  canvas.width = Math.round(width * dpr)
  canvas.height = Math.round(height * dpr)
  canvas.style.width = `${width}px`
  canvas.style.height = `${height}px`
  ctx = canvas.getContext('2d')
  ctx?.setTransform(dpr, 0, 0, dpr, 0, 0)
}

function onPointerMove(event: PointerEvent): void {
  if (!props.active) return
  const root = rootEl.value
  if (root === null) return
  const rect = root.getBoundingClientRect()
  const x = (event.clientX - rect.left) / rect.width
  const y = (event.clientY - rect.top) / rect.height
  if (x < -0.05 || x > 1.05 || y < -0.05 || y > 1.05) {
    pointer.targetX = 0.5
    pointer.targetY = 0.5
    return
  }
  pointer.targetX = Math.min(1, Math.max(0, x))
  pointer.targetY = Math.min(1, Math.max(0, y))
}

function cubic(
  a: number,
  b: number,
  c: number,
  d: number,
  u: number,
): number {
  const v = 1 - u
  return v * v * v * a + 3 * v * v * u * b + 3 * v * u * u * c + u * u * u * d
}

function routePoint(u: number, lane = 0): { x: number; y: number } {
  const px = (pointer.x - 0.5) * width * 0.18
  const py = (pointer.y - 0.5) * height * 0.16
  const wave = Math.sin(u * Math.PI * 3 + lane * 0.55 + lastMs * 0.0012)
  return {
    x: cubic(width * 0.1, width * 0.31 + px, width * 0.66 + px, width * 0.9, u),
    y:
      cubic(height * 0.7, height * 0.32 + py, height * 0.82 - py, height * 0.38, u) +
      lane * 5.2 +
      wave * 12,
  }
}

function drawBackground(context: CanvasRenderingContext2D): void {
  const glow = context.createRadialGradient(
    width * 0.5,
    height * 0.55,
    0,
    width * 0.5,
    height * 0.55,
    Math.max(width, height) * 0.55,
  )
  glow.addColorStop(0, 'rgba(121,151,96,0.16)')
  glow.addColorStop(0.32, 'rgba(79,184,214,0.07)')
  glow.addColorStop(0.68, 'rgba(121,151,96,0.035)')
  glow.addColorStop(1, 'rgba(121,151,96,0)')
  context.fillStyle = glow
  context.fillRect(0, 0, width, height)

  context.save()
  context.globalAlpha = 0.32
  context.strokeStyle = 'rgba(166,188,126,0.12)'
  context.lineWidth = 1
  for (let x = width * 0.1; x < width * 0.94; x += 96) {
    context.beginPath()
    context.moveTo(x + (pointer.x - 0.5) * 18, height * 0.17)
    context.lineTo(x - (pointer.x - 0.5) * 22, height * 0.88)
    context.stroke()
  }
  for (let y = height * 0.2; y < height * 0.88; y += 58) {
    context.beginPath()
    context.moveTo(width * 0.12, y + (pointer.y - 0.5) * 12)
    context.lineTo(width * 0.9, y - (pointer.y - 0.5) * 12)
    context.stroke()
  }
  context.globalAlpha = 0.24
  context.strokeStyle = 'rgba(245,180,67,0.18)'
  for (let x = width * 0.2; x < width * 0.86; x += 192) {
    context.beginPath()
    context.moveTo(x, height * 0.14)
    context.lineTo(x + width * 0.16, height * 0.88)
    context.stroke()
  }

  context.globalAlpha = 0.42
  context.strokeStyle = 'rgba(166,188,126,0.1)'
  context.lineWidth = 1
  for (let y = height * 0.28; y < height * 0.83; y += 112) {
    context.beginPath()
    context.moveTo(width * 0.22, y)
    context.lineTo(width * 0.78, y)
    context.stroke()
  }
  context.restore()
}

function drawTacticalSweep(context: CanvasRenderingContext2D): void {
  const cx = width * (0.5 + (pointer.x - 0.5) * 0.05)
  const cy = height * (0.5 + (pointer.y - 0.5) * 0.04)
  const radius = Math.min(width, height) * 0.43
  const angle = lastMs * 0.00038

  context.save()
  context.translate(cx, cy)
  context.rotate(angle)
  const sweep = context.createRadialGradient(0, 0, 0, 0, 0, radius)
  sweep.addColorStop(0, 'rgba(166,188,126,0.18)')
  sweep.addColorStop(0.45, 'rgba(166,188,126,0.075)')
  sweep.addColorStop(1, 'rgba(166,188,126,0)')
  context.beginPath()
  context.moveTo(0, 0)
  context.arc(0, 0, radius, -0.075, 0.34)
  context.closePath()
  context.fillStyle = sweep
  context.fill()
  context.restore()
}

function drawEngagementBands(context: CanvasRenderingContext2D): void {
  const top = height * 0.29
  const bottom = height * 0.83
  const left = width * 0.16
  const right = width * 0.84

  context.save()
  context.strokeStyle = 'rgba(166,188,126,0.18)'
  context.lineWidth = 1
  context.strokeRect(left, top, right - left, bottom - top)
  context.strokeStyle = 'rgba(245,180,67,0.22)'
  context.setLineDash([14, 12])
  context.beginPath()
  context.moveTo(left + 18, bottom - 34)
  context.bezierCurveTo(width * 0.34, top + 22, width * 0.62, bottom - 18, right - 20, top + 40)
  context.stroke()
  context.setLineDash([])

  for (const contact of contacts) {
    const drift = Math.sin(lastMs * 0.001 + contact.phase * Math.PI * 2) * 7
    const x = width * contact.x + (pointer.x - 0.5) * 18
    const y = height * contact.y + drift + (pointer.y - 0.5) * 14
    const s = contact.size

    context.save()
    context.translate(x, y)
    context.rotate(Math.PI / 4)
    context.strokeStyle = contact.hostile ? 'rgba(245,180,67,0.58)' : 'rgba(166,188,126,0.44)'
    context.lineWidth = contact.hostile ? 1.6 : 1.1
    context.strokeRect(-s * 0.5, -s * 0.5, s, s)
    context.restore()

    context.beginPath()
    context.moveTo(x - s * 1.5, y)
    context.lineTo(x - s * 0.75, y)
    context.moveTo(x + s * 0.75, y)
    context.lineTo(x + s * 1.5, y)
    context.strokeStyle = contact.hostile ? 'rgba(245,180,67,0.35)' : 'rgba(166,188,126,0.26)'
    context.stroke()
  }
  context.restore()
}

function drawTargetReticle(context: CanvasRenderingContext2D): void {
  const cx = width * 0.5
  const cy = height * 0.53
  const r = Math.min(width, height) * 0.24

  context.save()
  context.strokeStyle = 'rgba(166,188,126,0.18)'
  context.lineWidth = 1
  context.setLineDash([12, 18])
  context.beginPath()
  context.arc(cx, cy, r, 0, Math.PI * 2)
  context.stroke()
  context.setLineDash([])
  context.strokeStyle = 'rgba(245,180,67,0.2)'
  const arm = r * 0.18
  const gap = r * 0.06
  for (const sx of [-1, 1]) {
    for (const sy of [-1, 1]) {
      const x = cx + sx * r
      const y = cy + sy * r * 0.62
      context.beginPath()
      context.moveTo(x - sx * arm, y)
      context.lineTo(x - sx * gap, y)
      context.moveTo(x, y - sy * arm)
      context.lineTo(x, y - sy * gap)
      context.stroke()
    }
  }
  context.restore()
}

function drawDecisionMesh(context: CanvasRenderingContext2D): void {
  context.save()
  context.lineCap = 'round'
  for (let lane = -14; lane <= 14; lane += 1) {
    const alpha = 0.025 + (14 - Math.abs(lane)) * 0.005
    context.strokeStyle =
      lane === activeStation.value * 5 - 5
        ? 'rgba(245,180,67,0.42)'
        : lane % 4 === 0
          ? `rgba(166,188,126,${alpha + 0.018})`
          : `rgba(79,184,214,${alpha})`
    context.lineWidth = lane % 5 === 0 ? 1.7 : 0.85
    context.beginPath()
    for (let step = 0; step <= 90; step += 1) {
      const u = step / 90
      const p = routePoint(u, lane)
      if (step === 0) context.moveTo(p.x, p.y)
      else context.lineTo(p.x, p.y)
    }
    context.stroke()
  }
  context.restore()
}

function drawPackets(context: CanvasRenderingContext2D, dt: number): void {
  context.save()
  for (const packet of packets) {
    packet.t = (packet.t + packet.speed * dt) % 1
    const p = routePoint(packet.t, packet.lane)
    const next = routePoint((packet.t + 0.01) % 1, packet.lane)
    const angle = Math.atan2(next.y - p.y, next.x - p.x)
    const focus =
      Math.abs(packet.t - (activeStation.value + 1) / 4) < 0.16 ? 1 : 0
    context.save()
    context.translate(p.x, p.y)
    context.rotate(angle)
    context.fillStyle = focus
      ? 'rgba(245,180,67,0.9)'
      : packet.lane % 2 === 0
        ? 'rgba(166,188,126,0.66)'
        : 'rgba(119,224,249,0.58)'
    context.shadowBlur = focus ? 16 : 10
    context.shadowColor = focus ? 'rgba(245,180,67,0.56)' : 'rgba(166,188,126,0.38)'
    context.fillRect(-packet.size * 3.4, -packet.size / 2, packet.size * 6.8, packet.size)
    context.restore()
  }
  context.restore()
}

function drawSeal(context: CanvasRenderingContext2D): void {
  const cx = width * 0.5
  const cy = height * 0.54
  const baseRadius = Math.min(width, height) * 0.26
  const activeBoost = activeStation.value * 0.07

  context.save()
  context.translate(cx, cy)
  context.rotate(lastMs * 0.00008)
  for (let i = 0; i < 34; i += 1) {
    const radius = baseRadius * (0.35 + i * 0.018)
    const start = i * 0.42 + activeBoost
    const arc = Math.PI * (0.28 + (i % 5) * 0.025)
    context.beginPath()
    context.arc(0, 0, radius, start, start + arc)
    context.strokeStyle =
      i % 7 === activeStation.value
        ? 'rgba(245,180,67,0.28)'
        : 'rgba(79,184,214,0.105)'
    context.lineWidth = i % 6 === 0 ? 1.4 : 0.8
    context.stroke()
  }
  if (sealPulse > 0.005) {
    context.beginPath()
    context.arc(0, 0, baseRadius * (0.24 + (1 - sealPulse) * 1.7), 0, Math.PI * 2)
    context.strokeStyle = `rgba(245,180,67,${sealPulse * 0.42})`
    context.lineWidth = 2
    context.stroke()
    sealPulse *= 0.92
  }
  context.restore()
}

function drawHashBlocks(context: CanvasRenderingContext2D): void {
  const left = width * 0.78
  const top = height * 0.25
  context.save()
  for (let row = 0; row < 10; row += 1) {
    for (let col = 0; col < 7; col += 1) {
      const phase = (row * 7 + col + activeStation.value * 5) % 11
      const hot = phase < 3
      context.fillStyle = hot ? 'rgba(245,180,67,0.18)' : 'rgba(79,184,214,0.07)'
      context.fillRect(left + col * 10, top + row * 7, hot ? 7 : 4, 1.2)
    }
  }
  context.restore()
}

function drawStationLinks(context: CanvasRenderingContext2D): void {
  const points = stations.value.map((station) => ({
    x: width * (station.x / 100),
    y: height * (station.y / 100),
  }))
  context.save()
  context.strokeStyle = 'rgba(245,180,67,0.18)'
  context.lineWidth = 1
  context.setLineDash([9, 10])
  context.beginPath()
  context.moveTo(points[0].x, points[0].y)
  context.lineTo(points[1].x, points[1].y)
  context.lineTo(points[2].x, points[2].y)
  context.stroke()
  context.setLineDash([])
  for (let i = 0; i < points.length; i += 1) {
    const p = points[i]
    const hot = i === activeStation.value
    context.strokeStyle = hot ? 'rgba(245,180,67,0.55)' : 'rgba(166,188,126,0.28)'
    context.lineWidth = hot ? 1.6 : 1
    context.strokeRect(p.x - 26, p.y - 26, 52, 52)
    context.beginPath()
    context.moveTo(p.x - 39, p.y)
    context.lineTo(p.x - 28, p.y)
    context.moveTo(p.x + 28, p.y)
    context.lineTo(p.x + 39, p.y)
    context.moveTo(p.x, p.y - 39)
    context.lineTo(p.x, p.y - 28)
    context.moveTo(p.x, p.y + 28)
    context.lineTo(p.x, p.y + 39)
    context.stroke()
  }
  context.restore()
}

function drawFrame(nowMs: number): void {
  frameId = window.requestAnimationFrame(drawFrame)
  if (!props.active || ctx === null) return
  const dt = lastMs === 0 ? 0.016 : Math.min(0.05, (nowMs - lastMs) / 1000)
  lastMs = nowMs
  pointer.x += (pointer.targetX - pointer.x) * 0.08
  pointer.y += (pointer.targetY - pointer.y) * 0.08

  ctx.clearRect(0, 0, width, height)
  drawBackground(ctx)
  drawTacticalSweep(ctx)
  drawEngagementBands(ctx)
  drawTargetReticle(ctx)
  drawSeal(ctx)
  drawDecisionMesh(ctx)
  drawStationLinks(ctx)
  drawPackets(ctx, dt)
  drawHashBlocks(ctx)
}

function start(): void {
  if (frameId !== 0) return
  lastMs = 0
  frameId = window.requestAnimationFrame(drawFrame)
}

function stop(): void {
  if (frameId === 0) return
  window.cancelAnimationFrame(frameId)
  frameId = 0
}

onMounted(() => {
  resizeCanvas()
  resizeObserver = new ResizeObserver(resizeCanvas)
  if (rootEl.value !== null) resizeObserver.observe(rootEl.value)
  window.addEventListener('pointermove', onPointerMove, { passive: true })
  if (props.active) start()
})

watch(
  () => props.active,
  (active) => {
    if (active) {
      resizeCanvas()
      start()
    } else {
      stop()
    }
  },
)

onBeforeUnmount(() => {
  stop()
  resizeObserver?.disconnect()
  window.removeEventListener('pointermove', onPointerMove)
})
</script>

<template>
  <div ref="rootEl" class="decision-field" aria-hidden="true">
    <canvas ref="canvasEl" class="decision-field__canvas" />
    <div class="decision-field__stations">
      <button
        v-for="station in stations"
        :key="station.index"
        type="button"
        class="decision-field__station"
        :class="stationClass(station.index)"
        :style="{ '--station-x': `${station.x}%`, '--station-y': `${station.y}%` }"
        tabindex="-1"
        @click="activateStation(station.index)"
        @pointerenter="activeStation = station.index"
      >
        <span class="decision-field__station-core" />
        <span class="decision-field__station-index">
          {{ String(station.index + 1).padStart(2, '0') }}
        </span>
        <span class="decision-field__station-label">{{ station.label }}</span>
      </button>
    </div>
    <div class="decision-field__proof">
      <span />
      {{ t('home.discipline.visual.hash') }}
    </div>
  </div>
</template>

<style scoped>
.decision-field {
  position: absolute;
  inset: 0;
  overflow: hidden;
  pointer-events: none;
  background:
    radial-gradient(ellipse at 50% 56%, rgba(121, 151, 96, 0.09), transparent 46%),
    radial-gradient(ellipse at 72% 42%, rgba(245, 180, 67, 0.055), transparent 40%),
    linear-gradient(180deg, rgba(2, 4, 5, 0.18), rgba(2, 4, 5, 0.9));
}

.decision-field__canvas {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
}

.decision-field__stations {
  position: absolute;
  inset: 0;
}

.decision-field__station {
  position: absolute;
  left: var(--station-x);
  top: var(--station-y);
  display: grid;
  width: 9rem;
  transform: translate(-50%, -50%);
  place-items: center;
  border: 0;
  background: transparent;
  color: rgba(201, 207, 190, 0.58);
  cursor: pointer;
  pointer-events: auto;
}

.decision-field__station-core {
  position: relative;
  width: 3.25rem;
  height: 3.25rem;
  border: 1px solid rgba(166, 188, 126, 0.36);
  border-radius: 0.45rem;
  background:
    linear-gradient(135deg, rgba(166, 188, 126, 0.16), rgba(79, 184, 214, 0.04)),
    radial-gradient(circle, rgba(245, 180, 67, 0.12), transparent 54%);
  box-shadow:
    inset 0 0 0 1px rgba(255, 255, 255, 0.04),
    0 0 24px rgba(121, 151, 96, 0.18);
  transition:
    border-color var(--motion-base) var(--ease-aerospace),
    box-shadow var(--motion-base) var(--ease-aerospace),
    transform var(--motion-base) var(--ease-aerospace);
}

.decision-field__station-core::before,
.decision-field__station-core::after {
  position: absolute;
  inset: -0.5rem;
  content: "";
  border: 1px solid rgba(166, 188, 126, 0.12);
  border-radius: inherit;
}

.decision-field__station-core::after {
  inset: 50% -0.65rem auto;
  height: 1px;
  border: 0;
  background: rgba(245, 180, 67, 0.24);
}

.decision-field__station-index,
.decision-field__station-label,
.decision-field__proof {
  font-family: "JetBrains Mono", ui-monospace, monospace;
  font-weight: 520;
  letter-spacing: 0.26em;
  text-transform: uppercase;
}

.decision-field__station-index {
  margin-top: 0.75rem;
  font-size: 0.58rem;
  color: rgba(245, 180, 67, 0.72);
}

.decision-field__station-label {
  margin-top: 0.28rem;
  font-size: 0.62rem;
}

.decision-field__station:hover .decision-field__station-core,
.decision-field__station.is-active .decision-field__station-core {
  transform: scale(1.08);
  border-color: rgba(245, 180, 67, 0.72);
  box-shadow:
    inset 0 0 0 1px rgba(255, 255, 255, 0.06),
    0 0 28px rgba(245, 180, 67, 0.24),
    0 0 64px rgba(166, 188, 126, 0.18);
}

.decision-field__station.is-active {
  color: rgba(247, 248, 248, 0.82);
}

.decision-field__proof {
  position: absolute;
  top: 23%;
  right: 7%;
  display: inline-flex;
  align-items: center;
  gap: 0.7rem;
  color: rgba(245, 180, 67, 0.64);
  font-size: 0.58rem;
}

.decision-field__proof span {
  width: 0.58rem;
  height: 0.58rem;
  border: 1px solid rgba(245, 180, 67, 0.82);
  border-radius: 999px;
  background: rgba(245, 180, 67, 0.18);
  box-shadow: 0 0 20px rgba(245, 180, 67, 0.34);
}

@media (max-width: 900px) {
  .decision-field__station {
    width: 6.6rem;
  }

  .decision-field__station-core {
    width: 2.35rem;
    height: 2.35rem;
  }

  .decision-field__station-label {
    max-width: 6rem;
    overflow: hidden;
    font-size: 0.52rem;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
}

@media (prefers-reduced-motion: reduce) {
  .decision-field__station-core {
    transition: none;
  }
}
</style>
