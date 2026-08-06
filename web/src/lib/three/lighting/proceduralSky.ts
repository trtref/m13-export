// SPDX-License-Identifier: Apache-2.0
// web/src/lib/three/lighting/proceduralSky.ts
//
// J-CINEMA-REALISM.2 — a PROCEDURAL outdoor sky environment map for image-based
// lighting (IBL), built entirely on the GPU with no external `.hdr` asset.
//
// Why not just `applyEnvironment(scene, 'studio')`? That path falls back to
// Three's `RoomEnvironment` when `studio.hdr` is absent (it always is here, by
// design — see hdrEnvironments.ts) — an INDOOR studio cube whose reflections
// read wrong on a rocket flying through open sky (cool grey walls instead of a
// warm sky + sun). This builder renders a tiny gradient-sky scene (sky → horizon
// → ground bounce + a bright sun disc) into a cubemap via `PMREMGenerator`, so
// the rocket skin reflects the ACTUAL sky it is flying through and the diffuse
// fill matches the visible dome. Offline + deterministic (no network, no
// Math.random), so CI renders it identically.

import * as THREE from 'three'

export interface SkyEnvironmentOptions {
  /** Sky colour at the horizon band. */
  horizonColor?: THREE.ColorRepresentation
  /** Sky colour straight overhead. */
  zenithColor?: THREE.ColorRepresentation
  /** Ground-bounce colour reflected into the lower hemisphere. */
  groundColor?: THREE.ColorRepresentation
  /** Sun (key highlight) colour. */
  sunColor?: THREE.ColorRepresentation
  /** Sun direction (normalised internally). Higher Y = higher sun. */
  sunDirection?: THREE.Vector3
}

export interface BuiltSkyEnvironment {
  /** Pre-filtered environment texture — assign to `scene.environment`. */
  texture: THREE.Texture
  /** Free the GPU render target. */
  dispose(): void
}

/**
 * Build a pre-filtered sky environment map for `scene.environment`.
 *
 * The caller owns lifetime: assign `.texture` to `scene.environment` and call
 * `.dispose()` on unmount (after detaching it from the scene).
 */
export function buildSkyEnvironment(
  renderer: THREE.WebGLRenderer,
  opts: SkyEnvironmentOptions = {},
): BuiltSkyEnvironment {
  const cHor = new THREE.Color(opts.horizonColor ?? 0xb8cfe6)
  const cZen = new THREE.Color(opts.zenithColor ?? 0x3b74b8)
  const cGround = new THREE.Color(opts.groundColor ?? 0x55603f)
  const cSun = new THREE.Color(opts.sunColor ?? 0xfff2da)
  const sunDir = (opts.sunDirection ?? new THREE.Vector3(0.45, 0.85, 0.35))
    .clone()
    .normalize()

  const envScene = new THREE.Scene()
  const owned: Array<{ dispose(): void }> = []

  // ── Gradient sky sphere (rendered from the inside). Per-vertex colour:
  //    zenith→horizon above the horizon, horizon→ground-bounce below it. The
  //    lower-hemisphere ground tint is what gives the rocket's underside a
  //    natural warm fill instead of black. ─────────────────────────────────
  const skyGeo = new THREE.SphereGeometry(50, 48, 24)
  const pos = skyGeo.attributes.position
  const colors = new Float32Array(pos.count * 3)
  const tmp = new THREE.Color()
  for (let i = 0; i < pos.count; i += 1) {
    const h = pos.getY(i) / 50 // -1 (nadir) … +1 (zenith)
    if (h >= 0) {
      tmp.copy(cHor).lerp(cZen, Math.pow(h, 0.5))
    } else {
      tmp.copy(cHor).lerp(cGround, Math.pow(-h, 0.5))
    }
    colors[i * 3] = tmp.r
    colors[i * 3 + 1] = tmp.g
    colors[i * 3 + 2] = tmp.b
  }
  skyGeo.setAttribute('color', new THREE.BufferAttribute(colors, 3))
  const skyMat = new THREE.MeshBasicMaterial({
    vertexColors: true,
    side: THREE.BackSide,
  })
  envScene.add(new THREE.Mesh(skyGeo, skyMat))
  owned.push(skyGeo, skyMat)

  // ── Sun disc — a bright unlit sphere in the sun direction. It seeds the
  //    specular highlight on the rocket skin + the key direction of the
  //    pre-filtered diffuse. White-clamped (LDR), which still reads as a clear
  //    key against the cooler sky. ───────────────────────────────────────────
  const sunGeo = new THREE.SphereGeometry(3.0, 24, 24)
  const sunMat = new THREE.MeshBasicMaterial({ color: cSun })
  const sunMesh = new THREE.Mesh(sunGeo, sunMat)
  sunMesh.position.copy(sunDir).multiplyScalar(46)
  envScene.add(sunMesh)
  owned.push(sunGeo, sunMat)

  const pmrem = new THREE.PMREMGenerator(renderer)
  // A little blur (sigma) softens the gradient banding into a smooth IBL.
  const target = pmrem.fromScene(envScene, 0.04, 0.1, 100)
  pmrem.dispose()
  for (const o of owned) o.dispose()

  return {
    texture: target.texture,
    dispose() {
      target.dispose()
    },
  }
}
