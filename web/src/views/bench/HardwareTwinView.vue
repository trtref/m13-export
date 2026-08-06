<script setup lang="ts">
/**
 * HardwareTwinView (J-R5.0.11) — 3D digital twin of the active bench.
 *
 * Pulls TwinState from `/api/bench/twin/state` and renders a Three.js
 * scene where every component is a primitive Box. Mesh colour reflects
 * the per-component status returned by the backend; servo fins animate
 * with placeholder angles in R5.0 (real encoder feedback in R5.1).
 *
 * Backend-First: the only data source is the bench store, which calls
 * the FastAPI endpoint. No physics in the front end.
 *
 * @req SR-BEN-001
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as THREE from 'three'

import type { TwinComponent } from '@/api/bench'
import { t } from '@/i18n/useI18n'
import { useBenchStore } from '@/stores/benchStore'
import { useGraphicsSettings } from '@/composables/useGraphicsSettings'
import {
  applyEnvironment,
  type ApplyEnvironmentResult,
} from '@/lib/three/lighting/hdrEnvironments'
import { createComponentMaterial } from '@/lib/three/materials/hardwareMaterials'
import {
  buildComposer,
  configureRenderer,
  type BuiltComposer,
} from '@/lib/three/postFx/composer'
import {
  isFinComponent,
  kindLabel,
  placeholderFinAngle,
  statusColor,
  twinSignature,
} from '@/lib/twin/twin_state'

const store = useBenchStore()
const settings = useGraphicsSettings()

const canvas = ref<HTMLCanvasElement | null>(null)
const detailHovered = ref<TwinComponent | null>(null)

let renderer: THREE.WebGLRenderer | null = null
let scene: THREE.Scene | null = null
let camera: THREE.PerspectiveCamera | null = null
let raycaster: THREE.Raycaster | null = null
let pointer = new THREE.Vector2()
let meshIndex = new Map<string, THREE.Mesh>()
let finPivots = new Map<string, THREE.Object3D>()
let cubesGroup: THREE.Group | null = null
let busesGroup: THREE.Group | null = null
let rafHandle = 0
let lastSignature = ''
let lastT = 0

// R-PBR.A.6 — composer + HDR env + per-component PBR materials.
let built: BuiltComposer | null = null
let envResult: ApplyEnvironmentResult | null = null
let componentMaterials = new Map<string, THREE.Material>()
let stopQualityWatch: (() => void) | null = null

const benchSelector = ref<string>(store.activeBench ?? 'noop')
const unitSelector = ref<string>(store.currentUnit)
const STATUS_BADGES = ['pending', 'running', 'pass', 'fail', 'unknown'] as const

// Sync polling lifecycle with selectors.
function applySelectors() {
  store.setCurrentUnit(unitSelector.value)
  store.setActiveBench(benchSelector.value || null)
  void store.refreshTwin()
}

// ---- Three.js setup --------------------------------------------------------
function setup() {
  if (!canvas.value) return
  const w = canvas.value.clientWidth || 800
  const h = canvas.value.clientHeight || 480

  scene = new THREE.Scene()
  scene.background = new THREE.Color(0x0f172a) // slate-900 — HUD backdrop

  camera = new THREE.PerspectiveCamera(45, w / h, 0.01, 50)
  camera.position.set(0.6, 0.45, 0.6)
  camera.lookAt(0, 0, 0)

  renderer = new THREE.WebGLRenderer({ canvas: canvas.value, antialias: true })
  // R-PBR.A.6 — DPR cap from the active quality preset (matches Rocket scenes).
  renderer.setPixelRatio(
    Math.min(settings.features.value.maxDpr, window.devicePixelRatio || 1),
  )
  renderer.setSize(w, h, false)
  // sRGB output + ACES tone mapping via the shared library helper.
  configureRenderer(renderer, { exposure: 1.05 })

  // Marker for the perf budget counter.
  canvas.value.dataset.webgl = '1'

  // PBR environment — installs scene.environment so MeshPhysicalMaterial
  // reflects a real studio HDR (or RoomEnvironment fallback). The slate
  // background is a UI choice, so we deliberately don't apply the env as
  // background.
  applyEnvironment(scene, 'studio', renderer).then((res) => {
    envResult = res
  })

  // Supplementary three-point lighting — calmer than the legacy setup
  // because scene.environment now carries the bulk of diffuse light.
  scene.add(new THREE.AmbientLight(0xffffff, 0.25))
  const key = new THREE.DirectionalLight(0xffffff, 0.45)
  key.position.set(0.5, 1.0, 0.6)
  scene.add(key)
  const fill = new THREE.DirectionalLight(0x9fb4d6, 0.25)
  fill.position.set(-0.6, 0.7, -0.4)
  scene.add(fill)

  // Ground grid for scale.
  const grid = new THREE.GridHelper(0.6, 12, 0x334155, 0x1e293b)
  grid.position.set(0, -0.03, 0)
  scene.add(grid)

  cubesGroup = new THREE.Group()
  busesGroup = new THREE.Group()
  scene.add(cubesGroup)
  scene.add(busesGroup)

  raycaster = new THREE.Raycaster()
  canvas.value.addEventListener('pointermove', onPointerMove)
  window.addEventListener('resize', onResize)

  // Composer pipeline tracks the active quality preset (R-PBR.A.3).
  rebuildComposer()
}

/**
 * (Re)build the EffectComposer for the current `settings.quality`.
 * Dropped + recreated whenever quality changes so SSAO/bloom/ACES
 * passes track the user's choice from <GraphicsSettingsPanel>.
 */
