"""Sandbox Mode — Named scenario library.

A *scenario* is a bundle of ``(vehicleDraft, missionDraft, gncDraft)``
that the operator can save, name, list, load, duplicate, and run. It is
a first-class server resource living alongside vehicles + missions
(Rule #24: new resource, not an extension of an existing schema —
:file:`SANDBOX_MODE_PLAN.md` §4 D4 decision).

The triplet is the canonical "compare unit" the Compare view
(J-R7.34.9) consumes — saving N variants of the same baseline rocket
with different mission profiles or GNC stacks lets the operator
overlay trajectories + acceptance metrics side-by-side without
re-authoring the wizard.

Endpoints (mounted at ``/api/scenarios`` in :func:`app.create_app`):

  * ``POST   /api/scenarios``           — create a scenario from a triplet
  * ``GET    /api/scenarios``           — list (meta only, light payload)
  * ``GET    /api/scenarios/{id}``      — fetch full triplet
  * ``PUT    /api/scenarios/{id}``      — last-write-wins patch
  * ``DELETE /api/scenarios/{id}``      — remove
  * ``POST   /api/scenarios/{id}/run``  — backend replay dispatch (J-CAT-SCEN.5+)

Storage is SQLite-backed as of J-CAT-SCEN.2. The in-memory
``_SCENARIOS`` map is only a fast cache; ``scenarios.db`` is the source
of truth. Startup/load corruption raises ``ScenarioRecordCorruptError``
instead of silently dropping saved scenarios.

Rule #16 (Runtime Reachability) trace for the three embedded drafts:

  * ``vehicleDraft`` → consumed in ``POST /api/scenarios/{id}/run`` →
    marshalled into ``RunRequest`` → ``presets.build_simulator_*`` →
    C++ ``Simulator``.
  * ``missionDraft`` → same pipeline (mission section of RunRequest).
  * ``gncDraft`` → ``gnc_factories.build_*_backend`` then injected
    into the simulator's GNC chain.

@req SR-DSN-SCENARIO-PERSIST-006 Rule #14 Rule #16 Rule #24
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Any, Callable, Dict, List, Literal, Optional

from fastapi import APIRouter, Header, HTTPException, status
from fastapi.encoders import jsonable_encoder
from pydantic import Field, ValidationError

from ._aliasing import CamelAliasModel as _AliasModel
from ._audience import audience
from . import _record_durability

logger = logging.getLogger(__name__)


# J-NCS.B1 (2026-06-05) — Scenario provenance taxonomy.
#
# `user-saved`  — operator authored via wizard then POSTed /api/scenarios
#                 with `name` + `notes` etc. The historical default — every
#                 pre-Rev 3 scenario in storage uses this kind.
# `template`    — instantiated from a pre-built template scenario via
#                 POST /api/scenarios/templates/<template_id>. The
#                 `ballistic-baseline` template (J-NCS.B1 founding) is the
#                 first surface. The certification reviewer reads this to
#                 know whether the operator walked every page (Rule #82) or
#                 accepted a vetted baseline.
# `catalog-reference`
#               — server-created locked scenario that points at a catalog
#                 rocket and may carry completeness gaps. Operators can run
#                 or fork/customize it, but cannot mutate the draft bundle.
# `catalog-customized`
#               — server-created editable scenario seeded from a catalog
#                 rocket. Draft edits are scenario-local and never imply a
#                 catalog overwrite.
#
# Rule #62 taxonomy: registered in `docs/system/SCENARIO_KIND_REGISTRY.yaml`.
# Rule #14 cross-language parity: TS mirror in `web/src/types/scenario.ts`.
ScenarioKind = Literal[
    "user-saved",
    "template",
    "catalog-reference",
    "catalog-customized",
]


# ---------------------------------------------------------------------------
# Schema — mirrors web/src/types/scenario.ts 1:1
# ---------------------------------------------------------------------------


class CatalogCompleteness(_AliasModel):
    """Catalog reference readiness summary stamped by the backend.

    ``ok=False`` does not make the scenario invalid; it tells the UI to
    render explicit missing-catalog-input states instead of inventing
    launch sites, targets, or GNC defaults (J-CAT-SCEN.1 contract for the
    J-CAT-SCEN.3 builder).
    """

    ok: bool = Field(..., **audience("operator"))
    gaps: List[str] = Field(default_factory=list, **audience("operator"))


class ScenarioMeta(_AliasModel):
    """Metadata only — used in list responses to avoid sending full drafts."""

    id: str = Field(
        ...,
        description="Server-generated UUID v4",
        **audience("operator"),
    )
    name: str = Field(
        "",
        max_length=128,
        description="Operator-given short label",
        **audience("operator"),
    )
    notes: str = Field(
        "",
        max_length=2048,
        description="Free-form notes / rationale",
        **audience("operator"),
    )
    created_at: datetime = Field(..., **audience("operator"))
    updated_at: datetime = Field(..., **audience("operator"))
    last_run_id: Optional[str] = Field(
        None,
        description="Most recent /api/runs run id, if any",
        **audience("operator"),
    )

    # J-NCS.B1 — Provenance tag (Rule #62 taxonomy). NEW Optional field
    # with default `"user-saved"` so pre-Rev 3 stored scenarios deserialize
    # without 422 (Rule #20 bit-exact backward compat — re-serializing an
    # old scenario produces the same wire bytes plus the new
    # `{kind: "user-saved"}` key on the way out).
    #
    # Rev 3 CORRECTION over Rev 2: Rev 2 framed this as
    # "ScenarioRecord.kind enum extension"; the class is actually `Scenario`
    # and `kind` is a NEW field (not an extension of an existing one).
    # The default is set explicitly so the Pydantic load path applies it
    # transparently to legacy serialized scenarios.
    kind: ScenarioKind = Field(
        "user-saved",
        description=(
            "Provenance tag: 'user-saved' (operator authored via wizard), "
            "'template' (loaded from a pre-built scenario like "
            "ballistic-baseline), 'catalog-reference' (locked catalog "
            "truth seed), or 'catalog-customized' (editable scenario "
            "seeded from a catalog rocket). Rule #62 taxonomy registered "
            "in SCENARIO_KIND_REGISTRY.yaml."
        ),
        **audience("operator"),
    )
    source_rocket_id: Optional[str] = Field(
        None,
        description=(
            "Catalog rocket id stamped by backend catalog-scenario builders. "
            "Not accepted in ScenarioCreate/ScenarioUpdate bodies."
        ),
        **audience("operator"),
    )
    source_vehicle_id: Optional[str] = Field(
        None,
        description=(
            "Signed VehicleRecord id this scenario references, when it is "
            "seeded from a durable vehicle instead of a raw catalog rocket. "
            "Accepted on save only after the server verifies that the record "
            "exists and is signed."
        ),
        **audience("operator"),
    )
    source_mission_id: Optional[str] = Field(
        None,
        description=(
            "Signed SimulationScenarioRecord id whose draft and vehicle pin back this "
            "scenario. Accepted on save only after server-side signature and "
            "vehicle-pin validation."
        ),
        **audience("operator"),
    )
    parent_scenario_id: Optional[str] = Field(
        None,
        description=(
            "Scenario id this scenario was forked/customized from. Server-owned provenance field."
        ),
        **audience("operator"),
    )
    locked: bool = Field(
        False,
        description=(
            "When true, draft mutation through PUT /api/scenarios/{id} is "
            "rejected with 409; used by catalog-reference scenarios."
        ),
        **audience("operator"),
    )
    catalog_completeness: Optional[CatalogCompleteness] = Field(
        None,
        description=(
            "Backend-computed catalog direct-run readiness. Missing inputs "
            "must be rendered as gaps, not as fabricated default values."
        ),
        **audience("operator"),
    )


class Scenario(ScenarioMeta):
    """Full scenario: meta + the 3 drafts that define it.

    All three drafts are typed as passthrough ``Dict[str, Any]`` rather
    than the canonical Python :class:`VehicleDraft` / :class:`SimulationScenarioDraft`
    / :class:`GncConfig` models. A scenario is an *opaque snapshot* of the
    three wizard drafts — its job is to round-trip them byte-for-byte so a
    later ``open()`` rehydrates exactly what the operator authored.

    Why passthrough is REQUIRED (not just convenient):

      * The wizard draft TS types are not uniformly camelCase. The mission
        sub-specs (``web/src/types/mission.ts::LaunchSiteSpec`` /
        ``LaunchModeSpec`` / ``LaunchSetupSpec``) are mixed-case — e.g.
        ``siteName`` (camel) alongside ``lat_deg`` / ``carrier_altitude_m``
        (snake). A strict ``_AliasModel`` re-serialises *every* field to its
        camelCase alias on ``GET`` (``response_model_by_alias=True``), so
        ``lat_deg`` came back as ``latDeg``. ``useScenarioStore.open()``
        then ``Object.assign``-ed a draft whose ``launchSite.lat_deg`` was
        ``undefined`` — the operator's saved pad coordinates vanished and
        the run lost the Somigliana launch latitude + atmosphere altitude.
        That is the F10 / Rule #14 / Rule #31 (scenario-open path) drift the
        Page 2.2 deep inspection surfaced; passthrough dicts fix it at the
        root for ALL nested mixed-case fields (launch site + mode + setup),
        not just the symptom (J-R7.59.9).
      * ``GncDraft`` additionally carries fields (``seeker``,
        ``actuators``) the Python ``GncConfig`` (``extra='forbid'``) would
        reject outright — passthrough has always been required there.

    The drafts are authored + validated on their own ``/api/vehicles`` +
    ``/api/missions`` endpoints and re-validated when the scenario is
    actually run (``scenario_run_builder`` → ``/api/runs``),
    so deferring inner validation here loses no real safety. Tracked in
    ``MOCK_DEBT.yaml::gnc-draft-ts-py-schema-drift`` (now generalised to all
    three drafts).

    @req SR-DSN-SCENARIO-PERSIST-006 Rule #14 Rule #15 Rule #16 Rule #31
    """

    vehicle_draft: Dict[str, Any] = Field(
        ...,
        description=(
            "Full Stage-1 vehicle draft. Passthrough dict — round-trips the "
            "wizard's exact casing verbatim (see class docstring)."
        ),
        **audience("operator"),
    )
    mission_draft: Dict[str, Any] = Field(
        ...,
        description=(
            "Full Stage-2 mission draft. Passthrough dict — preserves the "
            "mixed-case launch-site / launch-mode fields the run-wire reads."
        ),
        **audience("operator"),
    )
    gnc_draft: Dict[str, Any] = Field(
        default_factory=dict,
        description="Stage-3 GNC draft. Passthrough dict (see class docstring).",
        **audience("operator"),
    )
    # ── J-R7.34.SIM-DRAFT-PERSIST — Stage 4 authoring round-trip ──────
    # Closes the Rule #41 quantity-handoff "Finding #4" (2026-06-04):
    # the operator authored Stage 4.1 run config (preset / integrator /
    # dt_s / end_time_s / monteCarloCount / seed / injectNoise / mc-
    # Dispersions) + Stage 4.1 overrides (gLoadMax / successRadiusM /
    # successTofS / strictPhysicsCheck) but the scenario triplet did NOT
    # carry it, so saving lost everything Stage 4 authored. Same
    # passthrough discipline as gnc_draft (mixed-case round-trip safe).
    #
    # Optional + default None so scenarios saved before this field
    # landed deserialise without 422 (Rule #20 bit-exact backward
    # compat). The Scenario Library replay consumer (`scenario_run_builder`)
    # treats None as "Stage 4 not authored, server defaults win".
    sim_draft: Optional[Dict[str, Any]] = Field(
        None,
        description=(
            "Optional Stage-4 sim draft (run config + Stage 4.1 overrides). "
            "Passthrough dict — verbatim round-trip same as gnc_draft. "
            "None ⇒ scenario was saved before J-R7.34.SIM-DRAFT-PERSIST or "
            "the operator explicitly cleared the saved Stage 4 authoring."
        ),
        **audience("operator"),
    )


class ScenarioListEntry(ScenarioMeta):
    """Enriched meta for the library list view.

    The three projected fields (``vehicle_name``, ``family``,
    ``mission_class``) let the UI render the card grid without fetching
    the full triplet for every entry — keeps the list payload light.
    """

    vehicle_name: str = Field(
        "",
        description="VehicleDraft.cloneSource or display name fallback",
        **audience("operator"),
    )
    family: Optional[str] = Field(
        None,
        description="VehicleDraft.family (best-effort)",
        **audience("operator"),
    )
    mission_class: Optional[str] = Field(
        None,
        description="SimulationScenarioDraft.missionClass (best-effort)",
        **audience("operator"),
    )


# ---------------------------------------------------------------------------
# Request bodies — exclude server-generated fields
# ---------------------------------------------------------------------------


class ScenarioCreate(_AliasModel):
    """Body for ``POST /api/scenarios``."""

    name: str = Field("", max_length=128, **audience("operator"))
    notes: str = Field("", max_length=2048, **audience("operator"))
    source_vehicle_id: Optional[str] = Field(None, **audience("operator"))
    source_mission_id: Optional[str] = Field(None, **audience("operator"))
    vehicle_draft: Dict[str, Any] = Field(..., **audience("operator"))
    mission_draft: Dict[str, Any] = Field(..., **audience("operator"))
    gnc_draft: Dict[str, Any] = Field(default_factory=dict, **audience("operator"))
    # J-R7.34.SIM-DRAFT-PERSIST — Optional Stage-4 sim draft. None /
    # omitted ⇒ scenario saves without Stage 4 authoring (matches the
    # pre-fix legacy contract bit-exactly, Rule #20).
    sim_draft: Optional[Dict[str, Any]] = Field(None, **audience("operator"))


class ScenarioUpdate(_AliasModel):
    """Body for ``PUT /api/scenarios/{id}`` (last-write-wins patch).

    Every field optional — only the keys the caller sends are applied.
    Sending an empty body still bumps ``updated_at`` (this is the chosen
    semantics so the UI can use a 200 + fresh timestamp as a heartbeat).
    """

    name: Optional[str] = Field(None, max_length=128, **audience("operator"))
    notes: Optional[str] = Field(None, max_length=2048, **audience("operator"))
    source_vehicle_id: Optional[str] = Field(None, **audience("operator"))
    source_mission_id: Optional[str] = Field(None, **audience("operator"))
    vehicle_draft: Optional[Dict[str, Any]] = Field(None, **audience("operator"))
    mission_draft: Optional[Dict[str, Any]] = Field(None, **audience("operator"))
    gnc_draft: Optional[Dict[str, Any]] = Field(None, **audience("operator"))
    # J-R7.34.SIM-DRAFT-PERSIST — PUT semantics: send a dict to overwrite
    # the saved Stage-4 authoring, omit to leave the stored value
    # unchanged, or send explicit None to clear it. ``exclude_unset=True``
    # in ``update_scenario`` distinguishes "field omitted" from "field
    # set to None" so the operator can choose either path explicitly.
    sim_draft: Optional[Dict[str, Any]] = Field(None, **audience("operator"))


class ScenarioRunResponse(_AliasModel):
    """Response from ``POST /api/scenarios/{id}/run``.

    J-CAT-SCEN.5 wires this endpoint through the same ``RunRequest`` /
    ``run_sim`` dispatcher as ``POST /api/runs``. ``run_id`` is the
    upstream request identity (or injected dispatcher id in tests).
    """

    scenario_id: str = Field(..., **audience("operator"))
    status: str = Field(
        ...,
        description=(
            "Dispatch status. Happy path is ``dispatched``; failures return "
            "HTTP errors and do not update Scenario.lastRunId."
        ),
        **audience("operator"),
    )
    deferred_to: Optional[str] = Field(
        None,
        description="Always null once the backend dispatch path is live.",
        **audience("operator"),
    )
    run_id: Optional[str] = Field(
        None,
        description="Upstream `/api/runs` id once the dispatch is wired.",
        **audience("operator"),
    )
    run_response: Optional[Dict[str, Any]] = Field(
        None,
        description=(
            "Full upstream `/api/runs` response when the dispatcher returns "
            "one. Compare consumes this so scenario replay and Compare share "
            "the same backend RunRequest builder instead of a TS-only "
            "minimal marshaller."
        ),
        **audience("operator"),
    )


class ScenarioRunOptions(_AliasModel):
    """System/operator overrides applied after Scenario → RunRequest build.

    These values never mutate the stored scenario or its rocket catalog.
    They exist so a locked catalog replay can honor the same simulation
    settings gate as an editable/current run.
    """

    round_earth_gravity_model: Optional[
        Literal["firing_frame_j2", "wgs84_j2"]
    ] = Field(
        None,
        description=(
            "Optional ECEF gravity-law override for this dispatch only. "
            "Omission keeps the shared system default."
        ),
        **audience("operator"),
    )
    mission_id: Optional[str] = Field(
        None,
        min_length=1,
        max_length=160,
        description=(
            "Durable SimulationScenarioRecord whose explicitly adopted generated "
            "reference is projected by the backend for this dispatch only. "
            "Valid only for a locked catalog-reference fused run."
        ),
        **audience("operator"),
    )


# ---------------------------------------------------------------------------
# Durable storage
#
# J-CAT-SCEN.2 — SQLite is the source of truth; `_SCENARIOS` is only the
# fast read cache. Every mutation writes to disk first, then updates the
# cache. A corrupt row aborts load loudly (Rule #13 / Rule #66), never
# silently dropping part of the scenario library.
# ---------------------------------------------------------------------------

class _ScenarioStore:
    """Rule #45 class-wrapped mutable store for scenarios."""
    __slots__ = ("data", "lock")

    def __init__(self) -> None:
        self.data: Dict[str, Scenario] = {}
        self.lock = threading.Lock()


