// SPDX-License-Identifier: Apache-2.0
// page44_cinema_resource.spec.ts — J-CINEMA.3.1 + 3.3 source-text guards.
//
// Mounting the full Cinema pipeline (Three.js + WASM) in vitest is
// prohibitive, so (mirroring page44_cinema_rule90_crash_stamp.spec.ts) these
// are regex guards over the SFC source. They lock two structural invariants a
// future refactor must not silently drop:
//
//   * J-CINEMA.3.3 (F-EXPERT-9) — the Cinema caps useSimLoop history at 100
//     (it reads `live.snapshot`, never `live.history`, so the 12k default
//     wastes ~1.4 MB).
//   * J-CINEMA.3.1 (F-EXPERT-3) — every nedToScenePoint call passes the
//     adaptive scene scale so the trajectory stays framed across envelopes.

import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const CINEMA_PATH = resolve(__dirname, '../Page44Cinema.vue')
const LIFECYCLE_PATH = resolve(
  __dirname,
  '../../../components/preview/usePreviewCinematicSceneLifecycle.ts',
)
const THREE_SCENE_PATH = resolve(
  __dirname,
  '../../../components/preview/usePreviewCinematicThreeScene.ts',
)
const VEHICLE_SCENE_PATH = resolve(
  __dirname,
  '../../../components/preview/usePreviewCinematicVehicleScene.ts',
)
const REPLAY_FRAME_PATH = resolve(
  __dirname,
  '../../../components/preview/usePreviewCinematicReplayFrame.ts',
)
const CAMERA_FRAME_PATH = resolve(
  __dirname,
  '../../../components/preview/usePreviewCinematicCameraFrame.ts',
)
const CRASH_FRAME_PATH = resolve(
  __dirname,
  '../../../components/preview/usePreviewCinematicCrashFrame.ts',
)

function readCinema(): string {
  return readFileSync(CINEMA_PATH, 'utf-8')
}

function readLifecycle(): string {
  return readFileSync(LIFECYCLE_PATH, 'utf-8')
}

function readThreeScene(): string {
  return readFileSync(THREE_SCENE_PATH, 'utf-8')
}

function readVehicleScene(): string {
  return readFileSync(VEHICLE_SCENE_PATH, 'utf-8')
}

function readReplayFrame(): string {
  return readFileSync(REPLAY_FRAME_PATH, 'utf-8')
}

function readCameraFrame(): string {
  return readFileSync(CAMERA_FRAME_PATH, 'utf-8')
}

function readCrashFrame(): string {
  return readFileSync(CRASH_FRAME_PATH, 'utf-8')
}

