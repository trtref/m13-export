/**
 * R3.11.4 + R3.11.5 — Compare workbench API client wire-contract tests.
 *
 * Covers ``fetchPairedMc``, ``comparisonPdfUrl`` and ``downloadComparisonPdf``.
 * Pure logic + axios spy; no DOM.
 *
 * @req SR-CMP-PMC-001 SR-CMP-PMC-002 SR-CMP-PMC-003 SR-CMP-PDF-001 SR-CMP-PDF-002
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { api } from '../client'
import {
  comparisonPdfUrl,
  downloadComparisonPdf,
  fetchPairedMc,
} from '../gcs'

beforeEach(() => {
  vi.restoreAllMocks()
})

const _fakePairedReport = {
  nPairsRequested: 3,
  nPairsUsed: 3,
  groupAIds: ['a1', 'a2', 'a3'],
  groupBIds: ['b1', 'b2', 'b3'],
  groupA: [],
  groupB: [],
  kpis: [],
  warnings: [],
}

describe('fetchPairedMc — wire contract', () => {
  it('GETs /gcs/comparison/paired_mc with group_a/group_b CSV params', async () => {
    const spy = vi
      .spyOn(api, 'get')
      .mockResolvedValue({ data: _fakePairedReport } as never)
    const got = await fetchPairedMc(['a1', 'a2', 'a3'], ['b1', 'b2', 'b3'])
    expect(spy).toHaveBeenCalledWith('/gcs/comparison/paired_mc', {
      params: { group_a: 'a1,a2,a3', group_b: 'b1,b2,b3' },
    })
    expect(got.nPairsRequested).toBe(3)
  })

  it('rejects unequal group lengths without hitting the API', async () => {
    const spy = vi.spyOn(api, 'get')
    await expect(fetchPairedMc(['a1', 'a2'], ['b1'])).rejects.toThrow(
      /equal length/,
    )
    expect(spy).not.toHaveBeenCalled()
  })

  it('rejects fewer than 2 pairs without hitting the API', async () => {
    const spy = vi.spyOn(api, 'get')
    await expect(fetchPairedMc(['a1'], ['b1'])).rejects.toThrow(/at least 2/)
    expect(spy).not.toHaveBeenCalled()
  })

  it('rejects more than 50 pairs without hitting the API', async () => {
    const spy = vi.spyOn(api, 'get')
    const big = Array.from({ length: 51 }, (_, i) => `id_${i}`)
    await expect(fetchPairedMc(big, big)).rejects.toThrow(/capped at 50/)
    expect(spy).not.toHaveBeenCalled()
  })
})

describe('comparisonPdfUrl — relative URL builder', () => {
  it('produces /api/gcs/comparison/pdf with ids param', () => {
    const url = comparisonPdfUrl(['a', 'b', 'c'])
    expect(url).toBe('/api/gcs/comparison/pdf?ids=a%2Cb%2Cc')
  })

  it('appends paired group params when supplied', () => {
    const url = comparisonPdfUrl(['a', 'b', 'c', 'd'], {
      groupA: ['a', 'b'],
      groupB: ['c', 'd'],
    })
    expect(url).toContain('ids=a%2Cb%2Cc%2Cd')
    expect(url).toContain('group_a=a%2Cb')
    expect(url).toContain('group_b=c%2Cd')
  })

  it('throws when paired groups are mismatched in length', () => {
    expect(() =>
      comparisonPdfUrl(['a', 'b', 'c'], {
        groupA: ['a', 'b'],
        groupB: ['c'],
      }),
    ).toThrow(/equal length/)
  })
})

describe('downloadComparisonPdf — wire contract + headers', () => {
  it('requests the blob and surfaces the canonical SHA + filename', async () => {
    const fakeBlob = new Blob([new Uint8Array([0x25, 0x50, 0x44, 0x46])], {
      type: 'application/pdf',
    })
    const spy = vi.spyOn(api, 'get').mockResolvedValue({
      data: fakeBlob,
      headers: {
        'x-jihad-canonical-sha256':
          'abc123def456abc123def456abc123def456abc123def456abc123def456abcd',
        'content-disposition':
          'attachment; filename="jihad_comparison_abc123def456.pdf"',
      },
    } as never)
    const got = await downloadComparisonPdf(['a', 'b'])
    expect(spy.mock.calls[0][0]).toBe('/api/gcs/comparison/pdf?ids=a%2Cb')
    // axios second arg includes the responseType override.
    expect((spy.mock.calls[0][1] as { responseType?: string }).responseType).toBe(
      'blob',
    )
    expect(got.blob).toBe(fakeBlob)
    expect(got.filename).toBe('jihad_comparison_abc123def456.pdf')
    expect(got.canonicalSha256).toMatch(/^abc123/)
  })

  it('falls back to a default filename when no Content-Disposition is present', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({
      data: new Blob([], { type: 'application/pdf' }),
      headers: {},
    } as never)
    const got = await downloadComparisonPdf(['a', 'b'])
    expect(got.filename).toBe('jihad_comparison.pdf')
    expect(got.canonicalSha256).toBeNull()
  })
})
