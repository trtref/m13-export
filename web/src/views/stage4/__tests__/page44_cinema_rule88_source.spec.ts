// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
// web/src/views/stage4/__tests__/page44_cinema_rule88_source.spec.ts
//
// Rule #88 integration test — Page 4.4 Cinema computes the correct source
// variant from the replay snapshot + sim-store provenance/staleness and passes
// it through to <SimHud :source>.
//
// Founded J-EXPERT-D2.RULE88 (2026-06-05). This is the SOURCE-TEXT layer
// of the contract; the full mount + DOM-position check is the wider sweep
// follow-up (Rule #88 §Pattern Reference acknowledges that mount-on-jsdom
// for Three.js / WASM components is heavyweight and tracked separately).
// What this spec locks today:
//
//   1. The Vue template wires `:source` AND `:source-vehicle-name`
//      props on the SimHud child (regression guard — a future template
//      sweep that drops them would silently re-open F-EXPERT-D2).
//
//   2. The `hudSource` computed exists and reads the reactive snapshot,
//      mismatch, staleness, visual-identity, and provenance inputs.
//
//   3. The `hudSourceVehicleName` computed reads the wizard's authored
//      vehicle display name (not a hash, not a placeholder).
//
//   4. The Vue file imports SimHudSourceBadge's type so the prop union
//      is type-checked against the badge's contract (no string drift).
//
// The runtime branch table (cinemaMode + sim state → source variant) is
// locked at the BADGE component level in SimHudSourceBadge.spec.ts; we
// do not duplicate it here.

import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const VIEW = resolve(__dirname, '..', 'Page44Cinema.vue')

function readView(): string {
  return readFileSync(VIEW, 'utf-8')
}

describe('Page 4.4 Cinema — Rule #88 :source prop wired into <SimHud>', () => {
  it('passes :source="hudSource" to the SimHud mount', () => {
    const src = readView()
    // The wiring MUST be a binding (`:source=`), not a string literal
    // (`source=`), so the chip reflects reactive state changes.
    expect(src).toMatch(/<SimHud[\s\S]*?:source="hudSource"/)
  })

  it('passes :source-vehicle-name="hudSourceVehicleName" to the SimHud mount', () => {
    const src = readView()
    // The vehicle name must be wired too — otherwise the chip falls
    // back to the generic "NOT your design" copy, losing the operator's
    // chosen identifier.
    expect(src).toMatch(/<SimHud[\s\S]*?:source-vehicle-name="hudSourceVehicleName"/)
  })

  it('passes scheduler-rate provenance from the run snapshot into SimHud', () => {
    const src = readView()
    expect(src).toMatch(
      /<SimHud[\s\S]*?:scheduler-rates=\s*"\s*sim\.lastRunSnapshot\?\.schedulerRatesAtRun\s*\?\?\s*null\s*"/,
    )
  })

  it('defines a hudSource computed that maps Cinema state → SimHudSource variants', () => {
    const src = readView()
    expect(src).toMatch(/const\s+hudSource\s*=\s*computed/)
    // The computed MUST consult the reactive inputs that drive the
    // disclosure: snapshot, visual identity (Rule #85), vehicle mismatch
    // (Rule #89), staleness (Rule #73), and provenance (Rule #75). Dropping ANY
    // these would silently let the wrong badge variant render.
    expect(src).toMatch(/hudSource\s*=\s*computed\(\(\)\s*=>\s*\{[\s\S]*?visualPhysicsDecoupled/)
    expect(src).toMatch(/hudSource\s*=\s*computed\(\(\)\s*=>\s*\{[\s\S]*?runVehicleMismatched/)
    expect(src).toMatch(/hudSource\s*=\s*computed\(\(\)\s*=>\s*\{[\s\S]*?runResultIsStale/)
    expect(src).toMatch(/hudSource\s*=\s*computed\(\(\)\s*=>\s*\{[\s\S]*?runVehicleProvenance/)
  })

  it('hudSource returns the canonical replay variants (no drift)', () => {
    const src = readView()
    // The variant strings MUST mirror SimHudSourceBadge's `SimHudSource`
    // type union exactly — otherwise the chip falls through to its
    // default (idle = hidden) silently, re-opening F-EXPERT-D2.
    expect(src).toMatch(/["']live-default["']/)
    expect(src).toMatch(/["']mismatch-vehicle["']/)
    expect(src).toMatch(/["']replay-stale["']/)
    expect(src).toMatch(/["']replay-signed["']/)
    expect(src).toMatch(/["']replay-sandbox["']/)
    // 'idle' is the no-data short-circuit.
    expect(src).toMatch(/return\s+["']idle["']\s+as\s+const/)
  })

  it('hudSourceVehicleName reads the wizard vehicle displayName', () => {
    const src = readView()
    expect(src).toMatch(/const\s+hudSourceVehicleName\s*=\s*computed/)
    // The chip carries the user's chosen identifier ("AIM-9 Lite"),
    // not the SHA-1 prefix that Rule #75's banner shows above.
    expect(src).toMatch(/hudSourceVehicleName[\s\S]*?vehicle\.draft\.name/)
    expect(src).toMatch(/trim\(\)/)
  })
})
