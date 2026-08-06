<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as THREE from 'three'
import {
  buildContourSet,
  buildHeightField,
  buildTerrainMeshData,
  sampleHeight,
} from '@/lib/strategic/topo_terrain'

interface StageCommandMarker {
  id: string
  number: number
  title: string
  state: 'idle' | 'started' | 'signed' | 'locked'
  gate: boolean
}

interface LayoutSpec {
  xz: readonly [number, number]
  card: readonly [number, number]
}

interface StageDossier {
  channel: string
  packet: string
  command: string
  signals: readonly [string, string][]
}

interface SceneAnchor {
  id: string
  gate: boolean
  point: THREE.Vector3
  objects: THREE.Object3D[]
  material: THREE.MeshBasicMaterial
}

const props = withDefaults(
  defineProps<{
    active?: boolean
    stages: readonly StageCommandMarker[]
  }>(),
  { active: true },
)

const emit = defineEmits<{
  select: [id: string]
}>()

const canvasEl = ref<HTMLCanvasElement | null>(null)
const rootEl = ref<HTMLDivElement | null>(null)
const activeMarkerId = ref<string | null>(null)
const scanX = ref(50)
const scanY = ref(50)

const layout: readonly LayoutSpec[] = [
  { xz: [-10.8, 5.2], card: [14, 75] },
  { xz: [-7.8, 2.0], card: [27, 67] },
  { xz: [-4.4, -0.6], card: [40, 58] },
  { xz: [-1.4, 1.4], card: [52, 70] },
  { xz: [1.8, -1.3], card: [60, 46] },
  { xz: [4.7, 0.8], card: [69, 63] },
  { xz: [7.0, -2.0], card: [78, 45] },
  { xz: [10.1, 0.4], card: [89, 61] },
  { xz: [3.4, 5.2], card: [76, 80] },
]

const STAGE_DOSSIERS: Record<string, StageDossier> = {
  vehicle: {
    channel: 'AIRFRAME DOSSIER',
    packet: 'mass · aero · CG/CP chain',
    command: 'inspect vehicle source',
    signals: [
      ['SOURCE', 'CATALOG'],
      ['MODEL', '6DOF ID'],
      ['CHECK', 'SM/TW'],
    ],
  },
  mission: {
    channel: 'TARGET PACKAGE',
    packet: 'site · range · aimpoint',
    command: 'open mission geometry',
    signals: [
      ['FRAME', 'ECEF/NED'],
      ['AIM', 'SIGNED'],
      ['RANGE', 'LIVE'],
    ],
  },
  gnc: {
    channel: 'GUIDANCE STACK',
    packet: 'nav · guidance · control law',
    command: 'enter GNC lab',
    signals: [
      ['NAV', 'EKF'],
      ['LAW', 'LIVE'],
      ['WIRE', 'HOT'],
    ],
  },
  simulate: {
    channel: 'FLIGHT RUNNER',
    packet: 'trajectory · loads · miss',
    command: 'run simulation',
    signals: [
      ['PATH', '6DOF'],
      ['EVENTS', 'SYNC'],
      ['MISS', 'TRACE'],
    ],
  },
  verify: {
    channel: 'ACCEPTANCE GATE',
    packet: 'rule matrix · margins',
    command: 'review metrics',
    signals: [
      ['RULE', '#17'],
      ['GRADE', 'BLOCK'],
      ['EVID', 'HASH'],
    ],
  },
  hardware: {
    channel: 'HARDWARE BIND',
    packet: 'board · sensors · actuator',
    command: 'inspect hardware',
    signals: [
      ['BOARD', 'PIN'],
      ['BUS', 'I/O'],
      ['HAL', 'BOUND'],
    ],
  },
  validate: {
    channel: 'AUTHORITY CHECK',
    packet: 'signatures · locks · pins',
    command: 'validate chain',
    signals: [
      ['PIN', 'MATCH'],
      ['LOCK', 'READY'],
      ['AUDIT', 'ON'],
    ],
  },
  burn: {
    channel: 'DELIVERY PIPELINE',
    packet: 'artifact · payload · flash',
    command: 'prepare burn',
    signals: [
      ['BIN', 'SEALED'],
      ['LINK', 'FULL'],
      ['PORT', 'ARM'],
    ],
  },
  calibration: {
    channel: 'SENSOR ALIGN',
    packet: 'bias · scale · timing',
    command: 'calibrate bench',
    signals: [
      ['IMU', 'CAL'],
      ['CLOCK', 'LOCK'],
      ['BIAS', 'SET'],
    ],
  },
}

const stageMarkers = computed(() =>
  props.stages.map((stage, index) => ({
    ...stage,
    xz: layout[index]?.xz ?? ([0, 0] as const),
    card: layout[index]?.card ?? ([50, 50] as const),
  })),
)

const activeMarker = computed(
  () =>
    stageMarkers.value.find((marker) => marker.id === activeMarkerId.value) ??
    stageMarkers.value[0] ??
    null,
)

