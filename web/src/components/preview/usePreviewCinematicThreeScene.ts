// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 5G -- reusable Three.js scene/camera/renderer host.

import * as THREE from 'three'

export interface BuildPreviewCinematicThreeSceneOptions {
  canvas: HTMLCanvasElement
  maxDpr: number
  shadows: boolean
  /**
   * J-CINEMA-HYBRID — transparent renderer so a Cesium real-world globe behind
   * the canvas shows through. The vehicle + effects (plume/glow/trail) still
   * render; only the procedural sky/ground world is skipped by the caller.
   */
  transparent?: boolean
}

export interface BuiltPreviewCinematicThreeScene {
  readonly scene: THREE.Scene
  readonly camera: THREE.PerspectiveCamera
  readonly renderer: THREE.WebGLRenderer
  dispose: () => void
}

export function buildPreviewCinematicThreeScene(
  options: BuildPreviewCinematicThreeSceneOptions,
): BuiltPreviewCinematicThreeScene {
  const { canvas, maxDpr, shadows, transparent = false } = options

  const scene = new THREE.Scene()

  // The cinematic world uses a sky dome + distant ground; keep the far plane
  // high enough that the horizon never clips during chase/orbit camera moves.
  const camera = new THREE.PerspectiveCamera(38, 1, 0.05, 4000)
  camera.position.set(3.2, 1.4, 3.2)
  camera.lookAt(0, 0, 0)

  const renderer = new THREE.WebGLRenderer({
    canvas,
    antialias: true,
    alpha: transparent,
    premultipliedAlpha: !transparent,
    powerPreference: 'high-performance',
  })
  renderer.setPixelRatio(Math.min(maxDpr, window.devicePixelRatio || 1))
  if (transparent) {
    // Fully transparent clear so the Cesium world behind is visible; the
    // vehicle + effects composite over it.
    renderer.setClearColor(0x000000, 0)
  }

  if (shadows) {
    renderer.shadowMap.enabled = true
    renderer.shadowMap.type = THREE.PCFSoftShadowMap
  }

  let disposed = false
  function dispose(): void {
    if (disposed) return
    disposed = true
    renderer.dispose()
  }

  return {
    scene,
    camera,
    renderer,
    dispose,
  }
}
