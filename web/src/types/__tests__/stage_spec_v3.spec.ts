// SPDX-License-Identifier: Apache-2.0
//
// J-R7.11.1 — StageSpec Schema v3 contract tests (Phase B).
//
// Locks the wire shape for the 4 new optional StageSpec fields +
// the 'coast' propellant kind:
//
//   * `role`              ← StageRole enum (8 values)
//   * `separationMode`    ← StageSeparationMode enum (5 values)
// Logical separation timing and next-stage ignition are GNC authority and
// deliberately absent from StageSpec.
//   * `propulsion.kind`   ← extended to include 'coast'
//
// Backward compatibility: every existing pre-J-R7.11.1 test still passes
// because every new field is optional. The one-time v2→v3 catalog
// migration that added these fields has completed.
//
// @req SR-DSN-MULTISTAGE-ROLE-001 SR-DSN-MULTISTAGE-SEPARATION-001
//      SR-DSN-MULTISTAGE-COAST-001
import { describe, expect, it } from 'vitest'

import {
  makeFreshStage,
  STAGE_ROLES,
  STAGE_SEPARATION_MODES,
  type StageRole,
  type StageSeparationMode,
  type StageSpec,
} from '@/types/vehicle'
import type { StageKind } from '@/api/propulsionPreview'

describe('J-R7.11.1 — StageSpec Schema v3 contract', () => {
  it('StageRole enum has all 8 expected values', () => {
    expect(STAGE_ROLES).toContain('boost')
    expect(STAGE_ROLES).toContain('sustain')
    expect(STAGE_ROLES).toContain('cruise')
    expect(STAGE_ROLES).toContain('terminal')
    expect(STAGE_ROLES).toContain('coast')
    expect(STAGE_ROLES).toContain('payload_bus')
    expect(STAGE_ROLES).toContain('spacer')
    expect(STAGE_ROLES).toContain('kick_motor')
    expect(STAGE_ROLES).toHaveLength(8)
  })

  it('StageSeparationMode enum has all 5 expected values', () => {
    expect(STAGE_SEPARATION_MODES).toContain('hot')
    expect(STAGE_SEPARATION_MODES).toContain('cold')
    expect(STAGE_SEPARATION_MODES).toContain('fairing')
    expect(STAGE_SEPARATION_MODES).toContain('mirv')
    expect(STAGE_SEPARATION_MODES).toContain('parallel')
    expect(STAGE_SEPARATION_MODES).toHaveLength(5)
  })

  it('makeFreshStage defaults physical staging fields to null', () => {
    const stage = makeFreshStage(1)
    expect(stage.role).toBeNull()
    expect(stage.separationMode).toBeNull()
    expect(stage).not.toHaveProperty('ignitionDelayS')
    expect(stage).not.toHaveProperty('coastDurationS')
  })

  it('StageSpec accepts all StageRole values via type narrowing', () => {
    // Compile-time check: typeof StageRole.value MUST be assignable to
    // StageSpec.role. If the types drift this fails the typecheck pass,
    // which is the wire contract.
    const roles: StageRole[] = [
      'boost',
      'sustain',
      'cruise',
      'terminal',
      'coast',
      'payload_bus',
      'spacer',
      'kick_motor',
    ]
    for (const r of roles) {
      const stage: StageSpec = { ...makeFreshStage(1), role: r }
      expect(stage.role).toBe(r)
    }
  })

  it('StageSpec accepts all StageSeparationMode values via type narrowing', () => {
    const modes: StageSeparationMode[] = ['hot', 'cold', 'fairing', 'mirv', 'parallel']
    for (const m of modes) {
      const stage: StageSpec = { ...makeFreshStage(1), separationMode: m }
      expect(stage.separationMode).toBe(m)
    }
  })

  it('StageKind includes coast for unpowered stages', () => {
    // Compile-time + runtime check: a stage marked kind='coast' is a
    // valid StageKind. This pins the schema v3 wire contract.
    const kinds: StageKind[] = ['solid', 'liquid', 'hybrid', 'ramjet', 'scramjet', 'coast']
    expect(kinds).toContain('coast')
  })

  it('coast remains a physical stage role without embedding its timer', () => {
    const coast: StageSpec = {
      ...makeFreshStage(2),
      role: 'coast',
    }
    expect(coast.role).toBe('coast')
    expect(coast).not.toHaveProperty('coastDurationS')
  })
})
