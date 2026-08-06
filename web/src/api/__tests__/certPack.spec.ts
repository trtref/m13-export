/**
 * R3.12 — Certification pack API client wire-contract tests.
 *
 * @req SR-UX-CERT-EXPORT-001
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'

import { api } from '../client'
import {
  fetchCertPackArchive,
  fetchCertPackManifest,
  fetchCertPackPdf,
  listCertPacks,
} from '../certPack'

const __dirname = dirname(fileURLToPath(import.meta.url))

beforeEach(() => {
  vi.restoreAllMocks()
})

describe('Phase 0B — cert-pack client is archive-only', () => {
  it('contains no generation mutation or generation DTO', () => {
    const src = readFileSync(resolve(__dirname, '..', 'certPack.ts'), 'utf-8')
    expect(src).not.toContain('/cert_pack/generate')
    expect(src).not.toContain('api.post')
    expect(src).not.toContain('generateCertPack')
    expect(src).not.toContain('GenerateCertPackRequest')
    expect(src).not.toContain('GenerateCertPackResponse')
  })
})

describe('listCertPacks — wire contract', () => {
  it('hits GET /cert_pack/list', async () => {
    const spy = vi.spyOn(api, 'get').mockResolvedValue({
      data: { bundles: [] },
    } as never)
    const got = await listCertPacks()
    expect(spy).toHaveBeenCalledWith('/cert_pack/list')
    expect(got.bundles).toEqual([])
  })
})

describe('fetchCertPackManifest — wire contract', () => {
  it('encodes the artifact id', async () => {
    const spy = vi.spyOn(api, 'get').mockResolvedValue({
      data: {
        artifact_id: 'cp 001',
        project: 'p',
        generated_at: '2026-05-11T09:00:00Z',
      },
    } as never)
    await fetchCertPackManifest('cp 001')
    expect(spy.mock.calls[0][0]).toBe('/cert_pack/manifest/cp%20001')
  })
})

describe('fetchCertPackArchive — authenticated blob contract', () => {
  it('uses the shared authenticated client and encodes the artifact id', async () => {
    const blob = new Blob(['archive'])
    const spy = vi.spyOn(api, 'get').mockResolvedValue({ data: blob } as never)
    expect(await fetchCertPackArchive('cp 001')).toBe(blob)
    expect(spy).toHaveBeenCalledWith('/cert_pack/download/cp%20001', {
      responseType: 'blob',
    })
  })
})

/**
 * R3.12.5 — PDF/A archival report wire contract.
 *
 * @req SR-CERT-PDFA-001
 */
describe('fetchCertPackPdf — authenticated blob contract', () => {
  it('uses the shared authenticated client and encodes the artifact id', async () => {
    const blob = new Blob(['pdf'])
    const spy = vi.spyOn(api, 'get').mockResolvedValue({ data: blob } as never)
    expect(await fetchCertPackPdf('cp 001')).toBe(blob)
    expect(spy).toHaveBeenCalledWith('/cert_pack/pdf/cp%20001', {
      responseType: 'blob',
    })
  })
})

describe('listCertPacks — PDF/A surfacing (R3.12.5)', () => {
  it('preserves has_pdfa + standards per historical bundle', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({
      data: {
        bundles: [
          {
            artifact_id: 'cp_001',
            project: 'qabthah1',
            generated_at: '2026-05-18T06:00:00Z',
            size_bytes: 99_999,
            sections_included: 8,
            sections_signed: 0,
            standards: ['DO-178C', 'MIL-STD-882E'],
            has_pdfa: true,
          },
          {
            artifact_id: 'cp_002',
            project: 'qabthah1',
            generated_at: '2026-05-18T06:00:01Z',
            size_bytes: 80_000,
            sections_included: 7,
            sections_signed: 0,
            standards: ['DO-178C'],
            has_pdfa: false,
          },
        ],
      },
    } as never)
    const got = await listCertPacks()
    expect(got.bundles).toHaveLength(2)
    expect(got.bundles[0].has_pdfa).toBe(true)
    expect(got.bundles[1].has_pdfa).toBe(false)
  })
})
