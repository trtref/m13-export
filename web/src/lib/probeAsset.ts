/**
 * Shared static-asset existence probe.
 *
 * Single source of truth for "does this optional static asset actually
 * ship?" — used before invoking a heavyweight loader (HDR environment,
 * GLB rocket model) so the common missing-asset case becomes a clean
 * `console.info` skip + procedural/preset fallback instead of a parse
 * error or a browser `requestfailed` network log.
 *
 * ## Why GET-with-range instead of HEAD?
 *
 * Vite's HTML middleware does not cleanly terminate `HEAD` responses for
 * missing assets — Chromium reports the request as `ERR_ABORTED`, which
 * the asset-audit tooling counts as a network failure even though the JS
 * fetch promise eventually resolves. A range-GET (`bytes=0-7`) avoids the
 * HEAD edge case while keeping the fail-path payload trivial (Vite's HTML
 * fallback is ~1.3 KB and ignores Range headers; real binary assets ship
 * Range-friendly responses, so the production cost is 8 bytes). The signal
 * we read is the response `content-type` header, not the body.
 *
 * ## Failure modes that resolve to `false` (asset absent / unusable)
 *
 *   * Network error (no server, CORS) — fail-loud is not appropriate here
 *     because the caller's fallback (procedural geometry / preset) is
 *     functionally correct.
 *   * Non-200/206 status (404 from a non-SPA server) — clean missing asset.
 *   * 200 + `text/html` content-type — the Vite SPA fallback trap (a missing
 *     asset served as `index.html`).
 *
 * @req SR-DSN-REUSABILITY-001 Rule #23 — shared-helper-first
 * (extracted from lib/three/lighting/hdrEnvironments.ts so the GLB loader
 *  in composers/buildRocket.ts reuses the same battle-tested probe).
 */
export async function probeAssetExists(url: string): Promise<boolean> {
  try {
    const resp = await fetch(url, {
      method: 'GET',
      headers: { Range: 'bytes=0-7' },
      cache: 'no-cache',
    })
    if (!resp.ok && resp.status !== 206) return false
    const ct = resp.headers.get('content-type') ?? ''
    if (ct.toLowerCase().startsWith('text/html')) return false
    // Drain the body so the connection can be reused / closed cleanly
    // (Chromium otherwise holds the response open and emits warnings).
    try {
      await resp.arrayBuffer()
    } catch {
      /* tolerate body-drain failure — header inspection already passed */
    }
    return true
  } catch {
    return false
  }
}
