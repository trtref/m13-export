<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'

const props = withDefaults(
  defineProps<{
    active?: boolean
  }>(),
  { active: true },
)

const rootEl = ref<HTMLDivElement | null>(null)
const canvasEl = ref<HTMLCanvasElement | null>(null)

let ctx: CanvasRenderingContext2D | null = null
let resizeObserver: ResizeObserver | null = null
let visibilityObserver: IntersectionObserver | null = null
let raf = 0
let visible = true
let width = 0
let height = 0
let lastMs = 0
const pointer = { x: 0, y: 0, tx: 0, ty: 0 }

function syncSize(): void {
  const canvas = canvasEl.value
  const root = rootEl.value
  if (canvas === null || root === null) return
  const rect = root.getBoundingClientRect()
  const dpr = Math.min(2, window.devicePixelRatio || 1)
  width = Math.max(1, rect.width)
  height = Math.max(1, rect.height)
  canvas.width = Math.floor(width * dpr)
  canvas.height = Math.floor(height * dpr)
  canvas.style.width = `${width}px`
  canvas.style.height = `${height}px`
  ctx = canvas.getContext('2d')
  ctx?.setTransform(dpr, 0, 0, dpr, 0, 0)
}

function onPointerMove(event: PointerEvent): void {
  const root = rootEl.value
  if (root === null) return
  const rect = root.getBoundingClientRect()
  pointer.tx = ((event.clientX - rect.left) / rect.width - 0.5) * 2
  pointer.ty = ((event.clientY - rect.top) / rect.height - 0.5) * 2
}

function drawGrid(context: CanvasRenderingContext2D): void {
  context.save()
  context.strokeStyle = 'rgba(79,184,214,0.06)'
  context.lineWidth = 1
  const step = 54
  const ox = (pointer.x * 14) % step
  const oy = (pointer.y * 10) % step
  for (let x = width * 0.34 + ox; x < width; x += step) {
    context.beginPath()
    context.moveTo(x, height * 0.12)
    context.lineTo(x, height * 0.92)
    context.stroke()
  }
  for (let y = height * 0.16 + oy; y < height * 0.92; y += step) {
    context.beginPath()
    context.moveTo(width * 0.34, y)
    context.lineTo(width * 0.96, y)
    context.stroke()
  }
  context.restore()
}

function drawVehicleBlueprint(context: CanvasRenderingContext2D, time: number): void {
  const cx = width * 0.66 + pointer.x * 18
  const cy = height * 0.52 + pointer.y * 12
  const scale = Math.min(width, height) / 760
  const bodyLength = 440 * scale
  const bodyRadius = 34 * scale
  const nose = 84 * scale
  const tail = 52 * scale

  context.save()
  context.translate(cx, cy)
  context.rotate(-0.08)

  context.strokeStyle = 'rgba(79,184,214,0.42)'
  context.lineWidth = 1.15
  context.fillStyle = 'rgba(79,184,214,0.045)'
  context.beginPath()
  context.moveTo(-bodyLength / 2, -bodyRadius)
  context.lineTo(bodyLength / 2 - nose, -bodyRadius)
  context.lineTo(bodyLength / 2, 0)
  context.lineTo(bodyLength / 2 - nose, bodyRadius)
  context.lineTo(-bodyLength / 2, bodyRadius)
  context.closePath()
  context.fill()
  context.stroke()

  context.strokeStyle = 'rgba(245,180,67,0.52)'
  for (const x of [-bodyLength * 0.24, bodyLength * 0.08]) {
    context.beginPath()
    context.moveTo(x, -bodyRadius * 1.25)
    context.lineTo(x, bodyRadius * 1.25)
    context.stroke()
  }

  context.strokeStyle = 'rgba(166,188,126,0.42)'
  for (const sign of [-1, 1]) {
    context.beginPath()
    context.moveTo(-bodyLength * 0.36, sign * bodyRadius)
    context.lineTo(-bodyLength * 0.5, sign * (bodyRadius + 56 * scale))
    context.lineTo(-bodyLength * 0.16, sign * bodyRadius)
    context.stroke()
  }

  context.strokeStyle = 'rgba(79,184,214,0.28)'
  context.strokeRect(-bodyLength / 2 - tail, -bodyRadius * 1.7, bodyLength + nose + tail, bodyRadius * 3.4)
  context.strokeStyle = 'rgba(245,180,67,0.24)'
  context.beginPath()
  context.moveTo(-bodyLength / 2 - tail, 0)
  context.lineTo(bodyLength / 2 + nose * 0.35, 0)
  context.stroke()

  const scan = ((time * 0.035) % (bodyLength + nose + tail)) - (bodyLength / 2 + tail)
  context.strokeStyle = 'rgba(245,180,67,0.74)'
  context.beginPath()
  context.moveTo(scan, -bodyRadius * 2.05)
  context.lineTo(scan, bodyRadius * 2.05)
  context.stroke()

  context.restore()
}

