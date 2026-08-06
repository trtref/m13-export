// SPDX-License-Identifier: Apache-2.0
// web/src/lib/three/worldEnvironment.ts
//
// J-CINEMA-WORLD — a realistic outdoor world for the Cinema replay: a graded
// SKY dome, a GROUND plane (+ a faint reference grid), and natural lighting
// (a sun + a sky/ground hemisphere). Before this, the cinematic scene was a
// dark "space" backdrop (FogExp2 0x060708 + a starfield) with no ground and no
// horizon — the operator could not tell up from down or where the launch point
// sat. This gives a clear horizon (sky above, ground below) so the flight reads
// like a real launch.
//
// The fallback terrain is procedural so CI remains deterministic/offline. In
// browser Cinema, the ground can also be painted from real launch-site satellite
// imagery; if tiles are unavailable, the procedural fallback stays visible.
//
// Units are scene units (= metres at 1:1, but the Cinema applies an adaptive
// apogee scale). The dome + ground are sized large so they enclose the framed
// flight at any scale; `fog` (set by the caller) fades the ground edge into the
// horizon haze so the plane's rim is never visible.

import * as THREE from 'three'

// Synthetic roads are distant scale cues, not launch-pad assets.
export const SURFACE_CUE_LAUNCH_ORIGIN_CLEAR_RADIUS = 36

export interface WorldEnvironmentOptions {
  /** Ground launch world or airborne carrier world with no terrain plane. */
  presentation?: 'ground' | 'airborne'
  /** Ground albedo (earth/grass/desert). */
  groundColor?: number
  /** Sky colour at the horizon (also a good fog colour). */
  horizonColor?: number
  /** Sky colour straight overhead. */
  zenithColor?: number
  /** Sun (key light) colour. */
  sunColor?: number
  /** Sun direction (will be normalised). Higher Y = higher sun. */
  sunDirection?: THREE.Vector3
  /** Sun intensity. */
  sunIntensity?: number
  /** Hemisphere (sky↔ground ambient) intensity. */
  hemiIntensity?: number
  /** Ground disc radius (scene units). */
  groundRadius?: number
  /** Sky dome radius (scene units). Must be < camera.far. */
  skyRadius?: number
  /** Faint reference grid on the ground (helps read scale + motion). */
  showGrid?: boolean
  /** Procedural cloud banks on the sky dome. */
  showClouds?: boolean
  /** Procedural roads/trees/ridges used as distant scale cues. */
  showSurfaceCues?: boolean
  /** Number of cloud banks distributed around the horizon. */
  cloudBanks?: number
  /** Deterministic seed for the procedural cloud layout. */
  cloudSeed?: number
  /** Nominal cloud altitude above the ground plane (scene units). */
  cloudAltitude?: number
  /**
   * Optional real-world ground imagery centered on the authored launch site.
   * When unavailable/offline, the deterministic procedural terrain stays visible.
   */
  groundImagery?: GroundImageryOptions | null
  /**
   * J-CINEMA-REALISM.1 — sun shadow-map resolution (px). 0 (default)
   * keeps the legacy shadow-free behaviour; a positive value turns the
   * sun into a shadow-casting light with an orthographic frustum sized
   * to frame the liftoff area, and the ground receives the contact
   * shadow. The caller must also enable `renderer.shadowMap`.
   */
  shadowMapSize?: number
}

export interface GroundImageryOptions {
  latDeg: number
  lonDeg: number
  zoom?: number
  tileSpan?: number
}

export interface BuiltWorldEnvironment {
  /** Add this to the scene root. */
  group: THREE.Group
  /** The sun light, exposed so the caller can re-aim it from weather/time. */
  sun: THREE.DirectionalLight
  /** The horizon colour, so the caller can match `scene.fog` + clear colour. */
  horizonColor: THREE.Color
  /**
   * J-CINEMA-REALISM.2 — the resolved zenith + ground colours, exposed so the
   * caller can build a matching procedural sky IBL (`buildSkyEnvironment`) whose
   * reflections agree with the visible dome.
   */
  zenithColor: THREE.Color
  groundColor: THREE.Color
  /** Free all geometries/materials this builder owns. */
  dispose(): void
}

/**
 * Build a sky + ground + lighting world. The caller should set
 * `scene.fog`/clear colour to `horizonColor` so the ground edge dissolves into
 * the sky at the horizon.
 */
