"""Phase 14 J-14.1 — Validate Backend orchestrator.

Stage 7 of the wizard runs the *hardware-in-the-loop* gate: every probe
that reaches out to a physical sensor/actuator/link reports its
calibration + latency + power + RF budget against the design.

This module is the pluggable orchestrator. It mirrors :mod:`verify`
exactly — same job registry, same WebSocket replay, same audit chain
contract — but the units of work are **HW probes** instead of software
suites. The probes themselves are mocked here (J-14.1): they derive
synthetic measurements from the *signed* vehicle + mission records so
the wizard can demonstrate the full UI flow without a bench. The real
HW Bridge daemon (J-14.5) will replace each mock probe with a thin
wrapper around an external command + a uORB / MAVLink reader.

Probes
------

  * ``sensor_calibration``  — IMU bias + noise floor, barometer +
                              GNSS sanity. Reads ``vehicle.components``;
                              FAIL if no IMU declared, SKIP if components
                              not yet authored.
  * ``actuator_latency``    — Round-trip command→encoder time per fin.
                              Driven by ``vehicle.stages[*].finCount``;
                              measures synthetic latencies between 4-12
                              ms and FAILs anything over 15 ms.
  * ``power_budget``        — Mission-time current draw vs battery
                              capacity. Computed from
                              ``vehicle.massProperties.massPropellantKg``
                              + a stub motor curve.
  * ``telemetry_link``      — RF link budget between launch site and
                              target. FAIL if range > 50 km (stub
                              radio horizon).

Endpoints
---------

  * ``POST /api/validate/run``                      — enqueue
  * ``GET  /api/validate/jobs``                     — list
  * ``GET  /api/validate/jobs/{job_id}``            — poll
  * ``GET  /api/validate/jobs/{job_id}/report``     — final report
  * ``WS   /api/validate/jobs/{job_id}/stream``     — live events

Lifecycle
---------

``queued`` → ``running`` → (``done`` | ``failed``)

Each finished job (PASS or FAIL) writes one row to the audit chain so
the artefact can be tied back to the operator + the timestamp.

@req SR-VAL-001  Validate Pipeline Orchestrator
@req SR-VAL-002  HW probes derived from signed vehicle/mission records
"""
from __future__ import annotations

import asyncio
import math
import time
import uuid
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

