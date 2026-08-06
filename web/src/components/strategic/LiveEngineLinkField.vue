<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import * as THREE from 'three'

const props = withDefaults(
  defineProps<{
    active?: boolean
    online: boolean | null
    status?: string | null
    version?: string | null
    presetCount: number
    stageCount: number
  }>(),
  {
    active: true,
    status: null,
    version: null,
  },
)

const canvasEl = ref<HTMLCanvasElement | null>(null)
const rootEl = ref<HTMLDivElement | null>(null)
const scanX = ref(64)
const scanY = ref(46)

let renderer: THREE.WebGLRenderer | null = null
let scene: THREE.Scene | null = null
let camera: THREE.PerspectiveCamera | null = null
let resizeObserver: ResizeObserver | null = null
let visibilityObserver: IntersectionObserver | null = null
let raf = 0
let visible = true
let lastMs = 0
let bodyFrameGroup: THREE.Group | null = null
let vehicleGroup: THREE.Group | null = null
let cageGroup: THREE.Group | null = null
let packetCurve: THREE.CatmullRomCurve3 | null = null
let trajectoryMaterial: THREE.LineBasicMaterial | null = null
let plumeMaterial: THREE.MeshBasicMaterial | null = null
const packets: THREE.Mesh[] = []
const pointer = { x: 0, y: 0, tx: 0, ty: 0 }

const statusLabel = computed(() => {
  if (props.online === true) return 'ONLINE'
  if (props.online === false) return 'OFFLINE'
  return 'PROBE'
})

const engineState = computed(() => (props.status ?? '-').toUpperCase())

const rootStyle = computed(() => ({
  '--scan-x': `${scanX.value}%`,
  '--scan-y': `${scanY.value}%`,
}))

function materialWithOpacity(color: number, opacity: number): THREE.MeshBasicMaterial {
  return new THREE.MeshBasicMaterial({
    color,
    depthTest: false,
    transparent: true,
    opacity,
  })
}

function lineMaterial(color: number, opacity: number): THREE.LineBasicMaterial {
  return new THREE.LineBasicMaterial({
    color,
    depthTest: false,
    transparent: true,
    opacity,
  })
}

function buildVehicle(): THREE.Group {
  const group = new THREE.Group()
  const bodyMat = new THREE.MeshStandardMaterial({
    color: 0xa3ada4,
    emissive: 0x07100d,
    emissiveIntensity: 0.28,
    metalness: 0.72,
    roughness: 0.34,
  })
  const darkMat = new THREE.MeshStandardMaterial({
    color: 0x17201d,
    emissive: 0x06100d,
    emissiveIntensity: 0.36,
    metalness: 0.66,
    roughness: 0.42,
  })
  const accentMat = new THREE.MeshStandardMaterial({
    color: 0xf5b443,
    emissive: 0x6a3c09,
    emissiveIntensity: 0.9,
    metalness: 0.58,
    roughness: 0.32,
  })

  const body = new THREE.Mesh(new THREE.CylinderGeometry(0.34, 0.3, 4.1, 32), bodyMat)
  body.rotation.z = Math.PI / 2
  group.add(body)

  const nose = new THREE.Mesh(new THREE.ConeGeometry(0.34, 0.86, 32), bodyMat)
  nose.rotation.z = -Math.PI / 2
  nose.position.x = 2.48
  group.add(nose)

  const tail = new THREE.Mesh(new THREE.CylinderGeometry(0.31, 0.42, 0.34, 32), darkMat)
  tail.rotation.z = Math.PI / 2
  tail.position.x = -2.18
  group.add(tail)

  const nozzle = new THREE.Mesh(new THREE.ConeGeometry(0.26, 0.62, 24), darkMat)
  nozzle.rotation.z = Math.PI / 2
  nozzle.position.x = -2.62
  group.add(nozzle)

  const plume = new THREE.Mesh(new THREE.ConeGeometry(0.42, 1.65, 28, 1, true), materialWithOpacity(0x4fb8d6, 0.2))
  plume.rotation.z = Math.PI / 2
  plume.position.x = -3.4
  plumeMaterial = plume.material as THREE.MeshBasicMaterial
  group.add(plume)

  for (const sign of [-1, 1]) {
    const finTop = new THREE.Mesh(new THREE.BoxGeometry(0.72, 0.06, 0.42), darkMat)
    finTop.position.set(-1.52, sign * 0.35, 0)
    finTop.rotation.z = sign * 0.18
    group.add(finTop)

    const finSide = new THREE.Mesh(new THREE.BoxGeometry(0.74, 0.42, 0.06), darkMat)
    finSide.position.set(-1.55, 0, sign * 0.36)
    finSide.rotation.y = -sign * 0.16
    group.add(finSide)
  }

  const bandA = new THREE.Mesh(new THREE.CylinderGeometry(0.352, 0.352, 0.055, 32), accentMat)
  bandA.rotation.z = Math.PI / 2
  bandA.position.x = -0.72
  group.add(bandA)

  const bandB = bandA.clone()
  bandB.position.x = 0.82
  group.add(bandB)

  const edge = new THREE.LineSegments(
    new THREE.EdgesGeometry(new THREE.BoxGeometry(4.65, 0.92, 0.92)),
    lineMaterial(0x4fb8d6, 0.16),
  )
  group.add(edge)

  return group
}