export function buildWorldEnvironment(
  opts: WorldEnvironmentOptions = {},
): BuiltWorldEnvironment {
  const presentation = opts.presentation ?? 'ground'
  const groundColor = opts.groundColor ?? 0x667344 // readable grass/field terrain
  const horizonColor = opts.horizonColor ?? 0xc9e4f2 // bright daytime haze
  const zenithColor = opts.zenithColor ?? 0x58b7ed // clear upper sky
  const sunColor = opts.sunColor ?? 0xfff2da
  const sunDir = (opts.sunDirection ?? new THREE.Vector3(0.45, 0.85, 0.35))
    .clone()
    .normalize()
  const sunIntensity = opts.sunIntensity ?? 2.4
  const hemiIntensity = opts.hemiIntensity ?? 0.92
  const groundImagery = opts.groundImagery ?? null
  const groundRadius = opts.groundRadius ?? (groundImagery ? 1100 : 600)
  const skyRadius = opts.skyRadius ?? 1000
  const showGrid =
    presentation === 'ground' && (opts.showGrid ?? groundImagery === null)
  const showClouds = opts.showClouds ?? groundImagery === null
  const showSurfaceCues =
    presentation === 'ground' &&
    (opts.showSurfaceCues ?? groundImagery === null)
  const cloudBanks = opts.cloudBanks ?? 9
  const cloudSeed = opts.cloudSeed ?? 0xc10d
  const cloudAltitude = opts.cloudAltitude ?? 118
  const shadowMapSize = opts.shadowMapSize ?? 0

  const group = new THREE.Group()
  group.name = 'world-environment'

  const disposers: Array<() => void> = []

  // ── Sky dome — vertical gradient via per-vertex colour, rendered from the
  //    inside (BackSide), unlit + fog-exempt so it stays a clean sky. ───────
  const skyGeo = new THREE.SphereGeometry(skyRadius, 32, 18)
  const pos = skyGeo.attributes.position
  const skyColors = new Float32Array(pos.count * 3)
  const cZen = new THREE.Color(zenithColor)
  const cHor = new THREE.Color(horizonColor)
  const tmp = new THREE.Color()
  for (let i = 0; i < pos.count; i += 1) {
    // y/radius ∈ [-1, 1]; bias so the horizon band sits a touch below eye level.
    const h = THREE.MathUtils.clamp((pos.getY(i) / skyRadius + 0.04) / 1.04, 0, 1)
    tmp.copy(cHor).lerp(cZen, Math.pow(h, 0.55))
    skyColors[i * 3] = tmp.r
    skyColors[i * 3 + 1] = tmp.g
    skyColors[i * 3 + 2] = tmp.b
  }
  skyGeo.setAttribute('color', new THREE.BufferAttribute(skyColors, 3))
  const skyMat = new THREE.MeshBasicMaterial({
    vertexColors: true,
    side: THREE.BackSide,
    fog: false,
    depthWrite: false,
  })
  const sky = new THREE.Mesh(skyGeo, skyMat)
  sky.name = 'sky-dome'
  group.add(sky)
  disposers.push(() => {
    skyGeo.dispose()
    skyMat.dispose()
  })

  // ── Ground — a large disc at y=0 (launch altitude). Its rim fades into the
  //    caller's horizon fog, so it reads as terrain to the horizon. ─────────
  const groundGeo =
    presentation === 'ground'
      ? new THREE.PlaneGeometry(
          groundRadius * 2,
          groundRadius * 2,
          160,
          160,
        )
      : null
  if (groundGeo) applyGroundTerrainDetail(groundGeo, groundRadius, groundColor)
  // J-CINEMA-REALISM.1 — break up the flat single-colour disc with procedural
  // field-scale texture (no external asset, so CI stays deterministic +
  // offline). The texture is neutral; per-vertex colour remains the terrain
  // palette source of truth. Absent a 2D canvas (jsdom/CI), vertex colours still
  // provide a readable field mosaic.
  const groundTexture = groundGeo ? buildGroundDetailTexture(groundImagery) : null
  if (groundTexture) {
    groundTexture.wrapS = groundTexture.wrapT = THREE.RepeatWrapping
    const repeat = groundImagery ? 1 : groundRadius / 88
    groundTexture.repeat.set(repeat, repeat)
    groundTexture.anisotropy = groundImagery ? 12 : 4
    groundTexture.magFilter = THREE.LinearFilter
    groundTexture.minFilter = groundImagery
      ? THREE.LinearFilter
      : THREE.LinearMipmapLinearFilter
    groundTexture.generateMipmaps = groundImagery === null
    disposers.push(() => groundTexture.dispose())
  }
  // J-CINEMA-GROUND-WHITE-FIX — in imagery mode `vertexColors` is off (so the
  // photo isn't double-tinted). The base colour was `0xffffff`, which meant
  // that if the ESRI satellite tiles failed to load (offline / CORS / slow),
  // the near-white procedural speckle showed through unmodulated → the ground
  // read as a solid white slab beneath the rocket. Using `groundColor` as the
  // material base gives the fallback texture a grass tint (`0x667344` by
  // default), and once real tiles paint into the canvas they still show
  // through with only a mild terrain tint. Procedural mode keeps `0xffffff`
  // + `vertexColors: true` so its multi-tone terrain palette is preserved.
  if (groundGeo) {
    const groundMat = new THREE.MeshStandardMaterial({
      color: groundImagery === null ? 0xffffff : groundColor,
      map: groundTexture,
      vertexColors: groundImagery === null,
      roughness: 0.98,
      metalness: 0.0,
    })
    const ground = new THREE.Mesh(groundGeo, groundMat)
    ground.name = 'ground'
    ground.rotation.x = -Math.PI / 2 // lie flat on XZ, normal = +Y (up)
    ground.position.y = 0
    ground.receiveShadow = true
    group.add(ground)
    disposers.push(() => {
      groundGeo.dispose()
      groundMat.dispose()
    })
  }

  // ── Reference grid — faint, helps the eye read scale + horizontal motion. ─
  if (showGrid) {
    const grid = new THREE.GridHelper(
      groundRadius * 2,
      96,
      0x3c4636,
      0x333d2f,
    )
    grid.name = 'ground-grid'
    grid.position.y = 0.01 // avoid z-fighting with the ground disc
    const gridMat = grid.material as THREE.Material
    gridMat.transparent = true
    gridMat.opacity = 0.08
    group.add(grid)
    disposers.push(() => {
      grid.geometry.dispose()
      gridMat.dispose()
    })
  }

  if (showSurfaceCues && groundImagery === null) {
    const surfaceCues = makeSurfaceCues(groundRadius)
    group.add(surfaceCues.group)
    disposers.push(surfaceCues.dispose)
  }

  // ── Cloud layer — deterministic, asset-free, and deliberately soft. ──────
  // S9 scene-assets slice: the Cinema world now has a visible upper atmosphere
  // instead of a perfectly clean gradient dome. These are low-opacity cloud
  // cards made from overlapping ellipses, mounted inside the sky dome and
  // facing toward the launch area. They never affect physics or collision; they
  // are just world set dressing and are disposed with the rest of the world.
  if (showClouds && cloudBanks > 0) {
    const clouds = makeCloudLayer({
      banks: cloudBanks,
      seed: cloudSeed,
      altitude: cloudAltitude,
      skyRadius,
    })
    group.add(clouds.group)
    disposers.push(clouds.dispose)
  }

  // ── Lighting — a warm sun + a sky/ground hemisphere for natural fill. ─────
  const sun = new THREE.DirectionalLight(sunColor, sunIntensity)
  sun.name = 'sun'
  sun.position.copy(sunDir).multiplyScalar(120)
  // J-CINEMA-REALISM.1 — dynamic contact shadow under the rocket/launcher.
  // The orthographic frustum frames the liftoff zone around the pad (origin);
  // once the rocket is high there is no ground contact to shadow anyway, so a
  // modest ±80-unit box keeps the shadow texels dense where it matters. The
  // bias pair fights shadow acne on the near-flat ground without detaching the
  // contact (peter-panning).
  if (shadowMapSize > 0) {
    sun.castShadow = true
    sun.shadow.mapSize.set(shadowMapSize, shadowMapSize)
    const cam = sun.shadow.camera
    cam.left = -80
    cam.right = 80
    cam.top = 80
    cam.bottom = -80
    cam.near = 0.5
    cam.far = 400
    cam.updateProjectionMatrix()
    sun.shadow.bias = -0.0004
    sun.shadow.normalBias = 0.04
  }
  group.add(sun)

  const hemi = new THREE.HemisphereLight(horizonColor, groundColor, hemiIntensity)
  hemi.name = 'sky-hemisphere'
  group.add(hemi)

  return {
    group,
    sun,
    horizonColor: cHor.clone(),
    zenithColor: new THREE.Color(zenithColor),
    groundColor: new THREE.Color(groundColor),
    dispose() {
      for (const d of disposers) d()
    },
  }
}

