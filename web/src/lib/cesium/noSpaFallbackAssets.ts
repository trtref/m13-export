// SPDX-License-Identifier: Apache-2.0
//
// J-GAP13 — Vite SPA fallback must not serve index.html for missing
// static asset URLs under /tiles/, /cesium/, /wasm/, /data/.
//
// Founding failure: Cesium UrlTemplateImageryProvider requested a
// tile that was not in the local cache; Vite returned 200
// text/html (SPA index). Cesium decoded HTML as JPEG → InvalidStateError
// → black globe / torn-down imagery (same class as J-R7.8.1 Ion/GLB).
//
// Must run *before* Vite's htmlFallbackMiddleware (not as a post-hook):
// check `web/public` on disk; existing files call next() for static
// serving; missing asset paths end with 404.

import fs from 'node:fs'
import path from 'node:path'

/** Path prefixes that are binary/static assets, never SPA routes. */
export const NO_SPA_FALLBACK_PREFIXES = [
  '/tiles/',
  '/cesium/',
  '/wasm/',
  '/data/',
] as const

export function isNoSpaFallbackAssetPath(urlPath: string): boolean {
  const p = urlPath.split('?')[0] ?? ''
  return NO_SPA_FALLBACK_PREFIXES.some((prefix) => p.startsWith(prefix))
}

export type ConnectLikeReq = { url?: string }
export type ConnectLikeRes = {
  statusCode: number
  setHeader(name: string, value: string): void
  end(body?: string): void
}

/**
 * Factory: middleware bound to the Vite `publicDir` (usually `web/public`).
 */
export function createNoSpaFallbackAssetMiddleware(publicDir: string) {
  const root = path.resolve(publicDir)
  return function noSpaFallbackAssetMiddleware(
    req: ConnectLikeReq,
    res: ConnectLikeRes,
    next: () => void,
  ): void {
    const url = req.url ?? ''
    const urlPath = decodeURIComponent(url.split('?')[0] ?? '')
    if (!isNoSpaFallbackAssetPath(urlPath)) {
      next()
      return
    }
    const filePath = path.resolve(root, '.' + urlPath)
    if (!filePath.startsWith(root + path.sep) && filePath !== root) {
      res.statusCode = 403
      res.setHeader('Content-Type', 'text/plain; charset=utf-8')
      res.end('Forbidden')
      return
    }
    try {
      if (fs.existsSync(filePath) && fs.statSync(filePath).isFile()) {
        next()
        return
      }
    } catch {
      // fall through to 404
    }
    res.statusCode = 404
    res.setHeader('Content-Type', 'text/plain; charset=utf-8')
    res.end('Not found')
  }
}