const activeIndex = computed(() => {
  const marker = activeMarker.value
  if (marker === null) return -1
  return stageMarkers.value.findIndex((candidate) => candidate.id === marker.id)
})

const activeDossier = computed(() => dossierFor(activeMarker.value?.id ?? ''))

const interactionStyle = computed(() => ({
  '--scan-x': `${scanX.value}%`,
  '--scan-y': `${scanY.value}%`,
  '--focus-x': `${activeMarker.value?.card[0] ?? 50}%`,
  '--focus-y': `${activeMarker.value?.card[1] ?? 50}%`,
}))

const routePolyline = computed(() => stageMarkers.value.map((marker) => marker.card.join(',')).join(' '))

const activeRoutePolyline = computed(() => {
  const end = Math.max(1, activeIndex.value + 1)
  return stageMarkers.value
    .slice(0, end)
    .map((marker) => marker.card.join(','))
    .join(' ')
})

let renderer: THREE.WebGLRenderer | null = null
let scene: THREE.Scene | null = null
let camera: THREE.PerspectiveCamera | null = null
let resizeObserver: ResizeObserver | null = null
let visibilityObserver: IntersectionObserver | null = null
let raf = 0
let visible = true
let lastMs = 0
let routeMaterial: THREE.LineBasicMaterial | null = null
let focusLine: THREE.Line | null = null
let focusLineMaterial: THREE.LineBasicMaterial | null = null
let focusRing: THREE.Mesh | null = null
let focusRingMaterial: THREE.MeshBasicMaterial | null = null
const anchorRecords: SceneAnchor[] = []
const pointer = { x: 0, y: 0, tx: 0, ty: 0 }

function visualKind(id: string): string {
  return id
}

function stateLabel(state: StageCommandMarker['state']): string {
  if (state === 'locked') return 'LOCK'
  if (state === 'signed') return 'SIGN'
  if (state === 'started') return 'LIVE'
  return 'IDLE'
}

function dossierFor(id: string): StageDossier {
  return (
    STAGE_DOSSIERS[id] ?? {
      channel: 'MISSION NODE',
      packet: 'operator · data · release',
      command: 'open station',
      signals: [
        ['STATE', 'READY'],
        ['WIRE', 'SYNC'],
        ['TRACE', 'ON'],
      ],
    }
  )
}

function setActiveMarker(id: string): void {
  activeMarkerId.value = id
}