from fastapi import (
    APIRouter,
    HTTPException,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import audit, missions, vehicles


router = APIRouter(prefix="/api/validate", tags=["validate"])


# ---------------------------------------------------------------------------
# Public enums + report shapes
# ---------------------------------------------------------------------------


class ProbeId(str, Enum):
    SENSOR_CALIBRATION = "sensor_calibration"
    ACTUATOR_LATENCY = "actuator_latency"
    POWER_BUDGET = "power_budget"
    TELEMETRY_LINK = "telemetry_link"


class ProbeStatus(str, Enum):
    """Per-probe outcome.

    Same semantics as :class:`verify.SuiteStatus` so Stage 7's UI can
    re-use the same status badge / aggregator components.

      * ``pass``  — every measurement within tolerance
      * ``fail``  — at least one error-severity issue
      * ``skip``  — input data missing (e.g. components not authored)
      * ``error`` — the probe runner itself crashed
    """

    PASS = "pass"
    FAIL = "fail"
    SKIP = "skip"
    ERROR = "error"


class MeasurementComparator(str, Enum):
    """Closed acceptance direction carried beside every measurement.

    ``none`` is intentional: informational readings and legacy external
    probe plug-ins may not have an acceptance boundary.  Consumers must not
    infer a direction from the measurement name or from ``passed``.
    """

    LT = "lt"
    GT = "gt"
    NONE = "none"


class ProbeMeasurement(BaseModel):
    """One reading produced by a probe.

    Free-form ``unit`` so each probe documents its own SI; ``threshold``
    is optional because some readings (e.g. ``imu_temp_c``) are
    informational only.
    """

    name: str = Field(..., json_schema_extra={"audience": "operator"})
    value: float = Field(..., json_schema_extra={"audience": "operator"})
    unit: str = Field(..., json_schema_extra={"audience": "operator"})
    threshold: Optional[float] = Field(None, json_schema_extra={"audience": "operator"})
    comparator: MeasurementComparator = Field(
        MeasurementComparator.NONE,
        json_schema_extra={"audience": "operator"},
    )
    passed: bool = Field(True, json_schema_extra={"audience": "operator"})

    model_config = ConfigDict(use_enum_values=True)

    @model_validator(mode="after")
    def _validate_acceptance_contract(self) -> "ProbeMeasurement":
        """Reject contradictory pass flags at the producer boundary.

        This keeps plug-in probes from emitting a green reading whose strict
        comparison actually fails.  Informational/legacy readings remain
        neutral because ``none`` deliberately has no acceptance semantics.
        """
        if not math.isfinite(self.value):
            raise ValueError("measurement value must be finite")
        if self.threshold is not None and not math.isfinite(self.threshold):
            raise ValueError("measurement threshold must be finite or null")
        if self.comparator == MeasurementComparator.NONE:
            return self
        if self.threshold is None:
            raise ValueError("measurement comparator requires a threshold")
        expected = (
            self.value < self.threshold
            if self.comparator == MeasurementComparator.LT
            else self.value > self.threshold
        )
        if self.passed is not expected:
            raise ValueError(
                "measurement passed flag contradicts strict comparator"
            )
        return self


class ProbeIssue(BaseModel):
    """An out-of-tolerance finding."""

    severity: str = Field(..., pattern="^(error|warning|info)$", json_schema_extra={"audience": "operator"})
    code: str = Field(..., json_schema_extra={"audience": "operator"})
    message: str = Field(..., json_schema_extra={"audience": "operator"})
    artifact: Optional[str] = Field(None, json_schema_extra={"audience": "operator"})


class ProbeReport(BaseModel):
    probe: ProbeId = Field(..., json_schema_extra={"audience": "operator"})
    status: ProbeStatus = Field(..., json_schema_extra={"audience": "operator"})
    duration_s: float = Field(..., json_schema_extra={"audience": "operator"})
    measurements: List[ProbeMeasurement] = Field(default_factory=list, json_schema_extra={"audience": "operator"})
    issues: List[ProbeIssue] = Field(default_factory=list, json_schema_extra={"audience": "operator"})
    metrics: Dict[str, Any] = Field(default_factory=dict, json_schema_extra={"audience": "operator"})
    summary: str = Field("", json_schema_extra={"audience": "operator"})

    model_config = ConfigDict(use_enum_values=True)


# ---------------------------------------------------------------------------
# Wire types — request + response
# ---------------------------------------------------------------------------


class ValidateRunRequest(BaseModel):
    """Body for ``POST /api/validate/run``."""

    vehicle_id: Optional[str] = Field(None, description="Signed vehicle record id", json_schema_extra={"audience": "operator"})
    simulation_scenario_id: Optional[str] = Field(
        None,
        description="Signed simulation-scenario record id",
        json_schema_extra={"audience": "operator"},
    )
    probes: List[ProbeId] = Field(
        default_factory=lambda: list(ProbeId),
        min_length=1,
        max_length=8,
    json_schema_extra={"audience": "operator"},
    )

    model_config = ConfigDict(use_enum_values=True)


class ValidateJobStatus(BaseModel):
    job_id: str = Field(..., json_schema_extra={"audience": "operator"})
    status: str = Field(..., json_schema_extra={"audience": "operator"})
    probes_total: int = Field(..., json_schema_extra={"audience": "operator"})
    probes_done: int = Field(..., json_schema_extra={"audience": "operator"})
    started_at: Optional[float] = Field(None, json_schema_extra={"audience": "operator"})
    finished_at: Optional[float] = Field(None, json_schema_extra={"audience": "operator"})
    error: Optional[str] = Field(None, json_schema_extra={"audience": "operator"})


class ValidateJobReport(BaseModel):
    job_id: str = Field(..., json_schema_extra={"audience": "operator"})
    overall_status: ProbeStatus = Field(..., json_schema_extra={"audience": "operator"})
    started_at: float = Field(..., json_schema_extra={"audience": "operator"})
    finished_at: float = Field(..., json_schema_extra={"audience": "operator"})
    duration_s: float = Field(..., json_schema_extra={"audience": "operator"})
    vehicle_id: Optional[str] = Field(None, json_schema_extra={"audience": "operator"})
    simulation_scenario_id: Optional[str] = Field(None, json_schema_extra={"audience": "operator"})
    probes: List[ProbeReport] = Field(..., json_schema_extra={"audience": "operator"})
    audit_id: Optional[str] = Field(None, json_schema_extra={"audience": "operator"})

    model_config = ConfigDict(use_enum_values=True)


class ValidateJobsListOut(BaseModel):
    jobs: List[ValidateJobStatus] = Field(..., json_schema_extra={"audience": "operator"})


class ValidateJobCreatedOut(BaseModel):
    job_id: str = Field(..., json_schema_extra={"audience": "operator"})
    status: str = Field(..., json_schema_extra={"audience": "operator"})
    probes_total: int = Field(..., json_schema_extra={"audience": "operator"})


# ---------------------------------------------------------------------------
# Probe context + plug-in protocol
# ---------------------------------------------------------------------------


class ValidateContext:
    """Read-only snapshot passed to each probe.

    Probes pull what they need (vehicle/simulation-scenario records) and return a
    :class:`ProbeReport`. They MUST be pure with respect to ``ctx`` —
    mutating shared state would break replay and the audit chain.
    """

    __slots__ = (
        "vehicle_id", "simulation_scenario_id", "vehicle_record", "simulation_scenario_record",
    )

    def __init__(
        self,
        vehicle_id: Optional[str],
        simulation_scenario_id: Optional[str],
        vehicle_record: Optional[vehicles.VehicleRecord],
        simulation_scenario_record: Optional[missions.SimulationScenarioRecord],
    ) -> None:
        self.vehicle_id = vehicle_id
        self.simulation_scenario_id = simulation_scenario_id
        self.vehicle_record = vehicle_record
        self.simulation_scenario_record = simulation_scenario_record


ProbeRunner = Callable[[ValidateContext], ProbeReport]
"""Any callable that takes a :class:`ValidateContext` and returns a
:class:`ProbeReport`. Tests swap the production runners for stubs via
:func:`set_probe_runner`."""


# ---------------------------------------------------------------------------
# Probe runners (mock — derived from signed records)
# ---------------------------------------------------------------------------
#
# Each mock probe is a small, deterministic function. The intent for
# J-14.1 is that the orchestrator + UI work end-to-end; in J-14.5 these
# get replaced one-by-one with subprocess wrappers around real HW
# tools (an MAVLink shell, a Python uORB reader, etc.). The probe
# *contract* — ``ProbeReport`` shape — is fixed here so swapping the
# guts of a probe doesn't ripple into the wizard.


def _require_records(ctx: ValidateContext, probe: ProbeId) -> Optional[ProbeReport]:
    """Common SKIP guard: probes need at least a signed vehicle record."""
    if ctx.vehicle_record is None:
        return ProbeReport(
            probe=probe,
            status=ProbeStatus.SKIP,
            duration_s=0.0,
            issues=[ProbeIssue(
                severity="info",
                code="VEHICLE_NOT_PROVIDED",
                message="vehicle_id is required for this probe",
            )],
            summary="Probe skipped — no vehicle record on the request.",
        )
    if ctx.vehicle_record.signed_at is None:
        return ProbeReport(
            probe=probe,
            status=ProbeStatus.SKIP,
            duration_s=0.0,
            issues=[ProbeIssue(
                severity="info",
                code="VEHICLE_NOT_SIGNED",
                message="probe requires a signed vehicle (Stage 1.9)",
            )],
            summary="Probe skipped — vehicle draft not signed.",
        )
    return None


def _probe_sensor_calibration(ctx: ValidateContext) -> ProbeReport:
    """Mock IMU/baro/GNSS calibration probe.

    Real impl (J-14.5) reads from ``/dev/imu0`` (or whatever the FC
    exposes), computes Allan variance over a 30-second window, and
    diffs against the calibrated bias+noise spec. Here we synthesise
    measurements from the components dict so a wizard demo passes.
    """
    t0 = time.perf_counter()
    skip = _require_records(ctx, ProbeId.SENSOR_CALIBRATION)
    if skip is not None:
        return skip

    assert ctx.vehicle_record is not None  # narrowed by _require_records
    components = ctx.vehicle_record.draft.components or {}
    imu_id = components.get("imu") if isinstance(components, dict) else None

    measurements: List[ProbeMeasurement] = []
    issues: List[ProbeIssue] = []

    if not imu_id:
        # No IMU declared — the probe can't anchor its synthetic readings.
        # FAIL because the vehicle is not flight-ready.
        issues.append(ProbeIssue(
            severity="error",
            code="IMU_NOT_DECLARED",
            message="vehicle.components.imu is not set",
            artifact="vehicle.components.imu",
        ))
    else:
        # Synthetic but *deterministic* readings. Hash the imu id so the
        # same vehicle always yields the same numbers — useful for
        # integration tests that compare run-to-run reports.
        seed = sum(ord(c) for c in str(imu_id))
        gyro_bias = 0.001 + (seed % 5) * 0.0002          # rad/s
        accel_bias = 0.005 + (seed % 7) * 0.0008         # m/s²
        noise_floor = 0.002 + (seed % 11) * 0.0001       # m/s²

        measurements.extend([
            ProbeMeasurement(
                name="gyro_bias_max",
                value=round(gyro_bias, 6), unit="rad/s",
                threshold=0.005, comparator=MeasurementComparator.LT,
                passed=gyro_bias < 0.005,
            ),
            ProbeMeasurement(
                name="accel_bias_max",
                value=round(accel_bias, 6), unit="m/s^2",
                threshold=0.05, comparator=MeasurementComparator.LT,
                passed=accel_bias < 0.05,
            ),
            ProbeMeasurement(
                name="noise_floor",
                value=round(noise_floor, 6), unit="m/s^2",
                threshold=0.05, comparator=MeasurementComparator.LT,
                passed=noise_floor < 0.05,
            ),
        ])

    has_error = any(i.severity == "error" for i in issues) or \
        any(not m.passed for m in measurements)
    return ProbeReport(
        probe=ProbeId.SENSOR_CALIBRATION,
        status=ProbeStatus.FAIL if has_error else ProbeStatus.PASS,
        duration_s=time.perf_counter() - t0,
        measurements=measurements,
        issues=issues,
        metrics={"imu_id": imu_id},
        summary=(
            f"IMU calibration: "
            f"{sum(1 for m in measurements if m.passed)}/{len(measurements)} "
            f"measurements within tolerance"
        ),
    )


def _probe_actuator_latency(ctx: ValidateContext) -> ProbeReport:
    """Mock actuator round-trip latency probe.

    Real impl spins each fin actuator through ±5° and times the encoder
    response. Mock derives a deterministic latency per fin from
    ``stages[*].finCount`` so reports vary realistically across vehicles.
    """
    t0 = time.perf_counter()
    skip = _require_records(ctx, ProbeId.ACTUATOR_LATENCY)
    if skip is not None:
        return skip

    assert ctx.vehicle_record is not None
    stages = ctx.vehicle_record.draft.stages
    measurements: List[ProbeMeasurement] = []
    issues: List[ProbeIssue] = []
    threshold_ms = 15.0

    if not stages:
        issues.append(ProbeIssue(
            severity="error",
            code="NO_STAGES",
            message="vehicle has no stages — no actuators to probe",
        ))
    else:
        for s in stages:
            for fin_idx in range(s.fin_count):
                # Deterministic latency derived from stage index + fin
                # index — keeps tests reproducible.
                latency = 4.0 + ((s.index * 3 + fin_idx) % 12)
                passed = latency < threshold_ms
                if not passed:
                    issues.append(ProbeIssue(
                        severity="error",
                        code="ACTUATOR_LATENCY_HIGH",
                        message=(
                            f"stage {s.index} fin {fin_idx}: "
                            f"{latency:.1f}ms > {threshold_ms:.0f}ms"
                        ),
                        artifact=f"stages[{s.index}].fins[{fin_idx}]",
                    ))
                measurements.append(ProbeMeasurement(
                    name=f"stage{s.index}_fin{fin_idx}_latency",
                    value=round(latency, 2),
                    unit="ms",
                    threshold=threshold_ms,
                    comparator=MeasurementComparator.LT,
                    passed=passed,
                ))

    has_error = any(i.severity == "error" for i in issues)
    return ProbeReport(
        probe=ProbeId.ACTUATOR_LATENCY,
        status=ProbeStatus.FAIL if has_error else ProbeStatus.PASS,
        duration_s=time.perf_counter() - t0,
        measurements=measurements,
        issues=issues,
        metrics={
            "fin_count_total": sum(s.fin_count for s in stages),
            "stage_count": len(stages),
        },
        summary=(
            f"Actuator latency: {len(measurements)} fin(s), "
            f"{len(issues)} over threshold"
        ),
    )


def _probe_power_budget(ctx: ValidateContext) -> ProbeReport:
    """Mock power-budget probe.

    Real impl reads the BMS and integrates current over the burn
    profile. Mock estimates burn duration from
    ``massProperties.massPropellantKg`` divided by a stub mass-flow
    rate, then checks that a 5 Ah pack covers it with a 30 % margin.
    """
    t0 = time.perf_counter()
    skip = _require_records(ctx, ProbeId.POWER_BUDGET)
    if skip is not None:
        return skip

    assert ctx.vehicle_record is not None
    mp = ctx.vehicle_record.draft.mass_properties
    measurements: List[ProbeMeasurement] = []
    issues: List[ProbeIssue] = []

    if mp is None:
        issues.append(ProbeIssue(
            severity="error",
            code="MASS_PROPERTIES_NOT_AUTHORED",
            message="vehicle.massProperties required for power budget",
        ))
    else:
        # Propellant mass = wet - dry (the spec models propellant as the
        # delta between full and empty rather than a dedicated field).
        propellant_kg = max(0.0, mp.wet.mass_kg - mp.dry.mass_kg)
        # Stub: 0.04 kg/s nominal mass flow → burn_time ≈ propellant / flow.
        burn_time_s = max(1.0, propellant_kg / 0.04)
        # Stub: 4 A continuous draw during burn + 0.5 A cruise
        burn_charge_ah = (burn_time_s * 4.0) / 3600.0
        cruise_charge_ah = (60.0 * 0.5) / 3600.0  # 1 min cruise reserve
        total_ah = burn_charge_ah + cruise_charge_ah
        battery_capacity_ah = 5.0  # spec, will come from components later
        margin = (battery_capacity_ah - total_ah) / battery_capacity_ah

        measurements.extend([
            ProbeMeasurement(
                name="estimated_burn_time",
                value=round(burn_time_s, 2), unit="s",
                threshold=None, comparator=MeasurementComparator.NONE,
                passed=True,
            ),
            ProbeMeasurement(
                name="estimated_charge_required",
                value=round(total_ah, 4), unit="Ah",
                threshold=battery_capacity_ah,
                comparator=MeasurementComparator.LT,
                passed=total_ah < battery_capacity_ah,
            ),
            ProbeMeasurement(
                name="margin",
                value=round(margin, 3), unit="frac",
                threshold=0.30, comparator=MeasurementComparator.GT,
                passed=margin > 0.30,
            ),
        ])

        if margin < 0.30:
            issues.append(ProbeIssue(
                severity="error",
                code="POWER_MARGIN_LOW",
                message=(
                    f"estimated charge {total_ah:.3f} Ah leaves "
                    f"{margin*100:.0f}% margin (need ≥ 30 %)"
                ),
                artifact="components.battery",
            ))

    has_error = any(i.severity == "error" for i in issues)
    return ProbeReport(
        probe=ProbeId.POWER_BUDGET,
        status=ProbeStatus.FAIL if has_error else ProbeStatus.PASS,
        duration_s=time.perf_counter() - t0,
        measurements=measurements,
        issues=issues,
        summary=(
            "Power budget: "
            f"{'pass' if not has_error else 'fail'} — "
            f"{len(measurements)} measurement(s)"
        ),
    )


def _probe_telemetry_link(ctx: ValidateContext) -> ProbeReport:
    """Mock RF link-budget probe.

    Real impl reads RSSI from the ground-station radio. Mock measures
    the great-circle distance from launch site to target and FAILs if
    it exceeds a stub 50-km radio horizon.
    """
    t0 = time.perf_counter()
    measurements: List[ProbeMeasurement] = []
    issues: List[ProbeIssue] = []

    if ctx.simulation_scenario_record is None:
        return ProbeReport(
            probe=ProbeId.TELEMETRY_LINK,
            status=ProbeStatus.SKIP,
            duration_s=time.perf_counter() - t0,
            issues=[ProbeIssue(
                severity="info",
                code="SIMULATION_SCENARIO_NOT_PROVIDED",
                message="probe requires a signed mission",
            )],
            summary="Probe skipped — no mission record on the request.",
        )

    md = ctx.simulation_scenario_record.draft
    site = md.launch_site
    target = md.target

    if site is None or target is None:
        return ProbeReport(
            probe=ProbeId.TELEMETRY_LINK,
            status=ProbeStatus.SKIP,
            duration_s=time.perf_counter() - t0,
            issues=[ProbeIssue(
                severity="info",
                code="SIMULATION_SCENARIO_INCOMPLETE",
                message="launch site + target required for link budget",
            )],
            summary="Probe skipped — mission target/site not authored.",
        )

    # Pull lat/lon out of the discriminated target union via dict access
    # — see missions.TargetSpec for the shape.
    t_lat = target.get("latDeg") or target.get("lat_deg")
    t_lon = target.get("lonDeg") or target.get("lon_deg")
    if t_lat is None or t_lon is None:
        return ProbeReport(
            probe=ProbeId.TELEMETRY_LINK,
            status=ProbeStatus.SKIP,
            duration_s=time.perf_counter() - t0,
            issues=[ProbeIssue(
                severity="info",
                code="TARGET_GEOMETRY_MISSING",
                message="target type does not expose lat/lon (e.g. 'none')",
            )],
            summary="Probe skipped — target without geographic anchor.",
        )

    range_km = _haversine_km(site.lat_deg, site.lon_deg, float(t_lat), float(t_lon))
    radio_horizon_km = 50.0
    margin = (radio_horizon_km - range_km) / radio_horizon_km

    measurements.extend([
        ProbeMeasurement(
            name="great_circle_range",
            value=round(range_km, 3), unit="km",
            threshold=radio_horizon_km, comparator=MeasurementComparator.LT,
            passed=range_km < radio_horizon_km,
        ),
        ProbeMeasurement(
            name="link_margin",
            value=round(margin, 3), unit="frac",
            threshold=0.10, comparator=MeasurementComparator.GT,
            passed=margin > 0.10,
        ),
    ])

    if range_km >= radio_horizon_km:
        issues.append(ProbeIssue(
            severity="error",
            code="RANGE_EXCEEDS_RADIO_HORIZON",
            message=(
                f"site→target range {range_km:.1f} km exceeds "
                f"{radio_horizon_km:.0f} km horizon"
            ),
            artifact="mission.target",
        ))
    elif margin <= 0.10:
        issues.append(ProbeIssue(
            severity="warning",
            code="LINK_MARGIN_LOW",
            message=f"link margin {margin*100:.0f}% leaves no headroom",
        ))

    has_error = any(i.severity == "error" for i in issues)
    return ProbeReport(
        probe=ProbeId.TELEMETRY_LINK,
        status=ProbeStatus.FAIL if has_error else ProbeStatus.PASS,
        duration_s=time.perf_counter() - t0,
        measurements=measurements,
        issues=issues,
        metrics={"range_km": range_km, "horizon_km": radio_horizon_km},
        summary=f"Telemetry link: {range_km:.1f} km / {radio_horizon_km:.0f} km horizon",
    )


def _haversine_km(
    lat1_deg: float, lon1_deg: float, lat2_deg: float, lon2_deg: float,
) -> float:
    """Great-circle distance on a 6371 km sphere. Mean Earth radius is
    fine for the synthetic link-budget — no need for WGS-84 here."""
    R = 6371.0
    p1 = math.radians(lat1_deg)
    p2 = math.radians(lat2_deg)
    dp = math.radians(lat2_deg - lat1_deg)
    dl = math.radians(lon2_deg - lon1_deg)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return R * c


# Production runner table. Tests swap entries via :func:`set_probe_runner`.
_PROBE_RUNNERS: Dict[ProbeId, ProbeRunner] = {
    ProbeId.SENSOR_CALIBRATION: _probe_sensor_calibration,
    ProbeId.ACTUATOR_LATENCY: _probe_actuator_latency,
    ProbeId.POWER_BUDGET: _probe_power_budget,
    ProbeId.TELEMETRY_LINK: _probe_telemetry_link,
}


def set_probe_runner(probe: ProbeId, runner: ProbeRunner) -> None:
    """Test hook — replace one probe runner with a deterministic stub."""
    _PROBE_RUNNERS[probe] = runner


def get_probe_runner(probe: ProbeId) -> ProbeRunner:
    return _PROBE_RUNNERS[probe]


# ---------------------------------------------------------------------------
# In-memory job registry — same shape as :mod:`verify` / :mod:`batch_runs`
# ---------------------------------------------------------------------------


class _JobRecord:
    __slots__ = (
        "job_id", "request", "status", "events", "started_at",
        "finished_at", "error", "report", "subscribers", "lock",
    )

    def __init__(self, job_id: str, request: ValidateRunRequest) -> None:
        self.job_id = job_id
        self.request = request
        self.status = "queued"
        self.events: List[Dict[str, Any]] = []
        self.started_at: Optional[float] = None
        self.finished_at: Optional[float] = None
        self.error: Optional[str] = None
        self.report: Optional[ValidateJobReport] = None
        self.subscribers: List[asyncio.Queue] = []
        self.lock = asyncio.Lock()

    @property
    def probes_total(self) -> int:
        return len(self.request.probes)

    @property
    def probes_done(self) -> int:
        return sum(1 for ev in self.events if ev.get("type") == "probe")

    def to_status(self) -> ValidateJobStatus:
        return ValidateJobStatus(
            job_id=self.job_id,
            status=self.status,
            probes_total=self.probes_total,
            probes_done=self.probes_done,
            started_at=self.started_at,
            finished_at=self.finished_at,
            error=self.error,
        )


class _JobRegistry:
    def __init__(self) -> None:
        self._jobs: Dict[str, _JobRecord] = {}
        self._lock = asyncio.Lock()

    async def create(self, request: ValidateRunRequest) -> _JobRecord:
        async with self._lock:
            job_id = uuid.uuid4().hex
            rec = _JobRecord(job_id, request)
            self._jobs[job_id] = rec
            return rec

    async def get(self, job_id: str) -> Optional[_JobRecord]:
        async with self._lock:
            return self._jobs.get(job_id)

    async def list_(self) -> List[_JobRecord]:
        async with self._lock:
            return list(self._jobs.values())

    def clear_for_tests(self) -> None:
        self._jobs.clear()


_registry = _JobRegistry()


def get_registry() -> _JobRegistry:
    return _registry


def _reset_for_tests() -> None:
    _registry.clear_for_tests()
    _PROBE_RUNNERS[ProbeId.SENSOR_CALIBRATION] = _probe_sensor_calibration
    _PROBE_RUNNERS[ProbeId.ACTUATOR_LATENCY] = _probe_actuator_latency
    _PROBE_RUNNERS[ProbeId.POWER_BUDGET] = _probe_power_budget
    _PROBE_RUNNERS[ProbeId.TELEMETRY_LINK] = _probe_telemetry_link


# ---------------------------------------------------------------------------
# Job execution
# ---------------------------------------------------------------------------


async def _publish(rec: _JobRecord, event: Dict[str, Any]) -> None:
    async with rec.lock:
        rec.events.append(event)
        dead: List[asyncio.Queue] = []
        for q in rec.subscribers:
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                dead.append(q)
        for q in dead:
            try:
                rec.subscribers.remove(q)
            except ValueError:
                pass


def _aggregate_status(reports: List[ProbeReport]) -> ProbeStatus:
    """Same rule set as :func:`verify._aggregate_status`."""
    statuses = {r.status for r in reports}
    if ProbeStatus.ERROR.value in statuses or ProbeStatus.ERROR in statuses:
        return ProbeStatus.ERROR
    if ProbeStatus.FAIL.value in statuses or ProbeStatus.FAIL in statuses:
        return ProbeStatus.FAIL
    non_skip = [
        s for s in statuses if s not in (ProbeStatus.SKIP, ProbeStatus.SKIP.value)
    ]
    if not non_skip:
        return ProbeStatus.SKIP
    return ProbeStatus.PASS


def _build_context(req: ValidateRunRequest) -> ValidateContext:
    veh: Optional[vehicles.VehicleRecord] = None
    if req.vehicle_id:
        with vehicles._LOCK:
            veh = vehicles._STORE.get(req.vehicle_id)
    msn: Optional[missions.SimulationScenarioRecord] = None
    if req.simulation_scenario_id:
        with missions._LOCK:
            msn = missions._STORE.get(req.simulation_scenario_id)
    return ValidateContext(
        vehicle_id=req.vehicle_id,
        simulation_scenario_id=req.simulation_scenario_id,
        vehicle_record=veh,
        simulation_scenario_record=msn,
    )


async def _run_job(rec: _JobRecord) -> None:
    rec.status = "running"
    rec.started_at = time.time()
    await _publish(rec, {
        "type": "started",
        "job_id": rec.job_id,
        "probes_total": rec.probes_total,
    })

    ctx = _build_context(rec.request)
    reports: List[ProbeReport] = []

    try:
        for pid in rec.request.probes:
            pid_enum = pid if isinstance(pid, ProbeId) else ProbeId(pid)
            runner = get_probe_runner(pid_enum)
            try:
                # Same sync-call pattern as verify.py — see that module
                # for the rationale (TestClient + asyncio.to_thread
                # interaction).
                report = runner(ctx)
                await asyncio.sleep(0)
            except Exception as exc:  # noqa: BLE001
                report = ProbeReport(
                    probe=pid_enum,
                    status=ProbeStatus.ERROR,
                    duration_s=0.0,
                    issues=[ProbeIssue(
                        severity="error",
                        code="PROBE_CRASH",
                        message=f"{type(exc).__name__}: {exc}",
                    )],
                    summary="Probe runner raised — see issue.",
                )
            reports.append(report)
            await _publish(rec, {
                "type": "probe",
                "report": report.model_dump(mode="json"),
            })

        finished = time.time()
        overall = _aggregate_status(reports)

        audit_action = "approve" if overall == ProbeStatus.PASS else "reject"
        audit_entry = audit.append_internal(
            actor="system",
            stageId="validate",
            pageNumber="7.5",
            action=audit_action,
            summary=f"Validate job {rec.job_id[:8]}… {overall.value}",
            notes=(
                f"probes={','.join(p.value for p in rec.request.probes)} "
                f"vehicle={rec.request.vehicle_id} "
                f"mission={rec.request.simulation_scenario_id}"
            ),
        )

        rec.report = ValidateJobReport(
            job_id=rec.job_id,
            overall_status=overall,
            started_at=rec.started_at,
            finished_at=finished,
            duration_s=finished - rec.started_at,
            vehicle_id=rec.request.vehicle_id,
            simulation_scenario_id=rec.request.simulation_scenario_id,
            probes=reports,
            audit_id=audit_entry.id,
        )
        rec.status = "done"
        rec.finished_at = finished

        await _publish(rec, {
            "type": "done",
            "report": rec.report.model_dump(mode="json"),
        })
    except Exception as exc:  # noqa: BLE001
        rec.status = "failed"
        rec.error = f"{type(exc).__name__}: {exc}"
        rec.finished_at = time.time()
        await _publish(rec, {"type": "failed", "error": rec.error})


# ---------------------------------------------------------------------------
# REST endpoints
# ---------------------------------------------------------------------------


@router.post(
    "/run",
    response_model=ValidateJobCreatedOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def post_run(req: ValidateRunRequest) -> ValidateJobCreatedOut:
    """Enqueue a validate job. Returns immediately with a job id."""
    seen: Dict[ProbeId, None] = {}
    for pid in req.probes:
        pid_enum = pid if isinstance(pid, ProbeId) else ProbeId(pid)
        seen[pid_enum] = None
    req.probes = list(seen.keys())

    rec = await _registry.create(req)
    asyncio.create_task(_run_job(rec))
    return ValidateJobCreatedOut(
        job_id=rec.job_id,
        status=rec.status,
        probes_total=rec.probes_total,
    )


@router.get("/jobs", response_model=ValidateJobsListOut)
async def list_jobs() -> ValidateJobsListOut:
    jobs = await _registry.list_()
    return ValidateJobsListOut(jobs=[r.to_status() for r in jobs])


@router.get("/jobs/{job_id}", response_model=ValidateJobStatus)
async def get_job(job_id: str) -> ValidateJobStatus:
    rec = await _registry.get(job_id)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"unknown job_id '{job_id}'")
    return rec.to_status()


@router.get("/jobs/{job_id}/report", response_model=ValidateJobReport)
async def get_report(job_id: str) -> ValidateJobReport:
    rec = await _registry.get(job_id)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"unknown job_id '{job_id}'")
    if rec.report is None:
        raise HTTPException(
            status_code=409,
            detail=f"job '{job_id}' is {rec.status}; report not ready",
        )
    return rec.report


# ---------------------------------------------------------------------------
# WebSocket — live progress
# ---------------------------------------------------------------------------


@router.websocket("/jobs/{job_id}/stream")
async def ws_stream(ws: WebSocket, job_id: str) -> None:
    rec = await _registry.get(job_id)
    if rec is None:
        await ws.close(code=4404, reason=f"unknown job_id '{job_id}'")
        return

    await ws.accept()
    queue: asyncio.Queue = asyncio.Queue(maxsize=512)

    async with rec.lock:
        backlog = list(rec.events)
        already_finished = rec.status in {"done", "failed"}
        if not already_finished:
            rec.subscribers.append(queue)

    try:
        for event in backlog:
            await ws.send_json(event)
        if already_finished:
            await ws.close()
            return
        while True:
            event = await queue.get()
            await ws.send_json(event)
            if event.get("type") in {"done", "failed"}:
                await ws.close()
                return
    except WebSocketDisconnect:
        return
    finally:
        async with rec.lock:
            try:
                rec.subscribers.remove(queue)
            except ValueError:
                pass
