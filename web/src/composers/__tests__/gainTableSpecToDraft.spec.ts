/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// J-GS.2.2 — catalog `GainTableRef` → wizard `GainTableDraft` converter.
//
// Locks the mapping contract documented in `composers/gainTableSpecToDraft.ts`:
//   * a `GainTableRef` maps onto the four operator-editable fields the v1
//     heatmap surface needs (`controllerKind` + `path` + `machAxis` +
//     `altitudeAxisM`) plus three provenance hints (`derived`/`derivedAt`/`sha256`);
//   * null / undefined inputs short-circuit to `null` (the legacy single-point
//     path), NEVER a half-built draft;
//   * catalog-only counts and runtime metadata are not placed on the heatmap
//     draft.
//
// @req Rule #14 Rule #18 Rule #20 Rule #22 Rule #23 Rule #36 Rule #38
import { describe, expect, it } from 'vitest'

import { gainTableSpecToDraft } from '@/composers/gainTableSpecToDraft'
import type {
  GainTableDesignParams,
  GainTableRef,
} from '@/types/gnc'

// A complete, derived gain table ref (full provenance + design_params) so
// the structural round-trip exercises every field. Mirrors the
// `_FULL_GAIN_TABLE_BLOCK` fixture in
// `py_glue/tests/test_recommended_gnc_gain_table_parity.py` — the two
// sides of Rule #14 read the SAME shape.
const SAMPLE_DESIGN_PARAMS: GainTableDesignParams = {
  q_attitude: 2.0,
  q_rate: 0.1,
  r_scale: 1.0,
  dt: 0.005,
  delta_max_deg: 15.0,
  include_aero_stiffness: true,
}

const SAMPLE_SPEC: GainTableRef = {
  schema_version: 1,
  controller_kind: 'lqr',
  path: 'gain_table.bin',
  json_sidecar_path: 'gain_table.json',
  mach_axis: [0.5, 1.0, 2.0],
  altitude_axis_m: [0.0, 10000.0],
  mach_count: 3,
  altitude_count: 2,
  anchor_count: 6,
  success_count: 6,
  failure_count: 0,
  runtime_default: 'static',
  runtime_default_reason: 'acceptance verified on static gains',
  design_params: SAMPLE_DESIGN_PARAMS,
  sha256: 'abc123def456',
  derived: true,
  derived_at: '2026-06-02T00:00:00Z',
  derived_by: 'tools/build_gain_schedule.py',
  derived_from: [
    'web/public/data/rocket_models/Qabthah1/aero_coeffs.csv',
    'web/public/data/rocket_models/Qabthah1/thrust_curve.csv',
  ],
}

// ─── gainTableSpecToDraft — short-circuit on absent input ──────────────────

describe('gainTableSpecToDraft — short-circuits absent input', () => {
  it('returns null for null spec', () => {
    expect(gainTableSpecToDraft(null)).toBeNull()
  })

  it('returns null for undefined spec', () => {
    expect(gainTableSpecToDraft(undefined)).toBeNull()
  })
})

// ─── gainTableSpecToDraft — snake_case → camelCase mapping ─────────────────

describe('gainTableSpecToDraft — maps catalog snake_case to wizard camelCase', () => {
  it('emits the four operator-editable fields + three provenance hints', () => {
    const draft = gainTableSpecToDraft(SAMPLE_SPEC)
    expect(draft).not.toBeNull()
    expect(draft!.controllerKind).toBe('lqr')
    expect(draft!.path).toBe('gain_table.bin')
    expect(draft!.machAxis).toEqual([0.5, 1.0, 2.0])
    expect(draft!.altitudeAxisM).toEqual([0.0, 10000.0])
    expect(draft!.derived).toBe(true)
    expect(draft!.derivedAt).toBe('2026-06-02T00:00:00Z')
    expect(draft!.sha256).toBe('abc123def456')
  })

  it('drops non-heatmap meta from the v1 draft (heatmap-only surface)', () => {
    const draft = gainTableSpecToDraft(SAMPLE_SPEC)!
    // The v1 draft surfaces ONLY the four editable fields + three provenance
    // hints — the rest live on the catalog ref and are restored via `meta`
    // in the wizard draft.
    expect(Object.keys(draft).sort()).toEqual([
      'altitudeAxisM',
      'controllerKind',
      'derived',
      'derivedAt',
      'machAxis',
      'path',
      'sha256',
    ])
  })

  it('coerces null/undefined provenance to explicit nulls (no half-camel)', () => {
    const spec: GainTableRef = {
      ...SAMPLE_SPEC,
      derived_at: null,
      sha256: null,
    }
    const draft = gainTableSpecToDraft(spec)!
    expect(draft.derivedAt).toBeNull()
    expect(draft.sha256).toBeNull()
  })

  it('preserves an empty grid (an authored placeholder, Rule #38 honest absence)', () => {
    const spec: GainTableRef = {
      ...SAMPLE_SPEC,
      mach_axis: [],
      altitude_axis_m: [],
      mach_count: 0,
      altitude_count: 0,
      anchor_count: 0,
      success_count: 0,
      failure_count: 0,
    }
    const draft = gainTableSpecToDraft(spec)!
    expect(draft.machAxis).toEqual([])
    expect(draft.altitudeAxisM).toEqual([])
  })
})

describe('gainTableSpecToDraft — purity (Rule #20)', () => {
  it('returns equal output for the same input on repeated calls', () => {
    expect(gainTableSpecToDraft(SAMPLE_SPEC)).toEqual(
      gainTableSpecToDraft(SAMPLE_SPEC),
    )
  })
})
