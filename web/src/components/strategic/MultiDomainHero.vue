<script setup lang="ts">
/**
 * Multi-Domain Operations hero scene (Scout-AI inspired).
 *
 * Renders a stylised topographic landscape with five domain icons
 * (Space / Drone / Aircraft / Ground / Maritime) connected by dashed cyan
 * lines, mirroring the visual language used in the modern defence-tech
 * marketing surface — but built fully in-house: no GLTF assets, no marketing
 * libraries, no telemetry coupling.
 *
 * Strict scope:
 * - Pure visual showcase. **Display only — DAL D**.
 * - Auto-pauses when the canvas leaves the viewport.
 * - Self-contained: deterministic procedural geometry, no network fetches.
 *
 * The HTML pill labels are positioned each frame from screen-space
 * projection of their world anchors; they sit in a sibling overlay so they
 * survive any future `pointer-events: none` tweak on the canvas.
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useI18n } from '@/i18n/useI18n'
import * as THREE from 'three'

const { t } = useI18n()
import { EffectComposer } from 'three/examples/jsm/postprocessing/EffectComposer.js'
import { RenderPass } from 'three/examples/jsm/postprocessing/RenderPass.js'
import { UnrealBloomPass } from 'three/examples/jsm/postprocessing/UnrealBloomPass.js'
import { OutputPass } from 'three/examples/jsm/postprocessing/OutputPass.js'
import {
  buildHeightField,
  buildContourSet,
  buildTerrainMeshData,
  sampleHeight,
} from '@/lib/strategic/topo_terrain'
import { buildJihadRocket } from '@/lib/strategic/jihadRocket'

// ── Component contract ─────────────────────────────────────────────────────
type DomainKey = 'jihad' | 'drone' | 'aircraft' | 'ground' | 'maritime'

interface DomainSpec {
  key: DomainKey
  label: string
  /** World-space (x, z) anchor on the terrain plane. Y is sampled. */
  anchor: [number, number]
  /** Vertical lift above terrain so icons don't intersect the contours. */
  lift: number
  /** Whether this is the platform itself (renders the JIHAD rocket hero). */
  isHero?: boolean
}

const DOMAINS: DomainSpec[] = [
  // The JIHAD rocket sits dead centre on a launchpad — the visual hero.
  // Every other domain orbits around it, with dashed connectors implying
  // shared command/data flow.
  { key: 'jihad', label: 'JIHAD', anchor: [0, 0], lift: 0.0, isHero: true },
  // Aerial assets — fixed lift above their footprint anchor.
  { key: 'drone', label: 'Drone', anchor: [-8.5, -5.5], lift: 4.0 },
  { key: 'aircraft', label: 'Fighter', anchor: [9.0, -3.0], lift: 4.5 },
  // Ground vehicle: on the mesa flank, away from the central launchpad.
  { key: 'ground', label: 'Target', anchor: [8.5, 6.0], lift: 0.0 },
  // Maritime: well outside the mesa where the terrain has faded to
  // near-zero — the contour set behind it reads like coastal water.
  { key: 'maritime', label: 'Warship', anchor: [-9.5, 11.0], lift: 0.0 },
]

// ── Refs ──────────────────────────────────────────────────────────────────
const canvasEl = ref<HTMLCanvasElement | null>(null)

// Reactive label positions (CSS pixels), updated each frame.
const labelPositions = ref<Record<DomainKey, { x: number; y: number; visible: boolean }>>(
  Object.fromEntries(DOMAINS.map((d) => [d.key, { x: 0, y: 0, visible: false }])) as Record<
    DomainKey,
    { x: number; y: number; visible: boolean }
  >,
)

// J-I18N.COMPONENTS wave 13 — domain pill labels flow through `t()`
// (`mdHero` namespace). The product name "JIHAD" stays literal (Rule #35
// — proper noun); the four domain categories translate.
const domainLabels = computed<Record<DomainKey, string>>(() => ({
  jihad: 'JIHAD',
  drone: t('mdHero.drone'),
  aircraft: t('mdHero.aircraft'),
  ground: t('mdHero.ground'),
  maritime: t('mdHero.maritime'),
}))

const labelsList = computed(() =>
  DOMAINS.map((d) => ({
    key: d.key,
    label: domainLabels.value[d.key],
    pos: labelPositions.value[d.key],
  })),
)

// ── Three.js handles ──────────────────────────────────────────────────────
let renderer: THREE.WebGLRenderer | null = null
let composer: EffectComposer | null = null
let bloomPass: UnrealBloomPass | null = null
let scene: THREE.Scene | null = null
let camera: THREE.PerspectiveCamera | null = null
let raf = 0
let visible = true
let lastTime = performance.now()