function rebuildComposer() {
  if (!renderer || !scene || !camera || !canvas.value) return
  built?.dispose()
  const w = canvas.value.clientWidth || 800
  const h = canvas.value.clientHeight || 480
  built = buildComposer({
    scene,
    camera,
    renderer,
    width: w,
    height: h,
    quality: settings.quality.value,
    // Hardware-twin tuning: softer bloom than the rocket hero so PASS/FAIL
    // LEDs glow without smearing PCB silkscreen detail.
    bloomStrength: 0.28,
    bloomThreshold: 0.85,
  })
}

function teardown() {
  cancelAnimationFrame(rafHandle)
  stopQualityWatch?.()
  stopQualityWatch = null
  if (canvas.value) {
    canvas.value.removeEventListener('pointermove', onPointerMove)
    delete canvas.value.dataset.webgl
  }
  window.removeEventListener('resize', onResize)
  // Dispose every per-component PBR material before tearing down the
  // GL context — leaks here eat GPU memory across re-mounts.
  for (const mat of componentMaterials.values()) {
    try {
      mat.dispose()
    } catch {
      /* tolerate already-disposed */
    }
  }
  componentMaterials.clear()
  built?.dispose()
  built = null
  envResult?.dispose()
  envResult = null
  if (renderer) {
    renderer.dispose()
    renderer = null
  }
  scene = null
  camera = null
  meshIndex.clear()
  finPivots.clear()
}

function onResize() {
  if (!canvas.value || !renderer || !camera) return
  const w = canvas.value.clientWidth
  const h = canvas.value.clientHeight
  camera.aspect = w / h
  camera.updateProjectionMatrix()
  renderer.setSize(w, h, false)
  built?.setSize(w, h)
}

function onPointerMove(ev: PointerEvent) {
  if (!canvas.value) return
  const rect = canvas.value.getBoundingClientRect()
  pointer.x = ((ev.clientX - rect.left) / rect.width) * 2 - 1
  pointer.y = -((ev.clientY - rect.top) / rect.height) * 2 + 1
}

// ---- Scene rebuild on TwinState changes -----------------------------------
function rebuildScene() {
  if (!scene || !cubesGroup || !busesGroup) return
  const t = store.twin
  if (!t) return
  const sig = twinSignature(t)
  if (sig === lastSignature) return
  lastSignature = sig

  // Wipe existing meshes + dispose their per-component materials so
  // we don't leak across rebuilds.
  cubesGroup.clear()
  busesGroup.clear()
  meshIndex.clear()
  finPivots.clear()
  for (const mat of componentMaterials.values()) {
    try {
      mat.dispose()
    } catch {
      /* tolerate */
    }
  }
  componentMaterials.clear()

  for (const c of t.components) {
    const [sx, sy, sz] = c.size
    const geom = new THREE.BoxGeometry(sx, sy, sz)
    // R-PBR.A.6 — archetype-tagged PBR material; bench status is routed
    // through emissive so HDR reflections still read as PCB / metal /
    // plastic rather than as a solid-color blob.
    const mat = createComponentMaterial({
      kind: c.kind,
      statusColor: statusColor(c.status),
    })
    componentMaterials.set(c.id, mat)
    const mesh = new THREE.Mesh(geom, mat)
    mesh.userData.component = c
    mesh.position.set(c.position[0], c.position[1], c.position[2])

    if (isFinComponent(c)) {
      // Wrap each fin in a pivot at the FC origin so we can spin it
      // around its mount point instead of its centre.
      const pivot = new THREE.Object3D()
      pivot.position.set(c.position[0], c.position[1], c.position[2])
      mesh.position.set(0, 0, 0)
      // Move the visible mesh outward so it looks like a fin blade.
      const outward = new THREE.Vector3(c.position[0], c.position[1], c.position[2]).normalize()
      mesh.translateOnAxis(outward, 0.03)
      pivot.add(mesh)
      cubesGroup.add(pivot)
      finPivots.set(c.id, pivot)
    } else {
      cubesGroup.add(mesh)
    }
    meshIndex.set(c.id, mesh)
  }

  // Bus indicators — single line per bus connecting all its members.
  for (const bus of t.buses) {
    if (!bus.active) continue
    const positions: THREE.Vector3[] = []
    for (const memberId of bus.members) {
      const c = t.components.find((cc) => cc.id === memberId)
      if (c) positions.push(new THREE.Vector3(c.position[0], c.position[1], c.position[2]))
    }
    if (positions.length < 2) continue
    const geom = new THREE.BufferGeometry().setFromPoints(positions)
    const line = new THREE.Line(
      geom,
      new THREE.LineBasicMaterial({ color: 0x22d3ee, transparent: true, opacity: 0.7 }),
    )
    busesGroup.add(line)
  }
}