_store = _ScenarioStore()
_RUN_DISPATCHER: Optional[Callable[[Any], Any]] = None

_DB_PATH = Path(__file__).resolve().parent / "scenarios.db"
_DB_INITIALIZED = False


def set_run_dispatcher(dispatcher: Optional[Callable[[Any], Any]]) -> None:
    """Inject the ``/api/runs`` service function used by scenario replay.

    ``app.create_app`` sets this to its local ``run_sim`` function after the
    route is defined. Tests can install a fake dispatcher to assert the exact
    ``RunRequest`` without running a full simulation.
    """

    global _RUN_DISPATCHER
    _RUN_DISPATCHER = dispatcher


def _db_conn() -> sqlite3.Connection:
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_DB_PATH), timeout=5.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=3000")
    conn.execute("PRAGMA synchronous=FULL")
    return conn


def _init_db() -> None:
    with _db_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS scenarios (
                id TEXT PRIMARY KEY,
                data TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)


def _persist(record: Scenario) -> None:
    """Write-through a scenario to SQLite. Raises on failure."""
    _ensure_db()
    data = record.model_dump_json(by_alias=True)
    now = _now().isoformat()
    with _db_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO scenarios (id, data, updated_at) VALUES (?, ?, ?)",
            (record.id, data, now),
        )


