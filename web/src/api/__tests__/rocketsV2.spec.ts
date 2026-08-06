/**
 * Vitest unit tests for the /api/rocketsV2 client (R3.1 + R3.2).
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { api } from '../client'
import {
  fetchSchema,
  fetchTemplates,
  rocketFromTemplate,
  validateRocket,
  getByPath,
  groupErrorsByTopLevel,
  type ValidationError,
  type ValidationResponse,
} from '../rocketsV2'

beforeEach(() => {
  vi.restoreAllMocks()
})

function _validResponse(): ValidationResponse {
  return {
    valid: true,
    error_count: 0,
    errors: [],
    spec: {
      schema_version: { major: 2, minor: 0 },
      meta: { id: 'demo', display_name: 'Demo', family: 'test' },
      geometry: { length_m: 5.0, diameter_m: 0.2, ref_area_m2: 0.0314 },
      stages: [{ stage_id: 'main', propellant: 'solid' }],
    },
  }
}

function _err(path: string, klass = 'JsonSchemaError'): ValidationError {
  return { path, message: `bad ${path}`, error_class: klass }
}

// ---------------------------------------------------------------------------
// Endpoints
// ---------------------------------------------------------------------------

describe('rocketsV2 — fetchSchema', () => {
  it('GETs /schema/v2 and returns the document', async () => {
    const spy = vi
      .spyOn(api, 'get')
      .mockResolvedValue({ data: { $id: 'x' } } as never)
    const out = await fetchSchema()
    expect(spy).toHaveBeenCalledWith('/schema/v2')
    expect(out.$id).toBe('x')
  })
})

describe('rocketsV2 — validateRocket', () => {
  it('POSTs the body to /rockets/validate', async () => {
    const spy = vi
      .spyOn(api, 'post')
      .mockResolvedValue({ data: _validResponse() } as never)
    const out = await validateRocket({ schema_version: { major: 2 } })
    expect(spy).toHaveBeenCalledWith('/rockets/validate', {
      schema_version: { major: 2 },
    })
    expect(out.valid).toBe(true)
    expect(out.spec).not.toBeNull()
  })
})

describe('rocketsV2 — fetchTemplates', () => {
  it('GETs /templates', async () => {
    const spy = vi
      .spyOn(api, 'get')
      .mockResolvedValue({ data: { templates: [] } } as never)
    const out = await fetchTemplates()
    expect(spy).toHaveBeenCalledWith('/templates')
    expect(out.templates).toEqual([])
  })
})

describe('rocketsV2 — rocketFromTemplate', () => {
  it('POSTs template + overrides to /rockets/from_template', async () => {
    const spy = vi
      .spyOn(api, 'post')
      .mockResolvedValue({ data: _validResponse() } as never)
    await rocketFromTemplate({
      template: 'single_solid',
      overrides: { meta: { id: 'mine' } },
    })
    expect(spy).toHaveBeenCalledWith('/rockets/from_template', {
      template: 'single_solid',
      overrides: { meta: { id: 'mine' } },
    })
  })
})

// ---------------------------------------------------------------------------
// getByPath
// ---------------------------------------------------------------------------

describe('rocketsV2 — getByPath', () => {
  it('walks dotted paths', () => {
    const spec = { meta: { id: 'demo', display_name: 'Demo' } }
    expect(getByPath(spec, 'meta.id')).toBe('demo')
    expect(getByPath(spec, 'meta.display_name')).toBe('Demo')
  })

  it('walks list indices via [n]', () => {
    const spec = {
      stages: [
        { stage_id: 'booster', propellant: 'solid' },
        { stage_id: 'sustainer', propellant: 'liquid' },
      ],
    }
    expect(getByPath(spec, 'stages[0].stage_id')).toBe('booster')
    expect(getByPath(spec, 'stages[1].propellant')).toBe('liquid')
  })

  it('returns undefined on miss without throwing', () => {
    expect(getByPath({ a: 1 }, 'a.b.c')).toBe(undefined)
    expect(getByPath({}, 'stages[3].x')).toBe(undefined)
  })

  it('returns the spec itself for empty path or <root>', () => {
    const spec = { meta: { id: 'x' } }
    expect(getByPath(spec, '')).toBe(spec)
    expect(getByPath(spec, '<root>')).toBe(spec)
  })
})

// ---------------------------------------------------------------------------
// groupErrorsByTopLevel
// ---------------------------------------------------------------------------

describe('rocketsV2 — groupErrorsByTopLevel', () => {
  it('buckets dotted paths by their leading segment', () => {
    const errors = [
      _err('meta.id'),
      _err('meta.display_name'),
      _err('geometry.diameter_m'),
      _err('stages[0].propellant'),
      _err('<root>'),
    ]
    const out = groupErrorsByTopLevel(errors)
    expect(Object.keys(out).sort()).toEqual([
      '<root>', 'geometry', 'meta', 'stages',
    ])
    expect(out.meta).toHaveLength(2)
    expect(out.stages).toHaveLength(1)
  })

  it('handles empty error list', () => {
    expect(groupErrorsByTopLevel([])).toEqual({})
  })
})