function applyGroundTerrainDetail(
  geometry: THREE.BufferGeometry,
  groundRadius: number,
  baseColorHex: number,
): void {
  const pos = geometry.getAttribute('position') as THREE.BufferAttribute
  const colors = new Float32Array(pos.count * 3)
  const base = new THREE.Color(baseColorHex)
  const grass = new THREE.Color(0x66784a)
  const hay = new THREE.Color(0xa39d60)
  const scrub = new THREE.Color(0x465b34)
  const soil = new THREE.Color(0x2b3326)
  const horizonDustColor = new THREE.Color(0x6d765e)
  const tmp = new THREE.Color()

  for (let i = 0; i < pos.count; i += 1) {
    const x = pos.getX(i)
    const y = pos.getY(i)
    const r = Math.hypot(x, y)
    const rn = groundRadius > 0 ? Math.min(1, r / groundRadius) : 0
    const reliefFade = smoothstep(0.05, 0.26, rn) * (1 - smoothstep(0.82, 1.0, rn))
    const coarse =
      Math.sin(x * 0.018 + 1.7) * 0.55 +
      Math.sin(y * 0.014 - 0.4) * 0.45 +
      Math.sin((x + y) * 0.021) * 0.35
    const cell = terrainHash(Math.floor(x / 18), Math.floor(y / 18)) - 0.5
    const fieldCell = terrainHash(
      Math.floor((x + y * 0.23) / 42),
      Math.floor((y - x * 0.17) / 38),
    )
    const fieldRows = Math.sin(x * 0.12 + y * 0.055 + fieldCell * Math.PI * 2)
    const detail = coarse * 0.42 + cell * 0.44 + fieldRows * 0.16

    const elevation = detail * 0.16 * reliefFade
    pos.setZ(i, elevation)

    tmp.copy(base)
    if (fieldCell > 0.68) {
      tmp.lerp(hay, 0.34 + Math.max(0, fieldRows) * 0.10)
    } else if (detail > 0.25) {
      tmp.lerp(grass, Math.min(0.42, detail * 0.32))
    } else if (detail < -0.25) {
      tmp.lerp(soil, Math.min(0.38, Math.abs(detail) * 0.30))
    } else {
      tmp.lerp(scrub, 0.16 + Math.abs(detail) * 0.12)
    }
    const horizonDust = smoothstep(0.70, 1.0, rn) * 0.18
    tmp.lerp(horizonDustColor, horizonDust)
    colors[i * 3] = tmp.r
    colors[i * 3 + 1] = tmp.g
    colors[i * 3 + 2] = tmp.b
  }

  pos.needsUpdate = true
  geometry.setAttribute('color', new THREE.BufferAttribute(colors, 3))
  geometry.computeVertexNormals()
}

