"""In-memory flight registry + black-box writer (DESIGN_VISION §10.1.6).

A `Flight` is the single source of truth for one mission's lifecycle. It
holds the state machine, the connected WebSocket clients, and the on-disk
black-box artefacts under ``~/.jihad/flights/{flightId}/``.

This module is intentionally framework-agnostic: the FastAPI router in
`gcs.py` is the only place that talks HTTP/WS.
"""
from __future__ import annotations

import asyncio
import csv
import json
import math
import os
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Set

from m13_py.csv_table import read_csv_path

from . import preflight_checklist


FlightStatus = Literal[
    "created",
    "ready",
    "armed",
    "flying",
    "recovering",
    "recovered",
    "archived",
]


# Allowed transitions — anything not listed throws a 409 in the route.
TRANSITIONS: Dict[FlightStatus, Set[FlightStatus]] = {
    "created": {"ready", "archived"},
    "ready": {"armed", "created", "archived"},
    "armed": {"flying", "ready", "archived"},
    "flying": {"recovering"},
    "recovering": {"recovered"},
    "recovered": {"archived"},
    "archived": set(),
}


@dataclass
class ChecklistItem:
    item: str
    status: Literal["green", "yellow", "red", "pending"] = "pending"
    notes: str = ""
    updated_at: Optional[str] = None


# ---------------------------------------------------------------------------
# Flight entity
# ---------------------------------------------------------------------------
# Default range head if a flight is created without an explicit launch
# site. Riyadh test-range coordinates so the live map opens over land.
DEFAULT_LAUNCH_LAT = 24.7136
DEFAULT_LAUNCH_LON = 46.6753
DEFAULT_GEOFENCE_RADIUS_M = 5_000.0


@dataclass
class Flight:
    flight_id: str
    rocket_id: str
    mission_name: str
    signed_cert_hash: Optional[str]
    operational_mission_id: Optional[str] = None
    flight_release_id: Optional[str] = None
    board_uid: Optional[str] = None
    operational_mission_hash: Optional[str] = None
    status: FlightStatus = "created"
    created_at: str = field(default_factory=lambda: _utcnow())
    armed_at: Optional[str] = None
    launched_at: Optional[str] = None
    recovered_at: Optional[str] = None
    last_known_position: Optional[Dict[str, float]] = None
    checklist: Dict[str, ChecklistItem] = field(default_factory=dict)
    # Range setup -----------------------------------------------------------
    launch_lat: float = DEFAULT_LAUNCH_LAT
    launch_lon: float = DEFAULT_LAUNCH_LON
    launch_alt: float = 0.0
    geofence_radius_m: float = DEFAULT_GEOFENCE_RADIUS_M
    # Live state ------------------------------------------------------------
    last_telemetry: Optional[Dict[str, Any]] = None
    phase: str = "pre_launch"
    sample_count: int = 0
    # Last accepted board NavState acquisition timestamp. This identity is
    # independent of REST receipt time and prevents a repeated radio frame
    # from being archived/broadcast as a fresh physical measurement.
    last_board_nav_sample_time_us: Optional[int] = None
    # An estimator failure/reset/phase edge may legitimately retain the
    # acquisition timestamp of the sample that caused it.  Keep the wire
    # diagnostic identity separately so that exact retransmissions are still
    # rejected while the equal-time safety edge reaches the operator once.
    last_board_nav_diagnostic_identity: Optional[
        tuple[str, bool, int, int, str, int, float, int, int]
    ] = None
    # J-RAG-PHASE5-POSTFLIGHT — risk assessment + acknowledgement
    # surfaced in to_detail() so the post-flight view can correlate
    # the pre-flight risk prediction with the actual flight outcome.
    risk_assessment: Optional[Dict[str, Any]] = None
    risk_acknowledgement: Optional[Dict[str, Any]] = None
    # Vehicle-emitted receipt proving which CAL record was accepted at boot.
    # This must be part of the declared flight snapshot (rather than a dynamic
    # attribute) so REST reloads and WebSocket joins replay the same truth.
    cal_load_result: Optional[Dict[str, Any]] = None

    def to_summary(self) -> Dict[str, Any]:
        return {
            "flightId": self.flight_id,
            "rocketId": self.rocket_id,
            "missionName": self.mission_name,
            "operationalMissionId": self.operational_mission_id,
            "flightReleaseId": self.flight_release_id,
            "boardUid": self.board_uid,
            "operationalMissionHash": self.operational_mission_hash,
            "status": self.status,
            "phase": self.phase,
            "createdAt": self.created_at,
            "armedAt": self.armed_at,
            "launchedAt": self.launched_at,
            "recoveredAt": self.recovered_at,
            "sampleCount": self.sample_count,
            "launchSite": {
                "lat": self.launch_lat,
                "lon": self.launch_lon,
                "alt": self.launch_alt,
            },
            "geofenceRadiusM": self.geofence_radius_m,
        }

    def to_detail(self) -> Dict[str, Any]:
        out = self.to_summary()
        out.update({
            "signedCertHash": self.signed_cert_hash,
            "lastKnownPosition": self.last_known_position,
            "checklist": [
                {"item": k, **vars(v)} for k, v in self.checklist.items()
            ],
            "lastTelemetry": self.last_telemetry,
            # J-RAG-PHASE5-POSTFLIGHT — risk assessment + acknowledgement
            # so the post-flight view can show the pre-flight prediction
            # alongside the actual outcome (Rule #36 provenance).
            "riskAssessment": self.risk_assessment,
            "riskAcknowledgement": self.risk_acknowledgement,
            "calLoadResult": self.cal_load_result,
        })
        return out


