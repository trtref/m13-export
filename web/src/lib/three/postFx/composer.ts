/**
 * R-PBR.A3 — EffectComposer factory tied to graphics quality presets.
 *
 * Builds an `EffectComposer` whose pass list adapts to the runtime
 * quality level:
 *
 *   ultra   → ACES tone map + SSAO + bloom + output
 *   high    → ACES tone map +       bloom + output
 *   medium  → ACES tone map +              output      (no SSAO/bloom)
 *   low     → bare RenderPass +           output       (DOM-only HUDs)
 *
 * The shape lets each consumer (RocketComposer, HardwareTwin, Cinema)
 * call one factory + reactive recompute when the user changes quality
 * — no manual pass juggling per component.
 *
 * @see https://threejs.org/docs/#manual/en/introduction/Useful-links — postprocessing
 */
import * as THREE from 'three'
import { EffectComposer } from 'three/examples/jsm/postprocessing/EffectComposer.js'
import { OutputPass } from 'three/examples/jsm/postprocessing/OutputPass.js'
import { RenderPass } from 'three/examples/jsm/postprocessing/RenderPass.js'
import { SSAOPass } from 'three/examples/jsm/postprocessing/SSAOPass.js'
import { ShaderPass } from 'three/examples/jsm/postprocessing/ShaderPass.js'
import { ACESFilmicToneMappingShader } from 'three/examples/jsm/shaders/ACESFilmicToneMappingShader.js'
import { UnrealBloomPass } from 'three/examples/jsm/postprocessing/UnrealBloomPass.js'
import { AfterimagePass } from 'three/examples/jsm/postprocessing/AfterimagePass.js'

import type { GraphicsQuality } from '../../../composables/useGraphicsSettings'

// ---------------------------------------------------------------------------
// Options
// ---------------------------------------------------------------------------

export interface BuildComposerOptions {
  scene: THREE.Scene
  camera: THREE.Camera
  renderer: THREE.WebGLRenderer
  /** Pixel-space dimensions for SSAO + Bloom kernels. */
  width: number
  height: number
  quality: GraphicsQuality
  /** Override bloom strength (0..3). Default 0.55 (subtle). */
  bloomStrength?: number
  /** Override bloom threshold (0..1). Default 0.85 (only emissives). */
  bloomThreshold?: number
  /** Override SSAO kernel radius. Default 0.45. */
  ssaoRadius?: number
  /**
   * J-CINEMA-REALISM.3 — insert a frame-persistence motion-blur pass
   * (`AfterimagePass`). Off by default: only moving-camera surfaces (Cinema
   * replay) want it; static configurator/hardware-twin views would just ghost.
   * The caller (Cinema) gates this on quality (ultra/high only).
   */
  motionBlur?: boolean
  /**
   * Afterimage damping (0..1): fraction of the previous frame retained each
   * tick. Higher = longer streaks. Default 0.72 — a short speed smear that
   * dissolves quickly so the rocket stays crisp while the world streaks past.
   */
  motionBlurDamp?: number
  /**
   * J-CINEMA-HYBRID — keep the composited output transparent (RenderPass clears
   * with alpha 0) so a Cesium real-world globe behind the canvas shows through.
   * Bloom/SSAO/motion-blur are skipped in this mode because they composite
   * against an opaque black and would darken the transparent regions.
   */
  transparent?: boolean
}

export interface BuiltComposer {
  composer: EffectComposer
  /** Resize callback — call on window resize. */
  setSize: (w: number, h: number) => void
  /** Cleanup callback — call before discarding the renderer. */
  dispose: () => void
  /** Diagnostic — pass names enabled for the chosen quality. */
  passes: string[]
}

// ---------------------------------------------------------------------------
// Factory
// ---------------------------------------------------------------------------

/**
 * Build an EffectComposer for the given quality level. Always emits
 * `[RenderPass, …, OutputPass]`; the middle passes vary by quality.
 */