function smoothstep(edge0: number, edge1: number, x: number): number {
  if (edge0 === edge1) return x >= edge1 ? 1 : 0
  const t = THREE.MathUtils.clamp((x - edge0) / (edge1 - edge0), 0, 1)
  return t * t * (3 - 2 * t)
}

function terrainHash(x: number, y: number): number {
  let h = (x * 374761393 + y * 668265263) & 0xffffffff
  h = (h ^ (h >> 13)) * 1274126177
  return ((h ^ (h >> 16)) & 0xffff) / 0xffff
}

function makeSurfaceCues(groundRadius: number): { group: THREE.Group; dispose: () => void } {
  const group = new THREE.Group()
  group.name = 'surface-cues'
  const disposers: Array<() => void> = []

  const roads = makeRoadNetwork(groundRadius)
  group.add(roads.group)
  disposers.push(roads.dispose)

  const trees = makeTreeField(groundRadius)
  group.add(trees.group)
  disposers.push(trees.dispose)

  const ridges = makeDistantRidges(groundRadius)
  group.add(ridges.group)
  disposers.push(ridges.dispose)

  return {
    group,
    dispose() {
      for (const dispose of disposers) dispose()
    },
  }
}

function makeRoadNetwork(groundRadius: number): { group: THREE.Group; dispose: () => void } {
  const group = new THREE.Group()
  group.name = 'road-network'
  const roadMat = new THREE.MeshStandardMaterial({
    color: 0xcac29c,
    transparent: true,
    opacity: 0.82,
    roughness: 1,
    metalness: 0,
    depthWrite: false,
  })
  const serviceMat = new THREE.MeshStandardMaterial({
    color: 0x9f956e,
    transparent: true,
    opacity: 0.55,
    roughness: 1,
    metalness: 0,
    depthWrite: false,
  })
  const mainRoad = sampleGroundCurve([
    new THREE.Vector2(-groundRadius * 0.64, groundRadius * 0.50),
    new THREE.Vector2(-groundRadius * 0.36, groundRadius * 0.25),
    new THREE.Vector2(-groundRadius * 0.08, groundRadius * 0.05),
    new THREE.Vector2(groundRadius * 0.22, -groundRadius * 0.13),
    new THREE.Vector2(groundRadius * 0.64, -groundRadius * 0.38),
  ])
  const serviceRoad = sampleGroundCurve([
    new THREE.Vector2(-groundRadius * 0.50, -groundRadius * 0.22),
    new THREE.Vector2(-groundRadius * 0.18, -groundRadius * 0.12),
    new THREE.Vector2(groundRadius * 0.10, groundRadius * 0.02),
    new THREE.Vector2(groundRadius * 0.48, groundRadius * 0.20),
  ])
  group.add(makeGroundRibbon('road-ribbon-main', mainRoad, 5.2, roadMat, 0.09))
  group.add(makeGroundRibbon('road-ribbon-service', serviceRoad, 2.2, serviceMat, 0.092))

  return {
    group,
    dispose() {
      disposeObjectTree(group)
    },
  }
}

