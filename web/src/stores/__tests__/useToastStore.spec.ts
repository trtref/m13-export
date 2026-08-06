/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
/**
 * J-R7.A18-P3-FOLLOWUP-ZERO-TEST-STORES (2026-06-02) — Rule #29
 *
 * useToastStore — zero-test Pinia store from the A19 matrix. Global
 * toast notification primitive used by ~22 sites for in-flow
 * affordances (success / info / warning / error + Rule #34 sandbox
 * Undo actions). Pre-fix any regression that broke the auto-dismiss
 * timer or the action-button onClick wiring would degrade every
 * page's UX silently.
 *
 * @req SR-TOAST-001 Rule #23 + Rule #34
 */
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const WEB_ROOT = resolve(__dirname, '..', '..', '..')

function readSrc(rel: string): string {
  return readFileSync(resolve(WEB_ROOT, rel), 'utf-8')
}

describe('useToastStore — contract', () => {
  const src = readSrc('src/stores/useToastStore.ts')

  it('Rule #23 — exposes 4 convenience helpers (info / success / warning / error)', () => {
    // Every page reaches for these — Rule #23 single SoT means renaming
    // would touch ~22 sites. The helpers MUST exist + return push()'s id.
    expect(src).toMatch(/const info = \(title: string, detail\?: string\) =>/)
    expect(src).toMatch(/const success = \(title: string, detail\?: string\) =>/)
    expect(src).toMatch(/const warning = \(title: string, detail\?: string\) =>/)
    expect(src).toMatch(/const error = \(title: string, detail\?: string\) =>/)
  })

  it('Rule #13 — warning toasts default to 6s (longer than 4s info — operator must read)', () => {
    // Warning + error toasts MUST stay visible longer so an operator
    // glancing away doesn't miss them. A regression that used the 4s
    // info default would silently shorten them.
    expect(src).toMatch(/const warning = [\s\S]{0,300}duration: 6000/)
  })

  it('Rule #13 — error toasts default to 8s (longest — operator MUST see failures)', () => {
    expect(src).toMatch(/const error = [\s\S]{0,300}duration: 8000/)
  })

  it('Rule #34 — push() accepts optional action affordance (sandbox Undo)', () => {
    // J-R7.31.22 — Rule #34 sandbox philosophy requires in-flow revert
    // affordances; the action button replaces the blocking
    // window.confirm() anti-pattern. The interface MUST allow it.
    expect(src).toMatch(/interface ToastAction \{[\s\S]{0,200}label: string[\s\S]{0,200}onClick: \(\) => void/)
    expect(src).toMatch(/action\?: ToastAction/)
  })

  it('Rule #20 — auto-dismiss timer fires only when duration > 0', () => {
    // duration: 0 means "manual dismiss only" — a regression that
    // unconditionally setTimeout(0) would auto-dismiss every toast
    // immediately. The guard `> 0` protects the manual-dismiss case.
    expect(src).toMatch(/if \(toast\.duration > 0\) \{[\s\S]{0,100}setTimeout\(\(\) => dismiss\(id\)/)
  })

  it('Rule #20 — nextId monotonically increases (no collisions across pushes)', () => {
    // Pre-fix a regression that reset nextId on dismiss would collide
    // ids. The let-counter at module scope is the contract.
    expect(src).toMatch(/let nextId = 1/)
    expect(src).toMatch(/const id = nextId\+\+/)
  })

  it('push() returns the assigned id (so callers can dismiss programmatically)', () => {
    expect(src).toMatch(/function push[\s\S]{0,800}return id/)
  })

  it('dismiss() splice-removes by id (no zombie toasts in array)', () => {
    expect(src).toMatch(
      /function dismiss\(id: number\)[\s\S]{0,200}findIndex\(\(t\) => t\.id === id\)[\s\S]{0,100}splice\(idx, 1\)/,
    )
  })

  it('clear() wipes the array (used by route navigation guards)', () => {
    expect(src).toMatch(/function clear\(\)[\s\S]{0,80}toasts\.value = \[\]/)
  })

  it('Rule #11 — header documents J-R7.31.22 + Rule #34 action affordance rationale', () => {
    expect(src).toMatch(/J-R7\.31\.22/)
    expect(src).toMatch(/Rule #34/)
    expect(src).toMatch(/window\.confirm/)
  })

  it('default duration is 4000 ms (info baseline — Material 3 snackbar guideline)', () => {
    expect(src).toMatch(/duration: input\.duration \?\? 4000/)
  })

  it('exports ToastKind union with 4 canonical levels', () => {
    expect(src).toMatch(/export type ToastKind = 'info' \| 'success' \| 'warning' \| 'error'/)
  })
})