function setupScene(): void {
  const canvas = canvasEl.value
  const root = rootEl.value
  if (canvas === null || root === null) return

  scene = new THREE.Scene()
  scene.fog = new THREE.FogExp2(0x020405, 0.04)
  camera = new THREE.PerspectiveCamera(42, 1, 0.1, 120)
  camera.position.set(0, 13.2, 18.8)
  camera.lookAt(0, 0, 0)

  renderer = new THREE.WebGLRenderer({
    canvas,
    antialias: true,
    alpha: true,
    powerPreference: 'high-performance',
  })
  renderer.setPixelRatio(Math.min(2, window.devicePixelRatio || 1))
  renderer.outputColorSpace = THREE.SRGBColorSpace

  scene.add(new THREE.AmbientLight(0x9fb47e, 0.36))
  const key = new THREE.DirectionalLight(0xf5b443, 1.18)
  key.position.set(-6, 10, 8)
  scene.add(key)
  const fill = new THREE.DirectionalLight(0x4fb8d6, 0.62)
  fill.position.set(8, 7, -7)
  scene.add(fill)

  const table = new THREE.Mesh(
    new THREE.PlaneGeometry(35, 23, 1, 1),
    new THREE.MeshStandardMaterial({
      color: 0x050807,
      roughness: 0.78,
      metalness: 0.22,
      transparent: true,
      opacity: 0.76,
    }),
  )
  table.rotation.x = -Math.PI / 2
  table.position.y = -0.46
  scene.add(table)

  const field = buildHeightField({
    size: 28,
    resolution: 86,
    amplitude: 1.8,
    octaves: 5,
    baseFrequency: 1.2,
    seed: 9041,
  })
  const meshData = buildTerrainMeshData(field)
  const terrainGeom = new THREE.BufferGeometry()
  terrainGeom.setAttribute('position', new THREE.BufferAttribute(meshData.positions, 3))
  terrainGeom.setAttribute('normal', new THREE.BufferAttribute(meshData.normals, 3))
  terrainGeom.setAttribute('uv', new THREE.BufferAttribute(meshData.uvs, 2))
  terrainGeom.setIndex(new THREE.BufferAttribute(meshData.indices, 1))
  const terrain = new THREE.Mesh(
    terrainGeom,
    new THREE.MeshStandardMaterial({
      color: 0x151d17,
      roughness: 0.92,
      metalness: 0.08,
      emissive: 0x06100d,
      emissiveIntensity: 0.28,
      transparent: true,
      opacity: 0.92,
    }),
  )
  terrain.scale.set(1.08, 0.72, 0.74)
  terrain.position.z = 1.4
  scene.add(terrain)

  const contourGeom = new THREE.BufferGeometry()
  contourGeom.setAttribute('position', new THREE.BufferAttribute(buildContourSet(field, 18), 3))
  const contours = new THREE.LineSegments(
    contourGeom,
    new THREE.LineBasicMaterial({
      color: 0x4fb8d6,
      transparent: true,
      opacity: 0.24,
    }),
  )
  contours.scale.copy(terrain.scale)
  contours.position.copy(terrain.position)
  scene.add(contours)

  const points: THREE.Vector3[] = []
  anchorRecords.length = 0

  for (const marker of stageMarkers.value) {
    const [x, zRaw] = marker.xz
    const z = zRaw + 1.4
    const y =
      sampleHeight(field, x / terrain.scale.x, (z - terrain.position.z) / terrain.scale.z) *
      terrain.scale.y
    const point = new THREE.Vector3(x, y + 0.04, z)
    points.push(point.clone().add(new THREE.Vector3(0, 0.14, 0)))
    const material = new THREE.MeshBasicMaterial({
      color: marker.gate ? 0xf5b443 : 0x4fb8d6,
      depthTest: false,
      transparent: true,
      opacity: marker.gate ? 0.58 : 0.46,
    })

    const ring = new THREE.Mesh(
      new THREE.TorusGeometry(marker.gate ? 0.64 : 0.48, 0.012, 8, 54),
      material,
    )
    ring.position.copy(point)
    ring.rotation.x = Math.PI / 2
    scene.add(ring)

    const tick = new THREE.Mesh(
      new THREE.BoxGeometry(marker.gate ? 1.22 : 0.82, 0.018, 0.018),
      material,
    )
    tick.position.copy(point).add(new THREE.Vector3(0, 0.05, 0))
    tick.rotation.y = marker.gate ? -0.55 : 0.4
    scene.add(tick)
    anchorRecords.push({
      id: marker.id,
      gate: marker.gate,
      point,
      objects: [ring, tick],
      material,
    })
  }

  const routeGeom = new THREE.BufferGeometry().setFromPoints(
    new THREE.CatmullRomCurve3(points).getPoints(140),
  )
  routeMaterial = new THREE.LineBasicMaterial({
    color: 0xf5b443,
    transparent: true,
    opacity: 0.52,
  })
  scene.add(new THREE.Line(routeGeom, routeMaterial))

  focusLineMaterial = new THREE.LineBasicMaterial({
    color: 0xf5b443,
    depthTest: false,
    transparent: true,
    opacity: 0.9,
  })
  focusLine = new THREE.Line(new THREE.BufferGeometry(), focusLineMaterial)
  scene.add(focusLine)

  focusRingMaterial = new THREE.MeshBasicMaterial({
    color: 0xf5b443,
    depthTest: false,
    transparent: true,
    opacity: 0.88,
  })
  focusRing = new THREE.Mesh(new THREE.TorusGeometry(0.9, 0.018, 8, 72), focusRingMaterial)
  focusRing.rotation.x = Math.PI / 2
  scene.add(focusRing)

  syncSize()
  syncFocusScene()
  root.addEventListener('pointermove', onPointerMove, { passive: true })
}

function syncSize(): void {
  const root = rootEl.value
  if (root === null || renderer === null || camera === null) return
  const rect = root.getBoundingClientRect()
  const width = Math.max(1, rect.width)
  const height = Math.max(1, rect.height)
  renderer.setSize(width, height, false)
  camera.aspect = width / height
  camera.updateProjectionMatrix()
}

function onPointerMove(event: PointerEvent): void {
  const root = rootEl.value
  if (root === null) return
  const rect = root.getBoundingClientRect()
  pointer.tx = ((event.clientX - rect.left) / rect.width - 0.5) * 2
  pointer.ty = ((event.clientY - rect.top) / rect.height - 0.5) * 2
  scanX.value = Math.min(100, Math.max(0, ((event.clientX - rect.left) / rect.width) * 100))
  scanY.value = Math.min(100, Math.max(0, ((event.clientY - rect.top) / rect.height) * 100))
}

function activeAnchorRecord(): SceneAnchor | null {
  const id = activeMarker.value?.id
  if (id === undefined) return null
  return anchorRecords.find((record) => record.id === id) ?? null
}

function syncFocusScene(): void {
  const activeRecord = activeAnchorRecord()
  const activeRecordIndex =
    activeRecord === null ? -1 : anchorRecords.findIndex((record) => record.id === activeRecord.id)

  anchorRecords.forEach((record, index) => {
    const isActive = record.id === activeRecord?.id
    const isPassed = activeRecordIndex >= 0 && index <= activeRecordIndex
    record.material.color.setHex(isActive || record.gate ? 0xf5b443 : 0x4fb8d6)
    record.material.opacity = isActive ? 0.94 : isPassed ? 0.58 : 0.22
  })

  if (focusRing !== null) {
    focusRing.visible = activeRecord !== null
    if (activeRecord !== null) focusRing.position.copy(activeRecord.point)
  }

  if (focusLine !== null) {
    const geometry = focusLine.geometry
    geometry.dispose()
    if (activeRecordIndex >= 0 && anchorRecords.length > 1) {
      const start = Math.max(0, activeRecordIndex - 1)
      const end = Math.min(anchorRecords.length - 1, activeRecordIndex + 1)
      const focusPoints = anchorRecords
        .slice(start, end + 1)
        .map((record) => record.point.clone().add(new THREE.Vector3(0, 0.24, 0)))
      focusLine.geometry = new THREE.BufferGeometry().setFromPoints(
        new THREE.CatmullRomCurve3(focusPoints).getPoints(32),
      )
      focusLine.visible = true
    } else {
      focusLine.geometry = new THREE.BufferGeometry()
      focusLine.visible = false
    }
  }
}