// Anchors in world space (so we can project them every frame).
const domainAnchors: Record<DomainKey, THREE.Vector3> = {
  jihad: new THREE.Vector3(),
  drone: new THREE.Vector3(),
  aircraft: new THREE.Vector3(),
  ground: new THREE.Vector3(),
  maritime: new THREE.Vector3(),
}

let dashOffset = 0
let dashedMaterials: THREE.LineDashedMaterial[] = []
let connectionGeoms: THREE.BufferGeometry[] = []

// ── Domain icon factories (pure procedural — no GLTF dependency) ─────────

function buildQuadcopter(): THREE.Group {
  // Enemy UCAV (MQ-9 Reaper style) — long fuselage, high-aspect wings,
  // V-tail, pusher prop, sensor dome, hostile red markings
  const g = new THREE.Group()
  const bodyMat = new THREE.MeshStandardMaterial({
    color: 0x3a3a3a,
    metalness: 0.5,
    roughness: 0.5,
    emissive: 0x3a0000,
    emissiveIntensity: 0.2,
  })
  const darkMat = new THREE.MeshStandardMaterial({
    color: 0x1a1a1a,
    metalness: 0.6,
    roughness: 0.4,
    emissive: 0x2a0000,
    emissiveIntensity: 0.15,
  })
  // Fuselage — slim cylindrical body
  const fuselage = new THREE.Mesh(new THREE.CylinderGeometry(0.1, 0.08, 2.0, 14), bodyMat)
  fuselage.rotation.z = Math.PI / 2
  g.add(fuselage)
  // Sensor ball (nose) — red hostile glow
  const sensor = new THREE.Mesh(
    new THREE.SphereGeometry(0.1, 14, 10),
    new THREE.MeshStandardMaterial({
      color: 0x880000,
      emissive: 0xcc0000,
      emissiveIntensity: 1.2,
      metalness: 0.8,
      roughness: 0.2,
    }),
  )
  sensor.position.set(1.05, -0.06, 0)
  g.add(sensor)
  // High-aspect ratio wings (long span, thin chord)
  for (const sign of [-1, 1]) {
    const wing = new THREE.Mesh(new THREE.BoxGeometry(0.45, 0.02, 2.2), bodyMat)
    wing.position.set(-0.1, 0.02, sign * 1.2)
    g.add(wing)
    // Hardpoint (weapon pylon)
    const pylon = new THREE.Mesh(new THREE.CylinderGeometry(0.03, 0.03, 0.3, 8), darkMat)
    pylon.rotation.z = Math.PI / 2
    pylon.position.set(-0.1, -0.06, sign * 0.8)
    g.add(pylon)
  }
  // V-tail (two angled surfaces)
  for (const sign of [-1, 1]) {
    const vtail = new THREE.Mesh(new THREE.BoxGeometry(0.3, 0.3, 0.025), bodyMat)
    vtail.position.set(-0.9, 0.15, sign * 0.12)
    vtail.rotation.x = sign * 0.5
    g.add(vtail)
  }
  // Pusher propeller disc (rear)
  const prop = new THREE.Mesh(
    new THREE.CylinderGeometry(0.18, 0.18, 0.01, 20),
    new THREE.MeshStandardMaterial({
      color: 0xff2200,
      emissive: 0xff1100,
      emissiveIntensity: 0.8,
      transparent: true,
      opacity: 0.4,
    }),
  )
  prop.rotation.x = Math.PI / 2
  prop.position.set(-1.05, 0, 0)
  g.add(prop)
  // Landing gear struts
  for (const sign of [-1, 1]) {
    const strut = new THREE.Mesh(new THREE.CylinderGeometry(0.015, 0.015, 0.2, 6), darkMat)
    strut.position.set(0.2, -0.18, sign * 0.15)
    g.add(strut)
  }
  return g
}

