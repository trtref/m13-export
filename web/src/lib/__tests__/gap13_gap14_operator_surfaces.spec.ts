// SPDX-License-Identifier: Apache-2.0
//
// J-GAP13 — Vite must not SPA-fallback missing static asset paths.
// J-GAP14 — WASM preview errors must not dump raw Aborted(undefined).

import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'

import { describe, expect, it } from 'vitest'

import {
  createNoSpaFallbackAssetMiddleware,
  isNoSpaFallbackAssetPath,
  NO_SPA_FALLBACK_PREFIXES,
} from '@/lib/cesium/noSpaFallbackAssets'
import { formatWasmPreviewError } from '@/lib/preview/wasmBallisticSource'

describe('noSpaFallbackAssets (J-GAP13)', () => {
  it('flags tiles/cesium/wasm/data prefixes', () => {
    expect(isNoSpaFallbackAssetPath('/tiles/sanaa-uniform/12/1/2.jpg')).toBe(true)
    expect(isNoSpaFallbackAssetPath('/cesium/Workers/x.js')).toBe(true)
    expect(isNoSpaFallbackAssetPath('/wasm/jihad_core.wasm')).toBe(true)
    expect(isNoSpaFallbackAssetPath('/data/rocket_models/x/model.glb')).toBe(
      true,
    )
    expect(isNoSpaFallbackAssetPath('/stage2/page22')).toBe(false)
    expect(isNoSpaFallbackAssetPath('/')).toBe(false)
  })

  it('covers every documented prefix', () => {
    expect(NO_SPA_FALLBACK_PREFIXES.length).toBeGreaterThanOrEqual(4)
  })

  it('middleware 404s missing asset files without calling next', () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'jihad-tiles-'))
    try {
      const mw = createNoSpaFallbackAssetMiddleware(dir)
      let nextCalled = false
      const headers: Record<string, string> = {}
      let body = ''
      const res = {
        statusCode: 200,
        setHeader(name: string, value: string) {
          headers[name] = value
        },
        end(b?: string) {
          body = b ?? ''
        },
      }
      mw({ url: '/tiles/sanaa-uniform/12/2550/1872.jpg' }, res, () => {
        nextCalled = true
      })
      expect(nextCalled).toBe(false)
      expect(res.statusCode).toBe(404)
      expect(headers['Content-Type']).toMatch(/text\/plain/)
      expect(body).toMatch(/Not found/i)
    } finally {
      fs.rmSync(dir, { recursive: true, force: true })
    }
  })

  it('middleware calls next when the asset file exists', () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'jihad-tiles-'))
    try {
      const file = path.join(
        dir,
        'tiles',
        'sanaa-uniform',
        '10',
        '638',
        '467.jpg',
      )
      fs.mkdirSync(path.dirname(file), { recursive: true })
      fs.writeFileSync(file, 'fake-jpeg')
      const mw = createNoSpaFallbackAssetMiddleware(dir)
      let nextCalled = false
      mw({ url: '/tiles/sanaa-uniform/10/638/467.jpg' }, {
        statusCode: 200,
        setHeader() {},
        end() {},
      }, () => {
        nextCalled = true
      })
      expect(nextCalled).toBe(true)
    } finally {
      fs.rmSync(dir, { recursive: true, force: true })
    }
  })

  it('middleware calls next for SPA routes', () => {
    const mw = createNoSpaFallbackAssetMiddleware('/tmp')
    let nextCalled = false
    mw({ url: '/mission/2.2' }, {
      statusCode: 200,
      setHeader() {},
      end() {},
    }, () => {
      nextCalled = true
    })
    expect(nextCalled).toBe(true)
  })
})

describe('formatWasmPreviewError (J-GAP14)', () => {
  it('humanizes Aborted(undefined)', () => {
    const msg = formatWasmPreviewError(
      new Error('Aborted(undefined). Build with -sASSERTIONS for more info.'),
    )
    expect(msg).not.toMatch(/Aborted\(undefined\)/)
    expect(msg.toLowerCase()).toMatch(/launcher|preview|configuration/)
  })

  it('humanizes the empty Emscripten Aborted() form', () => {
    const msg = formatWasmPreviewError(
      new Error('Aborted(). Build with -sASSERTIONS for more info.'),
    )
    expect(msg).not.toMatch(/Aborted\(\)/)
    expect(msg.toLowerCase()).toMatch(/launcher|preview|wasm/)
  })

  it('passes through ordinary Error messages', () => {
    expect(formatWasmPreviewError(new Error('boom'))).toBe('boom')
  })
})