function addAxisLine(points: THREE.Vector3[], color: number, opacity: number): THREE.Line {
  return new THREE.Line(
    new THREE.BufferGeometry().setFromPoints(points),
    lineMaterial(color, opacity),
  )
}

function buildCage(): THREE.Group {
  const group = new THREE.Group()
  const rollMat = materialWithOpacity(0x4fb8d6, 0.28)
  const pitchMat = materialWithOpacity(0xf5b443, 0.2)
  const yawMat = materialWithOpacity(0xa6bc7e, 0.12)

  const roll = new THREE.Mesh(new THREE.TorusGeometry(1.82, 0.006, 8, 112), rollMat)
  roll.rotation.y = Math.PI / 2
  group.add(roll)

  const pitch = new THREE.Mesh(new THREE.TorusGeometry(1.68, 0.005, 8, 96), pitchMat)
  group.add(pitch)

  const yaw = new THREE.Mesh(new THREE.TorusGeometry(1.98, 0.005, 8, 96), yawMat)
  yaw.rotation.x = Math.PI / 2
  group.add(yaw)

  group.add(addAxisLine([new THREE.Vector3(-2.7, 0, 0), new THREE.Vector3(2.82, 0, 0)], 0x4fb8d6, 0.16))
  group.add(addAxisLine([new THREE.Vector3(0, -2.05, 0), new THREE.Vector3(0, 2.08, 0)], 0xf5b443, 0.1))

  return group
}

function buildTrajectory(): THREE.Line {
  const curve = new THREE.CatmullRomCurve3([
    new THREE.Vector3(0.9, -0.92, 1.42),
    new THREE.Vector3(2.4, 0.18, 0.82),
    new THREE.Vector3(4.0, 0.86, 0.06),
    new THREE.Vector3(5.9, 0.62, -0.72),
    new THREE.Vector3(7.25, 0.02, -1.26),
  ])
  trajectoryMaterial = lineMaterial(0xf5b443, 0.38)
  return new THREE.Line(
    new THREE.BufferGeometry().setFromPoints(curve.getPoints(128)),
    trajectoryMaterial,
  )
}

function setupPackets(): void {
  packetCurve = new THREE.CatmullRomCurve3([
    new THREE.Vector3(1.35, -1.18, 1.42),
    new THREE.Vector3(3.25, -0.78, 0.72),
    new THREE.Vector3(5.15, -0.88, -0.18),
    new THREE.Vector3(7.05, -0.58, -1.04),
  ])
  const packetMat = materialWithOpacity(0x4fb8d6, 0.42)
  const hotPacketMat = materialWithOpacity(0xf5b443, 0.46)
  for (let i = 0; i < 7; i += 1) {
    const packet = new THREE.Mesh(
      new THREE.BoxGeometry(i % 3 === 0 ? 0.16 : 0.12, 0.04, 0.04),
      i % 4 === 0 ? hotPacketMat : packetMat,
    )
    packets.push(packet)
    scene?.add(packet)
  }
}

