/**
 * J-R7.21.16b — Source-text guards for `LauncherComposer.vue`.
 *
 * The composer mounts a real `WebGLRenderer`, so behaviour-level tests
 * require a headless browser (covered by the e2e suite landing in
 * J-R7.21.21). Until then, this spec locks the **structural contracts**
 * that diff-noise should not silently break:
 *
 *   * Lifecycle setup mirrors `RocketComposer.vue` (PMREM environment,
 *     three-point + cyan rim lighting, ResizeObserver +
 *     IntersectionObserver, OrbitControls under `interactive`).
 *   * Single-scene composition: the rocket is built via `buildRocket`
 *     and added as a child of the launcher group (no second
 *     WebGLRenderer instance).
 *   * Reactive rebuilds fire on archetype, config contents, OR
 *     rocketSpec contents (one watcher over a primitive `buildKey`
 *     signature).
 *   * Dispose lifecycle: `disposeLauncher` + `disposeRocket` BOTH
 *     called on unmount.
 *   * AutoFit handles ground archetypes (silos sit below y=0) by
 *     targeting the launcher's geometric centre, not the origin.
 *   * Defensive helpers: degenerate `rocket_axis` (zero / NaN) falls
 *     back to identity quaternion (Rule #12).
 *
 * The Page 2.3 wiring is also asserted (composer is mounted only when
 * an archetype is picked, rocket-spec prop bound to vehicleDraftToSpec).
 */
import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

const COMPOSER_SRC = readFileSync(
  resolve(__dirname, '../../src/components/wizard/launchers/LauncherComposer.vue'),
  'utf8',
)

const PAGE_SRC = readFileSync(
  resolve(__dirname, '../../src/views/stage2/Page23LaunchSetup.vue'),
  'utf8',
)

// J-R7.21.22 — the LauncherComposer wiring moved from Page 2.3 to the
// new `LaunchPlatformPreviewRail.vue` so the wizard shell can host it
// on the right rail (sticky 4/12 columns) instead of cramming it into
// the form column. The structural contracts move with it.
const RAIL_SRC = readFileSync(
  resolve(
    __dirname,
    '../../src/components/wizard/launchers/LaunchPlatformPreviewRail.vue',
  ),
  'utf8',
)

// ───────────────────────────────────────────────────────────────────
// 1. Imports + dispatch wiring
// ───────────────────────────────────────────────────────────────────

describe('LauncherComposer — imports', () => {
  it('imports buildLauncher + disposeLauncher + types from @/composers/buildLauncher', () => {
    expect(COMPOSER_SRC).toMatch(
      /import\s*\{[^}]*\bbuildLauncher\b[^}]*\bdisposeLauncher\b[^}]*\}\s*from\s*['"]@\/composers\/buildLauncher['"]/,
    )
    expect(COMPOSER_SRC).toMatch(/\btype\s+BuiltLauncher\b/)
    expect(COMPOSER_SRC).toMatch(/\btype\s+LauncherConfig\b/)
  })

  it('imports buildRocket + disposeRocket for the nested rocket', () => {
    expect(COMPOSER_SRC).toMatch(
      /import\s*\{[^}]*\bbuildRocket\b[^}]*\bdisposeRocket\b[^}]*\}\s*from\s*['"]@\/composers\/buildRocket['"]/,
    )
  })

  it('imports the shared post-GNC Cinema camera driver for live playback', () => {
    expect(COMPOSER_SRC).toMatch(
      /import\s*\{[\s\S]*?\bDEFAULT_CINEMA_CAMERA\b[\s\S]*?\bapplyCameraMode\b[\s\S]*?\}\s*from\s*['"]@\/components\/playground\/cinemaCamera['"]/,
    )
  })

  // J-R7.21.23 / J-PMV — the scene environment upgraded from a flat
  // `RoomEnvironment` PMREM to the outdoor procedural sky/IBL
  // (`buildSkyEnvironment`), so the launcher reads as a real launch
  // scene. The import guard moves with it (OrbitControls is unchanged).
  it('imports OrbitControls + the procedural sky environment', () => {
    expect(COMPOSER_SRC).toMatch(
      /import\s*\{\s*OrbitControls\s*\}\s*from\s*['"]three\/examples\/jsm\/controls\/OrbitControls\.js['"]/,
    )
    expect(COMPOSER_SRC).toMatch(
      /import\s*\{[\s\S]*?\bbuildSkyEnvironment\b[\s\S]*?\}\s*from\s*['"]@\/lib\/three\/lighting\/proceduralSky['"]/,
    )
  })

  it('imports LauncherArchetype + RocketSpec types', () => {
    expect(COMPOSER_SRC).toMatch(
      /import\s+type\s*\{[^}]*\bLauncherArchetype\b[^}]*\bRocketSpec\b[^}]*\}\s*from\s*['"]@\/types\/rocket['"]/,
    )
  })
})

// ───────────────────────────────────────────────────────────────────
// 2. Props contract (mirrors RocketComposer pattern)
// ───────────────────────────────────────────────────────────────────

