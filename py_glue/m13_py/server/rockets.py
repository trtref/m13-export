"""Phase 11 J-11.4.3 — Rockets registry endpoints (Session 2 SSOT migration).

Backend-First server-side façade for the 24 rocket models that live under
``web/public/data/rocket_models/`` — the **Single Source of Truth** (SSOT)
for every rocket spec consumed by the API, the Vue UI, and the C++ fleet
runner. The loader was migrated to the SSOT in Session 2 of the Rocket Data
SSOT migration; Session 4 (2026-05-19) deleted the legacy mirror trees so
the SSOT is now the only on-disk source (see
``docs/system/ROCKET_DATA_SSOT_PLAN.md`` §5).

Endpoints (router prefix ``/api/rockets``)
------------------------------------------

* ``GET  /api/rockets``                                  — concise summaries
* ``GET  /api/rockets/{id}``                             — single summary
* ``GET  /api/rockets/{id}/properties``                  — full mass + dims
* ``GET  /api/rockets/{id}/thrust-curve?stage={name}``   — points + impulse

The four loaders (``_discover``, ``_load_yaml``, ``_load_thrust_curve``,
``_list_stages``) are deliberately inlined here. They mirror the algorithms
in ``tools/regenerate_rocket_json.py``; if either drifts the fleet golden
parity test will catch it. When a future refactor consolidates them, move
the shared half to ``py_glue/m13_py/server/_rocket_loader.py``.

@req SR-DATA-001
@req SR-UX-050
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import logging
import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Literal, Optional, Tuple

import yaml
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from m13_py.csv_table import read_csv_path

from ._audience import audience  # J-UI-REACH-PH2.4 Rule #47 audience tags
from . import _csv_envelope  # J-R-CSV-ENV Rule #32 + Rule #13 CSV envelope
from .vehicle_taxonomy_generated import FAMILY_LAUNCHERS  # J-R7.63 Rule #18
from ._mass_semantics import normalize_stage_mass_semantics, resolve_full_cg_x
from .schemas import (
    FrgCausalControlProfileWire,
    FrgSaturationWire,
    FrgStageMachineWire,
    FrgTerminalWire,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Filesystem layout — repo root resolved without hardcoding any absolute path.
# parents[3] climbs from ``server/rockets.py`` → ``m13_py/`` → ``py_glue/``
# → repo root. The base directory is the canonical SSOT for every rocket
# spec consumed by the API, the Vue UI, and the C++ fleet runner.
# ---------------------------------------------------------------------------

_REPO_ROOT = Path(__file__).resolve().parents[3]

# Canonical SSOT for rocket data (Session 2 of the Rocket Data SSOT migration,
# 2026-05-19). Every rocket lives under
# ``web/public/data/rocket_models/<id>/rocket_properties.yaml`` (UniversalSpec
# v2) with optional ``stages/<stage_id>/`` subtrees for multi-stage rockets.
# Migrated from the legacy rocket/fleet trees (deleted in Session 4).
# There is no fallback by design — the SSOT is the only consumer surface.
_CANONICAL_ROCKET_BASE = _REPO_ROOT / "web" / "public" / "data" / "rocket_models"
_DEFAULT_ROCKET_BASE = _CANONICAL_ROCKET_BASE

# Folder names that are *not* rocket directories even when present alongside them.
# ``_schema/`` carries ``universal_spec_v2.json`` for runtime validation; any
# other underscore-prefixed folder is also reserved for non-rocket assets.
_BASE_EXCLUDES: frozenset[str] = frozenset({"atmosphere", "_schema"})


# ---------------------------------------------------------------------------
# Pydantic schemas (Pydantic 2)
# ---------------------------------------------------------------------------

RocketKind = Literal["single_stage", "multi_stage"]


class RocketSummary(BaseModel):
    id: str
    display_name: str
    kind: RocketKind
    stages: List[str]                 # e.g. ["main"] or ["stage1", "warhead"]
    mass_dry_kg: float
    length_m: float


class MassProperties(BaseModel):
    mass_dry_kg: float
    mass_propellant_kg: float
    cg_x_m: float                     # axial CG — first component of cg_dry_body_m
    inertia_dry: List[float] = Field(..., min_length=3, max_length=3)
    inertia_full: List[float] = Field(..., min_length=3, max_length=3)


class Dimensions(BaseModel):
    length_m: float
    diameter_m: float
    nose_length_m: Optional[float] = None
    fin_count: Optional[int] = None


class CatalogCompleteness(BaseModel):
    """J-CAT-LIVE (ROCKET_CATALOG_LIVE_SCENARIO_PLAN §3.3.1) — direct-run
    readiness for the locked catalog-reference flow. ``ok`` is the gate the
    library uses to enable/disable "Simulate as-is"; ``gaps`` lists the
    missing catalog inputs so the UI can show WHY a rocket is not yet
    default-runnable. Plain snake-free single-word fields cross the wire
    verbatim (mirrors scenarios.CatalogCompleteness)."""

    ok: bool
    gaps: List[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# v2 UniversalSpec optional blocks (Session 2 SSOT migration). Every field
# is optional — the loader populates them from the promoted v2 manifests in
# ``web/public/data/rocket_models/`` when present, and leaves them absent
# for legacy fleet rockets so the schema stays backward-compatible with
# every pre-Session-2 caller.
# ---------------------------------------------------------------------------

class LaunchSpec(BaseModel):
    """v2 / v2.1 ``launch`` block — how/where the rocket is launched from.

    J-R7.21.14 added the ``launcher_type`` (10-archetype enum) and
    ``launcher_config`` (per-archetype config bag) fields introduced by
    the v2.1 schema. v2.0 documents still validate cleanly because both
    new fields are optional. The 10-archetype enum mirrors
    :data:`schema_loader.LAUNCHER_ARCHETYPES` and the runtime registry
    in ``core_cpp/src/sim/launchers/launcher_registrations.cpp``.
    """
    mode: Optional[str] = None        # "air" | "ground" | "sea"
    altitude_m: Optional[float] = None
    carrier_speed_mps: Optional[float] = None
    # J-R7.21.14 — v2.1 launcher taxonomy.
    launcher_type: Optional[
        Literal[
            "free_body",
            "rail",
            "tube",
            "soft_tube",
            "canister_vls",
            "silo",
            "tel",
            "tower",
            "aircraft_pylon",
            "aircraft_rail",
        ]
    ] = None
    launcher_config: Optional[Dict[str, object]] = None


class SeekerSpec(BaseModel):
    """v2 ``seekers[]`` entry — one terminal-homing seeker per element."""
    kind: Optional[str] = None        # "rf_active" | "ir" | "laser" | …
    fov_half_angle_deg: Optional[float] = None
    lock_range_m: Optional[float] = None
    bearing_noise_rad: Optional[float] = None


class CapabilitiesSpec(BaseModel):
    """v2 ``capabilities`` block — GNC backends the rocket supports.

    Mirrors the structure used by the wizard's Stage-3 backend picker so the
    UI can show grayed-out options when an algorithm is not in the rocket's
    capability list.
    """
    guidance: List[str] = Field(default_factory=list)
    control: List[str] = Field(default_factory=list)
    navigation: List[str] = Field(default_factory=list)
    allocation: List[str] = Field(default_factory=list)


class EnvelopeSpec(BaseModel):
    """v2 ``envelope`` block — operational envelope (range/speed/CEP/etc.)."""
    range_min_km: Optional[float] = None
    range_max_km: Optional[float] = None
    speed_max_mach: Optional[float] = None
    typical_engagement_km: Optional[float] = None
    cep_m: Optional[float] = None
    apogee_typical_km: Optional[float] = None
    apogee_max_km: Optional[float] = None
    range_typical_km: Optional[float] = None
    burn_time_s: Optional[float] = None
    typical_target_g: Optional[float] = None
    reference_source: Optional[str] = None


class ValidationSpec(BaseModel):
    """v2 ``validation`` block — published CEP / reference source provenance.

    Used by the Stage-4 verification panel to show how close the simulator's
    CEP matches the published spec. ``reference_confidence`` is a free-form
    qualitative tag (``"spec_sheet"`` | ``"flight_test"`` | …).
    """
    reference_cep_m: Optional[float] = None
    reference_cep_range_km: Optional[float] = None
    reference_source: Optional[str] = None
    reference_confidence: Optional[str] = None


class WingSetSpec(BaseModel):
    """WING_LIFTING_SURFACE_MODELING_PLAN.md — fixed lifting surface (a WING).

    Exposed on ``GET /api/rockets/{id}/properties`` from the catalog
    ``geometry.wing_set`` so the wizard can show / preload a cloned rocket's
    wing. Pure snake_case crosses the wire verbatim and mirrors the TS
    ``WingSetSpec`` interface + ``jihad::design::WingSetGeom`` (Rule #14 parity).
    """
    count: int = 2
    root_chord_m: float = 0.0
    tip_chord_m: float = 0.0
    span_m: float = 0.0
    sweep_deg: float = 0.0
    position_from_nose_m: float = 0.0
    incidence_deg: float = 0.0
    aero_active: bool = True


class StabilitySpec(BaseModel):
    """Aero-table-derived static stability from ``rocket_properties.yaml``."""
    derived: bool = False
    derived_by: Optional[str] = None
    method: Optional[str] = None
    source: Optional[str] = None
    aero_coeffs_csv: Optional[str] = None
    moment_reference_semantics: Optional[str] = None
    moment_reference_point_m: Optional[float] = None
    mach_min: Optional[float] = None
    mach_max: Optional[float] = None
    critical_mach: Optional[float] = None
    critical_loading: Optional[str] = None
    cn_alpha_per_rad: Optional[float] = None
    cm_alpha_reference_per_rad: Optional[float] = None
    x_cp_m_from_nose: Optional[float] = None
    x_cg_full_m_from_nose: Optional[float] = None
    x_cg_dry_m_from_nose: Optional[float] = None
    static_margin_full_calibers: Optional[float] = None
    static_margin_dry_calibers: Optional[float] = None
    static_margin_calibers: Optional[float] = None
    classification: Optional[str] = None        # stable | marginal | unstable
    response_type: Optional[str] = None         # minimum_phase | non_minimum_phase


class FrgGainSpec(BaseModel):
    """One Fused Reserve GNC gain channel as a rational num(q̄)/den(q̄).

    Coefficients are ASCENDING power. The catalog authors either a plain number
    (⇒ k/q̄ ⇒ num=[k], den=[0,1]) or a {num, den} dict; both are normalized to
    this shape so the wizard renders one consistent form + the K(q̄) preview
    (Rule #113 catalog→UI reach; Rule #23 mirrors fused_reserve_loader).
    """
    num: List[float] = Field(default_factory=list)
    den: List[float] = Field(default_factory=list)


class FrgPhaseGainsSpec(BaseModel):
    """One FRG phase page (boost_1 … terminal). ``form`` is the authored kind:
    ``none`` (neutral / no control), ``q_norm_scalar`` (k/q̄), or ``q_rational``
    (v4-exact num/den per channel). Absent channels are ``None`` ⇒ zero gain.
    """
    form: str = "none"
    k_att: Optional[FrgGainSpec] = None
    k_rate: Optional[FrgGainSpec] = None
    k_int: Optional[FrgGainSpec] = None
    k_roll: Optional[FrgGainSpec] = None
    q_floor_pa: float = 1.0


class FrgGainScheduleSpec(BaseModel):
    """Fused Reserve GNC per-phase gain schedule (from ``frg_gain_schedule``).

    Consumed by the fused-reserve RUN path (fused_reserve_loader →
    FusedReserveConfig → direct fins). Exposed on ``GET /api/rockets/{id}/
    properties`` so the operator can SEE + (later) tune the per-phase three-loop
    gains and their q-division forms — the same derive/expose pattern as
    ``stability`` / ``recommended_gnc`` (Rule #113). ``None`` ⇒ the catalog
    carries no fused-reserve schedule (an honest gap, Rule #38).
    """
    authored_by: Optional[str] = None
    notes: Optional[str] = None
    phases: Dict[str, FrgPhaseGainsSpec] = Field(default_factory=dict)


class MissionEnvelopeSpec(BaseModel):
    """Derived mission envelope (from rocket_properties.yaml::mission_envelope).

    Written by ``tools/compute_rocket_mission_envelope.py`` — the EMPIRICAL
    reach measured by flying the rocket's own physics (ballistic loft sweep, or
    for a T/W < 1 / unpowered weapon the air-launch glide/cruise 6-DOF). The
    wizard reads it to (a) filter the Stage-2 mission type to the rocket's
    achievable regimes (J-AIR.6.1) and (b) show the air-launch envelope so the
    operator is not told "out of envelope" against a stale reference (J-AIR.6.2).
    All scalars are ``None`` for a status the tool could not measure (Rule #38 —
    an honest gap, never a fabricated reach). Snake_case crosses the wire verbatim
    and mirrors the ``MissionEnvelopeSpec`` TS interface (Rule #14 parity).
    """
    status: Optional[str] = None                # derived | air_launch_required | blocked
    allowed_regimes: List[str] = Field(default_factory=list)
    launch_modes: List[str] = Field(default_factory=list)
    air_launch_regime: Optional[str] = None     # glide | cruise | loiter
    air_launch_guidance: Optional[str] = None   # glide | cruise (runtime law)
    max_range_m: Optional[float] = None
    # ``max_range_m`` is historically named but may be only the farthest point
    # observed in a finite sweep. Only ``validated_upper_bound`` authorises an
    # in/out feasibility verdict; empirical sweeps remain useful benchmarks.
    # Read-side catalog projection stays permissive: an unknown future value
    # is exposed but cannot pass the exact validated-upper-bound consumer gate.
    range_limit_kind: Optional[str] = None
    range_basis: Optional[str] = None
    max_altitude_m: Optional[float] = None
    release_altitude_m: Optional[float] = None
    release_speed_mps: Optional[float] = None
    thrust_to_weight: Optional[float] = None
    # J-ENV-MSIS Phase 5F — the empirical-atmosphere climatology the envelope
    # was measured through (Rule #88 disclosure proximity: the wizard shows it
    # beside the reach numbers). None on pre-algorithm-v2 blocks — an honest
    # "measured under the legacy ISA table", never a fabricated id (Rule #36).
    atmosphere_profile_id: Optional[str] = None


class RecommendedGncGuidanceSegment(BaseModel):
    """One segment of the derived recommended guidance PROGRAM (J-GNC session 6).

    Mirrors the run-wire ``GuidancePhaseSpec`` (``law_id`` / ``guard`` /
    ``guard_value``) and the TS ``RecommendedGncGuidance.program[]`` entry.
    Plain snake_case — crosses the wire verbatim (Rule #14). Parsed
    PERMISSIVELY here (``guard`` is a free ``Optional[str]``, not the
    run-wire ``Literal``): the catalog GET surface must never 500 on a
    half-written / hand-edited YAML (Rule #38). The run wire's
    ``GuidancePhaseSpec`` is the strict validator — this is the read-side
    projection of an ALREADY-verified campaign result.
    """
    law_id: Optional[str] = None
    guard: Optional[str] = None
    guard_value: Optional[float] = None
    reference_epoch: Optional[str] = None
    preactivation_policy: Optional[str] = None
    reset_policy: Optional[str] = None
    guard_dwell_s: Optional[float] = None
    handoff_type: Optional[str] = None
    handoff_duration_s: Optional[float] = None
    handoff_slew_rate_mps3: Optional[float] = None


class RecommendedGncGuidance(BaseModel):
    """Derived recommended guidance for the verified stack (J-GNC).

    The canonical sequencing path is ``program`` — an ordered list of
    ``{law_id, guard, guard_value}`` segments forming the guidance state
    machine the run wire (``RunRequest.guidance_program``) + the frontend
    consume (J-GNC session 6). The legacy ``boost`` / ``coast`` / ``terminal``
    per-phase ids are RETAINED (Optional, default ``None``) for backward
    compatibility with catalog YAMLs written before the program migration;
    a freshly-regenerated block leaves them ``None`` and carries ``program``.
    Plain snake_case fields — they cross the wire verbatim and mirror the
    ``RecommendedGncGuidance`` TS interface in ``web/src/types/gnc.ts``
    (Rule #14 parity).
    """
    boost: Optional[str] = None
    coast: Optional[str] = None
    terminal: Optional[str] = None
    program: Optional[List[RecommendedGncGuidanceSegment]] = None


class RecommendedGncEngagement(BaseModel):
    """Engagement geometry the recommended stack was verified against.

    The Phase-1 campaign records the launch attitude + target NED + success
    radius the design passed C1-C7 with, so the wizard can preload a
    known-good engagement when the rocket is cloned (Rule #41 — the verified
    launch pitch hands off to the boost pitch-program).
    """
    launch_pitch_deg: Optional[float] = None
    target_ned: List[float] = Field(default_factory=list)   # [N, E, D] metres
    success_radius_m: Optional[float] = None


class RecommendedGncAcceptance(BaseModel):
    """Phase-1 acceptance summary for the recommended stack (Rule #17/#19).

    ``intercept`` is the overall verdict; the margins are the Jackson §VII
    robustness numbers. A metric the campaign could not compute is ``None``
    (a documented limit per Rule #38), never a fabricated value (Rule #36).

    F-7 closure (J-F7.ACCEPTANCE-MISS-RENAME, 2026-06-05): the achieved
    miss is published as ``miss_m`` (matches the sibling
    ``recommended_mission.acceptance.miss_m`` projection — both consume
    the same source ``GNC_STATUS_MAP.json::C1_intercept.min_range_m``
    closest-approach scalar). Pre-F-7 the same field was named
    ``min_range_m`` here, which implied a vehicle's minimum-range
    capability envelope (engagement-mechanics term) rather than the
    achieved closest-approach miss in a single C1 acceptance test. The
    rename closes a Rule #54 (KPI industry-standard formula) misleading-
    name gap — the field name now mirrors what the wizard's review card
    displays.
    """
    intercept: Optional[Literal["pass", "partial", "fail"]] = None
    miss_m: Optional[float] = None              # F-7: was `min_range_m`
    gain_margin_db: Optional[float] = None
    phase_margin_deg: Optional[float] = None
    note: Optional[str] = None


class GainTableDesignParams(BaseModel):
    """J-GS.2.1 — design parameters used to generate a per-rocket gain table.

    Captures the Q/R / loop-shaping knobs the batch design tool (J-GS.1.4 +
    J-GS.1.5 ``tools/build_gain_schedule.py``) consumed when it solved each
    anchor point in the (Mach × altitude) grid. The wizard / regenerate
    endpoint reads this block to reproduce the same schedule deterministically
    (Rule #20) — same inputs + same seeds ⇒ same gain table bit-identical.

    Free-form per controller kind (every field optional, additive Rule #24):

      * LQR          : ``q_attitude`` + ``q_rate`` + ``r_scale`` + ``dt`` +
                       ``include_aero_stiffness`` + ``delta_max_deg``
      * three-loop   : ``zeta_inner`` + ``loop_gain`` + ``split_ratio`` +
                       ``delta_max_deg``
      * h-infinity   : ``q_attitude`` + ``q_rate`` + ``r_scale`` + ``rho`` +
                       ``dt`` + ``delta_max_deg``

    snake_case crosses the wire verbatim and mirrors the ``GainTableDesignParams``
    TS interface in ``web/src/types/gnc.ts`` field-for-field (Rule #14 parity).

    J-UI-REACH-PH2.4 — every field on this model is operator-tunable. It is
    the persisted-sidecar mirror of ``GainTableRegenerateRequest`` (Rule #14
    parity) — the Page 3.4b "Provenance" footer surfaces these values
    read-only on the heatmap, and the Regenerate modal re-authors them on
    POST. Tag parity across the two models keeps the audience contract
    intact.
    """
    # LQR + H-infinity quadratic weights.
    q_attitude: Optional[float] = Field(
        None,
        description="LQR / H∞ state weight on δθ (Bryson §17). Mirrors GainTableRegenerateRequest.q_attitude.",
        **audience("operator"),
    )
    q_rate: Optional[float] = Field(
        None,
        description="LQR / H∞ state weight on ω. Mirrors GainTableRegenerateRequest.q_rate.",
        **audience("operator"),
    )
    r_scale: Optional[float] = Field(
        None,
        description="LQR / H∞ actuator weight scaling R = r_scale · I₃. Mirrors GainTableRegenerateRequest.r_scale.",
        **audience("operator"),
    )
    dt: Optional[float] = Field(
        None,
        description="Discretisation step (s) for the per-anchor DARE solve. Mirrors GainTableRegenerateRequest.dt.",
        **audience("operator"),
    )
    # three-loop shaping knobs.
    zeta_inner: Optional[float] = Field(
        None,
        description="three-loop inner-loop damping ratio target. Mirrors GainTableRegenerateRequest.zeta_inner.",
        **audience("operator"),
    )
    loop_gain: Optional[float] = Field(
        None,
        description="three-loop outer-loop crossover gain (rad/s). Mirrors GainTableRegenerateRequest.loop_gain.",
        **audience("operator"),
    )
    split_ratio: Optional[float] = Field(
        None,
        description="three-loop inner/outer crossover separation. Mirrors GainTableRegenerateRequest.split_ratio.",
        **audience("operator"),
    )
    # H-infinity mixed-sensitivity weighting.
    rho: Optional[float] = Field(
        None,
        description="H∞ mixed-sensitivity tracking-vs-disturbance trade-off. Mirrors GainTableRegenerateRequest.rho.",
        **audience("operator"),
    )
    # Sliding-mode-control knobs (J-R-CTRL-1-WIRE-smc).
    lambda_surface: Optional[float] = Field(
        None,
        description="SMC sliding-manifold slope λ (1/s). Mirrors GainTableRegenerateRequest.lambda_surface.",
        **audience("operator"),
    )
    k_frac: Optional[float] = Field(
        None,
        description="SMC robust gain K as a fraction of moment authority. Mirrors GainTableRegenerateRequest.k_frac.",
        **audience("operator"),
    )
    eta_frac: Optional[float] = Field(
        None,
        description="SMC reaching-law gain η as a fraction of pitch moment authority. Mirrors GainTableRegenerateRequest.eta_frac.",
        **audience("operator"),
    )
    phi: Optional[float] = Field(
        None,
        description="SMC boundary-layer thickness Φ (anti-chatter). Mirrors GainTableRegenerateRequest.phi.",
        **audience("operator"),
    )
    # Shared actuator-saturation envelope (deg).
    delta_max_deg: Optional[float] = Field(
        None,
        description="Actuator saturation envelope (deg). Mirrors GainTableRegenerateRequest.delta_max_deg.",
        **audience("operator"),
    )
    # LQR aero-coupling toggle (Bryson §17).
    include_aero_stiffness: Optional[bool] = Field(
        None,
        description="LQR Bryson §17 aero-coupling toggle. Mirrors GainTableRegenerateRequest.include_aero_stiffness.",
        **audience("operator"),
    )


class GainTableRef(BaseModel):
    """J-GS.2.1 — manifest + provenance for a per-rocket gain table.

    Refers to the binary table on disk at
    ``web/public/data/rocket_models/<rocket_id>/gain_table.bin`` (with an
    optional JSON sidecar at ``gain_table.json``). The K / P matrices
    themselves are NOT inlined here — at ~448 B per (Mach, altitude) anchor
    a 5×4 LQR grid is already ~9 KB and the catalog manifest must stay
    cheap to fetch. Callers download the binary or JSON separately via
    ``GET /api/rockets/{id}/gain-table[.bin]`` (J-GS.2.3).

    Rule #18 (derive-cache-verify, mirrors ``stability``): the block is
    machine-written by ``tools/build_gain_schedule.py`` from the rocket's
    own aero CSVs; ``derived: true`` + ``derived_at`` + ``derived_by`` +
    ``derived_from`` are the audit trail a reviewer / parity gate uses to
    detect a hand-edit (drift = ``check_gain_table_derived.py`` blocker).

    Rule #38 (honesty): both ``success_count`` and ``failure_count`` are
    surfaced — when an anchor's design fails (DARE non-convergence, aero
    grid hole) the schedule still ships, but the failure is COUNTED, not
    hidden, so the wizard / Verify stage can warn the operator.

    snake_case crosses the wire verbatim and mirrors the ``GainTableRef``
    TS interface in ``web/src/types/gnc.ts`` field-for-field (Rule #14
    cross-language schema parity).
    """
    # Format version — bumped on every schema-incompatible change (Rule #24).
    schema_version: int = 1
    # Which scheduler / controller this table feeds.
    # "lqr" | "three-loop" | "three-loop-q-normalised" | "h-infinity"
    # `three-loop-q-normalised` is the q-INVARIANT sibling of `three-loop`
    # (J-GS.QNORM.B Python wrapper + C CLI flag + D autopilot wire-up + E
    # per-rocket migration). On-disk binary discriminator is JTLQ vs JTLS.
    controller_kind: str
    # Path to the binary, RELATIVE to the rocket folder
    # (``web/public/data/rocket_models/<rocket_id>/<path>``).
    path: str
    # Optional companion JSON sidecar (same data, human-readable).
    json_sidecar_path: Optional[str] = None
    # Anchor grid axes — sorted ascending so bilinear interp is well-defined.
    mach_axis: List[float] = Field(default_factory=list)
    altitude_axis_m: List[float] = Field(default_factory=list)
    # Redundant counts (= len(mach_axis) / len(altitude_axis_m) /
    # mach_count*altitude_count). Carried explicitly because the binary
    # header at rest carries them too and the parity gate cross-checks.
    mach_count: int = 0
    altitude_count: int = 0
    anchor_count: int = 0
    # Honest design outcome counters (Rule #38) — sum to anchor_count.
    success_count: int = 0
    failure_count: int = 0
    # Runtime default when the run wire omits ``gain_schedule_enabled``.
    # ``None``/``auto`` preserves legacy auto-install, ``static`` keeps the
    # schedule inspectable while the reference flies the verified static gains.
    runtime_default: Optional[Literal["auto", "schedule", "static"]] = None
    runtime_default_reason: Optional[str] = None
    # Q/R / loop-shape weights the batch design solved with (Rule #20 reproducibility).
    design_params: Optional[GainTableDesignParams] = None
    # SHA-256 of the binary content — the cross-format parity anchor
    # (`check_gain_table_parity.py`, Rule #14: JSON sidecar ↔ binary ↔ manifest).
    sha256: Optional[str] = None
    # Derive-cache-verify provenance (Rule #18, mirrors ``StabilitySpec.derived``).
    derived: bool = False
    derived_at: Optional[str] = None            # ISO-8601 with explicit "Z" suffix
    derived_by: Optional[str] = None            # tool that wrote, e.g. "tools/build_gain_schedule.py"
    derived_from: List[str] = Field(default_factory=list)  # source aero CSV paths


class RecommendedGncNavigationTuning(BaseModel):
    """J-CAT-NAV-TUNING (2026-06-12) — verified EKF/UKF/CKF tuning that
    paired with the recommended ``navigation`` backend during the campaign.

    Founding incident: ``recommended_gnc.navigation: ekf15`` declared the
    backend id but recorded NO tuning. The locked Qabthah1 catalog reference
    therefore promised ``miss_m=2.82`` while letting every replay fall back
    to the C++ canonical defaults (``Page32Navigation.vue`` /
    ``GncNavigationCard.vue``: ``DEFAULT_EKF_Q_DIAG = [0.05, 0.005, 1e-4,
    1e-6]``, ``DEFAULT_EKF_R_DIAG = [4.0, 0.04, 1.0]``). If those defaults
    ever shift (re-tuning, datasheet revision, schema-bump pre-fill change),
    every "locked" reference silently changes its trajectory — Rule #18
    source-of-truth divergence between the acceptance verdict and the
    runtime configuration. Rule #20 bit-exactness applies equally to
    omitted-defaulted fields, so the catalog must record the exact diagonal
    and every aiding/FDIR scalar that produced its acceptance numbers.

    Layout mirrors the EKF fields in ``schemas.NavigationParams`` (the
    run-wire surface, NOT the persist-side
    ``NavigationConfig.q``/``r`` Rule #83 design reference):

      * ekf15/ukf15/ckf15 → 4 Q entries
        ``[accel_noise_density, gyro_noise_density,
           accel_bias_random_walk, gyro_bias_random_walk]``
      * ekf22 → 7 Q entries (above + mag_earth/mag_bias/baro_bias rw)
      * ekf15/ukf15/ckf15 → 3 R entries
        ``[gps_pos_var, gps_vel_var, baro_var]``
      * ekf22 → 4 R entries (above + mag_var)

    Mirrors the ``RecommendedGncNavigationTuning`` TS interface in
    ``web/src/types/gnc.ts`` field-for-field (Rule #14 cross-language).
    """
    ekf_q_diag: Optional[List[float]] = None  # 4 (ekf15) or 7 (ekf22)
    ekf_r_diag: Optional[List[float]] = None  # 3 (ekf15) or 4 (ekf22)
    ekf15_cov_floor_att_rad: Optional[float] = Field(None, gt=0.0, le=0.5)
    ekf15_cov_floor_gyro_bias_rad_s: Optional[float] = Field(None, gt=0.0, le=1.0)
    ekf15_cov_floor_accel_bias_m_s2: Optional[float] = Field(None, gt=0.0, le=5.0)
    ekf15_velocity_attitude_aoa_tol_rad: Optional[float] = Field(None, ge=0.0, le=0.26)
    ekf15_velocity_attitude_min_speed_m_s: Optional[float] = Field(None, ge=5.0, le=100.0)
    ekf15_gravity_leveling_accel_tol_m_s2: Optional[float] = Field(None, ge=0.0, le=5.0)
    ekf15_gravity_leveling_sigma_m_s2: Optional[float] = Field(None, gt=0.0, le=5.0)
    ekf15_reacquire_att_sigma_rad: Optional[float] = Field(None, ge=0.0, le=1.5)
    ekf15_reacquire_gyro_bias_sigma_rad_s: Optional[float] = Field(None, ge=0.0, le=0.5)
    ekf15_reacquire_rejection_accum_threshold: Optional[float] = Field(
        None, ge=1.0, le=200.0,
    )
    ekf15_reacquire_rejection_decay: Optional[float] = Field(None, ge=0.0, lt=1.0)


class RecommendedGncGuidanceTuning(BaseModel):
    """Catalog-pinned guidance scalars that affect the verified trajectory.

    Mirrors ``schemas.GuidanceParams`` / the Stage-3 ``GuidanceSpec`` scalar
    tuning surface. These values are performance inputs, not cosmetic UI
    defaults: changing them can alter miss distance, actuator saturation, and
    closed-loop lag. Keeping them in ``recommended_gnc.guidance_tuning`` lets a
    locked catalog reference replay the same guidance setup that produced its
    acceptance verdict instead of falling through to mutable server/UI defaults
    (Rule #36 + Rule #98 + Rule #99).
    """
    pn_gain: Optional[float] = Field(None, gt=2.0, le=10.0)
    accel_cmd_max: Optional[float] = Field(None, gt=0.0, le=500.0)
    los_rate_filter_cutoff_hz: Optional[float] = Field(None, ge=0.0, le=500.0)
    optimal_pn_n_prime: Optional[float] = Field(None, ge=2.0, le=10.0)
    # J-QABTHAH1-CRUISE-ALT (2026-07-03) — cruise-law altitude target (m AGL).
    # Envelope mirrors schemas.GuidanceParams.cruise_altitude_m. When absent,
    # the cruise / glide laws run at the C++ default (0 m ⇒ no altitude hold
    # ⇒ effectively ballistic), which is why omitting it from the wizard
    # composer produced a ballistic trajectory on rockets that authored it
    # in the catalog (Rule #55 wire-helper completeness).
    cruise_altitude_m: Optional[float] = Field(None, ge=0.0, le=30000.0)
    # J-M130-FIX2 (2026-07-03) — boost-phase climb / hold altitude (m MSL) for
    # BoostAltHoldGuidance (M130 _altitude_autopilot mirror). Envelope mirrors
    # schemas.GuidanceParams.boost_alt_hold_altitude_m.
    boost_alt_hold_altitude_m: Optional[float] = Field(None, ge=0.0, le=60000.0)
    # J-M130-FIX3 (2026-07-03) — biased-PN impact-angle constraint (deg,
    # negative = diving terminal) + bias-decay time constant (s). Envelopes
    # mirror schemas.GuidanceParams.{impact_angle_deg,tau_bias_s}. Without
    # these in the catalog type the projection dropped them (catalog τ / θ_imp
    # collapsed to C++ defaults — the founding wire gap, Rule #14 + Rule #55).
    impact_angle_deg: Optional[float] = Field(None, ge=-90.0, le=90.0)
    tau_bias_s: Optional[float] = Field(None, gt=0.0, le=120.0)
    # J-QABTHAH1-RADIAL-P90 (2026-08-01) — attitude realization of the
    # pn-biased acceleration command. These are executable trajectory inputs
    # whenever pid-cascade selects the law's attitude alternative; omitting
    # them from this catalog type silently collapsed authored values to the
    # mutable C++ defaults (Rule #55/#98/#99).
    pn_biased_k_att_rad_per_mps2: Optional[float] = Field(
        None, ge=0.0, le=1.0
    )
    pn_biased_att_bias_limit_rad: Optional[float] = Field(
        None, ge=0.0, le=1.57
    )
    # J-BOOST-ALT-HOLD-CASCADE-ROUTE (2026-07-04) — BoostAltHoldGuidance output
    # routing. False/absent ⇒ cascade path (airframe gains stay in the control
    # layer, Rule #18); True ⇒ M130 direct-fin literal (catalog opt-in).
    boost_alt_hold_direct_fin_output: Optional[bool] = Field(None)
    # J-QABTHAH1-BOOSTPID-WIRE (2026-07-09) — the boost-alt-hold PID gains +
    # output-saturation limit. The Qabthah1 acceptance record credits kp=0.20 +
    # cmd_limit=5° (0.087 rad) for the HIT, but the catalog type omitted them,
    # so this projection dropped them and the verified numbers never reached the
    # run wire (Rule #55 + Rule #99). Envelopes mirror
    # schemas.GuidanceParams.boost_alt_hold_{kp,ki,kd,cmd_limit_rad}.
    boost_alt_hold_kp: Optional[float] = Field(None, ge=0.001, le=2.0)
    boost_alt_hold_ki: Optional[float] = Field(None, ge=0.0, le=1.0)
    boost_alt_hold_kd: Optional[float] = Field(None, ge=0.0, le=2.0)
    boost_alt_hold_cmd_limit_rad: Optional[float] = Field(None, ge=0.01, le=1.0)
    # J-QABTHAH1-BOOST-RATE-LOOP (2026-07-10) — inner body-pitch-rate damping
    # gain for BoostAltHoldGuidance (rad of fin per rad/s of pitch rate). The
    # M130 port replicated M130's altitude PID but dropped the artificial pitch
    # damping M130 gets for free from its 4x inertia + wing aero; on the
    # wingless low-Iyy Qabthah1 the boost command rings on desaturation. This
    # gain restores that damping. Envelope mirrors
    # schemas.GuidanceParams.boost_alt_hold_k_rate_damp (0 ⇒ inert, Rule #20).
    boost_alt_hold_k_rate_damp: Optional[float] = Field(None, ge=0.0, le=1.0)
    # A catalog may recommend the pitch-program law/mode, but mission-derived
    # tetac/psic rows are intentionally absent here. Page 2.9 generates and
    # adopts those rows for the active launch/target solution.
    pitch_program_mode: Optional[str] = Field(None)


class RecommendedGncFinServoModel(BaseModel):
    """Catalog-pinned simulation fin-servo model for the verified stack.

    Mirrors ``RunRequest.actuator_override`` / the Stage-3
    ``ActuatorSubsystems.finServoModel`` draft fields. These values affect
    closed-loop response and actuator saturation, so a catalog-locked
    reference must carry them explicitly instead of falling through to hidden
    UI/server defaults (Rule #36 + Rule #98 + Rule #99).
    """

    tau_servo_s: Optional[float] = Field(None, gt=0.0, le=1.0)
    delta_max_deg: Optional[float] = Field(None, gt=0.0, le=90.0)
    delta_min_deg: Optional[float] = Field(None, ge=-90.0, lt=0.0)
    rate_max_dps: Optional[float] = Field(None, gt=0.0, le=2000.0)


class RecommendedGncActuatorModel(BaseModel):
    """Catalog actuator model backing the recommended allocator.

    ``has_tvc`` / ``has_rcs`` are capability presence flags for the selected
    allocator. ``fin_servo_model`` is the simulation plant the autopilot was
    verified against; procurement hardware remains in Stage 6 component data.
    """

    has_tvc: Optional[bool] = None
    has_rcs: Optional[bool] = None
    rcs_config: Optional[Dict[str, Any]] = None
    fin_servo_model: Optional[RecommendedGncFinServoModel] = None


class RecommendedGncAllocationTuning(BaseModel):
    """Catalog-pinned FinAllocator operator tunables (J-FINALLOC-UI-CATALOG).

    Mirrors ``schemas.AllocationParams`` fin fields / the Stage-3
    ``AllocationSpec`` fin knobs. These values reach the C++
    ``FinAllocatorParams`` on every run and materially change the fin-plane
    response: a per-fin trim bias models a rigged / mis-trimmed fin set, a
    per-fin effectiveness scale models a degraded actuator, and the dynamic-
    pressure floor gates when the fins have authority. Keeping them in
    ``recommended_gnc.allocation_tuning`` lets a locked catalog reference
    replay the exact allocator setup that produced its acceptance verdict
    instead of falling through to C++ canonical defaults (Rule #37 +
    Rule #98 + Rule #99).
    """

    fin_q_dyn_floor_pa: Optional[float] = Field(None, ge=0.0, le=1_000_000.0)
    fin_delta_trim_deg: Optional[List[float]] = Field(
        None, min_length=4, max_length=4)
    fin_delta_scale: Optional[List[float]] = Field(
        None, min_length=4, max_length=4)
    # J-TVC-UI (2026-07-10) — TVC operator tunables (moment arm + gimbal stop
    # + thrust floor). Kept optional per-field so a catalog can author any
    # subset (e.g. only the gimbal stop) without forcing the rest.
    tvc_l_arm_m: Optional[float] = Field(None, gt=0.0, le=10.0)
    tvc_gimbal_max_deg: Optional[float] = Field(None, gt=0.0, le=30.0)
    tvc_thrust_floor_n: Optional[float] = Field(None, ge=0.0, le=100_000.0)
    # J-RCS-UI (2026-07-10) — RCS operator tunables (moment/thruster + deadband).
    # ``n_thrusters`` intentionally omitted — the C++ constructor hard-throws
    # on anything but 6 (Rule #103 structural domain fact).
    rcs_moment_per_thruster_nm: Optional[float] = Field(None, gt=0.0, le=10_000.0)
    rcs_deadband_nm: Optional[float] = Field(None, ge=0.0, le=10_000.0)
    # Note: element-level envelope checks (\u00b130\u00b0 trim, [0, 3] scale,
    # NaN reject) live in ``_build_recommended_gnc`` where the raw dict is
    # parsed \u2014 that's the only ingestion path today. The Pydantic class
    # accepts any 4-vector so a hand-authored ``recommended_gnc`` dict that
    # bypasses ``_build_recommended_gnc`` still round-trips (Rule #23).


class RecommendedGncControlTuningContract(BaseModel):
    """Controller-scoped completeness contract for ``control_tuning``.

    J-CAT-CONTROL.1-CONTRACT-GATE (CATALOG_CONTROL_COMPLETENESS_PLAN.md §4) —
    declares WHICH provenance tier every runtime-affecting control field of
    the named controller lives in: written in the catalog (``catalog``),
    deliberately inherited from the C++ canonical default
    (``inherits_cpp_default`` — declared, hash-pinned), or an expert family
    pinned/excluded via ``expert_policy``. ``completeness: full`` means NO
    field is an implicit-default-gap; the gate
    ``tools/check_catalog_control_completeness.py`` enforces it (Rule #13
    fail-loud). Semantics live in ``m13_py.server.control_contract``.
    """

    controller: Optional[str] = None            # must equal recommended_gnc.control
    completeness: Optional[str] = None          # "full" | "partial"
    materialized_from: Optional[Dict[str, Any]] = None  # backend/source/generated_by
    inherits_cpp_default: Optional[List[str]] = None    # declared default-tier fields
    expert_policy: Optional[Dict[str, Any]] = None      # family → pinned_zero | {policy, reason}
    campaign_authored: Optional[List[str]] = None       # fields the campaign trial set


class RecommendedGnc(BaseModel):
    """J-GNC.2.x derived recommended GNC stack for a catalog rocket (Rule #18).

    Written by ``tools/gnc_design_campaign.py`` after a Phase-1 verified
    design pass (derive-cache-verify pattern, mirrors ``stability``). The
    ``derived`` / ``derived_at`` / ``derived_by`` markers signal the block is
    machine-generated and must not be hand-edited (re-run the campaign tool
    to refresh). The wizard preloads this stack when a catalog rocket is
    cloned so the operator starts from a known-good, intercept-verified GNC
    config instead of zero seeds.

    All fields are plain snake_case and travel the wire verbatim — they
    mirror the ``RecommendedGnc`` TS interface in ``web/src/types/gnc.ts``
    field-for-field (Rule #14 cross-language schema parity).
    """
    derived: bool = False
    derived_at: Optional[str] = None            # ISO-8601 generation timestamp
    derived_by: Optional[str] = None            # tool that wrote the block
    status: Optional[str] = None                # pass | partial | fail
    navigation: Optional[str] = None            # nav backend id, e.g. "ekf15"
    control: Optional[str] = None               # control backend id, e.g. "three-loop"
    allocation: Optional[str] = None            # allocation backend id, e.g. "fins"
    # J-FRG-CATALOG-MODE (2026-07-17) — optional per-rocket GNC pipeline mode.
    # None / omitted ⇒ the run uses the legacy separated stack (guidance +
    # autopilot + allocator built from the three backend fields above). When
    # the catalog pins ``fused_reserve``, the run switches to the merged Fused
    # Reserve GNC core (v4-clone, direct-fin) — the mode is a real domain fact
    # of the recommended stack (not a session-level knob), so it belongs in the
    # catalog next to ``navigation``/``control``/``allocation``. Mirrors the
    # ``RunRequest.gnc_mode`` literal (Rule #14). Consumers that predate this
    # field simply ignore it (backward-compatible — Pydantic ``extra='ignore'``).
    gnc_mode: Optional[Literal["separated", "fused_reserve"]] = None
    guidance: Optional[RecommendedGncGuidance] = None
    engagement: Optional[RecommendedGncEngagement] = None
    acceptance: Optional[RecommendedGncAcceptance] = None
    # J-GS.2.1 — additive Rule #24: per-rocket gain table manifest. None ⇒
    # the controller flies its single-point ``control`` gain (legacy behaviour,
    # bit-exact for every pre-J-GS rocket). When present the C++ scheduler
    # (J-GS.1.x ``LqrScheduler2D``/``ThreeLoopScheduler``/``HinfScheduler``)
    # loads the binary at ``path`` and interpolates K(Mach, altitude) per tick.
    control_gain_table: Optional[GainTableRef] = None
    # J-CAT-NAV-TUNING (2026-06-12) — additive Rule #24: per-rocket EKF/UKF/CKF
    # tuning diagonals (run-wire densities + measurement variances). None ⇒
    # the run falls back to the C++ canonical defaults (bit-exact pre-J-CAT-
    # NAV-TUNING for every catalog that omits the block). When present the
    # wizard projects the diagonals onto ``GncDraft.navigation.ekfQDiag`` /
    # ``ekfRDiag`` so a locked catalog reference replays at the exact tuning
    # that produced the acceptance verdict (Rule #18 + Rule #20).
    navigation_tuning: Optional[RecommendedGncNavigationTuning] = None
    # J-CAT-GUIDANCE-TUNING (2026-07-01) — additive Rule #24: per-rocket
    # guidance scalar tuning. None ⇒ legacy catalogs keep falling back to the
    # run defaults; present ⇒ the catalog scenario / wizard project the values
    # onto ``GuidanceSpec`` and ``guidance_params`` so the locked reference is
    # inspectable and behaviorally pinned.
    guidance_tuning: Optional[RecommendedGncGuidanceTuning] = None
    # J-CAT-ACTUATOR-MODEL (2026-07-01) — additive Rule #24: per-rocket
    # simulation actuator model that paired with ``allocation`` during the
    # verified run. None ⇒ legacy catalogs keep using the generic simulator
    # defaults; present ⇒ the wizard and scenario run builder forward the
    # values as ``actuator_override`` so read-only catalog inspection matches
    # runtime behavior.
    actuator_model: Optional[RecommendedGncActuatorModel] = None
    # J-FINALLOC-UI-CATALOG (2026-07-10) — additive Rule #24: per-rocket
    # FinAllocator operator tunables (dyn-pressure floor + per-fin trim + per-
    # fin scale). None ⇒ legacy catalogs fall back to C++ canonical
    # FinAllocatorParams defaults (0/1/50); present ⇒ the wizard hydrates
    # ``GncDraft.allocation.fin{QDynFloorPa,DeltaTrimDeg,DeltaScale}`` so a
    # locked catalog reference replays the exact allocator setup that produced
    # its acceptance verdict (Rule #37 + Rule #98 + Rule #99).
    allocation_tuning: Optional[RecommendedGncAllocationTuning] = None
    # J-CAT-PID-MIGRATION (2026-07-02, Rule #104) — controller-agnostic
    # passthrough of the winning campaign ``request.control_params`` (verbatim
    # run-wire ``ControlParams`` keys, e.g. the PID roll-off recipe
    # ``{kp_roll: 0, ki_roll: 0, kd_roll: 0, k_att_roll: 0}`` for the tactical
    # catalog airframes). None ⇒ the controller flies its C++ canonical
    # defaults; present ⇒ the catalog scenario projection forwards the dict to
    # ``control_params`` so a locked catalog reference replays the exact tuning
    # that produced its acceptance verdict (Rule #18 + Rule #20 + Rule #99).
    # Kept controller-agnostic (a plain wire-key dict) so the SAME field serves
    # PID / LQR / H∞ / INDI without a per-controller schema.
    control_tuning: Optional[Dict[str, Any]] = None
    # J-CAT-CONTROL.1-CONTRACT-GATE — completeness contract for control_tuning
    # (see RecommendedGncControlTuningContract). None ⇒ legacy catalog with an
    # undeclared completeness level (report-only in the gate until the Phase 5
    # write-path materializer rolls the contract out catalog-wide).
    control_tuning_contract: Optional[RecommendedGncControlTuningContract] = None


class RecommendedMissionTarget(BaseModel):
    """Target geometry the recommended mission profile was verified against.

    J-MIS.2.1 — launch-site-relative target offsets recorded by
    ``tools/mission_design_campaign.py`` after a Phase-1 verified
    mission-design pass. Plain snake_case fields — they cross the wire
    verbatim and mirror the ``RecommendedMissionTarget`` member of the
    ``RecommendedMission`` TS interface in ``web/src/types/mission.ts``
    (Rule #14 parity).
    """
    range_m: Optional[float] = None
    cross_m: Optional[float] = None
    altitude_m: Optional[float] = None
    # Exact launch-origin NED execution coordinate [north, east, down] metres.
    # When present it is authoritative; range/cross/altitude remain mission
    # summaries rather than a second transform implementation.
    position_ned_m: Optional[Tuple[float, float, float]] = None


class RecommendedMissionLaunchSite(BaseModel):
    """Geographic launch site the recommended mission was verified from.

    Optional per-rocket override (J-OPERATOR-QABTHAH1-SANAA 2026-06-05 —
    operator: «اريد الافتراضي اطلاق من الارض من صنعاء»). When the catalog
    YAML carries this block, ``missionSpecToDraft`` propagates the site
    onto the wizard's ``SimulationScenarioDraft.launchSite`` so the Page 2.2 baseline
    matches whatever the operator's default operating area is for THAT
    specific rocket (Sanaa for Yemen-context inventory, KSC for orbital
    test articles, etc.). Rockets that don't carry the block fall back to
    the wizard's ``freshMissionDraft().launchSite = null`` legacy path
    (the existing Page 2.2 "Custom site" placeholder) — the field is
    backward-compatible.

    Country code is ISO-3166-1 alpha-2 (e.g. ``"YE"`` for Yemen);
    siteName is free-text for display.
    """
    siteName: Optional[str] = None
    country: Optional[str] = None
    lat_deg: Optional[float] = None
    lon_deg: Optional[float] = None
    alt_m: Optional[float] = None
    # Effective vertical authority returned by the catalog API.  Raw catalogs
    # may omit it; the endpoint resolves ground-launch recommendations against
    # the installed authoritative DEM before exposing them to the wizard.
    altitude_mode: Optional[Literal["ground", "absolute"]] = None
    elevation_provenance: Optional[Dict[str, object]] = None


class RecommendedMissionLaunch(BaseModel):
    """Launch setup the recommended mission profile was verified with.

    Records the launch ``mode`` + ``elevation_deg`` + ``azimuth_deg`` the
    profile passed its acceptance run with, so the wizard can preload a
    known-good launch setup when the rocket is cloned (Rule #41 — the
    verified launch elevation hands off to the boost pitch-program).
    ``elevation_deg`` is ° from HORIZONTAL (J-LAUNCH-ELEVATION-UNIFY).

    ``site`` (J-OPERATOR-QABTHAH1-SANAA 2026-06-05) is the optional
    geographic launch site — see ``RecommendedMissionLaunchSite`` for the
    operator-context rationale + per-rocket override pattern.

    ``launcher_type`` (J-MIS-LAUNCHER-BASELINE-DEFAULT 2026-06-05) is the
    rocket's verified default launcher archetype. Sourced by
    ``write_recommended_mission`` from the rocket's top-level
    ``launch.launcher_type`` YAML block (the per-rocket default declared
    alongside ``meta.applicable_launcher_types`` — Rule #18). Carrying it
    in the recommendation block makes the Stage-2 sandbox baseline
    aware of "this rocket's verified launcher", so an operator clicking
    the rocket's actual default does NOT trigger a false-positive
    ``<unset> → free_body`` modification badge in Page 2.3's diff
    panel (the founding F12-like operator-facing bug). Optional + None
    on legacy YAMLs that pre-date the field; the wizard then falls
    through to the existing ``launcher_type=undefined`` baseline shape
    (no regression, same as before this field landed).
    """
    mode: Optional[str] = None              # "ground" | "air" | "ship"
    elevation_deg: Optional[float] = None   # ° from HORIZONTAL
    azimuth_deg: Optional[float] = Field(None, ge=0.0, lt=360.0)
    aiming_azimuth_offset_deg: Optional[float] = Field(
        None, ge=-180.0, le=180.0
    )
    site: Optional[RecommendedMissionLaunchSite] = None
    # J-RAJ-ATM-PIN (2026-07-17) — optional per-rocket atmosphere climatology
    # the recommended mission flies. When the catalog carries it,
    # ``missionSpecToDraft`` seeds ``SimulationScenarioDraft.environment
    # .atmosphereProfileId`` so the rocket lands on Stage 2.6 with its verified
    # atmosphere pre-selected instead of the latitude-auto-derived one. The Raj
    # reference vehicle pins ``raj_v4_bl5t1_legacy`` (the EXACT legacy Raj v4
    # atmosphere) so the run matches the source simulator. Mirrors the TS
    # ``RecommendedMissionLaunch.atmosphere_profile_id`` field (Rule #14).
    # Optional + None on legacy YAMLs (auto-derive fallback, no regression).
    atmosphere_profile_id: Optional[str] = None
    # J-MIS-LAUNCHER-BASELINE-DEFAULT (2026-06-05) — see docstring.
    # The enum literal mirrors LaunchSpec.launcher_type (line 125-138)
    # which mirrors the canonical 10-archetype runtime registry in
    # core_cpp/src/sim/launchers/launcher_registrations.cpp (Rule #14
    # cross-language parity). Unknown values fall to None at the YAML
    # loader boundary in _build_recommended_mission (Rule #36 honest
    # absence, never fabricate an archetype).
    launcher_type: Optional[
        Literal[
            "free_body",
            "rail",
            "tube",
            "soft_tube",
            "canister_vls",
            "silo",
            "tel",
            "tower",
            "aircraft_pylon",
            "aircraft_rail",
        ]
    ] = None
    # Exact per-archetype parameter bag used by the verified campaign run.
    # It remains optional for legacy recommendations; SimulationScenarioLaunchModeSpec
    # performs discriminator-aware validation before persistence/runtime use.
    launcher_config: Optional[Dict[str, object]] = None
    # Complete air-release state. Optional only for legacy catalog blocks;
    # current machine-written recommendations materialise all nine fields.
    carrier_altitude_m: Optional[float] = Field(None, ge=0.0, le=50_000.0)
    carrier_speed_mps: Optional[float] = Field(None, ge=0.0, le=1_500.0)
    carrier_heading_deg: Optional[float] = Field(None, ge=-360.0, le=720.0)
    carrier_pitch_deg: Optional[float] = Field(None, ge=-90.0, le=90.0)
    carrier_bank_deg: Optional[float] = Field(None, ge=-90.0, le=90.0)
    release_pitch_offset_deg: Optional[float] = Field(None, ge=-45.0, le=45.0)
    release_heading_offset_deg: Optional[float] = Field(None, ge=-45.0, le=45.0)
    release_separation_mps: Optional[float] = Field(None, ge=0.0, le=20.0)
    drop_delay_s: Optional[float] = Field(None, ge=0.0, le=10.0)


class RecommendedMissionAcceptance(BaseModel):
    """Phase-1 mission acceptance summary (Rule #17 / #19).

    ``metric`` selects the regime's pass/fail measure (``intercept`` or
    ``cep``); ``miss_m`` is the achieved miss distance / CEP. A metric the
    campaign could not compute is ``None`` (a documented limit per Rule
    #38), never a fabricated value (Rule #36).
    """
    metric: Optional[str] = None            # "intercept" | "cep"
    miss_m: Optional[float] = None
    success_radius_m: Optional[float] = None
    within_envelope: Optional[bool] = None


class RecommendedMissionSimulation(BaseModel):
    """Execution inputs that reproduce the campaign's graded run."""
    dt_s: Optional[float] = None
    duration_s: Optional[float] = None
    history_min_dt_s: Optional[float] = None


class RecommendedMission(BaseModel):
    """J-MIS.2.x derived recommended mission profile for a catalog rocket.

    Written by ``tools/mission_design_campaign.py`` after a Phase-1
    verified mission-design pass (derive-cache-verify pattern, mirrors
    ``recommended_gnc`` / ``stability``). The ``derived`` / ``derived_at``
    / ``derived_by`` markers signal the block is machine-generated and
    must not be hand-edited (re-run the campaign tool to refresh). The
    wizard preloads this profile when a catalog rocket is cloned so the
    operator starts from a known-good, envelope-verified engagement
    instead of authoring a mission from scratch.

    All fields are plain snake_case and travel the wire verbatim — they
    mirror the ``RecommendedMission`` TS interface in
    ``web/src/types/mission.ts`` field-for-field (Rule #14 cross-language
    schema parity).
    """
    derived: bool = False
    derived_at: Optional[str] = None        # ISO-8601 generation timestamp
    derived_by: Optional[str] = None        # tool that wrote the block
    status: Optional[str] = None            # pass | partial | fail
    archetype: Optional[str] = None         # mission archetype id, e.g. "M-A"
    regime: Optional[str] = None            # intercept | ballistic | cruise | glide | strike
    target: Optional[RecommendedMissionTarget] = None
    launch: Optional[RecommendedMissionLaunch] = None
    simulation: Optional[RecommendedMissionSimulation] = None
    acceptance: Optional[RecommendedMissionAcceptance] = None


class RocketProperties(BaseModel):
    id: str
    display_name: str
    mass: MassProperties
    dimensions: Dimensions
    aero_table_path: Optional[str] = None
    reference_authoring_cp_shift_m: float = Field(
        default=0.0,
        ge=-0.5,
        le=0.5,
        description=(
            "Catalog seed for the temporary CP-station shift used only by "
            "zero-actuator open-plant reference-trajectory authoring."
        ),
        **audience("operator"),
    )
    notes: Optional[str] = None
    # v2 additions (optional for backward compat). The loader populates them
    # from the promoted ``rocket_properties.yaml`` when the source carries
    # the corresponding block; otherwise they stay None / empty and the API
    # response degrades cleanly for legacy callers.
    family: Optional[str] = None
    nation: Optional[str] = None
    operator_class: Optional[str] = None
    # J-R7.21.19 — Rule #18 Physics-Architecture Coupling. Declared
    # compatibility list of launcher archetypes the rocket may legally
    # launch from. The wizard's `LauncherTypePicker` greys out cards
    # outside this set; the FastAPI run endpoint returns 422 when
    # `launch.launcher_type` is not in this list.
    applicable_launcher_types: List[str] = Field(default_factory=list)
    launch: Optional[LaunchSpec] = None
    seekers: List[SeekerSpec] = Field(default_factory=list)
    capabilities: Optional[CapabilitiesSpec] = None
    envelope: Optional[EnvelopeSpec] = None
    validation_spec: Optional[ValidationSpec] = None
    # Rule #18 (J-R7.RULE18-STAB) — derived static-margin stability class.
    stability: Optional[StabilitySpec] = None
    # WING_LIFTING_SURFACE_MODELING_PLAN.md — optional fixed lifting surface from
    # the catalog geometry.wing_set. None ⇒ wingless. Lets the wizard show/clone
    # the wing + reflect its lift in the design feedback.
    wing_set: Optional[WingSetSpec] = None
    # J-AIR.6 — derived mission envelope (empirical reach + air-launch regime).
    # Written by tools/compute_rocket_mission_envelope.py; the wizard filters the
    # Stage-2 mission type + shows the air-launch envelope from it.
    mission_envelope: Optional[MissionEnvelopeSpec] = None
    # J-GNC.2.1 — derived recommended GNC stack (control + guidance + nav +
    # allocation) verified by the Phase-1 design campaign. Optional; rockets
    # without a verified stack omit it and the wizard falls back to canonical
    # GNC defaults. Written by tools/gnc_design_campaign.py (Rule #18 pattern).
    recommended_gnc: Optional[RecommendedGnc] = None
    # J-FRG — Fused Reserve GNC per-phase gain schedule (from frg_gain_schedule).
    # Consumed by the fused-reserve run path; exposed so the wizard can show +
    # tune the per-phase three-loop gains and their q-division forms (Rule #113
    # catalog→UI reach). None ⇒ the catalog has no fused-reserve schedule.
    frg_gain_schedule: Optional[FrgGainScheduleSpec] = None
    # Typed generic launch/q-history/frame/filter policy consumed only by FRG.
    # Mission reference tables are intentionally absent from this catalog type.
    frg_control_profile: Optional[FrgCausalControlProfileWire] = None
    # Typed terminal guidance semantics projected from
    # frg_guidance.terminal. This is a UI/API projection; runtime continues to
    # consume the same catalog block directly.
    frg_terminal_guidance: Optional[FrgTerminalWire] = None
    # Typed projection of the v4 M_stage() phase-machine thresholds from
    # frg_guidance.stage_machine. These decide WHEN Boost1/Boost2/midcourse
    # end, so they must be authorable next to the per-phase gain pages they
    # gate; the runtime honours an operator override on
    # frg_params.stage_machine (fused_reserve_loader._apply_frg_params).
    frg_stage_machine: Optional[FrgStageMachineWire] = None
    # Typed projection of the exact per-phase control limits consumed by FRG.
    # The source may be the preferred frg_gain_schedule.saturation location or
    # the backward-compatible frg_guidance.saturation location; the runtime
    # loader uses the same precedence.
    frg_saturation: Optional[FrgSaturationWire] = None
    # J-MIS.2.1 — derived recommended mission profile (target geometry +
    # launch setup + acceptance) verified by the Phase-1 mission-design
    # campaign. Optional; rockets without a verified profile omit it and the
    # wizard falls back to manual mission authoring. Written by
    # tools/mission_design_campaign.py (Rule #18 derive-cache-verify pattern).
    recommended_mission: Optional[RecommendedMission] = None
    # J-ATH — best-effort propulsion-kind tag for the wizard's autothrottle
    # gating (Rule #18). Air-breathing (turbofan/turbojet/ramjet/scramjet) ⇒
    # speed-hold applies; rocket (solid/liquid/hybrid) ⇒ greyed out. The DRAFT
    # composer is the PRIMARY gate (covers a freshly-designed vehicle); this is
    # the catalog fallback for an unmodified rocket.
    propulsion_type: Optional[str] = None
    # J-CAT-LIVE (ROCKET_CATALOG_LIVE_SCENARIO_PLAN §3.3.1) — direct-run
    # readiness for the locked catalog-reference ("Simulate as-is") flow.
    # `ok=False` means the catalog is missing a direct-run input, so the
    # library must DISABLE "Simulate as-is" (and show the gaps) instead of
    # running a half-catalog/half-default mix. Same evaluator the scenario
    # builder stamps onto `catalogCompleteness`, so the gate is consistent
    # between the library button and the run-time 422.
    catalog_completeness: Optional[CatalogCompleteness] = None


class ThrustCurvePoint(BaseModel):
    t_s: float
    thrust_n: float
    mdot_kg_s: float


class ThrustCurve(BaseModel):
    id: str
    stage: str
    points: List[ThrustCurvePoint]
    burn_time_s: float
    peak_thrust_n: float
    total_impulse_n_s: float


# ---------------------------------------------------------------------------
# J-CINEMA.1.1-AERO-C (2026-06-05) — Catalog-truth aero + inertia bundle for
# the in-browser Cinema simulator.
#
# Closes MOCK_DEBT::cinema-live-aero-from-default-factory-synthetic for SAVED
# vehicles. The Cinema page fetches this when the operator selects a signed
# vehicle from the catalog; the WASM `createSimulatorFromSpecAndAero` consumes
# it so Cinema Live ↔ `/api/runs` KPIs match (Rule #51 truth source + Rule #85
# visual-physics identity coupling). Unsaved drafts skip this fetch and the
# simulator falls back to the J-CINEMA.1.2 scalar-only path (Option د) with
# the Rule #85 advisory banner visible.
#
# Scope (Phase 1):
#   * Mach × alpha grid (CA / CN / CM) — primary body aero
#   * Reference areas (S_ref = π·D²/4, L_ref = D_body, D_body)
#   * Inertia tensor at full + empty + axial CG migration (xcg_full / empty)
#   * Mass + burn-time scalars (redundant with `createSimulatorFromSpec` but
#     bundled so the WASM does ONE atomic build instead of a 2-step swap)
#
# Deferred to follow-up sessions (kept on the J-CINEMA.1.2 scalar path):
#   * Fin control derivatives (CN_delta / CM_delta) — Cinema renders
#     ballistic / unguided today, fin control isn't needed for the visual
#   * Damping coefficients (pitch / yaw rate damping)
#   * Roll aerodynamic coefficients
# These belong to J-R7.RULE85.AERO-PHASE-2 once Cinema starts driving a
# closed control loop in-browser.
#
# @req SR-CINEMA-AERO-001  (Cross-source KPI parity for saved vehicles)
# Rule #13 fail-loud  Rule #14 schema parity  Rule #25 unit suffixes
# Rule #36 output provenance  Rule #51 KPI truth source  Rule #85 V-P coupling
# Rule #92 runtime catalog integrity  Rule #47 audience tags
# ---------------------------------------------------------------------------


class WasmAeroGrid(BaseModel):
    """Mach × alpha aero coefficient grid for the in-browser simulator.

    Row-major flat arrays: ``index = mach_idx * len(alpha_axis_deg) +
    alpha_idx`` (mirrors ``presets._AeroGrid`` and ``default_sim_factory``'s
    ``build_2d`` helper so the WASM round-trip is bit-identical to the host
    parity path).

    ``source`` discriminates the data origin so the operator-facing banner
    (Rule #85) can render the right disclosure without trusting the file
    name alone.
    """

    mach_axis: List[float] = Field(
        ...,
        min_length=2,
        description="Mach numbers (dimensionless), strictly increasing",
        **audience("design_time"),
    )
    alpha_axis_deg: List[float] = Field(
        ...,
        min_length=2,
        description="Angle-of-attack samples in degrees",
        **audience("design_time"),
    )
    ca_grid: List[float] = Field(
        ...,
        description="Axial-force coefficient grid, row-major (Mach-major)",
        **audience("design_time"),
    )
    cn_grid: List[float] = Field(
        ...,
        description="Normal-force coefficient grid, row-major (Mach-major)",
        **audience("design_time"),
    )
    cm_grid: List[float] = Field(
        ...,
        description="Pitching-moment coefficient grid, row-major (Mach-major)",
        **audience("design_time"),
    )
    source: Literal["catalog_csv"] = Field(
        ...,
        description=(
            "Provenance tag — currently always 'catalog_csv' since the "
            "endpoint refuses to fall back to synthetic (Rule #13). "
            "Reserved as Literal for future expansion (e.g. 'override_csv')."
        ),
        **audience("design_time"),
    )


class WasmInertiaTensor(BaseModel):
    """Body-frame inertia tensor + axial CG at full and empty mass states.

    The C++ ``MassPropertiesModel`` interpolates linearly between full and
    empty as propellant burns, so the Cinema simulator gets the same CG
    migration the REST run path does (no kludges, Rule #51).

    The wizard's authored single-CG value (when present in catalog YAML as
    a single ``cg_dry_body_m`` without a separate ``cg_propellant_body_m``)
    flows through with ``xcg_full_m == xcg_empty_m`` ⇒ no CG migration ⇒
    bit-exact backward compat with single-CG catalogs (Rule #20).
    """

    ixx_full_kg_m2: float = Field(
        ..., gt=0.0,
        description="Roll-axis moment of inertia, propellant full",
        **audience("design_time"),
    )
    iyy_full_kg_m2: float = Field(
        ..., gt=0.0,
        description="Pitch-axis moment of inertia, propellant full",
        **audience("design_time"),
    )
    izz_full_kg_m2: float = Field(
        ..., gt=0.0,
        description="Yaw-axis moment of inertia, propellant full",
        **audience("design_time"),
    )
    ixx_empty_kg_m2: float = Field(
        ..., gt=0.0,
        description="Roll-axis moment of inertia, burnout (dry)",
        **audience("design_time"),
    )
    iyy_empty_kg_m2: float = Field(
        ..., gt=0.0,
        description="Pitch-axis moment of inertia, burnout (dry)",
        **audience("design_time"),
    )
    izz_empty_kg_m2: float = Field(
        ..., gt=0.0,
        description="Yaw-axis moment of inertia, burnout (dry)",
        **audience("design_time"),
    )
    xcg_full_m: float = Field(
        ..., gt=0.0,
        description="Axial CG measured from nose, propellant full",
        **audience("design_time"),
    )
    xcg_empty_m: float = Field(
        ..., gt=0.0,
        description="Axial CG measured from nose, burnout (dry)",
        **audience("design_time"),
    )


class WasmAeroConfig(BaseModel):
    """Catalog-truth aero + inertia bundle for the in-browser Cinema simulator.

    Returned by ``GET /api/rockets/{rocket_id}/wasm-aero-config``. The Cinema
    page passes this to ``createSimulatorFromSpecAndAero`` (WASM) so the
    in-browser Simulator runs against the SAME aero grid + reference areas +
    inertia tensor the REST ``/api/runs`` path uses.

    Bundled (not split across endpoints) so the WASM does ONE atomic
    ``Simulator`` build per vehicle switch — avoids a partial-state window
    where the simulator runs with new aero but old inertia or vice versa
    (Rule #70 atomicity rationale applied at the construction boundary).
    """

    rocket_id: str = Field(
        ...,
        description="Catalog rocket id (echoes the path parameter)",
        **audience("design_time"),
    )
    display_name: str = Field(
        ...,
        description="Operator-facing rocket name (UI badge text)",
        **audience("operator"),
    )
    aero: WasmAeroGrid = Field(
        ...,
        description="Mach × alpha grid from the catalog ``aero_coeffs.csv``",
        **audience("design_time"),
    )
    s_ref_m2: float = Field(
        ..., gt=0.0,
        description=(
            "Reference area for aerodynamic non-dimensionalization. "
            "Derived as π·D_body²/4 (industry convention — SpaceX, Estes, "
            "OpenRocket all use body cross-section as S_ref)."
        ),
        **audience("design_time"),
    )
    l_ref_m: float = Field(
        ..., gt=0.0,
        description=(
            "Reference length for pitching-moment non-dimensionalization. "
            "Equal to D_body (caliber convention — matches the static-margin "
            "calibers reported by the design-time stability check)."
        ),
        **audience("design_time"),
    )
    d_body_m: float = Field(
        ..., gt=0.0,
        description="Body main diameter (from ``geometry.diameter_m``)",
        **audience("design_time"),
    )
    mass_dry_kg: float = Field(
        ..., gt=0.0,
        description="Total dry mass (structural + payload, burnout state)",
        **audience("design_time"),
    )
    mass_propellant_kg: float = Field(
        ..., ge=0.0,
        description="Initial propellant mass (zero for unpowered glide)",
        **audience("design_time"),
    )
    burn_time_s: float = Field(
        ..., gt=0.0,
        description="Booster stage burn duration (catalog YAML or thrust-curve fallback)",
        **audience("design_time"),
    )
    inertia: WasmInertiaTensor = Field(
        ...,
        description="Body-frame inertia tensor + axial CG at full and empty",
        **audience("design_time"),
    )


# ---------------------------------------------------------------------------
# J-AERO-UI-VISIBILITY — Catalog Aero Data Status (Rule #36 + Rule #16 closure).
#
# Used by `GET /api/rockets/{rocket_id}/aero-status` to surface the loaded
# state of every catalog CSV BEFORE the operator presses Run. Pre-J-AERO-UI-
# VISIBILITY the wizard's Page 1.7 Aerodynamics had no UI affordance for "the
# catalog CSV is already loaded and ready" — the only visible feedback was
# Stage 4 `AeroReportPanel` AFTER the run completed. Operators on freshly-
# cloned catalogs assumed they had to upload something, or — worse — assumed
# synthetic fall-back was their data when the real catalog CSV had silently
# failed grid integrity in legacy sparse-grid catalog files tracked by
# `MOCK_DEBT::csv-grid-completeness`.
#
# This endpoint pre-flights every catalog CSV the runtime will consume,
# returns the loaded grid dimensions + sample values, and flags malformed /
# missing files. The wizard's `CatalogDataStatusPanel.vue` consumes it.
#
# The status taxonomy mirrors `AeroSourceReport.source` in `presets.py` so
# the pre-flight matches what the post-run report will show — operator never
# sees "ready" pre-flight then "synthetic" post-run (Rule #20 contract).
#
# @req SR-AERO-UI-VISIBILITY-001 Rule #36 + Rule #16
# ---------------------------------------------------------------------------


class CatalogCsvStatus(BaseModel):
    """Per-CSV pre-flight status row.

    Status taxonomy:
      * ``loaded``    — file exists + parses cleanly within the J-R-CSV-ENV
                        envelope. The runtime will consume it directly.
      * ``missing``   — file is not declared in the manifest OR not on disk.
                        For required tables (``aero_coeffs``, ``thrust_curve``)
                        this means synthetic / heuristic fall-back; for
                        optional tables (``ca_3d_*``, ``roll_aero``) the
                        runtime simply skips them with no fall-back needed.
      * ``malformed`` — file exists but fails the parser (J-R-CSV-ENV envelope,
                        grid integrity, isfinite, Imperial unit detection,
                        etc). The runtime falls back to synthetic silently;
                        the wizard surfaces this LOUDLY here (Rule #13).
    """

    kind: Literal[
        "aero_coeffs", "damping_coeffs", "roll_aero",
        "ca_3d_motor_on", "ca_3d_motor_off",
        "fin_deflection", "fin_deflection_drag",
        "launcher_support_caa", "thrust_curve",
    ] = Field(..., description="Which catalog CSV family this row describes.")
    status: Literal["loaded", "missing", "malformed"] = Field(
        ..., description="Pre-flight load state."
    )
    filename: Optional[str] = Field(
        None,
        description="The on-disk filename (relative to the rocket folder) if declared.",
    )
    rows: Optional[int] = Field(
        None, ge=0,
        description="Number of data rows after comment stripping; null if not loaded.",
    )
    grid_dims: Optional[str] = Field(
        None,
        description=(
            "Human-readable grid label (e.g. '16 Mach × 11 α' or "
            "'8 Mach × 6 α × 9 Re' or '5,719 samples')."
        ),
    )
    peak_label: Optional[str] = Field(
        None,
        description=(
            "Peak value of the dominant column for at-a-glance sanity "
            "(e.g. 'Peak thrust: 1,005 N' for thrust_curve, or "
            "'Mach: 0.1-15' for aero tables). Null when not applicable."
        ),
    )
    error_detail: Optional[str] = Field(
        None,
        description="When ``status == 'malformed'``, the parser's diagnostic message.",
    )
    coefficient_rate_units: Optional[Literal["per_radian", "per_degree"]] = Field(
        None,
        description=(
            "Unit basis for rotational-rate derivatives in damping_coeffs; "
            "null for unrelated CSV families."
        ),
        **audience("operator"),
    )
    coefficient_rate_units_source: Optional[Literal["catalog", "default"]] = Field(
        None,
        description=(
            "Whether coefficient_rate_units was explicitly authored in the "
            "catalog or resolved from the modern per-radian default."
        ),
        **audience("operator"),
    )


class AeroRuntimeCapability(BaseModel):
    """Truthful pre-flight state of one aerodynamic runtime channel.

    Capabilities are deliberately separate from catalog files: a parsed CSV
    and a runtime consumer are different facts, and unsupported software must
    never inflate the loaded-file count shown to the operator.
    """

    kind: Literal[
        "fin_control", "fin_drag", "hinge_moment", "bending_load"
    ] = Field(..., description="Closed aerodynamic runtime-channel family.")
    state: Literal["runtime_live", "not_provided", "unsupported"] = Field(
        ..., description="Whether data is live, absent, or lacks a consumer."
    )
    source_kind: Optional[Literal[
        "aero_coeffs", "damping_coeffs", "roll_aero",
        "ca_3d_motor_on", "ca_3d_motor_off",
        "fin_deflection", "fin_deflection_drag", "thrust_curve",
    ]] = Field(None, description="Catalog file family feeding this channel.")
    filename: Optional[str] = Field(
        None, description="Source filename when the capability has catalog data."
    )
    reason: Optional[str] = Field(
        None, description="Concise operator-facing explanation of this state."
    )


class AeroStatus(BaseModel):
    """Aggregate pre-flight status across every catalog CSV.

    Surfaced via `GET /api/rockets/{rocket_id}/aero-status` and consumed by
    `web/src/views/stage1/Page17Aerodynamics.vue` via the new
    `CatalogDataStatusPanel.vue`.

    @req SR-AERO-UI-VISIBILITY-001
    """

    rocket_id: str = Field(..., description="The catalog rocket id this report covers.")
    stage_id: str = Field(
        ..., description="Canonical on-disk stage identity covered by this report."
    )
    stage_index: int = Field(
        ..., ge=0, description="Zero-based catalog stage index used by the wizard."
    )
    overall: Literal["catalog_ready", "partial", "synthetic_only"] = Field(
        ...,
        description=(
            "Aggregate verdict driving the wizard banner colour:\n"
            "  * catalog_ready — every required CSV loaded cleanly (green)\n"
            "  * partial       — some optional tables missing OR ≥1 malformed\n"
            "  * synthetic_only — no aero_coeffs available (synthetic fall-back)"
        ),
    )
    files: List[CatalogCsvStatus] = Field(
        ...,
        description="Per-CSV status rows in canonical display order.",
    )
    capabilities: List[AeroRuntimeCapability] = Field(
        ..., description="Runtime-channel truth, kept separate from file counters."
    )
    advisory: Optional[str] = Field(
        None,
        description=(
            "Operator-readable advisory rendered alongside the banner; "
            "names the consequence of the overall status."
        ),
    )
    # J-RULE113.AERO-SEMANTICS — aero-block interpretation scalars that change
    # moment computation + low-Mach table extrapolation. Surfaced so the
    # operator sees the effective reference station + policy beside the aero
    # deck (Rule #113 catalog→UI semantic reach). Read-only reference: the
    # value is authored in the catalog and consumed by the C++
    # AerodynamicsConfig (rocket_simulator_factory.hpp::make_aero_config).
    moment_reference_point_m: Optional[float] = Field(
        None,
        description=(
            "Coefficient-deck moment reduction station (m from nose) used to "
            "transfer aero moments to the live CG; null when the value is "
            "defaulted to the wet-vehicle CG."
        ),
        **audience("operator"),
    )
    moment_reference_point_source: Literal["catalog", "default"] = Field(
        "default",
        description=(
            "Whether moment_reference_point_m was authored in the catalog or "
            "resolved from the wet-vehicle-CG default."
        ),
        **audience("operator"),
    )
    moment_reference_semantics: Literal[
        "fixed_reference_station", "coefficient_about_live_cg"
    ] = Field(
        "fixed_reference_station",
        description=(
            "Whether the deck needs the generic fixed-station-to-live-CG "
            "moment transfer or already reports moments about the live CG."
        ),
        **audience("operator"),
    )
    moment_reference_semantics_source: Literal["catalog", "default"] = Field(
        "default",
        description="Provenance of moment_reference_semantics.",
        **audience("operator"),
    )
    reference_diameter_m: float = Field(
        ...,
        gt=0.0,
        description=(
            "Effective aerodynamic coefficient reference diameter D_body (m), "
            "independent from the physical geometry diameter."
        ),
        **audience("operator"),
    )
    reference_diameter_source: Literal["catalog", "default"] = Field(
        "default",
        description=(
            "Whether aero.reference_diameter_m was catalog-authored or "
            "inherited from geometry.diameter_m."
        ),
        **audience("operator"),
    )
    reference_area_m2: float = Field(
        ...,
        gt=0.0,
        description=(
            "Effective aerodynamic coefficient reference area S_ref (m^2), "
            "independent from the circular area implied by geometry.diameter_m."
        ),
        **audience("operator"),
    )
    reference_area_source: Literal["catalog", "default"] = Field(
        "default",
        description=(
            "Whether geometry.ref_area_m2 was catalog-authored or derived "
            "from the physical geometry diameter."
        ),
        **audience("operator"),
    )
    geometry_diameter_m: float = Field(
        ...,
        gt=0.0,
        description="Physical stage body diameter from geometry.diameter_m.",
        **audience("operator"),
    )
    low_mach_policy: Literal[
        "hold_lowest_slice", "linear_extrapolate_first_interval"
    ] = Field(
        "hold_lowest_slice",
        description=(
            "How the aero deck is evaluated below its lowest tabulated Mach: "
            "hold the lowest slice, or linearly extrapolate the first interval."
        ),
        **audience("operator"),
    )
    low_mach_policy_source: Literal["catalog", "default"] = Field(
        "default",
        description=(
            "Whether low_mach_policy was authored in the catalog or resolved "
            "from the hold-lowest-slice default."
        ),
        **audience("operator"),
    )
    static_alpha_policy: Literal[
        "hold_authored_envelope", "linear_extrapolate_boundary_intervals"
    ] = Field(
        "hold_authored_envelope",
        description=(
            "How static CN/CM are queried beyond the authored alpha axis: "
            "hold the boundary cell or extend its boundary interval linearly."
        ),
        **audience("operator"),
    )
    static_alpha_policy_source: Literal["catalog", "default"] = Field(
        "default",
        description="Provenance of the effective static-alpha boundary policy.",
        **audience("operator"),
    )
    sideslip_angle_policy: Literal[
        "three_dimensional_velocity", "axial_yaw_plane"
    ] = Field(
        "three_dimensional_velocity",
        description=(
            "Definition of aerodynamic sideslip beta: full 3-D velocity or "
            "the independently reduced axial/yaw plane."
        ),
        **audience("operator"),
    )
    sideslip_angle_policy_source: Literal["catalog", "default"] = Field(
        "default",
        description="Provenance of the effective sideslip-angle definition.",
        **audience("operator"),
    )
    force_application_policy: Literal[
        "crossflow_energy_guard", "direct_body_coefficients"
    ] = Field(
        "crossflow_energy_guard",
        description=(
            "How aerodynamic coefficients become body forces: the modern "
            "high-alpha crossflow/energy projection or direct q*S*C body-axis "
            "application from the authored source deck."
        ),
        **audience("operator"),
    )
    force_application_policy_source: Literal["catalog", "default"] = Field(
        "default",
        description="Provenance of the coefficient-to-force policy.",
        **audience("operator"),
    )
    ca_angle_policy: Literal["total_angle", "pitch_plane_alpha"] = Field(
        "total_angle",
        description=(
            "Angle used to query CA tables: total alpha magnitude or the "
            "pitch-plane alpha used by independently reduced source decks."
        ),
        **audience("operator"),
    )
    ca_angle_policy_source: Literal["catalog", "default"] = Field(
        "default",
        description="Provenance of the CA lookup-angle policy.",
        **audience("operator"),
    )
    ca_reynolds_coordinate: Literal[
        "dimensionless", "rho_velocity_over_mu_per_m"
    ] = Field(
        "dimensionless",
        description=(
            "Meaning of the third axis in Reynolds-aware CA tables: the "
            "dimensionless rho*V*L_ref/mu value or the source-deck "
            "rho*V/mu coordinate in 1/m."
        ),
        **audience("operator"),
    )
    ca_reynolds_coordinate_source: Literal["catalog", "default"] = Field(
        "default",
        description=(
            "Whether the CA Reynolds-coordinate meaning was authored in the "
            "catalog or resolved to the dimensionless default."
        ),
        **audience("operator"),
    )
    # J-RULE113.PARSER-REACH — the remaining interpretation scalars the
    # `_load_v2_props` parser reads with defaults. They change the physics even
    # when no catalog authors them (the parser applies the default), so the
    # operator must see the effective value + provenance. The catalog only
    # *assigns a value*; it never *defines* whether the field exists.
    damping_rate_reference: Literal["coordinate_relative", "inertial"] = Field(
        "coordinate_relative",
        description=(
            "Frame the source deck authored its p/q/r damping-rate coordinates "
            "in: body coordinate-relative, or inertial (transferred to body)."
        ),
        **audience("operator"),
    )
    damping_rate_reference_source: Literal["catalog", "default"] = Field(
        "default",
        description=(
            "Whether damping_rate_reference was authored in the catalog or "
            "resolved to the coordinate-relative default."
        ),
        **audience("operator"),
    )
    inertia_interpolation: Literal["cholesky_spd", "linear_tensor"] = Field(
        "cholesky_spd",
        description=(
            "Variable-mass inertia interpolation policy: SPD-preserving "
            "Cholesky blend, or direct linear tensor interpolation."
        ),
        **audience("operator"),
    )
    inertia_interpolation_source: Literal["catalog", "default"] = Field(
        "default",
        description=(
            "Whether inertia_interpolation was authored in the catalog "
            "(dynamics block) or resolved to the cholesky_spd default."
        ),
        **audience("operator"),
    )
    use_inertia_derivative: bool = Field(
        True,
        description=(
            "Whether the variable-mass rotational plant includes the inertia "
            "time-derivative (Idot) term in the moment balance."
        ),
        **audience("operator"),
    )
    use_inertia_derivative_source: Literal["catalog", "default"] = Field(
        "default",
        description=(
            "Whether use_inertia_derivative was authored in the catalog "
            "(dynamics block) or resolved to the enabled (True) default."
        ),
        **audience("operator"),
    )


class PropulsionStatus(BaseModel):
    """Effective nozzle semantics for one catalog propulsion stage.

    Rule #113 requires values that change pressure thrust or the thrust-vector
    moment arm to reach the operator beside the nozzle-area control.  These
    are effective runtime values, not merely optional YAML scalars: omitted
    pressure resolves through ``propulsion_factory.P_SL`` and an omitted
    nozzle station resolves through the same geometry-length fallback used by
    ``presets._configure_sim``.
    """

    rocket_id: str = Field(..., description="Catalog rocket id.")
    stage_id: str = Field(
        ..., description="Canonical catalog stage identity for this payload."
    )
    stage_index: int = Field(
        ..., ge=0, description="Zero-based catalog stage index."
    )
    nozzle_exit_pressure_pa: float = Field(
        ...,
        gt=0.0,
        description=(
            "Effective static nozzle exit pressure Pe (Pa) used by "
            "(Pe - P_ambient) * A_exit."
        ),
        **audience("operator"),
    )
    nozzle_exit_pressure_source: Literal["catalog", "default"] = Field(
        ...,
        description=(
            "Whether Pe is authored in the catalog or resolved from the "
            "historical sea-level reference."
        ),
        **audience("operator"),
    )
    nozzle_exit_station_from_nose_m: float = Field(
        ...,
        ge=0.0,
        description=(
            "Effective nozzle exit-plane station from the nose (m) used by "
            "the thrust-misalignment moment arm."
        ),
        **audience("operator"),
    )
    nozzle_exit_station_source: Literal["catalog", "default"] = Field(
        ...,
        description=(
            "Whether the station is authored in the catalog or resolved from "
            "the stage/configuration geometry length."
        ),
        **audience("operator"),
    )


# ---------------------------------------------------------------------------
# Loaders — inlined per brief constraint (no edits to tools/ or new files).
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _StagePaths:
    """One physical stage of a rocket on disk.

    ``thrust_path`` may point at an absent file only when the stage YAML
    explicitly declares a zero-propellant passive stage. Keeping the
    canonical path lets diagnostics name the exact missing asset while the
    shared stage loader owns the powered/coast decision for every consumer.
    """
    stage_id: str          # canonical key: ``main`` | ``stage1`` | ``warhead`` | ...
    folder: Path
    yaml_path: Path
    thrust_path: Path


@dataclass(frozen=True)
class _RocketCatalogEntry:
    rocket_id: str
    rocket_dir: Path
    is_multi_stage: bool
    stages: Tuple[_StagePaths, ...]   # ordered: stage1 first when present
    booster: _StagePaths              # default stage for properties + thrust
    # J-R7.11.2 Phase C — Optional inline stages metadata from the YAML's
    # top-level ``stages: [...]`` block. Populated for ``_lite`` rockets
    # that declare 2+ inline stages but ship without a ``stages/<id>/``
    # folder tree (no per-stage CSVs on disk). When non-empty, the preset
    # builder uses these dicts to construct ``preset.stages`` from physical
    # per-stage masses, propellant kinds, role, and separation mode. Logical
    # separation timing is never catalog authority.
    #
    # When ``None``, the legacy code path runs (booster YAML provides the
    # 1-stage preset; multi-stage on-disk layouts use the ``stages``
    # tuple instead).
    #
    # @req SR-DSN-MULTISTAGE-LITE-INLINE-001
    inline_stages_metadata: Optional[Tuple[Dict[str, object], ...]] = None


def _canonical_stage_name(folder_name: str) -> str:
    """Map an on-disk folder name to the canonical stage id used in the API.

    Examples
    --------
    ``"stage 1"``  → ``"stage1"``
    ``"Stage1"``   → ``"stage1"``
    ``"WarHead"``  → ``"warhead"``
    """
    return folder_name.strip().lower().replace(" ", "")


def _stage_sort_key(stage: _StagePaths) -> Tuple[int, str]:
    """Canonical stage order, low altitude → high altitude → terminal.

    Bucket layout (lower bucket = earlier in flight):

    * ``0``: ``booster`` (cold-launch / first burn, the canonical SSOT
      naming used in ``web/public/data/rocket_models/<id>/stages/``)
    * ``1``: ``stage1``, ``stage2``, … (legacy 6DOF naming kept for
      hand-authored test fixtures)
    * ``2``: ``sustainer`` (second-stage cruise burn — R3.13 convention)
    * ``3``: ``warhead`` (terminal stage / re-entry vehicle)
    * ``4``: anything else, alphabetical fallback

    Multi-stage rockets in the SSOT tree
    (``web/public/data/rocket_models/<id>/stages/``) will most often have
    ``[booster, warhead]`` or ``[booster, sustainer]`` pairs, which this
    bucket layout orders correctly.
    """
    name = stage.stage_id
    if name == "booster":
        return (0, name)
    if name.startswith("stage") and name[5:].isdigit():
        return (1, f"{int(name[5:]):03d}")
    if name == "sustainer":
        return (2, name)
    if name == "warhead":
        return (3, name)
    return (4, name)


_UNPOWERED_STAGE_ROLES: frozenset[str] = frozenset(
    {"coast", "terminal", "payload_bus", "spacer"}
)

# One catalog-physics boundary for deciding whether a nominal propulsion block
# is actually non-propulsive. Cold gas is ~50–70 s; real rocket stages are
# materially higher. Values below this floor are schema placeholders only.
_MIN_PROPULSIVE_ISP_S = 10.0


def _declares_subpropulsive_isp(yaml_path: Path) -> bool:
    """Return True when every authored stage Isp is below propulsion range.

    At least one numeric Isp must be present. Missing/ambiguous propulsion data
    remains strict and cannot make an all-zero thrust curve legal.
    """
    try:
        raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(
            f"{yaml_path}: cannot inspect propulsion classification: {exc}"
        ) from exc
    if not isinstance(raw, dict):
        return False
    stages = raw.get("stages")
    if not isinstance(stages, list) or not stages:
        return False
    authored_isp = False
    for stage in stages:
        if not isinstance(stage, dict):
            return False
        propulsion = stage.get("solid") or stage.get("liquid")
        if not isinstance(propulsion, dict):
            return False
        isp = propulsion.get("isp_vacuum_s")
        if not isinstance(isp, (int, float)):
            isp = propulsion.get("isp_sea_level_s")
        if not isinstance(isp, (int, float)):
            return False
        authored_isp = True
        if float(isp) >= _MIN_PROPULSIVE_ISP_S:
            return False
    return authored_isp


def _stage_declares_unpowered_coast(yaml_path: Path) -> bool:
    """Return True only for an explicit zero-propellant passive stage."""
    props = _load_yaml(yaml_path)
    if props.mass_propellant_kg != 0.0:
        return False

    try:
        raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(
            f"{yaml_path}: cannot inspect unpowered-stage role: {exc}"
        ) from exc
    if not isinstance(raw, dict):
        return False
    stages = raw.get("stages")
    if not isinstance(stages, list) or not stages or not isinstance(stages[0], dict):
        return False
    role = stages[0].get("role")
    return (
        isinstance(role, str)
        and role.strip().lower() in _UNPOWERED_STAGE_ROLES
    )


def _discover_catalog(base_dir: Path = _DEFAULT_ROCKET_BASE) -> Dict[str, _RocketCatalogEntry]:
    """Walk the rocket models tree and build the full catalog.

    Walks ``base_dir`` (default: ``web/public/data/rocket_models/``) and
    enumerates every rocket folder, including each stage subdirectory with
    ``rocket_properties.yaml`` and either a thrust curve or an explicit
    zero-propellant passive role. A powered stage missing its curve raises
    instead of being silently dropped from the vehicle.

    Returns a dict keyed by rocket_id (deterministic insertion order).
    """
    out: Dict[str, _RocketCatalogEntry] = {}
    if not base_dir.is_dir():
        return out

    for child in sorted(base_dir.iterdir()):
        if not child.is_dir() or child.name in _BASE_EXCLUDES:
            continue
        # Skip any underscore-prefixed assets (``_schema/`` and friends) that
        # land alongside rocket folders under ``web/public/data/rocket_models/``.
        if child.name.startswith("_"):
            continue

        # Multi-stage layout takes priority: a ``stages/`` subfolder with
        # usable (yaml + thrust) pairs identifies a multi-stage rocket even
        # when an aggregated top-level ``rocket_properties.yaml`` exists
        # alongside it (the SSOT promotion in ``web/public/`` ships both —
        # the top-level YAML carries the rocket-level meta/envelope, the
        # ``stages/`` umbrella carries the per-stage physics).
        stages_root = child / "stages"
        sub_stages: List[_StagePaths] = []
        if stages_root.is_dir():
            for sub in sorted(stages_root.iterdir()):
                if not sub.is_dir():
                    continue
                sub_yaml = sub / "rocket_properties.yaml"
                sub_thrust = sub / "thrust_curve.csv"
                if not sub_yaml.is_file():
                    continue
                if (
                    not sub_thrust.is_file()
                    and not _stage_declares_unpowered_coast(sub_yaml)
                ):
                    raise ValueError(
                        f"{sub}: powered/non-coast stage is missing thrust_curve.csv"
                    )
                sub_stages.append(
                    _StagePaths(
                        stage_id=_canonical_stage_name(sub.name),
                        folder=sub,
                        yaml_path=sub_yaml,
                        thrust_path=sub_thrust,
                    )
                )

        if sub_stages:
            sub_stages.sort(key=_stage_sort_key)
            # Booster = canonical ``booster`` stage if present; fallback to
            # ``stage1`` (legacy 6DOF naming); fallback to the first stage
            # in canonical sort order. The booster carries the default
            # mass + thrust + aero used by ``/api/rockets/{id}/properties``.
            booster = next(
                (s for s in sub_stages if s.stage_id == "booster"),
                next(
                    (s for s in sub_stages if s.stage_id == "stage1"),
                    sub_stages[0],
                ),
            )
            out[child.name] = _RocketCatalogEntry(
                rocket_id=child.name,
                rocket_dir=child,
                is_multi_stage=True,
                stages=tuple(sub_stages),
                booster=booster,
            )
            continue

        # Single-stage layout: yaml + thrust at the rocket root, no
        # ``stages/`` subfolder.
        #
        # J-R7.11.2 Phase C — When the rocket's root YAML declares 2+
        # inline ``stages: [...]`` entries (typical of every ``_lite``
        # rocket: iskander_lite, sm6_lite, meteor_lite, javelin_lite,
        # exocet_mm40_lite, asmp_lite, x43_lite), capture the inline
        # metadata so ``_build_preset_from_entry`` can construct a
        # multi-stage ``preset.stages`` list from the YAML even though
        # there's only one thrust curve on disk. Physical propulsion data
        # selects the powered stage; no catalog timing cue is imported.
        #
        # Hand-authored test fixtures with stages as direct children of
        # the rocket folder (``<id>/<stage>/``) fall through to the
        # flat-fallback branch below (unchanged behaviour).
        single_yaml = child / "rocket_properties.yaml"
        single_thrust = child / "thrust_curve.csv"
        if single_yaml.is_file() and single_thrust.is_file():
            stage = _StagePaths(
                stage_id="main",
                folder=child,
                yaml_path=single_yaml,
                thrust_path=single_thrust,
            )
            inline_stages_md = _read_inline_stages_metadata(single_yaml)
            out[child.name] = _RocketCatalogEntry(
                rocket_id=child.name,
                rocket_dir=child,
                is_multi_stage=False,
                stages=(stage,),
                booster=stage,
                # Stash the inline list when it contains 2+ stages so the
                # preset builder can promote the rocket to multi-stage.
                # Single-element inline lists (legacy) keep the single-
                # stage code path bit-exact.
                inline_stages_metadata=inline_stages_md
                if inline_stages_md and len(inline_stages_md) >= 2
                else None,
            )
            continue

        # Flat-fallback multi-stage: stages are direct children of the
        # rocket folder (no ``stages/`` umbrella, no top-level YAML).
        # Kept for hand-authored test fixtures that mimic the legacy
        # 6DOF tree layout.
        flat_stages: List[_StagePaths] = []
        for sub in sorted(child.iterdir()):
            if not sub.is_dir():
                continue
            sub_yaml = sub / "rocket_properties.yaml"
            sub_thrust = sub / "thrust_curve.csv"
            if not sub_yaml.is_file():
                continue
            if (
                not sub_thrust.is_file()
                and not _stage_declares_unpowered_coast(sub_yaml)
            ):
                raise ValueError(
                    f"{sub}: powered/non-coast stage is missing thrust_curve.csv"
                )
            flat_stages.append(
                _StagePaths(
                    stage_id=_canonical_stage_name(sub.name),
                    folder=sub,
                    yaml_path=sub_yaml,
                    thrust_path=sub_thrust,
                )
            )

        if not flat_stages:
            continue

        flat_stages.sort(key=_stage_sort_key)
        booster = next(
            (s for s in flat_stages if s.stage_id == "booster"),
            next(
                (s for s in flat_stages if s.stage_id == "stage1"),
                flat_stages[0],
            ),
        )
        out[child.name] = _RocketCatalogEntry(
            rocket_id=child.name,
            rocket_dir=child,
            is_multi_stage=True,
            stages=tuple(flat_stages),
            booster=booster,
        )

    return out


@dataclass(frozen=True)
class _YamlProps:
    """Subset of ``rocket_properties.yaml`` exposed via the API."""
    mass_dry_kg: float
    mass_propellant_kg: float
    cg_x_m: float
    inertia_dry: Tuple[float, float, float]
    inertia_full: Tuple[float, float, float]
    inertia_full_was_estimated: bool
    ref_diameter_m: float
    ref_length_m: float
    stage_mass_semantics: str
    # Authored aerodynamic reference area.  This is not necessarily equal
    # to the circular body area (stage data may use a calibrated/reference
    # convention), so consumers must not silently reconstruct it from D.
    ref_area_m2: float
    # Diameter used to dimensionalise aerodynamic coefficients and damping.
    # It is independent of the physical geometry diameter.  Catalogs that do
    # not author aero.reference_diameter_m inherit geometry.diameter_m.
    aero_reference_diameter_m: float
    # Axial station (m from nose) about which the catalog aerodynamic
    # moment coefficients are authored. None keeps the wet-CG fallback.
    moment_reference_point_m: Optional[float] = None
    # Temporary CP-station shift for reference-trajectory authoring only.
    # Ordinary simulation and the nominal aero reduction station ignore it.
    reference_authoring_cp_shift_m: float = 0.0
    # Whether coefficients are reduced about a fixed station (generic
    # live-CG transfer) or are already moments about the live CG.
    moment_reference_semantics: str = "fixed_reference_station"
    # Unit basis of the authored rotational damping derivatives.
    damping_units: str = "per_radian"
    # Frame in which the source deck authored its p/q/r coordinates.
    damping_rate_reference: str = "coordinate_relative"
    # Behavior below the first authored Mach station.
    low_mach_policy: str = "hold_lowest_slice"
    # Behavior outside the static CN/CM alpha axis.
    static_alpha_policy: str = "hold_authored_envelope"
    # Definition of aerodynamic sideslip beta.
    sideslip_angle_policy: str = "three_dimensional_velocity"
    # Conversion from authored coefficients to body-axis forces.
    force_application_policy: str = "crossflow_energy_guard"
    # Angle used to query CA tables.
    ca_angle_policy: str = "total_angle"
    # Meaning of the third axis in Reynolds-aware CA tables.
    ca_reynolds_coordinate: str = "dimensionless"
    # Variable-mass rotational plant policies. Defaults preserve the modern
    # plant for every catalog that predates the optional dynamics block.
    inertia_interpolation: str = "cholesky_spd"
    use_inertia_derivative: bool = True
    # True only when aero.damping_units exists in the catalog. This keeps
    # provenance typed without re-reading YAML as an unvalidated dict.
    damping_units_was_authored: bool = False
    # J-R7.7.5.24 — optional structural wall thickness in METERS.
    # ``0.0`` means "absent in YAML" ⇒ the C++ factory will not build a
    # StructuralModel and the simulator stays bit-exact with the legacy
    # path. Conversion from the wizard's ``wall_thickness_mm`` happens at
    # the consumer site (presets.build_simulator), not here.
    wall_thickness_m: float = 0.0


def _expect_float(value: object, key: str, src: Path) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    raise ValueError(f"{src}: '{key}' must be numeric, got {type(value).__name__}")


def _expect_xyz(value: object, key: str, src: Path) -> Tuple[float, float, float]:
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError(f"{src}: '{key}' must be a 3-element list, got {value!r}")
    return (
        _expect_float(value[0], f"{key}[0]", src),
        _expect_float(value[1], f"{key}[1]", src),
        _expect_float(value[2], f"{key}[2]", src),
    )


def _read_inline_stages_metadata(
    yaml_path: Path,
) -> Optional[Tuple[Dict[str, object], ...]]:
    """Extract the top-level ``stages: [...]`` list from a rocket YAML.

    Returns a tuple of dicts in declared order, or ``None`` when the
    YAML has no ``stages`` block or it's not a list. Used by
    ``_discover_catalog`` to detect ``_lite`` rockets that declare
    multi-stage in their root YAML even though they ship only a single
    thrust curve on disk.

    Errors are swallowed (caller treats parse failures as "no inline
    metadata" — the rocket still loads as single-stage).

    J-R7.11.2 Phase C.
    """
    try:
        raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001  # allow-silent-except: inline stages metadata is OPTIONAL (the rocket loads as single-stage when absent, per the function docstring) — parse failure here is functionally identical to "no inline metadata" from the caller's perspective (J-R7.SIGNING-KEY-FAILLOUD)
        logger.exception("inline stages metadata read failed")
        return None
    if not isinstance(raw, dict):
        return None
    stages = raw.get("stages")
    if not isinstance(stages, list) or not stages:
        return None
    out: List[Dict[str, object]] = []
    for entry in stages:
        if isinstance(entry, dict):
            out.append(entry)
    return tuple(out) if out else None


def _load_yaml(path: Path) -> _YamlProps:
    """Parse ``rocket_properties.yaml`` in either v1 (flat) or v2 (nested) form.

    Every rocket in the canonical SSOT (``web/public/data/rocket_models/``)
    has been promoted to v2 UniversalSpec — ``mass.mass_dry_kg``,
    ``mass.cg_dry_body_m``, ``mass.inertia_dry.{Ixx, Iyy, Izz}``,
    ``geometry.diameter_m``, ``geometry.length_m``. The v1 fallback below
    stays in place for test fixtures and any temporary v1 mirror that
    callers explicitly pass via the ``base_dir`` argument; in production
    the loader always sees v2.

    Both formats fall back to ``1.10 × inertia_dry`` when ``inertia_full``
    is missing (matches the legacy loader semantics).
    """
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: expected a YAML mapping at top level")

    sv = raw.get("schema_version")
    is_v2 = isinstance(sv, dict) and sv.get("major") == 2
    if not is_v2:
        raise ValueError(
            f"{path}: v1 flat schema no longer supported "
            "(all rockets must use schema_version.major == 2)"
        )
    return _load_v2_props(raw, path)


def _load_v2_props(raw: dict, path: Path) -> _YamlProps:
    """Nested UniversalSpec v2 layout — canonical SSOT under ``web/public/``."""
    mass = raw.get("mass")
    geom = raw.get("geometry")
    if not isinstance(mass, dict) or not isinstance(geom, dict):
        raise ValueError(
            f"{path}: v2 manifest missing mass or geometry block"
        )

    stages_raw = raw.get("stages")
    stage_count = len(stages_raw) if isinstance(stages_raw, list) else 0
    stage_mass_semantics = normalize_stage_mass_semantics(
        raw.get("stage_mass_semantics"),
        stage_count=stage_count,
        source=str(path),
    )

    mass_dry = _expect_float(mass["mass_dry_kg"], "mass.mass_dry_kg", path)
    mass_prop = _expect_float(
        mass["mass_propellant_kg"], "mass.mass_propellant_kg", path
    )
    cg_dry = _expect_xyz(mass["cg_dry_body_m"], "mass.cg_dry_body_m", path)
    inertia_dry = _expect_inertia_tensor(
        mass["inertia_dry"], "mass.inertia_dry", path
    )

    inertia_full_raw = mass.get("inertia_full")
    if isinstance(inertia_full_raw, dict):
        inertia_full = _expect_inertia_tensor(
            inertia_full_raw, "mass.inertia_full", path
        )
        # Defensive: a rigid body's full inertia tensor can never be all
        # zeros (no real rocket has zero rotational inertia). The Session 1
        # migration emitted ``{Ixx:0, Iyy:0, Izz:0}`` whenever the v1
        # source omitted the ``inertia_full_kgm2`` field — passing those
        # zeros straight to the
        # C++ ``StageProperties`` validator trips the "full diagonal inertia
        # must be positive" guard and 422s the entire ``/api/runs`` request.
        # Treat the all-zeros case as "missing" and fall back to the
        # canonical 1.10×inertia_dry rule, matching the v1 loader semantics.
        if (
            inertia_full[0] <= 0.0
            and inertia_full[1] <= 0.0
            and inertia_full[2] <= 0.0
        ):
            inertia_full = (
                1.10 * inertia_dry[0],
                1.10 * inertia_dry[1],
                1.10 * inertia_dry[2],
            )
            full_estimated = True
        else:
            full_estimated = False
    else:
        inertia_full = (
            1.10 * inertia_dry[0],
            1.10 * inertia_dry[1],
            1.10 * inertia_dry[2],
        )
        full_estimated = True

    diameter = _expect_float(geom["diameter_m"], "geometry.diameter_m", path)
    length = _expect_float(geom["length_m"], "geometry.length_m", path)
    if "ref_area_m2" in geom:
        ref_area_m2 = _expect_float(
            geom["ref_area_m2"], "geometry.ref_area_m2", path
        )
        if not math.isfinite(ref_area_m2) or ref_area_m2 <= 0.0:
            raise ValueError(
                f"{path}: 'geometry.ref_area_m2' must be finite and > 0, "
                f"got {ref_area_m2!r}"
            )
    else:
        ref_area_m2 = math.pi * (diameter / 2.0) ** 2

    aero_reference_diameter_m = diameter
    moment_reference_point_m: Optional[float] = None
    reference_authoring_cp_shift_m = 0.0
    moment_reference_semantics = "fixed_reference_station"
    damping_units = "per_radian"
    damping_rate_reference = "coordinate_relative"
    low_mach_policy = "hold_lowest_slice"
    static_alpha_policy = "hold_authored_envelope"
    sideslip_angle_policy = "three_dimensional_velocity"
    force_application_policy = "crossflow_energy_guard"
    ca_angle_policy = "total_angle"
    ca_reynolds_coordinate = "dimensionless"
    inertia_interpolation = "cholesky_spd"
    use_inertia_derivative = True
    damping_units_was_authored = False
    aero = raw.get("aero")
    if isinstance(aero, dict) and "reference_diameter_m" in aero:
        aero_reference_diameter_m = _expect_float(
            aero["reference_diameter_m"],
            "aero.reference_diameter_m",
            path,
        )
        if (
            not math.isfinite(aero_reference_diameter_m)
            or aero_reference_diameter_m <= 0.0
        ):
            raise ValueError(
                f"{path}: 'aero.reference_diameter_m' must be finite and > 0, "
                f"got {aero_reference_diameter_m!r}"
            )
    if isinstance(aero, dict) and "moment_reference_point_m" in aero:
        moment_reference_point_m = _expect_float(
            aero["moment_reference_point_m"],
            "aero.moment_reference_point_m",
            path,
        )
        if (
            not math.isfinite(moment_reference_point_m)
            or moment_reference_point_m < 0.0
            or moment_reference_point_m > length
        ):
            raise ValueError(
                f"{path}: 'aero.moment_reference_point_m' must be finite "
                f"and within [0, geometry.length_m], got "
                f"{moment_reference_point_m!r}"
            )
    if isinstance(aero, dict) and "reference_authoring_cp_shift_m" in aero:
        reference_authoring_cp_shift_m = _expect_float(
            aero["reference_authoring_cp_shift_m"],
            "aero.reference_authoring_cp_shift_m",
            path,
        )
        if (
            not math.isfinite(reference_authoring_cp_shift_m)
            or reference_authoring_cp_shift_m < -0.5
            or reference_authoring_cp_shift_m > 0.5
        ):
            raise ValueError(
                f"{path}: 'aero.reference_authoring_cp_shift_m' must be "
                "finite and within [-0.5, 0.5], got "
                f"{reference_authoring_cp_shift_m!r}"
            )
    if isinstance(aero, dict) and "moment_reference_semantics" in aero:
        raw_semantics = aero["moment_reference_semantics"]
        if not isinstance(raw_semantics, str) or raw_semantics not in {
            "fixed_reference_station",
            "coefficient_about_live_cg",
        }:
            raise ValueError(
                f"{path}: 'aero.moment_reference_semantics' must be "
                "'fixed_reference_station' or 'coefficient_about_live_cg', "
                f"got {raw_semantics!r}"
            )
        moment_reference_semantics = raw_semantics
    if (
        moment_reference_semantics == "coefficient_about_live_cg"
        and moment_reference_point_m is not None
    ):
        raise ValueError(
            f"{path}: aero.moment_reference_point_m must be omitted when "
            "moment_reference_semantics='coefficient_about_live_cg'"
        )
    if isinstance(aero, dict) and "damping_units" in aero:
        raw_units = aero["damping_units"]
        if not isinstance(raw_units, str) or raw_units not in {
            "per_radian",
            "per_degree",
        }:
            raise ValueError(
                f"{path}: 'aero.damping_units' must be 'per_radian' or "
                f"'per_degree', got {raw_units!r}"
            )
        damping_units = raw_units
        damping_units_was_authored = True
    if isinstance(aero, dict) and "damping_rate_reference" in aero:
        raw_reference = aero["damping_rate_reference"]
        if not isinstance(raw_reference, str) or raw_reference not in {
            "coordinate_relative",
            "inertial",
        }:
            raise ValueError(
                f"{path}: 'aero.damping_rate_reference' must be "
                "'coordinate_relative' or 'inertial', got "
                f"{raw_reference!r}"
            )
        damping_rate_reference = raw_reference
    if isinstance(aero, dict) and "low_mach_policy" in aero:
        raw_policy = aero["low_mach_policy"]
        if not isinstance(raw_policy, str) or raw_policy not in {
            "hold_lowest_slice",
            "linear_extrapolate_first_interval",
        }:
            raise ValueError(
                f"{path}: 'aero.low_mach_policy' must be "
                "'hold_lowest_slice' or "
                f"'linear_extrapolate_first_interval', got {raw_policy!r}"
            )
        low_mach_policy = raw_policy
    if isinstance(aero, dict) and "static_alpha_policy" in aero:
        raw_static_alpha_policy = aero["static_alpha_policy"]
        if (
            not isinstance(raw_static_alpha_policy, str)
            or raw_static_alpha_policy
            not in {
                "hold_authored_envelope",
                "linear_extrapolate_boundary_intervals",
            }
        ):
            raise ValueError(
                f"{path}: 'aero.static_alpha_policy' must be "
                "'hold_authored_envelope' or "
                "'linear_extrapolate_boundary_intervals', got "
                f"{raw_static_alpha_policy!r}"
            )
        static_alpha_policy = raw_static_alpha_policy
    if isinstance(aero, dict) and "sideslip_angle_policy" in aero:
        raw_sideslip_angle_policy = aero["sideslip_angle_policy"]
        if (
            not isinstance(raw_sideslip_angle_policy, str)
            or raw_sideslip_angle_policy
            not in {"three_dimensional_velocity", "axial_yaw_plane"}
        ):
            raise ValueError(
                f"{path}: 'aero.sideslip_angle_policy' must be "
                "'three_dimensional_velocity' or 'axial_yaw_plane', got "
                f"{raw_sideslip_angle_policy!r}"
            )
        sideslip_angle_policy = raw_sideslip_angle_policy
    if isinstance(aero, dict) and "force_application_policy" in aero:
        raw_force_application_policy = aero["force_application_policy"]
        if (
            not isinstance(raw_force_application_policy, str)
            or raw_force_application_policy
            not in {"crossflow_energy_guard", "direct_body_coefficients"}
        ):
            raise ValueError(
                f"{path}: 'aero.force_application_policy' must be "
                "'crossflow_energy_guard' or 'direct_body_coefficients', got "
                f"{raw_force_application_policy!r}"
            )
        force_application_policy = raw_force_application_policy
    if isinstance(aero, dict) and "ca_angle_policy" in aero:
        raw_ca_angle_policy = aero["ca_angle_policy"]
        if (
            not isinstance(raw_ca_angle_policy, str)
            or raw_ca_angle_policy
            not in {"total_angle", "pitch_plane_alpha"}
        ):
            raise ValueError(
                f"{path}: 'aero.ca_angle_policy' must be "
                "'total_angle' or 'pitch_plane_alpha', got "
                f"{raw_ca_angle_policy!r}"
            )
        ca_angle_policy = raw_ca_angle_policy
    if isinstance(aero, dict) and "ca_reynolds_coordinate" in aero:
        raw_coordinate = aero["ca_reynolds_coordinate"]
        if not isinstance(raw_coordinate, str) or raw_coordinate not in {
            "dimensionless",
            "rho_velocity_over_mu_per_m",
        }:
            raise ValueError(
                f"{path}: 'aero.ca_reynolds_coordinate' must be "
                "'dimensionless' or 'rho_velocity_over_mu_per_m', got "
                f"{raw_coordinate!r}"
            )
        ca_reynolds_coordinate = raw_coordinate
    dynamics = raw.get("dynamics")
    if dynamics is not None and not isinstance(dynamics, dict):
        raise ValueError(f"{path}: 'dynamics' must be a mapping")
    if isinstance(dynamics, dict):
        raw_interpolation = dynamics.get(
            "inertia_interpolation", "cholesky_spd"
        )
        if raw_interpolation not in {"cholesky_spd", "linear_tensor"}:
            raise ValueError(
                f"{path}: 'dynamics.inertia_interpolation' must be "
                "'cholesky_spd' or 'linear_tensor', got "
                f"{raw_interpolation!r}"
            )
        inertia_interpolation = str(raw_interpolation)
        raw_rate_term = dynamics.get("use_inertia_derivative", True)
        if not isinstance(raw_rate_term, bool):
            raise ValueError(
                f"{path}: 'dynamics.use_inertia_derivative' must be "
                f"boolean, got {raw_rate_term!r}"
            )
        use_inertia_derivative = raw_rate_term

    # J-R7.7.5.24 — Optional wall thickness. YAML may carry either the
    # canonical SI form (``wall_thickness_m``) or the wizard-convenient
    # millimetre form (``wall_thickness_mm``). Absent / non-finite /
    # non-positive ⇒ disabled (0.0). Rule #13: explicit, not silent.
    wall_m: float = 0.0
    if "wall_thickness_m" in geom:
        wm = geom["wall_thickness_m"]
        if isinstance(wm, (int, float)) and not isinstance(wm, bool):
            v = float(wm)
            if math.isfinite(v) and v > 0.0:
                wall_m = v
    elif "wall_thickness_mm" in geom:
        wmm = geom["wall_thickness_mm"]
        if isinstance(wmm, (int, float)) and not isinstance(wmm, bool):
            v_mm = float(wmm)
            if math.isfinite(v_mm) and v_mm > 0.0:
                wall_m = v_mm * 1e-3

    return _YamlProps(
        mass_dry_kg=mass_dry,
        mass_propellant_kg=mass_prop,
        cg_x_m=cg_dry[0],
        inertia_dry=inertia_dry,
        inertia_full=inertia_full,
        inertia_full_was_estimated=full_estimated,
        ref_diameter_m=diameter,
        ref_length_m=length,
        stage_mass_semantics=stage_mass_semantics,
        ref_area_m2=ref_area_m2,
        aero_reference_diameter_m=aero_reference_diameter_m,
        moment_reference_point_m=moment_reference_point_m,
        reference_authoring_cp_shift_m=reference_authoring_cp_shift_m,
        moment_reference_semantics=moment_reference_semantics,
        damping_units=damping_units,
        damping_rate_reference=damping_rate_reference,
        low_mach_policy=low_mach_policy,
        static_alpha_policy=static_alpha_policy,
        sideslip_angle_policy=sideslip_angle_policy,
        force_application_policy=force_application_policy,
        ca_angle_policy=ca_angle_policy,
        ca_reynolds_coordinate=ca_reynolds_coordinate,
        inertia_interpolation=inertia_interpolation,
        use_inertia_derivative=use_inertia_derivative,
        damping_units_was_authored=damping_units_was_authored,
        wall_thickness_m=wall_m,
    )


def _expect_inertia_tensor(
    value: object, key: str, src: Path
) -> Tuple[float, float, float]:
    """Extract a v2 ``{Ixx, Iyy, Izz}`` mapping into the canonical 3-tuple."""
    if not isinstance(value, dict):
        raise ValueError(
            f"{src}: '{key}' must be a mapping with Ixx/Iyy/Izz, got {value!r}"
        )
    return (
        _expect_float(value["Ixx"], f"{key}.Ixx", src),
        _expect_float(value["Iyy"], f"{key}.Iyy", src),
        _expect_float(value["Izz"], f"{key}.Izz", src),
    )


def _load_thrust_curve(
    path: Path, *, allow_zero_thrust: bool = False
) -> Tuple[List[ThrustCurvePoint], float, float, float]:
    """Parse a 3-column ``thrust_curve.csv`` (time, thrust, mdot).

    Returns ``(points, burn_time_s, peak_thrust_n, total_impulse_n_s)`` where:
    - ``burn_time_s``: time from t=0 to the first sample falling below 10% of
      peak thrust (linearly interpolated). Mirrors the legacy semantics.
    - ``total_impulse_n_s``: trapezoidal integral of thrust over time.

    ``allow_zero_thrust`` (J-AIR.1.1, G2): an UNPOWERED glide weapon
    (``mass.mass_propellant_kg == 0`` — dart/spice glide bombs/HGVs) carries a
    legitimately all-zero thrust curve. The caller (``_build_preset_from_entry``
    / ``_stage_preset_from_paths``) sets this True ONLY when the stage declares
    zero propellant, so a POWERED rocket whose curve is accidentally all-zero
    (a data error) still raises and is caught — the flag accepts genuine
    un-powered flight without masking corrupt powered data (Rule #13/#36).

    J-R-CSV-ENV (2026-06-03) — Rule #13 + Rule #32 closure for catalog
    thrust-curve imports. Pre-fix the inner loop ``except (ValueError,
    IndexError): continue`` SILENTLY skipped any row that failed to parse,
    masking corrupt source files behind a clean-looking thrust profile.
    Worse, surviving rows were never checked for ``isfinite`` or physical
    bounds, so a typo like ``Thrust = 1e15`` (a quadrillion newtons) or
    ``time = -100`` (negative time) was accepted as-is and fed straight
    into the simulator. The Imperial-unit headers (``Thrust (lbf)`` /
    ``mdot (lb/s)``) were silently re-interpreted as Newtons / kg/s — a
    4.448× error invisible to every downstream test (Mars-Climate-Orbiter
    class).

    Post-fix contract:

      * Imperial-unit headers (lbf / lb / psi / slug / fps / mph / …) are
        rejected at header-parse time via
        ``_csv_envelope.detect_imperial_units`` (Rule #32 entry-gate).
      * Each data row's columns are converted via ``float(...)``; any
        ``ValueError`` raises (no more silent skip — Rule #13). A row
        with too few columns also raises (the legacy
        ``IndexError`` is now diagnostic).
      * Every cell passes through the per-quantity envelope validators
        (``require_time_s`` / ``require_thrust_n`` / ``require_mdot_kg_s``)
        that combine ``isfinite`` + the physical-envelope bounds defined
        in ``_csv_envelope.py`` (single source of truth, Rule #14 with the
        C++ mirror in ``core_cpp/include/jihad/fleet/csv_envelope.hpp``).
    """
    points: List[ThrustCurvePoint] = []
    times: List[float] = []
    thrusts: List[float] = []

    # Read the file line-by-line so we can strip `#` comment lines BEFORE
    # treating any non-comment line as the data header. The catalog uses
    # multi-line provenance comments (e.g. agm88_lite/thrust_curve.csv has
    # 3 comment lines before `t_s,thrust_n,mdot_kg_s` on line 4); the
    # pre-J-R-CSV-ENV `csv.reader + next(reader)` path treated line 1 as
    # the header and only "worked" because `except: continue` swallowed
    # every subsequent comment/header attempt's ValueError. We mirror the
    # `_load_aero_coeffs_csv` approach: strip comments first, then the
    # first surviving line IS the header (and is enumerated with its real
    # source line number so error messages point at the actual file).
    table = read_csv_path(path)
    raw_lines: List[Tuple[int, List[str]]] = [
        (table.header.line_number, list(table.header.cells)),
        *[
            (record.line_number, list(record.cells))
            for record in table.rows
        ],
    ]

    header_line_no, header = raw_lines[0]
    # Imperial-unit guard runs BEFORE any row parsing so an `lbf` column
    # never even reaches the float cast. The check is heuristic but covers
    # the unambiguous Imperial tokens (lbf / lb / psi / slug / fps / mph /
    # btu / hp / knot / fpm) — see `_csv_envelope._IMPERIAL_TOKENS`.
    _csv_envelope.detect_imperial_units(header, str(path))

    for src_line_no, row in raw_lines[1:]:
        if len(row) < 2:
            raise ValueError(
                f"{path}:{src_line_no}: thrust-curve row has < 2 columns "
                f"(need time, thrust [, mdot]); got {row!r}."
            )
        try:
            t_raw = float(row[0])
            fz_raw = float(row[1])
            mdot_raw = float(row[2]) if len(row) > 2 else 0.0
        except ValueError as exc:
            # Was silently swallowed pre-J-R-CSV-ENV (Rule #13 violation).
            # Now fail loud with the row preserved so the operator can
            # locate + fix the source file.
            raise ValueError(
                f"{path}:{src_line_no}: non-numeric cell in thrust-curve "
                f"row {row!r}: {exc}"
            ) from exc
        # Per-cell physical envelope check (Rule #32 cell-gate). The
        # validators name the field + envelope + offending line so a typo
        # like a live `Mach=111` catalog typo (closed by sibling
        # _load_aero parsers + the fleet C++ loaders) cannot reach runtime.
        t = _csv_envelope.require_time_s(t_raw, str(path), src_line_no)
        fz = _csv_envelope.require_thrust_n(fz_raw, str(path), src_line_no)
        mdot = _csv_envelope.require_mdot_kg_s(
            mdot_raw, str(path), src_line_no
        )
        points.append(ThrustCurvePoint(t_s=t, thrust_n=fz, mdot_kg_s=mdot))
        times.append(t)
        thrusts.append(fz)

    if not points:
        raise ValueError(f"{path}: no usable thrust samples")

    peak = max(thrusts)
    if peak <= 0:
        if allow_zero_thrust:
            # Genuine unpowered glide (zero propellant declared by the caller):
            # an all-zero thrust curve is the airframe's truth, not a data error.
            # burn_time = 0, impulse = 0 — the simulator runs it as pure glide
            # from the air-launch initial state (J-AIR.1.1, G2).
            return points, 0.0, 0.0, 0.0
        raise ValueError(f"{path}: thrust curve has no positive samples")

    # Threshold-based burn time (10% of peak), linearly interpolated.
    threshold = 0.10 * peak
    burn_time = times[-1]
    for i in range(1, len(times)):
        if thrusts[i] < threshold and thrusts[i - 1] >= threshold:
            t0, t1 = times[i - 1], times[i]
            f0, f1 = thrusts[i - 1], thrusts[i]
            denom = (f0 - f1) if (f0 != f1) else 1.0
            frac = (f0 - threshold) / denom
            burn_time = t0 + frac * (t1 - t0)
            break

    # Trapezoidal total impulse: Σ ½(f[i] + f[i-1]) × (t[i] − t[i-1]).
    total_impulse = 0.0
    for i in range(1, len(times)):
        dt = times[i] - times[i - 1]
        if dt > 0.0:
            total_impulse += 0.5 * (thrusts[i] + thrusts[i - 1]) * dt

    return (points, max(float(burn_time), 1e-3), float(peak), float(total_impulse))


def _load_stage_thrust_curve(
    stage_paths: _StagePaths,
) -> Tuple[List[ThrustCurvePoint], float, float, float]:
    """Load powered thrust or return the canonical empty passive curve.

    The REST endpoint and simulator preset factory both use this adapter, so
    an unpowered stage has one identity everywhere: no samples, zero burn
    time, zero peak thrust, and zero total impulse.
    """
    if stage_paths.thrust_path.is_file():
        props = _load_yaml(stage_paths.yaml_path)
        return _load_thrust_curve(
            stage_paths.thrust_path,
            allow_zero_thrust=(
                _stage_declares_unpowered_coast(stage_paths.yaml_path)
                or props.mass_propellant_kg == 0.0
                or _declares_subpropulsive_isp(stage_paths.yaml_path)
            ),
        )
    if _stage_declares_unpowered_coast(stage_paths.yaml_path):
        return [], 0.0, 0.0, 0.0
    raise ValueError(
        f"{stage_paths.folder}: powered/non-coast stage is missing thrust_curve.csv"
    )


# ---------------------------------------------------------------------------
# Caching layer — discovery + per-rocket summaries are pure functions of the
# on-disk tree, so we cache them. Tests can flush via ``_invalidate_cache``.
# ---------------------------------------------------------------------------

@lru_cache(maxsize=1)
def _live_catalog() -> Dict[str, _RocketCatalogEntry]:
    return _discover_catalog()


_REQUEST_CATALOG: ContextVar[
    Optional[Dict[str, _RocketCatalogEntry]]
] = ContextVar("m13_request_catalog", default=None)


def _catalog() -> Dict[str, _RocketCatalogEntry]:
    """Return request-scoped sealed data, otherwise the live catalog."""

    request_catalog = _REQUEST_CATALOG.get()
    return request_catalog if request_catalog is not None else _live_catalog()


@contextmanager
def request_catalog_root(
    base_dir: Optional[Path],
) -> Iterator[Dict[str, _RocketCatalogEntry]]:
    """Scope all catalog readers in one execution to the same root.

    A signed run passes its materialized sign-time archive here. ContextVar
    isolation keeps concurrent requests from observing each other's catalog.
    Sandbox and ordinary API reads pass ``None`` and retain the live cache.
    """

    if base_dir is None:
        yield _live_catalog()
        return
    request_catalog = _discover_catalog(Path(base_dir))
    if not request_catalog:
        raise ValueError("request-scoped catalog archive is empty")
    token = _REQUEST_CATALOG.set(request_catalog)
    try:
        yield request_catalog
    finally:
        _REQUEST_CATALOG.reset(token)


def _build_summary(
    rocket_id: str,
    catalog: Dict[str, _RocketCatalogEntry],
) -> RocketSummary:
    entry = catalog.get(rocket_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"unknown rocket: {rocket_id}")
    props = _load_yaml(entry.booster.yaml_path)
    return RocketSummary(
        id=entry.rocket_id,
        display_name=_load_display_name(entry.rocket_dir, entry.rocket_id),
        kind="multi_stage" if entry.is_multi_stage else "single_stage",
        stages=[s.stage_id for s in entry.stages],
        mass_dry_kg=props.mass_dry_kg,
        length_m=props.ref_length_m,
    )


@lru_cache(maxsize=64)
def _live_summary_for(rocket_id: str) -> RocketSummary:
    return _build_summary(rocket_id, _live_catalog())


def _summary_for(rocket_id: str) -> RocketSummary:
    request_catalog = _REQUEST_CATALOG.get()
    if request_catalog is not None:
        return _build_summary(rocket_id, request_catalog)
    return _live_summary_for(rocket_id)


def _invalidate_cache() -> None:
    """Drop all caches — used by tests after mutating the on-disk tree."""
    _live_catalog.cache_clear()
    _live_summary_for.cache_clear()


def _humanise(rocket_id: str) -> str:
    """Best-effort display name from the on-disk id when no YAML name exists.

    Fallback for v1 legacy fixtures that never carried ``meta.display_name``.
    Production rockets in ``web/public/data/rocket_models/`` are all v2 and
    always go through ``_load_display_name`` first, which reads the YAML.
    """
    return rocket_id


def _load_display_name(rocket_dir: Path, rocket_id: str) -> str:
    """Read ``meta.display_name`` from the rocket's YAML manifest.

    The v2 promotion (Session 1) gives every rocket a curated
    ``meta.display_name`` — e.g. ``"AIM-9X Sidewinder (lite)"`` for
    ``aim9_lite``, ``"MBDA Meteor (lite)"`` for ``meteor_lite``. Falls back
    to ``_humanise(rocket_id)`` only when the YAML is missing, unreadable,
    or carries no display_name (legacy v1 fixtures).

    Fixes Bug #1 of the SSOT migration audit — the previous
    implementation always returned the on-disk folder name, masking the
    curated display names in the v2 manifests.
    """
    yaml_path = rocket_dir / "rocket_properties.yaml"
    if yaml_path.is_file():
        try:
            with yaml_path.open("r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
            if isinstance(data, dict):
                meta = data.get("meta") or {}
                if isinstance(meta, dict):
                    display = meta.get("display_name")
                    if isinstance(display, str) and display.strip():
                        return display.strip()
        except (OSError, yaml.YAMLError):
            pass
    return _humanise(rocket_id)


def _load_meta_block(yaml_path: Path) -> Dict[str, object]:
    """Best-effort raw read of ``rocket_properties.yaml`` for the v2 extras.

    Returns the parsed mapping or ``{}`` when the file is missing or
    malformed. The caller is responsible for pulling individual blocks
    (``launch``, ``seekers``, ``capabilities``, ``envelope``, ``validation``,
    ``meta.family/nation/operator_class``) and validating them against the
    Pydantic schemas above. Keeping this loader permissive means a rocket
    with a partial v2 manifest still resolves to a usable response — the
    response just degrades to the v1 baseline for the missing blocks.
    """
    if not yaml_path.is_file():
        return {}
    try:
        with yaml_path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except (OSError, yaml.YAMLError):
        return {}
    if not isinstance(data, dict):
        return {}
    return data


# ---------------------------------------------------------------------------
# v2 extras builders — permissive Pydantic constructors that silently drop
# any garbage value rather than 500-ing the whole request. The promoted
# manifests are well-formed, but the API surface must stay robust against
# half-promoted rockets or hand-edited YAMLs.
# ---------------------------------------------------------------------------

def _optional_str(value: object) -> Optional[str]:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _optional_gain_runtime_default(
    value: object,
) -> Optional[Literal["auto", "schedule", "static"]]:
    text = _optional_str(value)
    if text in {"auto", "schedule", "static"}:
        return text  # type: ignore[return-value]
    return None


def _optional_float(value: object) -> Optional[float]:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def _optional_bounded_float(
    value: object,
    *,
    minimum: float,
    maximum: float,
    minimum_strict: bool,
) -> Optional[float]:
    number = _optional_float(value)
    if number is None or not math.isfinite(number):
        return None
    lower_ok = number > minimum if minimum_strict else number >= minimum
    if lower_ok and number <= maximum:
        return number
    return None


def _optional_int(value: object) -> Optional[int]:
    if isinstance(value, int) and not isinstance(value, bool):
        return int(value)
    return None


def _optional_bool(value: object) -> Optional[bool]:
    """Coerce a YAML/JSON value into a bool, dropping non-bools to ``None``.

    Permissive (same policy as the ``_optional_*`` scalar helpers): a
    non-boolean input yields ``None`` rather than raising, so the catalog
    GET surface never 500s on a hand-edited / half-written block. Used by
    ``_build_recommended_mission`` for the ``acceptance.within_envelope``
    flag.
    """
    if isinstance(value, bool):
        return value
    return None


def _optional_float_list(value: object) -> List[float]:
    """Coerce a YAML/JSON list into a list of floats, dropping non-numerics.

    Permissive (same policy as the ``_optional_*`` scalar helpers): a
    non-list or all-garbage input yields ``[]`` rather than raising, so the
    catalog GET surface never 500s on a hand-edited / half-written block.
    Used by ``_build_recommended_gnc`` for the ``engagement.target_ned``
    vector.
    """
    if not isinstance(value, list):
        return []
    out: List[float] = []
    for item in value:
        f = _optional_float(item)
        if f is not None:
            out.append(f)
    return out


_CANONICAL_LAUNCHER_ARCHETYPES: frozenset[str] = frozenset({
    "free_body", "rail", "tube", "soft_tube", "canister_vls",
    "silo", "tel", "tower", "aircraft_pylon", "aircraft_rail",
})


def _build_applicable_launcher_types(
    raw: object, family: Optional[str] = None
) -> List[str]:
    """J-R7.21.19 + J-R7.63 — resolve `meta.applicable_launcher_types`.

    Resolution order (Rule #18 derive-from-family, mirrors the
    `stability` derive pattern):

      1. An explicit, non-empty `meta.applicable_launcher_types` (filtered
         to canonical archetypes) wins — a per-vehicle override for a
         rocket that differs from its family default.
      2. Otherwise DERIVE from the family via the taxonomy SSOT
         (`FAMILY_LAUNCHERS[family]`) — no per-vehicle hand-write needed,
         the 38 rockets get their compatibility from `meta.family`.
      3. Otherwise (unknown / missing family) return `[]` — permissive
         (legacy rockets predating the taxonomy keep working; the picker
         falls back to "all enabled" and the guard stays permissive).

    Mirrors the permissive policy of `_build_launch`: the catalog GET
    surface never 500s on a stale rocket; the strict gate lives in
    `_validate_launcher_compatibility` (validate endpoint),
    `collect_launcher_compatibility_warnings` (run path — Rule #34
    sandbox warning / strict 422), and `tools/check_launcher_applicability.py`.
    """
    # 1. Explicit per-vehicle override (canonical-filtered).
    if isinstance(raw, list) and raw:
        out: List[str] = [
            e for e in raw
            if isinstance(e, str) and e in _CANONICAL_LAUNCHER_ARCHETYPES
        ]
        if out:
            return out
    # 2. Derive from family (taxonomy SSOT).
    if isinstance(family, str):
        derived = FAMILY_LAUNCHERS.get(family)
        if derived:
            return [lt for lt in derived if lt in _CANONICAL_LAUNCHER_ARCHETYPES]
    # 3. Unknown / missing family → permissive empty (legacy-safe).
    return []


def _build_launch(raw: object) -> Optional[LaunchSpec]:
    if not isinstance(raw, dict):
        return None
    # J-R7.21.14 — pass through the v2.1 launcher_type + launcher_config
    # fields. Permissive policy: an unknown launcher_type is dropped to
    # None rather than 500-ing the whole rocket (consistent with the
    # rest of this builder family). Strict validation is the schema
    # endpoint's job; the catalog GET surface stays robust for legacy
    # rockets that never went through the migration.
    launcher_type = _optional_str(raw.get("launcher_type"))
    if launcher_type is not None:
        # Mirrors schema_loader.LAUNCHER_ARCHETYPES — kept inline rather
        # than imported to avoid a circular module load at startup.
        if launcher_type not in {
            "free_body", "rail", "tube", "soft_tube", "canister_vls",
            "silo", "tel", "tower", "aircraft_pylon", "aircraft_rail",
        }:
            launcher_type = None
    launcher_config_raw = raw.get("launcher_config")
    launcher_config = (
        dict(launcher_config_raw) if isinstance(launcher_config_raw, dict) else None
    )
    return LaunchSpec(
        mode=_optional_str(raw.get("mode")),
        altitude_m=_optional_float(raw.get("altitude_m")),
        carrier_speed_mps=_optional_float(raw.get("carrier_speed_mps")),
        launcher_type=launcher_type,
        launcher_config=launcher_config,
    )


def _build_seekers(raw: object) -> List[SeekerSpec]:
    if not isinstance(raw, list):
        return []
    out: List[SeekerSpec] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        out.append(SeekerSpec(
            kind=_optional_str(item.get("kind")),
            fov_half_angle_deg=_optional_float(item.get("fov_half_angle_deg")),
            lock_range_m=_optional_float(item.get("lock_range_m")),
            bearing_noise_rad=_optional_float(item.get("bearing_noise_rad")),
        ))
    return out


def _string_list(raw: object) -> List[str]:
    if not isinstance(raw, list):
        return []
    return [s.strip() for s in raw if isinstance(s, str) and s.strip()]


def _build_capabilities(raw: object) -> Optional[CapabilitiesSpec]:
    if not isinstance(raw, dict):
        return None
    return CapabilitiesSpec(
        guidance=_string_list(raw.get("guidance")),
        control=_string_list(raw.get("control")),
        navigation=_string_list(raw.get("navigation")),
        allocation=_string_list(raw.get("allocation")),
    )


def _build_envelope(raw: object) -> Optional[EnvelopeSpec]:
    if not isinstance(raw, dict):
        return None
    return EnvelopeSpec(
        range_min_km=_optional_float(raw.get("range_min_km")),
        range_max_km=_optional_float(raw.get("range_max_km")),
        speed_max_mach=_optional_float(raw.get("speed_max_mach")),
        typical_engagement_km=_optional_float(raw.get("typical_engagement_km")),
        cep_m=_optional_float(raw.get("cep_m")),
        apogee_typical_km=_optional_float(raw.get("apogee_typical_km")),
        apogee_max_km=_optional_float(raw.get("apogee_max_km")),
        range_typical_km=_optional_float(raw.get("range_typical_km")),
        burn_time_s=_optional_float(raw.get("burn_time_s")),
        typical_target_g=_optional_float(raw.get("typical_target_g")),
        reference_source=_optional_str(raw.get("reference_source")),
    )


def _build_validation(raw: object) -> Optional[ValidationSpec]:
    if not isinstance(raw, dict):
        return None
    return ValidationSpec(
        reference_cep_m=_optional_float(raw.get("reference_cep_m")),
        reference_cep_range_km=_optional_float(raw.get("reference_cep_range_km")),
        reference_source=_optional_str(raw.get("reference_source")),
        reference_confidence=_optional_str(raw.get("reference_confidence")),
    )


def _resolve_stage(entry: _RocketCatalogEntry, stage: Optional[str]) -> _StagePaths:
    """Map a ``?stage=`` query (None → default) to a concrete stage record."""
    if stage is None:
        return entry.booster
    canonical = _canonical_stage_name(stage)
    for s in entry.stages:
        if s.stage_id == canonical:
            return s
    raise HTTPException(
        status_code=404,
        detail=(
            f"unknown stage '{stage}' for rocket '{entry.rocket_id}' — "
            f"available: {[s.stage_id for s in entry.stages]}"
        ),
    )


# ---------------------------------------------------------------------------
# FastAPI router
# ---------------------------------------------------------------------------

router = APIRouter(prefix="/api/rockets", tags=["rockets"])


@router.get("", response_model=List[RocketSummary])
def list_rockets() -> List[RocketSummary]:
    """Return every rocket in the catalog as a concise summary list."""
    catalog = _catalog()
    return [_summary_for(rid) for rid in catalog.keys()]


@router.get("/{rocket_id}", response_model=RocketSummary)
def get_rocket(rocket_id: str) -> RocketSummary:
    """Return a single rocket summary, 404 when unknown."""
    return _summary_for(rocket_id)


@router.get("/{rocket_id}/properties", response_model=RocketProperties)
def get_properties(rocket_id: str) -> RocketProperties:
    """Return full mass + dimensions for the rocket's booster stage.

    For multi-stage rockets the properties always reference the booster
    (``stage1`` in the legacy 6DOF naming, ``booster`` in the canonical
    v2 naming); upper-stage / warhead masses are exposed via the
    ``stages`` list and can be fetched separately when individual stage
    properties are needed (J-11.4.4 — not in this brief).

    Session 2 SSOT migration: the response surface now includes the v2
    UniversalSpec extras (``family``, ``nation``, ``operator_class``,
    ``launch``, ``seekers``, ``capabilities``, ``envelope``,
    ``validation_spec``) loaded directly from
    ``web/public/data/rocket_models/<id>/rocket_properties.yaml``. Every
    extra is optional — rockets that lack the corresponding block stay
    bit-compatible with the pre-Session-2 response.
    """
    entry = _catalog().get(rocket_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"unknown rocket: {rocket_id}")

    props = _load_yaml(entry.booster.yaml_path)
    aero_csv = entry.booster.folder / "aero_coeffs.csv"
    aero_path = (
        str(aero_csv.relative_to(_REPO_ROOT)) if aero_csv.is_file() else None
    )
    notes = (
        "inertia_full_kgm2 missing from YAML — estimated as 1.10 × inertia_dry"
        if props.inertia_full_was_estimated
        else None
    )

    # Honour the v2 extras on the top-level rocket manifest (not the
    # booster stage manifest — multi-stage v2 manifests carry meta /
    # envelope / capabilities / etc. at the rocket root and the stage
    # manifests only carry per-stage physics).
    top_yaml = entry.rocket_dir / "rocket_properties.yaml"
    raw = _load_meta_block(top_yaml) if top_yaml.is_file() else {}
    meta = raw.get("meta") if isinstance(raw.get("meta"), dict) else {}
    geometry = raw.get("geometry") if isinstance(raw.get("geometry"), dict) else {}
    top_aero = raw.get("aero") if isinstance(raw.get("aero"), dict) else {}
    raw_reference_authoring_cp_shift_m = top_aero.get(
        "reference_authoring_cp_shift_m",
        0.0,
    )
    if (
        not isinstance(raw_reference_authoring_cp_shift_m, (int, float))
        or isinstance(raw_reference_authoring_cp_shift_m, bool)
        or not math.isfinite(float(raw_reference_authoring_cp_shift_m))
        or float(raw_reference_authoring_cp_shift_m) < -0.5
        or float(raw_reference_authoring_cp_shift_m) > 0.5
    ):
        raise ValueError(
            f"{top_yaml}: aero.reference_authoring_cp_shift_m must be a "
            "finite number within [-0.5, 0.5]"
        )

    return RocketProperties(
        id=entry.rocket_id,
        display_name=_load_display_name(entry.rocket_dir, entry.rocket_id),
        mass=MassProperties(
            mass_dry_kg=props.mass_dry_kg,
            mass_propellant_kg=props.mass_propellant_kg,
            cg_x_m=props.cg_x_m,
            inertia_dry=list(props.inertia_dry),
            inertia_full=list(props.inertia_full),
        ),
        dimensions=Dimensions(
            length_m=props.ref_length_m,
            diameter_m=props.ref_diameter_m,
            nose_length_m=_optional_float(geometry.get("nose_length_m")),
            fin_count=_optional_int(geometry.get("fin_count")),
        ),
        aero_table_path=aero_path,
        reference_authoring_cp_shift_m=float(
            raw_reference_authoring_cp_shift_m
        ),
        notes=notes,
        family=_optional_str(meta.get("family")),
        nation=_optional_str(meta.get("nation")),
        operator_class=_optional_str(meta.get("operator_class")),
        applicable_launcher_types=_build_applicable_launcher_types(
            meta.get("applicable_launcher_types"),
            _optional_str(meta.get("family")),
        ),
        launch=_build_launch(raw.get("launch")),
        seekers=_build_seekers(raw.get("seekers")),
        capabilities=_build_capabilities(raw.get("capabilities")),
        envelope=_build_envelope(raw.get("envelope")),
        validation_spec=_build_validation(raw.get("validation")),
        stability=_build_stability(raw.get("stability")),
        wing_set=_build_wing_set(geometry.get("wing_set")),
        mission_envelope=_build_mission_envelope(raw.get("mission_envelope")),
        recommended_gnc=_build_recommended_gnc(raw.get("recommended_gnc")),
        frg_gain_schedule=_build_frg_gain_schedule(raw.get("frg_gain_schedule")),
        frg_control_profile=_build_frg_control_profile(
            raw.get("frg_control_profile")),
        frg_terminal_guidance=_build_frg_terminal_guidance(
            raw.get("frg_guidance")
        ),
        frg_stage_machine=_build_frg_stage_machine(raw.get("frg_guidance")),
        frg_saturation=_build_frg_saturation(raw),
        recommended_mission=_build_recommended_mission(
            raw.get("recommended_mission")
        ),
        propulsion_type=_derive_propulsion_type(raw),
        catalog_completeness=_build_catalog_completeness(raw),
    )


def _build_catalog_completeness(raw: Any) -> Optional[CatalogCompleteness]:
    """J-CAT-LIVE §3.3.1 — stamp direct-run readiness from the SAME pure
    evaluator the scenario builder uses, so the library "Simulate as-is"
    gate and the run-time `catalog_reference_incomplete` 422 never disagree.
    Defensive: a non-dict raw (legacy fleet rocket) degrades to ``None``."""
    if not isinstance(raw, dict):
        return None
    from . import catalog_field_coverage

    gaps = catalog_field_coverage.catalog_reference_direct_run_gaps(raw)
    return CatalogCompleteness(ok=not gaps, gaps=gaps)


# J-ATH — propulsion kinds that hold a cruise speed (continuous throttle).
_AIR_BREATHING_PROPULSION = ("turbofan", "turbojet", "ramjet", "scramjet")


def _derive_propulsion_type(raw: Any) -> Optional[str]:
    """Best-effort propulsion-kind tag for the wizard autothrottle gating.

    Returns an air-breathing kind if ANY stage declares one (via ``propellant``
    or a kind-specific block); else the first stage's ``propellant`` tag
    (solid/liquid/hybrid); else None. The DRAFT composer is the PRIMARY gate —
    this is the catalog fallback for an unmodified rocket (Rule #18).
    """
    stages = raw.get("stages") if isinstance(raw, dict) else None
    if not isinstance(stages, list):
        return None
    first: Optional[str] = None
    for st in stages:
        if not isinstance(st, dict):
            continue
        prop = _optional_str(st.get("propellant"))
        if prop in _AIR_BREATHING_PROPULSION:
            return prop
        for kind in _AIR_BREATHING_PROPULSION:
            if isinstance(st.get(kind), dict):
                return kind
        if first is None and prop:
            first = prop
    return first


def _build_stability(raw: Any) -> Optional["StabilitySpec"]:
    """Map the derived ``stability:`` YAML block → StabilitySpec (Rule #18)."""
    if not isinstance(raw, dict):
        return None
    return StabilitySpec(
        derived=bool(raw.get("derived", False)),
        derived_by=_optional_str(raw.get("derived_by")),
        method=_optional_str(raw.get("method")),
        source=_optional_str(raw.get("source")),
        aero_coeffs_csv=_optional_str(raw.get("aero_coeffs_csv")),
        moment_reference_semantics=_optional_str(
            raw.get("moment_reference_semantics")
        ),
        moment_reference_point_m=_optional_float(
            raw.get("moment_reference_point_m")
        ),
        mach_min=_optional_float(raw.get("mach_min")),
        mach_max=_optional_float(raw.get("mach_max")),
        critical_mach=_optional_float(raw.get("critical_mach")),
        critical_loading=_optional_str(raw.get("critical_loading")),
        cn_alpha_per_rad=_optional_float(raw.get("cn_alpha_per_rad")),
        cm_alpha_reference_per_rad=_optional_float(
            raw.get("cm_alpha_reference_per_rad")
        ),
        x_cp_m_from_nose=_optional_float(raw.get("x_cp_m_from_nose")),
        x_cg_full_m_from_nose=_optional_float(
            raw.get("x_cg_full_m_from_nose")
        ),
        x_cg_dry_m_from_nose=_optional_float(
            raw.get("x_cg_dry_m_from_nose")
        ),
        static_margin_full_calibers=_optional_float(
            raw.get("static_margin_full_calibers")
        ),
        static_margin_dry_calibers=_optional_float(
            raw.get("static_margin_dry_calibers")
        ),
        static_margin_calibers=_optional_float(raw.get("static_margin_calibers")),
        classification=_optional_str(raw.get("classification")),
        response_type=_optional_str(raw.get("response_type")),
    )


def _build_frg_gain_schedule(raw: Any) -> Optional["FrgGainScheduleSpec"]:
    """Map the ``frg_gain_schedule:`` YAML block → FrgGainScheduleSpec (J-FRG,
    Rule #113). Each authored gain (a scalar ⇒ k/q̄, or a {num, den} rational)
    is normalized to a consistent num/den shape so the wizard renders one form
    + the K(q̄) preview. Mirrors ``fused_reserve_loader._gain_to_num_den``
    (Rule #23). None ⇒ the catalog carries no fused-reserve schedule."""
    if not isinstance(raw, dict):
        return None
    phases_raw = raw.get("phases")
    if not isinstance(phases_raw, dict):
        return None

    def _norm(g: Any) -> Optional["FrgGainSpec"]:
        if g is None:
            return None
        if isinstance(g, dict):
            num = [float(x) for x in (g.get("num") or [])]
            den = [float(x) for x in (g.get("den") or [1.0])]
            return FrgGainSpec(num=num, den=den)
        # plain scalar → the classic q-normalised k/q̄
        return FrgGainSpec(num=[float(g)], den=[0.0, 1.0])

    phases: Dict[str, FrgPhaseGainsSpec] = {}
    for name, page in phases_raw.items():
        if not isinstance(page, dict):
            continue
        phases[str(name)] = FrgPhaseGainsSpec(
            form=str(page.get("form", "none")),
            k_att=_norm(page.get("k_att")),
            k_rate=_norm(page.get("k_rate")),
            k_int=_norm(page.get("k_int")),
            k_roll=_norm(page.get("k_roll")),
            q_floor_pa=_optional_float(page.get("q_floor_pa")) or 1.0,
        )
    return FrgGainScheduleSpec(
        authored_by=_optional_str(raw.get("authored_by")),
        notes=_optional_str(raw.get("notes")),
        phases=phases,
    )


def _build_frg_control_profile(
    raw: Any,
) -> Optional[FrgCausalControlProfileWire]:
    """Validate the reusable FRG vehicle-control policy for API/UI exposure."""
    if raw is None:
        return None
    return FrgCausalControlProfileWire.model_validate(raw)


def _build_frg_terminal_guidance(raw: Any) -> Optional[FrgTerminalWire]:
    """Project catalog frg_guidance.terminal onto the typed operator API."""
    if not isinstance(raw, dict):
        return None
    terminal = raw.get("terminal")
    if not isinstance(terminal, dict):
        return None
    return FrgTerminalWire.model_validate(terminal)


def _build_frg_stage_machine(raw: Any) -> Optional[FrgStageMachineWire]:
    """Project catalog frg_guidance.stage_machine onto the typed operator API.

    These thresholds decide when Boost1/Boost2/midcourse end, so the operator
    must be able to see and fork them beside the per-phase pages they gate
    (Rule #47/#49). The runtime honours an override on frg_params.stage_machine.
    """
    if not isinstance(raw, dict):
        return None
    stage_machine = raw.get("stage_machine")
    if not isinstance(stage_machine, dict):
        return None
    return FrgStageMachineWire.model_validate(stage_machine)


def _build_frg_saturation(raw: Any) -> Optional[FrgSaturationWire]:
    """Expose the same effective saturation block the runtime loader consumes."""
    if not isinstance(raw, dict):
        return None
    block = raw.get("frg_gain_schedule")
    if isinstance(block, dict) and block.get("saturation") is not None:
        return FrgSaturationWire.model_validate(block["saturation"])
    guidance = raw.get("frg_guidance")
    if isinstance(guidance, dict) and guidance.get("saturation") is not None:
        return FrgSaturationWire.model_validate(guidance["saturation"])
    return None


def _build_wing_set(raw: Any) -> Optional["WingSetSpec"]:
    """Map ``geometry.wing_set`` → WingSetSpec (lifting surface). None when
    absent or the wing is degenerate (no count / root chord / span)."""
    if not isinstance(raw, dict):
        return None
    count = _optional_int(raw.get("count"))
    root = _optional_float(raw.get("root_chord_m"))
    span = _optional_float(raw.get("span_m"))
    if not (count and root and span):
        return None
    aero_active = _optional_bool(raw.get("aero_active"))
    return WingSetSpec(
        count=count,
        root_chord_m=root,
        tip_chord_m=_optional_float(raw.get("tip_chord_m")) or 0.0,
        span_m=span,
        sweep_deg=_optional_float(raw.get("sweep_deg")) or 0.0,
        position_from_nose_m=_optional_float(raw.get("position_from_nose_m")) or 0.0,
        incidence_deg=_optional_float(raw.get("incidence_deg")) or 0.0,
        aero_active=aero_active if aero_active is not None else True,
    )


def _build_mission_envelope(raw: Any) -> Optional["MissionEnvelopeSpec"]:
    """Map the derived ``mission_envelope:`` YAML block → MissionEnvelopeSpec.

    Permissive (mirrors ``_build_stability``): absent / non-dict ⇒ None; each
    scalar degrades to None when the tool could not measure it (Rule #38).
    """
    if not isinstance(raw, dict):
        return None

    def _str_list(v: Any) -> List[str]:
        return [str(x) for x in v] if isinstance(v, list) else []

    return MissionEnvelopeSpec(
        status=_optional_str(raw.get("status")),
        allowed_regimes=_str_list(raw.get("allowed_regimes")),
        launch_modes=_str_list(raw.get("launch_modes")),
        air_launch_regime=_optional_str(raw.get("air_launch_regime")),
        air_launch_guidance=_optional_str(raw.get("air_launch_guidance")),
        max_range_m=_optional_float(raw.get("max_range_m")),
        range_limit_kind=_optional_str(raw.get("range_limit_kind")),
        range_basis=_optional_str(raw.get("range_basis")),
        max_altitude_m=_optional_float(raw.get("max_altitude_m")),
        release_altitude_m=_optional_float(raw.get("release_altitude_m")),
        release_speed_mps=_optional_float(raw.get("release_speed_mps")),
        thrust_to_weight=_optional_float(raw.get("thrust_to_weight")),
        # J-ENV-MSIS Phase 5F — Rule #88 disclosure of the measuring column.
        atmosphere_profile_id=_optional_str(raw.get("atmosphere_profile_id")),
    )


def _build_gain_table_design_params(
    raw: object,
) -> Optional["GainTableDesignParams"]:
    """Map the ``design_params:`` sub-block of ``control_gain_table:`` →
    GainTableDesignParams.

    J-GS.2.1. Permissive (mirrors every other ``_build_*`` here): absent /
    non-mapping ⇒ ``None``; each scalar drops to ``None`` when not numeric
    rather than 500-ing the rocket. The block is machine-written by
    ``tools/build_gain_schedule.py`` (J-GS.1.5); the defensive parse keeps
    the catalog GET surface robust against a half-written / hand-edited YAML.
    """
    if not isinstance(raw, dict):
        return None
    return GainTableDesignParams(
        q_attitude=_optional_float(raw.get("q_attitude")),
        q_rate=_optional_float(raw.get("q_rate")),
        r_scale=_optional_float(raw.get("r_scale")),
        dt=_optional_float(raw.get("dt")),
        zeta_inner=_optional_float(raw.get("zeta_inner")),
        loop_gain=_optional_float(raw.get("loop_gain")),
        split_ratio=_optional_float(raw.get("split_ratio")),
        rho=_optional_float(raw.get("rho")),
        delta_max_deg=_optional_float(raw.get("delta_max_deg")),
        include_aero_stiffness=_optional_bool(raw.get("include_aero_stiffness")),
    )


def _build_gain_table_ref(raw: object) -> Optional["GainTableRef"]:
    """Map the ``control_gain_table:`` YAML block → GainTableRef.

    J-GS.2.1. Permissive (mirrors ``_build_recommended_gnc`` /
    ``_build_stability``): returns ``None`` when the block is absent or not
    a mapping, and drops any individually-malformed scalar to ``None`` (or
    its zero default) rather than 500-ing the whole rocket.

    Required fields with no sane default — ``controller_kind`` and ``path``
    — fall back to a NULL block (return ``None``) when missing: a manifest
    that cannot identify the binary it refers to is worse than no manifest.
    This is the same Rule #36 "honest absence" the loader applies to the
    rest of the recommended_gnc surface (an unwriteable scalar becomes
    ``None``, never a fabricated placeholder).
    """
    if not isinstance(raw, dict):
        return None

    controller_kind = _optional_str(raw.get("controller_kind"))
    path = _optional_str(raw.get("path"))
    if controller_kind is None or path is None:
        # An unlabelled manifest with no payload pointer cannot reach the
        # scheduler — drop the whole block rather than ship a half-built
        # GainTableRef the wizard would silently render as "ready".
        return None

    schema_version_raw = _optional_int(raw.get("schema_version"))
    schema_version = schema_version_raw if schema_version_raw is not None else 1

    return GainTableRef(
        schema_version=schema_version,
        controller_kind=controller_kind,
        path=path,
        json_sidecar_path=_optional_str(raw.get("json_sidecar_path")),
        mach_axis=_optional_float_list(raw.get("mach_axis")),
        altitude_axis_m=_optional_float_list(raw.get("altitude_axis_m")),
        mach_count=_optional_int(raw.get("mach_count")) or 0,
        altitude_count=_optional_int(raw.get("altitude_count")) or 0,
        anchor_count=_optional_int(raw.get("anchor_count")) or 0,
        success_count=_optional_int(raw.get("success_count")) or 0,
        failure_count=_optional_int(raw.get("failure_count")) or 0,
        runtime_default=_optional_gain_runtime_default(raw.get("runtime_default")),
        runtime_default_reason=_optional_str(raw.get("runtime_default_reason")),
        design_params=_build_gain_table_design_params(raw.get("design_params")),
        sha256=_optional_str(raw.get("sha256")),
        derived=bool(raw.get("derived", False)),
        derived_at=_optional_str(raw.get("derived_at")),
        derived_by=_optional_str(raw.get("derived_by")),
        derived_from=[
            s for s in (raw.get("derived_from") or [])
            if isinstance(s, str) and s
        ],
    )


def _build_recommended_gnc_program(
    raw: object,
) -> Optional[List["RecommendedGncGuidanceSegment"]]:
    """Map the ``guidance.program:`` YAML list → [RecommendedGncGuidanceSegment].

    J-GNC session 6. Permissive (mirrors every other ``_build_*`` here):
    a non-list ``raw`` (absent / legacy boost-coast-terminal block) → ``None``
    so a pre-program catalog keeps ``program=None`` and its legacy per-phase
    ids; each list entry that is not a mapping with a ``law_id`` is dropped
    rather than 500-ing the rocket (Rule #38 honest projection of an
    already-verified campaign result). An empty list is preserved (``[]``) so
    an unguided ballistic ascent's honest empty program round-trips distinctly
    from a legacy block's ``None``.
    """
    if not isinstance(raw, list):
        return None
    segs: List["RecommendedGncGuidanceSegment"] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        law_id = _optional_str(item.get("law_id"))
        if law_id is None:
            continue
        segs.append(
            RecommendedGncGuidanceSegment(
                law_id=law_id,
                guard=_optional_str(item.get("guard")),
                guard_value=_optional_float(item.get("guard_value")),
                reference_epoch=_optional_str(item.get("reference_epoch")),
                preactivation_policy=_optional_str(
                    item.get("preactivation_policy")),
                reset_policy=_optional_str(item.get("reset_policy")),
                guard_dwell_s=_optional_float(item.get("guard_dwell_s")),
                handoff_type=_optional_str(item.get("handoff_type")),
                handoff_duration_s=_optional_float(
                    item.get("handoff_duration_s")),
                handoff_slew_rate_mps3=_optional_float(
                    item.get("handoff_slew_rate_mps3")),
            )
        )
    return segs


def _build_recommended_gnc(raw: object) -> Optional["RecommendedGnc"]:
    """Map the derived ``recommended_gnc:`` YAML block → RecommendedGnc.

    J-GNC.2.1. Permissive — mirrors ``_build_stability`` / ``_build_capabilities``:
    returns ``None`` when the block is absent or not a mapping, and drops any
    individually-malformed scalar to ``None`` (or an empty list) rather than
    500-ing the whole rocket. The block is machine-written by
    ``tools/gnc_design_campaign.py`` (J-GNC.2.4); the defensive parse keeps the
    catalog GET surface robust against a half-written / hand-edited YAML.

    J-GS.2.1 additive: also parses the optional ``control_gain_table:``
    sub-block into ``RecommendedGnc.control_gain_table`` (Rule #24 — pre-
    J-GS rockets that omit the block keep getting ``None``, bit-exact with
    the legacy single-point controller path).
    """
    if not isinstance(raw, dict):
        return None

    guidance_raw = raw.get("guidance")
    guidance = (
        RecommendedGncGuidance(
            boost=_optional_str(guidance_raw.get("boost")),
            coast=_optional_str(guidance_raw.get("coast")),
            terminal=_optional_str(guidance_raw.get("terminal")),
            program=_build_recommended_gnc_program(guidance_raw.get("program")),
        )
        if isinstance(guidance_raw, dict)
        else None
    )

    engagement_raw = raw.get("engagement")
    engagement = (
        RecommendedGncEngagement(
            launch_pitch_deg=_optional_float(engagement_raw.get("launch_pitch_deg")),
            target_ned=_optional_float_list(engagement_raw.get("target_ned")),
            success_radius_m=_optional_float(engagement_raw.get("success_radius_m")),
        )
        if isinstance(engagement_raw, dict)
        else None
    )

    acceptance_raw = raw.get("acceptance")
    acceptance = (
        RecommendedGncAcceptance(
            intercept=_optional_str(acceptance_raw.get("intercept")),
            # F-7: canonical name is `miss_m`. The legacy `min_range_m`
            # fallback keeps the endpoint compatible with any older
            # catalog YAML that has not yet been regenerated through
            # `tools/write_recommended_gnc.py --write`. Post-J-F7
            # regen all 38 catalog YAMLs publish `miss_m` directly so
            # this fallback is dead code on the canonical fleet — kept
            # as a defensive ladder for external/cloned catalogs.
            miss_m=_optional_float(
                acceptance_raw.get("miss_m")
                if acceptance_raw.get("miss_m") is not None
                else acceptance_raw.get("min_range_m")
            ),
            gain_margin_db=_optional_float(acceptance_raw.get("gain_margin_db")),
            phase_margin_deg=_optional_float(acceptance_raw.get("phase_margin_deg")),
            note=_optional_str(acceptance_raw.get("note")),
        )
        if isinstance(acceptance_raw, dict)
        else None
    )

    # J-CAT-NAV-TUNING (2026-06-12) — defensive parse mirroring the rest of
    # this builder. A non-mapping ⇒ None (block silently dropped, run falls
    # back to C++ canonical defaults — bit-exact pre-J-CAT-NAV-TUNING).
    # ``_optional_float_list`` already drops non-numerics to keep the catalog
    # GET surface 200 even on a half-written block (Rule #13).
    navigation_tuning_raw = raw.get("navigation_tuning")
    navigation_tuning = (
        RecommendedGncNavigationTuning(
            ekf_q_diag=(
                _optional_float_list(navigation_tuning_raw.get("ekf_q_diag"))
                or None
            ),
            ekf_r_diag=(
                _optional_float_list(navigation_tuning_raw.get("ekf_r_diag"))
                or None
            ),
            **{
                field: navigation_tuning_raw.get(field)
                for field in (
                    "ekf15_cov_floor_att_rad",
                    "ekf15_cov_floor_gyro_bias_rad_s",
                    "ekf15_cov_floor_accel_bias_m_s2",
                    "ekf15_velocity_attitude_aoa_tol_rad",
                    "ekf15_velocity_attitude_min_speed_m_s",
                    "ekf15_gravity_leveling_accel_tol_m_s2",
                    "ekf15_gravity_leveling_sigma_m_s2",
                    "ekf15_reacquire_att_sigma_rad",
                    "ekf15_reacquire_gyro_bias_sigma_rad_s",
                    "ekf15_reacquire_rejection_accum_threshold",
                    "ekf15_reacquire_rejection_decay",
                )
                if navigation_tuning_raw.get(field) is not None
            },
        )
        if isinstance(navigation_tuning_raw, dict)
        else None
    )

    guidance_tuning_raw = raw.get("guidance_tuning")
    guidance_tuning = (
        RecommendedGncGuidanceTuning(
            pn_gain=_optional_bounded_float(
                guidance_tuning_raw.get("pn_gain"),
                minimum=2.0,
                maximum=10.0,
                minimum_strict=True,
            ),
            accel_cmd_max=_optional_bounded_float(
                guidance_tuning_raw.get("accel_cmd_max"),
                minimum=0.0,
                maximum=500.0,
                minimum_strict=True,
            ),
            los_rate_filter_cutoff_hz=_optional_bounded_float(
                guidance_tuning_raw.get("los_rate_filter_cutoff_hz"),
                minimum=0.0,
                maximum=500.0,
                minimum_strict=False,
            ),
            optimal_pn_n_prime=_optional_bounded_float(
                guidance_tuning_raw.get("optimal_pn_n_prime"),
                minimum=2.0,
                maximum=10.0,
                minimum_strict=False,
            ),
            cruise_altitude_m=_optional_bounded_float(
                guidance_tuning_raw.get("cruise_altitude_m"),
                minimum=0.0,
                maximum=30000.0,
                minimum_strict=False,
            ),
            boost_alt_hold_altitude_m=_optional_bounded_float(
                guidance_tuning_raw.get("boost_alt_hold_altitude_m"),
                minimum=0.0,
                maximum=60000.0,
                minimum_strict=False,
            ),
            impact_angle_deg=_optional_bounded_float(
                guidance_tuning_raw.get("impact_angle_deg"),
                minimum=-90.0,
                maximum=90.0,
                minimum_strict=False,
            ),
            tau_bias_s=_optional_bounded_float(
                guidance_tuning_raw.get("tau_bias_s"),
                minimum=0.0,
                maximum=120.0,
                minimum_strict=True,
            ),
            pn_biased_k_att_rad_per_mps2=_optional_bounded_float(
                guidance_tuning_raw.get("pn_biased_k_att_rad_per_mps2"),
                minimum=0.0,
                maximum=1.0,
                minimum_strict=False,
            ),
            pn_biased_att_bias_limit_rad=_optional_bounded_float(
                guidance_tuning_raw.get("pn_biased_att_bias_limit_rad"),
                minimum=0.0,
                maximum=1.57,
                minimum_strict=False,
            ),
            boost_alt_hold_direct_fin_output=(
                bool(guidance_tuning_raw.get("boost_alt_hold_direct_fin_output"))
                if guidance_tuning_raw.get("boost_alt_hold_direct_fin_output")
                is not None
                else None
            ),
            # J-QABTHAH1-BOOSTPID-WIRE (2026-07-09) — project the boost-alt-hold
            # PID gains + saturation limit so the catalog's verified kp/cmd_limit
            # reach the run wire instead of collapsing to C++ defaults (Rule #55
            # + Rule #99). Envelopes mirror the GuidanceTuning field bounds.
            boost_alt_hold_kp=_optional_bounded_float(
                guidance_tuning_raw.get("boost_alt_hold_kp"),
                minimum=0.001,
                maximum=2.0,
                minimum_strict=False,
            ),
            boost_alt_hold_ki=_optional_bounded_float(
                guidance_tuning_raw.get("boost_alt_hold_ki"),
                minimum=0.0,
                maximum=1.0,
                minimum_strict=False,
            ),
            boost_alt_hold_kd=_optional_bounded_float(
                guidance_tuning_raw.get("boost_alt_hold_kd"),
                minimum=0.0,
                maximum=2.0,
                minimum_strict=False,
            ),
            boost_alt_hold_cmd_limit_rad=_optional_bounded_float(
                guidance_tuning_raw.get("boost_alt_hold_cmd_limit_rad"),
                minimum=0.01,
                maximum=1.0,
                minimum_strict=False,
            ),
            # J-QABTHAH1-BOOST-RATE-LOOP (2026-07-10) — inner pitch-rate damping
            # gain (see RecommendedGuidanceTuning field docstring).
            boost_alt_hold_k_rate_damp=_optional_bounded_float(
                guidance_tuning_raw.get("boost_alt_hold_k_rate_damp"),
                minimum=0.0,
                maximum=1.0,
                minimum_strict=False,
            ),
            pitch_program_mode=_optional_str(
                guidance_tuning_raw.get("pitch_program_mode")
            ),
        )
        if isinstance(guidance_tuning_raw, dict)
        else None
    )

    actuator_model_raw = raw.get("actuator_model")
    actuator_model: Optional[RecommendedGncActuatorModel] = None
    if isinstance(actuator_model_raw, dict):
        fin_servo_raw = actuator_model_raw.get("fin_servo_model")
        delta_min_deg = (
            _optional_float(fin_servo_raw.get("delta_min_deg"))
            if isinstance(fin_servo_raw, dict)
            else None
        )
        if (
            delta_min_deg is None
            or not math.isfinite(delta_min_deg)
            or delta_min_deg < -90.0
            or delta_min_deg >= 0.0
        ):
            delta_min_deg = None
        fin_servo_model = (
            RecommendedGncFinServoModel(
                tau_servo_s=_optional_bounded_float(
                    fin_servo_raw.get("tau_servo_s"),
                    minimum=0.0,
                    maximum=1.0,
                    minimum_strict=True,
                ),
                delta_max_deg=_optional_bounded_float(
                    fin_servo_raw.get("delta_max_deg"),
                    minimum=0.0,
                    maximum=90.0,
                    minimum_strict=True,
                ),
                delta_min_deg=delta_min_deg,
                rate_max_dps=_optional_bounded_float(
                    fin_servo_raw.get("rate_max_dps"),
                    minimum=0.0,
                    maximum=2000.0,
                    minimum_strict=True,
                ),
            )
            if isinstance(fin_servo_raw, dict)
            else None
        )
        rcs_raw = actuator_model_raw.get("rcs_config")
        actuator_model = RecommendedGncActuatorModel(
            has_tvc=_optional_bool(actuator_model_raw.get("has_tvc")),
            has_rcs=_optional_bool(actuator_model_raw.get("has_rcs")),
            rcs_config=dict(rcs_raw) if isinstance(rcs_raw, dict) else None,
            fin_servo_model=fin_servo_model,
        )

    # J-FINALLOC-UI-CATALOG — defensive parse of the optional
    # ``recommended_gnc.allocation_tuning`` block. Passing an invalid vector
    # (wrong length, out-of-envelope, NaN) collapses the tuning to ``None``
    # so the run falls back to C++ defaults (Rule #13 fail-loud on validation).
    allocation_tuning_raw = raw.get("allocation_tuning")
    allocation_tuning: Optional[RecommendedGncAllocationTuning] = None
    if isinstance(allocation_tuning_raw, dict):
        def _finite_vec4(seq: object) -> Optional[List[float]]:
            if not isinstance(seq, (list, tuple)) or len(seq) != 4:
                return None
            out: List[float] = []
            for v in seq:
                if not isinstance(v, (int, float)) or isinstance(v, bool):
                    return None
                fv = float(v)
                if not math.isfinite(fv):
                    return None
                out.append(fv)
            return out
        trim = _finite_vec4(allocation_tuning_raw.get("fin_delta_trim_deg"))
        if trim is not None and any(abs(v) > 30.0 for v in trim):
            trim = None
        scale = _finite_vec4(allocation_tuning_raw.get("fin_delta_scale"))
        if scale is not None and any((v < 0.0 or v > 3.0) for v in scale):
            scale = None
        try:
            allocation_tuning = RecommendedGncAllocationTuning(
                fin_q_dyn_floor_pa=_optional_bounded_float(
                    allocation_tuning_raw.get("fin_q_dyn_floor_pa"),
                    minimum=0.0,
                    maximum=1_000_000.0,
                    minimum_strict=False,
                ),
                fin_delta_trim_deg=trim,
                fin_delta_scale=scale,
                tvc_l_arm_m=_optional_bounded_float(
                    allocation_tuning_raw.get("tvc_l_arm_m"),
                    minimum=0.0,
                    maximum=10.0,
                    minimum_strict=True,
                ),
                tvc_gimbal_max_deg=_optional_bounded_float(
                    allocation_tuning_raw.get("tvc_gimbal_max_deg"),
                    minimum=0.0,
                    maximum=30.0,
                    minimum_strict=True,
                ),
                tvc_thrust_floor_n=_optional_bounded_float(
                    allocation_tuning_raw.get("tvc_thrust_floor_n"),
                    minimum=0.0,
                    maximum=100_000.0,
                    minimum_strict=False,
                ),
                rcs_moment_per_thruster_nm=_optional_bounded_float(
                    allocation_tuning_raw.get("rcs_moment_per_thruster_nm"),
                    minimum=0.0,
                    maximum=10_000.0,
                    minimum_strict=True,
                ),
                rcs_deadband_nm=_optional_bounded_float(
                    allocation_tuning_raw.get("rcs_deadband_nm"),
                    minimum=0.0,
                    maximum=10_000.0,
                    minimum_strict=False,
                ),
            )
        except (ValueError, TypeError):
            allocation_tuning = None

    return RecommendedGnc(
        derived=bool(raw.get("derived", False)),
        derived_at=_optional_str(raw.get("derived_at")),
        derived_by=_optional_str(raw.get("derived_by")),
        status=_optional_str(raw.get("status")),
        navigation=_optional_str(raw.get("navigation")),
        control=_optional_str(raw.get("control")),
        allocation=_optional_str(raw.get("allocation")),
        gnc_mode=(
            raw.get("gnc_mode")
            if raw.get("gnc_mode") in {"separated", "fused_reserve"}
            else None
        ),
        guidance=guidance,
        engagement=engagement,
        acceptance=acceptance,
        control_gain_table=_build_gain_table_ref(raw.get("control_gain_table")),
        navigation_tuning=navigation_tuning,
        guidance_tuning=guidance_tuning,
        actuator_model=actuator_model,
        allocation_tuning=allocation_tuning,
        control_tuning=_build_control_tuning(raw.get("control_tuning")),
        control_tuning_contract=_build_control_tuning_contract(
            raw.get("control_tuning_contract")
        ),
    )


def _build_control_tuning(raw: object) -> Optional[Dict[str, Any]]:
    """Defensive parse of ``recommended_gnc.control_tuning`` → numeric dict.

    J-CAT-CONTROL wire-gap closure: pre-fix, ``_build_recommended_gnc`` never
    populated ``RecommendedGnc.control_tuning``, so the ``/recommended-gnc``
    endpoint silently DROPPED the catalog tuning the scenario projection
    (``catalog_scenarios._gnc_draft``) forwards — the fresh-seed wizard path
    (``applyRecommended`` → ``gncSpecToDraft``) then seeded C++ defaults
    instead of the catalog recipe (an F55-class wire-helper omission).
    Numeric values pass through; the ``alt_hold_direct_fin_output`` OUTPUT-MODE
    flag (J-CTRL-ALT-HOLD-MIGRATION — the ONLY boolean key in the block) is
    coerced to its 0.0/1.0 wire form so it survives the ``Dict[str, float]``
    channel and the frontend ``gncSpecToDraft`` (which reads it via ``num()``
    → ``directFinOutput = raw !== 0``) can re-hydrate the control-card
    checkbox. Pre-fix this bool was dropped by the ``not isinstance(bool)``
    guard, so the migrated Qabthah1 direct-fin checkbox never auto-enabled
    from the catalog. Other non-numeric values are dropped per-key
    (permissive, mirrors the rest of this builder — Rule #13 on the catalog
    GET surface means 200-with-honest-subset, never a 500 on one bad key).
    """
    if not isinstance(raw, dict):
        return None
    out: Dict[str, Any] = {}
    for key, value in raw.items():
        # bool is a subclass of int — check it FIRST and emit the 0/1 wire
        # form so the direct-fin OUTPUT-MODE flag reaches the frontend.
        if isinstance(value, bool):
            out[str(key)] = 1.0 if value else 0.0
        elif isinstance(value, (int, float)):
            out[str(key)] = float(value)
    return out or None


def _build_control_tuning_contract(
    raw: object,
) -> Optional["RecommendedGncControlTuningContract"]:
    """Defensive parse of ``recommended_gnc.control_tuning_contract``."""
    if not isinstance(raw, dict):
        return None
    materialized_from = raw.get("materialized_from")
    expert_policy = raw.get("expert_policy")
    inherits = raw.get("inherits_cpp_default")
    campaign_authored = raw.get("campaign_authored")
    return RecommendedGncControlTuningContract(
        controller=_optional_str(raw.get("controller")),
        completeness=_optional_str(raw.get("completeness")),
        materialized_from=(
            dict(materialized_from) if isinstance(materialized_from, dict) else None
        ),
        inherits_cpp_default=(
            [str(x) for x in inherits] if isinstance(inherits, list) else None
        ),
        expert_policy=(
            dict(expert_policy) if isinstance(expert_policy, dict) else None
        ),
        campaign_authored=(
            [str(x) for x in campaign_authored]
            if isinstance(campaign_authored, list)
            else None
        ),
    )


def _build_recommended_mission(raw: object) -> Optional["RecommendedMission"]:
    """Map the derived ``recommended_mission:`` YAML block → RecommendedMission.

    J-MIS.2.1. Permissive — mirrors ``_build_recommended_gnc`` /
    ``_build_stability``: returns ``None`` when the block is absent or not a
    mapping, and drops any individually-malformed scalar to ``None`` rather
    than 500-ing the whole rocket. The block is machine-written by
    ``tools/mission_design_campaign.py`` (J-MIS.2.x); the defensive parse
    keeps the catalog GET surface robust against a half-written / hand-edited
    YAML.
    """
    if not isinstance(raw, dict):
        return None

    target_raw = raw.get("target")
    target_position_raw = (
        target_raw.get("position_ned_m") if isinstance(target_raw, dict) else None
    )
    target_position_values = (
        [_optional_float(value) for value in target_position_raw]
        if isinstance(target_position_raw, list) and len(target_position_raw) == 3
        else []
    )
    target_position_ned_m = (
        tuple(float(value) for value in target_position_values)
        if len(target_position_values) == 3
        and all(value is not None and math.isfinite(value) for value in target_position_values)
        else None
    )
    target = (
        RecommendedMissionTarget(
            range_m=_optional_float(target_raw.get("range_m")),
            cross_m=_optional_float(target_raw.get("cross_m")),
            altitude_m=_optional_float(target_raw.get("altitude_m")),
            position_ned_m=target_position_ned_m,
        )
        if isinstance(target_raw, dict)
        else None
    )

    launch_raw = raw.get("launch")
    if isinstance(launch_raw, dict):
        # J-OPERATOR-QABTHAH1-SANAA (2026-06-05) — optional geographic
        # launch site block. Backward-compatible: absent ⇒ site stays None
        # and the wizard falls back to its existing freshMissionDraft path.
        site_raw = launch_raw.get("site")
        site = (
            RecommendedMissionLaunchSite(
                siteName=_optional_str(site_raw.get("siteName")),
                country=_optional_str(site_raw.get("country")),
                lat_deg=_optional_float(site_raw.get("lat_deg")),
                lon_deg=_optional_float(site_raw.get("lon_deg")),
                alt_m=_optional_float(site_raw.get("alt_m")),
            )
            if isinstance(site_raw, dict)
            else None
        )
        # J-MIS-LAUNCHER-BASELINE-DEFAULT (2026-06-05) — optional verified
        # launcher archetype (Rule #18 default declared in the top-level
        # `launch.launcher_type` YAML block; surfaced here so the Stage-2
        # sandbox baseline reflects it and the operator's first click on
        # the rocket's actual default does NOT trigger a false-positive
        # `<unset> → free_body` modification badge). Permissive parse
        # (same policy as `_build_launch`): an unknown value drops to
        # None rather than 500-ing the catalog GET — Rule #36 honest
        # absence, never fabricate an archetype.
        launcher_raw = _optional_str(launch_raw.get("launcher_type"))
        launcher_type = (
            launcher_raw
            if launcher_raw is not None
            and launcher_raw in _CANONICAL_LAUNCHER_ARCHETYPES
            else None
        )
        launch = RecommendedMissionLaunch(
            mode=_optional_str(launch_raw.get("mode")),
            elevation_deg=_optional_float(launch_raw.get("elevation_deg")),
            azimuth_deg=_optional_float(launch_raw.get("azimuth_deg")),
            aiming_azimuth_offset_deg=_optional_float(
                launch_raw.get("aiming_azimuth_offset_deg")
            ),
            site=site,
            launcher_type=launcher_type,
            # J-RAJ-ATM-PIN (2026-07-17) — optional per-rocket atmosphere
            # climatology (permissive: absent ⇒ None ⇒ wizard auto-derives).
            atmosphere_profile_id=_optional_str(
                launch_raw.get("atmosphere_profile_id")
            ),
            launcher_config=(
                dict(launch_raw["launcher_config"])
                if isinstance(launch_raw.get("launcher_config"), dict)
                else None
            ),
            carrier_altitude_m=_optional_float(
                launch_raw.get("carrier_altitude_m")
            ),
            carrier_speed_mps=_optional_float(launch_raw.get("carrier_speed_mps")),
            carrier_heading_deg=_optional_float(
                launch_raw.get("carrier_heading_deg")
            ),
            carrier_pitch_deg=_optional_float(launch_raw.get("carrier_pitch_deg")),
            carrier_bank_deg=_optional_float(launch_raw.get("carrier_bank_deg")),
            release_pitch_offset_deg=_optional_float(
                launch_raw.get("release_pitch_offset_deg")
            ),
            release_heading_offset_deg=_optional_float(
                launch_raw.get("release_heading_offset_deg")
            ),
            release_separation_mps=_optional_float(
                launch_raw.get("release_separation_mps")
            ),
            drop_delay_s=_optional_float(launch_raw.get("drop_delay_s")),
        )
    else:
        launch = None

    acceptance_raw = raw.get("acceptance")
    acceptance = (
        RecommendedMissionAcceptance(
            metric=_optional_str(acceptance_raw.get("metric")),
            miss_m=_optional_float(acceptance_raw.get("miss_m")),
            success_radius_m=_optional_float(acceptance_raw.get("success_radius_m")),
            within_envelope=_optional_bool(acceptance_raw.get("within_envelope")),
        )
        if isinstance(acceptance_raw, dict)
        else None
    )

    simulation_raw = raw.get("simulation")
    simulation = (
        RecommendedMissionSimulation(
            dt_s=_optional_float(simulation_raw.get("dt_s")),
            duration_s=_optional_float(simulation_raw.get("duration_s")),
            history_min_dt_s=_optional_float(
                simulation_raw.get("history_min_dt_s")
            ),
        )
        if isinstance(simulation_raw, dict)
        else None
    )

    return RecommendedMission(
        derived=bool(raw.get("derived", False)),
        derived_at=_optional_str(raw.get("derived_at")),
        derived_by=_optional_str(raw.get("derived_by")),
        status=_optional_str(raw.get("status")),
        archetype=_optional_str(raw.get("archetype")),
        regime=_optional_str(raw.get("regime")),
        target=target,
        launch=launch,
        simulation=simulation,
        acceptance=acceptance,
    )


def rocket_stability_classification(rocket_id: str) -> Optional[str]:
    """Return a catalog rocket's DERIVED stability classification, or ``None``.

    Reads the ``stability.classification`` block written by
    ``tools/compute_rocket_stability.py`` (CN/CM slope envelope). ``None`` for an
    unknown / synthetic preset or a rocket whose YAML predates the derivation —
    the run-path physics-compat collector treats ``None`` as "skip the check"
    (permissive, sandbox-safe). This is the SAME source the Stage 3.4 wizard
    filter reads via ``GET /rockets/{id}/properties`` → ``stability`` (J-R7.RULE18
    B2/B3 agree — Rule #14/#18).
    """
    if not isinstance(rocket_id, str) or not rocket_id:
        return None
    entry = _catalog().get(rocket_id)
    if entry is None:
        return None
    top_yaml = entry.rocket_dir / "rocket_properties.yaml"
    if not top_yaml.is_file():
        return None
    raw = _load_meta_block(top_yaml)
    stab = raw.get("stability") if isinstance(raw, dict) else None
    if not isinstance(stab, dict):
        return None
    cls = stab.get("classification")
    return cls if isinstance(cls, str) and cls else None


@router.get("/{rocket_id}/recommended-gnc", response_model=RecommendedGnc)
def get_recommended_gnc(rocket_id: str) -> RecommendedGnc:
    """Return the derived recommended GNC stack for a rocket (J-GNC.2.x).

    The ``recommended_gnc`` block is written into the rocket's
    ``rocket_properties.yaml`` by ``tools/gnc_design_campaign.py`` after a
    verified Phase-1 design pass (Rule #18 derive-cache-verify). The wizard
    GETs this to preload a known-good, intercept-verified GNC config when a
    catalog rocket is cloned, instead of starting from zero seeds.

    Rule #13 (fail-loud): two distinct 404s, never a silent empty 200 the
    caller might mistake for "no GNC needed" —

    * unknown rocket id → ``404 unknown rocket: <id>``
    * known rocket with no verified stack yet → ``404 ... has no
      recommended_gnc block ...`` so the wizard falls back to canonical GNC
      defaults explicitly.
    """
    entry = _catalog().get(rocket_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"unknown rocket: {rocket_id}")

    top_yaml = entry.rocket_dir / "rocket_properties.yaml"
    raw = _load_meta_block(top_yaml) if top_yaml.is_file() else {}
    recommended = _build_recommended_gnc(raw.get("recommended_gnc"))
    if recommended is None:
        raise HTTPException(
            status_code=404,
            detail=(
                f"rocket '{rocket_id}' has no recommended_gnc block — run "
                f"tools/gnc_design_campaign.py --write to derive one, or fall "
                f"back to canonical GNC defaults."
            ),
        )
    return recommended


@router.get("/{rocket_id}/recommended-mission", response_model=RecommendedMission)
def get_recommended_mission(rocket_id: str) -> RecommendedMission:
    """Return the derived recommended mission profile for a rocket (J-MIS.2.x).

    The ``recommended_mission`` block is written into the rocket's
    ``rocket_properties.yaml`` by ``tools/mission_design_campaign.py`` after
    a verified Phase-1 mission-design pass (Rule #18 derive-cache-verify).
    The wizard GETs this to preload a known-good, envelope-verified
    engagement (target geometry + launch setup) when a catalog rocket is
    cloned, instead of authoring a mission from scratch.

    Rule #13 (fail-loud): two distinct 404s, never a silent empty 200 the
    caller might mistake for "no mission needed" —

    * unknown rocket id → ``404 unknown rocket: <id>``
    * known rocket with no verified profile yet → ``404 ... has no
      recommended_mission block ...`` so the wizard falls back to manual
      mission authoring explicitly.
    """
    entry = _catalog().get(rocket_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"unknown rocket: {rocket_id}")

    top_yaml = entry.rocket_dir / "rocket_properties.yaml"
    raw = _load_meta_block(top_yaml) if top_yaml.is_file() else {}
    recommended = _build_recommended_mission(raw.get("recommended_mission"))
    if recommended is None:
        raise HTTPException(
            status_code=404,
            detail=(
                f"rocket '{rocket_id}' has no recommended_mission block — run "
                f"tools/mission_design_campaign.py --write to derive one, or "
                f"fall back to manual mission authoring."
            ),
        )
    launch_raw = (
        raw.get("recommended_mission", {}).get("launch")
        if isinstance(raw.get("recommended_mission"), dict)
        else None
    )
    site_raw = launch_raw.get("site") if isinstance(launch_raw, dict) else None
    if (
        recommended.launch is not None
        and recommended.launch.site is not None
        and isinstance(site_raw, dict)
    ):
        # Keep the standalone recommended-mission button/baseline on the same
        # effective launch-site contract as POST /scenarios/from-catalog.
        # Local import avoids a module-level cycle (catalog_scenarios owns the
        # projection and imports this catalog parser).
        from .catalog_scenarios import _catalog_launch_site_draft

        effective = _catalog_launch_site_draft(
            site_raw,
            launch_mode=recommended.launch.mode,
        )
        effective_site = RecommendedMissionLaunchSite(
            siteName=_optional_str(effective.get("siteName")),
            country=_optional_str(effective.get("country")),
            lat_deg=_optional_float(effective.get("lat_deg")),
            lon_deg=_optional_float(effective.get("lon_deg")),
            alt_m=_optional_float(effective.get("alt_m")),
            altitude_mode=effective.get("altitudeMode"),
            elevation_provenance=(
                dict(effective["elevationProvenance"])
                if isinstance(effective.get("elevationProvenance"), dict)
                else None
            ),
        )
        recommended = recommended.model_copy(
            update={
                "launch": recommended.launch.model_copy(
                    update={"site": effective_site}
                )
            }
        )
    return recommended


@router.get("/{rocket_id}/thrust-curve", response_model=ThrustCurve)
def get_thrust_curve(
    rocket_id: str,
    stage: Optional[str] = Query(
        default=None,
        description="Stage id; defaults to booster (``main`` or ``stage1``).",
    ),
) -> ThrustCurve:
    """Return the thrust profile for one stage of a rocket."""
    entry = _catalog().get(rocket_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"unknown rocket: {rocket_id}")

    stage_paths = _resolve_stage(entry, stage)
    points, burn_time, peak, total_impulse = _load_stage_thrust_curve(stage_paths)
    if not math.isfinite(total_impulse):
        raise HTTPException(
            status_code=500,
            detail=f"non-finite total impulse for {rocket_id}/{stage_paths.stage_id}",
        )

    return ThrustCurve(
        id=entry.rocket_id,
        stage=stage_paths.stage_id,
        points=points,
        burn_time_s=burn_time,
        peak_thrust_n=peak,
        total_impulse_n_s=total_impulse,
    )


# ---------------------------------------------------------------------------
# J-CINEMA.1.1-AERO-C — WASM aero config endpoint (Option C closure).
#
# Reuses ``_load_yaml`` (mass + inertia + geometry) and
# ``presets._load_aero_coeffs_csv`` (aero grid) so the Cinema's in-browser
# Simulator receives BYTE-IDENTICAL data to what the REST ``/api/runs``
# path consumes (Rule #23 single source of truth). The endpoint is read-only
# + non-mutating, so it does NOT need Rule #66/#67/#70/#71 discipline.
# It DOES need Rule #92 runtime catalog integrity (catalog tampering between
# CI and runtime is the F92 fault class — and this endpoint is exactly the
# kind of pre-sign read path Rule #92 was founded to guard).
# ---------------------------------------------------------------------------


def _read_booster_burn_time_s(rocket_dir: Path, thrust_curve_path: Path) -> float:
    """Resolve the booster burn time from the catalog YAML, falling back to
    the thrust-curve CSV if the YAML's ``solid.burn_time_s`` block is absent.

    Mirrors the resolution order ``presets.build_simulator`` uses so the
    Cinema's in-browser Simulator can't desynchronise from the REST run path
    on this scalar.
    """
    top_yaml = rocket_dir / "rocket_properties.yaml"
    if top_yaml.is_file():
        try:
            raw_top = yaml.safe_load(top_yaml.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError):
            raw_top = None
        if isinstance(raw_top, dict):
            stages_raw = raw_top.get("stages")
            if isinstance(stages_raw, list):
                for stage in stages_raw:
                    if not isinstance(stage, dict):
                        continue
                    for kind_key in ("solid", "liquid", "hybrid"):
                        block = stage.get(kind_key)
                        if isinstance(block, dict):
                            bt = block.get("burn_time_s")
                            if isinstance(bt, (int, float)) and bt > 0:
                                return float(bt)

    # Fallback: derive from the thrust curve. Reused for v1 catalogs that
    # pre-date the inline ``solid.burn_time_s`` block.
    _, burn_time_s, _, _ = _load_thrust_curve(thrust_curve_path)
    if burn_time_s <= 0:
        raise ValueError(
            f"burn_time_s could not be resolved for booster at "
            f"{rocket_dir}: YAML block absent and thrust curve burn "
            f"derivation yielded {burn_time_s}"
        )
    return float(burn_time_s)


def _read_full_cg_x_m(rocket_dir: Path, fallback_cg_x_m: float) -> float:
    """Read the propellant-full axial CG from the top YAML, falling back to
    the dry CG when the catalog does not declare a separate full-tank CG
    (bit-exact backward compat with single-CG catalogs).
    """
    top_yaml = rocket_dir / "rocket_properties.yaml"
    if not top_yaml.is_file():
        return fallback_cg_x_m
    try:
        raw = yaml.safe_load(top_yaml.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return fallback_cg_x_m
    if not isinstance(raw, dict):
        return fallback_cg_x_m
    mass = raw.get("mass")
    if not isinstance(mass, dict):
        return fallback_cg_x_m
    resolved = resolve_full_cg_x(mass, fallback_dry_cg_x_m=fallback_cg_x_m)
    if resolved != fallback_cg_x_m or "cg_full_body_m" in mass or "cg_propellant_body_m" in mass:
        return resolved
    # Stage-level fallback for legacy manifests without a root mass CG.
    stages_raw = raw.get("stages")
    if isinstance(stages_raw, list) and stages_raw:
        first = stages_raw[0]
        if isinstance(first, dict):
            stage_mass = first.get("mass")
            if isinstance(stage_mass, dict):
                return resolve_full_cg_x(
                    stage_mass, fallback_dry_cg_x_m=fallback_cg_x_m
                )
    return fallback_cg_x_m


@router.get("/{rocket_id}/wasm-aero-config", response_model=WasmAeroConfig)
def get_wasm_aero_config(rocket_id: str) -> WasmAeroConfig:
    """Return catalog-truth aero + inertia for the in-browser Cinema simulator.

    Closes MOCK_DEBT::cinema-live-aero-from-default-factory-synthetic (Option
    C) for SAVED vehicles. Cinema fetches this when ``useVehicleStore.serverId``
    is non-null + the vehicle is signed; the WASM
    ``createSimulatorFromSpecAndAero`` then rebuilds the in-browser Simulator
    with the same aero CSV the REST ``/api/runs`` path consumes (Rule #51
    cross-source KPI parity + Rule #85 visual-physics coupling promoted from
    `advisory_banner` → `spec_in_constructor`).

    Unsaved drafts (no ``serverId``) skip this fetch — Cinema stays on the
    J-CINEMA.1.2 scalar-only path (Option د) with the Rule #85 advisory
    banner visible. Saving the draft enables this endpoint.

    Fail-loud contract (Rule #13):
      * 404 — unknown rocket (matches existing ``/properties`` behavior)
      * 422 — catalog ``aero_coeffs.csv`` missing or malformed (no silent
        synthetic fall-back — the endpoint EXISTS to deliver catalog truth,
        falling back would defeat the purpose)
      * 503 — runtime catalog integrity check failed (Rule #92 — tampering
        detected between the last CI verify and this runtime read)

    @req SR-CINEMA-AERO-001
    """
    entry = _catalog().get(rocket_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"unknown rocket: {rocket_id}")

    # Rule #92 — runtime catalog integrity check BEFORE reading any CSV.
    # Mirrors ``presets.build_simulator_with_aero_report`` so this read path
    # gets the same tampering protection the REST run path enjoys.
    from . import catalog_integrity  # noqa: PLC0415 — lazy: mirrors presets.py pattern
    try:
        catalog_integrity.ensure_verified_for_run(rocket_id)
    except catalog_integrity.CatalogTamperedError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "message": "cannot load wasm aero config: catalog tampered",
                "reason": str(exc),
                "rule": "Rule #92 — Runtime Catalog Integrity Discipline",
                "rocket_id": rocket_id,
                "remediation": (
                    "Regenerate the manifest via "
                    "`python3 tools/build_catalog_manifest.py --write` "
                    "after reviewing the diff vs the last CI-verified state."
                ),
            },
        ) from exc
    except catalog_integrity.CatalogManifestMissingError as exc:
        # Production deploys with JIHAD_CATALOG_RUNTIME_STRICT raise here;
        # dev shells without the strict env get a silent no-op (lax mode).
        # Either way, we let the exception propagate so the operator gets a
        # structured 503 instead of a generic 500.
        raise HTTPException(
            status_code=503,
            detail={
                "message": "cannot load wasm aero config: catalog manifest missing",
                "reason": str(exc),
                "rule": "Rule #92 — Runtime Catalog Integrity Discipline",
                "rocket_id": rocket_id,
                "remediation": (
                    "Build the manifest via "
                    "`python3 tools/build_catalog_manifest.py --write` "
                    "or unset JIHAD_CATALOG_RUNTIME_STRICT for dev shells."
                ),
            },
        ) from exc

    # Mass + inertia + geometry from the booster YAML (same loader the
    # `/properties` endpoint uses — Rule #23 reuse, single _YamlProps shape).
    props = _load_yaml(entry.booster.yaml_path)

    # Aero grid — fail-loud if absent / malformed (Rule #13). This endpoint
    # EXISTS to deliver catalog truth; a silent synthetic fall-back would be
    # the exact F92 hazard Rule #92 was founded to prevent (tampered CSV
    # accepted as ground truth).
    aero_csv = entry.booster.folder / "aero_coeffs.csv"
    if not aero_csv.is_file():
        # Render the path repo-relative when the catalog lives inside the
        # repo (production); fall back to the absolute path when the
        # operator (or a test) points JIHAD_CATALOG_PATH at an external
        # tree. Always shows the operator SOMETHING addressable.
        try:
            shown_path = str(aero_csv.relative_to(_REPO_ROOT))
        except ValueError:
            shown_path = str(aero_csv)
        raise HTTPException(
            status_code=422,
            detail={
                "message": "cannot build wasm aero config: aero_coeffs.csv missing",
                "reason": f"expected file '{shown_path}' not on disk",
                "rule": "Rule #13 — Fail-Loud Discipline (no silent synthetic fall-back)",
                "rocket_id": rocket_id,
                "remediation": (
                    "Either author the catalog CSV at the expected path "
                    "or fall back to the Cinema's J-CINEMA.1.2 scalar-only "
                    "path by not calling this endpoint."
                ),
            },
        )

    from .presets import _load_aero_coeffs_csv  # noqa: PLC0415 — lazy
    try:
        grid = _load_aero_coeffs_csv(aero_csv)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "message": "cannot build wasm aero config: aero_coeffs.csv malformed",
                "reason": str(exc),
                "rule": "Rule #13 — Fail-Loud Discipline (parser surfaces detail)",
                "rocket_id": rocket_id,
            },
        ) from exc

    # Booster burn time — prefer YAML's `solid.burn_time_s`, fall back to the
    # thrust-curve derivation. Mirrors ``presets.build_simulator`` resolution.
    try:
        burn_time_s = _read_booster_burn_time_s(
            entry.rocket_dir, entry.booster.thrust_path
        )
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "message": "cannot build wasm aero config: burn time not resolvable",
                "reason": str(exc),
                "rule": "Rule #13 — Fail-Loud Discipline",
                "rocket_id": rocket_id,
            },
        ) from exc

    # Full-tank CG (axial) — read from `mass.cg_propellant_body_m` when the
    # catalog declares it separately from `cg_dry_body_m`; otherwise fall
    # back to the dry CG (bit-exact backward compat with single-CG catalogs).
    xcg_full_m = _read_full_cg_x_m(entry.rocket_dir, fallback_cg_x_m=props.cg_x_m)

    # Reference area — π·D²/4 (industry convention).
    s_ref_m2 = math.pi * (props.ref_diameter_m ** 2) / 4.0

    return WasmAeroConfig(
        rocket_id=entry.rocket_id,
        display_name=_load_display_name(entry.rocket_dir, entry.rocket_id),
        aero=WasmAeroGrid(
            mach_axis=list(grid.mach_axis),
            alpha_axis_deg=list(grid.alpha_axis),
            ca_grid=list(grid.ca),
            cn_grid=list(grid.cn),
            cm_grid=list(grid.cm),
            source="catalog_csv",
        ),
        s_ref_m2=s_ref_m2,
        l_ref_m=props.ref_diameter_m,  # caliber convention: L_ref = D_body
        d_body_m=props.ref_diameter_m,
        mass_dry_kg=props.mass_dry_kg,
        mass_propellant_kg=props.mass_propellant_kg,
        burn_time_s=burn_time_s,
        inertia=WasmInertiaTensor(
            ixx_full_kg_m2=props.inertia_full[0],
            iyy_full_kg_m2=props.inertia_full[1],
            izz_full_kg_m2=props.inertia_full[2],
            ixx_empty_kg_m2=props.inertia_dry[0],
            iyy_empty_kg_m2=props.inertia_dry[1],
            izz_empty_kg_m2=props.inertia_dry[2],
            xcg_full_m=xcg_full_m,
            xcg_empty_m=props.cg_x_m,
        ),
    )


# ---------------------------------------------------------------------------
# J-AERO-UI-VISIBILITY (2026-06-03) — Catalog aero data pre-flight endpoint.
#
# `GET /api/rockets/{rocket_id}/aero-status` — surface every catalog CSV's
# loaded state to the wizard BEFORE the operator presses Run, so:
#
#   * The "catalog data is already loaded and ready" affordance Page 1.7
#     was missing pre-fix becomes a first-class banner (Rule #36 reach for
#     output provenance at the AUTHORING stage, not just post-run).
#   * Malformed catalog CSVs (the 8 known `csv-grid-completeness` rockets)
#     surface LOUDLY in the wizard with the parser diagnostic so the
#     operator knows synthetic fall-back is in effect (Rule #13 loud).
#   * Operators on fresh-from-scratch drafts (no `cloneSource`) see an
#     explicit "synthetic fall-back" warning so they can clone from a real
#     catalog rocket as baseline before authoring (Rule #34 — synthetic is
#     an estimate, not data).
#
# The endpoint reuses the J-R-CSV-ENV parsers (`_load_thrust_curve`,
# `_load_aero_coeffs_csv`, `_load_fin_deflection_coeffs_csv`) so the
# pre-flight verdict is BIT-IDENTICAL to what the runtime will see
# (Rule #20 contract — if the endpoint says "loaded" the runtime succeeds;
# if it says "malformed" the runtime falls back to synthetic; if it says
# "missing" the runtime path skips the file).
#
# Per-stage scope is intentionally collapsed to the booster: the wizard's
# Page 1.7 aerodynamics surface is rocket-level (per-stage aero is a Phase
# F.13b runtime swap; see MOCK_DEBT::vehicle-perstage-aero-csv-upload).
# Multi-stage operators see the booster's aero status here; sustainer aero
# swaps are still tracked via Page 1.7's per-stage tab preset picker.
#
# @req SR-AERO-UI-VISIBILITY-001 Rule #16 Rule #36 Rule #13 Rule #34
# ---------------------------------------------------------------------------


def _aero_status_for_path(
    kind: str,
    filename: Optional[str],
    csv_path: Optional[Path],
    loader_fn: Optional[Callable[[Path], Tuple[Optional[int], Optional[str], Optional[str]]]] = None,
) -> CatalogCsvStatus:
    """Build one `CatalogCsvStatus` row by attempting to load the CSV.

    `loader_fn` is a per-kind shim that returns ``(rows, grid_dims_label,
    peak_label)`` on success or raises on parser failure. When the file is
    not declared (``filename is None``) or not on disk (``csv_path`` doesn't
    exist) the row's status is ``missing``. Parser ValueError / FileNotFound
    map to ``malformed`` so the wizard renders the diagnostic.
    """
    if filename is None:
        return CatalogCsvStatus(kind=kind, status="missing", filename=None)
    if csv_path is None or not csv_path.is_file():
        return CatalogCsvStatus(
            kind=kind,
            status="missing",
            filename=filename,
            error_detail=f"declared in manifest but file not on disk: {csv_path}",
        )
    if loader_fn is None:
        # Existence-only check (used for the ca_3d motor files where the
        # parser cost is high and the operator only needs to know the file
        # is shipped). Reads the row count via a cheap line scan.
        try:
            with csv_path.open("r", encoding="utf-8") as f:
                rows = sum(
                    1 for ln in f
                    if ln.strip() and not ln.lstrip().startswith("#")
                ) - 1  # subtract the header
            return CatalogCsvStatus(
                kind=kind,
                status="loaded",
                filename=filename,
                rows=max(0, rows),
                grid_dims=f"{max(0, rows):,} samples",
            )
        except Exception as exc:  # noqa: BLE001 — surface ANY parse failure
            return CatalogCsvStatus(
                kind=kind,
                status="malformed",
                filename=filename,
                error_detail=str(exc)[:240],
            )
    try:
        rows, grid_dims, peak_label = loader_fn(csv_path)
        return CatalogCsvStatus(
            kind=kind,
            status="loaded",
            filename=filename,
            rows=rows,
            grid_dims=grid_dims,
            peak_label=peak_label,
        )
    except Exception as exc:  # noqa: BLE001 — surface ANY parser failure
        return CatalogCsvStatus(
            kind=kind,
            status="malformed",
            filename=filename,
            error_detail=str(exc)[:240],
        )


def _load_thrust_curve_summary(
    csv_path: Path,
) -> Tuple[Optional[int], Optional[str], Optional[str]]:
    """Thrust-curve summary loader for the aero-status endpoint."""
    points, burn_time, peak, total_impulse = _load_thrust_curve(
        csv_path, allow_zero_thrust=True
    )
    n = len(points)
    grid_dims = f"{n:,} samples"
    if peak > 0:
        peak_label = (
            f"Peak: {peak:,.0f} N · burn {burn_time:.2f} s · "
            f"impulse {total_impulse:,.0f} N·s"
        )
    else:
        peak_label = f"Unpowered glide ({n:,} zero-thrust samples)"
    return n, grid_dims, peak_label


def _load_aero_coeffs_summary(
    csv_path: Path,
) -> Tuple[Optional[int], Optional[str], Optional[str]]:
    """Aero coefficient summary loader (Mach × alpha grid)."""
    # Lazy import to avoid the heavy presets.py module hit on `rockets`
    # router init (the presets module re-imports rockets for `_load_thrust_curve`
    # — circular at module-init time, fine at call time).
    from .presets import _load_aero_coeffs_csv  # noqa: PLC0415
    grid = _load_aero_coeffs_csv(csv_path)
    n_mach = len(grid.mach_axis)
    n_alpha = len(grid.alpha_axis)
    grid_dims = f"{n_mach} Mach × {n_alpha} α = {n_mach * n_alpha:,} cells"
    if grid.mach_axis and grid.alpha_axis:
        peak_label = (
            f"Mach {min(grid.mach_axis):.1f}–{max(grid.mach_axis):.1f} · "
            f"α {min(grid.alpha_axis):.0f}–{max(grid.alpha_axis):.0f}°"
        )
    else:
        peak_label = None
    return n_mach * n_alpha, grid_dims, peak_label


def _load_fin_deflection_summary(
    csv_path: Path,
) -> Tuple[Optional[int], Optional[str], Optional[str]]:
    """Fin deflection summary loader (Mach × delta grid, with 3D collapse)."""
    from .presets import (  # noqa: PLC0415
        _fin_slopes_per_rad,
        _load_fin_deflection_coeffs_csv,
    )
    grid = _load_fin_deflection_coeffs_csv(csv_path)
    cn_slope, cm_slope = _fin_slopes_per_rad(grid)
    if cn_slope == 0.0 and cm_slope == 0.0:
        raise ValueError(
            f"{csv_path}: fin table parses but has zero CN/CM control authority"
        )
    n_mach = len(grid.mach_axis)
    n_delta = len(grid.delta_axis_deg)
    grid_dims = f"{n_mach} Mach × {n_delta} δ = {n_mach * n_delta:,} cells"
    if grid.mach_axis and grid.delta_axis_deg:
        peak_label = (
            f"Mach {min(grid.mach_axis):.1f}–{max(grid.mach_axis):.1f} · "
            f"δ {min(grid.delta_axis_deg):.0f}–{max(grid.delta_axis_deg):.0f}°"
        )
    else:
        peak_label = None
    return n_mach * n_delta, grid_dims, peak_label


def _load_fin_deflection_drag_summary(
    csv_path: Path,
) -> Tuple[Optional[int], Optional[str], Optional[str]]:
    """Validate CAD through the same native loader consumed by ``/api/runs``."""
    from .presets import _resolve_fin_drag_interpolator  # noqa: PLC0415

    # The resolver owns the native C++ loader, dense-grid validation and
    # physical envelopes. Point it at the declaring stage manifest rather
    # than accepting existence as readiness.
    result = _resolve_fin_drag_interpolator(csv_path.parent / "rocket_properties.yaml")
    if result.cd_interp is None or result.source != "catalog":
        raise ValueError(f"{csv_path}: CAD table did not produce a runtime interpolator")
    cells = result.grid_mach_count * result.grid_delta_count
    return (
        cells,
        f"{result.grid_mach_count} Mach × {result.grid_delta_count} δ = {cells:,} cells",
        "C++ axial-drag channel connected",
    )


def _load_launcher_support_caa_summary(
    csv_path: Path,
) -> Tuple[Optional[int], Optional[str], Optional[str]]:
    """Validate the optional CAA table through the runtime parser."""
    from .presets import _load_launcher_support_caa_csv  # noqa: PLC0415

    grid = _load_launcher_support_caa_csv(csv_path)
    cells = len(grid.caa)
    return (
        cells,
        f"{len(grid.mach_axis)} Mach × "
        f"{len(grid.reynolds_axis_per_m)} Re/m = {cells:,} cells",
        "AerodynamicsModel launcher-support channel connected",
    )


def _build_aero_status(
    entry: _RocketCatalogEntry,
    stage: _StagePaths,
    stage_index: int,
) -> AeroStatus:
    """Build the full `AeroStatus` payload for one catalog rocket.

    Reads the manifest YAML's `aero:` block + each declared CSV's load
    state, then composes the aggregate verdict. The booster's manifest is
    the source of truth (multi-stage per-stage aero CSVs are tracked
    separately on the wizard's Page 1.7 stage tabs — see
    `vehicle-perstage-aero-csv-upload` MOCK_DEBT).
    """
    aero_block: Dict[str, str] = {}
    thrust_curve_filename: Optional[str] = None
    # J-RULE113.AERO-SEMANTICS — captured separately from ``aero_block`` because
    # that dict is string-filtered (moment_reference_point_m is numeric) and so
    # the operator-facing effective value + provenance can be resolved below.
    aero_moment_ref: Optional[float] = None
    aero_moment_reference_semantics: Optional[str] = None
    aero_reference_diameter: Optional[float] = None
    geometry_diameter: Optional[float] = None
    geometry_reference_area: Optional[float] = None
    aero_low_mach: Optional[str] = None
    aero_static_alpha: Optional[str] = None
    aero_sideslip_angle: Optional[str] = None
    aero_force_application: Optional[str] = None
    aero_ca_angle_policy: Optional[str] = None
    aero_ca_reynolds_coordinate: Optional[str] = None
    # J-RULE113.PARSER-REACH — remaining parser interpretation scalars.
    aero_damping_rate_reference: Optional[str] = None
    dynamics_inertia_interpolation: Optional[str] = None
    dynamics_use_inertia_derivative: Optional[bool] = None
    try:
        with stage.yaml_path.open("r", encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
        # ``aero`` block carries the optional and required aero CSV references.
        if isinstance(raw, dict):
            geometry_raw = raw.get("geometry")
            if isinstance(geometry_raw, dict):
                _diameter = geometry_raw.get("diameter_m")
                if (
                    isinstance(_diameter, (int, float))
                    and not isinstance(_diameter, bool)
                    and math.isfinite(float(_diameter))
                    and float(_diameter) > 0.0
                ):
                    geometry_diameter = float(_diameter)
                _reference_area = geometry_raw.get("ref_area_m2")
                if (
                    isinstance(_reference_area, (int, float))
                    and not isinstance(_reference_area, bool)
                    and math.isfinite(float(_reference_area))
                    and float(_reference_area) > 0.0
                ):
                    geometry_reference_area = float(_reference_area)
            aero_raw = raw.get("aero")
            if isinstance(aero_raw, dict):
                aero_block = {
                    k: str(v) for k, v in aero_raw.items() if isinstance(v, str)
                }
                _mrp = aero_raw.get("moment_reference_point_m")
                _mrs = aero_raw.get("moment_reference_semantics")
                _reference_diameter = aero_raw.get("reference_diameter_m")
                if (
                    isinstance(_reference_diameter, (int, float))
                    and not isinstance(_reference_diameter, bool)
                    and math.isfinite(float(_reference_diameter))
                    and float(_reference_diameter) > 0.0
                ):
                    aero_reference_diameter = float(_reference_diameter)
                if (
                    isinstance(_mrp, (int, float))
                    and not isinstance(_mrp, bool)
                    and math.isfinite(float(_mrp))
                ):
                    aero_moment_ref = float(_mrp)
                if isinstance(_mrs, str):
                    aero_moment_reference_semantics = _mrs
                _lmp = aero_raw.get("low_mach_policy")
                if isinstance(_lmp, str):
                    aero_low_mach = _lmp
                _sap = aero_raw.get("static_alpha_policy")
                if isinstance(_sap, str):
                    aero_static_alpha = _sap
                _slp = aero_raw.get("sideslip_angle_policy")
                if isinstance(_slp, str):
                    aero_sideslip_angle = _slp
                _fap = aero_raw.get("force_application_policy")
                if isinstance(_fap, str):
                    aero_force_application = _fap
                _cap = aero_raw.get("ca_angle_policy")
                if isinstance(_cap, str):
                    aero_ca_angle_policy = _cap
                _crc = aero_raw.get("ca_reynolds_coordinate")
                if isinstance(_crc, str):
                    aero_ca_reynolds_coordinate = _crc
                _drr = aero_raw.get("damping_rate_reference")
                if isinstance(_drr, str):
                    aero_damping_rate_reference = _drr
            # ``dynamics`` block carries the variable-mass rotational plant
            # policies. They reach the C++ MassPropertiesModel and change the
            # moment balance, so their effective value + source is surfaced.
            # The block is a *vehicle-wide* policy authored at the root
            # manifest (``presets.get_preset`` reads it there — see
            # ``test_authored_variable_mass_rotational_model_reaches_native_plant``),
            # so a per-stage YAML (which does not re-declare it) inherits the
            # root value. Read the root manifest's ``dynamics`` block, letting
            # the stage YAML override when it re-authors the same keys.
            dynamics_raw = raw.get("dynamics")
            if not isinstance(dynamics_raw, dict):
                root_manifest = entry.rocket_dir / "rocket_properties.yaml"
                if root_manifest.is_file() and root_manifest != stage.yaml_path:
                    try:
                        with root_manifest.open("r", encoding="utf-8") as rf:
                            root_raw = yaml.safe_load(rf) or {}
                        if isinstance(root_raw, dict):
                            root_dynamics = root_raw.get("dynamics")
                            if isinstance(root_dynamics, dict):
                                dynamics_raw = root_dynamics
                    except Exception:  # allow-silent-except: root manifest unreadable ⇒ dynamics falls back to schema defaults (surfaced as source="default", Rule #36 visible)
                        logger.warning(
                            "root manifest unreadable for %s; dynamics block "
                            "falls back to defaults",
                            entry.rocket_id,
                        )
            if isinstance(dynamics_raw, dict):
                _ii = dynamics_raw.get("inertia_interpolation")
                if isinstance(_ii, str):
                    dynamics_inertia_interpolation = _ii
                _uid = dynamics_raw.get("use_inertia_derivative")
                if isinstance(_uid, bool):
                    dynamics_use_inertia_derivative = _uid
            # The thrust_curve_csv lives under stages[0].<kind>.thrust_curve_csv
            # in the v2 catalog schema (the propellant kind — solid / liquid /
            # hybrid — is the discriminator). Walk the first stage's keys to
            # locate the one carrying ``thrust_curve_csv``. The booster's
            # ``thrust_path`` (already resolved by _discover_catalog) is the
            # authoritative on-disk path; we just need the FILENAME for the
            # UI display, so derive it from the YAML for fidelity to what the
            # author wrote.
            stages_raw = raw.get("stages")
            if isinstance(stages_raw, list) and stages_raw:
                first_stage = stages_raw[0]
                if isinstance(first_stage, dict):
                    for sub in first_stage.values():
                        if isinstance(sub, dict) and "thrust_curve_csv" in sub:
                            thrust_curve_filename = str(sub["thrust_curve_csv"])
                            break
            # Single-stage rockets without a ``stages:`` block declare the
            # propulsion at top level under ``propulsion.<kind>``.
            if thrust_curve_filename is None:
                prop_raw = raw.get("propulsion")
                if isinstance(prop_raw, dict):
                    for sub in prop_raw.values():
                        if isinstance(sub, dict) and "thrust_curve_csv" in sub:
                            thrust_curve_filename = str(sub["thrust_curve_csv"])
                            break
            # Final fallback — the booster's known on-disk thrust_curve path
            # always points at the resolved file; use its basename so we
            # render *something* even when the manifest layout is unusual.
            if thrust_curve_filename is None and stage.thrust_path.is_file():
                thrust_curve_filename = stage.thrust_path.name
    except Exception:  # allow-silent-except: manifest unreadable ⇒ empty aero block ⇒ operator sees the "synthetic_only" banner (Rule #36 visible degradation)
        # Manifest unreadable: aero block stays empty, everything maps to
        # missing/malformed downstream. The wizard's "synthetic_only"
        # banner is the right operator-facing message in this case. Log
        # loudly so the parse failure is visible to ops (Rule #13).
        logger.warning(
            "aero manifest unreadable for booster %s; aero block left empty "
            "(operator sees synthetic_only banner)",
            getattr(stage, "folder", "<unknown>"),
        )

    folder = stage.folder

    def _resolve(filename: Optional[str]) -> Optional[Path]:
        if not filename:
            return None
        return (folder / filename).resolve()

    files: List[CatalogCsvStatus] = [
        _aero_status_for_path(
            "aero_coeffs",
            aero_block.get("aero_coeffs_csv"),
            _resolve(aero_block.get("aero_coeffs_csv")),
            loader_fn=_load_aero_coeffs_summary,
        ),
        _aero_status_for_path(
            "damping_coeffs",
            aero_block.get("damping_coeffs_csv"),
            _resolve(aero_block.get("damping_coeffs_csv")),
            loader_fn=None,  # row-count only (heavy parser lives in C++)
        ),
        _aero_status_for_path(
            "roll_aero",
            aero_block.get("roll_aero_csv"),
            _resolve(aero_block.get("roll_aero_csv")),
            loader_fn=None,
        ),
        _aero_status_for_path(
            "ca_3d_motor_on",
            aero_block.get("ca_3d_motor_on_csv"),
            _resolve(aero_block.get("ca_3d_motor_on_csv")),
            loader_fn=None,
        ),
        _aero_status_for_path(
            "ca_3d_motor_off",
            aero_block.get("ca_3d_motor_off_csv"),
            _resolve(aero_block.get("ca_3d_motor_off_csv")),
            loader_fn=None,
        ),
        _aero_status_for_path(
            "fin_deflection",
            aero_block.get("fin_deflection_csv"),
            _resolve(aero_block.get("fin_deflection_csv")),
            loader_fn=_load_fin_deflection_summary,
        ),
        _aero_status_for_path(
            "fin_deflection_drag",
            aero_block.get("fin_deflection_drag_csv"),
            _resolve(aero_block.get("fin_deflection_drag_csv")),
            loader_fn=_load_fin_deflection_drag_summary,
        ),
        _aero_status_for_path(
            "launcher_support_caa",
            aero_block.get("launcher_support_caa_csv"),
            _resolve(aero_block.get("launcher_support_caa_csv")),
            loader_fn=_load_launcher_support_caa_summary,
        ),
        _aero_status_for_path(
            "thrust_curve",
            thrust_curve_filename,
            _resolve(thrust_curve_filename),
            loader_fn=_load_thrust_curve_summary,
        ),
    ]

    damping_units = aero_block.get("damping_units", "per_radian")
    if damping_units not in {"per_radian", "per_degree"}:
        raise ValueError(
            f"{stage.yaml_path}: aero.damping_units must be per_radian or "
            f"per_degree, got {damping_units!r}"
        )
    files = [
        row.model_copy(
            update={
                "coefficient_rate_units": damping_units,
                "coefficient_rate_units_source": (
                    "catalog" if "damping_units" in aero_block else "default"
                ),
            }
        )
        if row.kind == "damping_coeffs"
        else row
        for row in files
    ]

    # J-RULE113.AERO-SEMANTICS — resolve the effective low-Mach extrapolation
    # policy (fail-loud on an out-of-taxonomy value, mirroring damping_units).
    low_mach_policy = aero_low_mach or "hold_lowest_slice"
    if low_mach_policy not in {
        "hold_lowest_slice",
        "linear_extrapolate_first_interval",
    }:
        raise ValueError(
            f"{stage.yaml_path}: aero.low_mach_policy must be "
            f"hold_lowest_slice or linear_extrapolate_first_interval, got "
            f"{low_mach_policy!r}"
        )
    static_alpha_policy = aero_static_alpha or "hold_authored_envelope"
    if static_alpha_policy not in {
        "hold_authored_envelope",
        "linear_extrapolate_boundary_intervals",
    }:
        raise ValueError(
            f"{stage.yaml_path}: aero.static_alpha_policy must be "
            "hold_authored_envelope or "
            "linear_extrapolate_boundary_intervals, got "
            f"{static_alpha_policy!r}"
        )
    sideslip_angle_policy = (
        aero_sideslip_angle or "three_dimensional_velocity"
    )
    if sideslip_angle_policy not in {
        "three_dimensional_velocity",
        "axial_yaw_plane",
    }:
        raise ValueError(
            f"{stage.yaml_path}: aero.sideslip_angle_policy must be "
            "three_dimensional_velocity or axial_yaw_plane, got "
            f"{sideslip_angle_policy!r}"
        )
    force_application_policy = (
        aero_force_application or "crossflow_energy_guard"
    )
    if force_application_policy not in {
        "crossflow_energy_guard",
        "direct_body_coefficients",
    }:
        raise ValueError(
            f"{stage.yaml_path}: aero.force_application_policy must be "
            "crossflow_energy_guard or direct_body_coefficients, got "
            f"{force_application_policy!r}"
        )
    ca_angle_policy = aero_ca_angle_policy or "total_angle"
    if ca_angle_policy not in {"total_angle", "pitch_plane_alpha"}:
        raise ValueError(
            f"{stage.yaml_path}: aero.ca_angle_policy must be "
            "total_angle or pitch_plane_alpha, got "
            f"{ca_angle_policy!r}"
        )
    ca_reynolds_coordinate = (
        aero_ca_reynolds_coordinate or "dimensionless"
    )
    if ca_reynolds_coordinate not in {
        "dimensionless",
        "rho_velocity_over_mu_per_m",
    }:
        raise ValueError(
            f"{stage.yaml_path}: aero.ca_reynolds_coordinate must be "
            "dimensionless or rho_velocity_over_mu_per_m, got "
            f"{ca_reynolds_coordinate!r}"
        )
    # J-RULE113.PARSER-REACH — resolve the remaining interpretation scalars the
    # parser reads. The effective value is the catalog value when authored, the
    # parser default otherwise; the source tag makes the provenance explicit so
    # the operator never confuses a default with an authored choice.
    damping_rate_reference = aero_damping_rate_reference or "coordinate_relative"
    if damping_rate_reference not in {"coordinate_relative", "inertial"}:
        raise ValueError(
            f"{stage.yaml_path}: aero.damping_rate_reference must be "
            f"coordinate_relative or inertial, got {damping_rate_reference!r}"
        )
    inertia_interpolation = dynamics_inertia_interpolation or "cholesky_spd"
    if inertia_interpolation not in {"cholesky_spd", "linear_tensor"}:
        raise ValueError(
            f"{stage.yaml_path}: dynamics.inertia_interpolation must be "
            f"cholesky_spd or linear_tensor, got {inertia_interpolation!r}"
        )
    use_inertia_derivative = (
        dynamics_use_inertia_derivative
        if dynamics_use_inertia_derivative is not None
        else True
    )
    if geometry_diameter is None:
        raise ValueError(
            f"{stage.yaml_path}: physical geometry.diameter_m is missing or "
            "invalid"
        )
    effective_reference_diameter = (
        aero_reference_diameter
        if aero_reference_diameter is not None
        else geometry_diameter
    )
    if effective_reference_diameter is None:
        raise ValueError(
            f"{stage.yaml_path}: effective aerodynamic reference diameter "
            "cannot be resolved from aero.reference_diameter_m or "
            "geometry.diameter_m"
        )
    effective_reference_area = (
        geometry_reference_area
        if geometry_reference_area is not None
        else math.pi * (geometry_diameter / 2.0) ** 2
    )

    # Aggregate verdict: aero_coeffs + thrust_curve are the only REQUIRED
    # tables for a useful run. The rest are optional enhancements.
    aero_coeffs_row = next(f for f in files if f.kind == "aero_coeffs")
    thrust_row = next(f for f in files if f.kind == "thrust_curve")

    has_aero = aero_coeffs_row.status == "loaded"
    any_malformed = any(f.status == "malformed" for f in files)
    any_missing_optional = any(
        f.status == "missing"
        for f in files
        if f.kind in {"damping_coeffs", "roll_aero", "ca_3d_motor_on",
                      "ca_3d_motor_off", "fin_deflection",
                      "fin_deflection_drag"}
    )
    support_caa_row = next(
        f for f in files if f.kind == "launcher_support_caa"
    )
    declared_support_caa_missing = (
        support_caa_row.filename is not None
        and support_caa_row.status == "missing"
    )

    if not has_aero:
        overall = "synthetic_only"
        advisory = (
            "No catalog aero_coeffs.csv available — the simulator will use "
            "the analytical synthetic fall-back (~30 cells, ±25% estimate). "
            "Clone from a library rocket to get real aerodynamic data."
        )
    elif any_malformed:
        overall = "partial"
        bad = [f.kind for f in files if f.status == "malformed"]
        advisory = (
            f"Catalog data partially loaded — {len(bad)} file(s) failed "
            f"parser checks ({', '.join(bad)}). The runtime will fall back "
            f"to synthetic for these tables. See the per-row error below."
        )
    elif (
        any_missing_optional
        or declared_support_caa_missing
        or thrust_row.status != "loaded"
    ):
        overall = "partial"
        advisory = (
            "Catalog aero_coeffs.csv loaded. Some optional tables (damping, "
            "roll, CA-3D, fin, CAD, or a declared launcher-support CAA deck) "
            "are unavailable — the runtime will use built-in defaults only "
            "for omitted tables; a declared missing deck remains a "
            "configuration error."
        )
    else:
        overall = "catalog_ready"
        declared_count = sum(
            1 for row in files if row.filename is not None
        )
        advisory = (
            f"All {declared_count} declared catalog data files loaded "
            "successfully. Optional undeclared tables do not alter this "
            "rocket. The runtime will consume the declared on-disk values "
            "verbatim — no synthetic fall-back."
        )

    fin_row = next(f for f in files if f.kind == "fin_deflection")
    drag_row = next(f for f in files if f.kind == "fin_deflection_drag")
    fin_filename = aero_block.get("fin_deflection_csv")
    drag_filename = aero_block.get("fin_deflection_drag_csv")
    fin_grid = None
    fin_runtime = None
    if fin_row.status == "loaded" and fin_filename:
        from .presets import (  # noqa: PLC0415
            _load_fin_deflection_coeffs_csv,
            _resolve_fin_interpolators_extended,
        )
        fin_grid = _load_fin_deflection_coeffs_csv(_resolve(fin_filename))
        fin_runtime = _resolve_fin_interpolators_extended(stage.yaml_path)

    fin_control_live = bool(
        fin_runtime is not None
        and fin_runtime.cn_interp is not None
        and fin_runtime.cm_interp is not None
    )
    hinge_live = bool(
        fin_grid is not None
        and fin_grid.has_ch_d()
        and fin_runtime is not None
        and fin_runtime.ch_interp is not None
    )
    capabilities: List[AeroRuntimeCapability] = [
        AeroRuntimeCapability(
            kind="fin_control",
            state="runtime_live" if fin_control_live else "not_provided",
            source_kind="fin_deflection",
            filename=fin_filename,
            reason=(
                "CN/CM fin-effectiveness grid is parsed and connected to C++."
                if fin_control_live
                else "No runtime-consumable CN/CM fin-effectiveness grid is provided."
            ),
        ),
        AeroRuntimeCapability(
            kind="fin_drag",
            state="runtime_live" if drag_row.status == "loaded" else "not_provided",
            source_kind="fin_deflection_drag",
            filename=drag_filename,
            reason=(
                "CAD grid is accepted by the native loader and consumed as axial drag."
                if drag_row.status == "loaded"
                else "No native-loader-accepted CAD grid is provided for this stage."
            ),
        ),
        AeroRuntimeCapability(
            kind="hinge_moment",
            state="runtime_live" if hinge_live else "not_provided",
            source_kind="fin_deflection",
            filename=fin_filename,
            reason=(
                "CH-DEF column is parsed and connected to the C++ hinge-load channel."
                if hinge_live
                else "The fin table does not provide a runtime-connected CH-DEF column."
            ),
        ),
        AeroRuntimeCapability(
            kind="bending_load",
            state="unsupported",
            reason=(
                "CB-DEF has no structural-load consumer in the modern runtime yet; "
                "it is not used by 6DOF dynamics."
            ),
        ),
    ]

    return AeroStatus(
        rocket_id=entry.rocket_id,
        stage_id=stage.stage_id,
        stage_index=stage_index,
        overall=overall,
        files=files,
        capabilities=capabilities,
        advisory=advisory,
        moment_reference_point_m=aero_moment_ref,
        moment_reference_point_source=(
            "catalog" if aero_moment_ref is not None else "default"
        ),
        moment_reference_semantics=(
            aero_moment_reference_semantics
            or "fixed_reference_station"
        ),
        moment_reference_semantics_source=(
            "catalog"
            if aero_moment_reference_semantics is not None
            else "default"
        ),
        reference_diameter_m=effective_reference_diameter,
        reference_diameter_source=(
            "catalog" if aero_reference_diameter is not None else "default"
        ),
        reference_area_m2=effective_reference_area,
        reference_area_source=(
            "catalog" if geometry_reference_area is not None else "default"
        ),
        geometry_diameter_m=geometry_diameter,
        low_mach_policy=low_mach_policy,
        low_mach_policy_source=(
            "catalog" if aero_low_mach is not None else "default"
        ),
        static_alpha_policy=static_alpha_policy,
        static_alpha_policy_source=(
            "catalog" if aero_static_alpha is not None else "default"
        ),
        sideslip_angle_policy=sideslip_angle_policy,
        sideslip_angle_policy_source=(
            "catalog" if aero_sideslip_angle is not None else "default"
        ),
        force_application_policy=force_application_policy,
        force_application_policy_source=(
            "catalog" if aero_force_application is not None else "default"
        ),
        ca_angle_policy=ca_angle_policy,
        ca_angle_policy_source=(
            "catalog" if aero_ca_angle_policy is not None else "default"
        ),
        ca_reynolds_coordinate=ca_reynolds_coordinate,
        ca_reynolds_coordinate_source=(
            "catalog"
            if aero_ca_reynolds_coordinate is not None
            else "default"
        ),
        damping_rate_reference=damping_rate_reference,
        damping_rate_reference_source=(
            "catalog" if aero_damping_rate_reference is not None else "default"
        ),
        inertia_interpolation=inertia_interpolation,
        inertia_interpolation_source=(
            "catalog"
            if dynamics_inertia_interpolation is not None
            else "default"
        ),
        use_inertia_derivative=use_inertia_derivative,
        use_inertia_derivative_source=(
            "catalog"
            if dynamics_use_inertia_derivative is not None
            else "default"
        ),
    )


def _build_propulsion_status(
    entry: _RocketCatalogEntry,
    stage_index: int,
) -> PropulsionStatus:
    """Resolve one stage's effective nozzle values and catalog provenance.

    Inline multi-stage catalogs keep every stage in the root manifest, while
    canonical multi-stage catalogs keep one stage per ``stages/<id>`` folder.
    This helper deliberately supports both layouts so stage identity in the
    response is the same identity the Page 1.3 stage card uses.
    """
    if entry.inline_stages_metadata:
        available_stage_count = len(entry.inline_stages_metadata)
        if stage_index >= available_stage_count:
            raise HTTPException(
                status_code=404,
                detail={
                    "reason": "invalid_stage_index",
                    "message": (
                        f"unknown stage index {stage_index} for rocket "
                        f"'{entry.rocket_id}' — available indices: "
                        f"0..{available_stage_count - 1}"
                    ),
                    "stage_index": stage_index,
                    "available_stage_count": available_stage_count,
                },
            )
        yaml_path = entry.booster.yaml_path
        stage_raw: Dict[str, object] = dict(
            entry.inline_stages_metadata[stage_index]
        )
        raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}
        if not isinstance(raw, dict):
            raise ValueError(f"{yaml_path}: rocket manifest must be a mapping")
        raw_stage_id = stage_raw.get("stage_id")
        stage_id = (
            _canonical_stage_name(raw_stage_id)
            if isinstance(raw_stage_id, str) and raw_stage_id
            else f"stage{stage_index + 1}"
        )
    else:
        available_stage_count = len(entry.stages)
        if stage_index >= available_stage_count:
            raise HTTPException(
                status_code=404,
                detail={
                    "reason": "invalid_stage_index",
                    "message": (
                        f"unknown stage index {stage_index} for rocket "
                        f"'{entry.rocket_id}' — available indices: "
                        f"0..{available_stage_count - 1}"
                    ),
                    "stage_index": stage_index,
                    "available_stage_count": available_stage_count,
                },
            )
        stage = entry.stages[stage_index]
        yaml_path = stage.yaml_path
        raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}
        if not isinstance(raw, dict):
            raise ValueError(f"{yaml_path}: stage manifest must be a mapping")
        stages_raw = raw.get("stages")
        if (
            not isinstance(stages_raw, list)
            or not stages_raw
            or not isinstance(stages_raw[0], dict)
        ):
            raise ValueError(
                f"{yaml_path}: expected a non-empty stages[] mapping"
            )
        stage_raw = stages_raw[0]
        stage_id = stage.stage_id

    propellant_kind = stage_raw.get("propellant")
    prop_block: Dict[str, object] = {}
    if isinstance(propellant_kind, str):
        candidate = stage_raw.get(propellant_kind)
        if isinstance(candidate, dict):
            prop_block = candidate
    if not prop_block:
        for kind in ("solid", "liquid", "hybrid", "ramjet", "scramjet"):
            candidate = stage_raw.get(kind)
            if isinstance(candidate, dict):
                prop_block = candidate
                break

    raw_pressure = prop_block.get("nozzle_exit_pressure_pa")
    pressure_is_catalog = (
        isinstance(raw_pressure, (int, float))
        and not isinstance(raw_pressure, bool)
        and math.isfinite(float(raw_pressure))
        and float(raw_pressure) > 0.0
    )
    if pressure_is_catalog:
        effective_pressure_pa = float(raw_pressure)
    else:
        # The runtime reads this exact single source in
        # ``presets._build_propulsion`` when the StagePreset value is None.
        from . import propulsion_factory as _propulsion_factory  # noqa: PLC0415

        effective_pressure_pa = float(_propulsion_factory.P_SL)

    raw_station = prop_block.get("nozzle_exit_station_from_nose_m")
    station_is_catalog = (
        isinstance(raw_station, (int, float))
        and not isinstance(raw_station, bool)
        and math.isfinite(float(raw_station))
        and float(raw_station) > 0.0
    )
    if station_is_catalog:
        effective_station_m = float(raw_station)
    else:
        stage_geometry = stage_raw.get("geometry")
        geometry = (
            stage_geometry if isinstance(stage_geometry, dict) else raw.get("geometry")
        )
        raw_length = geometry.get("length_m") if isinstance(geometry, dict) else None
        effective_station_m = (
            float(raw_length)
            if (
                isinstance(raw_length, (int, float))
                and not isinstance(raw_length, bool)
                and math.isfinite(float(raw_length))
                and float(raw_length) > 0.0
            )
            else 0.0
        )

    return PropulsionStatus(
        rocket_id=entry.rocket_id,
        stage_id=stage_id,
        stage_index=stage_index,
        nozzle_exit_pressure_pa=effective_pressure_pa,
        nozzle_exit_pressure_source=(
            "catalog" if pressure_is_catalog else "default"
        ),
        nozzle_exit_station_from_nose_m=effective_station_m,
        nozzle_exit_station_source=(
            "catalog" if station_is_catalog else "default"
        ),
    )


@router.get("/{rocket_id}/aero-status", response_model=AeroStatus)
def get_aero_status(
    rocket_id: str,
    stage_index: Optional[int] = Query(
        None, ge=0, description="Zero-based catalog stage index; omitted selects booster."
    ),
) -> AeroStatus:
    """Pre-flight load status for every catalog aero CSV of a rocket.

    Surfaced to the wizard via `web/src/views/stage1/Page17Aerodynamics.vue`'s
    `CatalogDataStatusPanel.vue`. See `AeroStatus` docstring for the contract
    + Rule #16 / #36 / #34 cross-references.
    """
    entry = _catalog().get(rocket_id)
    if entry is None:
        raise HTTPException(
            status_code=404,
            detail={
                "reason": "unknown_rocket",
                "message": f"unknown rocket: {rocket_id}",
            },
        )
    if stage_index is None:
        stage = _resolve_stage(entry, None)
        resolved_index = entry.stages.index(stage)
    else:
        if stage_index >= len(entry.stages):
            raise HTTPException(
                status_code=404,
                detail={
                    "reason": "invalid_stage_index",
                    "message": (
                        f"unknown stage index {stage_index} for rocket '{rocket_id}' — "
                        f"available indices: 0..{len(entry.stages) - 1}"
                    ),
                    "stage_index": stage_index,
                    "available_stage_count": len(entry.stages),
                },
            )
        stage = _resolve_stage(entry, entry.stages[stage_index].stage_id)
        resolved_index = stage_index
    return _build_aero_status(entry, stage, resolved_index)


@router.get("/{rocket_id}/propulsion-status", response_model=PropulsionStatus)
def get_propulsion_status(
    rocket_id: str,
    stage_index: int = Query(
        0, ge=0, description="Zero-based catalog propulsion-stage index."
    ),
) -> PropulsionStatus:
    """Return effective nozzle pressure/station plus inline provenance."""
    entry = _catalog().get(rocket_id)
    if entry is None:
        raise HTTPException(
            status_code=404,
            detail={
                "reason": "unknown_rocket",
                "message": f"unknown rocket: {rocket_id}",
            },
        )
    return _build_propulsion_status(entry, stage_index)


# ---------------------------------------------------------------------------
# J-CAT-BROWSE — Catalog CSV row-browser endpoint.
#
# Closes the wizard gap where Page 1.7's CatalogDataStatusPanel only said
# "LOADED": operators could not see the actual aero / damping / roll / thrust
# values backing a cloned catalog rocket. This endpoint serves the raw
# (header + rows) view of any catalog CSV declared in `rocket_properties.yaml`,
# pinned to the Rule #68 file SHA-256 and the Rule #92 runtime integrity
# check so what the operator browses is byte-identical to what the simulator
# consumes on `POST /api/runs`.
#
# Operator semantics:
#   * `kind=aero_coeffs|damping_coeffs|roll_aero|ca_3d_motor_on|
#     ca_3d_motor_off|fin_deflection|fin_deflection_drag|
#     launcher_support_caa|thrust_curve`
#   * The endpoint returns the header + parsed numeric rows up to `max_rows`
#     (default 256), the file's SHA-256, and the catalog manifest's
#     `catalog_root_sha256` so the browser can prove which manifest pin the
#     view came from.
#   * Catalog stays read-only here: this is a VIEW endpoint. The operator's
#     edit path runs through `Page17Aerodynamics.vue`'s `selectOverride()` +
#     Catalog Scenario `customize` mode — both already wired.
# ---------------------------------------------------------------------------


CatalogCsvKind = Literal[
    "aero_coeffs",
    "damping_coeffs",
    "roll_aero",
    "ca_3d_motor_on",
    "ca_3d_motor_off",
    "fin_deflection",
    "fin_deflection_drag",
    "launcher_support_caa",
    "thrust_curve",
]


# Maps the wizard-facing `kind` to the catalog YAML's `aero:` block key.
# Thrust-curve is special-cased (lives under `stages[0].<propellant>.thrust_curve_csv`
# or `propulsion.<propellant>.thrust_curve_csv`) — see `_build_aero_status`.
_CATALOG_CSV_AERO_BLOCK_KEY: Dict[str, str] = {
    "aero_coeffs": "aero_coeffs_csv",
    "damping_coeffs": "damping_coeffs_csv",
    "roll_aero": "roll_aero_csv",
    "ca_3d_motor_on": "ca_3d_motor_on_csv",
    "ca_3d_motor_off": "ca_3d_motor_off_csv",
    "fin_deflection": "fin_deflection_csv",
    "fin_deflection_drag": "fin_deflection_drag_csv",
    "launcher_support_caa": "launcher_support_caa_csv",
}

# Per-kind hard ceiling on rows returned. Generous default protects against a
# pathological catalog (thrust curve with 100k samples) starving the wizard.
_CATALOG_CSV_MAX_ROWS_DEFAULT = 256
_CATALOG_CSV_MAX_ROWS_CEILING = 4096


class CatalogCsvPayload(BaseModel):
    """One catalog CSV exposed as structured rows for the wizard browser.

    `header` carries the column names verbatim from the CSV's first
    non-comment line; `rows` is the parsed numeric grid (non-numeric cells
    propagate as NaN so the UI can render `—`). `total_rows` is the on-disk
    row count BEFORE truncation; `truncated` flips true when `max_rows`
    clipped the view. `sha256` is the per-file Rule #68 hash; the rocket's
    `catalog_root_sha256` ties the view to a manifest pin.
    """

    rocket_id: str = Field(..., **audience("operator"))
    stage_id: str = Field(..., **audience("operator"))
    stage_index: int = Field(..., ge=0, **audience("operator"))
    kind: CatalogCsvKind = Field(..., **audience("operator"))
    filename: str = Field(..., **audience("operator"))
    header: List[str] = Field(..., **audience("operator"))
    rows: List[List[Optional[float]]] = Field(..., **audience("operator"))
    total_rows: int = Field(..., ge=0, **audience("operator"))
    truncated: bool = Field(..., **audience("operator"))
    sha256: str = Field(..., **audience("operator"))
    catalog_root_sha256: Optional[str] = Field(None, **audience("operator"))
    coefficient_rate_units: Optional[Literal["per_radian", "per_degree"]] = Field(
        None, **audience("operator")
    )
    coefficient_rate_units_source: Optional[Literal["catalog", "default"]] = Field(
        None, **audience("operator")
    )


def _resolve_catalog_csv_path(
    entry: "_RocketCatalogEntry", stage: _StagePaths, kind: str
) -> Tuple[Path, str]:
    """Map (rocket, kind) → (resolved CSV path, catalog-declared filename).

    Reads the booster's manifest (Rule #36: no inference — only what the
    catalog YAML actually declares). Raises HTTPException(404) when the kind
    is not declared for this rocket, mirroring the aero-status row's
    `missing` state but loud at the API boundary.
    """
    with stage.yaml_path.open("r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    if not isinstance(raw, dict):
        raise HTTPException(
            status_code=422,
            detail=f"rocket '{entry.rocket_id}' manifest is not a mapping",
        )

    if kind == "thrust_curve":
        # Same resolution as `_build_aero_status`: stages[0].<prop>.thrust_curve_csv
        # → propulsion.<prop>.thrust_curve_csv → booster.thrust_path.name.
        filename: Optional[str] = None
        stages_raw = raw.get("stages")
        if isinstance(stages_raw, list) and stages_raw:
            first = stages_raw[0]
            if isinstance(first, dict):
                for sub in first.values():
                    if isinstance(sub, dict) and "thrust_curve_csv" in sub:
                        filename = str(sub["thrust_curve_csv"])
                        break
        if filename is None:
            prop_raw = raw.get("propulsion")
            if isinstance(prop_raw, dict):
                for sub in prop_raw.values():
                    if isinstance(sub, dict) and "thrust_curve_csv" in sub:
                        filename = str(sub["thrust_curve_csv"])
                        break
        if filename is None and stage.thrust_path.is_file():
            filename = stage.thrust_path.name
        if filename is None:
            raise HTTPException(
                status_code=404,
                detail={
                    "reason": "csv_not_declared",
                    "rocket_id": entry.rocket_id,
                    "kind": kind,
                    "message": (
                        f"rocket '{entry.rocket_id}' does not declare a thrust_curve "
                        "CSV in stages[].<prop>.thrust_curve_csv or "
                        "propulsion.<prop>.thrust_curve_csv."
                    ),
                },
            )
    else:
        aero_raw = raw.get("aero")
        if not isinstance(aero_raw, dict):
            raise HTTPException(
                status_code=404,
                detail={
                    "reason": "csv_not_declared",
                    "rocket_id": entry.rocket_id,
                    "kind": kind,
                    "message": f"rocket '{entry.rocket_id}' has no aero block declared.",
                },
            )
        key = _CATALOG_CSV_AERO_BLOCK_KEY[kind]
        raw_name = aero_raw.get(key)
        if not isinstance(raw_name, str) or not raw_name:
            raise HTTPException(
                status_code=404,
                detail={
                    "reason": "csv_not_declared",
                    "rocket_id": entry.rocket_id,
                    "kind": kind,
                    "message": (
                        f"rocket '{entry.rocket_id}' aero block has no '{key}' entry."
                    ),
                },
            )
        filename = raw_name

    csv_path = (stage.folder / filename).resolve()
    if not csv_path.is_file():
        try:
            shown = str(csv_path.relative_to(_REPO_ROOT))
        except ValueError:
            shown = str(csv_path)
        raise HTTPException(
            status_code=422,
            detail={
                "reason": "csv_missing_on_disk",
                "rocket_id": entry.rocket_id,
                "kind": kind,
                "filename": filename,
                "message": f"declared CSV '{shown}' is not on disk.",
            },
        )
    return csv_path, filename


def _read_catalog_csv_rows(
    csv_path: Path, max_rows: int
) -> Tuple[List[str], List[List[Optional[float]]], int]:
    """Parse a catalog CSV → (header, rows, total_rows).

    Comment-stripping mirrors `_csv_envelope`: lines starting with `#` and
    blank lines are skipped (matches `_load_thrust_curve` / `_load_aero_coeffs_csv`
    so the browser view matches the runtime parser's row set). Non-numeric
    cells become `None` (NaN-equivalent on the wire) — the operator sees
    that gap honestly rather than the parser hiding it.
    """
    table = read_csv_path(csv_path)
    header = [cell.strip() for cell in table.header.cells]
    out_rows: List[List[Optional[float]]] = []
    total_rows = len(table.rows)
    for record in table.rows:
        if len(out_rows) >= max_rows:
            continue
        parsed: List[Optional[float]] = []
        for cell in record.cells:
            text = cell.strip()
            if not text:
                parsed.append(None)
                continue
            try:
                parsed.append(float(text))
            except ValueError:
                parsed.append(None)
        out_rows.append(parsed)
    return header, out_rows, total_rows


@router.get(
    "/{rocket_id}/catalog-csv/{kind}",
    response_model=CatalogCsvPayload,
)
def get_catalog_csv(
    rocket_id: str,
    kind: CatalogCsvKind,
    stage_index: Optional[int] = Query(
        None, ge=0, description="Zero-based catalog stage index; omitted selects booster."
    ),
    max_rows: int = Query(
        _CATALOG_CSV_MAX_ROWS_DEFAULT,
        ge=1,
        le=_CATALOG_CSV_MAX_ROWS_CEILING,
        description=(
            "Maximum rows returned (defaults to 256). Hard ceiling 4096 — the "
            "browser is a viewer, not a bulk export."
        ),
    ),
) -> CatalogCsvPayload:
    """Return a catalog CSV as (header + parsed rows) pinned to its SHA-256.

    Closes the wizard gap where `CatalogDataStatusPanel.vue` only surfaced
    the load STATE (loaded / missing / malformed) but not the actual values
    backing a cloned rocket. The browser hits this endpoint, tabulates the
    rows, and shows the manifest pin so the operator can prove which catalog
    revision they are looking at.

    Fail-loud contract (Rule #13):
      * 404 — unknown rocket OR `kind` not declared in the manifest
      * 422 — declared filename not on disk or unparseable
      * 503 — Rule #92 runtime integrity drift / missing manifest
    """
    entry = _catalog().get(rocket_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"unknown rocket: {rocket_id}")

    if stage_index is None:
        stage = _resolve_stage(entry, None)
        resolved_stage_index = entry.stages.index(stage)
    else:
        if stage_index >= len(entry.stages):
            raise HTTPException(
                status_code=404,
                detail=(
                    f"unknown stage index {stage_index} for rocket '{rocket_id}' — "
                    f"available indices: 0..{len(entry.stages) - 1}"
                ),
            )
        stage = _resolve_stage(entry, entry.stages[stage_index].stage_id)
        resolved_stage_index = stage_index

    # Rule #92 — runtime catalog integrity FIRST. The browser must never
    # serve bytes from a folder the manifest no longer covers.
    from . import catalog_integrity  # noqa: PLC0415 — lazy, mirrors wasm-aero-config
    try:
        catalog_integrity.ensure_verified_for_run(rocket_id)
    except catalog_integrity.CatalogTamperedError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "message": "catalog browse refused: catalog tampered",
                "reason": str(exc),
                "rule": "Rule #92 — Runtime Catalog Integrity Discipline",
                "rocket_id": rocket_id,
            },
        ) from exc
    except catalog_integrity.CatalogManifestMissingError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "message": "catalog browse refused: catalog manifest missing",
                "reason": str(exc),
                "rule": "Rule #92 — Runtime Catalog Integrity Discipline",
                "rocket_id": rocket_id,
            },
        ) from exc

    csv_path, filename = _resolve_catalog_csv_path(entry, stage, kind)

    try:
        header, rows, total_rows = _read_catalog_csv_rows(csv_path, max_rows)
    except Exception as exc:  # noqa: BLE001 — surface ANY parser failure
        try:
            shown = str(csv_path.relative_to(_REPO_ROOT))
        except ValueError:
            shown = str(csv_path)
        raise HTTPException(
            status_code=422,
            detail={
                "reason": "csv_malformed",
                "rocket_id": rocket_id,
                "kind": kind,
                "filename": filename,
                "path": shown,
                "message": f"failed to parse '{shown}': {exc}",
            },
        ) from exc

    file_sha, _ = catalog_integrity.hash_file(csv_path)
    catalog_root_sha: Optional[str]
    try:
        manifest = catalog_integrity.load_manifest()
        catalog_root_sha = manifest.catalog_root_sha256
    except catalog_integrity.CatalogManifestMissingError:
        # Dev shell — no manifest yet; honest absence (Rule #36).
        catalog_root_sha = None

    coefficient_rate_units: Optional[str] = None
    coefficient_rate_units_source: Optional[str] = None
    if kind == "damping_coeffs":
        typed_manifest = _load_yaml(stage.yaml_path)
        raw_units = typed_manifest.damping_units
        if raw_units not in {"per_radian", "per_degree"}:
            raise HTTPException(
                status_code=422,
                detail={
                    "reason": "invalid_damping_units",
                    "rocket_id": rocket_id,
                    "stage_id": stage.stage_id,
                    "value": raw_units,
                },
            )
        coefficient_rate_units = raw_units
        coefficient_rate_units_source = (
            "catalog" if typed_manifest.damping_units_was_authored else "default"
        )

    return CatalogCsvPayload(
        rocket_id=rocket_id,
        stage_id=stage.stage_id,
        stage_index=resolved_stage_index,
        kind=kind,
        filename=filename,
        header=header,
        rows=rows,
        total_rows=total_rows,
        truncated=total_rows > len(rows),
        sha256=file_sha,
        catalog_root_sha256=catalog_root_sha,
        coefficient_rate_units=coefficient_rate_units,
        coefficient_rate_units_source=coefficient_rate_units_source,
    )