function setupScene(): void {
  const canvas = canvasEl.value
  const root = rootEl.value
  if (canvas === null || root === null) return

  scene = new THREE.Scene()
  scene.fog = new THREE.FogExp2(0x020405, 0.045)
  camera = new THREE.PerspectiveCamera(42, 1, 0.1, 90)
  camera.position.set(1.45, 4.35, 10.6)
  camera.lookAt(2.45, 0, 0)

  renderer = new THREE.WebGLRenderer({
    canvas,
    antialias: true,
    alpha: true,
    powerPreference: 'high-performance',
  })
  renderer.setPixelRatio(Math.min(2, window.devicePixelRatio || 1))
  renderer.outputColorSpace = THREE.SRGBColorSpace

  scene.add(new THREE.AmbientLight(0x9fb47e, 0.38))
  const key = new THREE.DirectionalLight(0xf5b443, 1.12)
  key.position.set(-4, 7, 6)
  scene.add(key)
  const fill = new THREE.DirectionalLight(0x4fb8d6, 0.68)
  fill.position.set(7, 5, -4)
  scene.add(fill)

  const grid = new THREE.GridHelper(12, 12, 0x4fb8d6, 0x193233)
  grid.position.set(4.0, -1.32, 0)
  const gridMaterials = Array.isArray(grid.material) ? grid.material : [grid.material]
  gridMaterials.forEach((material) => {
    material.transparent = true
    material.opacity = 0.055
  })
  scene.add(grid)

  const solver = new THREE.Mesh(
    new THREE.BoxGeometry(1.6, 0.9, 0.9),
    new THREE.MeshBasicMaterial({
      color: 0x071010,
      wireframe: true,
      transparent: true,
      opacity: 0.14,
    }),
  )
  solver.position.set(1.05, -0.58, 1.42)
  scene.add(solver)

  bodyFrameGroup = new THREE.Group()
  bodyFrameGroup.position.set(3.9, 0.08, 0)
  bodyFrameGroup.rotation.set(-0.1, -0.42, 0.18)
  vehicleGroup = buildVehicle()
  cageGroup = buildCage()
  bodyFrameGroup.add(cageGroup)
  bodyFrameGroup.add(vehicleGroup)
  scene.add(bodyFrameGroup)
  scene.add(buildTrajectory())
  setupPackets()

  syncSize()
  root.addEventListener('pointermove', onPointerMove, { passive: true })
}

function syncSize(): void {
  const root = rootEl.value
  if (root === null || renderer === null || camera === null) return
  const rect = root.getBoundingClientRect()
  renderer.setSize(Math.max(1, rect.width), Math.max(1, rect.height), false)
  camera.aspect = rect.width / Math.max(1, rect.height)
  camera.updateProjectionMatrix()
}

function onPointerMove(event: PointerEvent): void {
  const root = rootEl.value
  if (root === null) return
  const rect = root.getBoundingClientRect()
  const px = (event.clientX - rect.left) / rect.width
  const py = (event.clientY - rect.top) / rect.height
  pointer.tx = (px - 0.5) * 2
  pointer.ty = (py - 0.5) * 2
  scanX.value = Math.min(100, Math.max(0, px * 100))
  scanY.value = Math.min(100, Math.max(0, py * 100))
}