function sampleGroundCurve(points: THREE.Vector2[]): THREE.Vector2[] {
  const curve = new THREE.CatmullRomCurve3(points.map((p) => new THREE.Vector3(p.x, 0, p.y)))
  return curve.getPoints(Math.max(12, points.length * 8)).map((p) => new THREE.Vector2(p.x, p.z))
}

function makeGroundRibbon(
  name: string,
  points: THREE.Vector2[],
  width: number,
  material: THREE.Material,
  y: number,
): THREE.Group {
  const group = new THREE.Group()
  group.name = name
  for (let i = 0; i < points.length - 1; i += 1) {
    const a = points[i]
    const b = points[i + 1]
    const dx = b.x - a.x
    const dz = b.y - a.y
    const len = Math.hypot(dx, dz)
    if (len <= 1e-6) continue
    if (
      distanceFromOriginToSegment(a, b) <=
      SURFACE_CUE_LAUNCH_ORIGIN_CLEAR_RADIUS + width * 0.5
    ) {
      continue
    }
    const nx = -dz / len
    const nz = dx / len
    const half = width * 0.5
    const geometry = new THREE.BufferGeometry()
    geometry.setAttribute(
      'position',
      new THREE.Float32BufferAttribute([
        a.x + nx * half, y, a.y + nz * half,
        a.x - nx * half, y, a.y - nz * half,
        b.x - nx * half, y, b.y - nz * half,
        b.x + nx * half, y, b.y + nz * half,
      ], 3),
    )
    geometry.setIndex([0, 1, 2, 0, 2, 3])
    geometry.computeVertexNormals()
    const segment = new THREE.Mesh(geometry, material)
    segment.name = `${name}-segment`
    group.add(segment)
  }
  return group
}

function distanceFromOriginToSegment(a: THREE.Vector2, b: THREE.Vector2): number {
  const abx = b.x - a.x
  const abz = b.y - a.y
  const lenSq = abx * abx + abz * abz
  if (lenSq <= 1e-12) return Math.hypot(a.x, a.y)
  const t = Math.max(0, Math.min(1, -(a.x * abx + a.y * abz) / lenSq))
  return Math.hypot(a.x + abx * t, a.y + abz * t)
}