// ---- Animation loop --------------------------------------------------------
function tick(t: number) {
  rafHandle = requestAnimationFrame(tick)
  if (!renderer || !scene || !camera) return
  const dt = (t - lastT) / 1000
  lastT = t

  // Spin fin pivots with placeholder angles (R5.0); R5.1 swaps in
  // encoder feedback from the live /direct stream.
  finPivots.forEach((pivot, servoId) => {
    pivot.rotation.x = placeholderFinAngle(servoId, t / 1000)
  })

  // Slow scene rotation so it reads as alive even when nothing is running.
  scene.rotation.y += dt * 0.05

  // Hover detection.
  raycaster?.setFromCamera(pointer, camera)
  const hits = raycaster?.intersectObjects(meshIndex.size > 0 ? Array.from(meshIndex.values()) : [], false) ?? []
  detailHovered.value = (hits[0]?.object as THREE.Mesh | undefined)?.userData?.component ?? null

  // R-PBR.A.6 — render through the composer when available, fall back
  // to the bare renderer for the brief window before composer init.
  if (built) {
    built.composer.render()
  } else {
    renderer.render(scene, camera)
  }
}

// ---- Lifecycle -------------------------------------------------------------
onMounted(() => {
  setup()
  store.setCurrentUnit(unitSelector.value)
  store.setActiveBench(benchSelector.value || null)
  void store.refreshBenches().then(() => store.refreshTwin())
  store.startTwinPolling(2000)
  // Watch quality changes — user selection in <GraphicsSettingsPanel>
  // propagates live without remounting the scene.
  stopQualityWatch = watch(
    () => settings.quality.value,
    () => rebuildComposer(),
  )
  lastT = performance.now()
  rafHandle = requestAnimationFrame(tick)
})

onBeforeUnmount(() => {
  store.stopTwinPolling()
  teardown()
})

watch(() => store.twin, () => rebuildScene(), { deep: true })

const componentSummary = computed(() => {
  const c = store.twin?.components ?? []
  const counts: Record<string, number> = { pass: 0, fail: 0, pending: 0, running: 0, unknown: 0 }
  for (const cc of c) counts[cc.status] = (counts[cc.status] ?? 0) + 1
  return counts
})

const benchOptions = computed(() => store.benches.map((b) => ({ id: b.id, label: b.title })))
</script>