# ---------------------------------------------------------------------------
# Black-box writer
# ---------------------------------------------------------------------------
def _flights_root() -> Path:
    root = Path(os.environ.get("JIHAD_FLIGHTS_DIR", str(Path.home() / ".jihad" / "flights")))
    root.mkdir(parents=True, exist_ok=True)
    return root


class BlackBoxWriter:
    """Append-only CSV (50 Hz telemetry) + JSONL events log per flight."""

    VECTOR_HEADERS = frozenset({"omega_body", "fin_deflections"})

    HEADERS = [
        "t", "alt", "speed", "vz", "g", "q", "thrust",
        "pitch", "roll", "yaw", "lat", "lon", "phase",
        # Plant-computed atmosphere truth (from the sim's AtmosphereModel),
        # persisted so event extraction reads the real Mach (Rule #108)
        # instead of re-deriving it from a fixed speed-of-sound constant.
        "mach", "speed_of_sound",
        # Body rates and actual post-actuator fin positions remain vectors.
        # Compact JSON makes each CSV cell deterministic and lossless.
        "omega_body", "fin_deflections",
        "vel_n", "vel_e", "vel_d",
        # Telemetry provenance is part of the durable evidence.  Keeping it
        # only on the in-memory frame made archived demo runs indistinguish-
        # able from hardware after a process restart (Rule #36).
        "mock", "source",
        "nav_health", "nav_state_valid", "nav_failure_reason",
        "nav_failure_reason_code", "nav_reset_count", "nav_failed_ticks",
        "bridge_schema_version", "board_sample_time_us",
        "phase_start_time_s", "phase_epoch", "phase_transition_reason",
        "phase_transition_reason_code", "burnout_evidence",
        "burnout_evidence_code", "burnout_accel_body_x_m_s2",
        "burnout_threshold_m_s2",
    ]

    def __init__(self, flight_id: str):
        self.dir = _flights_root() / flight_id
        self.dir.mkdir(parents=True, exist_ok=True)
        self.csv_path = self.dir / "black_box.csv"
        self.events_path = self.dir / "events.jsonl"
        self.manifest_path = self.dir / "manifest.yaml"
        self._lock = threading.Lock()
        # Initialise CSV with header on first write.
        if not self.csv_path.exists():
            with self.csv_path.open("w", newline="") as f:
                csv.writer(f).writerow(self.HEADERS)
        else:
            self._upgrade_csv_schema()

    def _upgrade_csv_schema(self) -> None:
        """Add newly introduced columns to legacy black boxes atomically.

        Existing rows receive an empty value rather than a lying default;
        consumers must therefore disclose unknown provenance explicitly.
        """
        table = read_csv_path(self.csv_path)
        rows = [list(table.header.cells), *[list(row.cells) for row in table.rows]]
        if rows[0] == self.HEADERS:
            return
        existing_headers = rows[0]
        if not set(existing_headers).issubset(set(self.HEADERS)):
            raise ValueError(
                f"black-box schema contains unknown columns: "
                f"{sorted(set(existing_headers) - set(self.HEADERS))}"
            )
        header_index = {name: index for index, name in enumerate(existing_headers)}
        upgraded_rows = [self.HEADERS]
        for row in rows[1:]:
            upgraded_rows.append([
                row[header_index[name]]
                if name in header_index and header_index[name] < len(row)
                else ""
                for name in self.HEADERS
            ])
        temporary_path = self.csv_path.with_suffix(".csv.upgrade")
        with temporary_path.open("w", newline="") as destination:
            csv.writer(destination).writerows(upgraded_rows)
        os.replace(temporary_path, self.csv_path)

    def append_telemetry(self, sample: Dict[str, Any]) -> None:
        with self._lock, self.csv_path.open("a", newline="") as f:
            csv.writer(f).writerow([
                self._csv_cell(key, sample.get(key, ""))
                for key in self.HEADERS
            ])

    @classmethod
    def _csv_cell(cls, key: str, value: Any) -> Any:
        if key not in cls.VECTOR_HEADERS or value in ("", None):
            return value
        if not isinstance(value, (list, tuple)):
            raise ValueError(f"{key} must be a telemetry vector")
        if any(
            isinstance(component, bool)
            or not isinstance(component, (int, float))
            or not math.isfinite(float(component))
            for component in value
        ):
            raise ValueError(f"{key} must contain only finite numeric values")
        return json.dumps(list(value), separators=(",", ":"), allow_nan=False)

    def append_event(self, kind: str, payload: Dict[str, Any]) -> None:
        # Field name `type` mirrors the WS message schema so the frontend
        # can handle a single shape across live + replay.
        line = json.dumps({
            "ts": _utcnow(),
            "type": kind,
            **payload,
        }, separators=(",", ":"))
        with self._lock, self.events_path.open("a") as f:
            f.write(line + "\n")

    def write_manifest(self, manifest: Dict[str, Any]) -> None:
        with self._lock, self.manifest_path.open("w") as f:
            # Hand-rolled trivial YAML — we only emit flat key/value pairs.
            for k, v in manifest.items():
                f.write(f"{k}: {json.dumps(v)}\n")


