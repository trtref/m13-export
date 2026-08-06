// SPDX-License-Identifier: Apache-2.0
//
// J-R7.FINDING8 — runtime regression guard for the operator-visible
// GNC YAML exporter (Rule #36 output provenance + Rule #15 root-cause).
// This test:
//
//   1. Builds a fresh draft, populates every operator-authored slot
//      with a recognisable sentinel object.
//   2. Calls the exporter and re-parses the YAML round-trip.
//   3. Asserts EVERY field in the draft (minus the explicit allow-list
//      of authoring-metadata fields like createdAt/lastEditedAt that
//      get renamed) is reflected in the parsed YAML.
//
// Why a runtime round-trip and not source-text grep: the keys are
// camelCase in TS and snake_case in YAML — a regex would have to mirror
// the renaming logic itself, which is the very thing being tested. A
// round-trip catches both (a) "you forgot to add the key", (b) "you
// added the key but mistyped the name", and (c) "you added the key but
// the value got stringified to '[object Object]'".
//
// Pre-fix (J-R7.FINDING8 baseline 2026-06-04), gnc-yaml.ts dropped
// `autothrottle`/`seeker`/`actuators` silently. The exporter had been
// gaining operator-authored slots without wiring them into the YAML output.
//
// @req Rule #14 schema parity (export reflects the typed shape)
// @req Rule #15 root-cause (sibling exporters audited + fixed together)
// @req Rule #23 reusability (one completeness helper, two exporters)
// @req Rule #36 output provenance (copy/download is faithful)
// @req Rule #38 honest verdict (allow-list is EXPLICIT, not silent)
import { describe, expect, it } from 'vitest'
import { load as parseYaml } from 'js-yaml'

import { freshGncDraft, type GncDraft } from '@/types/gnc'
import { gncDraftToYaml } from '../gnc-yaml'

/**
 * camelCase → snake_case for the renamed fields (the exporters do this
 * manually per the established convention). Listed explicitly so the
 * test mirrors the renaming logic and a future drift is caught by
 * field-name comparison, not a regex.
 */
const CAMEL_TO_SNAKE: Readonly<Record<string, string>> = {
  createdAt: 'created_at',
  lastEditedAt: 'last_edited_at',
}

function expectedYamlKey(draftField: string): string {
  return CAMEL_TO_SNAKE[draftField] ?? draftField
}

// The assertion only needs the field-name list — it never reads T's
// shape. Accept a plain `ReadonlyArray<string>` so the call sites can
// pass keys from SimDraft / GncDraft / any future Draft type without
// fighting the generic constraint (TS interfaces lack an implicit
// `Record<string, unknown>` index signature).
function assertCompleteness(
  draftFieldNames: ReadonlyArray<string>,
  yamlText: string,
  label: string,
): void {
  const parsed = parseYaml(yamlText) as Record<string, unknown>
  for (const draftField of draftFieldNames) {
    const yamlKey = expectedYamlKey(draftField)
    expect(
      parsed,
      `${label}: missing YAML key "${yamlKey}" for draft field "${draftField}" — Rule #36 output gap`,
    ).toHaveProperty(yamlKey)
  }
}

describe('gncDraftToYaml — Rule #15 sibling-drift fix (J-R7.FINDING8-SIBLING)', () => {
  it('exports every GncDraft field (no silent drop for autothrottle/seeker/actuators)', () => {
    const draft: GncDraft = {
      ...freshGncDraft(),
      sensors: { mode: 'imu_only' } as never,
      navigation: { backend: 'ekf15' } as never,
      guidance: { kind: 'pn' } as never,
      autothrottle: { enabled: true, targetMach: 0.8, kp: 0.5, ki: 0.1 } as never,
      seeker: { kind: 'rf_active' } as never,
      control: { backend: 'lqr' } as never,
      allocation: { kind: 'fin_only' } as never,
      actuators: { tvc: { enabled: true } } as never,
      createdAt: '2026-06-04T04:00:00Z',
      lastEditedAt: '2026-06-04T05:00:00Z',
    }
    const yamlText = gncDraftToYaml(draft)
    const allFields = Object.keys(draft)
    assertCompleteness(allFields, yamlText, 'GncDraft')
  })

  it('preserves the autothrottle / seeker / actuators PAYLOADS round-trip', () => {
    const draft: GncDraft = {
      ...freshGncDraft(),
      autothrottle: { enabled: true, targetMach: 0.8, kp: 0.5, ki: 0.1 } as never,
      seeker: { kind: 'rf_active' } as never,
      actuators: { tvc: { enabled: true } } as never,
    }
    const parsed = parseYaml(gncDraftToYaml(draft)) as Record<string, unknown>
    expect(parsed.autothrottle).toEqual({
      enabled: true,
      targetMach: 0.8,
      kp: 0.5,
      ki: 0.1,
    })
    expect(parsed.seeker).toEqual({ kind: 'rf_active' })
    expect(parsed.actuators).toEqual({ tvc: { enabled: true } })
  })

  it('emits autothrottle / seeker / actuators as literal null on a fresh draft', () => {
    // A fresh draft makes absence explicit in the YAML so the operator
    // can tell from the export they did not author the feature.
    const draft = freshGncDraft()
    const parsed = parseYaml(gncDraftToYaml(draft)) as Record<string, unknown>
    expect(parsed).toHaveProperty('autothrottle', null)
    expect(parsed).toHaveProperty('seeker', null)
    expect(parsed).toHaveProperty('actuators', null)
  })
})