describe('LauncherComposer — props contract', () => {
  it('declares the 6 props (archetype + config + rocketSpec + interactive + autoFit + idleAutoRotate)', () => {
    expect(COMPOSER_SRC).toMatch(/archetype:\s*LauncherArchetype\s*\|\s*null/)
    expect(COMPOSER_SRC).toMatch(/config\?:\s*LauncherConfig/)
    expect(COMPOSER_SRC).toMatch(/rocketSpec\?:\s*RocketSpec\s*\|\s*null/)
    expect(COMPOSER_SRC).toMatch(/interactive\?:\s*boolean/)
    expect(COMPOSER_SRC).toMatch(/autoFit\?:\s*boolean/)
    expect(COMPOSER_SRC).toMatch(/idleAutoRotate\?:\s*boolean/)
  })

  it('defaults rocketSpec to null (launcher renders alone when no draft)', () => {
    expect(COMPOSER_SRC).toMatch(/rocketSpec:\s*null/)
  })

  it('defaults interactive + autoFit + idleAutoRotate to true', () => {
    expect(COMPOSER_SRC).toMatch(/interactive:\s*true/)
    expect(COMPOSER_SRC).toMatch(/autoFit:\s*true/)
    expect(COMPOSER_SRC).toMatch(/idleAutoRotate:\s*true/)
  })
})

// ───────────────────────────────────────────────────────────────────
// 3. Single-scene composition (no nested WebGLRenderer)
// ───────────────────────────────────────────────────────────────────