def _delete_from_db(scenario_id: str) -> None:
    _ensure_db()
    with _db_conn() as conn:
        conn.execute("DELETE FROM scenarios WHERE id = ?", (scenario_id,))


class ScenarioRecordCorruptError(_record_durability.RecordCorruptError):
    """Raised when an on-disk scenario row fails JSON / Pydantic
    validation at load time. Loud by design: a silently missing scenario
    would make Compare/replay evidence disappear after restart and would
    break catalog-mode provenance without an operator-visible cause.
    """


def _load_all_from_db() -> Dict[str, Scenario]:
    """Replay durable scenarios and validate every row.

    A missing DB file is first boot and returns an empty dict. Any
    sqlite3 failure propagates. Any corrupt row raises
    `ScenarioRecordCorruptError` with row id + exception type.
    """
    records: Dict[str, Scenario] = {}
    if not _DB_PATH.exists():
        return records
    with _db_conn() as conn:
        rows = conn.execute("SELECT id, data FROM scenarios").fetchall()
    for row_id, data in rows:
        try:
            records[row_id] = Scenario.model_validate_json(data)
        except Exception as exc:  # noqa: BLE001
            raise ScenarioRecordCorruptError(
                f"row {row_id!r} failed JSON validation: {type(exc).__name__}: {exc}"
            ) from exc
    return records