function animate(nowMs: number): void {
  raf = window.requestAnimationFrame(animate)
  if (!props.active || !visible || renderer === null || scene === null || camera === null) return
  const dt = lastMs === 0 ? 0.016 : Math.min(0.05, (nowMs - lastMs) / 1000)
  lastMs = nowMs
  pointer.x += (pointer.tx - pointer.x) * 0.05
  pointer.y += (pointer.ty - pointer.y) * 0.05

  const focus = activeAnchorRecord()?.point
  const focusX = focus?.x ?? 0
  const focusZ = focus?.z ?? 0
  camera.position.x += (pointer.x * 1.1 + focusX * 0.08 - camera.position.x) * 0.05
  camera.position.y += (13.2 + pointer.y * 0.5 - camera.position.y) * 0.05
  camera.position.z += (18.8 + focusZ * 0.05 - camera.position.z) * 0.05
  camera.lookAt(focusX * 0.28 + pointer.x * 0.55, 0.12, focusZ * 0.18 + pointer.y * -0.7)

  anchorRecords.forEach((record, index) => {
    const isActive = record.id === activeMarker.value?.id
    const pulse = Math.sin(nowMs * 0.002 + index * 0.41) * 0.5 + 0.5
    record.objects.forEach((anchor) => {
      anchor.scale.setScalar(1 + pulse * (isActive ? 0.18 : 0.08))
      anchor.rotation.z += dt * (isActive ? 0.26 : 0.08)
    })
  })
  if (focusRing !== null) {
    const pulse = Math.sin(nowMs * 0.0032) * 0.5 + 0.5
    focusRing.scale.setScalar(1.05 + pulse * 0.14)
    focusRing.rotation.z += dt * 0.32
  }
  if (focusRingMaterial !== null) {
    focusRingMaterial.opacity = 0.6 + Math.sin(nowMs * 0.0032) * 0.18
  }
  if (routeMaterial !== null) routeMaterial.opacity = 0.35 + Math.sin(nowMs * 0.0014) * 0.08
  if (focusLineMaterial !== null) focusLineMaterial.opacity = 0.62 + Math.sin(nowMs * 0.003) * 0.22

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
  const root = rootEl.value
  root?.removeEventListener('pointermove', onPointerMove)
  stop()
  scene?.traverse((object) => {
    const mesh = object as THREE.Mesh
    mesh.geometry?.dispose()
    const material = mesh.material
    if (Array.isArray(material)) material.forEach((m) => m.dispose())
    else material?.dispose()
  })
  renderer?.dispose()
  renderer = null
  scene = null
  camera = null
  routeMaterial = null
  focusLine = null
  focusLineMaterial = null
  focusRing = null
  focusRingMaterial = null
  anchorRecords.length = 0
}

onMounted(() => {
  activeMarkerId.value = stageMarkers.value[0]?.id ?? null
  setupScene()
  resizeObserver = new ResizeObserver(syncSize)
  if (rootEl.value !== null) resizeObserver.observe(rootEl.value)
  visibilityObserver = new IntersectionObserver(([entry]) => {
    visible = entry?.isIntersecting ?? true
  })
  if (rootEl.value !== null) visibilityObserver.observe(rootEl.value)
  start()
})

watch(
  () => props.active,
  (active) => {
    if (active) start()
    else stop()
  },
)

watch(
  () => stageMarkers.value.map((marker) => marker.id).join('|'),
  () => {
    if (!stageMarkers.value.some((marker) => marker.id === activeMarkerId.value)) {
      activeMarkerId.value = stageMarkers.value[0]?.id ?? null
    }
  },
  { immediate: true },
)

watch(activeMarkerId, () => {
  syncFocusScene()
})

onBeforeUnmount(() => {
  resizeObserver?.disconnect()
  visibilityObserver?.disconnect()
  disposeScene()
})
</script>

