// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 5B -- Page44 delegates the cinematic shell to PreviewCinematic.

import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import { describe, expect, it } from 'vitest'

const SRC = readFileSync(resolve(__dirname, '../Page44Cinema.vue'), 'utf-8')

function stripComments(src: string): string {
  return src
    .replace(/^\s*\/\/.*$/gmu, '')
    .replace(/\/\*[\s\S]*?\*\//gu, '')
    .replace(/<!--[\s\S]*?-->/gu, '')
}

describe('Page44Cinema.vue -- J-PMV PreviewCinematic shell bridge', () => {
  it('imports and mounts PreviewCinematic as the Stage 4 cinematic shell', () => {
    expect(SRC).toMatch(/import PreviewCinematic from ["']@\/components\/preview\/PreviewCinematic\.vue["']/u)
    expect(SRC).toMatch(/<PreviewCinematic[\s\S]*?ref="cinematicRef"/u)
    expect(SRC).toMatch(/<PreviewCinematic[\s\S]*?:theater="theater"/u)
    expect(SRC).toMatch(/<PreviewCinematic[\s\S]*?:expand-label="t\('cinemaBody\.expand'\)"/u)
    expect(SRC).toMatch(/<PreviewCinematic[\s\S]*?:collapse-label="t\('cinemaBody\.collapse'\)"/u)
    expect(SRC).toMatch(/<PreviewCinematic[\s\S]*?:toggleable="false"/u)
    expect(SRC).toMatch(/<PreviewCinematic[\s\S]*?:canvas-active="cinemaEffectsLayerEnabled"/u)
    expect(SRC).toMatch(
      /const cinemaEffectsLayerEnabled = computed\(\s*\(\) => settings\.features\.value\.layeredWebglEffects,\s*\)/u,
    )
  })

  it('reads the Three.js canvas through the PreviewCinematic handle', () => {
    expect(SRC).toMatch(/type PreviewCinematicHandle = \{\s*getCanvasElement: \(\) => HTMLCanvasElement \| null;?\s*\}/u)
    expect(SRC).toMatch(/const cinematicRef = ref<PreviewCinematicHandle \| null>\(null\)/u)
    expect(SRC).toMatch(/const canvasEl = computed\(\(\) => cinematicRef\.value\?\.getCanvasElement\(\) \?\? null\)/u)
  })

  it('builds and exports the selected vehicle without allocating the optional effects renderer', () => {
    expect(SRC).toMatch(/const effectsLayerEnabled = cinemaEffectsLayerEnabled\.value/u)
    expect(SRC).toMatch(
      /if \(effectsLayerEnabled\) \{[\s\S]*?buildPreviewCinematicThreeScene\([\s\S]*?\} else \{[\s\S]*?scene = new ThreeNS\.Scene\(\);[\s\S]*?vehicleScene = await buildPreviewCinematicVehicleScene\(/u,
    )
    expect(SRC).toMatch(
      /vehicleScene = await buildPreviewCinematicVehicleScene\([\s\S]*?exportPreviewCinematicRocketGlbUrl\(built, referenceGeometry\)/u,
    )
    expect(SRC).toMatch(
      /cinemaEffectsLayerEnabled \? 'effects' : 'model-only'/u,
    )
  })

  it('no longer owns a raw canvas or theater icon button in Page44 markup', () => {
    const live = stripComments(SRC)
    expect(live).not.toMatch(/<canvas[\s\S]*?ref=["']canvasEl["']/u)
    expect(live).not.toMatch(/data-action=["']toggle-theater["']/u)
    expect(live).not.toMatch(/<Minimize2\b/u)
    expect(live).not.toMatch(/<Maximize2\b/u)
  })

  it('keeps the camera mode control inside the shell toolbar slot', () => {
    expect(SRC).toMatch(/<template #toolbar>[\s\S]*?<CameraModeToggle v-model="cameraMode" :compact="true" \/>[\s\S]*?<\/template>/u)
  })

  it('terrain-anchors only mission-rebased external recordings', () => {
    expect(SRC).toMatch(/:anchor-launch-to-terrain="[\s\S]*?externalReplaySource\?\.geodeticOrigin === 'mission-rebased'[\s\S]*?"/u)
  })

  it('delegates scene lifecycle primitives to the reusable J-PMV composable', () => {
    const live = stripComments(SRC)
    expect(SRC).toMatch(/from ["']@\/components\/preview\/usePreviewCinematicSceneLifecycle["']/u)
    expect(SRC).toMatch(/usePreviewCinematicSceneLifecycle\(\{\s*canvas: \(\) => canvasEl\.value,\s*setup: setupScene,\s*frame: tick,\s*resize,\s*dispose: disposeScene,\s*\}\)/u)
    expect(live).not.toMatch(/new AbortController\(\)/u)
    expect(live).not.toMatch(/requestAnimationFrame\(tick\)/u)
    expect(live).not.toMatch(/cancelAnimationFrame\(/u)
    expect(live).not.toMatch(/new ResizeObserver\(/u)
  })

  it('delegates composer/post-processing ownership to the reusable J-PMV composer host', () => {
    const live = stripComments(SRC)
    expect(SRC).toMatch(/from ["']@\/components\/preview\/usePreviewCinematicComposer["']/u)
    expect(SRC).toMatch(/const cinematicComposer = usePreviewCinematicComposer\(\{/u)
    expect(SRC).toMatch(/cinematicComposer\.configureRenderer\(\)/u)
    expect(SRC).toMatch(/cinematicComposer\.rebuild\(\)/u)
    expect(SRC).toMatch(/cinematicComposer\.resize\(\)/u)
    expect(SRC).toMatch(/cinematicComposer\.render\(\)/u)
    expect(SRC).toMatch(/cinematicComposer\.dispose\(\)/u)
    expect(live).not.toMatch(/\bbuiltComposer\b/u)
    expect(live).not.toMatch(/\bfunction rebuildComposer\b/u)
    expect(live).not.toMatch(/\bbuildComposer\(/u)
  })

  it('delegates base Three.js scene/camera/renderer construction to the reusable J-PMV host', () => {
    const live = stripComments(SRC)
    expect(SRC).toMatch(/from ["']@\/components\/preview\/usePreviewCinematicThreeScene["']/u)
    expect(SRC).toMatch(/threeScene = buildPreviewCinematicThreeScene\(\{[\s\S]*?canvas,[\s\S]*?maxDpr: settings\.features\.value\.maxDpr,[\s\S]*?shadows: false,[\s\S]*?transparent: true,[\s\S]*?\}\)/u)
    expect(SRC).toMatch(/scene = threeScene\.scene/u)
    expect(SRC).toMatch(/camera = threeScene\.camera/u)
    expect(SRC).toMatch(/renderer = threeScene\.renderer/u)
    expect(SRC).toMatch(/threeScene\?\.dispose\(\)/u)
    expect(live).not.toMatch(/new THREE\.Scene\(\)/u)
    expect(live).not.toMatch(/new THREE\.PerspectiveCamera\(/u)
    expect(live).not.toMatch(/new THREE\.WebGLRenderer\(/u)
    expect(live).not.toMatch(/renderer\.shadowMap/u)
    expect(live).not.toMatch(/renderer\?\.dispose\(\)/u)
  })

  it('delegates trail and effect ownership to the reusable J-PMV effects host', () => {
    const live = stripComments(SRC)
    expect(SRC).toMatch(/from ["']@\/components\/preview\/usePreviewCinematicEffectsScene["']/u)
    expect(SRC).toMatch(/effectsScene = buildPreviewCinematicEffectsScene\(\{ scene \}\)/u)
    expect(SRC).toMatch(/syncEffectHandles\(\)/u)
    expect(SRC).toMatch(/particles = effectsScene\?\.resetParticles\(\) \?\? particles/u)
    expect(SRC).toMatch(/exhaustPlume = effectsScene\?\.resetExhaustPlume\(\) \?\? exhaustPlume/u)
    expect(SRC).toMatch(/effectsScene\?\.dispose\(\)/u)
    expect(live).not.toMatch(/\bnew FlightTrail\(/u)
    expect(live).not.toMatch(/\bnew CinemaParticleSystem\(/u)
    expect(live).not.toMatch(/\bnew ExhaustPlume\(/u)
    expect(live).not.toMatch(/\bnew EngineGlow\(/u)
    expect(live).not.toMatch(/\bnew EngineThrustSound\(/u)
    expect(live).not.toMatch(/\bnew SonicCone\(/u)
    expect(live).not.toMatch(/\bnew HeatShimmer\(/u)
    expect(live).not.toMatch(/\bnew ImpactCircle\(/u)
  })

  it('keeps the replay driver for resets while the Cesium hybrid owns the live pose', () => {
    const live = stripComments(SRC)
    expect(SRC).toMatch(/from ["']@\/components\/preview\/usePreviewCinematicReplayFrame["']/u)
    expect(SRC).toMatch(/const replayFrame = createPreviewCinematicReplayFrameDriver\(\)/u)
    expect(SRC).toMatch(/function applyHybridRocketPoseAndCamera\(\): void/u)
    expect(SRC).toMatch(/applyHybridRocketPoseAndCamera\(\)/u)
    expect(SRC).toMatch(/replayFrame\.resetTrail\(trail\)/u)
    expect(live).not.toMatch(/\bnedToScenePoint\b/u)
    expect(live).not.toMatch(/\bclosestSampleIndex\b/u)
    expect(live).not.toMatch(/\bfunction keepRocketAboveGroundPlane\b/u)
    expect(live).not.toMatch(/\blastTrailSampleIdx\b/u)
  })

  it('copies the Cesium camera into the transparent Three.js vehicle layer', () => {
    const live = stripComments(SRC)
    expect(SRC).toMatch(/from ["']@\/components\/preview\/usePreviewCinematicCameraFrame["']/u)
    expect(SRC).toMatch(/if \(!camera \|\| !lastCameraSync\) return/u)
    expect(SRC).toMatch(/camera\.position\.copy\(_hybCamPos\)/u)
    expect(SRC).toMatch(/camera\.lookAt\(_hybLookAt\)/u)
    expect(live).not.toMatch(/\bapplyCameraMode\b/u)
    expect(live).not.toMatch(/\bcameraShakeOffset\b/u)
    expect(live).not.toMatch(/\b_tmpRocketPos\b/u)
    expect(live).not.toMatch(/\b_tmpRocketFwd\b/u)
  })

  it('delegates crash detection, flight stats, impact sound, and debris burst to the reusable J-PMV crash frame driver', () => {
    const live = stripComments(SRC)
    expect(SRC).toMatch(/from ["']@\/components\/preview\/usePreviewCinematicCrashFrame["']/u)
    expect(SRC).toMatch(/const crashFrame = createPreviewCinematicCrashFrameDriver\(\)/u)
    expect(SRC).toMatch(/const crashFrameState = ref\(crashFrame\.state\)/u)
    expect(SRC).toMatch(/const crashEvent = computed\(\(\) => crashFrameState\.value\.event\)/u)
    expect(SRC).toMatch(/const flightStats = computed\(\(\) => crashFrameState\.value\.flightStats\)/u)
    expect(SRC).toMatch(/crashFrameState\.value = crashFrame\.applyFrame\(\{/u)
    expect(SRC).toMatch(/crashFrameState\.value = crashFrame\.reset\(\)/u)
    expect(SRC).toMatch(/crashFrameState\.value = crashFrame\.clearEvent\(\)/u)
    expect(live).not.toMatch(/\bnew CrashDetector\(/u)
    expect(live).not.toMatch(/\bupdateFlightStats\(/u)
    expect(live).not.toMatch(/\binitFlightStats\(/u)
    expect(live).not.toMatch(/\bplayImpactSound\(/u)
  })

  it('delegates per-frame particle and physics effect updates to the reusable J-PMV effects frame driver', () => {
    const live = stripComments(SRC)
    expect(SRC).toMatch(/from ["']@\/components\/preview\/usePreviewCinematicEffectsFrame["']/u)
    expect(SRC).toMatch(/const effectsFrame = createPreviewCinematicEffectsFrameDriver\(\)/u)
    expect(SRC).toMatch(/const nextEffectsState = effectsFrame\.applyFrame\(\{/u)
    expect(SRC).toMatch(/dustBurstFired = nextEffectsState\.dustBurstFired/u)
    expect(SRC).toMatch(/plumeWasEmitting = nextEffectsState\.plumeWasEmitting/u)
    expect(live).not.toMatch(/\bexhaustPlume\.update\(/u)
    expect(live).not.toMatch(/\bengineGlow\.update\(/u)
    expect(live).not.toMatch(/\bengineThrustSound\?\.update\(/u)
    expect(live).not.toMatch(/\bsonicCone\.update\(/u)
    expect(live).not.toMatch(/\bheatShimmer\.update\(/u)
    expect(live).not.toMatch(/\bimpactCircle\.update\(/u)
    expect(live).not.toMatch(/\bparticles\.dust\.update\(/u)
    expect(live).not.toMatch(/\bparticles\.debris\.update\(/u)
  })

  it('delegates fin visualizer hinge smoothing to the reusable J-PMV fin frame driver', () => {
    const live = stripComments(SRC)
    expect(SRC).toMatch(/from ["']@\/components\/preview\/usePreviewCinematicFinFrame["']/u)
    expect(SRC).toMatch(/const finFrame = createPreviewCinematicFinFrameDriver\(\)/u)
    expect(SRC).toMatch(/finFrame\.applyFrame\(\{\s*rocket: built,\s*activeSnapshot,\s*\}\)/u)
    expect(live).not.toMatch(/\bfinMeshes\b/u)
    expect(live).not.toMatch(/\bMathUtils\.degToRad\b/u)
    expect(live).not.toMatch(/rotation\.x \+= \(target - .*?rotation\.x\) \* 0\.25/u)
  })

  it('keeps replay-only cinema mode as a literal and has no retired mode-transition branch', () => {
    const live = stripComments(SRC)
    expect(SRC).toMatch(/const cinemaMode = ["']replay["'] as const/u)
    expect(live).not.toMatch(/\btype CinemaMode\b/u)
    expect(live).not.toMatch(/\bcomputed<CinemaMode>/u)
    expect(live).not.toMatch(/\blastCinemaMode\b/u)
    expect(live).not.toMatch(/\bcinemaMode\.value\b/u)
  })

  it('delegates rocket and launcher construction to the reusable J-PMV vehicle host', () => {
    const live = stripComments(SRC)
    expect(SRC).toMatch(/from ["']@\/components\/preview\/usePreviewCinematicVehicleScene["']/u)
    expect(SRC).toMatch(/buildPreviewCinematicVehicleScene\(\{\s*scene,\s*signal,\s*vehicleDraft: cinematicVehicleDraft\.value,\s*launcherSelection: cinematicLauncherSelection\.value,/u)
    expect(SRC).toMatch(/built = vehicleScene\?\.built \?\? null/u)
    expect(SRC).toMatch(/vehicleScene\?\.dispose\(\)/u)
    expect(live).not.toMatch(/\bfetchRocketSpec\(/u)
    expect(live).not.toMatch(/\bvehicleDraftToSpec\(/u)
    expect(live).not.toMatch(/\bbuildRocket\(/u)
    expect(live).not.toMatch(/\bbuildLauncher\(/u)
    expect(live).not.toMatch(/\bdisposeRocket\(/u)
    expect(live).not.toMatch(/\bdisposeLauncher\(/u)
  })

})