function drawEntryLanes(context: CanvasRenderingContext2D, time: number): void {
  const startX = width * 0.43
  const endX = width * 0.88
  const lanes = [
    { y: height * 0.34, tint: 'rgba(79,184,214,0.5)' },
    { y: height * 0.62, tint: 'rgba(245,180,67,0.46)' },
  ]

  context.save()
  for (const lane of lanes) {
    context.strokeStyle = lane.tint
    context.lineWidth = 1.1
    context.beginPath()
    context.moveTo(startX, lane.y)
    context.bezierCurveTo(width * 0.55, lane.y - 48, width * 0.72, lane.y + 42, endX, lane.y)
    context.stroke()

    for (let i = 0; i < 6; i += 1) {
      const t = (time * 0.00016 + i / 6) % 1
      const x = startX + (endX - startX) * t
      const y = lane.y + Math.sin(t * Math.PI * 2) * 28
      context.fillStyle = i % 2 === 0 ? 'rgba(79,184,214,0.82)' : 'rgba(245,180,67,0.8)'
      context.fillRect(x - 10, y - 2, 20, 4)
    }
  }
  context.restore()
}

function drawFrame(nowMs: number): void {
  raf = window.requestAnimationFrame(drawFrame)
  if (!props.active || !visible || ctx === null) return
  const dt = lastMs === 0 ? 0.016 : Math.min(0.05, (nowMs - lastMs) / 1000)
  lastMs = nowMs
  pointer.x += (pointer.tx - pointer.x) * Math.min(1, dt * 4.5)
  pointer.y += (pointer.ty - pointer.y) * Math.min(1, dt * 4.5)

  ctx.clearRect(0, 0, width, height)
  drawGrid(ctx)
  drawEntryLanes(ctx, nowMs)
  drawVehicleBlueprint(ctx, nowMs)
}

function start(): void {
  if (raf !== 0) return
  lastMs = 0
  raf = window.requestAnimationFrame(drawFrame)
}

function stop(): void {
  if (raf === 0) return
  window.cancelAnimationFrame(raf)
  raf = 0
}

onMounted(() => {
  syncSize()
  resizeObserver = new ResizeObserver(syncSize)
  if (rootEl.value !== null) resizeObserver.observe(rootEl.value)
  visibilityObserver = new IntersectionObserver(([entry]) => {
    visible = entry?.isIntersecting ?? true
  })
  if (rootEl.value !== null) visibilityObserver.observe(rootEl.value)
  rootEl.value?.addEventListener('pointermove', onPointerMove, { passive: true })
  start()
})

onBeforeUnmount(() => {
  rootEl.value?.removeEventListener('pointermove', onPointerMove)
  resizeObserver?.disconnect()
  visibilityObserver?.disconnect()
  stop()
})
</script>

<template>
  <div ref="rootEl" class="begin-command-field">
    <canvas ref="canvasEl" class="begin-command-field__canvas" aria-hidden="true" />
    <div class="begin-command-field__bay" aria-hidden="true" />
    <div class="begin-command-field__veil" aria-hidden="true" />
  </div>
</template>

<style scoped>
.begin-command-field,
.begin-command-field__canvas,
.begin-command-field__bay,
.begin-command-field__veil {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
}

.begin-command-field {
  overflow: hidden;
  background:
    radial-gradient(ellipse 58% 56% at 68% 52%, rgba(79, 184, 214, 0.08), transparent 68%),
    radial-gradient(ellipse 34% 42% at 76% 56%, rgba(245, 180, 67, 0.04), transparent 70%),
    linear-gradient(180deg, #020405 0%, #050706 58%, #020303 100%);
}

.begin-command-field__canvas {
  z-index: 0;
}

.begin-command-field__bay {
  z-index: 1;
  pointer-events: none;
  background:
    linear-gradient(90deg, rgba(2, 4, 5, 0.96), rgba(2, 4, 5, 0.68) 27%, transparent 52%, rgba(2, 4, 5, 0.3) 78%, rgba(2, 4, 5, 0.86)),
    radial-gradient(ellipse at 67% 52%, transparent 25%, rgba(2, 4, 5, 0.78) 92%);
}

.begin-command-field__veil {
  z-index: 2;
  pointer-events: none;
  background:
    linear-gradient(180deg, rgba(2, 4, 5, 0.32), transparent 26%, transparent 72%, rgba(2, 4, 5, 0.66)),
    repeating-linear-gradient(
      0deg,
      rgba(255, 255, 255, 0.018) 0,
      rgba(255, 255, 255, 0.018) 1px,
      transparent 1px,
      transparent 14px
    );
  opacity: 0.75;
}
</style>
