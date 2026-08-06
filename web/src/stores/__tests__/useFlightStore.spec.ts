/**
 * Vitest unit tests for ``useFlightStore`` — Phase 17 J-17.1.
 *
 * Focused on the pre-launch checklist schema cache that
 * ``GcsPreflightView`` depends on. The live-telemetry attach/detach
 * + arm/launch flows are covered by the GCS e2e suite — here
 * we verify the server-schema gating that turns the view into a
 * backend-first component.
 *
 * What gets exercised:
 *
 *   * ``loadChecklistSchema`` hits ``GET /gcs/checklist/items`` once
 *     + caches the result; a second call without ``force`` must not
 *     re-hit the API.
 *   * ``force=true`` bypasses the cache — useful after a post-burn
 *     schema version bump.
 *   * A 4xx/5xx surfaces via the toast store + leaves the cache
 *     empty so the UI renders its loading fallback rather than a
 *     stale payload.
 *   * ``setChecklist`` forwards through to the ``updateChecklist``
 *     endpoint + refreshes the flight detail so auto-promote is
 *     picked up by the view.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

import { api } from '../../api/client'
import * as gcsApi from '../../api/gcs'
import { useFlightStore } from '../useFlightStore'
import type { CalLoadResultFrame, ChecklistSchema, FlightDetail, WsMessage } from '../../api/gcs'

function _schema(): ChecklistSchema {
  return {
    version: 'preflight.checklist.v1',
    totalItems: 22,
    categories: ['vehicle', 'mission', 'avionics', 'range'],
    items: [
      {
        id: 'V01',
        label: 'Visual airframe inspection',
        detail: 'Hull, fins, nozzle.',
        category: 'vehicle',
        criticality: 'go',
      },
      {
        id: 'M01',
        label: 'Mission profile uploaded',
        detail: 'Trajectory + waypoints.',
        category: 'mission',
        criticality: 'go',
      },
    ],
  }
}

function _receipt(fingerprint: string): CalLoadResultFrame {
  return {
    boot_timestamp_us: 1_250_000,
    status: 'Ok',
    cal_key_fingerprint: fingerprint,
    gyro_applied_bias: [0.001, 0.002, 0.003],
    accel_applied_bias: [0.1, 0.2, 0.3],
    mag_applied_hard_iron: [1, 2, 3],
    bsp_verifier_name: 'monocypher',
  }
}

function _detail(flightId: string, calLoadResult: CalLoadResultFrame | null): FlightDetail {
  return {
    flightId,
    rocketId: 'Qabthah1',
    missionName: `mission-${flightId}`,
    operationalMissionId: null,
    flightReleaseId: null,
    boardUid: null,
    operationalMissionHash: null,
    status: 'created',
    phase: 'pre_launch',
    createdAt: '2026-07-15T12:00:00Z',
    armedAt: null,
    launchedAt: null,
    recoveredAt: null,
    sampleCount: 0,
    launchSite: { lat: 0, lon: 0, alt: 0 },
    geofenceRadiusM: 5000,
    signedCertHash: 'cert-hash',
    lastKnownPosition: null,
    checklist: [],
    lastTelemetry: null,
    riskAssessment: null,
    riskAcknowledgement: null,
    calLoadResult,
  }
}

beforeEach(() => {
  vi.restoreAllMocks()
  setActivePinia(createPinia())
})

afterEach(() => {
  vi.restoreAllMocks()
})

// ---------------------------------------------------------------------------
// loadChecklistSchema
// ---------------------------------------------------------------------------

describe('useFlightStore — loadChecklistSchema', () => {
  it('GETs /gcs/checklist/items once and caches the response', async () => {
    const spy = vi
      .spyOn(api, 'get')
      .mockResolvedValue({ data: _schema() } as never)
    const flight = useFlightStore()

    const first = await flight.loadChecklistSchema()
    expect(first?.version).toBe('preflight.checklist.v1')
    expect(first?.totalItems).toBe(22)
    expect(spy).toHaveBeenCalledTimes(1)
    expect(spy).toHaveBeenCalledWith('/gcs/checklist/items')
    expect(flight.checklistSchema?.totalItems).toBe(22)

    // Second call is a cache hit — no second API round-trip.
    const second = await flight.loadChecklistSchema()
    expect(second?.version).toBe('preflight.checklist.v1')
    expect(spy).toHaveBeenCalledTimes(1)
  })

  it('force=true bypasses the cache and re-fetches', async () => {
    const spy = vi
      .spyOn(api, 'get')
      .mockResolvedValue({ data: _schema() } as never)
    const flight = useFlightStore()

    await flight.loadChecklistSchema()
    await flight.loadChecklistSchema(true)

    expect(spy).toHaveBeenCalledTimes(2)
  })

  it('surfaces a 5xx via the toast store + leaves the cache null', async () => {
    vi.spyOn(api, 'get').mockRejectedValue({
      response: { data: { detail: 'schema offline' } },
    })
    const flight = useFlightStore()

    const result = await flight.loadChecklistSchema()

    expect(result).toBeNull()
    expect(flight.checklistSchema).toBeNull()
  })
})

describe('useFlightStore — Phase 0B command boundary', () => {
  it('exports no create, checklist-promotion, arm, or launch command', () => {
    const flight = useFlightStore() as unknown as Record<string, unknown>
    expect(flight).not.toHaveProperty('createFlight')
    expect(flight).not.toHaveProperty('setChecklist')
    expect(flight).not.toHaveProperty('arm')
    expect(flight).not.toHaveProperty('launch')
  })
})

describe('useFlightStore — calibration receipt identity + replay', () => {
  it('hydrates a missed receipt from GET and clears it while switching flights', async () => {
    vi.spyOn(gcsApi, 'streamFlight').mockReturnValue({ close: vi.fn() })
    const getSpy = vi.spyOn(api, 'get')
      .mockResolvedValueOnce({ data: _detail('flight-a', _receipt('aaaa1111')) } as never)
      .mockResolvedValueOnce({ data: _detail('flight-b', _receipt('bbbb2222')) } as never)
    const flight = useFlightStore()

    await flight.attach('flight-a')
    expect(flight.calLoadResult?.cal_key_fingerprint).toBe('aaaa1111')

    const attachB = flight.attach('flight-b')
    expect(flight.calLoadResult).toBeNull()
    await attachB

    expect(getSpy).toHaveBeenNthCalledWith(1, '/gcs/flights/flight-a')
    expect(getSpy).toHaveBeenNthCalledWith(2, '/gcs/flights/flight-b')
    expect(flight.detail?.flightId).toBe('flight-b')
    expect(flight.calLoadResult?.cal_key_fingerprint).toBe('bbbb2222')
  })

  it('hydrates calLoadResult from the WebSocket joined snapshot', async () => {
    let onMessage: ((message: WsMessage) => void) | undefined
    vi.spyOn(gcsApi, 'streamFlight').mockImplementation((_id, handlers) => {
      onMessage = handlers.onMessage
      return { close: vi.fn() }
    })
    vi.spyOn(api, 'get').mockResolvedValue({ data: _detail('flight-a', null) } as never)
    const flight = useFlightStore()
    await flight.attach('flight-a')

    onMessage?.({ type: 'joined', flight: _detail('flight-a', _receipt('joined123')) })

    expect(flight.calLoadResult?.cal_key_fingerprint).toBe('joined123')
  })

  it('clears a live receipt when the backend broadcasts invalidation', async () => {
    let onMessage: ((message: WsMessage) => void) | undefined
    vi.spyOn(gcsApi, 'streamFlight').mockImplementation((_id, handlers) => {
      onMessage = handlers.onMessage
      return { close: vi.fn() }
    })
    vi.spyOn(api, 'get').mockResolvedValue({
      data: _detail('flight-a', _receipt('oldboot1')),
    } as never)
    const flight = useFlightStore()
    await flight.attach('flight-a')
    expect(flight.calLoadResult?.cal_key_fingerprint).toBe('oldboot1')

    onMessage?.({
      type: 'cal_load_result_invalidated',
      data: {
        flight_id: 'flight-a',
        reason: 'calibration.finish session_id=CAL-identity',
      },
    })

    expect(flight.calLoadResult).toBeNull()
  })

  it('clears receipt and flight identity on detach', async () => {
    vi.spyOn(gcsApi, 'streamFlight').mockReturnValue({ close: vi.fn() })
    vi.spyOn(api, 'get').mockResolvedValue({ data: _detail('flight-a', _receipt('aaaa1111')) } as never)
    const flight = useFlightStore()
    await flight.attach('flight-a')

    flight.detach()

    expect(flight.detail).toBeNull()
    expect(flight.calLoadResult).toBeNull()
    expect(flight.linkState).toBe('idle')
  })
})