function buildAircraft(): THREE.Group {
  // Military fighter jet: swept delta wings, twin vertical tails,
  // Enemy fighter jet — dark stealth grey with red hostile glow
  const g = new THREE.Group()
  const bodyMat = new THREE.MeshStandardMaterial({
    color: 0x2a2a2a,
    metalness: 0.7,
    roughness: 0.4,
    emissive: 0x3a0000,
    emissiveIntensity: 0.25,
  })
  const panelMat = new THREE.MeshStandardMaterial({
    color: 0x1a1a1a,
    metalness: 0.8,
    roughness: 0.3,
    emissive: 0x2a0000,
    emissiveIntensity: 0.2,
  })
  // Fuselage — sleek tapered body
  const fuselage = new THREE.Mesh(new THREE.CylinderGeometry(0.18, 0.12, 2.6, 18), bodyMat)
  fuselage.rotation.z = Math.PI / 2
  g.add(fuselage)
  // Intake humps (twin LERX)
  for (const sign of [-1, 1]) {
    const lerx = new THREE.Mesh(new THREE.BoxGeometry(0.6, 0.08, 0.25), bodyMat)
    lerx.position.set(0.3, 0.06, sign * 0.22)
    g.add(lerx)
  }
  // Pointed radome nose
  const nose = new THREE.Mesh(new THREE.ConeGeometry(0.18, 0.8, 18), panelMat)
  nose.rotation.z = -Math.PI / 2
  nose.position.set(1.7, 0, 0)
  g.add(nose)
  // Canopy — red hostile tint
  const canopy = new THREE.Mesh(
    new THREE.SphereGeometry(0.11, 12, 8, 0, Math.PI * 2, 0, Math.PI / 2),
    new THREE.MeshStandardMaterial({
      color: 0xcc2222,
      emissive: 0x880000,
      emissiveIntensity: 0.8,
      metalness: 0.9,
      roughness: 0.1,
      transparent: true,
      opacity: 0.75,
    }),
  )
  canopy.position.set(0.7, 0.16, 0)
  g.add(canopy)
  // Swept delta main wings
  for (const sign of [-1, 1]) {
    const wing = new THREE.Mesh(new THREE.BoxGeometry(1.0, 0.035, 1.5), bodyMat)
    wing.position.set(-0.1, -0.02, sign * 0.95)
    wing.rotation.y = sign * 0.1
    g.add(wing)
    // Wingtip missile
    const missile = new THREE.Mesh(new THREE.CylinderGeometry(0.025, 0.035, 0.4, 8), panelMat)
    missile.rotation.z = Math.PI / 2
    missile.position.set(-0.1, -0.06, sign * 1.68)
    g.add(missile)
  }
  // Horizontal stabilisers
  for (const sign of [-1, 1]) {
    const stab = new THREE.Mesh(new THREE.BoxGeometry(0.45, 0.025, 0.6), bodyMat)
    stab.position.set(-1.1, 0.0, sign * 0.45)
    stab.rotation.y = sign * 0.08
    g.add(stab)
  }
  // Twin canted vertical tails
  for (const sign of [-1, 1]) {
    const vtail = new THREE.Mesh(new THREE.BoxGeometry(0.4, 0.55, 0.035), bodyMat)
    vtail.position.set(-1.0, 0.28, sign * 0.35)
    vtail.rotation.x = sign * 0.22
    g.add(vtail)
  }
  // Engine nozzles
  for (const sign of [-1, 1]) {
    const nozzle = new THREE.Mesh(new THREE.CylinderGeometry(0.09, 0.11, 0.28, 14), panelMat)
    nozzle.rotation.z = Math.PI / 2
    nozzle.position.set(-1.4, 0, sign * 0.22)
    g.add(nozzle)
  }
  // Afterburner — red hostile glow
  for (const sign of [-1, 1]) {
    const flame = new THREE.Mesh(
      new THREE.CylinderGeometry(0.07, 0.03, 0.35, 12),
      new THREE.MeshStandardMaterial({
        color: 0xff3300,
        emissive: 0xff2200,
        emissiveIntensity: 1.5,
        transparent: true,
        opacity: 0.5,
      }),
    )
    flame.rotation.z = Math.PI / 2
    flame.position.set(-1.65, 0, sign * 0.22)
    g.add(flame)
  }
  // Ventral fin
  const vfin = new THREE.Mesh(new THREE.BoxGeometry(0.3, 0.22, 0.03), bodyMat)
  vfin.position.set(-0.85, -0.2, 0)
  g.add(vfin)
  return g
}