# ---------------------------------------------------------------------------
# Registry — one process-wide Flight registry + WS broadcaster
# ---------------------------------------------------------------------------
class FlightRegistry:
    """In-memory registry of flights + their WS subscribers.

    Thread-safe for concurrent writes from REST handlers and WS frames.
    Replaced by SQLite + Redis pub/sub in Phase 5h, but this is sufficient
    for single-process dev + integration tests.
    """

    def __init__(self) -> None:
        self._flights: Dict[str, Flight] = {}
        self._writers: Dict[str, BlackBoxWriter] = {}
        self._subscribers: Dict[str, Set[asyncio.Queue]] = {}
        self._lock = threading.Lock()
        self._event_loop: Optional[asyncio.AbstractEventLoop] = None

    # -- CRUD ---------------------------------------------------------------
    def create(
        self,
        *,
        rocket_id: str,
        mission_name: str,
        signed_cert_hash: Optional[str],
        operational_mission_id: Optional[str] = None,
        flight_release_id: Optional[str] = None,
        board_uid: Optional[str] = None,
        operational_mission_hash: Optional[str] = None,
        launch_lat: Optional[float] = None,
        launch_lon: Optional[float] = None,
        launch_alt: Optional[float] = None,
        geofence_radius_m: Optional[float] = None,
    ) -> Flight:
        flight = Flight(
            flight_id=str(uuid.uuid4()),
            rocket_id=rocket_id,
            mission_name=mission_name,
            signed_cert_hash=signed_cert_hash,
            operational_mission_id=operational_mission_id,
            flight_release_id=flight_release_id,
            board_uid=board_uid,
            operational_mission_hash=operational_mission_hash,
            launch_lat=launch_lat if launch_lat is not None else DEFAULT_LAUNCH_LAT,
            launch_lon=launch_lon if launch_lon is not None else DEFAULT_LAUNCH_LON,
            launch_alt=launch_alt if launch_alt is not None else 0.0,
            geofence_radius_m=(
                geofence_radius_m if geofence_radius_m is not None else DEFAULT_GEOFENCE_RADIUS_M
            ),
        )
        with self._lock:
            self._flights[flight.flight_id] = flight
            self._writers[flight.flight_id] = BlackBoxWriter(flight.flight_id)
            self._writers[flight.flight_id].append_event("created", flight.to_summary())
        return flight

    def get(self, flight_id: str) -> Flight:
        flight = self._flights.get(flight_id)
        if not flight:
            raise KeyError(flight_id)
        return flight

    def invalidate_cal_load_result(self, flight_id: str, *, reason: str) -> Flight:
        """Invalidate the prior boot receipt after a successful CAL write.

        The receipt proves the calibration used by the *previous* boot. Once
        a new record is written it must not remain replayable through REST or
        a WebSocket ``joined`` snapshot, even when the coefficients happen to
        be identical. Keep the invalidation and A03 rollback under the same
        registry lock and leave a durable black-box event for provenance.
        """
        with self._lock:
            flight = self._flights[flight_id]
            prior = flight.cal_load_result
            flight.cal_load_result = None

            checklist_entry = flight.checklist.get("A03")
            if checklist_entry is not None and checklist_entry.status == "green":
                checklist_entry.status = "pending"
                checklist_entry.notes = "Awaiting boot receipt after new CAL write"
                checklist_entry.updated_at = _utcnow()

            self._writers[flight_id].append_event(
                "cal_load_result_invalidated",
                {
                    "reason": reason,
                    "prior_fingerprint": (
                        prior.get("cal_key_fingerprint", "")
                        if isinstance(prior, dict)
                        else ""
                    ),
                },
            )
        return flight

    def list(self, status: Optional[FlightStatus] = None, limit: int = 100) -> List[Flight]:
        with self._lock:
            out = list(self._flights.values())
        out.sort(key=lambda f: f.created_at, reverse=True)
        if status:
            out = [f for f in out if f.status == status]
        return out[:limit]

    def delete(self, flight_id: str) -> None:
        with self._lock:
            f = self._flights.get(flight_id)
            if not f:
                raise KeyError(flight_id)
            if f.status not in ("archived", "recovered", "created"):
                raise ValueError(f"cannot delete flight in status={f.status}")
            self._flights.pop(flight_id, None)
            self._writers.pop(flight_id, None)
            self._subscribers.pop(flight_id, None)

    # -- State transitions --------------------------------------------------
    def transition(self, flight_id: str, new_status: FlightStatus, **extra: Any) -> Flight:
        with self._lock:
            flight = self._flights[flight_id]
            if new_status not in TRANSITIONS.get(flight.status, set()):
                raise ValueError(f"transition {flight.status} → {new_status} not allowed")
            flight.status = new_status
            now = _utcnow()
            if new_status == "armed":
                flight.armed_at = now
            elif new_status == "flying":
                flight.launched_at = now
            elif new_status == "recovered":
                flight.recovered_at = now
            self._writers[flight_id].append_event(
                f"transition_to_{new_status}",
                {"by": extra.get("by"), "reason": extra.get("reason")},
            )
        # Broadcast to WS subscribers (outside the lock).
        asyncio.get_event_loop().call_soon_threadsafe(
            lambda: self.broadcast_sync(flight_id, {"type": "status", "status": new_status, "ts": _utcnow()})
        ) if asyncio_loop_is_running() else None
        return flight

    def update_checklist(self, flight_id: str, item: str, status: str, notes: str = "") -> Flight:
        return self._update_checklist(flight_id, item, status, notes, enforce_auto_promote=True)

    def _auto_promote_checklist(
        self, flight_id: str, item: str, status: str, notes: str = ""
    ) -> Flight:
        """Internal path that BYPASSES the auto-promote enforcement.

        Used by the cal_load_result endpoint when a verified receipt
        arrives — the server is the authority for auto-promote items,
        not the operator.
        """
        return self._update_checklist(flight_id, item, status, notes, enforce_auto_promote=False)

    def _update_checklist(
        self,
        flight_id: str,
        item: str,
        status: str,
        notes: str = "",
        enforce_auto_promote: bool = True,
    ) -> Flight:
        # J-17.1: reject items not in the canonical schema. The router
        # turns ``ValueError`` into HTTP 422 so misconfigured UIs (or
        # adversarial clients) can't silently inject ad-hoc check ids
        # that bypass the auto-promote gate below.
        if not preflight_checklist.is_canonical_item(item):
            raise ValueError(
                f"unknown checklist item {item!r}; must be one of "
                f"{sorted(preflight_checklist.CHECKLIST_IDS)}"
            )
        with self._lock:
            flight = self._flights[flight_id]
            # J-CAR Phase 4 (2026-06-27) — refuse manual "green" for
            # items with auto_promote set. Only the server-side
            # auto-promotion path (triggered by a verified receipt
            # frame like cal_load_result) can flip these to green.
            # The operator CAN still override to red/yellow (worse
            # state is always allowed).
            if enforce_auto_promote:
                spec = preflight_checklist.get_spec(item)
                if (
                    spec is not None
                    and spec.auto_promote is not None
                    and status == "green"
                ):
                    raise ValueError(
                        f"checklist item {item!r} is auto-promote only "
                        f"(receipt: {spec.auto_promote}). The operator "
                        "cannot manually flip it to green — flash a "
                        "matching CAL record and boot to promote."
                    )
            entry = flight.checklist.setdefault(item, ChecklistItem(item=item))
            entry.status = status  # type: ignore[assignment]
            entry.notes = notes
            entry.updated_at = _utcnow()
            self._writers[flight_id].append_event(
                "checklist_update",
                {
                    "item": item,
                    "status": status,
                    "notes": notes,
                    "schema_version": preflight_checklist.CHECKLIST_VERSION,
                },
            )
            # Auto-promote created → ready *only* when every required
            # canonical item is green. Older versions accepted any-
            # subset-all-green which let an operator promote a flight
            # by checking off a single item — a real safety hole.
            required = preflight_checklist.required_for_arm()
            all_required_green = all(
                flight.checklist.get(req_id) is not None
                and flight.checklist[req_id].status == "green"
                for req_id in required
            )
            if flight.status == "created" and all_required_green:
                flight.status = "ready"
        return flight

    def record_telemetry(self, flight_id: str, sample: Dict[str, Any]) -> None:
        with self._lock:
            self._record_telemetry_locked(flight_id, sample)

    def record_board_telemetry(
        self,
        flight_id: str,
        sample_time_us: int,
        sample: Dict[str, Any],
    ) -> None:
        """Atomically enforce physical sample identity, then persist it."""
        self.record_board_telemetry_batch(
            flight_id, [(sample_time_us, sample)]
        )

    def record_board_telemetry_batch(
        self,
        flight_id: str,
        samples: List[tuple[int, Dict[str, Any]]],
    ) -> None:
        """Validate a bounded ordered radio batch before committing any row."""
        if not samples:
            raise ValueError("board telemetry batch must not be empty")
        with self._lock:
            flight = self._flights[flight_id]
            prior = flight.last_board_nav_sample_time_us
            prior_diagnostic = flight.last_board_nav_diagnostic_identity
            candidates: List[
                tuple[int, tuple[str, bool, int, int, str, int, float, int, int]]
            ] = []
            for sample_time_us, sample in samples:
                diagnostic = (
                    str(sample.get("nav_health")),
                    bool(sample.get("nav_state_valid")),
                    int(sample.get("nav_failure_reason_code", -1)),
                    int(sample.get("nav_reset_count", -1)),
                    str(sample.get("phase")),
                    int(sample.get("phase_epoch", -1)),
                    float(sample.get("phase_start_time_s", -1.0)),
                    int(sample.get("phase_transition_reason_code", -1)),
                    int(sample.get("burnout_evidence_code", -1)),
                )
                if prior_diagnostic is not None:
                    prior_epoch = prior_diagnostic[5]
                    current_epoch = diagnostic[5]
                    if current_epoch < prior_epoch:
                        raise ValueError(
                            "board NavState phase_epoch must not regress "
                            f"(received={current_epoch}, prior={prior_epoch})"
                        )
                    if (
                        current_epoch == prior_epoch
                        and diagnostic[4:] != prior_diagnostic[4:]
                    ):
                        raise ValueError(
                            "board NavState phase identity changed without a new "
                            f"phase_epoch (phase_epoch={current_epoch})"
                        )
                    if (
                        current_epoch > prior_epoch
                        and diagnostic[6] < prior_diagnostic[6]
                    ):
                        raise ValueError(
                            "board NavState phase_start_time_s must not regress "
                            "across phase epochs"
                        )
                if prior is not None and sample_time_us < prior:
                    raise ValueError(
                        "board NavState sample_time_us must not regress "
                        f"(received={sample_time_us}, prior={prior})"
                    )
                if (
                    prior is not None
                    and sample_time_us == prior
                    and diagnostic == prior_diagnostic
                ):
                    raise ValueError(
                        "board NavState equal-time diagnostic identity must change "
                        f"(sample_time_us={sample_time_us})"
                    )
                prior = sample_time_us
                prior_diagnostic = diagnostic
                candidates.append((sample_time_us, diagnostic))
            for (sample_time_us, sample), (_, diagnostic) in zip(
                samples, candidates
            ):
                self._record_telemetry_locked(flight_id, sample)
                flight.last_board_nav_sample_time_us = sample_time_us
                flight.last_board_nav_diagnostic_identity = diagnostic

    def _record_telemetry_locked(
        self, flight_id: str, sample: Dict[str, Any]
    ) -> None:
        flight = self._flights[flight_id]
        flight.last_telemetry = sample
        flight.sample_count += 1
        phase = sample.get("phase")
        if isinstance(phase, str) and phase != flight.phase:
            flight.phase = phase
            self._writers[flight_id].append_event(
                "phase", {"phase": phase, "t": sample.get("t")}
            )
        self._writers[flight_id].append_telemetry(sample)

    def set_last_known_position(self, flight_id: str, lat: float, lon: float, alt: float, source: str) -> Flight:
        with self._lock:
            flight = self._flights[flight_id]
            flight.last_known_position = {"lat": lat, "lon": lon, "alt": alt, "source": source}
            self._writers[flight_id].append_event("last_known", flight.last_known_position)
        return flight

    # -- WebSocket broadcast ------------------------------------------------
    def subscribe(self, flight_id: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=512)
        try:
            self._event_loop = asyncio.get_running_loop()
        except RuntimeError:
            # Unit-level registry consumers may subscribe without an active
            # ASGI loop. Live WebSocket subscriptions always capture one.
            self._event_loop = None
        with self._lock:
            self._subscribers.setdefault(flight_id, set()).add(q)
        return q

    def unsubscribe(self, flight_id: str, queue: asyncio.Queue) -> None:
        with self._lock:
            subs = self._subscribers.get(flight_id)
            if subs and queue in subs:
                subs.discard(queue)

    async def broadcast(self, flight_id: str, message: Dict[str, Any]) -> None:
        with self._lock:
            subs = list(self._subscribers.get(flight_id, set()))
        for q in subs:
            try:
                q.put_nowait(message)
            except asyncio.QueueFull:
                pass  # drop on slow consumer

    def broadcast_sync(self, flight_id: str, message: Dict[str, Any]) -> None:
        """Sync wrapper for broadcast() — schedule from threads."""
        loop = self._event_loop
        if loop is not None and loop.is_running():
            asyncio.run_coroutine_threadsafe(self.broadcast(flight_id, message), loop)


def asyncio_loop_is_running() -> bool:
    try:
        loop = asyncio.get_event_loop()
        return loop.is_running()
    except RuntimeError:
        return False


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# Process-singleton — every router uses the same registry.
REGISTRY = FlightRegistry()