describe('Page 4.4 Cinema — compact first viewport chrome', () => {
  const src = readCinema()

  it('hides the explanatory page intro once telemetry exists', () => {
    expect(src).toMatch(/v-if="!hasData"[\s\S]*data-testid="cinema-page-intro"/)
    expect(src).toMatch(/:class="hasData \? 'space-y-4' : 'space-y-8'"/)
  })

  it('keeps source provenance inside the HUD and omits summary chrome above the cinematic stage', () => {
    expect(src).not.toMatch(/data-section="cinema-summary-rail"/)
    expect(src).toMatch(/<SimHud[\s\S]*:source="hudSource"/)
  })

  it('does not mount the generic wizard footer below the cinematic display', () => {
    expect(src).not.toMatch(/<WizardFooter\b/)
    expect(src).not.toMatch(/from\s+['"]@\/components\/wizard\/WizardFooter/)
  })

  it('locks document scrolling while the always-enlarged cinema is mounted', () => {
    expect(src).toMatch(
      /import \{[\s\S]*computed,[\s\S]*nextTick,[\s\S]*onBeforeUnmount,[\s\S]*onMounted,[\s\S]*ref,[\s\S]*watch,[\s\S]*\} from ["']vue["']/,
    )
    expect(src).toMatch(/function lockCinemaPageScroll\(\): void/)
    expect(src).toMatch(/document\.body\.style\.overflow = ["']hidden["']/)
    expect(src).toMatch(/document\.documentElement\.style\.overflow = ["']hidden["']/)
    expect(src).toMatch(/onBeforeUnmount\(\(\) => \{[\s\S]*?unlockCinemaPageScroll\(\)/)
    expect(src).toMatch(/@wheel\.prevent/)
  })
})

describe('Page 4.4 Cinema — J-STAGE4-LIVE.RETIRE useSimLoop removal', () => {
  it('no longer imports or uses useSimLoop (Cinema is replay-only)', () => {
    const src = readCinema()
    // Strip comments before grepping for live.* callsites — the
    // post-fix file legitimately mentions "live.play()" inside docblocks
    // explaining what's been removed.
    const code = src
      .replace(/\/\*[\s\S]*?\*\//g, '')
      .replace(/^\s*\/\/.*$/gm, '')
      .replace(/^\s*\*.*$/gm, '')
      .replace(/<!--[\s\S]*?-->/g, '')
    expect(code).not.toMatch(/from\s+['"]@\/lib\/wasm\/useSimLoop['"]/)
    expect(code).not.toMatch(/useSimLoop\s*\(/)
    expect(code).not.toMatch(/\blive\.snapshot\.value\b/)
    expect(code).not.toMatch(/\blive\.play\s*\(/)
    expect(code).not.toMatch(/\blive\.pause\s*\(/)
    expect(code).not.toMatch(/\blive\.restart\s*\(/)
  })

})

describe('Page 4.4 Cinema — Cesium-only physical scene scale', () => {
  const src = readCinema()

  it('uses one physical metre-to-scene scale for the Cesium effects layer', () => {
    expect(src).not.toContain('scaleForApogee')
    expect(src).not.toContain('adaptiveScaling')
    expect(src).not.toContain('vehicleSceneScale')
    expect(src).not.toContain('MIN_VISIBLE_ROCKET_LENGTH_SCENE_UNITS')
    expect(src).not.toContain('vehicleVisualMagnification')
    expect(src).not.toContain('vehicleVisualSceneScale')
    expect(src).not.toContain('visualRocketLengthSceneUnits')
    expect(src).not.toContain('vehicleCameraSceneScale')
    expect(src).not.toContain('cameraSceneScale')
    expect(src).not.toContain('HYBRID_ROCKET_VISIBILITY_SCALE')
    expect(src).toMatch(/const HYBRID_SCENE_UNITS_PER_METER = 1/)
    expect(src).toMatch(/group\.scale\.setScalar\(HYBRID_SCENE_UNITS_PER_METER\)/)
    expect(src).toMatch(/rocketLengthSceneUnits:\s*rocketLengthM\(\) \* HYBRID_SCENE_UNITS_PER_METER/)
    expect(src).toMatch(/:length-m="cesiumVehicleDims\.lengthM"/)
    expect(src).not.toMatch(/cesiumVehicleDims\.lengthM\s*\*/)
    expect(src).not.toContain('data-testid="cinema-vehicle-visual-scale"')
    expect(src).not.toContain('Vehicle visual x')
  })
})

describe('Page 4.4 Cinema — depth-correct Cesium vehicle ownership', () => {
  const src = readCinema()

  it('renders the visible vehicle in Cesium instead of an unoccluded Three.js overlay', () => {
    expect(src).toMatch(/setPreviewCinematicVehicleLayerVisible\(vehicleScene, false\)/)
    expect(src).toMatch(/<PreviewCinematicCesium[\s\S]*?:model-url="cesiumModelUrl"/)
    const cesiumTag = src.match(/<PreviewCinematicCesium[\s\S]*?\/>/)?.[0] ?? ''
    expect(cesiumTag).not.toMatch(/\bworld-only\b/)
  })

  it('keeps the selected model URL and authored dimensions on the depth-tested entity', () => {
    expect(src).toMatch(/:model-url="cesiumModelUrl"/)
    expect(src).toMatch(/:length-m="cesiumVehicleDims\.lengthM"/)
    expect(src).toMatch(/:diameter-m="cesiumVehicleDims\.diameterM"/)
    expect(src).toMatch(/:contact-envelope="cesiumVehicleContactEnvelope"/)
    expect(src).toMatch(/:target-accuracy="simulationTargetAccuracy"/)
  })

  it('binds target rings and verdicts to immutable run metadata, not the live mission draft', () => {
    expect(src).toContain('targetAccuracyFromRunMetadata(cachedPreviewSource.value?.metadata)')
    expect(src).not.toMatch(/targetAccuracyFromRunMetadata\([^)]*mission\.draft/)
  })

  it('feeds Cesium a GLB exported from the same authored rocket group', () => {
    expect(src).toMatch(/measurePreviewCinematicRocketReferenceGeometry\(/)
    expect(src).toMatch(
      /cinematicVehicleDraft\.value\.massProperties\?\.wet\.cg_x_m/,
    )
    expect(src).toMatch(
      /await exportPreviewCinematicRocketGlbUrl\(built, referenceGeometry\)/,
    )
    expect(src).toMatch(/generatedCesiumModelUrl\.value \?\? catalogCesiumModelUrl\.value/)
    expect(src).toMatch(/URL\.revokeObjectURL\(generatedCesiumModelUrl\.value\)/)
  })
})

describe('Page 4.4 Cinema — J-CINEMA.4.2/4.3 crash wiring', () => {
  const src = readCinema()
  const crashFrame = readCrashFrame()

  it('plays the WebAudio impact cue on crash, gated by the sound mute', () => {
    expect(src).toMatch(/soundEnabled:\s*!sound\.muted/)
    expect(crashFrame).toMatch(/playImpactSound\(ev\.impactSpeedMs,\s*\{\s*enabled:\s*soundEnabled\s*\}\)/)
  })

  it('stamps the informational crash_kind on the crash-save verdict', () => {
    expect(src).toMatch(/crash_kind:\s*crashEvent\.value\?\.kind/)
  })
})

describe('Page 4.4 Cinema — J-CINEMA.4.1 setupScene race guard', () => {
  const src = readCinema()
  const lifecycle = readLifecycle()
  const vehicleScene = readVehicleScene()

  it('centralizes AbortController ownership in the J-PMV scene lifecycle composable', () => {
    expect(src).toMatch(/usePreviewCinematicSceneLifecycle\(/)
    expect(lifecycle).toMatch(/new AbortController\(\)/)
    expect(lifecycle).toMatch(/activeAbort\?\.abort\(\)/)
  })

  it('re-checks abort.signal.aborted after the async awaits', () => {
    expect(src).toMatch(/signal\.aborted/)
  })

  it('passes the abort signal to fetchRocketSpec', () => {
    expect(src).toMatch(/buildPreviewCinematicVehicleScene\(\{/)
    expect(vehicleScene).toMatch(/fetchRocketSpec\([\s\S]*?signal,/)
  })
})

describe('Page 4.4 Cinema — Cesium-only world + launcher', () => {
  const src = readCinema()
  const threeScene = readThreeScene()
  const vehicleScene = readVehicleScene()

  it('retired the dark "space" backdrop (starfield + FogExp2 0x060708)', () => {
    // The cosmetic starfield + its per-frame rotation are gone; the only
    // mentions left are docblocks explaining the replacement.
    const code = src
      .replace(/\/\*[\s\S]*?\*\//g, '')
      .replace(/^\s*\/\/.*$/gm, '')
      .replace(/^\s*\*.*$/gm, '')
    expect(code).not.toMatch(/function makeStarField\b/)
    expect(code).not.toMatch(/\bstarField\b/)
    expect(code).not.toMatch(/FogExp2\(0x060708/)
  })

  it('keeps Three.js as a transparent effects layer over the sole Cesium world', () => {
    expect(src).toMatch(/buildPreviewCinematicThreeScene\(\{/)
    expect(threeScene).toMatch(/renderer\.shadowMap\.type = THREE\.PCFSoftShadowMap/)
    expect(src).toMatch(/shadows:\s*false/)
    expect(src).toMatch(/transparent:\s*true/)
    expect(src).toMatch(/function cinemaGroundImageryLaunchSite\(\)/)
    expect(src).toMatch(/freshLaunchSiteSpec\(\)/)
    expect(src).toContain('<PreviewCinematicCesium')
    expect(src).not.toMatch(/v-if="worldEngine === 'cesium'"/)
  })

  it('renders the configured launcher at the launch origin, guarded', () => {
    expect(src).toMatch(/buildPreviewCinematicVehicleScene\(\{/)
    expect(vehicleScene).toMatch(/launcher\s*=\s*buildLauncher\(/)
    expect(vehicleScene).toMatch(/deriveLauncherConfigForRocket\(/)
    // A bad launcher config must never brick the replay — the build is in a
    // try/catch that nulls the launcher on failure.
    expect(vehicleScene).toMatch(/launcher\s*=\s*null/)
  })

  it('binds replay coordinates and altitude to the run before the mutable draft', () => {
    expect(src).toContain('resolveReplayLaunchSite(')
    expect(src).toMatch(
      /resolveReplayLaunchSite\(\s*sim\.telemetry\?\.meta\.launchSite,\s*mission\.draft\.launchSite,\s*freshLaunchSiteSpec\(\)/,
    )
    expect(src).not.toContain('altM: 0 }')
  })

  it('removes the selectable legacy world while preserving terrain-unavailable disclosure', () => {
    expect(src).not.toContain('cinema-world-toggle')
    expect(src).not.toContain('toggleWorldEngine')
    expect(src).not.toContain('worldEngine')
    expect(src).not.toContain('jihad.cinemaWorld.v1')
    expect(src).not.toContain('World · Legacy')
    expect(src).toContain('cinema-terrain-unavailable')
    expect(src).toContain("cesiumTerrainStatus.state === 'ellipsoid'")
    expect(src).toContain('@terrain-status="onCesiumTerrainStatus"')
    expect(src).toContain('sample-altitude-reference="launch_relative"')
  })

  it('disposes the launcher + transparent-layer IBL on unmount (no GPU leak)', () => {
    expect(src).toMatch(/vehicleScene\?\.dispose\(\)/)
    expect(vehicleScene).toMatch(/disposeLauncher\(launcher\.group\)/)
    expect(src).toMatch(/hybridSkyEnv\?\.dispose\(\)/)
  })
})

describe('Page 4.4 Cinema — J-PARTS.S1 single procedural geometry path', () => {
  const src = readCinema()
  const vehicleScene = readVehicleScene()

  it('renders the procedural buildRocket (no static-GLB-as-vehicle override)', () => {
    // S1 retired the whole-rocket GLB swap: a baked model can neither reflect
    // the parametric edits nor match the C++ physics run Cinema replays
    // (Rule #85). Cinema builds procedurally; parts-library realism lands inside
    // buildRocket's slots, not via a whole-rocket loadRocketModel swap here.
    // J-PARTS.S4 — materials are captured into `rocketMats` so the parts
    // enhancer can hand the loaded parts the same tuned finish.
    expect(src).toMatch(/buildPreviewCinematicVehicleScene\(\{/)
    expect(vehicleScene).toMatch(/rocketMats\s*=\s*defaultRocketMaterials\(\)/)
    expect(vehicleScene).toMatch(/built\s*=\s*buildRocket\(spec,\s*rocketMats\)/)
    expect(src).not.toMatch(/loadRocketModel\(/)
    expect(src).not.toMatch(/assetModel/)
  })
})

describe('Page 4.4 Cinema — J-LPL Phase 7 launcher parts reach', () => {
  const vehicleScene = readVehicleScene()

  it('enhances the launcher with parts, mirroring the rocket enhancement', () => {
    // J-LPL Phase 7: the cinema vehicle host must call
    // enhanceLauncherWithParts on the built launcher group so Stage-4 replay
    // upgrades to Level-2 launcher GLBs the moment they ship — with no
    // further consumer change (Rule #16 reach + #23 SSOT). Until a GLB ships
    // the call resolves enhanced:0 and the procedural silhouette is
    // byte-identical (Rule #20). This guard stops a refactor from silently
    // dropping the launcher reach while keeping the rocket reach.
    expect(vehicleScene).toMatch(
      /import \{ enhanceLauncherWithParts \} from ["']@\/composers\/applyLauncherParts["']/,
    )
    expect(vehicleScene).toMatch(
      /enhanceLauncherWithParts\(\s*launcherGroup,\s*launcherPartMaterialMap\(archetype\),\s*signal,/,
    )
    // re-applies the shadow flag only when a part actually swapped in
    expect(vehicleScene).toMatch(
      /if \(result\.enhanced > 0\) setLauncherShadow\(launcherGroup\)/,
    )
  })
})

describe('Page 4.4 Cinema — J-CINEMA-ATTITUDE-FRAME +Y-nose orientation', () => {
  const src = readCinema()
  const replayFrame = readReplayFrame()
  const cameraFrame = readCameraFrame()

  it('prefers the source quaternion and retains Euler only for legacy data', () => {
    expect(src).toMatch(/function applyHybridRocketPoseAndCamera\(\): void/)
    expect(src).toContain('slerpQuaternionScalarFirstOptional(')
    expect(src).toContain('quat_body_to_launch_ned:')
    expect(replayFrame).toContain('setModelQuaternionFromBodyToLaunchNed(')
    expect(replayFrame).toContain('sample.quat_body_to_launch_ned')
    expect(replayFrame).toContain('setModelQuaternionFromNedEuler(')
    expect(replayFrame).toContain('rocketGroup.quaternion')
    expect(replayFrame).toContain('sample.pitch')
    expect(replayFrame).toContain('sample.roll')
    expect(replayFrame).toContain('sample.yaw')
  })

  it('dropped the prior +X-nose (-pitch, -yaw+90, roll) YXZ mapping', () => {
    const code = `${src}\n${replayFrame}`
      .replace(/\/\*[\s\S]*?\*\//g, '')
      .replace(/^\s*\/\/.*$/gm, '')
      .replace(/^\s*\*.*$/gm, '')
    expect(code).not.toMatch(/-\s*s\.yaw\s*\+\s*90/)
  })

  it('reads body-forward as the model nose (+Y local) for the chase camera', () => {
    expect(src).toMatch(/_hybRocketFwd\.set\(0,\s*1,\s*0\)\.applyQuaternion\(group\.quaternion\)/)
    expect(cameraFrame).toMatch(/rocketForward\.set\(0,\s*1,\s*0\)\.applyQuaternion\(rocketGroup\.quaternion\)/)
  })
})

describe('Page 4.4 Cinema — ground-plane visual clearance', () => {
  const replayFrame = readReplayFrame()

  it('contact-corrects only the body while the trail stays on the raw reference path', () => {
    expect(replayFrame).toMatch(/const groundClearanceBox = new THREE\.Box3\(\)/)
    expect(replayFrame).toMatch(/function groundClearanceOffsetForCurrentAttitude\(/)
    expect(replayFrame).toMatch(/GROUND_CLEARANCE_M \* sceneUnitsPerMeter/)
    expect(replayFrame).toMatch(
      /rocketGroup\.position\.set\(p\.x,\s*p\.y \+ clearanceOffset,\s*p\.z\)/,
    )
    expect(replayFrame).toMatch(/trail\.push\(\{[\s\S]*?y:\s*p\.y,/)
    expect(replayFrame).not.toMatch(/trail\.push\(\{[\s\S]*?y:\s*p\.y \+ clearanceOffset/)
  })
})

describe('Page 4.4 Cinema — J-CINEMA.5.2 canonical phase int (F52)', () => {
  const src = readCinema()
  const replayFrame = readReplayFrame()

  it('removed the drifted local PHASE_INT map', () => {
    expect(src).not.toMatch(/const PHASE_INT\b/)
    expect(replayFrame).not.toMatch(/const PHASE_INT\b/)
  })

  it('encodes replay-trail phase via the canonical phaseStringToInt', () => {
    expect(replayFrame).toMatch(/phaseStringToInt\(sample\.phase\)/)
  })
})

describe('Page 4.4 Cinema — J-REPORT-DISP reports drawer', () => {
  it('exposes a toolbar toggle and scrollable drawer for post-run reports', () => {
    const src = readCinema()
    expect(src).toMatch(/data-testid="cinema-reports-drawer-toggle"/)
    expect(src).toMatch(/data-testid="cinema-reports-drawer"/)
    expect(src).toMatch(/<RunReportPanels\s*\/>/)
    expect(src).toMatch(/<RunHistoryCharts\s*\/>/)
    expect(src).toMatch(/<RunEnvelopeCharts\s*\/>/)
    expect(src).toMatch(/overflow-y-auto overscroll-contain/)
    expect(src).toMatch(/reportsDrawerOpen/)
  })
})