function buildVehicle(): THREE.Group {
  // Military main battle tank — hull, turret, cannon barrel, tracks
  const g = new THREE.Group()
  const hullMat = new THREE.MeshStandardMaterial({
    color: 0x3a3a3a,
    metalness: 0.5,
    roughness: 0.6,
    emissive: 0x4a0000,
    emissiveIntensity: 0.3,
  })
  const darkMat = new THREE.MeshStandardMaterial({
    color: 0x1a1a1a,
    metalness: 0.6,
    roughness: 0.5,
    emissive: 0x3a0000,
    emissiveIntensity: 0.2,
  })
  // Hull — sloped front armor
  const hull = new THREE.Mesh(new THREE.BoxGeometry(2.0, 0.35, 1.1), hullMat)
  hull.position.y = 0.3
  g.add(hull)
  // Front glacis plate (angled)
  const glacis = new THREE.Mesh(new THREE.BoxGeometry(0.5, 0.3, 1.0), hullMat)
  glacis.position.set(1.1, 0.38, 0)
  glacis.rotation.z = -0.3
  g.add(glacis)
  // Rear engine deck
  const engine = new THREE.Mesh(new THREE.BoxGeometry(0.5, 0.25, 1.0), darkMat)
  engine.position.set(-1.0, 0.4, 0)
  g.add(engine)
  // Turret — flat dome
  const turret = new THREE.Mesh(new THREE.CylinderGeometry(0.45, 0.5, 0.28, 20), hullMat)
  turret.position.set(0.15, 0.62, 0)
  g.add(turret)
  // Turret hatch
  const hatch = new THREE.Mesh(new THREE.CylinderGeometry(0.1, 0.1, 0.06, 12), darkMat)
  hatch.position.set(0.0, 0.77, 0.15)
  g.add(hatch)
  // Main gun barrel
  const barrel = new THREE.Mesh(new THREE.CylinderGeometry(0.045, 0.05, 1.6, 12), darkMat)
  barrel.rotation.z = Math.PI / 2
  barrel.position.set(1.0, 0.62, 0)
  g.add(barrel)
  // Muzzle brake
  const muzzle = new THREE.Mesh(new THREE.CylinderGeometry(0.06, 0.06, 0.1, 12), darkMat)
  muzzle.rotation.z = Math.PI / 2
  muzzle.position.set(1.8, 0.62, 0)
  g.add(muzzle)
  // Track assemblies (left + right)
  const trackMat = new THREE.MeshStandardMaterial({
    color: 0x111111,
    metalness: 0.2,
    roughness: 0.9,
  })
  for (const sign of [-1, 1]) {
    const track = new THREE.Mesh(new THREE.BoxGeometry(2.2, 0.3, 0.2), trackMat)
    track.position.set(0, 0.15, sign * 0.65)
    g.add(track)
    // Road wheels (5 per side)
    for (let i = 0; i < 5; i++) {
      const wheel = new THREE.Mesh(new THREE.CylinderGeometry(0.14, 0.14, 0.08, 14), hullMat)
      wheel.rotation.x = Math.PI / 2
      wheel.position.set(-0.8 + i * 0.4, 0.15, sign * 0.65)
      g.add(wheel)
    }
  }
  return g
}

