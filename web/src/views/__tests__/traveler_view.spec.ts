/**
 * J-R2.8.7 — TravelerView source-shape + API contract tests.
 *
 * The view is a renderer over `/api/manufacturing/*`; the wire-shape
 * lock lives in `api/__tests__/manufacturing.spec.ts`. This spec locks
 * the consumer side:
 *
 *   1. The view imports the API client (no parallel fetch path).
 *   2. The view exposes the data-testid hooks the e2e suite + the
 *      operator-facing screenshots need.
 *   3. Every TravelerState renders through a unique CSS class.
 *
 * @req SR-MAN-003
 */
import { readFileSync } from 'node:fs'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, it, expect } from 'vitest'

import { stateClass } from '@/api/manufacturing'

const here = dirname(fileURLToPath(import.meta.url))
const viewSrc = readFileSync(
  resolve(here, '..', 'manufacturing', 'TravelerView.vue'),
  'utf8',
)

describe('TravelerView — API client import (Backend-First)', () => {
  it('imports the manufacturing API client', () => {
    expect(viewSrc).toMatch(/from\s+['"]@\/api\/manufacturing['"]/)
  })

  it('uses fetchTravelersList for the grid', () => {
    expect(viewSrc).toMatch(/fetchTravelersList/)
  })

  it('uses fetchTravelerHistory for the detail drawer', () => {
    expect(viewSrc).toMatch(/fetchTravelerHistory/)
  })

  it('does NOT directly hit axios.get/post (no parallel fetch path)', () => {
    expect(viewSrc).not.toMatch(/axios\.(get|post)/)
  })
})

describe('TravelerView — required data-testid hooks', () => {
  const REQUIRED_TESTIDS = [
    'traveler-view',
    'traveler-refresh',
    'traveler-grid',
    'traveler-detail',
    'traveler-detail-close',
    'traveler-chain',
    'traveler-loading',
    'traveler-empty',
    'traveler-error',
  ]
  it.each(REQUIRED_TESTIDS)('has data-testid="%s"', (id) => {
    expect(viewSrc).toContain(`data-testid="${id}"`)
  })
})

describe('TravelerView — render contract', () => {
  it('renders an empty banner when total === 0', () => {
    expect(viewSrc).toContain("traveler-empty")
    expect(viewSrc).toMatch(/list\.total\s*===\s*0/)
  })

  it('renders an error banner with retry button', () => {
    expect(viewSrc).toContain('traveler-error')
    expect(viewSrc).toContain('retry-btn')
  })

  it('binds the refresh button to loadList', () => {
    expect(viewSrc).toMatch(/@click="loadList"/)
  })

  it('renders an "Open" button per row that calls openDetail with the serial', () => {
    expect(viewSrc).toMatch(/openDetail\(unit\.jihad_serial\)/)
  })
})

describe('TravelerView — uses stateClass + stateLabel for every state', () => {
  it('binds :class to stateClass()', () => {
    expect(viewSrc).toMatch(/:class="stateClass/)
  })

  it('renders stateLabel inside the pill', () => {
    expect(viewSrc).toMatch(/stateLabel\(/)
  })

  it('stateClass returns a unique class per state (consumer-side)', () => {
    const classes = new Set([
      stateClass('in_progress'),
      stateClass('quarantined'),
      stateClass('shipped'),
      stateClass('scrapped'),
    ])
    expect(classes.size).toBe(4)
  })
})
