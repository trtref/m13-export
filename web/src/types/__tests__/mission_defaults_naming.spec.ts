/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.F10-FIX — regression lock for the «شِبه-camelCase» F10 anti-pattern.
//
// Symptom (the bug that founded this test): `SIMULATION_SCENARIO_CONSTRAINTS_DEFAULTS`
// + `SIMULATION_SCENARIO_ENVIRONMENT_DEFAULTS` (web/src/types/simulationScenario.ts) shipped 7 fields
// in the form `camelHead_unitSuffix` — `maxRange_km`, `maxAltitude_m`,
// `lateralBound_km`, `maxQ_pa`, `maxTemp_c`, `surfaceTemp_c`, `surfacePressure_hpa`.
// This is the EXACT anti-pattern Rule #14 flags as F10 (Cross-language schema
// drift): the prefix is camelCase, the unit-suffix is snake-case, so the
// identifier is neither convention. The Vehicle wizard 18-bug incident
// (2026-05-20: `wallThickness_mm`, `seekerConfig`) founded the rule on
// exactly this pattern.
//
// Root cause (Rule #15 — same pattern across the file): the two defaults
// objects were authored before Rule #14 existed; nothing locked the naming
// against future drift. A new field added in the same style would re-introduce
// the same hazard silently.
//
// Fix: rename to pure snake_case for every field carrying a `_<unit>` suffix
// (the dominant TS schema convention — matches `length_m`, `mass_dry_kg`,
// `altitude_m`, etc.) + this test locks the result so an author cannot
// silently regress to `camelHead_unit`. Pure-camelCase fields without a unit
// suffix (`maxG`, `minBatteryV`, `humidityPct`, `noFlyZonesEnabled`,
// `windLayers`) stay as camelCase — Rule #14 permits either convention as
// long as a single field is internally consistent.
//
// Why a static test instead of a CI gate: the gate (`check_ts_python_schema_
// parity.py`) flags only fields that have a Python Pydantic counterpart;
// these wizard defaults are persisted as opaque `Dict[str, Any]` server-side
// (no Pydantic field), so the gate cannot see them. A typed lock here closes
// the same surface (Rule #29 essential — schema parity regression).
//
// @req SR-MIS-001 (Rule #14 / Rule #25 / F10)
import { describe, expect, it } from 'vitest'

import {
  SIMULATION_SCENARIO_CONSTRAINTS_DEFAULTS,
  SIMULATION_SCENARIO_ENVIRONMENT_DEFAULTS,
} from '@/types/simulationScenario'

/**
 * The exact F10 anti-pattern: a camelCase prefix (one or more lowercase
 * letters preceded by a lowercase letter, then an uppercase letter, then
 * more letters) FOLLOWED by `_` and a short unit token. The capture group
 * exists so failures report the offending field name verbatim.
 *
 * Matches  : `maxRange_km`, `surfaceTemp_c`, `wallThickness_mm`
 * Rejects  : pure snake `max_range_km`, pure camel `maxG`, no-unit `humidityPct`
 */
const SEMI_CAMEL = /^([a-z]+[A-Z][a-zA-Z]*)_[a-z]+$/

function semiCamelOffenders(obj: Record<string, unknown>, prefix = ''): string[] {
  const offenders: string[] = []
  for (const [key, value] of Object.entries(obj)) {
    if (SEMI_CAMEL.test(key)) offenders.push(`${prefix}${key}`)
    // One level of nesting (geofence) — matches the actual shape; deeper
    // recursion would be over-engineering for two defaults objects.
    if (value && typeof value === 'object' && !Array.isArray(value)) {
      offenders.push(
        ...semiCamelOffenders(value as Record<string, unknown>, `${prefix}${key}.`),
      )
    }
  }
  return offenders
}

describe('MISSION_*_DEFAULTS no semi-camelCase fields (F10 lock, Rule #14)', () => {
  it('SIMULATION_SCENARIO_CONSTRAINTS_DEFAULTS has zero camelHead_unitSuffix fields', () => {
    const offenders = semiCamelOffenders(SIMULATION_SCENARIO_CONSTRAINTS_DEFAULTS)
    expect(offenders).toEqual([])
  })

  it('SIMULATION_SCENARIO_ENVIRONMENT_DEFAULTS has zero camelHead_unitSuffix fields', () => {
    const offenders = semiCamelOffenders(SIMULATION_SCENARIO_ENVIRONMENT_DEFAULTS)
    expect(offenders).toEqual([])
  })

  // Spot-check positive cases — make sure the regex actually fires when fed
  // the historical offenders (a guard against a regex that matches nothing).
  it('the SEMI_CAMEL guard fires on the historical offenders', () => {
    expect(SEMI_CAMEL.test('maxRange_km')).toBe(true)
    expect(SEMI_CAMEL.test('surfaceTemp_c')).toBe(true)
    expect(SEMI_CAMEL.test('wallThickness_mm')).toBe(true)
    // True negatives — the convention we want
    expect(SEMI_CAMEL.test('max_range_km')).toBe(false)
    expect(SEMI_CAMEL.test('surface_temp_c')).toBe(false)
    expect(SEMI_CAMEL.test('maxG')).toBe(false)
    expect(SEMI_CAMEL.test('humidityPct')).toBe(false)
    expect(SEMI_CAMEL.test('windLayers')).toBe(false)
  })

  // Lock the specific snake_case names so a future renaming back to camelHead
  // is caught even if it re-adds the underscore (e.g. `max_q_pa` → `maxQ_pa`
  // would silently pass `SEMI_CAMEL` regex check on `wind_layers` but fail
  // here). This is the F10 instance-list, not a property test.
  it('SIMULATION_SCENARIO_CONSTRAINTS_DEFAULTS.geofence has the snake_case names', () => {
    const g = SIMULATION_SCENARIO_CONSTRAINTS_DEFAULTS.geofence as Record<string, unknown>
    expect(Object.keys(g).sort()).toEqual(
      ['lateral_bound_km', 'max_altitude_m', 'max_range_km'],
    )
  })

  it('SIMULATION_SCENARIO_CONSTRAINTS_DEFAULTS has max_q_pa + max_temp_c (snake)', () => {
    expect(SIMULATION_SCENARIO_CONSTRAINTS_DEFAULTS).toHaveProperty('max_q_pa')
    expect(SIMULATION_SCENARIO_CONSTRAINTS_DEFAULTS).toHaveProperty('max_temp_c')
    // Anti-test: the old semi-camelCase names MUST NOT come back.
    expect(SIMULATION_SCENARIO_CONSTRAINTS_DEFAULTS).not.toHaveProperty('maxQ_pa')
    expect(SIMULATION_SCENARIO_CONSTRAINTS_DEFAULTS).not.toHaveProperty('maxTemp_c')
  })

  it('SIMULATION_SCENARIO_ENVIRONMENT_DEFAULTS has surface_temp_c + surface_pressure_hpa (snake)', () => {
    expect(SIMULATION_SCENARIO_ENVIRONMENT_DEFAULTS).toHaveProperty('surface_temp_c')
    expect(SIMULATION_SCENARIO_ENVIRONMENT_DEFAULTS).toHaveProperty('surface_pressure_hpa')
    // Anti-test: the old semi-camelCase names MUST NOT come back.
    expect(SIMULATION_SCENARIO_ENVIRONMENT_DEFAULTS).not.toHaveProperty('surfaceTemp_c')
    expect(SIMULATION_SCENARIO_ENVIRONMENT_DEFAULTS).not.toHaveProperty('surfacePressure_hpa')
  })
})