function buildShip(): THREE.Group {
  // Enemy battleship — heavy armored warship with hostile red accents
  const g = new THREE.Group()
  const hullMat = new THREE.MeshStandardMaterial({
    color: 0x2e2e2e,
    metalness: 0.6,
    roughness: 0.5,
    emissive: 0x2a0000,
    emissiveIntensity: 0.15,
  })
  const deckMat = new THREE.MeshStandardMaterial({
    color: 0x3a3a3a,
    metalness: 0.5,
    roughness: 0.6,
    emissive: 0x3a0000,
    emissiveIntensity: 0.2,
  })
  // Hull (long armored body)
  const hullShape = new THREE.Shape()
  hullShape.moveTo(-1.8, -0.35)
  hullShape.lineTo(1.8, -0.2)
  hullShape.lineTo(2.1, 0.0)
  hullShape.lineTo(1.8, 0.2)
  hullShape.lineTo(-1.8, 0.35)
  hullShape.lineTo(-1.9, 0.0)
  hullShape.lineTo(-1.8, -0.35)
  const hull = new THREE.Mesh(
    new THREE.ExtrudeGeometry(hullShape, {
      depth: 0.55,
      bevelEnabled: true,
      bevelThickness: 0.05,
      bevelSize: 0.05,
      bevelSegments: 2,
    }),
    hullMat,
  )
  hull.rotation.x = Math.PI / 2
  hull.position.set(0, 0, -0.27)
  g.add(hull)
  // Bow ram
  const bow = new THREE.Mesh(new THREE.ConeGeometry(0.2, 0.4, 4), hullMat)
  bow.rotation.z = -Math.PI / 2
  bow.position.set(2.2, 0, 0)
  g.add(bow)
  // Forward turret A (twin guns)
  const turretMat = new THREE.MeshStandardMaterial({
    color: 0x1a1a1a,
    metalness: 0.7,
    roughness: 0.4,
    emissive: 0x3a0000,
    emissiveIntensity: 0.2,
  })
  const turretA = new THREE.Mesh(new THREE.CylinderGeometry(0.25, 0.28, 0.2, 16), turretMat)
  turretA.position.set(1.2, 0.5, 0)
  g.add(turretA)
  for (const sz of [-0.08, 0.08]) {
    const gun = new THREE.Mesh(new THREE.CylinderGeometry(0.035, 0.04, 0.8, 10), turretMat)
    gun.rotation.z = Math.PI / 2
    gun.position.set(1.7, 0.55, sz)
    g.add(gun)
  }
  // Forward turret B (elevated)
  const turretB = new THREE.Mesh(new THREE.CylinderGeometry(0.25, 0.28, 0.2, 16), turretMat)
  turretB.position.set(0.6, 0.65, 0)
  g.add(turretB)
  for (const sz of [-0.08, 0.08]) {
    const gun = new THREE.Mesh(new THREE.CylinderGeometry(0.035, 0.04, 0.8, 10), turretMat)
    gun.rotation.z = Math.PI / 2
    gun.position.set(1.1, 0.7, sz)
    g.add(gun)
  }
  // Superstructure
  const sup = new THREE.Mesh(new THREE.BoxGeometry(1.0, 0.4, 0.5), deckMat)
  sup.position.set(-0.2, 0.7, 0)
  g.add(sup)
  // Bridge (upper tier)
  const bridge = new THREE.Mesh(new THREE.BoxGeometry(0.6, 0.25, 0.4), deckMat)
  bridge.position.set(-0.1, 1.0, 0)
  g.add(bridge)
  // Bridge windows — red hostile
  const winMat = new THREE.MeshStandardMaterial({
    color: 0xcc2222,
    emissive: 0xff0000,
    emissiveIntensity: 0.9,
    transparent: true,
    opacity: 0.7,
  })
  const win = new THREE.Mesh(new THREE.BoxGeometry(0.5, 0.04, 0.41), winMat)
  win.position.set(-0.1, 1.05, 0)
  g.add(win)
  // Mast
  const mast = new THREE.Mesh(new THREE.CylinderGeometry(0.02, 0.03, 0.7, 6), hullMat)
  mast.position.set(-0.1, 1.45, 0)
  g.add(mast)
  // Aft turret C
  const turretC = new THREE.Mesh(new THREE.CylinderGeometry(0.25, 0.28, 0.2, 16), turretMat)
  turretC.position.set(-1.2, 0.5, 0)
  g.add(turretC)
  for (const sz of [-0.08, 0.08]) {
    const gun = new THREE.Mesh(new THREE.CylinderGeometry(0.035, 0.04, 0.8, 10), turretMat)
    gun.rotation.z = -Math.PI / 2
    gun.position.set(-1.7, 0.55, sz)
    g.add(gun)
  }
  // Smoke stacks
  for (const x of [-0.5, -0.8]) {
    const stack = new THREE.Mesh(new THREE.CylinderGeometry(0.06, 0.08, 0.35, 10), hullMat)
    stack.position.set(x, 1.1, 0)
    g.add(stack)
  }
  return g
}

function buildIcon(key: DomainKey): THREE.Group {
  switch (key) {
    case 'jihad':
      return buildJihadRocket()
    case 'drone':
      return buildQuadcopter()
    case 'aircraft':
      return buildAircraft()
    case 'ground':
      return buildVehicle()
    case 'maritime':
      return buildShip()
  }
}