export function buildComposer(opts: BuildComposerOptions): BuiltComposer {
  const {
    scene, camera, renderer, width, height, quality,
    bloomStrength = 0.55,
    bloomThreshold = 0.85,
    ssaoRadius = 0.45,
    motionBlur = false,
    motionBlurDamp = 0.72,
    transparent = false,
  } = opts

  const composer = new EffectComposer(renderer)
  const passes: string[] = []

  // -- Always: RenderPass ----------------------------------------------
  const renderPass = new RenderPass(scene, camera)
  if (transparent) {
    // Clear the composer target with alpha 0 so empty scene regions stay
    // transparent and the Cesium world behind shows through.
    renderPass.clearAlpha = 0
  }
  composer.addPass(renderPass)
  passes.push('RenderPass')

  // -- Quality-dependent middle passes --------------------------------
  const ownedPasses: { dispose?: () => void }[] = []

  // Screen-space passes that composite against opaque black would darken the
  // transparent regions; skip them in transparent (hybrid-over-Cesium) mode.
  if (quality === 'ultra' && !transparent) {
    const ssao = new SSAOPass(scene, camera, width, height)
    ssao.kernelRadius = ssaoRadius
    composer.addPass(ssao)
    ownedPasses.push(ssao)
    passes.push('SSAOPass')
  }

  if (
    (quality === 'ultra' || quality === 'high' || quality === 'medium') &&
    !transparent
  ) {
    // ACES tone mapping — gives the cinematic look.
    const aces = new ShaderPass(ACESFilmicToneMappingShader)
    composer.addPass(aces)
    ownedPasses.push(aces)
    passes.push('ACESFilmicToneMappingPass')
  }

  if ((quality === 'ultra' || quality === 'high') && !transparent) {
    // Subtle bloom on emissive surfaces (rocket accent rings, exhaust glow).
    const bloom = new UnrealBloomPass(
      new THREE.Vector2(width, height),
      bloomStrength,
      0.4,
      bloomThreshold,
    )
    composer.addPass(bloom)
    ownedPasses.push(bloom)
    passes.push('UnrealBloomPass')
  }

  // -- Optional: motion blur (frame persistence) ----------------------
  // Inserted AFTER bloom (so streaks pick up the bloomed highlights) but
  // BEFORE the output/sRGB stage. Only when the caller opts in — moving-camera
  // surfaces (Cinema) want the speed smear; static views would just ghost.
  if (motionBlur) {
    const afterimage = new AfterimagePass(motionBlurDamp)
    composer.addPass(afterimage)
    ownedPasses.push(afterimage)
    passes.push('AfterimagePass')
  }

  // -- Always: OutputPass (sRGB conversion + final tone map) ----------
  const output = new OutputPass()
  composer.addPass(output)
  passes.push('OutputPass')

  return {
    composer,
    passes,
    setSize: (w: number, h: number) => {
      composer.setSize(w, h)
    },
    dispose: () => {
      composer.passes.forEach((p) => {
        const anyPass = p as { dispose?: () => void }
        if (typeof anyPass.dispose === 'function') {
          try {
            anyPass.dispose()
          } catch {
            /* tolerate */
          }
        }
      })
    },
  }
}

// ---------------------------------------------------------------------------
// Renderer setup helper
// ---------------------------------------------------------------------------

/**
 * Apply the renderer-side ACES setting + correct color space + a
 * sensible exposure. Caller still needs to attach a composer for the
 * full pipeline; this only configures the renderer's defaults.
 */
export function configureRenderer(
  renderer: THREE.WebGLRenderer,
  opts: { exposure?: number } = {},
): void {
  renderer.outputColorSpace = THREE.SRGBColorSpace
  renderer.toneMapping = THREE.ACESFilmicToneMapping
  renderer.toneMappingExposure = opts.exposure ?? 1.0
}