function makeTreeField(groundRadius: number): { group: THREE.Group; dispose: () => void } {
  const group = new THREE.Group()
  group.name = 'tree-field'
  const rand = mulberry32(0x7e33f1)
  const count = 150
  const trunkGeo = new THREE.CylinderGeometry(0.10, 0.16, 1.4, 5)
  const canopyGeo = new THREE.ConeGeometry(0.78, 2.2, 7)
  const trunkMat = new THREE.MeshStandardMaterial({ color: 0x5b452d, roughness: 1 })
  const canopyMat = new THREE.MeshStandardMaterial({ color: 0x355d35, roughness: 0.92 })
  const trunks = new THREE.InstancedMesh(trunkGeo, trunkMat, count)
  const canopies = new THREE.InstancedMesh(canopyGeo, canopyMat, count)
  trunks.name = 'tree-trunks'
  canopies.name = 'tree-canopies'

  const matrix = new THREE.Matrix4()
  const position = new THREE.Vector3()
  const quaternion = new THREE.Quaternion()
  const scale = new THREE.Vector3()
  const euler = new THREE.Euler()
  for (let i = 0; i < count; i += 1) {
    const cluster = Math.floor(i / 9)
    const clusterAngle = cluster * 1.742 + rand() * 0.22
    const clusterRadius = groundRadius * (0.24 + rand() * 0.58)
    const offset = (rand() - 0.5) * groundRadius * 0.12
    const spread = (rand() - 0.5) * groundRadius * 0.10
    const x = Math.cos(clusterAngle) * clusterRadius + Math.cos(clusterAngle + Math.PI / 2) * offset
    const z = Math.sin(clusterAngle) * clusterRadius + Math.sin(clusterAngle + Math.PI / 2) * spread
    const treeScale = 0.85 + rand() * 1.55

    euler.set(0, rand() * Math.PI * 2, 0)
    quaternion.setFromEuler(euler)
    scale.set(treeScale * 0.85, treeScale, treeScale * 0.85)
    position.set(x, 0.72 * treeScale, z)
    matrix.compose(position, quaternion, scale)
    trunks.setMatrixAt(i, matrix)

    position.set(x, 2.18 * treeScale, z)
    matrix.compose(position, quaternion, scale)
    canopies.setMatrixAt(i, matrix)
  }
  trunks.instanceMatrix.needsUpdate = true
  canopies.instanceMatrix.needsUpdate = true
  trunks.castShadow = true
  canopies.castShadow = true
  group.add(trunks, canopies)

  return {
    group,
    dispose() {
      trunkGeo.dispose()
      canopyGeo.dispose()
      trunkMat.dispose()
      canopyMat.dispose()
    },
  }
}

function makeDistantRidges(groundRadius: number): { group: THREE.Group; dispose: () => void } {
  const group = new THREE.Group()
  group.name = 'distant-ridges'
  const material = new THREE.MeshBasicMaterial({
    color: 0x879b91,
    transparent: true,
    opacity: 0.34,
    depthWrite: false,
    side: THREE.DoubleSide,
    fog: true,
  })

  const north = makeRidgeBand('distant-ridge-layer', groundRadius, -groundRadius * 0.78, 0, material)
  group.add(north)
  const east = makeRidgeBand(
    'distant-ridge-layer',
    groundRadius,
    -groundRadius * 0.78,
    Math.PI / 2,
    material,
  )
  group.add(east)

  return {
    group,
    dispose() {
      disposeObjectTree(group)
    },
  }
}

function makeRidgeBand(
  name: string,
  groundRadius: number,
  z: number,
  yaw: number,
  material: THREE.Material,
): THREE.Mesh {
  const samples = 72
  const positions: number[] = []
  const indices: number[] = []
  for (let i = 0; i <= samples; i += 1) {
    const u = i / samples
    const x = (u - 0.5) * groundRadius * 1.9
    const height =
      5 +
      Math.sin(u * Math.PI * 3.1) * 5 +
      Math.sin(u * Math.PI * 9.4 + 0.7) * 2.8 +
      Math.pow(Math.sin(u * Math.PI), 2) * 18
    positions.push(x, 0.03, z, x, Math.max(1.2, height), z)
    if (i < samples) {
      const a = i * 2
      indices.push(a, a + 1, a + 3, a, a + 3, a + 2)
    }
  }
  const geometry = new THREE.BufferGeometry()
  geometry.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3))
  geometry.setIndex(indices)
  geometry.computeVertexNormals()
  const mesh = new THREE.Mesh(geometry, material)
  mesh.name = name
  mesh.rotation.y = yaw
  return mesh
}

function disposeObjectTree(root: THREE.Object3D): void {
  root.traverse((obj) => {
    const mesh = obj as THREE.Mesh
    if (!mesh.isMesh) return
    mesh.geometry?.dispose()
    const material = mesh.material
    if (Array.isArray(material)) {
      for (const m of material) m.dispose()
    } else {
      material?.dispose()
    }
  })
}

