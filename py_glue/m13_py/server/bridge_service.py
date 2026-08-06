"""J-R4.8.5 — Bridge daemon singleton manager.

Owns the process-wide `BridgeDaemon` (and optional `WsRelay`) so the
FastAPI status endpoint and other server modules read a single, lock-
free stats source. The daemon class is the C++ `jihad::bridge::
BridgeDaemon` exposed via `m13_py.bridge.BridgeDaemon`; this module
adds:

* lifecycle (start / stop, idempotent),
* uptime tracking (Python-side monotonic clock — the C++ daemon does
  not track wall-clock uptime),
* test reset hook.

The daemon is **not** auto-started at app boot. An operator (or test)
must explicitly call ``start_daemon(...)`` — this matches the
hardware-bound nature of the bridge (Rule #2: hardware-first for
flight code). While stopped, ``get_status()`` returns
``alive=False, reason="daemon not started"``.

@req SR-BRIDGE-STATUS-001 — alive flag mirrors daemon.running()
@req SR-BRIDGE-STATUS-002 — stats schema (tick / cmd / watchdog / HAL)
@req SR-BRIDGE-STATUS-003 — singleton lifecycle (idempotent start/stop)
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

import m13_py


# ---------------------------------------------------------------------------
# Module-level singletons.
# ---------------------------------------------------------------------------

_LOCK = threading.RLock()
_DAEMON: Optional["m13_py.bridge.BridgeDaemon"] = None
_RELAY: Optional["m13_py.bridge.WsRelay"] = None
_START_MONO_S: Optional[float] = None

# Only a bridge implementation that produces measurements from the target
# device may use this scope.  The current daemon is intentionally backed by
# ``MockServoHal`` and therefore reports ``host-process counters + mock HAL``.
# Hardware probes use this exact token as an attestation boundary; process
# liveness alone must never upgrade generated data to ``source=hardware``.
REAL_HAL_SOURCE_SCOPE = "device-hal-measurements"
_CONFIG_SNAPSHOT: Optional["BridgeStartConfig"] = None


# ---------------------------------------------------------------------------
# Schemas (plain dataclasses — pydantic schemas live in bridge.py).
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BridgeStartConfig:
    """Configuration captured when ``start_daemon`` is called.

    Pinned for idempotency checks: a second ``start_daemon`` call with
    a *different* config raises rather than silently reconfiguring a
    running daemon (which would race the tick thread).
    """
    tick_period_us: int = 1000      # 1 kHz default
    watchdog_timeout_ms: int = 100  # SR-BRIDGE-WATCHDOG-001 default


@dataclass(frozen=True)
class BridgeStatusSnapshot:
    """Lock-free stats snapshot returned to the FastAPI router.

    All numeric fields are zero / falsy while the daemon is stopped.
    The Pydantic response schema in ``bridge.py`` mirrors this 1:1.
    """
    alive: bool
    uptime_s: float
    hal_platform: Optional[str]
    reason: Optional[str]
    # Tick stats (raw + UI-friendly ms)
    tick_count: int
    last_tick_us: int
    mean_tick_us: int
    max_tick_us: int
    p50_tick_us: int
    p99_tick_us: int
    latency_p99_ms: float
    # Command / feedback counters
    cmds_received: int
    cmds_dropped: int
    fb_published: int
    # Watchdog
    watchdog_trips: int
    watchdog_tripped: bool
    # WS relay (None when relay not started)
    ws_relay_running: bool
    ws_bound_port: int
    ws_client_connected: bool
    ws_frames_in: int
    ws_frames_in_dropped: int
    ws_frames_out: int
    ws_decode_errors: int
    # Operator gate — HOST bench path only.  This deliberately does not
    # describe the selected flight radio (which has no runtime contract).
    host_ready: bool
    readiness_reason: str
    source_scope: str


def _host_readiness(
    *,
    alive: bool,
    relay_running: bool,
    client_connected: bool,
    watchdog_tripped: bool,
) -> tuple[bool, str]:
    """Return the backend-owned host-path verdict in priority order."""
    if not alive:
        return False, "bridge daemon is not running"
    if watchdog_tripped:
        return False, "bridge watchdog is tripped"
    if not relay_running:
        return False, "WebSocket relay is not running"
    if not client_connected:
        return False, "WebSocket relay has no connected client"
    return True, "host bench path ready"


# ---------------------------------------------------------------------------
# Public API.
# ---------------------------------------------------------------------------


def is_alive() -> bool:
    """True iff the daemon singleton is running."""
    with _LOCK:
        return _DAEMON is not None and _DAEMON.running()


def start_daemon(
    *,
    tick_period_us: int = 1000,
    watchdog_timeout_ms: int = 100,
) -> BridgeStartConfig:
    """Start the singleton daemon with a MockServoHal backend.

    Idempotent: a second call with identical config is a no-op and
    returns the captured config. A second call with **different**
    config raises ``RuntimeError`` — the operator must stop the daemon
    first (a live reconfigure would race the tick thread, which the
    C++ side intentionally does not support).

    @req SR-BRIDGE-STATUS-003 — start is idempotent under same config
    """
    global _DAEMON, _START_MONO_S, _CONFIG_SNAPSHOT

    if tick_period_us <= 0:
        raise ValueError("tick_period_us must be > 0")
    if watchdog_timeout_ms <= 0:
        raise ValueError("watchdog_timeout_ms must be > 0")

    cfg = BridgeStartConfig(
        tick_period_us=tick_period_us,
        watchdog_timeout_ms=watchdog_timeout_ms,
    )

    with _LOCK:
        if _DAEMON is not None and _DAEMON.running():
            if _CONFIG_SNAPSHOT == cfg:
                return _CONFIG_SNAPSHOT  # idempotent no-op
            raise RuntimeError(
                "BridgeDaemon already running with a different config; "
                "call stop_daemon() first. "
                f"current={_CONFIG_SNAPSHOT!r}, requested={cfg!r}"
            )

        # If a previous daemon was stopped but the handle still exists,
        # release it before allocating a new one.
        if _DAEMON is not None:
            _DAEMON = None

        daemon_cfg = m13_py.bridge.BridgeDaemonConfig()
        daemon_cfg.tick_period_us = tick_period_us
        daemon_cfg.watchdog.timeout_ms = watchdog_timeout_ms

        mock_cfg = m13_py.bridge.MockServoHalConfig()
        daemon = m13_py.bridge.make_daemon_with_mock_hal(daemon_cfg, mock_cfg)
        daemon.start()

        _DAEMON = daemon
        _START_MONO_S = time.monotonic()
        _CONFIG_SNAPSHOT = cfg
        return cfg


def stop_daemon() -> bool:
    """Stop the daemon (and any active relay). Idempotent.

    Returns True if a daemon was actually running before this call.

    @req SR-BRIDGE-STATUS-003 — stop is idempotent (no-op if not running)
    """
    global _DAEMON, _RELAY, _START_MONO_S, _CONFIG_SNAPSHOT

    with _LOCK:
        was_running = _DAEMON is not None and _DAEMON.running()

        # Stop the relay first — its threads consume daemon rings.
        if _RELAY is not None:
            try:
                _RELAY.request_stop()
                _RELAY.join()
            except Exception:  # allow-silent-except: best-effort daemon stop during shutdown (J-R7.7.0)
                # The relay is best-effort to drain; failure to join
                # should not block daemon teardown.
                pass
            _RELAY = None

        if _DAEMON is not None:
            try:
                _DAEMON.request_stop()
                _DAEMON.join()
            except Exception:  # allow-silent-except: best-effort daemon stop during shutdown (J-R7.7.0)
                pass
            _DAEMON = None

        _START_MONO_S = None
        _CONFIG_SNAPSHOT = None
        return was_running


def start_ws_relay(
    *,
    listen_address: str = "127.0.0.1",
    listen_port: int = 7400,
) -> int:
    """Start the WS relay bound to the running daemon.

    Returns the actually-bound port (relevant when ``listen_port=0``).

    Raises ``RuntimeError`` if the daemon is not running.
    """
    global _RELAY

    with _LOCK:
        if _DAEMON is None or not _DAEMON.running():
            raise RuntimeError(
                "WsRelay requires a running BridgeDaemon; "
                "call start_daemon() first."
            )

        if _RELAY is not None and _RELAY.running():
            return int(_RELAY.bound_port())

        cfg = m13_py.bridge.WsRelayConfig()
        cfg.listen_address = listen_address
        cfg.listen_port = listen_port
        relay = m13_py.bridge.WsRelay(cfg, _DAEMON)
        relay.start()
        _RELAY = relay
        return int(relay.bound_port())


def get_status() -> BridgeStatusSnapshot:
    """Lock-free stats snapshot for the GET /api/bridge/status route.

    Reads:
      * C++ daemon.stats() — atomic load of 11 counters + p50/p99 from
        the latency histogram.
      * Python-side monotonic clock for uptime.
      * Relay.stats() if a relay is bound.

    No allocations on the hot path beyond the snapshot dataclass.

    @req SR-BRIDGE-STATUS-002 — full stats schema
    """
    with _LOCK:
        if _DAEMON is None or not _DAEMON.running():
            return BridgeStatusSnapshot(
                alive=False,
                uptime_s=0.0,
                hal_platform=None,
                reason="daemon not started",
                tick_count=0,
                last_tick_us=0,
                mean_tick_us=0,
                max_tick_us=0,
                p50_tick_us=0,
                p99_tick_us=0,
                latency_p99_ms=0.0,
                cmds_received=0,
                cmds_dropped=0,
                fb_published=0,
                watchdog_trips=0,
                watchdog_tripped=False,
                ws_relay_running=False,
                ws_bound_port=0,
                ws_client_connected=False,
                ws_frames_in=0,
                ws_frames_in_dropped=0,
                ws_frames_out=0,
                ws_decode_errors=0,
                host_ready=False,
                readiness_reason="bridge daemon is not running",
                source_scope="host-process counters + mock HAL",
            )

        s = _DAEMON.stats()
        uptime_s = (
            time.monotonic() - _START_MONO_S
            if _START_MONO_S is not None
            else 0.0
        )

        relay_running = _RELAY is not None and _RELAY.running()
        if relay_running:
            rs = _RELAY.stats()
            ws_bound = int(_RELAY.bound_port())
            ws_client = bool(_RELAY.client_connected())
            ws_in = int(rs.frames_in)
            ws_in_drop = int(rs.frames_in_dropped)
            ws_out = int(rs.frames_out)
            ws_dec = int(rs.decode_errors)
        else:
            ws_bound = 0
            ws_client = False
            ws_in = 0
            ws_in_drop = 0
            ws_out = 0
            ws_dec = 0

        host_ready, readiness_reason = _host_readiness(
            alive=True,
            relay_running=relay_running,
            client_connected=ws_client,
            watchdog_tripped=bool(s.watchdog_tripped),
        )

        return BridgeStatusSnapshot(
            alive=True,
            uptime_s=uptime_s,
            hal_platform=_DAEMON.hal_platform(),
            reason=None,
            tick_count=int(s.tick_count),
            last_tick_us=int(s.last_tick_us),
            mean_tick_us=int(s.mean_tick_us),
            max_tick_us=int(s.max_tick_us),
            p50_tick_us=int(s.p50_tick_us),
            p99_tick_us=int(s.p99_tick_us),
            latency_p99_ms=float(s.p99_tick_us) / 1000.0,
            cmds_received=int(s.cmds_received),
            cmds_dropped=int(s.cmds_dropped),
            fb_published=int(s.fb_published),
            watchdog_trips=int(s.watchdog_trips),
            watchdog_tripped=bool(s.watchdog_tripped),
            ws_relay_running=relay_running,
            ws_bound_port=ws_bound,
            ws_client_connected=ws_client,
            ws_frames_in=ws_in,
            ws_frames_in_dropped=ws_in_drop,
            ws_frames_out=ws_out,
            ws_decode_errors=ws_dec,
            host_ready=host_ready,
            readiness_reason=readiness_reason,
            source_scope="host-process counters + mock HAL",
        )


def has_real_hal_evidence() -> bool:
    """Whether the live bridge body is backed by target-device HAL reads.

    This is deliberately stricter than :func:`is_alive`.  The host daemon is
    useful for transport diagnostics, but its mock HAL cannot mint physical
    readiness evidence (Rules #36/#95/#112).
    """
    snapshot = get_status()
    return snapshot.alive and snapshot.source_scope == REAL_HAL_SOURCE_SCOPE


def has_mpilot_preflight_swd() -> bool:
    """Whether the read-only mPilot SWD mailbox collector is installed.

    Tool availability is not a device/HIL claim. The capture itself proves
    target presence, UID, FLASH identity, and report integrity.
    """

    from . import mpilot_preflight_swd

    return mpilot_preflight_swd.collector_available()


def capture_real_hal_evidence(
    *,
    kind: str,
    configuration_id: str,
    configuration_version: int,
    configuration_hash: Optional[str] = None,
    catalog_snapshot_sha256: Optional[str] = None,
    topology_fingerprint: str,
    build_audit_id: Optional[str] = None,
    artifact_sha256: Optional[str] = None,
    elf_sha256: Optional[str] = None,
    materialization_hash: Optional[str] = None,
    hardware_config_source_sha256: Optional[str] = None,
    artifact_path: Optional[Path] = None,
    channel_ids: Sequence[str],
) -> Optional[Mapping[str, Any]]:
    """Pull one evidence body from the trusted in-process device HAL.

    The current bridge daemon is mock-backed and intentionally implements no
    capture method, so this returns ``None`` on host/SIL.  A future physical
    bridge must both report :data:`REAL_HAL_SOURCE_SCOPE` and implement
    ``capture_hardware_evidence``.  HardwareConfiguration never accepts a
    caller-supplied measurement body as authority.
    """

    if kind == "hardware_preflight":
        from . import mpilot_preflight_swd

        if not has_mpilot_preflight_swd():
            raise mpilot_preflight_swd.MpilotPreflightSwdUnavailable(
                "mPilot hardware_preflight requires the physical SWD mailbox "
                "collector; a generic bridge HAL cannot substitute for it"
            )
        required = {
            "configuration_hash": configuration_hash,
            "catalog_snapshot_sha256": catalog_snapshot_sha256,
            "build_audit_id": build_audit_id,
            "artifact_sha256": artifact_sha256,
            "elf_sha256": elf_sha256,
            "materialization_hash": materialization_hash,
            "hardware_config_source_sha256": hardware_config_source_sha256,
            "artifact_path": artifact_path,
        }
        missing = sorted(key for key, value in required.items() if value is None)
        if missing:
            raise RuntimeError(
                "hardware_preflight SWD capture is missing current build "
                f"identity fields: {missing}"
            )
        return mpilot_preflight_swd.capture_physical_preflight(
            configuration_id=configuration_id,
            configuration_version=configuration_version,
            configuration_hash=str(configuration_hash),
            catalog_snapshot_sha256=str(catalog_snapshot_sha256),
            topology_fingerprint=topology_fingerprint,
            build_audit_id=str(build_audit_id),
            artifact_sha256=str(artifact_sha256),
            elf_sha256=str(elf_sha256),
            materialization_hash=str(materialization_hash),
            hardware_config_source_sha256=str(
                hardware_config_source_sha256
            ),
            artifact_path=Path(artifact_path),
            channel_ids=channel_ids,
        )

    with _LOCK:
        if _DAEMON is None or not _DAEMON.running():
            return None
        snapshot = get_status()
        if snapshot.source_scope != REAL_HAL_SOURCE_SCOPE:
            return None
        capture = getattr(_DAEMON, "capture_hardware_evidence", None)
        if not callable(capture):
            return None
        result = capture(
            kind,
            configuration_id,
            configuration_version,
            topology_fingerprint,
            tuple(channel_ids),
        )
        if not isinstance(result, Mapping):
            raise RuntimeError(
                "device HAL capture_hardware_evidence returned a non-mapping body"
            )
        return dict(result)


# ---------------------------------------------------------------------------
# Test hook.
# ---------------------------------------------------------------------------


def _reset_for_tests() -> None:
    """Stop daemon + relay and clear singletons. pytest fixtures only."""
    stop_daemon()
