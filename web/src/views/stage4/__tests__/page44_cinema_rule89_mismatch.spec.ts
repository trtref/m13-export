// SPDX-License-Identifier: Apache-2.0
// web/src/views/stage4/__tests__/page44_cinema_rule89_mismatch.spec.ts
//
// Rule #89 Cinema integration — source-text proof that Page44Cinema
// mounts <RunVehicleMismatchBanner> AND that the hudSource ladder
// gives `mismatch-vehicle` strict priority over every other variant.
//
// Founded J-EXPERT-D4.RULE89 (2026-06-05). Closes F-EXPERT-D4 at the
// Cinema surface specifically (the highest-traffic operator surface
// + the one that mounts both the 3D mesh AND the WASM live-physics,
// so it is the most likely place a vehicle SWITCH gets missed).

import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const CINEMA_PATH = resolve(__dirname, '../Page44Cinema.vue')

function readCinema(): string {
  return readFileSync(CINEMA_PATH, 'utf-8')
}

/**
 * Return only the contents of the SFC `<template>` block. The script
 * block contains docstrings + import lines that mention component
 * names — they are NOT real mounts, but a naive `indexOf('<SimHud ')`
 * scan picks them up and inverts the ordering assertions. Restricting
 * to the template block matches what the operator actually sees.
 */
function templateBlock(src: string): string {
  const m = src.match(/<template[^>]*>([\s\S]*?)<\/template>/)
  return m ? m[1] : src
}

describe('Page 4.4 Cinema — Rule #89 banner mount', () => {
  it('imports RunVehicleMismatchBanner from the canonical path', () => {
    const src = readCinema()
    expect(src).toMatch(
      /import\s+RunVehicleMismatchBanner\s+from\s+['"]@\/components\/verify\/RunVehicleMismatchBanner\.vue['"]/,
    )
  })

  it('mounts <RunVehicleMismatchBanner> in the template', () => {
    expect(readCinema()).toContain('<RunVehicleMismatchBanner ')
  })

  it('wires @re-run="onRerunRequested" so the button routes the operator', () => {
    expect(readCinema()).toMatch(
      /<RunVehicleMismatchBanner[^>]*@re-run\s*=\s*"onRerunRequested"/,
    )
  })

  // J-CINEMA.RERUN-FIX (2026-06-17) — the handler must RE-RUN in place via
  // sim.startMockRun() (Cinema is the sole run surface now), NOT route to the
  // retired `stage4.run` route that no longer exists in the router.
  it('onRerunRequested re-runs in place and does NOT push the dead stage4.run route', () => {
    const src = readCinema()
    const start = src.indexOf('async function onRerunRequested')
    expect(start).toBeGreaterThanOrEqual(0)
    const body = src.slice(start, start + 400)
    expect(body).toMatch(/await\s+sim\.startMockRun\(\)/)
    expect(src).not.toMatch(/name:\s*['"]stage4\.run['"]/)
  })

  it('mounts the banner BEFORE the SimHud canvas (loudest signal first)', () => {
    const tpl = templateBlock(readCinema())
    const bannerIdx = tpl.indexOf('<RunVehicleMismatchBanner')
    // `<SimHud` may be followed by whitespace OR newline — match either
    // by anchoring on the bare tag name without a trailing token.
    const hudMatch = tpl.search(/<SimHud[\s\n]/)
    expect(bannerIdx).toBeGreaterThanOrEqual(0)
    expect(hudMatch).toBeGreaterThanOrEqual(0)
    expect(bannerIdx).toBeLessThan(hudMatch)
  })

  it('mounts the banner BEFORE RunStalenessBanner (Rule #89 ranks higher than Rule #73)', () => {
    const tpl = templateBlock(readCinema())
    const mismatchIdx = tpl.indexOf('<RunVehicleMismatchBanner')
    const staleIdx = tpl.indexOf('<RunStalenessBanner')
    expect(mismatchIdx).toBeGreaterThanOrEqual(0)
    expect(staleIdx).toBeGreaterThanOrEqual(0)
    expect(mismatchIdx).toBeLessThan(staleIdx)
  })
})

describe('Page 4.4 Cinema — Rule #89 hudSource ladder', () => {
  it('checks runVehicleMismatched BEFORE every other variant', () => {
    const src = readCinema()
    // The hudSource computed must consult `sim.runVehicleMismatched`
    // FIRST so the inline chip is RED whenever there is a switch,
    // even if Rule #85 visual-physics decoupling is ALSO active.
    expect(src).toContain('if (sim.runVehicleMismatched) return \'mismatch-vehicle\' as const')
  })

  it('the mismatch check appears BEFORE the live-default check in the ladder', () => {
    const src = readCinema()
    const mismatchCheck = src.indexOf('runVehicleMismatched')
    const liveDefaultCheck = src.indexOf('visualPhysicsDecoupled.value')
    expect(mismatchCheck).toBeGreaterThanOrEqual(0)
    expect(liveDefaultCheck).toBeGreaterThanOrEqual(0)
    expect(mismatchCheck).toBeLessThan(liveDefaultCheck)
  })

  it('the mismatch check appears BEFORE the staleness check in the ladder', () => {
    const src = readCinema()
    // Find the hudSource computed block. The first occurrence of
    // `runVehicleMismatched` is the discriminator we care about.
    const hudSourceBlock = src.slice(src.indexOf('const hudSource'))
    const mismatchIdx = hudSourceBlock.indexOf('runVehicleMismatched')
    const staleIdx = hudSourceBlock.indexOf('runResultIsStale')
    expect(mismatchIdx).toBeGreaterThanOrEqual(0)
    expect(staleIdx).toBeGreaterThanOrEqual(0)
    expect(mismatchIdx).toBeLessThan(staleIdx)
  })
})