interface CloudLayerOptions {
  banks: number
  seed: number
  altitude: number
  skyRadius: number
}

function makeCloudLayer(opts: CloudLayerOptions): { group: THREE.Group; dispose: () => void } {
  const group = new THREE.Group()
  group.name = 'cloud-layer'

  const rand = mulberry32(opts.seed)
  const cloudGeo = new THREE.CircleGeometry(1, 28)
  const cloudMat = new THREE.MeshBasicMaterial({
    color: 0xf2f7ff,
    transparent: true,
    opacity: 0.16,
    depthWrite: false,
    fog: false,
    side: THREE.DoubleSide,
  })

  const tmpTarget = new THREE.Vector3()
  const banks = Math.max(0, Math.floor(opts.banks))
  const horizonRadius = opts.skyRadius * 0.58
  for (let b = 0; b < banks; b += 1) {
    const baseAngle = (b / banks) * Math.PI * 2 + (rand() - 0.5) * 0.32
    const distance = horizonRadius * (0.76 + rand() * 0.28)
    const y = opts.altitude * (0.72 + rand() * 0.7)
    const bank = new THREE.Group()
    bank.name = 'cloud-bank'
    bank.position.set(Math.cos(baseAngle) * distance, y, Math.sin(baseAngle) * distance)
    tmpTarget.set(0, y * 0.42, 0)
    bank.lookAt(tmpTarget)

    const puffCount = 5 + Math.floor(rand() * 4)
    for (let p = 0; p < puffCount; p += 1) {
      const puff = new THREE.Mesh(cloudGeo, cloudMat)
      puff.name = 'cloud-puff'
      const lateral = (p - (puffCount - 1) / 2) * (34 + rand() * 22)
      const vertical = (rand() - 0.5) * 18
      puff.position.set(lateral, vertical, 0)
      puff.rotation.z = (rand() - 0.5) * 0.18
      puff.scale.set(34 + rand() * 54, 10 + rand() * 18, 1)
      bank.add(puff)
    }
    group.add(bank)
  }

  return {
    group,
    dispose() {
      cloudGeo.dispose()
      cloudMat.dispose()
    },
  }
}

function mulberry32(seed: number): () => number {
  let t = seed >>> 0
  return () => {
    t += 0x6d2b79f5
    let x = t
    x = Math.imul(x ^ (x >>> 15), x | 1)
    x ^= x + Math.imul(x ^ (x >>> 7), x | 61)
    return ((x ^ (x >>> 14)) >>> 0) / 4294967296
  }
}

/**
 * J-CINEMA-REALISM.1 — build a small tiled mottled-terrain albedo texture
 * procedurally on a 2D canvas. Deterministic value-noise (no Math.random, so
 * the look is stable across reloads + CI) layered at two frequencies. It is a
 * neutral detail map so the per-vertex terrain palette remains the colour
 * source of truth. Returns `null` when no 2D canvas is available (jsdom),
 * letting the caller fall back to vertex colours only.
 */
function buildGroundDetailTexture(groundImagery: GroundImageryOptions | null): THREE.CanvasTexture | null {
  if (typeof document === 'undefined') return null
  const size = groundImagery ? 2048 : 512
  const canvas = document.createElement('canvas')
  canvas.width = size
  canvas.height = size
  const ctx = canvas.getContext('2d')
  if (!ctx) return null

  const img = ctx.createImageData(size, size)
  // Deterministic hash-noise — a cheap integer hash gives a stable speckle
  // without Math.random (banned in some hosts + non-deterministic for CI).
  const hash = (x: number, y: number): number => {
    let h = (x * 374761393 + y * 668265263) & 0xffffffff
    h = (h ^ (h >> 13)) * 1274126177
    return ((h ^ (h >> 16)) & 0xffff) / 0xffff
  }
  for (let y = 0; y < size; y += 1) {
    for (let x = 0; x < size; x += 1) {
      // Two octaves: coarse patches + fine grain.
      const coarse = hash(Math.floor(x / 16), Math.floor(y / 16))
      const fine = hash(x, y)
      const field = hash(Math.floor((x + y * 0.18) / 34), Math.floor((y - x * 0.11) / 28))
      const rows = 0.5 + 0.5 * Math.sin(x * 0.16 + y * 0.04 + field * Math.PI * 2)
      const n = 0.58 * coarse + 0.22 * fine + 0.20 * rows
      // Field-scale neutral brightness wobble over the vertex colours.
      const k = 0.78 + n * 0.34
      const i = (y * size + x) * 4
      img.data[i] = Math.min(255, 255 * k)
      img.data[i + 1] = Math.min(255, 255 * k)
      img.data[i + 2] = Math.min(255, 255 * k)
      img.data[i + 3] = 255
    }
  }
  ctx.putImageData(img, 0, 0)
  const tex = new THREE.CanvasTexture(canvas)
  tex.colorSpace = THREE.SRGBColorSpace
  if (groundImagery && typeof Image !== 'undefined') {
    void paintGroundImagery(ctx, size, groundImagery)
      .then((painted) => {
        if (painted) tex.needsUpdate = true
      })
      .catch((err: unknown) => {
        console.warn('[worldEnvironment] ground imagery unavailable:', err)
      })
  }
  return tex
}