// ── Scene assembly ────────────────────────────────────────────────────────
function buildScene(width: number, height: number) {
  const r = new THREE.WebGLRenderer({
    canvas: canvasEl.value!,
    antialias: true,
    alpha: true,
    powerPreference: 'high-performance',
  })
  r.setPixelRatio(Math.min(window.devicePixelRatio, 2))
  r.setSize(width, height, false)
  r.setClearColor(0x000000, 0)
  renderer = r

  const s = new THREE.Scene()
  scene = s

  // Cinematic low-angle camera. The look-target is shifted to the right
  // along world-X so the mesa visibly anchors in the right two-thirds of
  // the frame — leaving the left third for the editorial overlay text.
  const c = new THREE.PerspectiveCamera(36, width / height, 0.1, 400)
  c.position.set(18, 8.5, 24)
  c.lookAt(4.5, 1.4, 0)
  camera = c

  // Post-processing: a *selective* bloom — high threshold so only the
  // cyan emissive surfaces (radar panel, dashed mesh, rotor discs) glow,
  // while the topographic contour set stays cool and readable instead of
  // lighting up like a phosphor sheet.
  composer = new EffectComposer(r)
  composer.setSize(width, height)
  composer.addPass(new RenderPass(s, c))
  bloomPass = new UnrealBloomPass(
    new THREE.Vector2(width, height),
    0.45, // strength — restrained so the icons keep their silhouette
    0.55, // radius
    0.85, // threshold — only highlights above ~0.85 luminance bloom
  )
  composer.addPass(bloomPass)
  composer.addPass(new OutputPass())

  // Lighting — cool ambient + sharp key from the upper-right, plus a
  // subtle rim light from below to silhouette the icons against the mesa.
  const hemi = new THREE.HemisphereLight(0x9bd0e6, 0x05101a, 0.55)
  s.add(hemi)
  const key = new THREE.DirectionalLight(0xb8e3f0, 1.1)
  key.position.set(8, 14, 6)
  s.add(key)
  const rim = new THREE.DirectionalLight(0x4fb8d6, 0.35)
  rim.position.set(-6, 4, -8)
  s.add(rim)

  // Terrain — gentle undulating mesa (low-relief topography). The
  // amplitude is deliberately restrained so the contours read as a soft
  // landscape rather than steep mountains, and so vehicles + ships can
  // sit naturally without floating off the surface.
  const field = buildHeightField({
    size: 32,
    resolution: 144,
    amplitude: 2.0,
    octaves: 5,
    baseFrequency: 0.75,
    seed: 20260509,
  })
  const contourPositions = buildContourSet(field, 56)
  const terrainGeom = new THREE.BufferGeometry()
  terrainGeom.setAttribute('position', new THREE.Float32BufferAttribute(contourPositions, 3))
  // Cool, restrained contour colour — sits well below the bloom threshold
  // so a thousand stacked iso-rings don't accumulate into a phosphor sheet.
  const terrainMat = new THREE.LineBasicMaterial({
    color: 0x7fbfcf,
    transparent: true,
    opacity: 0.55,
  })
  const terrain = new THREE.LineSegments(terrainGeom, terrainMat)
  s.add(terrain)

  // Solid terrain mesh — physical depth beneath contour lines
  try {
    const meshData = buildTerrainMeshData(field)
    const solidGeom = new THREE.BufferGeometry()
    solidGeom.setAttribute('position', new THREE.Float32BufferAttribute(meshData.positions, 3))
    solidGeom.setAttribute('normal', new THREE.Float32BufferAttribute(meshData.normals, 3))
    solidGeom.setAttribute('uv', new THREE.Float32BufferAttribute(meshData.uvs, 2))
    solidGeom.setIndex(new THREE.BufferAttribute(meshData.indices, 1))
    const solidMat = new THREE.MeshStandardMaterial({
      color: 0x3d2b1f,
      metalness: 0.05,
      roughness: 0.95,
    })
    // Clip terrain to circular boundary matching the contour grid
    const clipRadius = field.size * 0.42
    const solidTerrain = new THREE.Mesh(solidGeom, solidMat)
    solidTerrain.position.y = -0.02
    s.add(solidTerrain)
    // Circular mask disc at the same level to hide terrain edges
    const maskRing = new THREE.RingGeometry(clipRadius, field.size, 64)
    const maskMat = new THREE.MeshBasicMaterial({ color: 0x000000 })
    const mask = new THREE.Mesh(maskRing, maskMat)
    mask.rotation.x = -Math.PI / 2
    mask.position.y = -0.01
    s.add(mask)

    // Atmospheric rim ring
    const rimRadius = field.size * 0.48
    const rimGeom = new THREE.TorusGeometry(rimRadius, 0.12, 16, 120)
    const rimMat = new THREE.MeshBasicMaterial({
      color: 0x4fb8d6,
      transparent: true,
      opacity: 0.18,
    })
    const rimMesh = new THREE.Mesh(rimGeom, rimMat)
    rimMesh.rotation.x = -Math.PI / 2
    rimMesh.position.y = field.minHeight - 0.3
    s.add(rimMesh)
  } catch (e) {
    console.warn('[MultiDomainHero] terrain mesh:', e)
  }

  // Dark ground plane beneath terrain (background floor)
  const plane = new THREE.Mesh(
    new THREE.PlaneGeometry(field.size * 1.6, field.size * 1.6),
    new THREE.MeshStandardMaterial({
      color: 0x060c10,
      metalness: 0,
      roughness: 1,
    }),
  )
  plane.rotation.x = -Math.PI / 2
  plane.position.y = field.minHeight - 1.0
  s.add(plane)

  // Place icons + capture world anchors. The hero (JIHAD) renders at
  // unit scale; satellite assets render slightly smaller so the missile
  // dominates the silhouette.
  for (const d of DOMAINS) {
    const [ax, az] = d.anchor
    const groundY = sampleHeight(field, ax, az)
    const ay = groundY + d.lift
    domainAnchors[d.key].set(ax, ay, az)

    const icon = buildIcon(d.key)
    icon.position.copy(domainAnchors[d.key])
    // The hero (JIHAD rocket) renders modestly — visible focal point,
    // but not so large that it crowds the rest of the composition.
    icon.scale.setScalar(d.isHero ? 0.5 : 0.78)
    s.add(icon)
  }

  // Connection lines — JIHAD is the hub; every other domain connects to
  // the missile (command/data uplink), and the four terrestrial assets
  // form an outer ring (lateral coordination).
  const ringOrder: DomainKey[] = ['drone', 'aircraft', 'ground', 'maritime']
  const connect = (a: THREE.Vector3, b: THREE.Vector3, opacity = 0.7, dash = 0.45, gap = 0.32) => {
    const geom = new THREE.BufferGeometry().setFromPoints([a, b])
    const mat = new THREE.LineDashedMaterial({
      color: 0x4fb8d6,
      dashSize: dash,
      gapSize: gap,
      transparent: true,
      opacity,
      linewidth: 1,
    })
    const ln = new THREE.Line(geom, mat)
    ln.computeLineDistances()
    s.add(ln)
    dashedMaterials.push(mat)
    connectionGeoms.push(geom)
  }
  // All lines radiate from JIHAD rocket to each target
  const jihadHub = domainAnchors.jihad.clone()
  jihadHub.y += 2.0 // anchor at mid-rocket
  for (const k of ringOrder) {
    connect(jihadHub, domainAnchors[k], 0.75, 0.5, 0.3)
  }
}