def _ensure_db() -> None:
    global _DB_INITIALIZED
    if _DB_INITIALIZED:
        return
    _init_db()
    loaded = _load_all_from_db()
    with _store.lock:
        _store.data.update(loaded)
    _DB_INITIALIZED = True
    n = len(loaded)
    if n:
        logger.info("scenarios: loaded %d record(s) from %s", n, _DB_PATH.name)


def _reset_for_tests() -> None:
    """Clear the in-memory store + DB table. Used by pytest fixtures."""
    global _DB_INITIALIZED
    with _store.lock:
        _store.data.clear()
    _DB_INITIALIZED = False
    try:
        with _db_conn() as conn:
            conn.execute("DELETE FROM scenarios")
    # allow-silent-except: test-only teardown, DB may not exist yet (J-CAT-SCEN.2)
    except sqlite3.Error:
        pass


def _simulate_restart_for_tests() -> None:
    """Drop the cache without deleting SQLite rows, then reload."""
    global _DB_INITIALIZED
    with _store.lock:
        _store.data.clear()
    _DB_INITIALIZED = False
    _ensure_db()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _now() -> datetime:
    """Server clock — DAL C persistence timestamp.

    Rule #20 (Determinism) covers sim-time inside control flow; the
    server's persistence ``created_at`` / ``updated_at`` are not control
    inputs (they only flow back to the UI for last-edited badges) so the
    wall-clock is correct here.
    """
    return datetime.now(timezone.utc)


def _draft_get(draft: Dict[str, Any], *keys: str) -> Optional[Any]:
    """Read the first present key from a passthrough draft dict.

    The drafts are stored verbatim as the wizard authored them, so a field
    may arrive in either camelCase (the dominant TS casing, e.g.
    ``cloneSource`` / ``missionType``) or snake_case (the mixed-case
    sub-specs). Try each candidate in order and return the first non-None
    hit. Defensive against a non-dict draft (returns ``None``).
    """
    if not isinstance(draft, dict):
        return None
    for key in keys:
        value = draft.get(key)
        if value is not None:
            return value
    return None


def _to_list_entry(s: Scenario) -> ScenarioListEntry:
    """Project a full scenario into the light list-view shape.

    Reads the passthrough draft dicts by the wizard's own casing (camelCase
    primary, snake_case fallback) — no field renaming, so the nested
    launch-site / launch-mode fields keep the exact casing the run-wire +
    Page 2.2 read (Rule #14 / Rule #31 — the J-R7.59.9 scenario-open fix).
    """
    clone_source = _draft_get(s.vehicle_draft, "cloneSource", "clone_source")
    draft_name = _draft_get(s.vehicle_draft, "name")
    # J-CAT-LIVE — a catalog-reference row persists identity only (empty
    # drafts); its display name in the list falls back to the source rocket
    # id instead of "<scratch>". The full drafts hydrate on GET, not here
    # (the list stays a light, no-YAML-read projection).
    vehicle_name = (
        str(clone_source or draft_name or "").strip()
        or (s.source_rocket_id or "").strip()
        or "<scratch>"
    )
    family = _draft_get(s.vehicle_draft, "family")
    mission_class = _draft_get(s.mission_draft, "missionType", "mission_type")
    return ScenarioListEntry(
        id=s.id,
        name=s.name,
        notes=s.notes,
        created_at=s.created_at,
        updated_at=s.updated_at,
        last_run_id=s.last_run_id,
        kind=s.kind,
        source_rocket_id=s.source_rocket_id,
        source_vehicle_id=s.source_vehicle_id,
        source_mission_id=s.source_mission_id,
        parent_scenario_id=s.parent_scenario_id,
        locked=s.locked,
        catalog_completeness=s.catalog_completeness,
        vehicle_name=vehicle_name,
        family=str(family) if family is not None else None,
        mission_class=str(mission_class) if mission_class is not None else None,
    )