const DEFAULT_GROUND_IMAGERY_ZOOM = 17
const DEFAULT_GROUND_IMAGERY_TILE_SPAN = 7
const WEB_MERCATOR_MAX_LAT_DEG = 85.05112878

export function webMercatorTileFraction(
  latDeg: number,
  lonDeg: number,
  zoom: number,
): { x: number; y: number } {
  const z = Math.max(0, Math.min(22, Math.floor(zoom)))
  const n = 2 ** z
  const lat = THREE.MathUtils.clamp(latDeg, -WEB_MERCATOR_MAX_LAT_DEG, WEB_MERCATOR_MAX_LAT_DEG)
  const lon = ((((lonDeg + 180) % 360) + 360) % 360) - 180
  const latRad = THREE.MathUtils.degToRad(lat)
  return {
    x: ((lon + 180) / 360) * n,
    y: ((1 - Math.log(Math.tan(latRad) + 1 / Math.cos(latRad)) / Math.PI) / 2) * n,
  }
}

export function esriWorldImageryTileUrl(zoom: number, x: number, y: number): string {
  const z = Math.max(0, Math.min(22, Math.floor(zoom)))
  const n = 2 ** z
  const wrappedX = ((Math.floor(x) % n) + n) % n
  const clampedY = THREE.MathUtils.clamp(Math.floor(y), 0, n - 1)
  return `https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/${z}/${clampedY}/${wrappedX}`
}

async function paintGroundImagery(
  ctx: CanvasRenderingContext2D,
  size: number,
  imagery: GroundImageryOptions,
): Promise<boolean> {
  if (
    !Number.isFinite(imagery.latDeg) ||
    !Number.isFinite(imagery.lonDeg)
  ) {
    return false
  }
  const zoom = imagery.zoom ?? DEFAULT_GROUND_IMAGERY_ZOOM
  const span = Math.max(3, Math.min(7, Math.floor(imagery.tileSpan ?? DEFAULT_GROUND_IMAGERY_TILE_SPAN)))
  const center = webMercatorTileFraction(imagery.latDeg, imagery.lonDeg, zoom)
  const tilePx = size / span
  const left = center.x - span / 2
  const top = center.y - span / 2
  const firstX = Math.floor(left)
  const firstY = Math.floor(top)
  const lastX = Math.ceil(left + span)
  const lastY = Math.ceil(top + span)
  const jobs: Array<Promise<{ img: HTMLImageElement; dx: number; dy: number } | null>> = []

  for (let ty = firstY; ty < lastY; ty += 1) {
    for (let tx = firstX; tx < lastX; tx += 1) {
      const dx = (tx - left) * tilePx
      const dy = (ty - top) * tilePx
      jobs.push(
        loadTileImage(esriWorldImageryTileUrl(zoom, tx, ty))
          .then((img) => ({ img, dx, dy }))
          .catch(() => null),
      )
    }
  }
  const loaded = await Promise.all(jobs)
  let painted = false
  for (const tile of loaded) {
    if (!tile) continue
    ctx.drawImage(tile.img, tile.dx, tile.dy, tilePx, tilePx)
    painted = true
  }
  return painted
}

function loadTileImage(url: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image()
    img.crossOrigin = 'anonymous'
    img.decoding = 'async'
    img.onload = () => resolve(img)
    img.onerror = () => reject(new Error(`tile failed: ${url}`))
    img.src = url
  })
}
