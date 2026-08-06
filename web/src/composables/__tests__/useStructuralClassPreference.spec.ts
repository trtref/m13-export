// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// useStructuralClassPreference — F-3 closure (Rule #16).
//
// Locks the durability contract for the Max-Q envelope structural class
// picker: the operator's choice must survive navigation + reload (it used to
// reset to Sounding on every page visit), persisted client-side without ever
// crossing the API boundary into the flight artifact. Also pins the
// out-of-range guard (Rule #13 — never feed garbage into the WASM enum).
import { beforeEach, describe, expect, it } from 'vitest'
import { StructuralClass } from '@/lib/wasm/types'
import {
  STRUCTURAL_CLASS_STORAGE_KEY,
  useStructuralClassPreference,
} from '../useStructuralClassPreference'

describe('useStructuralClassPreference', () => {
  beforeEach(() => {
    localStorage.clear()
  })

  it('defaults to Sounding when nothing is persisted', () => {
    const cls = useStructuralClassPreference()
    expect(cls.value).toBe(StructuralClass.Sounding)
  })

  it('persists the operator choice to localStorage', () => {
    const cls = useStructuralClassPreference()
    cls.value = StructuralClass.Tactical
    expect(localStorage.getItem(STRUCTURAL_CLASS_STORAGE_KEY)).toBe(
      String(StructuralClass.Tactical),
    )
  })

  it('survives a remount — a fresh instance reads the persisted value', () => {
    // First "page visit": operator picks Tactical.
    useStructuralClassPreference().value = StructuralClass.Tactical
    // Navigate away + back → Page 1.9 re-mounts → fresh composable.
    const afterNav = useStructuralClassPreference()
    expect(afterNav.value).toBe(StructuralClass.Tactical)
    // (Pre-fix this returned Sounding — the F-3 bug.)
    expect(afterNav.value).not.toBe(StructuralClass.Sounding)
  })

  it('clamps an out-of-range persisted value back to Sounding', () => {
    localStorage.setItem(STRUCTURAL_CLASS_STORAGE_KEY, '99')
    const cls = useStructuralClassPreference()
    expect(cls.value).toBe(StructuralClass.Sounding)
  })

  it('clamps a corrupted (non-numeric) persisted value back to Sounding', () => {
    localStorage.setItem(STRUCTURAL_CLASS_STORAGE_KEY, 'not-a-class')
    const cls = useStructuralClassPreference()
    expect(cls.value).toBe(StructuralClass.Sounding)
  })

  it('round-trips every valid structural class', () => {
    for (const c of [
      StructuralClass.Hobby,
      StructuralClass.Amateur,
      StructuralClass.Sounding,
      StructuralClass.Tactical,
      StructuralClass.Exotic,
    ]) {
      useStructuralClassPreference().value = c
      expect(useStructuralClassPreference().value).toBe(c)
    }
  })
})