def _flatten_validation_error(exc: ValidationError) -> List[Dict[str, Any]]:
    """Mirror the ``vehicles.py`` 422 detail shape so the UI's error path
    handles scenarios identically to vehicles + missions."""
    return [
        {
            "loc": list(e.get("loc", [])),
            "msg": str(e.get("msg", "")),
            "type": e.get("type", "value_error"),
        }
        for e in exc.errors()
    ]


def _audit_locked_update_rejection(sid: str, fields: List[str]) -> None:
    """Record a locked-scenario mutation rejection before responding.

    Import lazily so scenarios CRUD does not pull the audit module into
    every import-only parity test. `append_internal` is write-through and
    raises on failure, preserving Rule #13 fail-loud semantics.
    """
    from . import audit

    audit.append_internal(
        actor="system",
        stageId="system",
        pageNumber="scenario",
        action="reject",
        summary="Locked scenario draft mutation rejected",
        notes=f"scenario_id={sid} fields={','.join(sorted(fields))}",
    )


def _hydrate_if_catalog_reference(s: Scenario) -> Scenario:
    """J-CAT-LIVE (ROCKET_CATALOG_LIVE_SCENARIO_PLAN §2.2/§3.1) — a
    ``catalog-reference`` scenario is a LIVE projection of its rocket data
    folder: the drafts are rebuilt from ``rocket_properties.yaml`` on every
    read (GET / run), never served from the stored row. Stored drafts —
    including pre-plan records that copied them — are read over (plan §3.2).
    Other kinds pass through untouched. Lazy import avoids the module cycle
    (catalog_scenarios imports this module at top level).
    """
    if s.kind != "catalog-reference" or not s.source_rocket_id:
        return s
    from . import catalog_scenarios

    return catalog_scenarios.hydrate_catalog_reference(s)


def _store_server_scenario(record: Scenario) -> Scenario:
    """Persist a backend-owned scenario, then expose it through the cache.

    Catalog builders and template factories stamp fields that public
    ScenarioCreate bodies are forbidden to set (kind/sourceRocketId/locked).
    Keep the write-through ordering in one helper: disk first, cache second.
    """
    _ensure_db()
    _persist(record)
    with _store.lock:
        _store.data[record.id] = record
    return record


def _validate_signed_scenario_sources(
    *, source_vehicle_id: Optional[str], source_mission_id: Optional[str]
) -> None:
    """Validate the durable signed chain a user-saved scenario points at.

    Draft copies alone cannot restore signing authority after reopening.  The
    references are therefore accepted as authored input, but the server—not
    the browser—decides whether they name a valid signed vehicle/mission pair.
    """
    if source_mission_id is not None and source_vehicle_id is None:
        raise HTTPException(
            status_code=422,
            detail={
                "reason": "scenario_source_vehicle_required",
                "message": "sourceMissionId requires sourceVehicleId",
            },
        )

    vehicle = None
    if source_vehicle_id is not None:
        from . import vehicles

        try:
            vehicle = vehicles.get_vehicle(source_vehicle_id)
        except HTTPException as exc:
            raise HTTPException(
                status_code=422,
                detail={
                    "reason": "scenario_source_vehicle_not_found",
                    "source_vehicle_id": source_vehicle_id,
                },
            ) from exc
        if vehicle.signed_at is None or vehicle.signed_hash is None:
            raise HTTPException(
                status_code=422,
                detail={
                    "reason": "scenario_source_vehicle_not_signed",
                    "source_vehicle_id": source_vehicle_id,
                },
            )

    if source_mission_id is not None:
        from . import missions

        try:
            mission = missions.get_simulation_scenario(source_mission_id)
        except HTTPException as exc:
            raise HTTPException(
                status_code=422,
                detail={
                    "reason": "scenario_source_mission_not_found",
                    "source_mission_id": source_mission_id,
                },
            ) from exc
        if mission.signed_at is None or mission.signed_hash is None:
            raise HTTPException(
                status_code=422,
                detail={
                    "reason": "scenario_source_mission_not_signed",
                    "source_mission_id": source_mission_id,
                },
            )
        if mission.draft.vehicle_id != source_vehicle_id:
            raise HTTPException(
                status_code=422,
                detail={
                    "reason": "scenario_source_chain_mismatch",
                    "source_vehicle_id": source_vehicle_id,
                    "mission_vehicle_id": mission.draft.vehicle_id,
                    "source_mission_id": source_mission_id,
                },
            )


# ---------------------------------------------------------------------------
# J-NCS.B1 (2026-06-05) — Pre-built template scenarios.
#
# A *template* is a vetted (vehicleDraft, missionDraft, gncDraft) triplet
# the operator can instantiate in one click instead of authoring ~30
# wizard pages by hand. The founding template is `ballistic-baseline`:
# Qabthah1 (well-known stable tail-fin, verified `classification: stable`
# in rocket_properties.yaml:221) + minimal mission (60 s vertical, no
# target) + the three-passthrough chain (truth + passthrough × 2 +
# ballistic-passthrough — surfaced by J-NCS.A1 in MDB).
#
# Loading a template:
#   POST /api/scenarios/templates/<template_id>
#     → returns a fresh `Scenario` instance with `kind: "template"` and a
#       newly-minted UUID (so each operator gets their own instance, the
#       canonical template id stays reserved for the factory).
#
# J-CAT-SCEN.2 update: template instances are durable now. Loading a
# template writes the fresh Scenario row to SQLite before it is inserted
# into the in-memory cache, so server restart no longer drops the
# operator's template-derived scenario.
# ---------------------------------------------------------------------------


BALLISTIC_BASELINE_TEMPLATE_ID = "ballistic-baseline"