function animate(nowMs: number): void {
  raf = window.requestAnimationFrame(animate)
  if (!props.active || !visible || renderer === null || scene === null || camera === null) return
  const dt = lastMs === 0 ? 0.016 : Math.min(0.05, (nowMs - lastMs) / 1000)
  lastMs = nowMs
  pointer.x += (pointer.tx - pointer.x) * Math.min(1, dt * 4.5)
  pointer.y += (pointer.ty - pointer.y) * Math.min(1, dt * 4.5)

  const onlineBoost = props.online === true ? 1 : 0.35
  if (bodyFrameGroup !== null) {
    bodyFrameGroup.rotation.x = -0.1 + Math.sin(nowMs * 0.0009) * 0.035 + pointer.y * 0.04
    bodyFrameGroup.rotation.y = -0.42 + Math.sin(nowMs * 0.0007) * 0.05 + pointer.x * 0.06
    bodyFrameGroup.rotation.z = 0.18 + Math.sin(nowMs * 0.0012) * 0.04
  }
  if (cageGroup !== null) {
    const pulse = 1 + Math.sin(nowMs * 0.002) * 0.018
    cageGroup.scale.setScalar(pulse)
  }
  if (plumeMaterial !== null) {
    plumeMaterial.opacity = 0.08 + onlineBoost * (0.08 + Math.sin(nowMs * 0.004) * 0.025)
  }
  if (trajectoryMaterial !== null) {
    trajectoryMaterial.opacity = 0.2 + onlineBoost * (0.15 + Math.sin(nowMs * 0.0017) * 0.04)
  }
  if (packetCurve !== null) {
    packets.forEach((packet, index) => {
      const t = (nowMs * 0.00012 * onlineBoost + index / packets.length) % 1
      packet.position.copy(packetCurve!.getPointAt(t))
      packet.rotation.y = nowMs * 0.0018 + index
      packet.rotation.z = nowMs * 0.0012 + index * 0.4
      const scale = 0.82 + Math.sin(nowMs * 0.004 + index) * 0.22
      packet.scale.setScalar(scale)
    })
  }

  camera.position.x += (1.45 + pointer.x * 0.36 - camera.position.x) * 0.045
  camera.position.y += (4.5 - pointer.y * 0.28 - camera.position.y) * 0.045
  camera.lookAt(2.35 + pointer.x * 0.18, 0.02, pointer.y * -0.1)
  renderer.render(scene, camera)
}

function start(): void {
  if (raf !== 0) return
  lastMs = 0
  raf = window.requestAnimationFrame(animate)
}

function stop(): void {
  if (raf === 0) return
  window.cancelAnimationFrame(raf)
  raf = 0
}

function disposeScene(): void {
  rootEl.value?.removeEventListener('pointermove', onPointerMove)
  stop()
  scene?.traverse((object) => {
    const mesh = object as THREE.Mesh
    mesh.geometry?.dispose()
    const material = mesh.material
    if (Array.isArray(material)) material.forEach((item) => item.dispose())
    else material?.dispose()
  })
  renderer?.dispose()
  renderer = null
  scene = null
  camera = null
  bodyFrameGroup = null
  vehicleGroup = null
  cageGroup = null
  packetCurve = null
  trajectoryMaterial = null
  plumeMaterial = null
  packets.length = 0
}

onMounted(() => {
  setupScene()
  resizeObserver = new ResizeObserver(syncSize)
  if (rootEl.value !== null) resizeObserver.observe(rootEl.value)
  visibilityObserver = new IntersectionObserver(([entry]) => {
    visible = entry?.isIntersecting ?? true
  })
  if (rootEl.value !== null) visibilityObserver.observe(rootEl.value)
  start()
})

onBeforeUnmount(() => {
  resizeObserver?.disconnect()
  visibilityObserver?.disconnect()
  disposeScene()
})
</script>

<template>
  <div ref="rootEl" class="live-engine-link-field" :style="rootStyle">
    <canvas ref="canvasEl" class="live-engine-link-field__canvas" aria-hidden="true" />
    <div class="live-engine-link-field__scan" aria-hidden="true" />
    <div class="live-engine-link-field__chamber" aria-hidden="true" />
    <div class="live-engine-link-field__veil" aria-hidden="true" />

    <section class="link-readout link-readout--solver" aria-label="C++ 6DOF engine state">
      <span>01 SOLVER</span>
      <strong>C++17 FLIGHT CORE</strong>
      <em :class="{ 'is-online': online === true }">{{ statusLabel }} · {{ engineState }}</em>
    </section>

    <section class="link-readout link-readout--dof" aria-label="Six degree of freedom state vector">
      <span>02 STATE VECTOR</span>
      <dl>
        <div><dt>X</dt><dd>range</dd></div>
        <div><dt>Y</dt><dd>cross</dd></div>
        <div><dt>Z</dt><dd>alt</dd></div>
        <div><dt>ROLL</dt><dd>x body</dd></div>
        <div><dt>PITCH</dt><dd>y body</dd></div>
        <div><dt>YAW</dt><dd>z body</dd></div>
      </dl>
    </section>

    <section class="link-readout link-readout--page" aria-label="Page binding status">
      <span>03 PAGE BINDING</span>
      <strong>LIVE TELEMETRY</strong>
      <dl>
        <div><dt>STAGES</dt><dd>{{ stageCount }}</dd></div>
        <div><dt>PRESETS</dt><dd>{{ String(presetCount).padStart(2, '0') }}</dd></div>
        <div><dt>BUILD</dt><dd>{{ version || '-' }}</dd></div>
      </dl>
    </section>

    <div class="link-axis-labels" aria-hidden="true">
      <span class="link-axis-labels__roll">ROLL · X BODY</span>
      <span class="link-axis-labels__pitch">PITCH · Y BODY</span>
      <span class="link-axis-labels__yaw">YAW · Z BODY</span>
      <span class="link-axis-labels__packet">WS PACKETS</span>
      <span class="link-axis-labels__solution">FLIGHT SOLUTION</span>
    </div>
  </div>
