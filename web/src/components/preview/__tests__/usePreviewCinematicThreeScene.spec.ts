// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 5G -- source-level contract for the cinematic Three.js host.

import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import { describe, expect, it } from 'vitest'

const WEB_ROOT = resolve(__dirname, '..', '..', '..')
const SRC = readFileSync(
  resolve(WEB_ROOT, 'components/preview/usePreviewCinematicThreeScene.ts'),
  'utf-8',
)

describe('usePreviewCinematicThreeScene', () => {
  it('centralizes scene, camera, and renderer creation for PreviewCinematic', () => {
    expect(SRC).toMatch(/const scene = new THREE\.Scene\(\)/)
    expect(SRC).toMatch(/new THREE\.PerspectiveCamera\(38, 1, 0\.05, 4000\)/)
    expect(SRC).toMatch(/camera\.position\.set\(3\.2, 1\.4, 3\.2\)/)
    expect(SRC).toMatch(/camera\.lookAt\(0, 0, 0\)/)
    expect(SRC).toMatch(/const renderer = new THREE\.WebGLRenderer\(\{/)
    expect(SRC).toMatch(/canvas,\s*\n\s*antialias: true,\s*\n\s*alpha: false,\s*\n\s*powerPreference: 'high-performance'/)
  })

  it('applies quality-driven DPR and shadow-map setup', () => {
    expect(SRC).toMatch(/renderer\.setPixelRatio\(Math\.min\(maxDpr, window\.devicePixelRatio \|\| 1\)\)/)
    expect(SRC).toMatch(/if \(shadows\) \{/)
    expect(SRC).toMatch(/renderer\.shadowMap\.enabled = true/)
    expect(SRC).toMatch(/renderer\.shadowMap\.type = THREE\.PCFSoftShadowMap/)
  })

  it('returns an idempotent renderer dispose hook', () => {
    expect(SRC).toMatch(/let disposed = false/)
    expect(SRC).toMatch(/if \(disposed\) return/)
    expect(SRC).toMatch(/renderer\.dispose\(\)/)
    expect(SRC).toMatch(/return \{\s*\n\s*scene,\s*\n\s*camera,\s*\n\s*renderer,\s*\n\s*dispose,/)
  })
})