def _baseline_vehicle_draft() -> Dict[str, Any]:
    """Returns a minimal-but-complete VehicleDraft passthrough dict that
    clones Qabthah1 (catalog stable tail-fin). The full draft is built by
    cloning the catalog spec at instantiation time so the operator gets
    the same starting shape as if they had picked "Clone existing" → Qabthah1
    in Stage 1.0 (no schema drift between template-load + clone).
    """
    # Minimal authoritative shape — the wizard's `Try ballistic baseline`
    # button (B2) calls the proper TS `vehicleDraftFromSpec` composer on
    # the catalog spec, so the operator gets a fully-populated draft. The
    # server-side template seed only needs the `cloneSource` + `family`
    # so the catalog snapshot wiring (Rule #67) and the Page 1.0 picker
    # land on Qabthah1 correctly.
    return {
        "cloneSource": "Qabthah1",
        "family": "single_stage_tactical",
    }


def _baseline_mission_draft() -> Dict[str, Any]:
    """Returns a minimal SimulationScenarioDraft — 60 s vertical run, no target.

    The mission's `visited_pages` is intentionally left empty (Rule #82
    spirit preservation, Rev 2/3 — the sign call must pass
    `acknowledgePartial=True` explicitly and the audit carries
    `auto_visited_via="ballistic-baseline"` (J-NCS.B3 closure) so the
    certification reviewer sees the template provenance verbatim).
    """
    return {
        "missionType": "ballistic",
        "missionClass": "ballistic",
        "regime": "ballistic",
        "visitedPages": [],
        # J-NCS.B3 — template provenance tag. Rides through the wizard
        # PATCH cycle into `SimulationScenarioDraft.auto_visited_via`, then through
        # `_build_completion_ratio` into the signed manifest +
        # audit row note.
        "autoVisitedVia": BALLISTIC_BASELINE_TEMPLATE_ID,
    }


def _baseline_gnc_draft() -> Dict[str, Any]:
    """Returns the three-passthrough GNC draft using the J-NCS.A1
    surfaces.

    Shape MUST be the wizard's draft shape (passthrough dict with snake_case
    keys for the per-phase sub-specs and camelCase for the outer wrapper),
    not a `GncConfig` instance — Stage 3 stores it as `Dict[str, Any]`
    on `Scenario.gnc_draft` line 147-151 because `GncConfig.extra="forbid"`
    would reject the seeker / actuators fields the wizard authors.
    """
    return {
        "navigation": {"backend": "truth"},
        # J-GNC session 6 — guidance is sequenced ONLY as an explicit program
        # now (the legacy boost/coast/terminal per-phase map was removed; the
        # run wire + scenario_run_builder 422 on it). A no-control ballistic
        # baseline flies a single passthrough segment to end-of-flight
        # (guard `manual` — the canonical terminal guard). camelCase segment
        # keys match the wizard's GuidanceSpec.program (GuidancePhase).
        "guidance": {
            "program": [
                {"lawId": "passthrough", "guard": "manual", "guardValue": None},
            ],
        },
        "control": {"backend": "passthrough", "gains": {"kp": 0.0, "ki": 0.0, "kd": 0.0}},
        "allocation": {"backend": "ballistic-passthrough"},
    }


def _build_ballistic_baseline_scenario() -> Scenario:
    """Factory for the canonical `ballistic-baseline` template.

    Called by the `/templates/{template_id}` endpoint each time the
    operator clicks `Try ballistic baseline` — produces a fresh
    Scenario instance with a new UUID (the canonical
    `BALLISTIC_BASELINE_TEMPLATE_ID` is reserved for the factory).

    Why a factory function (not a frozen constant): every instance
    needs a fresh `created_at` / `updated_at` + UUID so the operator's
    edits persist in the right slot.
    """
    now = _now()
    return Scenario(
        id=BALLISTIC_BASELINE_TEMPLATE_ID,  # overwritten by load_template
        name="Ballistic Baseline (fin-stabilized, no control)",
        notes=(
            "Passive aerodynamic stability — fins frozen at zero. Use as "
            "ballistic reference run. Founded by J-NCS.B1 (2026-06-05) — "
            "the first vetted no-control template surfacing the J-NCS.A1 "
            "passthrough chain (truth nav + passthrough guidance + "
            "passthrough control + ballistic-passthrough allocation)."
        ),
        kind="template",
        vehicle_draft=_baseline_vehicle_draft(),
        mission_draft=_baseline_mission_draft(),
        gnc_draft=_baseline_gnc_draft(),
        sim_draft=None,  # use Stage 4 defaults
        created_at=now,
        updated_at=now,
        last_run_id=None,
    )


# Template registry — id → factory. Pure-data; the factory is called
# fresh on each load so the resulting Scenario has its own timestamps +
# id (no stale closures, no shared state across loads).
_TEMPLATE_FACTORIES: Dict[str, Any] = {
    BALLISTIC_BASELINE_TEMPLATE_ID: _build_ballistic_baseline_scenario,
}


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------


router = APIRouter(prefix="/api/scenarios", tags=["scenarios"])


@router.post(
    "",
    response_model=Scenario,
    response_model_by_alias=True,
    status_code=status.HTTP_201_CREATED,
)
def create_scenario(body: ScenarioCreate) -> Scenario:
    """Save a new scenario — server stamps id + timestamps."""
    _ensure_db()
    _validate_signed_scenario_sources(
        source_vehicle_id=body.source_vehicle_id,
        source_mission_id=body.source_mission_id,
    )
    try:
        now = _now()
        scenario = Scenario(
            id=str(uuid.uuid4()),
            name=body.name,
            notes=body.notes,
            source_vehicle_id=body.source_vehicle_id,
            source_mission_id=body.source_mission_id,
            vehicle_draft=body.vehicle_draft,
            mission_draft=body.mission_draft,
            gnc_draft=body.gnc_draft,
            # J-R7.34.SIM-DRAFT-PERSIST — Pass-through (default None
            # in ScenarioCreate so older clients that don't author
            # Stage 4 keep working bit-exactly).
            sim_draft=body.sim_draft,
            created_at=now,
            updated_at=now,
            last_run_id=None,
        )
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=_flatten_validation_error(exc)) from None

    return _store_server_scenario(scenario)