<template>
  <div
    ref="rootEl"
    class="stage-command-table"
    :style="interactionStyle"
  >
    <canvas ref="canvasEl" class="stage-command-table__canvas" />
    <svg
      class="stage-command-table__link-layer"
      viewBox="0 0 100 100"
      preserveAspectRatio="none"
      aria-hidden="true"
    >
      <polyline class="stage-command-table__link-route" :points="routePolyline" />
      <polyline class="stage-command-table__link-active" :points="activeRoutePolyline" />
    </svg>
    <div class="stage-command-table__scan" aria-hidden="true" />
    <div class="stage-command-table__focus-reticle" aria-hidden="true" />
    <div class="stage-command-table__vignette" />
    <aside class="stage-command-table__dossier" aria-live="polite">
      <span class="stage-command-table__dossier-kicker">
        {{ String(activeMarker?.number ?? 0).padStart(2, '0') }} ACTIVE STATION
      </span>
      <strong>{{ activeDossier.channel }}</strong>
      <span>{{ activeDossier.packet }}</span>
      <dl>
        <template v-for="[label, value] in activeDossier.signals" :key="label">
          <dt>{{ label }}</dt>
          <dd>{{ value }}</dd>
        </template>
      </dl>
      <em>{{ activeDossier.command }}</em>
    </aside>
    <button
      v-for="marker in stageMarkers"
      :key="marker.id"
      type="button"
      class="stage-command-card"
      :class="{
        'stage-command-card--gate': marker.gate,
        'stage-command-card--active': marker.id === activeMarker?.id,
        [`stage-command-card--${visualKind(marker.id)}`]: true,
      }"
      :style="{
        left: `${marker.card[0]}%`,
        top: `${marker.card[1]}%`,
      }"
      :aria-label="marker.title"
      :aria-pressed="marker.id === activeMarker?.id"
      @click="emit('select', marker.id)"
      @focus="setActiveMarker(marker.id)"
      @pointerenter="setActiveMarker(marker.id)"
    >
      <span class="stage-command-card__signal" aria-hidden="true">
        <i v-for="bar in 4" :key="bar" />
      </span>
      <span class="stage-command-card__topline">
        <span>{{ String(marker.number).padStart(2, '0') }}</span>
        <span>{{ stateLabel(marker.state) }}</span>
      </span>
      <svg
        class="stage-command-card__diagram"
        viewBox="0 0 132 72"
        role="img"
        aria-hidden="true"
      >
        <g v-if="marker.id === 'vehicle'" class="diagram-stroke">
          <path d="M16 40 L83 40 L112 32 L83 24 L16 24 Z" />
          <path d="M35 24 L26 12 L52 24" />
          <path d="M35 40 L26 52 L52 40" />
          <path d="M86 24 L98 12 L96 28" />
          <path d="M86 40 L98 52 L96 36" />
          <path d="M46 18 L46 48 M76 18 L76 48" />
          <path d="M18 58 H108" class="diagram-muted" />
        </g>
        <g v-else-if="marker.id === 'mission'" class="diagram-stroke">
          <path d="M18 54 C42 20 72 18 111 34" />
          <circle cx="21" cy="54" r="4" />
          <circle cx="111" cy="34" r="7" />
          <path d="M111 20 V48 M97 34 H125" />
          <path d="M18 18 H52 M18 30 H42 M70 54 H116" class="diagram-muted" />
        </g>
        <g v-else-if="marker.id === 'gnc'" class="diagram-stroke">
          <rect x="14" y="19" width="29" height="21" />
          <rect x="52" y="19" width="29" height="21" />
          <rect x="90" y="19" width="29" height="21" />
          <path d="M43 29.5 H52 M81 29.5 H90" />
          <path d="M104 40 C104 58 27 58 27 40" />
          <path d="M23 52 L27 40 L31 52" />
          <path d="M22 14 H36 M60 14 H74 M98 14 H112" class="diagram-muted" />
        </g>
        <g v-else-if="marker.id === 'simulate'" class="diagram-stroke">
          <path d="M17 56 H119 M22 14 V58" />
          <path d="M24 51 C39 39 44 24 59 31 C73 37 76 51 96 28 C103 20 111 17 119 19" />
          <path d="M24 47 C46 44 64 42 119 39" class="diagram-muted" />
          <circle cx="59" cy="31" r="3" />
          <circle cx="96" cy="28" r="3" />
        </g>
        <g v-else-if="marker.id === 'verify'" class="diagram-stroke">
          <rect x="15" y="14" width="72" height="44" />
          <path d="M25 26 H76 M25 36 H76 M25 46 H76" />
          <path d="M94 20 L103 30 L119 14" class="diagram-hot" />
          <path d="M94 42 L103 52 L119 36" class="diagram-hot" />
          <path d="M15 25 H87 M15 36 H87 M15 47 H87" class="diagram-muted" />
        </g>
        <g v-else-if="marker.id === 'hardware'" class="diagram-stroke">
          <rect x="18" y="13" width="94" height="48" />
          <rect x="48" y="25" width="30" height="22" />
          <path d="M30 24 H42 V34 H48 M78 35 H101 M63 25 V17 M63 47 V57" />
          <path d="M18 22 H9 M18 34 H9 M18 46 H9 M112 22 H123 M112 34 H123 M112 46 H123" />
          <circle cx="31" cy="50" r="4" class="diagram-hot" />
        </g>
        <g v-else-if="marker.id === 'validate'" class="diagram-stroke">
          <path d="M66 12 L105 25 V43 C96 54 83 60 66 63 C49 60 36 54 27 43 V25 Z" />
          <path d="M45 38 L59 50 L88 24" class="diagram-hot" />
          <path d="M18 17 H38 M94 17 H116 M18 57 H45 M87 57 H116" class="diagram-muted" />
        </g>
        <g v-else-if="marker.id === 'burn'" class="diagram-stroke">
          <path d="M22 52 H58 L72 42 H112" />
          <rect x="22" y="24" width="36" height="28" />
          <rect x="76" y="18" width="36" height="24" />
          <path d="M38 24 V16 H94 V18" />
          <path d="M85 42 L85 56 L95 52 L105 60" class="diagram-hot" />
          <path d="M30 33 H51 M30 42 H45" class="diagram-muted" />
        </g>
        <g v-else class="diagram-stroke">
          <path d="M25 16 V56 M66 16 V56 M107 16 V56" />
          <path d="M17 26 H33 M58 44 H74 M99 32 H115" class="diagram-hot" />
          <path d="M18 60 H116" class="diagram-muted" />
          <circle cx="25" cy="26" r="5" />
          <circle cx="66" cy="44" r="5" />
          <circle cx="107" cy="32" r="5" />
        </g>
      </svg>
      <span class="stage-command-card__title">{{ marker.title }}</span>
      <span class="stage-command-card__statusline">
        {{ dossierFor(marker.id).channel }}
      </span>
    </button>
  </div>
