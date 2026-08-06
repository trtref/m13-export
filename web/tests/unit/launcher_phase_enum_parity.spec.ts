/**
 * J-R7.21.21 — TS ↔ C++ launcher lifecycle phase enum parity gate.
 *
 * The TypeScript `LIFECYCLE_PHASES` tuple in `useLauncherLifecycle.ts`
 * MUST mirror the C++ `LifecyclePhase` enum + `lifecycle_phase_str()`
 * mapping in `i_launcher_model.hpp` byte-identically. This is the
 * lightest-weight 2-axis parity test the closure ledger promises:
 *
 *   1. We extract the C++ enum members and the `lifecycle_phase_str`
 *      switch-case mapping by parsing the header source at test time.
 *      No build / link / pybind dance — the header is already on disk
 *      and ASCII-only.
 *
 *   2. We compare the parsed C++ strings to the TypeScript
 *      `LIFECYCLE_PHASES` tuple, both for set equality and for ordering.
 *
 * The full 4-axis parity test (host C++ tick output / pybind / WASM /
 * 3D scene transforms at sampled t) needs WASM build + pybind binding
 * infrastructure that lives outside this session's scope. Tracking it
 * as a follow-up `J-R7.21.21b`.
 *
 * @req SR-LAUNCH-IFACE-001 SR-LAUNCH-LIFECYCLE-001 SR-LAUNCH-PHASE-PARITY-001
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import { LIFECYCLE_PHASES } from '../../src/composables/useLauncherLifecycle'

const I_LAUNCHER_MODEL_HEADER = resolve(
  __dirname,
  '../../../core_cpp/include/jihad/sim/launchers/i_launcher_model.hpp',
)

const CPP_HEADER_SRC = readFileSync(I_LAUNCHER_MODEL_HEADER, 'utf8')

// ---------------------------------------------------------------------------
// Header parsers — extract enum members + str() mapping
// ---------------------------------------------------------------------------

/**
 * Parse the `enum class LifecyclePhase { Attached, Erecting, ... }`
 * declaration and return the member names in declaration order.
 *
 * The parse is intentionally simple — the closed-enum policy (Rule #24)
 * means this header changes rarely and adding a member touches every
 * archetype atomically. If the parse breaks because someone reformats
 * the enum block, that's a feature: the source-text gate flags a drift
 * that would otherwise sneak through.
 */
function parseEnumMembers(): string[] {
  const enumMatch = CPP_HEADER_SRC.match(
    /enum\s+class\s+LifecyclePhase\s*\{([^}]+)\}/,
  )
  if (!enumMatch) {
    throw new Error('LifecyclePhase enum block not found in i_launcher_model.hpp')
  }
  const body = enumMatch[1]
  // Strip line comments FIRST so commas inside comments don't pollute
  // the split (the C++ enum has comments like
  // "Attached,   // rocket on launcher, no motion, no ignition" where
  // the comment itself contains commas).
  const stripped = body
    .split('\n')
    .map((line) => line.replace(/\/\/.*$/, ''))
    .join('\n')
  return stripped
    .split(',')
    .map((name) => name.trim())
    .filter((name) => /^[A-Za-z_][A-Za-z0-9_]*$/.test(name))
}

/**
 * Parse `lifecycle_phase_str()`'s switch-case body and return a list
 * of `{enum_member: lower_string}` pairs in case-statement order.
 */
function parseStrMapping(): { member: string; str: string }[] {
  const fnMatch = CPP_HEADER_SRC.match(
    /lifecycle_phase_str\s*\([^)]*\)\s*noexcept\s*\{([\s\S]*?)return\s+"\?"/,
  )
  if (!fnMatch) {
    throw new Error(
      'lifecycle_phase_str() body not found in i_launcher_model.hpp',
    )
  }
  const body = fnMatch[1]
  const out: { member: string; str: string }[] = []
  const caseRe = /case\s+LifecyclePhase::(\w+)\s*:\s*return\s+"([^"]+)"/g
  let m: RegExpExecArray | null
  while ((m = caseRe.exec(body)) !== null) {
    out.push({ member: m[1], str: m[2] })
  }
  return out
}

// ---------------------------------------------------------------------------
// 1. Set equality — every C++ string is in TS list, every TS string in C++
// ---------------------------------------------------------------------------

describe('TS ↔ C++ phase enum parity — set equality', () => {
  it('LIFECYCLE_PHASES set matches lifecycle_phase_str() string set', () => {
    const cppStrings = new Set<string>(parseStrMapping().map((p) => p.str))
    const tsStrings = new Set<string>(LIFECYCLE_PHASES)
    expect(tsStrings).toEqual(cppStrings)
  })

  it('LIFECYCLE_PHASES count matches enum member count', () => {
    const enumMembers = parseEnumMembers()
    expect(LIFECYCLE_PHASES.length).toBe(enumMembers.length)
  })

  it('every TS phase has a corresponding C++ enum member (snake_case → PascalCase round-trip)', () => {
    const cppMembers = new Set<string>(parseEnumMembers())
    for (const phase of LIFECYCLE_PHASES) {
      // TS uses snake_case ('aircraft_pylon' style would be split, but
      // here the phases are single-word — first-letter capitalised
      // matches the C++ member). Test spelt out for clarity.
      const expectedMember = phase.charAt(0).toUpperCase() + phase.slice(1)
      expect(cppMembers).toContain(expectedMember)
    }
  })
})

// ---------------------------------------------------------------------------
// 2. Order parity — declaration order must match
// ---------------------------------------------------------------------------

describe('TS ↔ C++ phase enum parity — declaration order', () => {
  it('LIFECYCLE_PHASES order matches the C++ enum declaration order', () => {
    const enumMembers = parseEnumMembers()
    const expectedTsOrder = enumMembers.map((m) => m.toLowerCase())
    expect([...LIFECYCLE_PHASES]).toEqual(expectedTsOrder)
  })

  it('lifecycle_phase_str() case-statement order matches enum order', () => {
    const enumMembers = parseEnumMembers()
    const cppPairs = parseStrMapping()
    expect(cppPairs.map((p) => p.member)).toEqual(enumMembers)
  })

  it('lifecycle_phase_str() returns the canonical lower-case form for each member', () => {
    const cppPairs = parseStrMapping()
    for (const { member, str } of cppPairs) {
      expect(str).toBe(member.toLowerCase())
    }
  })
})

// ---------------------------------------------------------------------------
// 3. Sanity — explicit canonical list (locks the enum at test time)
// ---------------------------------------------------------------------------

describe('TS ↔ C++ phase enum parity — explicit canonical list', () => {
  // Adding / removing / reordering a phase requires both:
  //   (a) updating `i_launcher_model.hpp::LifecyclePhase` + str() switch
  //   (b) updating `useLauncherLifecycle.ts::LIFECYCLE_PHASES` + PHASE_INFO
  //   (c) updating this test's canonical list
  // The Rule #24 closed-enum policy makes the change cost three coordinated
  // edits, which is the point — drift is caught at PR time.
  const CANONICAL_ORDER = [
    'attached',
    'erecting',
    'aligned',
    'ignition',
    'releasing',
    'free',
  ] as const

  it('TS LIFECYCLE_PHASES matches the canonical list', () => {
    expect([...LIFECYCLE_PHASES]).toEqual([...CANONICAL_ORDER])
  })

  it('C++ lifecycle_phase_str() emits the canonical strings in canonical order', () => {
    const cppPairs = parseStrMapping()
    expect(cppPairs.map((p) => p.str)).toEqual([...CANONICAL_ORDER])
  })
})
