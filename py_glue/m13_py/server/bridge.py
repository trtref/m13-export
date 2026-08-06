"""J-R4.8.5 — Bridge daemon status + lifecycle FastAPI router.

Endpoints:

* ``GET  /api/bridge/status``         — alive flag, uptime, tick stats,
  watchdog, optional WS relay. Public (read-only telemetry — analogous
  to the LEDs on a Wi-Fi router).
* ``POST /api/bridge/daemon/start``   — start the singleton daemon
  with a MockServoHal backend. Audit-logged; engineer/operator role.
* ``POST /api/bridge/daemon/stop``    — stop the daemon. Audit-logged;
  engineer/operator role.

The status endpoint is the primary surface — the lifecycle endpoints
exist so the UI (GcsCockpitView.vue) can light up the indicator after
an operator action without requiring a separate shell to launch the
``apps/bridge_daemon`` executable.

Backend-first invariant: audit row is appended **before** the daemon
state mutates (Rule #3, DAL B). On lifecycle failure the audit row is
still committed — the operator's intent is captured even when the
backend reports an error.

@req SR-BRIDGE-STATUS-001  alive flag mirrors daemon.running()
@req SR-BRIDGE-STATUS-002  stats schema (tick + cmd + watchdog + HAL)
@req SR-BRIDGE-STATUS-003  start/stop are idempotent + audit-logged
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import audit, bridge_service
from .auth import require_role


router = APIRouter(prefix="/api/bridge", tags=["bridge"])


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class BridgeStatusResponse(BaseModel):
    """Response of ``GET /api/bridge/status``.

    Mirrors ``bridge_service.BridgeStatusSnapshot`` 1:1 — the
    Pydantic layer lives here so OpenAPI documentation stays in the
    HTTP module and the service module remains framework-agnostic.
    """

    # ─── Heartbeat ─────────────────────────────────────────────
    alive: bool = Field(
        ...,
        description="True iff the BridgeDaemon tick thread is running.",
    )
    uptime_s: float = Field(
        0.0,
        ge=0.0,
        description="Seconds since the daemon was started "
                    "(monotonic; 0.0 while stopped).",
    )
    hal_platform: Optional[str] = Field(
        None,
        description="HAL backend identifier (e.g. 'mock_servo_hal'). "
                    "None while the daemon is stopped.",
    )
    reason: Optional[str] = Field(
        None,
        description="Human-readable reason for alive=false "
                    "(None when alive=true).",
    )

    # ─── Tick stats ─────────────────────────────────────────────
    tick_count: int = 0
    last_tick_us: int = 0
    mean_tick_us: int = 0
    max_tick_us: int = 0
    p50_tick_us: int = 0
    p99_tick_us: int = 0
    latency_p99_ms: float = Field(
        0.0,
        description="p99 of per-tick work duration, in milliseconds "
                    "(derived from p99_tick_us / 1000).",
    )

    # ─── Command / feedback counters ────────────────────────────
    cmds_received: int = 0
    cmds_dropped: int = 0
    fb_published: int = 0

    # ─── Watchdog ────────────────────────────────────────────────
    watchdog_trips: int = 0
    watchdog_tripped: bool = False

    # ─── WS relay (J-R4.8.4) ─────────────────────────────────────
    ws_relay_running: bool = False
    ws_bound_port: int = 0
    ws_client_connected: bool = False
    ws_frames_in: int = 0
    ws_frames_in_dropped: int = 0
    ws_frames_out: int = 0
    ws_decode_errors: int = 0
    host_ready: bool = Field(
        False,
        description="Backend-owned readiness of daemon + relay + client + watchdog. "
                    "This is a host bench verdict, not flight-radio certification.",
    )
    readiness_reason: str = Field(
        ...,
        description="Fail-loud reason for the host_ready verdict.",
    )
    source_scope: str = Field(
        ...,
        description="Exact provenance scope of the counters and HAL.",
    )


class BridgeDaemonStartRequest(BaseModel):
    """Body of ``POST /api/bridge/daemon/start``. All fields optional."""

    tick_period_us: int = Field(
        1000,
        gt=0,
        description="Tick period in microseconds (default 1000 = 1 kHz).",
    )
    watchdog_timeout_ms: int = Field(
        100,
        gt=0,
        description="Watchdog timeout in ms (default 100, "
                    "SR-BRIDGE-WATCHDOG-001).",
    )


class BridgeDaemonLifecycleResponse(BaseModel):
    """Wraps ``BridgeStatusResponse`` with a was_running flag for ops."""

    was_running: bool = Field(
        ...,
        description="True if the daemon was already running when the "
                    "lifecycle request arrived (idempotent indicator).",
    )
    status: BridgeStatusResponse


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _snapshot_to_response(
    snap: bridge_service.BridgeStatusSnapshot,
) -> BridgeStatusResponse:
    return BridgeStatusResponse(
        alive=snap.alive,
        uptime_s=snap.uptime_s,
        hal_platform=snap.hal_platform,
        reason=snap.reason,
        tick_count=snap.tick_count,
        last_tick_us=snap.last_tick_us,
        mean_tick_us=snap.mean_tick_us,
        max_tick_us=snap.max_tick_us,
        p50_tick_us=snap.p50_tick_us,
        p99_tick_us=snap.p99_tick_us,
        latency_p99_ms=snap.latency_p99_ms,
        cmds_received=snap.cmds_received,
        cmds_dropped=snap.cmds_dropped,
        fb_published=snap.fb_published,
        watchdog_trips=snap.watchdog_trips,
        watchdog_tripped=snap.watchdog_tripped,
        ws_relay_running=snap.ws_relay_running,
        ws_bound_port=snap.ws_bound_port,
        ws_client_connected=snap.ws_client_connected,
        ws_frames_in=snap.ws_frames_in,
        ws_frames_in_dropped=snap.ws_frames_in_dropped,
        ws_frames_out=snap.ws_frames_out,
        ws_decode_errors=snap.ws_decode_errors,
        host_ready=snap.host_ready,
        readiness_reason=snap.readiness_reason,
        source_scope=snap.source_scope,
    )


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.get("/status", response_model=BridgeStatusResponse)
def get_status() -> BridgeStatusResponse:
    """Return the current bridge daemon health snapshot.

    Read-only telemetry — no auth required (Wi-Fi-router LED model).
    Reads atomic counters from C++ ``BridgeDaemon`` + the optional
    ``WsRelay``. No mutations.

    @req SR-BRIDGE-STATUS-001
    @req SR-BRIDGE-STATUS-002
    """
    snap = bridge_service.get_status()
    return _snapshot_to_response(snap)


@router.post(
    "/daemon/start",
    response_model=BridgeDaemonLifecycleResponse,
)
def daemon_start(
    body: BridgeDaemonStartRequest = BridgeDaemonStartRequest(),
    actor: str = Depends(require_role("engineer", "operator", "flight_director")),
) -> BridgeDaemonLifecycleResponse:
    """Start the singleton BridgeDaemon (mock HAL).

    Idempotent: a second start with identical config returns 200 with
    ``was_running=True``. Different config → ``409 Conflict`` (caller
    must stop first).

    @req SR-BRIDGE-STATUS-003 — start audit-logged + idempotent
    @req SR-DEP-001            — audit BEFORE state mutation
    """
    was_running = bridge_service.is_alive()

    # Audit BEFORE the state mutation (Rule #3). The summary includes
    # the requested config so a forensic reader can replay decisions.
    summary = (
        f"bridge.daemon.start "
        f"tick_us={body.tick_period_us} "
        f"watchdog_ms={body.watchdog_timeout_ms} "
        f"was_running={was_running}"
    )
    audit.append_internal(
        actor=actor,
        stageId="simulate",
        pageNumber="4.8",
        action="edit",
        summary=summary,
    )

    try:
        bridge_service.start_daemon(
            tick_period_us=body.tick_period_us,
            watchdog_timeout_ms=body.watchdog_timeout_ms,
        )
    except RuntimeError as exc:
        # Conflict: daemon running with different config. Audit row
        # has already been written above — intent capture is the
        # purpose of the audit chain even when the action fails.
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    snap = bridge_service.get_status()
    return BridgeDaemonLifecycleResponse(
        was_running=was_running,
        status=_snapshot_to_response(snap),
    )


@router.post(
    "/daemon/stop",
    response_model=BridgeDaemonLifecycleResponse,
)
def daemon_stop(
    actor: str = Depends(require_role("engineer", "operator", "flight_director")),
) -> BridgeDaemonLifecycleResponse:
    """Stop the daemon (and any active relay). Idempotent.

    @req SR-BRIDGE-STATUS-003 — stop audit-logged + idempotent
    @req SR-DEP-001            — audit BEFORE state mutation
    """
    was_running = bridge_service.is_alive()
    summary = f"bridge.daemon.stop was_running={was_running}"
    audit.append_internal(
        actor=actor,
        stageId="simulate",
        pageNumber="4.8",
        action="edit",
        summary=summary,
    )

    bridge_service.stop_daemon()

    snap = bridge_service.get_status()
    return BridgeDaemonLifecycleResponse(
        was_running=was_running,
        status=_snapshot_to_response(snap),
    )