</template>

<style scoped>
.stage-command-table {
  position: absolute;
  inset: 0;
  overflow: hidden;
  pointer-events: auto;
  background:
    radial-gradient(ellipse 70% 46% at 56% 52%, rgba(79, 184, 214, 0.105), transparent 64%),
    radial-gradient(ellipse 38% 28% at 73% 60%, rgba(245, 180, 67, 0.055), transparent 74%),
    linear-gradient(180deg, #020405 0%, #050707 52%, #020303 100%);
}

.stage-command-table__canvas,
.stage-command-table__vignette {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
}

.stage-command-table__canvas {
  z-index: 0;
}

.stage-command-table__vignette {
  z-index: 2;
  pointer-events: none;
  background:
    linear-gradient(90deg, rgba(2, 4, 5, 0.95), rgba(2, 4, 5, 0.38) 32%, rgba(2, 4, 5, 0.42) 68%, rgba(2, 4, 5, 0.82)),
    linear-gradient(180deg, rgba(2, 4, 5, 0.22), transparent 22%, rgba(2, 4, 5, 0.44)),
    radial-gradient(ellipse at 52% 55%, transparent 34%, rgba(2, 4, 5, 0.84) 90%);
}

.stage-command-table__link-layer {
  position: absolute;
  z-index: 3;
  inset: 0;
  width: 100%;
  height: 100%;
  pointer-events: none;
}

.stage-command-table__link-route,
.stage-command-table__link-active {
  fill: none;
  stroke-linecap: square;
  stroke-linejoin: miter;
  vector-effect: non-scaling-stroke;
}

.stage-command-table__link-route {
  stroke: rgba(79, 184, 214, 0.18);
  stroke-width: 1;
  stroke-dasharray: 5 12;
}

.stage-command-table__link-active {
  stroke: rgba(245, 180, 67, 0.62);
  stroke-width: 1.6;
  stroke-dasharray: 12 18;
  filter: drop-shadow(0 0 10px rgba(245, 180, 67, 0.34));
  animation: command-route-dash 2.6s linear infinite;
}

.stage-command-table__scan {
  position: absolute;
  z-index: 1;
  inset: 0;
  pointer-events: none;
  background:
    linear-gradient(90deg, transparent 0, rgba(79, 184, 214, 0.06) 49.8%, rgba(79, 184, 214, 0.24) 50%, rgba(79, 184, 214, 0.06) 50.2%, transparent 100%),
    linear-gradient(0deg, transparent 0, rgba(245, 180, 67, 0.06) 49.9%, rgba(245, 180, 67, 0.18) 50%, transparent 50.2%);
  clip-path: circle(16rem at var(--scan-x) var(--scan-y));
  opacity: 0.7;
  transition: clip-path 180ms linear;
}

.stage-command-table__focus-reticle {
  position: absolute;
  z-index: 3;
  left: var(--focus-x);
  top: var(--focus-y);
  width: 7rem;
  height: 7rem;
  transform: translate(-50%, -50%);
  border: 1px solid rgba(245, 180, 67, 0.32);
  box-shadow:
    0 0 0 1px rgba(245, 180, 67, 0.06) inset,
    0 0 30px rgba(245, 180, 67, 0.13);
  pointer-events: none;
  transition:
    left 260ms var(--ease-aerospace),
    top 260ms var(--ease-aerospace);
}

.stage-command-table__focus-reticle::before,
.stage-command-table__focus-reticle::after {
  position: absolute;
  content: "";
  pointer-events: none;
}

.stage-command-table__focus-reticle::before {
  inset: 0.82rem;
  border: 1px solid rgba(79, 184, 214, 0.2);
  animation: command-reticle-breathe 2.4s ease-in-out infinite;
}

.stage-command-table__focus-reticle::after {
  inset: 50% auto auto 50%;
  width: 115%;
  height: 1px;
  transform: translate(-50%, -50%) rotate(-18deg);
  background: linear-gradient(90deg, transparent, rgba(245, 180, 67, 0.54), transparent);
}

.stage-command-table__dossier {
  position: absolute;
  z-index: 5;
  inset-block-start: clamp(5rem, 11vh, 8rem);
  inset-inline-end: clamp(2rem, 5vw, 6rem);
  display: grid;
  width: clamp(18rem, 21vw, 23rem);
  gap: 0.55rem;
  border-inline-start: 1px solid rgba(245, 180, 67, 0.46);
  background:
    linear-gradient(90deg, rgba(245, 180, 67, 0.1), transparent 0.62rem),
    linear-gradient(180deg, rgba(4, 9, 9, 0.86), rgba(2, 4, 5, 0.58));
  box-shadow:
    0 24px 70px rgba(0, 0, 0, 0.34),
    inset 0 1px 0 rgba(255, 255, 255, 0.035);
  color: rgba(229, 233, 226, 0.84);
  font-family: var(--font-ui-sans);
  padding: 1rem 1.1rem 1.05rem 1.15rem;
  pointer-events: none;
}

.stage-command-table__dossier-kicker,
.stage-command-table__dossier em {
  color: rgba(79, 184, 214, 0.86);
  font-size: 0.56rem;
  font-style: normal;
  font-weight: 700;
  font-family: "JetBrains Mono", ui-monospace, monospace;
  letter-spacing: 0;
  text-transform: uppercase;
}

.stage-command-table__dossier strong {
  color: rgba(247, 248, 248, 0.94);
  font-family: var(--font-display-sans);
  font-size: 1.1rem;
  font-weight: 680;
  letter-spacing: 0;
  text-transform: uppercase;
}

.stage-command-table__dossier span:not(.stage-command-table__dossier-kicker) {
  color: rgba(201, 207, 190, 0.68);
  font-size: 0.66rem;
  letter-spacing: 0;
}

.stage-command-table__dossier dl {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 0.45rem;
  margin: 0.45rem 0 0.1rem;
}

.stage-command-table__dossier dt,
.stage-command-table__dossier dd {
  margin: 0;
}

.stage-command-table__dossier dt {
  color: rgba(166, 188, 126, 0.56);
  font-size: 0.48rem;
  font-family: "JetBrains Mono", ui-monospace, monospace;
  letter-spacing: 0;
}

.stage-command-table__dossier dd {
  margin-top: 0.12rem;
  color: rgba(245, 180, 67, 0.9);
  font-size: 0.66rem;
  font-weight: 700;
  font-family: "JetBrains Mono", ui-monospace, monospace;
}

.stage-command-card {
  position: absolute;
  z-index: 4;
  display: grid;
  grid-template-rows: auto 4.35rem auto auto;
  width: clamp(10.4rem, 11.8vw, 13.35rem);
  min-height: 9.1rem;
  transform: translate(-50%, -50%);
  border: 1px solid rgba(79, 184, 214, 0.28);
  border-radius: 0.24rem;
  background:
    linear-gradient(180deg, rgba(5, 11, 12, 0.92), rgba(3, 7, 8, 0.72)),
    repeating-linear-gradient(
      0deg,
      rgba(255, 255, 255, 0.025) 0,
      rgba(255, 255, 255, 0.025) 1px,
      transparent 1px,
      transparent 11px
    );
  box-shadow:
    0 20px 50px rgba(0, 0, 0, 0.34),
    inset 0 1px 0 rgba(255, 255, 255, 0.035),
    inset 0 0 0 1px rgba(255, 255, 255, 0.02);
  color: rgba(247, 248, 248, 0.9);
  cursor: pointer;
  padding: 0.72rem 0.78rem 0.76rem;
  pointer-events: auto;
  text-align: start;
  backdrop-filter: blur(12px);
  transition:
    background var(--motion-base) var(--ease-aerospace),
    border-color var(--motion-base) var(--ease-aerospace),
    box-shadow var(--motion-base) var(--ease-aerospace),
    filter var(--motion-base) var(--ease-aerospace),
    transform var(--motion-base) var(--ease-aerospace);
}

.stage-command-card::before,
.stage-command-card::after {
  position: absolute;
  width: 0.9rem;
  height: 0.9rem;
  content: "";
  pointer-events: none;
}

.stage-command-card::before {
  top: 0.35rem;
  left: 0.35rem;
  border-top: 1px solid rgba(166, 188, 126, 0.42);
  border-left: 1px solid rgba(166, 188, 126, 0.42);
}

.stage-command-card::after {
  right: 0.35rem;
  bottom: 0.35rem;
  border-right: 1px solid rgba(79, 184, 214, 0.35);
  border-bottom: 1px solid rgba(79, 184, 214, 0.35);
}

.stage-command-card:hover,
.stage-command-card--active {
  transform: translate(-50%, -53%);
  border-color: rgba(245, 180, 67, 0.62);
  background:
    linear-gradient(180deg, rgba(10, 16, 14, 0.95), rgba(4, 8, 8, 0.76)),
    repeating-linear-gradient(
      0deg,
      rgba(245, 180, 67, 0.035) 0,
      rgba(245, 180, 67, 0.035) 1px,
      transparent 1px,
      transparent 11px
    );
  box-shadow:
    0 20px 52px rgba(0, 0, 0, 0.36),
    0 0 34px rgba(245, 180, 67, 0.15),
    inset 0 0 0 1px rgba(255, 255, 255, 0.045);
}

.stage-command-card--gate {
  border-color: rgba(245, 180, 67, 0.38);
}

.stage-command-card__topline,
.stage-command-card__statusline {
  font-family: "JetBrains Mono", ui-monospace, monospace;
}

.stage-command-card__signal {
  position: absolute;
  top: 0.5rem;
  right: 0.62rem;
  display: inline-flex;
  gap: 0.14rem;
  pointer-events: none;
}

.stage-command-card__signal i {
  display: block;
  width: 0.16rem;
  height: 0.48rem;
  background: rgba(79, 184, 214, 0.24);
  transform-origin: bottom;
}

.stage-command-card--active .stage-command-card__signal i {
  background: rgba(245, 180, 67, 0.76);
  animation: command-signal-rise 1.2s ease-in-out infinite;
}

.stage-command-card--active .stage-command-card__signal i:nth-child(2) {
  animation-delay: 110ms;
}

.stage-command-card--active .stage-command-card__signal i:nth-child(3) {
  animation-delay: 220ms;
}

.stage-command-card--active .stage-command-card__signal i:nth-child(4) {
  animation-delay: 330ms;
}

.stage-command-card__topline {
  display: flex;
  justify-content: space-between;
  color: rgba(245, 180, 67, 0.78);
  font-size: 0.52rem;
  font-weight: 700;
  letter-spacing: 0;
}

.stage-command-card__diagram {
  width: 100%;
  height: 4.35rem;
  margin-top: 0.38rem;
}

.stage-command-card--active .stage-command-card__diagram {
  filter: drop-shadow(0 0 9px rgba(245, 180, 67, 0.28));
}

.diagram-stroke {
  fill: none;
  stroke: rgba(170, 214, 221, 0.82);
  stroke-linecap: square;
  stroke-linejoin: miter;
  stroke-width: 2;
}

.diagram-muted {
  stroke: rgba(166, 188, 126, 0.36);
  stroke-width: 1.3;
}

.diagram-hot {
  stroke: rgba(245, 180, 67, 0.88);
}

.stage-command-card--gate .diagram-stroke {
  stroke: rgba(245, 180, 67, 0.86);
}

.stage-command-card--gate .diagram-muted {
  stroke: rgba(245, 180, 67, 0.28);
}

.stage-command-card--active .diagram-stroke path,
.stage-command-card--active .diagram-stroke rect,
.stage-command-card--active .diagram-stroke circle {
  stroke-dasharray: 126;
  animation: command-diagram-trace 2.4s linear infinite;
}

.stage-command-card__title {
  margin-top: 0.28rem;
  color: rgba(247, 248, 248, 0.92);
  font-family: var(--font-display-sans);
  font-size: 0.95rem;
  font-weight: 680;
  letter-spacing: 0;
  line-height: 1.08;
}

.stage-command-card__statusline {
  margin-top: 0.34rem;
  color: rgba(166, 188, 126, 0.58);
  font-size: 0.48rem;
  font-weight: 700;
  letter-spacing: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  text-transform: uppercase;
  white-space: nowrap;
}

@keyframes command-route-dash {
  to {
    stroke-dashoffset: -30;
  }
}

@keyframes command-reticle-breathe {
  0%,
  100% {
    opacity: 0.4;
    transform: scale(0.96);
  }
  50% {
    opacity: 0.9;
    transform: scale(1.04);
  }
}

@keyframes command-signal-rise {
  0%,
  100% {
    transform: scaleY(0.32);
  }
  50% {
    transform: scaleY(1);
  }
}

@keyframes command-diagram-trace {
  to {
    stroke-dashoffset: -252;
  }
}

@media (max-width: 1000px) {
  .stage-command-table__dossier {
    display: none;
  }

  .stage-command-card {
    width: 8.8rem;
    min-height: 7.8rem;
  }

  .stage-command-card__diagram {
    height: 3.35rem;
  }

  .stage-command-card__title {
    font-size: 0.78rem;
  }
}

@media (max-width: 720px) {
  .stage-command-table__focus-reticle,
  .stage-command-table__link-layer {
    display: none;
  }

  .stage-command-card {
    display: none;
  }
}

@media (prefers-reduced-motion: reduce) {
  .stage-command-card,
  .stage-command-table__focus-reticle,
  .stage-command-table__link-active,
  .stage-command-card__signal i,
  .stage-command-card--active .diagram-stroke path,
  .stage-command-card--active .diagram-stroke rect,
  .stage-command-card--active .diagram-stroke circle {
    animation: none;
    transition: none;
  }
}
</style>
