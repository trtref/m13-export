/**
 * J-R12.1.4 — typed client for the Rocket Product Page endpoints.
 *
 * Two surfaces:
 *
 *   1. `fetchProductCard(id)` — `GET /api/rockets/{id}/product_card`,
 *      returns the joined `ProductCard` DTO (UniversalSpec manifest +
 *      curated `datasheet.yaml`). Mirrors the Pydantic shape declared
 *      in `py_glue/m13_py/server/rocket_product.py` so a backend schema
 *      bump trips the TS compiler before runtime.
 *
 *   2. `getDatasheetPdfUrl(id)` — direct URL string for the per-rocket
 *      PDF datasheet. Used as an `<a href>` target so the browser
 *      handles the download natively (no Axios blob juggling, no
 *      auth header surprise). The URL is derived from the axios
 *      `api.defaults.baseURL` so dev-proxy + prod-deploy both work
 *      without per-environment branching.
 *
 * @req SR-PRODPAGE-001 SR-PRODPAGE-007
 */
import { api } from './client'

// ──────────────────────────────────────────────────────────────────────────
// DTO shapes — keep in sync with py_glue/m13_py/server/rocket_product.py
// ──────────────────────────────────────────────────────────────────────────

export type SpecGroup =
  | 'geometry'
  | 'mass'
  | 'propulsion'
  | 'performance'
  | 'envelope'
  | 'guidance'

export type Classification =
  | 'tactical'
  | 'strategic'
  | 'sounding'
  | 'research'
  | 'test'

export interface SpecRow {
  label: string
  value: string
  group: SpecGroup
}

export interface ProductCard {
  id: string
  display_name: string
  family: string | null
  nation: string | null
  operator_class: string | null
  classification: Classification
  summary: string
  mission_capabilities: string[]
  potential_targets: string[]
  technical_specs: SpecRow[]
  envelope: Record<string, unknown> | null
  validation_spec: Record<string, unknown> | null
}

// ──────────────────────────────────────────────────────────────────────────
// HTTP surface
// ──────────────────────────────────────────────────────────────────────────

export async function fetchProductCard(id: string): Promise<ProductCard> {
  const res = await api.get<ProductCard>(
    `/rockets/${encodeURIComponent(id)}/product_card`,
  )
  return res.data
}

/**
 * URL for the per-rocket PDF datasheet. Used as an `<a href>` target —
 * never call this with axios, the browser must handle the streaming
 * response so the Save-As dialog fires natively.
 *
 * Derived from `api.defaults.baseURL` so the URL stays correct in dev
 * (`/api` → vite proxy → `:8000`) and in production (`/api` mounted on
 * the same host as the SPA).
 */
export function getDatasheetPdfUrl(id: string): string {
  const base = api.defaults.baseURL ?? '/api'
  const trimmed = base.replace(/\/+$/, '')
  return `${trimmed}/rockets/${encodeURIComponent(id)}/datasheet.pdf`
}
