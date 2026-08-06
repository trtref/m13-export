/**
 * Vitest unit tests for the /api/mdb client (J-R3.15.9).
 *
 * Covers:
 *   • All 9 endpoints forward the right path + params to the shared
 *     axios instance.
 *   • Filter parameters drop undefined keys (so the URL stays clean
 *     when the user picks "any").
 *   • Pure UI helpers (`formatRange`, `shortSha`, `formatSchemaVersion`,
 *     and the tone tables).
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { api } from '../client'
import {
  AVAILABILITY_TONE,
  COMPONENT_KIND_TONE,
  DAL_TONE,
  formatRange,
  formatRate,
  formatSchemaVersion,
  getAlgorithm,
  getCommand,
  getComponent,
  getHealth,
  getParameter,
  listAlgorithms,
  listCategories,
  listCommands,
  listComponents,
  listParameters,
  shortSha,
  validateCommand,
  validateValue,
  type AlgorithmMeta,
  type CommandMeta,
  type ComponentMeta,
  type MdbHealth,
  type ParameterMeta,
} from '../mdb'

beforeEach(() => {
  vi.restoreAllMocks()
})

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

function _health(): MdbHealth {
  return {
    schema_sha256: 'a'.repeat(64),
    schema_version: [1, 0, 0] as const,
    parameter_count: 46,
    command_count: 5,
    algorithm_count: 31,
    component_count: 16,
  }
}

function _component(id = 'imu_primary'): ComponentMeta {
  return {
    id,
    kind: 'imu',
    label: 'Primary IMU',
    dal: 'A',
    srs_refs: ['SR-MDB-008', 'SR-NAV-003'],
    description_en: 'Primary 6-DOF IMU',
    description_ar: 'وحدة قصور ذاتي',
  }
}

function _param(name = 'mass_kg'): ParameterMeta {
  return {
    name,
    type: 'double',
    unit: 'kg',
    range: [0.0, 1000.0],
    dal: 'B',
    category: 'vehicle',
    rate_hz: 0,
    srs_refs: ['SR-VEH-001'],
    description_en: 'Vehicle mass',
    description_ar: 'كتلة المركبة',
  }
}

function _cmd(name = 'set_mode'): CommandMeta {
  return {
    name,
    args: [{ name: 'mode', type: 'enum', values: ['idle', 'armed'] }],
    verification_required: true,
    dal: 'A',
    srs_refs: ['SR-CMD-001'],
    description_en: 'Set system mode',
    description_ar: 'تعيين وضع النظام',
  }
}

function _algo(id = 'pn'): AlgorithmMeta {
  return {
    id,
    kind: 'guidance',
    label: 'Proportional Navigation',
    availability: 'available',
    dal: 'B',
    phases: ['boost', 'midcourse'],
    srs_refs: ['SR-MDB-007'],
    description_en: 'Classical PN',
    description_ar: '',
  }
}

// ---------------------------------------------------------------------------
// Endpoints
// ---------------------------------------------------------------------------

describe('mdb — GET /mdb/health', () => {
  it('returns the schema identity payload', async () => {
    const fake = _health()
    const spy = vi.spyOn(api, 'get').mockResolvedValue({ data: fake } as never)
    const out = await getHealth()
    expect(spy).toHaveBeenCalledWith('/mdb/health')
    expect(out).toEqual(fake)
  })
})

describe('mdb — GET /mdb/parameters', () => {
  it('forwards no params when the filter is empty', async () => {
    const spy = vi.spyOn(api, 'get').mockResolvedValue({ data: [] } as never)
    await listParameters()
    expect(spy).toHaveBeenCalledWith('/mdb/parameters', { params: {} })
  })

  it('forwards category + dal when provided', async () => {
    const spy = vi
      .spyOn(api, 'get')
      .mockResolvedValue({ data: [_param()] } as never)
    const out = await listParameters({ category: 'vehicle', dal: 'B' })
    expect(spy).toHaveBeenCalledWith('/mdb/parameters', {
      params: { category: 'vehicle', dal: 'B' },
    })
    expect(out[0]?.name).toBe('mass_kg')
  })
})

describe('mdb — GET /mdb/parameter/{name}', () => {
  it('URL-encodes the parameter name', async () => {
    const spy = vi
      .spyOn(api, 'get')
      .mockResolvedValue({ data: _param('weird name') } as never)
    await getParameter('weird name')
    expect(spy).toHaveBeenCalledWith('/mdb/parameter/weird%20name')
  })
})

describe('mdb — GET /mdb/categories', () => {
  it('returns the sorted category strings', async () => {
    const spy = vi
      .spyOn(api, 'get')
      .mockResolvedValue({ data: ['vehicle', 'propulsion'] } as never)
    const out = await listCategories()
    expect(spy).toHaveBeenCalledWith('/mdb/categories')
    expect(out).toEqual(['vehicle', 'propulsion'])
  })
})

describe('mdb — GET /mdb/commands', () => {
  it('forwards dal filter when provided', async () => {
    const spy = vi
      .spyOn(api, 'get')
      .mockResolvedValue({ data: [_cmd()] } as never)
    await listCommands({ dal: 'A' })
    expect(spy).toHaveBeenCalledWith('/mdb/commands', { params: { dal: 'A' } })
  })

  it('forwards no params when no filter', async () => {
    const spy = vi.spyOn(api, 'get').mockResolvedValue({ data: [] } as never)
    await listCommands()
    expect(spy).toHaveBeenCalledWith('/mdb/commands', { params: {} })
  })
})

describe('mdb — GET /mdb/command/{name}', () => {
  it('URL-encodes the command name', async () => {
    const spy = vi
      .spyOn(api, 'get')
      .mockResolvedValue({ data: _cmd() } as never)
    await getCommand('set/mode')
    expect(spy).toHaveBeenCalledWith('/mdb/command/set%2Fmode')
  })
})

describe('mdb — GET /mdb/algorithms', () => {
  it('forwards kind + dal + availability when set', async () => {
    const spy = vi
      .spyOn(api, 'get')
      .mockResolvedValue({ data: [_algo()] } as never)
    await listAlgorithms({
      kind: 'guidance',
      dal: 'B',
      availability: 'available',
    })
    expect(spy).toHaveBeenCalledWith('/mdb/algorithms', {
      params: { kind: 'guidance', dal: 'B', availability: 'available' },
    })
  })

  it('omits empty filter dimensions', async () => {
    const spy = vi.spyOn(api, 'get').mockResolvedValue({ data: [] } as never)
    await listAlgorithms({ kind: 'guidance' })
    expect(spy).toHaveBeenCalledWith('/mdb/algorithms', {
      params: { kind: 'guidance' },
    })
  })
})

describe('mdb — GET /mdb/algorithm/{id}', () => {
  it('URL-encodes the algorithm id', async () => {
    const spy = vi
      .spyOn(api, 'get')
      .mockResolvedValue({ data: _algo() } as never)
    await getAlgorithm('pitch program/v2')
    expect(spy).toHaveBeenCalledWith('/mdb/algorithm/pitch%20program%2Fv2')
  })
})

describe('mdb — GET /mdb/components', () => {
  it('forwards no params when filter empty', async () => {
    const spy = vi.spyOn(api, 'get').mockResolvedValue({ data: [] } as never)
    await listComponents()
    expect(spy).toHaveBeenCalledWith('/mdb/components', { params: {} })
  })

  it('forwards kind + dal filters', async () => {
    const spy = vi
      .spyOn(api, 'get')
      .mockResolvedValue({ data: [_component()] } as never)
    const out = await listComponents({ kind: 'imu', dal: 'A' })
    expect(spy).toHaveBeenCalledWith('/mdb/components', {
      params: { kind: 'imu', dal: 'A' },
    })
    expect(out[0]?.id).toBe('imu_primary')
  })

  it('omits unset filter dimensions', async () => {
    const spy = vi.spyOn(api, 'get').mockResolvedValue({ data: [] } as never)
    await listComponents({ kind: 'servo' })
    expect(spy).toHaveBeenCalledWith('/mdb/components', {
      params: { kind: 'servo' },
    })
  })
})

describe('mdb — GET /mdb/component/{id}', () => {
  it('URL-encodes the component id', async () => {
    const spy = vi
      .spyOn(api, 'get')
      .mockResolvedValue({ data: _component() } as never)
    await getComponent('imu/primary')
    expect(spy).toHaveBeenCalledWith('/mdb/component/imu%2Fprimary')
  })
})

describe('mdb — POST /mdb/validate', () => {
  it('forwards name + value as the JSON body', async () => {
    const spy = vi
      .spyOn(api, 'post')
      .mockResolvedValue({ data: { ok: true, detail: null, parameter: _param() } } as never)
    const out = await validateValue('mass_kg', 42)
    expect(spy).toHaveBeenCalledWith('/mdb/validate', { name: 'mass_kg', value: 42 })
    expect(out.ok).toBe(true)
  })
})

describe('mdb — POST /mdb/validate_command', () => {
  it('forwards the args dictionary', async () => {
    const spy = vi
      .spyOn(api, 'post')
      .mockResolvedValue({ data: { ok: true, detail: null, command: _cmd() } } as never)
    await validateCommand('set_mode', { mode: 'armed' })
    expect(spy).toHaveBeenCalledWith('/mdb/validate_command', {
      name: 'set_mode',
      args: { mode: 'armed' },
    })
  })

  it('defaults args to {} when omitted', async () => {
    const spy = vi
      .spyOn(api, 'post')
      .mockResolvedValue({ data: { ok: true, detail: null, command: _cmd() } } as never)
    await validateCommand('noop')
    expect(spy).toHaveBeenCalledWith('/mdb/validate_command', {
      name: 'noop',
      args: {},
    })
  })
})

// ---------------------------------------------------------------------------
// Pure UI helpers
// ---------------------------------------------------------------------------

describe('mdb — formatSchemaVersion', () => {
  it('joins the SemVer triplet with dots', () => {
    expect(formatSchemaVersion([1, 0, 0])).toBe('1.0.0')
    expect(formatSchemaVersion([3, 15, 9])).toBe('3.15.9')
  })
})

describe('mdb — shortSha', () => {
  it('compacts a 64-char digest', () => {
    const sha = '0123456789abcdef'.repeat(4) // 64 chars
    expect(shortSha(sha)).toBe('01234567…cdef')
  })

  it('returns the input unchanged when shorter than 16 chars', () => {
    expect(shortSha('abc')).toBe('abc')
  })
})

describe('mdb — formatRange', () => {
  it('formats a numeric range with unit', () => {
    expect(formatRange([0, 100], 'kg')).toBe('[0, 100] kg')
  })

  it('formats a numeric range without unit', () => {
    expect(formatRange([0, 1])).toBe('[0, 1]')
  })

  it('returns em-dash when range is null or undefined', () => {
    expect(formatRange(null)).toBe('—')
    expect(formatRange(undefined)).toBe('—')
  })
})

describe('mdb — tone tables', () => {
  it('DAL_TONE has all 4 DAL levels', () => {
    expect(Object.keys(DAL_TONE).sort()).toEqual(['A', 'B', 'C', 'D'])
  })

  it('AVAILABILITY_TONE has all 4 availability states', () => {
    expect(Object.keys(AVAILABILITY_TONE).sort()).toEqual([
      'available',
      'beta',
      'deprecated',
      'experimental',
    ])
  })

  it('COMPONENT_KIND_TONE has all 13 component kinds', () => {
    expect(Object.keys(COMPONENT_KIND_TONE).sort()).toEqual([
      'baro', 'battery', 'comms', 'fc', 'gps', 'imu',
      'mag', 'pitot', 'power', 'pyro', 'seeker', 'servo', 'storage',
    ])
  })
})

describe('mdb — formatRate', () => {
  it('returns Hz for positive rates', () => {
    expect(formatRate(200)).toBe('200 Hz')
    expect(formatRate(0.5)).toBe('0.5 Hz')
  })

  it('returns em-dash for 0 (static / event-driven)', () => {
    expect(formatRate(0)).toBe('—')
  })

  it('returns em-dash for negative input (defensive)', () => {
    expect(formatRate(-1)).toBe('—')
  })
})