@router.get(
    "",
    response_model=List[ScenarioListEntry],
    response_model_by_alias=True,
)
def list_scenarios() -> List[ScenarioListEntry]:
    """List all saved scenarios (meta only — light payload)."""
    _ensure_db()
    with _store.lock:
        records = list(_store.data.values())
    records.sort(key=lambda s: s.updated_at, reverse=True)
    return [_to_list_entry(s) for s in records]


@router.get(
    "/{sid}",
    response_model=Scenario,
    response_model_by_alias=True,
)
def get_scenario(sid: str) -> Scenario:
    _ensure_db()
    with _store.lock:
        s = _store.data.get(sid)
    if s is None:
        raise HTTPException(
            status_code=404,
            detail={"reason": "scenario_not_found", "id": sid},
        )
    return _hydrate_if_catalog_reference(s)


@router.put(
    "/{sid}",
    response_model=Scenario,
    response_model_by_alias=True,
)
def update_scenario(sid: str, body: ScenarioUpdate) -> Scenario:
    """Last-write-wins patch. No optimistic concurrency yet.

    Empty body is intentionally a no-op data change + a ``updated_at``
    bump — the UI uses this as a "touch" so the list ordering reflects
    operator activity even without semantic edits.
    """
    _ensure_db()
    with _store.lock:
        current = _store.data.get(sid)
        if current is None:
            raise HTTPException(
                status_code=404,
                detail={"reason": "scenario_not_found", "id": sid},
            )
        # exclude_unset=True means we only see the keys the caller sent.
        # by_alias=False uses snake_case keys (matches Scenario attrs).
        patch = body.model_dump(exclude_unset=True, by_alias=False)
        draft_fields = {
            "vehicle_draft",
            "mission_draft",
            "gnc_draft",
            "sim_draft",
        }
        # J-CAT-LIVE (plan §3.1) — a catalog-reference scenario's drafts are
        # a live projection of the rocket data folder; writing drafts onto it
        # is rejected REGARDLESS of the locked flag (defence in depth — the
        # row must never gain a stored copy that could shadow the catalog).
        if (current.locked or current.kind == "catalog-reference") and any(
            field in patch for field in draft_fields
        ):
            _audit_locked_update_rejection(
                sid,
                [field for field in draft_fields if field in patch],
            )
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "scenario is locked; fork it before editing",
                    "reason": "catalog_reference_locked",
                    "id": sid,
                },
            )
        if "source_vehicle_id" in patch or "source_mission_id" in patch:
            _validate_signed_scenario_sources(
                source_vehicle_id=patch.get(
                    "source_vehicle_id", current.source_vehicle_id
                ),
                source_mission_id=patch.get(
                    "source_mission_id", current.source_mission_id
                ),
            )
        try:
            updated = current.model_copy(update={**patch, "updated_at": _now()})
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=_flatten_validation_error(exc)) from None
    _persist(updated)
    with _store.lock:
        _store.data[sid] = updated
    return updated