</template>

<style scoped>
.live-engine-link-field {
  position: absolute;
  inset: 0;
  overflow: hidden;
  pointer-events: auto;
  background:
    radial-gradient(ellipse 58% 56% at 64% 50%, rgba(79, 184, 214, 0.062), transparent 70%),
    radial-gradient(ellipse 34% 44% at 70% 55%, rgba(245, 180, 67, 0.032), transparent 74%),
    linear-gradient(180deg, #020405 0%, #050706 58%, #020303 100%);
}

.live-engine-link-field__canvas,
.live-engine-link-field__scan,
.live-engine-link-field__chamber,
.live-engine-link-field__veil {
  position: absolute;
  width: 100%;
  height: 100%;
}

.live-engine-link-field__canvas {
  inset: 0;
  z-index: 0;
}

.live-engine-link-field__scan {
  inset: 0;
  z-index: 1;
  pointer-events: none;
  background:
    linear-gradient(90deg, transparent 0, rgba(79, 184, 214, 0.025) 49.92%, rgba(79, 184, 214, 0.1) 50%, transparent 50.08%),
    linear-gradient(0deg, transparent 0, rgba(245, 180, 67, 0.018) 49.92%, rgba(245, 180, 67, 0.08) 50%, transparent 50.08%);
  clip-path: circle(10rem at var(--scan-x) var(--scan-y));
  opacity: 0.26;
}

.live-engine-link-field__chamber {
  z-index: 2;
  top: clamp(5.5rem, 15vh, 9rem);
  right: clamp(2rem, 5vw, 6.5rem);
  bottom: clamp(4.8rem, 13vh, 7.8rem);
  left: clamp(38rem, 43vw, 49rem);
  width: auto;
  height: auto;
  border-top: 1px solid rgba(79, 184, 214, 0.1);
  border-bottom: 1px solid rgba(79, 184, 214, 0.08);
  background:
    linear-gradient(90deg, rgba(79, 184, 214, 0.024), transparent 18%, transparent 84%, rgba(245, 180, 67, 0.018)),
    repeating-linear-gradient(90deg, rgba(79, 184, 214, 0.018) 0, rgba(79, 184, 214, 0.018) 1px, transparent 1px, transparent 12rem);
  box-shadow:
    inset 0 0 0 1px rgba(255, 255, 255, 0.012),
    0 0 70px rgba(79, 184, 214, 0.026);
  pointer-events: none;
}

.live-engine-link-field__chamber::before,
.live-engine-link-field__chamber::after {
  position: absolute;
  width: 3.2rem;
  height: 3.2rem;
  content: "";
}

.live-engine-link-field__chamber::before {
  top: 0;
  left: 0;
  border-top: 1px solid rgba(245, 180, 67, 0.22);
  border-left: 1px solid rgba(245, 180, 67, 0.22);
}

.live-engine-link-field__chamber::after {
  right: 0;
  bottom: 0;
  border-right: 1px solid rgba(79, 184, 214, 0.2);
  border-bottom: 1px solid rgba(79, 184, 214, 0.2);
}

.live-engine-link-field__veil {
  inset: 0;
  z-index: 2;
  pointer-events: none;
  background:
    linear-gradient(
      90deg,
      rgba(2, 4, 5, 0.98),
      rgba(2, 4, 5, 0.84) 27%,
      rgba(2, 4, 5, 0.2) 45%,
      transparent 61%,
      rgba(2, 4, 5, 0.24) 82%,
      rgba(2, 4, 5, 0.82)
    ),
    radial-gradient(ellipse at 66% 50%, transparent 30%, rgba(2, 4, 5, 0.66) 94%);
}

.link-readout {
  position: absolute;
  z-index: 3;
  color: rgba(237, 241, 235, 0.9);
  font-family: "JetBrains Mono", ui-monospace, monospace;
  pointer-events: none;
}

.link-readout span,
.link-axis-labels span {
  color: rgba(79, 184, 214, 0.78);
  font-size: 0.56rem;
  font-weight: 760;
  letter-spacing: 0.24em;
  text-transform: uppercase;
}

.link-readout strong {
  display: block;
  margin-top: 0.34rem;
  color: rgba(247, 248, 248, 0.96);
  font-size: clamp(1.05rem, 1.45vw, 1.45rem);
  letter-spacing: 0.04em;
}

.link-readout em {
  display: inline-flex;
  align-items: center;
  gap: 0.46rem;
  margin-top: 0.54rem;
  color: rgba(185, 74, 74, 0.82);
  font-size: 0.66rem;
  font-style: normal;
  font-weight: 760;
  letter-spacing: 0.16em;
}

.link-readout em::before {
  display: block;
  width: 0.46rem;
  height: 0.46rem;
  background: currentColor;
  box-shadow: 0 0 14px currentColor;
  content: "";
}

.link-readout em.is-online {
  color: rgba(45, 212, 114, 0.88);
}

.link-readout--solver {
  top: clamp(7rem, 19vh, 11rem);
  left: clamp(39rem, 45vw, 52rem);
  width: 18rem;
  border-left: 1px solid rgba(245, 180, 67, 0.34);
  padding-left: 0.9rem;
}

.link-readout--dof {
  right: clamp(2rem, 6vw, 7.5rem);
  bottom: clamp(6rem, 15vh, 9rem);
  width: clamp(22rem, 28vw, 31rem);
  border-top: 1px solid rgba(79, 184, 214, 0.2);
  padding-top: 0.75rem;
}

.link-readout--page {
  top: clamp(7rem, 19vh, 11rem);
  right: clamp(2rem, 6vw, 7rem);
  width: clamp(18rem, 24vw, 26rem);
  border-top: 1px solid rgba(79, 184, 214, 0.28);
  padding-top: 0.8rem;
}

.link-readout dl {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 0.45rem;
  margin: 0.75rem 0 0;
}

.link-readout--dof dl {
  grid-template-columns: repeat(6, minmax(0, 1fr));
}

.link-readout dt,
.link-readout dd {
  margin: 0;
}

.link-readout dt {
  color: rgba(245, 180, 67, 0.88);
  font-size: 0.82rem;
  font-weight: 800;
}

.link-readout dd {
  margin-top: 0.14rem;
  color: rgba(201, 207, 190, 0.58);
  font-size: 0.54rem;
  letter-spacing: 0.1em;
  text-transform: uppercase;
}

.link-axis-labels {
  position: absolute;
  z-index: 3;
  inset: 0;
  pointer-events: none;
}

.link-axis-labels span {
  position: absolute;
}

.link-axis-labels__roll {
  left: 55%;
  top: 31%;
  color: rgba(79, 184, 214, 0.88) !important;
  display: none;
}

.link-axis-labels__pitch {
  right: 26%;
  top: 56%;
  color: rgba(245, 180, 67, 0.9) !important;
  display: none;
}

.link-axis-labels__yaw {
  left: 61%;
  top: 70%;
  color: rgba(166, 188, 126, 0.82) !important;
  display: none;
}

.link-axis-labels__packet {
  left: 56%;
  top: 76%;
  opacity: 0.48;
}

.link-axis-labels__solution {
  right: 12%;
  top: 39%;
  color: rgba(245, 180, 67, 0.8) !important;
  opacity: 0.54;
}

@media (max-width: 1023px) {
  .link-readout--solver {
    left: 38%;
    top: 46%;
  }

  .link-readout--page,
  .link-readout--dof {
    display: none;
  }
}

@media (max-width: 720px) {
  .live-engine-link-field__canvas {
    opacity: 0.46;
  }

  .live-engine-link-field__scan {
    display: none;
  }

  .live-engine-link-field__chamber {
    opacity: 0.35;
  }

  .link-readout,
  .link-axis-labels {
    display: none;
  }
}
</style>
