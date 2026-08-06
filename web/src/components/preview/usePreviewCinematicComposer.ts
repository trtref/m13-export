// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 5E -- reusable composer/post-processing host for PreviewCinematic.

import * as THREE from 'three'

import type { GraphicsQuality } from '@/composables/useGraphicsSettings'
import type { HeatShimmer } from '@/lib/three/effects'
import {
  buildComposer,
  configureRenderer as configureThreeRenderer,
  type BuiltComposer,
} from '@/lib/three/postFx/composer'

export interface UsePreviewCinematicComposerOptions {
  canvas: () => HTMLCanvasElement | null
  scene: () => THREE.Scene | null
  camera: () => THREE.PerspectiveCamera | null
  renderer: () => THREE.WebGLRenderer | null
  quality: () => GraphicsQuality
  heatShimmer: () => HeatShimmer | null
  /** J-CINEMA-HYBRID — transparent composite (over the Cesium world). */
  transparent?: () => boolean
}

export interface PreviewCinematicComposerHost {
  configureRenderer: () => void
  rebuild: () => void
  resize: () => void
  render: () => void
  dispose: () => void
  isReady: () => boolean
}

export function usePreviewCinematicComposer(
  options: UsePreviewCinematicComposerOptions,
): PreviewCinematicComposerHost {
  let builtComposer: BuiltComposer | null = null

  function getDimensions(): { width: number; height: number } | null {
    const canvas = options.canvas()
    if (!canvas) return null
    const parent = canvas.parentElement
    const width = parent?.clientWidth ?? canvas.clientWidth
    const height = parent?.clientHeight ?? canvas.clientHeight
    if (width === 0 || height === 0) return null
    return { width, height }
  }

  function configureRenderer(): void {
    const renderer = options.renderer()
    if (!renderer) return
    configureThreeRenderer(renderer, { exposure: 1.05 })
  }

  function rebuild(): void {
    const scene = options.scene()
    const camera = options.camera()
    const renderer = options.renderer()
    const dimensions = getDimensions()
    if (!scene || !camera || !renderer || !dimensions) return

    builtComposer?.dispose()
    const quality = options.quality()
    const transparent = options.transparent?.() ?? false
    builtComposer = buildComposer({
      scene,
      camera,
      renderer,
      width: dimensions.width,
      height: dimensions.height,
      quality,
      bloomStrength: 0.32,
      bloomThreshold: 0.92,
      // J-CINEMA-REALISM.3 -- motion blur on ultra/high only. The chase camera
      // keeps the rocket roughly centred, so the smear lands on the world
      // streaking past while the airframe stays crisp. Skipped when transparent
      // (it would ghost against the Cesium world).
      motionBlur: !transparent && (quality === 'ultra' || quality === 'high'),
      transparent,
    })

    const heatShimmer = options.heatShimmer()
    if (
      !transparent &&
      heatShimmer != null &&
      (quality === 'ultra' || quality === 'high')
    ) {
      const passes = builtComposer.composer.passes
      const outputIdx = passes.length - 1
      builtComposer.composer.insertPass(heatShimmer.pass, outputIdx)
    }
  }

  function resize(): void {
    const renderer = options.renderer()
    const camera = options.camera()
    const dimensions = getDimensions()
    if (!renderer || !camera || !dimensions) return

    renderer.setSize(dimensions.width, dimensions.height, false)
    builtComposer?.setSize(dimensions.width, dimensions.height)
    camera.aspect = dimensions.width / dimensions.height
    camera.updateProjectionMatrix()
  }

  function render(): void {
    builtComposer?.composer.render()
  }

  function dispose(): void {
    builtComposer?.dispose()
    builtComposer = null
  }

  function isReady(): boolean {
    return builtComposer != null
  }

  return {
    configureRenderer,
    rebuild,
    resize,
    render,
    dispose,
    isReady,
  }
}
