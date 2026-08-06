/**
 * J-R7.39.2 — Vitest contract tests for the /api/bridge/status client.
 *
 * Closes Rule #10/#16 finding H2 on the wire side: the cockpit's bridge
 * health chip is fed by `fetchBridgeStatus`, which must hit the read-only
 * GET /api/bridge/status route and return the BridgeStatus snapshot
 * field-for-field (Rule #14 cross-language schema parity with
 * py_glue/m13_py/server/bridge.py::BridgeStatusResponse).
 *
 * @req SR-BRIDGE-STATUS-001 SR-BRIDGE-STATUS-002
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { api } from '../client'
import { fetchBridgeStatus, type BridgeStatus } from '../bridge'

beforeEach(() => {
  vi.restoreAllMocks()
})

function _stoppedStatus(): BridgeStatus {
  return {
    alive: false,
    uptime_s: 0,
    hal_platform: null,
    reason: 'daemon not started',
    tick_count: 0,
    last_tick_us: 0,
    mean_tick_us: 0,
    max_tick_us: 0,
    p50_tick_us: 0,
    p99_tick_us: 0,
    latency_p99_ms: 0,
    cmds_received: 0,
    cmds_dropped: 0,
    fb_published: 0,
    watchdog_trips: 0,
    watchdog_tripped: false,
    ws_relay_running: false,
    ws_bound_port: 0,
    ws_client_connected: false,
    ws_frames_in: 0,
    ws_frames_in_dropped: 0,
    ws_frames_out: 0,
    ws_decode_errors: 0,
    host_ready: false,
    readiness_reason: 'bridge daemon is not running',
    source_scope: 'host-process counters + mock HAL',
  }
}

describe('fetchBridgeStatus — wire contract', () => {
  it('GETs the read-only /bridge/status route', async () => {
    const spy = vi
      .spyOn(api, 'get')
      .mockResolvedValue({ data: _stoppedStatus() } as never)

    await fetchBridgeStatus()

    expect(spy).toHaveBeenCalledTimes(1)
    expect(spy.mock.calls[0][0]).toBe('/bridge/status')
  })

  it('returns the BridgeStatus snapshot verbatim (alive=true path)', async () => {
    const live: BridgeStatus = {
      ..._stoppedStatus(),
      alive: true,
      uptime_s: 12.5,
      hal_platform: 'mock_servo_hal',
      reason: null,
      tick_count: 4096,
      watchdog_tripped: true,
      watchdog_trips: 2,
    }
    vi.spyOn(api, 'get').mockResolvedValue({ data: live } as never)

    const got = await fetchBridgeStatus()

    expect(got.alive).toBe(true)
    expect(got.tick_count).toBe(4096)
    expect(got.hal_platform).toBe('mock_servo_hal')
    expect(got.watchdog_tripped).toBe(true)
    expect(got.watchdog_trips).toBe(2)
  })

  it('propagates the rejection so the caller can show "unavailable" (Rule #13)', async () => {
    vi.spyOn(api, 'get').mockRejectedValue(new Error('network down'))

    // The client must NOT swallow the error into a fabricated alive
    // flag — it rejects so the cockpit renders an explicit chip.
    await expect(fetchBridgeStatus()).rejects.toThrow('network down')
  })
})