// ── Per-frame projection of label anchors to screen pixels ────────────────
const projectionVec = new THREE.Vector3()

function projectLabels(width: number, height: number) {
  if (!camera) return
  const next: Record<DomainKey, { x: number; y: number; visible: boolean }> = {
    jihad: { x: 0, y: 0, visible: false },
    drone: { x: 0, y: 0, visible: false },
    aircraft: { x: 0, y: 0, visible: false },
    ground: { x: 0, y: 0, visible: false },
    maritime: { x: 0, y: 0, visible: false },
  }
  for (const d of DOMAINS) {
    projectionVec.copy(domainAnchors[d.key])
    projectionVec.project(camera)
    // NDC z ∈ [-1, 1] → behind-camera if outside (handles edge frames).
    const visibleHere =
      projectionVec.z >= -1 &&
      projectionVec.z <= 1 &&
      projectionVec.x >= -1.05 &&
      projectionVec.x <= 1.05 &&
      projectionVec.y >= -1.05 &&
      projectionVec.y <= 1.05
    next[d.key] = {
      x: ((projectionVec.x + 1) / 2) * width,
      // NDC y is flipped relative to CSS pixels.
      y: ((1 - projectionVec.y) / 2) * height + 24, // sit slightly below the icon
      visible: visibleHere,
    }
  }
  labelPositions.value = next
}

// ── Animation loop ────────────────────────────────────────────────────────
function tick() {
  raf = requestAnimationFrame(tick)
  if (!renderer || !scene || !camera || !visible) return

  const now = performance.now()
  const dt = (now - lastTime) * 0.001
  lastTime = now

  // Cinematic low-angle orbit — the same off-centre look-target keeps
  // the mesa anchored in the right two-thirds of the frame so the
  // editorial overlay on the left stays clear.
  const t = now * 0.00007
  const radius = 24
  camera.position.x = Math.cos(t) * radius
  camera.position.z = Math.sin(t) * radius * 0.92
  camera.position.y = 7.5 + Math.sin(t * 1.4) * 0.45
  camera.lookAt(4.5, 1.4, 0)

  // Marching dashes: shift LineDashedMaterial dashOffset to imply data
  // flowing along every link in the mesh.
  dashOffset += dt * 0.35
  for (const m of dashedMaterials) {
    ;(m as unknown as { dashOffset?: number }).dashOffset = -dashOffset
  }

  const w = renderer.domElement.clientWidth
  const h = renderer.domElement.clientHeight
  projectLabels(w, h)
  if (composer) {
    composer.render()
  } else {
    renderer.render(scene, camera)
  }
}