@router.delete(
    "/{sid}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_scenario(sid: str) -> None:
    _ensure_db()
    with _store.lock:
        if sid not in _store.data:
            raise HTTPException(
                status_code=404,
                detail={"reason": "scenario_not_found", "id": sid},
            )
    _delete_from_db(sid)
    with _store.lock:
        del _store.data[sid]


# J-NCS.B1 — Template loader endpoint. The operator's `Try ballistic
# baseline` button (B2) calls this to instantiate a fresh scenario from
# a pre-built template. Each load yields a NEW UUID so the operator's
# subsequent edits persist in the right slot (the canonical
# `BALLISTIC_BASELINE_TEMPLATE_ID` stays reserved for the factory).
@router.post(
    "/templates/{template_id}",
    response_model=Scenario,
    response_model_by_alias=True,
    status_code=status.HTTP_201_CREATED,
)
def load_template(template_id: str) -> Scenario:
    """Instantiate a pre-built template scenario.

    Returns a fresh Scenario with `kind: "template"` and a newly-minted
    UUID. The canonical template id stays reserved for the factory — the
    operator's instance gets its own id so subsequent edits land in the
    right slot.

    Rule #13 fail-loud — unknown template ids return HTTP 404 with the
    available list so the wizard can render an actionable error.
    """
    _ensure_db()
    factory = _TEMPLATE_FACTORIES.get(template_id)
    if factory is None:
        raise HTTPException(
            status_code=404,
            detail={
                "message": f"Unknown template: {template_id!r}",
                "reason": "template_not_found",
                "rule": "J-NCS.B1",
                "available_templates": sorted(_TEMPLATE_FACTORIES.keys()),
            },
        )
    template = factory()
    # Re-id so each operator gets their own instance (the canonical
    # `BALLISTIC_BASELINE_TEMPLATE_ID` stays reserved for the factory).
    instance_id = uuid.uuid4().hex
    instance = template.model_copy(update={"id": instance_id})
    return _store_server_scenario(instance)


@router.post(
    "/{sid}/run",
    response_model=ScenarioRunResponse,
    response_model_by_alias=True,
)
def run_scenario(
    sid: str,
    options: Optional[ScenarioRunOptions] = None,
    operation_id: Annotated[
        Optional[str], Header(alias="X-Jihad-Run-Id")
    ] = None,
    operation_group: Annotated[
        Optional[str], Header(alias="X-Jihad-Run-Group")
    ] = None,
    response_profile: Annotated[
        Optional[str], Header(alias="X-Jihad-Response-Profile")
    ] = None,
) -> ScenarioRunResponse:
    """Convenience: dispatch a stored scenario through ``/api/runs``.

    Rule #13 fail-loud: unknown scenarios, incomplete locked catalog
    references, builder validation failures, missing dispatcher wiring, and
    dispatcher failures all return HTTP errors. ``last_run_id`` is updated
    only after the downstream run dispatcher returns successfully.

    @req SR-DSN-SCENARIO-PERSIST-006 Rule #16
    """
    _ensure_db()
    dispatcher = _RUN_DISPATCHER
    if dispatcher is None:
        raise HTTPException(
            status_code=503,
            detail={
                "reason": "scenario_run_dispatcher_unavailable",
                "message": "Scenario run dispatcher has not been registered.",
            },
        )
    with _store.lock:
        s = _store.data.get(sid)
    if s is None:
        raise HTTPException(
            status_code=404,
            detail={"reason": "scenario_not_found", "id": sid},
        )
    # J-CAT-LIVE — run the LIVE catalog projection, never a stored copy.
    # Keep the stored (thin) record for the last_run_id persist below so the
    # hydrated drafts are never written back to the row.
    stored = s
    s = _hydrate_if_catalog_reference(s)
    from . import reference_trajectory, scenario_run_builder

    if options is not None and options.mission_id is not None:
        gnc_mode = _draft_get(s.gnc_draft, "gncMode", "gnc_mode")
        if s.kind != "catalog-reference" or not s.locked or gnc_mode != "fused-reserve":
            raise HTTPException(
                status_code=422,
                detail={
                    "reason": "scenario_mission_reference_not_applicable",
                    "id": sid,
                    "message": (
                        "A Mission-adopted reference may override only a "
                        "locked catalog-reference fused-reserve replay."
                    ),
                },
            )
        try:
            gnc_draft = dict(s.gnc_draft)
            existing_frg_params = _draft_get(
                gnc_draft,
                "frgParams",
                "frg_params",
            )
            gnc_draft.update(
                reference_trajectory.build_mission_runtime_reference_patch(
                    mission_id=options.mission_id,
                    preset=str(s.source_rocket_id or ""),
                    existing_frg_params=existing_frg_params,
                )
            )
            s = s.model_copy(update={"gnc_draft": gnc_draft}, deep=True)
        except (
            reference_trajectory.ReferenceTrajectoryInvalid,
            reference_trajectory.ReferenceTrajectoryNotFound,
            ValueError,
        ) as exc:
            raise HTTPException(
                status_code=422,
                detail={
                    "reason": "scenario_mission_reference_invalid",
                    "id": sid,
                    "mission_id": options.mission_id,
                    "message": str(exc),
                },
            ) from exc

    req = scenario_run_builder.build_run_request(s)
    if options is not None and (
        options.round_earth_gravity_model is not None
    ):
        # Revalidate the complete request so an ECEF-only law can never be
        # combined with flat_ned through this replay seam (Rule #13/#84).
        try:
            override = req.model_dump(mode="python")
            # RunRequest derives target_pose from an authoritative geodetic
            # target during validation and keeps both on the validated model
            # for execution/result provenance. On revalidation, however, the
            # derived pose must not masquerade as a second authored input.
            # Clear it so the same validator deterministically derives it
            # again from target_geodetic under the unchanged launch origin.
            if override.get("target_geodetic") is not None:
                override["target_pose"] = None
            if options.round_earth_gravity_model is not None:
                override["round_earth_gravity_model"] = (
                    options.round_earth_gravity_model
                )
            req = type(req).model_validate(override)
        except ValidationError as exc:
            raise HTTPException(
                status_code=422,
                detail={
                    "reason": "scenario_run_options_invalid",
                    "id": sid,
                    "errors": exc.errors(include_context=False),
                },
            ) from exc
    try:
        if (
            operation_id is None
            and operation_group is None
            and response_profile is None
        ):
            # Preserve the one-argument dispatcher seam used by unit tests and
            # non-HTTP internal callers.
            run_response = dispatcher(req)
        else:
            run_response = dispatcher(
                req,
                operation_id=operation_id,
                operation_group=operation_group,
                response_profile=response_profile,
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail={
                "reason": "scenario_run_dispatch_failed",
                "id": sid,
                "exception": type(exc).__name__,
                "message": str(exc),
            },
        ) from exc

    run_id = _extract_run_id(run_response)
    updated = stored.model_copy(
        update={"last_run_id": run_id, "updated_at": _now()})
    _persist(updated)
    with _store.lock:
        _store.data[updated.id] = updated
    return ScenarioRunResponse(
        scenario_id=updated.id,
        status="dispatched",
        deferred_to=None,
        run_id=run_id,
        run_response=_serialize_run_response(run_response),
    )


def _extract_run_id(run_response: Any) -> str:
    if isinstance(run_response, dict):
        for key in ("run_id", "id", "request_hash"):
            value = run_response.get(key)
            if isinstance(value, str) and value:
                return value
        snapshot = run_response.get("run_snapshot")
        if isinstance(snapshot, dict):
            value = snapshot.get("request_hash")
            if isinstance(value, str) and value:
                return value

    for attr in ("run_id", "id", "request_hash"):
        value = getattr(run_response, attr, None)
        if isinstance(value, str) and value:
            return value
    snapshot = getattr(run_response, "run_snapshot", None)
    value = getattr(snapshot, "request_hash", None)
    if isinstance(value, str) and value:
        return value
    if isinstance(snapshot, dict):
        value = snapshot.get("request_hash")
        if isinstance(value, str) and value:
            return value
    return f"scenario-run-{uuid.uuid4().hex}"


def _serialize_run_response(run_response: Any) -> Optional[Dict[str, Any]]:
    """JSON-safe copy of the dispatcher result for Compare consumers."""
    if run_response is None:
        return None
    if isinstance(run_response, dict):
        data = jsonable_encoder(run_response)
        return data if isinstance(data, dict) else None
    dump = getattr(run_response, "model_dump", None)
    if callable(dump):
        data = dump(by_alias=True, mode="json")
        return data if isinstance(data, dict) else None
    attrs: Dict[str, Any] = {}
    for key in ("run_id", "id", "request_hash"):
        value = getattr(run_response, key, None)
        if isinstance(value, (str, int, float, bool)) or value is None:
            attrs[key] = value
    return attrs or None