<template>
  <section
    class="flex h-full min-h-[640px] flex-col gap-3 rounded-lg border border-slate-700 bg-slate-900/40 p-4"
    data-sr="SR-BEN-001"
  >
    <header class="flex flex-wrap items-center gap-3">
      <h1 class="text-lg font-semibold text-slate-100">{{ t('hardwareTwin.title') }}</h1>
      <span class="rounded bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-slate-400">
        R5.0
      </span>

      <div class="ml-auto flex items-center gap-2">
        <label class="text-xs text-slate-400">{{ t('hardwareTwin.unit') }}
          <input
            v-model="unitSelector"
            class="ml-1 rounded border border-slate-600 bg-slate-800 px-2 py-0.5 font-mono text-xs text-slate-100"
            @change="applySelectors"
          />
        </label>

        <label class="text-xs text-slate-400">{{ t('hardwareTwin.activeBench') }}
          <select
            v-model="benchSelector"
            class="ml-1 rounded border border-slate-600 bg-slate-800 px-2 py-0.5 font-mono text-xs text-slate-100"
            @change="applySelectors"
          >
            <option value="">{{ t('hardwareTwin.none') }}</option>
            <option v-for="b in benchOptions" :key="b.id" :value="b.id">{{ b.label }}</option>
          </select>
        </label>
      </div>
    </header>

    <div class="grid flex-1 grid-cols-[1fr_280px] gap-3">
      <div class="relative overflow-hidden rounded border border-slate-700 bg-slate-950">
        <canvas ref="canvas" class="block h-full w-full"></canvas>
        <div
          v-if="store.twinError"
          class="absolute left-3 top-3 rounded bg-rose-900/80 px-2 py-1 font-mono text-xs text-rose-100"
          role="alert"
        >{{ t('hardwareTwin.twinError') }}{{ store.twinError }}</div>
        <div
          v-if="detailHovered"
          class="pointer-events-none absolute right-3 top-3 max-w-[260px] rounded border border-cyan-500/40 bg-slate-900/90 p-2 font-mono text-[10px] text-slate-100"
        >
          <div class="text-cyan-300">{{ kindLabel(detailHovered.kind) }}</div>
          <div class="truncate">{{ detailHovered.label }}</div>
          <div class="text-slate-400">{{ t('hardwareTwin.idColon') }} {{ detailHovered.id }}</div>
          <div v-if="detailHovered.bus" class="text-slate-400">{{ t('hardwareTwin.busColon') }} {{ detailHovered.bus }}</div>
          <!-- R3.15.7-ext: MDB-sourced metadata badges -->
          <div v-if="detailHovered.dal" class="mt-1 flex flex-wrap items-center gap-1">
            <span class="rounded border border-amber-500/50 bg-amber-900/30 px-1 py-0.5 text-[9px] text-amber-200">
              DAL {{ detailHovered.dal }}
            </span>
            <span
              v-if="detailHovered.rate_hz !== null && detailHovered.rate_hz !== undefined"
              class="rounded border border-slate-600 bg-slate-800 px-1 py-0.5 text-[9px] text-slate-300"
            >
              {{ detailHovered.rate_hz > 0 ? `${detailHovered.rate_hz} Hz` : t('hardwareTwin.staticLabel') }}
            </span>
          </div>
          <div
            v-if="detailHovered.srs_refs && detailHovered.srs_refs.length > 0"
            class="mt-0.5 text-[9px] text-slate-500"
          >
            {{ detailHovered.srs_refs.join(' \u00b7 ') }}
          </div>
          <div class="mt-1"
               :class="{
                 'text-emerald-400': detailHovered.status === 'pass',
                 'text-rose-400': detailHovered.status === 'fail',
                 'text-amber-300': detailHovered.status === 'running',
                 'text-slate-400': detailHovered.status === 'pending' || detailHovered.status === 'unknown',
               }"
          >{{ detailHovered.status }}</div>
        </div>
      </div>

      <aside class="flex flex-col gap-3 overflow-hidden">
        <div class="rounded border border-slate-700 bg-slate-900/60 p-3">
          <div class="mb-2 text-xs font-semibold text-slate-400">{{ t('hardwareTwin.statusMix') }}</div>
          <div class="grid grid-cols-2 gap-1 font-mono text-[11px]">
            <div v-for="s in STATUS_BADGES" :key="s" class="flex items-center justify-between rounded bg-slate-800/60 px-2 py-1">
              <span class="tracking-wider"
                    :class="{
                      'text-emerald-300': s === 'pass',
                      'text-rose-300': s === 'fail',
                      'text-amber-300': s === 'running',
                      'text-slate-400': s === 'pending' || s === 'unknown',
                    }"
              >{{ s }}</span>
              <span class="text-slate-100">{{ componentSummary[s] ?? 0 }}</span>
            </div>
          </div>
        </div>

        <div class="rounded border border-slate-700 bg-slate-900/60 p-3">
          <div class="mb-2 text-xs font-semibold text-slate-400">{{ t('hardwareTwin.activeBuses') }}</div>
          <ul class="space-y-1 font-mono text-[11px]">
            <li
              v-for="b in store.twin?.buses ?? []"
              :key="b.id"
              class="flex items-center justify-between rounded px-2 py-1"
              :class="b.active ? 'bg-cyan-500/15 text-cyan-200' : 'bg-slate-800/40 text-slate-500'"
            >
              <span>{{ b.label }}</span>
              <span>{{ b.members.length }}</span>
            </li>
          </ul>
        </div>

        <div class="rounded border border-slate-700 bg-slate-900/60 p-3 text-[11px] text-slate-400">
          <div>{{ t('hardwareTwin.board') }} <span class="text-slate-200">{{ store.twin?.board_id ?? '—' }}</span></div>
          <div>{{ t('hardwareTwin.activeBench') }}: <span class="text-slate-200">{{ store.twin?.active_bench ?? t('hardwareTwin.noneText') }}</span></div>
          <div>{{ t('hardwareTwin.lastUpdate') }} <span class="text-slate-200">{{ store.twin?.last_update_utc ?? '—' }}</span></div>
        </div>
      </aside>
    </div>
  </section>
</template>