// ── Lifecycle + resize handling ──────────────────────────────────────────
let resizeObserver: ResizeObserver | null = null
let intersectionObserver: IntersectionObserver | null = null

function fitToContainer() {
  if (!renderer || !camera) return
  const el = renderer.domElement
  const parent = el.parentElement
  if (!parent) return
  const w = parent.clientWidth
  const h = parent.clientHeight
  if (w === 0 || h === 0) return
  renderer.setSize(w, h, false)
  composer?.setSize(w, h)
  bloomPass?.setSize(w, h)
  camera.aspect = w / h
  camera.updateProjectionMatrix()
}

onMounted(() => {
  if (!canvasEl.value) return
  const parent = canvasEl.value.parentElement!
  const w = parent.clientWidth
  const h = parent.clientHeight
  buildScene(Math.max(1, w), Math.max(1, h))

  resizeObserver = new ResizeObserver(() => fitToContainer())
  resizeObserver.observe(parent)

  intersectionObserver = new IntersectionObserver(
    (entries) => {
      for (const e of entries) {
        visible = e.isIntersecting
      }
    },
    { threshold: 0.05 },
  )
  intersectionObserver.observe(canvasEl.value)

  lastTime = performance.now()
  tick()
})

onBeforeUnmount(() => {
  cancelAnimationFrame(raf)
  resizeObserver?.disconnect()
  intersectionObserver?.disconnect()
  if (scene) {
    scene.traverse((obj) => {
      const mesh = obj as THREE.Mesh & {
        geometry?: THREE.BufferGeometry
        material?: THREE.Material | THREE.Material[]
      }
      if (mesh.geometry) mesh.geometry.dispose()
      const m = mesh.material
      if (Array.isArray(m)) m.forEach((mm) => mm.dispose())
      else if (m) m.dispose()
    })
  }
  composer?.dispose?.()
  bloomPass?.dispose?.()
  renderer?.dispose()
  composer = null
  bloomPass = null
  renderer = null
  scene = null
  camera = null
  dashedMaterials = []
  connectionGeoms = []
})
</script>

<template>
  <div class="multi-domain-stage">
    <canvas
      ref="canvasEl"
      class="multi-domain-canvas"
    />
    <div class="multi-domain-overlay">
      <div
        v-for="entry in labelsList"
        :key="entry.key"
        class="domain-pill"
        :class="{ 'domain-pill--visible': entry.pos.visible }"
        :style="{ transform: `translate(${entry.pos.x}px, ${entry.pos.y}px)` }"
      >
        <span class="domain-pill__dot" />
        <span class="domain-pill__label">{{ entry.label }}</span>
      </div>
    </div>
  </div>
</template>

<style scoped>
.multi-domain-stage {
  position: relative;
  width: 100%;
  height: 100%;
  min-height: 420px;
  isolation: isolate;
}

.multi-domain-canvas {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  display: block;
}

.multi-domain-overlay {
  position: absolute;
  inset: 0;
  pointer-events: none;
}

.domain-pill {
  position: absolute;
  top: 0;
  left: 0;
  /* center the pill on its anchor point */
  margin: -12px 0 0 -54px;
  display: inline-flex;
  align-items: center;
  gap: 0.45rem;
  padding: 0.34rem 0.7rem;
  border-radius: 0.4rem;
  font-family: 'JetBrains Mono', 'IBM Plex Mono', ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.6rem;
  letter-spacing: 0.18em;
  text-transform:;
  color: #c5e6f2;
  background: rgba(8, 16, 22, 0.78);
  border: 1px solid rgba(79, 184, 214, 0.55);
  box-shadow:
    0 0 0 1px rgba(79, 184, 214, 0.08) inset,
    0 8px 24px rgba(2, 8, 14, 0.45);
  backdrop-filter: blur(6px);
  opacity: 0;
  transition: opacity 220ms cubic-bezier(0.16, 1, 0.3, 1);
  white-space: nowrap;
}

.domain-pill--visible {
  opacity: 1;
}

.domain-pill__dot {
  width: 0.5rem;
  height: 0.5rem;
  border-radius: 999px;
  background: linear-gradient(135deg, #4fb8d6, #7ac9df);
  box-shadow:
    0 0 0 2px rgba(79, 184, 214, 0.18),
    0 0 12px rgba(79, 184, 214, 0.55);
}

.domain-pill__label {
  font-weight: 500;
}
</style>
