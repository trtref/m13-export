// SPDX-License-Identifier: Apache-2.0
// web/src/views/stage4/__tests__/stage4_rule89_banner_sweep.spec.ts
//
// Rule #89 banner-sweep coverage proof — every Stage 4 surface that
// displays run results MUST mount <RunVehicleMismatchBanner>. Without
// this sweep, the F-EXPERT-D4 catastrophic gap recurs on the surfaces
// the banner forgot.
//
// Founded J-EXPERT-D4.RULE89 (2026-06-05).
//
// J-STAGE4-LIVE.PHASE-2 (2026-06-06) — Stage 4 collapsed to Cinema.
// The other 4 surfaces (Map, Review, Compare, Run) were retired:
//   * Map/Compare features migrated into the GNC Live Lab live
//     comparison panel (Rule #85 single-engine fix).
//   * Review's strict sign-off moved to Stage 5 Verify (Rule #50/#75
//     architectural correction, J-PIPELINE.G6).
// The sweep now covers the one surviving surface (Cinema) — the
// follow-up wider sweep `disclosure-proximity-wider-sweep-pending`
// in MOCK_DEBT.yaml will route the banner to Stage 5 + Stage 8.
//
//   Page 4.4 Cinema      ← 3D mesh + WASM live HUD; the founding
//                          surface for F-EXPERT-D4 / D2.

import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const SURFACES: { name: string; file: string }[] = [
  { name: 'Page 4.4 Cinema', file: '../Page44Cinema.vue' },
]

const IMPORT_RE =
  /import\s+RunVehicleMismatchBanner\s+from\s+['"]@\/components\/verify\/RunVehicleMismatchBanner\.vue['"]/

/**
 * Restrict ordering scans to the SFC `<template>` block. The `<script>`
 * block often mentions component names inside docstrings + import
 * lines — those are NOT real mounts and a naive `indexOf` flips the
 * assertions.
 */
function templateBlock(src: string): string {
  const m = src.match(/<template[^>]*>([\s\S]*?)<\/template>/)
  return m ? m[1] : src
}

describe('Rule #89 banner sweep — Stage 4 surfaces', () => {
  for (const surface of SURFACES) {
    describe(surface.name, () => {
      const src = readFileSync(resolve(__dirname, surface.file), 'utf-8')
      const tpl = templateBlock(src)

      it('imports RunVehicleMismatchBanner from the canonical path', () => {
        expect(src).toMatch(IMPORT_RE)
      })

      it('mounts <RunVehicleMismatchBanner> in the template', () => {
        expect(src).toContain('<RunVehicleMismatchBanner')
      })

      it('wires @re-run="onRerunRequested"', () => {
        expect(src).toMatch(
          /<RunVehicleMismatchBanner[^>]*@re-run\s*=\s*"onRerunRequested"/,
        )
      })

      it('mounts the Rule #89 banner BEFORE the Rule #73 staleness banner', () => {
        const mismatchIdx = tpl.indexOf('<RunVehicleMismatchBanner')
        const staleIdx = tpl.indexOf('<RunStalenessBanner')
        // Both MUST be present on every Stage 4 surface; without both,
        // the layered safety net has a hole.
        expect(mismatchIdx).toBeGreaterThanOrEqual(0)
        expect(staleIdx).toBeGreaterThanOrEqual(0)
        // Rule #89 ranks higher (vehicle SWITCH > version BUMP on the
        // confusion-severity scale), so it must visually come first.
        expect(mismatchIdx).toBeLessThan(staleIdx)
      })

    })
  }
})