describe('LauncherComposer — single-scene composition', () => {
  it('creates exactly one WebGLRenderer (no nested canvas)', () => {
    const matches = COMPOSER_SRC.match(/new\s+THREE\.WebGLRenderer\s*\(/g)
    expect(matches).not.toBeNull()
    expect(matches!.length).toBe(1)
  })

  it('mounts the rocket as a child of the launcher group', () => {
    expect(COMPOSER_SRC).toMatch(/b\.group\.add\(\s*r\s*\)/)
  })

  it('orients the rocket via setFromUnitVectors(+Y → rocket_axis)', () => {
    expect(COMPOSER_SRC).toMatch(/setFromUnitVectors\s*\(\s*up\s*,\s*target\s*\)/)
    expect(COMPOSER_SRC).toMatch(/new\s+THREE\.Vector3\(0,\s*1,\s*0\)/)
  })

  it('translates the rocket to metadata.rocket_attachment_point', () => {
    expect(COMPOSER_SRC).toMatch(
      /r\.position\.copy\(\s*b\.metadata\.rocket_attachment_point\s*\)/,
    )
  })

  // J-R7.21.24 — Replaces the J-R7.21.23b hard-coded TAIL_ANCHORED set
  // with metadata-driven anchor switching. Regression guard: every
  // anchor mode must be handled, and the hard-coded set must NOT come
  // back (it caused the Page 2.3 "تصميم تافه" bug where 5 of 10
  // archetypes silently center-anchored, hiding the launcher mesh
  // behind the bisected rocket silhouette).
  it('reads metadata.rocket_anchor to position the rocket', () => {
    expect(COMPOSER_SRC).toMatch(
      /switch\s*\(\s*b\.metadata\.rocket_anchor\s*\)/,
    )
  })

  it('handles all 3 anchor modes (tail / center / nose)', () => {
    expect(COMPOSER_SRC).toMatch(/case\s+['"]tail['"]/)
    expect(COMPOSER_SRC).toMatch(/case\s+['"]center['"]/)
    expect(COMPOSER_SRC).toMatch(/case\s+['"]nose['"]/)
  })

  it('does NOT bring back the hard-coded TAIL_ANCHORED set', () => {
    // The old pattern: `new Set<string>(['rail', 'tel', 'aircraft_rail'])`
    // missed 5 ground archetypes and caused the rocket to bury
    // half its body below the ground plane. The metadata-driven
    // anchor (Rule #24 OCP) makes the set obsolete.
    expect(COMPOSER_SRC).not.toMatch(/TAIL_ANCHORED\s*=\s*new\s+Set/)
  })

  it('keeps the full launcher group above ground, not only the rocket child', () => {
    expect(COMPOSER_SRC).toMatch(
      /new\s+THREE\.Box3\(\)\.setFromObject\(\s*b\.group\s*\)/,
    )
  })

  it('keeps detached ballistic rocket mesh visible above ground, including post-impact samples', () => {
    expect(COMPOSER_SRC).toMatch(/function\s+keepDetachedRocketAboveGround\(\s*\)/)
    expect(COMPOSER_SRC).toMatch(/new\s+THREE\.Box3\(\)\.setFromObject\(\s*builtRocket\.group\s*\)/)
    expect(COMPOSER_SRC).toMatch(/keepDetachedRocketAboveGround\(\s*\)/)
    expect(COMPOSER_SRC).toMatch(/post-impact[\s\S]*?negative value/)
  })

  it('captures release attitude from the launcher world axis before detaching', () => {
    expect(COMPOSER_SRC).toMatch(/function\s+captureLauncherReleaseFrame\(\s*\)/)
    expect(COMPOSER_SRC).toMatch(/rocketReleaseAxisLocal\.copy\(builtLauncher\.metadata\.rocket_axis\)/)
    expect(COMPOSER_SRC).toMatch(/transformDirection\(builtLauncher\.group\.matrixWorld\)/)
    expect(COMPOSER_SRC).toMatch(/rocketReleaseWorldQuat\.copy\(rocketOrientationQuat\(rocketReleaseAxisWorld\)\)/)
    expect(COMPOSER_SRC).toMatch(/scene\.attach\(\s*builtRocket\.group\s*\)/)
    expect(COMPOSER_SRC).not.toMatch(/builtRocket\.group\.parent\.remove\(\s*builtRocket\.group\s*\)[\s\S]*?scene\.add\(\s*builtRocket\.group\s*\)/)
  })

  it('orients released rocket from velocity, falling back to launcher attitude at zero speed', () => {
    expect(COMPOSER_SRC).toMatch(/vel_ned\?:\s*\[number,\s*number,\s*number\]/)
    expect(COMPOSER_SRC).toMatch(/function\s+applyRocketQuaternionFromVelocityOrRelease/)
    expect(COMPOSER_SRC).toMatch(/rocketVelocityForward\.set\(vn,\s*-vd,\s*ve\)/)
    expect(COMPOSER_SRC).toMatch(/rocketOrientationQuat\(rocketVelocityForward\)/)
    expect(COMPOSER_SRC).toMatch(/builtRocket\.group\.quaternion\.copy\(rocketReleaseWorldQuat\)/)
  })

  it('moves every post-release visual along the full simulator trajectory', () => {
    expect(COMPOSER_SRC).toMatch(/rocketReleaseWorldPos/)
    expect(COMPOSER_SRC).toMatch(/rocketReleaseAxisWorld/)
    expect(COMPOSER_SRC).toMatch(/rocketReleaseAxisLocal/)
    expect(COMPOSER_SRC).toMatch(/rocketReleasePosNed/)
    expect(COMPOSER_SRC).toMatch(/function\s+applyTrajectoryRelativeReleasePose/)
    expect(COMPOSER_SRC).toMatch(/rocketTrajectoryOffsetScene\.set\(dn,\s*-dd,\s*de\)/)
    expect(COMPOSER_SRC).toMatch(/applyRocketQuaternionFromVelocityOrRelease\(pose\)/)
    expect(COMPOSER_SRC).not.toMatch(/function\s+applyLauncherAlignedReleasePose/)
    expect(COMPOSER_SRC).not.toMatch(/addScaledVector\(rocketReleaseAxisWorld,\s*travel\)/)
    expect(COMPOSER_SRC).toMatch(/No launcher-axis projection is permitted/)
  })

  it('applies the lifecycle pose before capturing post-release ballistic pose', () => {
    expect(COMPOSER_SRC).toMatch(
      /resetLauncherAnimation\(builtLauncher\)[\s\S]*?animateLauncher\(builtLauncher,\s*ls\)[\s\S]*?applyBallisticPoseFrame\(\)/,
    )
    expect(COMPOSER_SRC).toMatch(/capturing first and animating second/)
  })

  it('scales ballistic NED motion with the shared Cinema scene scale when provided', () => {
    expect(COMPOSER_SRC).toMatch(/sceneScale\?:\s*\{[\s\S]*?horizontalScale:\s*number[\s\S]*?altitudeScale:\s*number/)
    expect(COMPOSER_SRC).toMatch(/positiveFiniteOr\(pose\.sceneScale\?\.horizontalScale,\s*1\)/)
    expect(COMPOSER_SRC).toMatch(/positiveFiniteOr\(pose\.sceneScale\?\.altitudeScale,\s*1\)/)
    expect(COMPOSER_SRC).toMatch(/rocketTrajectoryOffsetScene\.set\(dn,\s*-dd,\s*de\)/)
    expect(COMPOSER_SRC).toMatch(/post-GNC Cinema replay/)
  })

  it('tail anchor shifts by +axis * (length / 2)', () => {
    expect(COMPOSER_SRC).toMatch(
      /addScaledVector\s*\(\s*axisN\s*,\s*rocketLen\s*\/\s*2\s*\)/,
    )
  })

  it('nose anchor shifts by -axis * (length / 2)', () => {
    expect(COMPOSER_SRC).toMatch(
      /addScaledVector\s*\(\s*axisN\s*,\s*-\s*rocketLen\s*\/\s*2\s*\)/,
    )
  })
})

// ───────────────────────────────────────────────────────────────────
// 4. Lifecycle parity with RocketComposer
// ───────────────────────────────────────────────────────────────────

describe('LauncherComposer — lifecycle parity with RocketComposer', () => {
  // J-R7.21.23 / J-PMV — `scene.environment` is now driven by the
  // procedural sky IBL (`buildSkyEnvironment(renderer, …)`), replacing
  // the earlier `PMREMGenerator + RoomEnvironment` pair. The contract
  // (a real IBL feeds scene.environment) is preserved; the source moved.
  it('uses buildSkyEnvironment (procedural sky IBL) for scene.environment', () => {
    expect(COMPOSER_SRC).toMatch(/buildSkyEnvironment\(\s*renderer\b/)
    expect(COMPOSER_SRC).toMatch(/scene\.environment\s*=/)
  })

  it('adds the four directional scene lights plus ambient fill', () => {
    expect(COMPOSER_SRC).toMatch(/AmbientLight/)
    // Four directionals: key, fill, cyan rim, and sun/world direction.
    const dirMatches = COMPOSER_SRC.match(/new\s+THREE\.DirectionalLight/g)
    expect(dirMatches).not.toBeNull()
    expect(dirMatches!.length).toBe(4)
    // Cyan rim light colour (matches RocketComposer for visual continuity)
    expect(COMPOSER_SRC).toMatch(/0x4fb8d6/)
  })

  it('uses ACESFilmicToneMapping + SRGBColorSpace', () => {
    expect(COMPOSER_SRC).toMatch(/ACESFilmicToneMapping/)
    expect(COMPOSER_SRC).toMatch(/SRGBColorSpace/)
  })

  it('installs ResizeObserver + IntersectionObserver for off-screen pause', () => {
    expect(COMPOSER_SRC).toMatch(/new\s+ResizeObserver/)
    expect(COMPOSER_SRC).toMatch(/new\s+IntersectionObserver/)
  })

  it('attaches OrbitControls only when interactive=true', () => {
    expect(COMPOSER_SRC).toMatch(
      /if\s*\(\s*props\.interactive\s*\)\s*\{[\s\S]*?new\s+OrbitControls/,
    )
  })

  it('idle auto-rotate uses the same 8 s threshold as RocketComposer', () => {
    expect(COMPOSER_SRC).toMatch(/IDLE_MS_BEFORE_AUTO_ROTATE\s*=\s*8000/)
  })
})

// ───────────────────────────────────────────────────────────────────
// 5. Reactive rebuilds (one watcher over a primitive buildKey signature)
// ───────────────────────────────────────────────────────────────────

describe('LauncherComposer — reactive rebuilds', () => {
  it('does not refit the camera from an asynchronous GLB enhancement result', () => {
    const enhancementCallback = COMPOSER_SRC.match(
      /enhanceLauncherWithParts\([\s\S]*?\)\.then\(\(result\)\s*=>\s*\{([\s\S]*?)\n\s*\}\)\n/,
    )?.[1]
    expect(enhancementCallback).toBeDefined()
    expect(enhancementCallback).not.toMatch(/autoFitCamera\(/)
  })

  it('uses a single watcher over a primitive buildKey signature', () => {
    expect(COMPOSER_SRC).toMatch(/function\s+stableBuildSignature\(/)
    expect(COMPOSER_SRC).toMatch(/Object\.keys\(record\)[\s\S]*?\.sort\(\)/)
    expect(COMPOSER_SRC).toMatch(
      /const\s+buildKey\s*=\s*computed\(\(\)\s*=>\s*\[[\s\S]*?props\.archetype\s*\?\?\s*['"]none['"][\s\S]*?stableBuildSignature\(props\.config\s*\?\?\s*\{\}\)[\s\S]*?stableBuildSignature\(props\.rocketSpec\s*\?\?\s*null\)/,
    )
    expect(COMPOSER_SRC).toMatch(/watch\(\s*buildKey[\s\S]*?rebuild\(\)/)
    expect(COMPOSER_SRC).not.toMatch(/watch\(\s*buildKey[\s\S]*?deep:\s*true/)
  })

  it('rebuild() short-circuits before mount (`if (!scene) return`)', () => {
    expect(COMPOSER_SRC).toMatch(/if\s*\(\s*!scene\s*\)\s*return\s*\/\/[^\n]*mount/)
  })

  it('rebuild() handles UnknownLauncherArchetype gracefully (try/catch + console.error)', () => {
    expect(COMPOSER_SRC).toMatch(
      /try\s*\{[\s\S]*?buildLauncher\([\s\S]*?\}\s*catch\s*\(\s*e\s*\)\s*\{[\s\S]*?console\.error/,
    )
  })

  it('rebuild() returns immediately when archetype is null', () => {
    expect(COMPOSER_SRC).toMatch(
      /if\s*\(\s*props\.archetype\s*===\s*null\s*\)\s*return/,
    )
  })
})

// ───────────────────────────────────────────────────────────────────
// 6. Dispose lifecycle
// ───────────────────────────────────────────────────────────────────

describe('LauncherComposer — dispose lifecycle', () => {
  it('disposes the rocket BEFORE the launcher (child-before-parent)', () => {
    const idxRocket = COMPOSER_SRC.indexOf('disposeRocket(')
    const idxLauncher = COMPOSER_SRC.indexOf('disposeLauncher(')
    expect(idxRocket).toBeGreaterThan(-1)
    expect(idxLauncher).toBeGreaterThan(-1)
    expect(idxRocket).toBeLessThan(idxLauncher)
  })

  it('removes the rocket from its parent group before disposing geometries', () => {
    expect(COMPOSER_SRC).toMatch(
      /builtRocket\.group\.parent[\s\S]*?builtRocket\.group\.parent\.remove\(\s*builtRocket\.group\s*\)/,
    )
  })

  it('cancels RAF + disconnects observers on unmount', () => {
    expect(COMPOSER_SRC).toMatch(/onBeforeUnmount\(\s*\(\)\s*=>\s*\{/)
    expect(COMPOSER_SRC).toMatch(/cancelAnimationFrame\(\s*raf\s*\)/)
    expect(COMPOSER_SRC).toMatch(/resizeObs\?\.disconnect\(\)/)
    expect(COMPOSER_SRC).toMatch(/intersectionObs\?\.disconnect\(\)/)
  })

  it('disposes OrbitControls + WebGLRenderer on unmount', () => {
    expect(COMPOSER_SRC).toMatch(/controls\?\.dispose\(\)/)
    // The renderer is disposed inside an `if (renderer)` guard, so it
    // uses the plain `renderer.dispose()` form (not optional chaining);
    // accept either so the contract — "the renderer is freed" — holds.
    expect(COMPOSER_SRC).toMatch(/renderer\??\.dispose\(\)/)
  })

  it('nulls out the renderer/scene/camera handles after disposal (avoid stale references)', () => {
    expect(COMPOSER_SRC).toMatch(/renderer\s*=\s*null/)
    expect(COMPOSER_SRC).toMatch(/scene\s*=\s*null/)
    expect(COMPOSER_SRC).toMatch(/camera\s*=\s*null/)
  })
})

// ───────────────────────────────────────────────────────────────────
// 7. AutoFit + camera framing
// ───────────────────────────────────────────────────────────────────

describe('LauncherComposer — autoFit', () => {
  it('frames the bounding sphere of the launcher (NOT the origin)', () => {
    // Silos sit below y=0; framing the origin would put them out of
    // frame. We frame the box centre instead.
    expect(COMPOSER_SRC).toMatch(/bbox\.setFromObject\(\s*group\s*\)/)
    expect(COMPOSER_SRC).toMatch(/bbox\.getCenter\(\s*center\s*\)/)
    expect(COMPOSER_SRC).toMatch(/bbox\.getSize\(\s*size\s*\)/)
  })

  it('sets controls.target to the launcher centre when autoFit fires', () => {
    expect(COMPOSER_SRC).toMatch(/controls\.target\.copy\(\s*cameraTarget\s*\)/)
  })

  // J-LPL Phase 6 — the inline `Math.max(0.5, baseCameraZ * 0.25)`
  // clamp moved into the pure `frameLauncher` module (the ≥0.5 m floor
  // is now asserted directly in `launcherCamera.spec.ts`). The composer
  // contract is that it DELEGATES framing to `frameLauncher` and wires
  // the resulting min/max clamps into OrbitControls.
  it('delegates camera framing to frameLauncher + wires its min-distance clamp', () => {
    expect(COMPOSER_SRC).toMatch(/frameLauncher\(/)
    expect(COMPOSER_SRC).toMatch(/controls\.minDistance\s*=\s*frame\.minDistance/)
  })

  it('uses a compact inspection ground while retaining the live-flight camera range', () => {
    expect(COMPOSER_SRC).toMatch(/LAUNCH_PREVIEW_CAMERA_FAR_M\s*=\s*12_000/)
    expect(COMPOSER_SRC).toMatch(/LAUNCH_PREVIEW_GROUND_RADIUS_M\s*=\s*320/)
    expect(COMPOSER_SRC).toMatch(/LAUNCH_PREVIEW_SKY_RADIUS_M\s*=\s*8_000/)
    expect(COMPOSER_SRC).toMatch(/new\s+THREE\.PerspectiveCamera\(\s*32,\s*1,\s*0\.05,\s*LAUNCH_PREVIEW_CAMERA_FAR_M,?\s*\)/)
    expect(COMPOSER_SRC).toMatch(/groundRadius:\s*LAUNCH_PREVIEW_GROUND_RADIUS_M/)
    expect(COMPOSER_SRC).toMatch(/skyRadius:\s*LAUNCH_PREVIEW_SKY_RADIUS_M/)
  })

  it('uses the shared Cinema chase camera in post-release follow mode', () => {
    expect(COMPOSER_SRC).toMatch(/launcherCinemaCameraConfig\.chaseDistance\s*=\s*chaseDistance/)
    expect(COMPOSER_SRC).toMatch(/rocketFollowForward[\s\S]*?set\(0,\s*1,\s*0\)[\s\S]*?applyQuaternion\(builtRocket\.group\.quaternion\)/)
    expect(COMPOSER_SRC).toMatch(/controls\.target\.lerp\(\s*rocketFollowTarget,\s*CAMERA_FOLLOW_LERP\s*\)/)
    expect(COMPOSER_SRC).toMatch(
      /applyCameraMode\([\s\S]*?camera[\s\S]*?\{ position: controls\.target, forward: rocketFollowForward \}[\s\S]*?['"]chase['"][\s\S]*?CAMERA_FOLLOW_LERP[\s\S]*?\)/,
    )
  })

  it('preserves operator camera orbit after manual OrbitControls input', () => {
    expect(COMPOSER_SRC).toMatch(/let\s+userCameraOverrideActive\s*=\s*false/)
    expect(COMPOSER_SRC).toMatch(
      /controls\.addEventListener\(['"]start['"],\s*\(\)\s*=>\s*\{[\s\S]*?userCameraOverrideActive\s*=\s*true[\s\S]*?presetTween\s*=\s*null[\s\S]*?controls\.autoRotate\s*=\s*false/,
    )
    expect(COMPOSER_SRC).toMatch(
      /function\s+followBallisticFrame\(\):\s*void\s*\{[\s\S]*?if\s*\(\s*userCameraOverrideActive\s*\)\s*return/,
    )
    expect(COMPOSER_SRC).toMatch(
      /props\.idleAutoRotate\s*&&[\s\S]*?presetTween\s*===\s*null\s*&&[\s\S]*?!userCameraOverrideActive/,
    )
    expect(COMPOSER_SRC).toMatch(
      /function\s+autoFitCamera\(b:\s*BuiltLauncher\)[\s\S]*?userCameraOverrideActive\s*=\s*false/,
    )
  })
})

// ───────────────────────────────────────────────────────────────────
// 8. Defensive (Rule #12) — degenerate rocket_axis
// ───────────────────────────────────────────────────────────────────

describe('LauncherComposer — Rule #12 defensive', () => {
  it('rocketOrientationQuat falls back to identity for zero/NaN axis', () => {
    expect(COMPOSER_SRC).toMatch(/rocketOrientationQuat/)
    expect(COMPOSER_SRC).toMatch(/!Number\.isFinite\(\s*lenSq\s*\)\s*\|\|\s*lenSq\s*<\s*1e-12/)
    expect(COMPOSER_SRC).toMatch(
      /return\s+new\s+THREE\.Quaternion\(\)/,
    )
  })

  it('boundsCenterRadius floors radius at 1e-3 (avoid NaN division by zero)', () => {
    expect(COMPOSER_SRC).toMatch(/Math\.max\(\s*1e-3\s*,\s*size\.length\(\)\s*\/\s*2\s*\)/)
  })
})

// ───────────────────────────────────────────────────────────────────
// 9. Public exposed API
// ───────────────────────────────────────────────────────────────────

describe('LauncherComposer — defineExpose contract', () => {
  it('exposes isReady + isInteractive + getMetadata + getCamera + getScene + getRenderer', () => {
    expect(COMPOSER_SRC).toMatch(/defineExpose\(\s*\{[\s\S]*?isReady:[\s\S]*?\}\s*\)/)
    expect(COMPOSER_SRC).toMatch(/isInteractive:/)
    expect(COMPOSER_SRC).toMatch(/getMetadata:/)
    expect(COMPOSER_SRC).toMatch(/getCamera:/)
    expect(COMPOSER_SRC).toMatch(/getScene:/)
    expect(COMPOSER_SRC).toMatch(/getRenderer:/)
  })
})

// ───────────────────────────────────────────────────────────────────
// 10. Empty-state hint
// ───────────────────────────────────────────────────────────────────

describe('LauncherComposer — empty state', () => {
  it('shows a hint when archetype is null', () => {
    expect(COMPOSER_SRC).toContain('data-testid="launcher-composer-empty"')
    expect(COMPOSER_SRC).toMatch(/v-if="archetype === null"/)
  })

  it('exposes the canvas + outer container test-IDs', () => {
    expect(COMPOSER_SRC).toContain('data-testid="launcher-composer"')
    expect(COMPOSER_SRC).toContain('data-testid="launcher-composer-canvas"')
  })
})

// ──────────────────────────────────────────────────────────────────
// 11. Page 2.3 + LaunchPlatformPreviewRail wiring (J-R7.21.22)
//
// J-R7.21.22 split the launcher viewer surface out of Page 2.3 into
// `LaunchPlatformPreviewRail.vue`, which the `MissionWizardLayout`
// shell mounts on the right rail when `route.meta.rightRail ===
// 'launcher3d'`. The structural contracts (composer mount, prop
// bindings, vehicleDraftToSpec wiring) now live in the rail file.
// Page 2.3 itself only owns the picker + per-archetype form +
// attitude / azimuth / launch window.
// ──────────────────────────────────────────────────────────────────

describe('LaunchPlatformPreviewRail — LauncherComposer wiring (J-R7.21.22)', () => {
  it('imports LauncherComposer + vehicleDraftToSpec + RocketSpec', () => {
    expect(RAIL_SRC).toMatch(
      /import\s+LauncherComposer\s+from\s+['"]@\/components\/wizard\/launchers\/LauncherComposer\.vue['"]/,
    )
    expect(RAIL_SRC).toMatch(
      /import\s*\{\s*vehicleDraftToSpec\s*\}\s*from\s*['"]@\/composers\/draftToSpec['"]/,
    )
    expect(RAIL_SRC).toMatch(
      /import\s+type\s*\{[\s\S]*?\bRocketSpec\b[\s\S]*?\}\s*from\s*['"]@\/types\/rocket['"]/,
    )
  })

  it('computes rocketSpec via vehicleDraftToSpec(vehicle.draft)', () => {
    expect(RAIL_SRC).toMatch(
      /const\s+rocketSpec\s*=\s*computed[\s\S]*?vehicleDraftToSpec\(\s*vehicle\.draft\s*\)/,
    )
  })

  it('mounts <LauncherComposer> inside the launcher-viewport surface', () => {
    // The rail renders the composer unconditionally so the composer's
    // own empty-state hint (data-testid=launcher-composer-empty) shows
    // before the operator picks an archetype — the rail then becomes a
    // "pick something" affordance instead of an empty hole.
    expect(RAIL_SRC).toMatch(/data-testid="launcher-viewport"[\s\S]*?<LauncherComposer/)
  })

  it('binds archetype + rocket-spec props on the composer', () => {
    // J-R7.21.25 — `:rocket-spec` now binds to `composerRocketSpec`
    // (a computed that suppresses the rocket on Rule #18 mismatch),
    // not the raw `rocketSpec`. Original binding name `rocketSpec`
    // would have rendered the rocket inside an incompatible launcher
    // with broken scale ratios.
    expect(RAIL_SRC).toMatch(
      /<LauncherComposer[\s\S]*?:archetype="launcherType"[\s\S]*?:rocket-spec="composerRocketSpec"/,
    )
  })

  it('passes :config="launcherConfig" so the launcher auto-scales to the rocket', () => {
    // J-R7.21.25 — without an explicit config the composer's
    // archetype defaults (e.g. tube_length_m=1.0) give a 5 m
    // rocket sitting on a 1 m tube, perceived as "a tiny disc
    // under a giant rocket". The derived config fixes that.
    expect(RAIL_SRC).toMatch(/<LauncherComposer[\s\S]*?:config="launcherConfig"/)
  })

  it('passes interactive/autoFit and disables idle rotation during reference inspection', () => {
    expect(RAIL_SRC).toMatch(/<LauncherComposer[\s\S]*?:interactive="true"/)
    expect(RAIL_SRC).toMatch(/<LauncherComposer[\s\S]*?:auto-fit="true"/)
    expect(RAIL_SRC).toMatch(
      /<LauncherComposer[\s\S]*?:idle-auto-rotate="!isReferenceInspection"/,
    )
  })
})

// ──────────────────────────────────────────────────────────────────
// 12. Rule #18 visual gating (J-R7.21.25)
//
// Founded after the 2026-05-24 "تصميم تافه" incident: the rail used
// to render the rocket inside every launcher unconditionally, even
// when the picker showed a Rule #18 violation tooltip. The operator
// then saw a permanent visual contradiction (red tooltip + rocket
// happily living inside the wrong launcher) AND the launcher
// defaults (1 m tube, 30 m silo, etc.) bore no relation to the
// rocket dimensions, so the rocket dwarfed the launcher visually.
// The rail now:
//   1. Reads the same applicable_launcher_types declaration the
//      picker uses (single source of truth).
//   2. Computes `isIncompatible` and suppresses the rocket prop
//      via `composerRocketSpec` when the combo is illegal.
//   3. Posts a banner over the viewport explaining the violation.
//   4. Auto-scales the launcher dimensions to the rocket via
//      `deriveLauncherConfigForRocket` when the rocket IS
//      compatible, so the launcher mesh reads at human scale.
// ──────────────────────────────────────────────────────────────────

describe('LaunchPlatformPreviewRail — Rule #18 visual gating (J-R7.21.25)', () => {
  it('imports useRocketStore for applicable_launcher_types lookup', () => {
    expect(RAIL_SRC).toMatch(
      /import\s*\{\s*useRocketStore\s*\}\s*from\s*['"]@\/stores\/useRocketStore['"]/,
    )
  })

  it('imports live and representative launcher scaling from launcherScale', () => {
    expect(RAIL_SRC).toMatch(
      /import\s*\{[\s\S]*?deriveLauncherConfigForRocket[\s\S]*?representativeLauncherConfig[\s\S]*?\}\s*from\s*['"]@\/composers\/launcherScale['"]/,
    )
  })

  // J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — the lineage id is now
  // resolved through the `resolveLineagePresetId(vehicle.draft)` helper
  // (so family-default drafts still recommend the rep's archetype)
  // instead of re-reading the raw `vehicle.draft.cloneSource`. The
  // precedence contract (lineage id wins over rocketStore.selectedId)
  // is unchanged; the cloneSource read moved into the helper.
  it('computes resolvedRocketId via resolveLineagePresetId → rocketStore.selectedId precedence', () => {
    expect(RAIL_SRC).toMatch(/const\s+resolvedRocketId\s*=\s*computed/)
    expect(RAIL_SRC).toMatch(/resolveLineagePresetId\(\s*vehicle\.draft\s*\)/)
    expect(RAIL_SRC).toMatch(/rocketStore\.selectedId/)
  })

  it('computes applicableArchetypes from rocketStore.propertiesById', () => {
    expect(RAIL_SRC).toMatch(/const\s+applicableArchetypes\s*=\s*computed/)
    expect(RAIL_SRC).toMatch(/applicable_launcher_types/)
  })

  it('uses tri-state compatibility and keeps missing authority pending', () => {
    expect(RAIL_SRC).toMatch(/type\s+LauncherCompatibilityState/)
    expect(RAIL_SRC).toMatch(/const\s+compatibilityState\s*=\s*computed/)
    expect(RAIL_SRC).toMatch(/apps\.length\s*===\s*0[\s\S]*?return\s+['"]pending['"]/)
    expect(RAIL_SRC).toMatch(/const\s+isIncompatible\s*=\s*computed/)
  })

  it('composerRocketSpec returns null on Rule #18 mismatch (rocket hidden)', () => {
    expect(RAIL_SRC).toMatch(
      /const\s+composerRocketSpec\s*=\s*computed[\s\S]*?if\s*\(\s*isIncompatible\.value\s*\)\s+return\s+null/,
    )
  })

  it('launcherConfig auto-scales via deriveLauncherConfigForRocket when compatible', () => {
    expect(RAIL_SRC).toMatch(
      /const\s+launcherConfig\s*=\s*computed[\s\S]*?deriveLauncherConfigForRocket/,
    )
  })

  it('launcherConfig uses a bounded reference profile for incompatible combos', () => {
    expect(RAIL_SRC).toMatch(
      /const\s+base\s*=\s*compatibilityState\.value\s*!==\s*['"]compatible['"]\s*\?\s*representativeLauncherConfig\(\s*archetype,\s*explicitConfig\s*\)/,
    )
  })

  it('incompatible or unset launchers suspend the ballistic source', () => {
    expect(RAIL_SRC).toMatch(
      /if\s*\([\s\S]*?compatibilityState\.value\s*!==\s*['"]compatible['"][\s\S]*?launcherType\.value\s*===\s*null[\s\S]*?suspendBallisticPreview\(\)/,
    )
  })

  it('rule18Banner names the rocket id + the compatible archetypes', () => {
    // J-R7.RULE94 i18n closure: the banner copy moved from inline
    // literals into the `launchRail.*` catalog (messages.ts). The
    // component now composes the banner via i18n keys, interpolating
    // the rocket id + the applicable-archetype list. Assert the
    // i18n-driven contract instead of the (now-relocated) literal
    // "Compatible archetypes" string.
    expect(RAIL_SRC).toMatch(/const\s+rule18Banner\s*=\s*computed/)
    // Title + detail copy sourced from the launchRail i18n namespace.
    expect(RAIL_SRC).toMatch(/t\(\s*['"]launchRail\.incompatibleTitle['"]/)
    expect(RAIL_SRC).toMatch(/t\(\s*['"]launchRail\.incompatibleDetail['"]/)
    // Both interpolation params surfaced: the rocket id + the
    // compatible-archetype list (from applicableArchetypes).
    expect(RAIL_SRC).toMatch(/rocketId/)
    expect(RAIL_SRC).toMatch(/applicableArchetypes/)
  })

  it('renders the banner aside with data-testid="launcher-rule18-banner"', () => {
    expect(RAIL_SRC).toMatch(/data-testid="launcher-rule18-banner"/)
    // Only shown when the banner computed returns non-null.
    expect(RAIL_SRC).toMatch(/v-if="rule18Banner"/)
  })

  it('viewport gains a danger ring when incompatible (visual cue)', () => {
    expect(RAIL_SRC).toMatch(/isIncompatible\s*\?\s*['"]ring-1\s+ring-danger\/40['"]/)
  })
})

describe('Page23LaunchSetup — viewer extraction (J-R7.21.22)', () => {
  it('no longer imports the LauncherComposer (delegated to the rail)', () => {
    expect(PAGE_SRC).not.toMatch(
      /import\s+LauncherComposer\s+from\s+['"]@\/components\/wizard\/launchers\/LauncherComposer\.vue['"]/,
    )
  })

  it('no longer imports vehicleDraftToSpec or RocketSpec (rail owns them)', () => {
    expect(PAGE_SRC).not.toMatch(/vehicleDraftToSpec/)
    expect(PAGE_SRC).not.toMatch(
      /import\s+type\s*\{\s*RocketSpec\s*\}\s*from\s*['"]@\/types\/rocket['"]/,
    )
  })

  it('keeps the picker + Rule #18 hint + BaseLauncherForm in the centre column', () => {
    expect(PAGE_SRC).toMatch(
      /import\s+LauncherTypePicker\s+from\s+['"]@\/components\/wizard\/launchers\/LauncherTypePicker\.vue['"]/,
    )
    expect(PAGE_SRC).toMatch(
      /import\s+BaseLauncherForm\s+from\s+['"]@\/components\/wizard\/launchers\/BaseLauncherForm\.vue['"]/,
    )
    expect(PAGE_SRC).toMatch(/data-testid="applicable-launcher-hint"/)
  })

  it('no longer renders the launcher-viewport surface (it lives on the rail now)', () => {
    expect(PAGE_SRC).not.toMatch(/data-testid="launcher-viewport"/)
  })
})
