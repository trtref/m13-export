/**
 * UniversalSpec v2 API client (R3.1 — Wave 1 backend, R3.2 — Wave 2 UI).
 *
 * Mirrors `py_glue/m13_py/server/universal_spec.py` and
 * `py_glue/m13_py/server/templates_registry.py`.
 *
 * The legacy ``rockets.ts`` keeps speaking v1 (binary back-compat for
 * existing pages). All new code — wizard, designer, form validators —
 * goes through this module.
 *
 * Backend-First (Rule #1): the UI never validates UniversalSpec on its
 * own. Every keystroke that matters submits to `validateRocket()` and
 * renders whatever the server returns; no client-side schema
 * duplication.
 */
import { api } from './client'

// ---------------------------------------------------------------------------
// Wire format — validation
// ---------------------------------------------------------------------------

/** Specific schema_loader exception class names. */
export type SchemaErrorClass =
  | 'SchemaError'
  | 'SchemaVersionError'
  | 'JsonSchemaError'
  | 'StageError'
  | 'PropulsionDiscriminatorError'
  | 'LaunchModeError'
  | 'RcsError'

export interface ValidationError {
  /** Dotted JSON-pointer-style path or '<root>'. */
  path: string
  /** Human-readable explanation. */
  message: string
  /** Specific exception class — drives UI severity / wording. */
  error_class: SchemaErrorClass | string
}

export interface ValidationResponse {
  valid: boolean
  error_count: number
  errors: ValidationError[]
  /**
   * Post-derived spec (ref_area filled, root mass rolled-up, RCS unit-normalised).
   * Populated only when ``valid === true``.
   */
  spec: Record<string, unknown> | null
}

// ---------------------------------------------------------------------------
// Wire format — templates
// ---------------------------------------------------------------------------

export interface TemplateInfo {
  template_id: string
  display_name: string
  family: string
  /** First non-empty line of the template's provenance.notes. */
  description: string
}

export interface TemplatesResponse {
  templates: TemplateInfo[]
}

export interface FromTemplateRequest {
  template: string
  /** Deep-merged into the template before validation. */
  overrides?: Record<string, unknown>
}

// ---------------------------------------------------------------------------
// Endpoints
// ---------------------------------------------------------------------------

/** Fetch the canonical JSON Schema document for v2. Cached client-side via 1h Cache-Control. */
export async function fetchSchema(): Promise<Record<string, unknown>> {
  const { data } = await api.get<Record<string, unknown>>('/schema/v2')
  return data
}

/**
 * Validate an arbitrary JSON object against UniversalSpec v2.
 *
 * Always returns 200 OK with `{valid, errors, spec?}`. HTTP 4xx is
 * reserved for genuinely broken requests (non-JSON, empty body, …).
 */
export async function validateRocket(
  body: Record<string, unknown>,
): Promise<ValidationResponse> {
  const { data } = await api.post<ValidationResponse>(
    '/rockets/validate',
    body,
  )
  return data
}

/** List every stock template under `data/templates/`. */
export async function fetchTemplates(): Promise<TemplatesResponse> {
  const { data } = await api.get<TemplatesResponse>('/templates')
  return data
}

/** Instantiate a template + merge overrides + validate end-to-end. */
export async function rocketFromTemplate(
  body: FromTemplateRequest,
): Promise<ValidationResponse> {
  const { data } = await api.post<ValidationResponse>(
    '/rockets/from_template',
    body,
  )
  return data
}

// ---------------------------------------------------------------------------
// UI helpers
// ---------------------------------------------------------------------------

/**
 * Pull a leaf scalar out of a v2 spec by dotted path.
 *
 * `getByPath(spec, 'meta.id')`            → spec.meta.id
 * `getByPath(spec, 'stages[0].propellant')` → spec.stages[0].propellant
 *
 * Returns ``undefined`` on any miss — never throws.
 */
export function getByPath(
  spec: Record<string, unknown>,
  path: string,
): unknown {
  if (!path || path === '<root>') return spec
  const parts = path.split(/\.|\[|\]/).filter(Boolean)
  let cur: unknown = spec
  for (const p of parts) {
    if (cur === null || cur === undefined) return undefined
    if (Array.isArray(cur)) {
      const idx = Number.parseInt(p, 10)
      if (Number.isNaN(idx)) return undefined
      cur = cur[idx]
    } else if (typeof cur === 'object') {
      cur = (cur as Record<string, unknown>)[p]
    } else {
      return undefined
    }
  }
  return cur
}

/**
 * Group validation errors by the **top-level** segment of their path
 * so the form can render per-section (geometry/mass/stages/…) banners.
 *
 *   path "geometry.diameter_m" → bucket "geometry"
 *   path "stages[0].propellant" → bucket "stages"
 *   path "<root>" → bucket "<root>"
 */
export function groupErrorsByTopLevel(
  errors: ValidationError[],
): Record<string, ValidationError[]> {
  const out: Record<string, ValidationError[]> = {}
  for (const err of errors) {
    const head = (err.path.split(/\.|\[/, 1)[0] ?? '<root>') || '<root>'
    if (!out[head]) out[head] = []
    out[head].push(err)
  }
  return out
}
