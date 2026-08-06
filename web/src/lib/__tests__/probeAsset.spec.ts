// SPDX-License-Identifier: Apache-2.0
//
// J-R7.31.19 — vitest unit suite for probeAssetExists (Rule #23 shared
// asset probe extracted from hdrEnvironments.ts, now also used by the
// GLB loader in buildRocket.ts). Pins the contract that defeats the
// HEAD/ERR_ABORTED + Vite-SPA-fallback traps:
//   1. 200 + binary content-type → true (asset present)
//   2. 206 partial content → true (range honoured)
//   3. 200 + text/html → false (Vite SPA fallback serving index.html)
//   4. 404 → false (clean missing asset)
//   5. fetch throws (network error) → false (caller falls back)
//   6. uses a range-GET (bytes=0-7), never HEAD
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { probeAssetExists } from '../probeAsset'

function fakeResponse(opts: {
  ok?: boolean
  status?: number
  contentType?: string
}): Response {
  return {
    ok: opts.ok ?? true,
    status: opts.status ?? 200,
    headers: {
      get: (h: string) =>
        h.toLowerCase() === 'content-type'
          ? (opts.contentType ?? 'application/octet-stream')
          : null,
    },
    arrayBuffer: async () => new ArrayBuffer(8),
  } as unknown as Response
}

const fetchMock = vi.fn()

beforeEach(() => {
  fetchMock.mockReset()
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('probeAssetExists', () => {
  it('returns true for 200 + binary content-type', async () => {
    fetchMock.mockResolvedValue(
      fakeResponse({ status: 200, contentType: 'model/gltf-binary' }),
    )
    expect(await probeAssetExists('/x.glb')).toBe(true)
  })

  it('returns true for a 206 partial-content response (even if ok=false)', async () => {
    fetchMock.mockResolvedValue(
      fakeResponse({ ok: false, status: 206, contentType: 'application/octet-stream' }),
    )
    expect(await probeAssetExists('/x.glb')).toBe(true)
  })

  it('returns false for 200 + text/html (Vite SPA fallback trap)', async () => {
    fetchMock.mockResolvedValue(
      fakeResponse({ status: 200, contentType: 'text/html; charset=utf-8' }),
    )
    expect(await probeAssetExists('/missing.glb')).toBe(false)
  })

  it('returns false for a 404', async () => {
    fetchMock.mockResolvedValue(fakeResponse({ ok: false, status: 404 }))
    expect(await probeAssetExists('/missing.glb')).toBe(false)
  })

  it('returns false on a network error (caller falls back)', async () => {
    fetchMock.mockRejectedValue(new TypeError('Failed to fetch'))
    expect(await probeAssetExists('/x.glb')).toBe(false)
  })

  it('uses a range-GET (bytes=0-7), never HEAD', async () => {
    fetchMock.mockResolvedValue(
      fakeResponse({ status: 206, contentType: 'application/octet-stream' }),
    )
    await probeAssetExists('/x.glb')
    expect(fetchMock).toHaveBeenCalledWith(
      '/x.glb',
      expect.objectContaining({
        method: 'GET',
        headers: { Range: 'bytes=0-7' },
      }),
    )
  })
})
