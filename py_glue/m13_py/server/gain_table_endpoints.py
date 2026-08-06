"""J-GS.2.3 — Per-rocket gain-table HTTP surface (GAIN_SCHEDULING_PLAN.md Phase 2).

Three endpoints, all under ``/api/rockets/{rocket_id}/...`` so they sit
alongside the other rocket-scoped queries served by
``py_glue/m13_py/server/rockets.py`` (Rule #23 — one prefix, one mental
model for the catalog surface):

* ``GET  /api/rockets/{rocket_id}/gain-table``
  Returns the JSON sidecar emitted by ``tools/build_gain_schedule.py``
  (J-GS.1.5). The body shape matches ``GainScheduleData`` →
  ``schedule_to_json_dict`` in ``controls_design.py``: snake_case + unit
  suffixes + row-major anchors + ``derived: true`` provenance (Rule #14
  + #18 + #25).

* ``GET  /api/rockets/{rocket_id}/gain-table.bin``
  Returns the packed binary blob (`JGTB` format,
  ``core_cpp/include/jihad/control/gain_table.hpp``). The on-disk file is
  the embedded loader's source of truth + the replay-determinism anchor
  (`tools/check_gain_table_parity.py`, J-GS.2.4). Carries an
  ``X-SHA256`` header so the caller can cross-check against the sidecar
  without re-hashing.

* ``POST /api/rockets/{rocket_id}/gain-table/regenerate``
  Server-side design of a fresh schedule via
  ``controls_design.design_{lqr,three_loop,hinf}_schedule`` (J-GS.1.4)
  + write back to the catalog. R7.34 sandbox philosophy: the default
  (``strict_physics_check=false``) regenerates even if the requested
  grid lies outside the documented ``PHYSICAL_ENVELOPE.yaml`` bounds —
  the operator is exploring, the warnings ship in the response and the
  run proceeds. The certification pipeline opts in to
  ``strict_physics_check=true`` for the legacy reject-on-violation
  behaviour (HTTP 422).

Rule #13 fail-loud: a corrupt sidecar or a design failure surfaces as
HTTP 500 with the exception class name in the detail (no silent fallback
to an empty body, no swallowed traceback). Rule #14: snake_case throughout.
Rule #16: every field these endpoints expose is consumed by the wizard's
gain-schedule heatmap (Stage 3.4b, J-GS.3) + the C++ schedulers'
binary loader (J-GS.1.9). Rule #42: ``time.time()`` does not appear in
control flow — the ISO timestamp is the deterministic
``datetime.now(timezone.utc)`` ``controls_design.design_*_schedule``
already stamps on the dataclass (Rule #20).

@req SR-CTL-GAIN-TABLE-API-001
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import sys
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field, model_validator

from m13_py.server._audience import audience
from m13_py.server import gain_artifact
from m13_py.server import gain_schedule_envelope

# ---------------------------------------------------------------------------
# Filesystem layout — parents[3] climbs from ``server/gain_table_endpoints.py``
# → ``m13_py/`` → ``py_glue/`` → repo root. Same anchor ``rockets.py`` uses
# (Rule #23 — one path resolution, two consumers).
# ---------------------------------------------------------------------------
_REPO_ROOT = Path(__file__).resolve().parents[3]
_CATALOG_ROOT = _REPO_ROOT / "web" / "public" / "data" / "rocket_models"

# Make ``tools.build_gain_schedule`` importable for the binary writer. The
# tools/ folder sits at the repo root and is not on ``sys.path`` by default
# when the server runs out of ``py_glue/m13_py``. The insert is idempotent
# (Path equality) so the FastAPI lifespan import order doesn't double-add.
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/rockets", tags=["gain-table"])

# Mirrors ``controls_design.design_lqr_schedule`` etc. — single source of truth
# for the controller dispatch (Rule #23). Sorted for the 400 message.
_SUPPORTED_CONTROLLERS: tuple[str, ...] = (
    "h-infinity", "lqr", "pid-cascade", "sliding-mode-control", "three-loop")


# ---------------------------------------------------------------------------
# Request body (Rule #14 — snake_case crosses the wire verbatim, matching
# the ``GainTableDesignParams`` Pydantic model in ``rockets.py`` field-for-
# field so the regenerate body shape and the persisted ``design_params`` block
# share one mental model).
# ---------------------------------------------------------------------------

class GainTableRegenerateRequest(BaseModel):
    """Body for ``POST /api/rockets/{id}/gain-table/regenerate``.

    Every controller-specific knob is ``Optional`` — the call falls back to
    the same defaults ``controls_design.design_*_schedule`` uses when the
    operator omits the field (Rule #20: deterministic defaults, no hidden
    state per request). The grid is required and validated below.

    Sandbox vs strict (R7.34): ``strict_physics_check=False`` is the default —
    a grid outside ``PHYSICAL_ENVELOPE.yaml`` bounds still regenerates so the
    operator can explore. The certification pipeline sets ``True`` to recover
    the pre-J-R7.34 reject-on-violation 422 behaviour.

    J-UI-REACH-PH2.4 — every field on this model is operator-tunable. The
    Page 3.4b "Regenerate" modal authors them directly (controller picker
    + Mach/altitude grid inputs + per-family weight/loop-shaping panels).
    The 11 design knobs map 1:1 to the matching ``GainTableDesignParams``
    fields on the persisted sidecar (Rule #14 parity) — both models carry
    the same audience tags so the Page 3.4b heatmap editor and the
    regenerate modal stay in sync.
    """

    controller: str = Field(
        ...,
        description=(
            'Which scheduler to design — "lqr" | "three-loop" | "h-infinity". '
            "Drives the per-family weight panel surfaced in the Regenerate "
            "modal; Page 3.4b also colours the heatmap norm accordingly "
            "(‖K‖_F for LQR, |k_a| for three-loop, ‖A_K‖ for H∞)."
        ),
        **audience("operator"),
    )
    mach_grid: list[float] = Field(
        ..., min_length=1,
        description=(
            "Mach anchor grid for the 2-D scheduler. Strictly ascending; "
            "the heatmap renders one column per Mach value. Outside the "
            "PHYSICAL_ENVELOPE bounds the sandbox warns; ``strict_physics_"
            "check=True`` rejects with 422."
        ),
        **audience("operator"),
    )
    altitude_grid_m: list[float] = Field(
        ..., min_length=1,
        description=(
            "Altitude anchor grid (m, MSL) for the 2-D scheduler. "
            "Strictly ascending; the heatmap renders one row per altitude."
        ),
        **audience("operator"),
    )

    # LQR + H∞ quadratic weights / discretisation step.
    q_attitude: Optional[float] = Field(
        None,
        description=(
            "LQR / H∞ state weight on δθ (rad²)⁻¹. Surfaced on the "
            "Regenerate modal's LQR / H∞ weights panel. None ⇒ the per-"
            "controller-family default in ``controls_design`` (Bryson §17)."
        ),
        **audience("operator"),
    )
    q_rate: Optional[float] = Field(
        None,
        description="LQR / H∞ state weight on ω (rad/s)⁻². None ⇒ family default.",
        **audience("operator"),
    )
    r_scale: Optional[float] = Field(
        None,
        description="LQR / H∞ actuator weight scaling (R = r_scale · I₃). None ⇒ family default.",
        **audience("operator"),
    )
    dt: Optional[float] = Field(
        None,
        description=(
            "Discretisation step (s) for the per-anchor DARE solve. "
            "None ⇒ catalog default. Page 3.4b honours the same dt the "
            "closed-loop runner uses at run time."
        ),
        **audience("operator"),
    )
    # Three-loop pole-placement targets.
    zeta_inner: Optional[float] = Field(
        None,
        description="three-loop inner-loop damping ratio target. None ⇒ default 0.7.",
        **audience("operator"),
    )
    loop_gain: Optional[float] = Field(
        None,
        description="three-loop outer-loop crossover gain (rad/s). None ⇒ family default.",
        **audience("operator"),
    )
    split_ratio: Optional[float] = Field(
        None,
        description="three-loop inner/outer crossover separation factor. None ⇒ default 3.0.",
        **audience("operator"),
    )
    # H∞ mixed-sensitivity weight.
    rho: Optional[float] = Field(
        None,
        description=(
            "H∞ mixed-sensitivity tracking-vs-disturbance trade-off. None ⇒ "
            "family default. Surfaced on the H∞ weights panel only."
        ),
        **audience("operator"),
    )
    # Sliding-mode-control knobs (J-R-CTRL-1-WIRE-smc). Surfaced on the
    # Regenerate modal's SMC panel only. None ⇒ the documented default in
    # ``controls_design.design_smc_schedule``.
    lambda_surface: Optional[float] = Field(
        None,
        description=(
            "SMC sliding-manifold slope λ (1/s). Larger = faster but stiffer "
            "surface convergence. None ⇒ default 10.0. Static across the grid "
            "(stored in design_params, NOT per anchor)."
        ),
        **audience("operator"),
    )
    k_frac: Optional[float] = Field(
        None,
        description=(
            "SMC robust gain K as a FRACTION of the per-axis moment authority "
            "(q·S·d·|Cm_δ|·δ_max). Scheduled per anchor. None ⇒ default 0.5."
        ),
        **audience("operator"),
    )
    eta_frac: Optional[float] = Field(
        None,
        description=(
            "SMC reaching-law gain η as a fraction of pitch moment authority. "
            "Scheduled per anchor. None ⇒ default 0.3."
        ),
        **audience("operator"),
    )
    phi: Optional[float] = Field(
        None,
        description=(
            "SMC boundary-layer thickness Φ (anti-chatter, per axis). "
            "Scheduled per anchor (constant across the grid by default). "
            "None ⇒ default 1.0."
        ),
        **audience("operator"),
    )
    # PID-cascade pole-placement targets (J-R-CTRL-1-WIRE-pid-cascade).
    # Surfaced on the Regenerate modal's PID panel only. None ⇒ the documented
    # default in ``controls_design.design_pid_schedule``.
    zeta_rate: Optional[float] = Field(
        None,
        description=(
            "PID-cascade inner rate-loop closed-loop damping ratio. "
            "None ⇒ default 0.7. Scheduled (drives Kp/Ki per anchor)."
        ),
        **audience("operator"),
    )
    rate_bw_factor: Optional[float] = Field(
        None,
        description=(
            "PID-cascade inner rate-loop bandwidth as a multiple of the "
            "airframe short-period frequency (ω_rate = factor·ω_af, clamped). "
            "None ⇒ default 3.0."
        ),
        **audience("operator"),
    )
    rate_bw_min: Optional[float] = Field(
        None,
        description=(
            "PID-cascade rate-loop bandwidth floor (rad/s) so low-q anchors "
            "stay responsive. None ⇒ default 8.0."
        ),
        **audience("operator"),
    )
    rate_bw_max: Optional[float] = Field(
        None,
        description=(
            "PID-cascade rate-loop bandwidth ceiling (rad/s) vs. actuator / "
            "sensor lag. None ⇒ default 80.0."
        ),
        **audience("operator"),
    )
    loop_separation: Optional[float] = Field(
        None,
        description=(
            "PID-cascade rate-to-attitude bandwidth separation (ω_rate / "
            "ω_attitude). None ⇒ default 4.0."
        ),
        **audience("operator"),
    )
    integral_separation: Optional[float] = Field(
        None,
        description=(
            "PID-cascade rate-loop integral-zero separation (ω_rate / "
            "integral-zero) for SS rejection without phase lag. None ⇒ "
            "default 6.0."
        ),
        **audience("operator"),
    )
    # Shared actuator-saturation envelope (deg) + LQR aero-coupling toggle.
    delta_max_deg: Optional[float] = Field(
        None,
        description=(
            "Actuator saturation envelope (deg) shared across all "
            "controller families. Determines the moment_max sized by "
            "(q·S·d·|Cm_δ|·δ_max). None ⇒ catalog default."
        ),
        **audience("operator"),
    )
    include_aero_stiffness: Optional[bool] = Field(
        None,
        description=(
            "LQR-only Bryson §17 aero-coupling toggle. False ⇒ rigid-body "
            "linearisation; True ⇒ aero stiffness included in the A matrix. "
            "None ⇒ catalog default (typically True)."
        ),
        **audience("operator"),
    )

    # R7.34 sandbox vs strict. Default False: regenerate proceeds and warnings
    # surface in the response; True: any envelope/physics violation → 422.
    strict_physics_check: bool = Field(
        False,
        description=(
            "R7.34 sandbox vs strict toggle. False (default) = regenerate "
            "proceeds; envelope violations surface as warnings. True = any "
            "PHYSICAL_ENVELOPE / Rule #18 violation rejects with 422. The "
            "Page 3.4b operator UI does NOT surface this knob (it stays in "
            "sandbox so the operator can explore); the certification "
            "pipeline flips it to True."
        ),
        **audience("operator"),
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _rocket_dir(rocket_id: str) -> Path:
    """Resolve the on-disk folder for ``rocket_id`` or 404 if absent.

    The check is a directory probe (not a YAML load) so a half-promoted
    rocket whose ``rocket_properties.yaml`` is being edited still resolves
    here — the JSON sidecar may or may not exist independently. Reuses
    nothing from ``rockets.py`` deliberately: the SSOT for "does this
    folder exist" is the filesystem, not the in-memory catalog cache.
    """
    folder = _CATALOG_ROOT / rocket_id
    if not folder.is_dir():
        raise HTTPException(status_code=404, detail=f"unknown rocket: {rocket_id}")
    return folder


def _load_envelope_bounds() -> Optional[dict[str, tuple[float, float]]]:
    """Read Mach + altitude bounds from ``PHYSICAL_ENVELOPE.yaml``.

    Returns ``None`` when PyYAML is unavailable or the registry file /
    expected entries are missing — the caller treats ``None`` as "envelope
    check unavailable in this environment". Under ``strict_physics_check``
    that is now fail-closed (503), not a silent skip (F-STRICTNOOP). When the
    envelope IS available, returns the two ranges keyed by the registry id
    used in ``J-GS.2.7``: ``gain-schedule-mach-axis`` +
    ``gain-schedule-altitude-axis``.

    Honest absence (Rule #38): a parse failure / missing entry surfaces
    as ``None`` rather than a fabricated wide-open range — the caller
    knows it cannot strictly enforce and acts accordingly.
    """
    try:
        import yaml  # noqa: PLC0415 — optional heavy import; tolerate absent yaml
    except ImportError:
        logger.warning("PyYAML unavailable; PHYSICAL_ENVELOPE strict check disabled")
        return None

    envelope_path = _REPO_ROOT / "docs" / "system" / "PHYSICAL_ENVELOPE.yaml"
    if not envelope_path.is_file():
        return None

    try:
        data = yaml.safe_load(envelope_path.read_text(encoding="utf-8")) or {}
        entries_raw = data.get("entries", [])
        if not isinstance(entries_raw, list):
            return None
        by_id = {
            e["id"]: e
            for e in entries_raw
            if isinstance(e, dict) and isinstance(e.get("id"), str)
        }
        mach_entry = by_id.get("gain-schedule-mach-axis")
        alt_entry = by_id.get("gain-schedule-altitude-axis")
        if not isinstance(mach_entry, dict) or not isinstance(alt_entry, dict):
            return None
        mach_min = mach_entry.get("min")
        mach_max = mach_entry.get("max")
        alt_min = alt_entry.get("min")
        alt_max = alt_entry.get("max")
        if not all(isinstance(v, (int, float)) for v in (mach_min, mach_max, alt_min, alt_max)):
            return None
        return {
            "mach": (float(mach_min), float(mach_max)),
            "altitude_m": (float(alt_min), float(alt_max)),
        }
    except Exception:  # noqa: BLE001  # allow-silent-except: registry parse failure → honest absence per Rule #38 (when the bound source is unreadable, strict check DEGRADES — it does not fake a wide-open envelope) (J-R7.SIGNING-KEY-FAILLOUD)
        logger.exception("PHYSICAL_ENVELOPE parse failed; strict check disabled")
        return None


def _enforce_envelope_strict(
    mach_grid: list[float], altitude_grid_m: list[float]
) -> None:
    """Reject grids outside ``PHYSICAL_ENVELOPE.yaml`` bounds (strict mode).

    Called only when ``strict_physics_check=True``. Fail-closed (Rule #13):
    if the envelope registry cannot be consulted the gate raises 503 rather
    than silently passing (F-STRICTNOOP). When bounds ARE available a
    violation raises 422 with the offending value + the offended range, so
    the cert pipeline gets the exact failure context.
    """
    envelope = _load_envelope_bounds()
    if envelope is None:
        # F-STRICTNOOP closure: a cert-facing STRICT gate must fail CLOSED
        # (Rule #13). "Cannot consult the envelope registry" is not
        # "grid verified OK" — the previous no-op silently certified an
        # unchecked grid whenever PyYAML / PHYSICAL_ENVELOPE.yaml was
        # unavailable. Refuse with 503 so the caller fixes the environment
        # instead of shipping an unverified grid under a strict flag.
        logger.error(
            "strict_physics_check requested but PHYSICAL_ENVELOPE unavailable "
            "— refusing to certify (fail-closed)"
        )
        raise HTTPException(
            status_code=503,
            detail=(
                "strict_physics_check requested but the physical-envelope "
                "registry is unavailable; cannot certify the grid (fail-closed)"
            ),
        )

    mach_min, mach_max = envelope["mach"]
    alt_min, alt_max = envelope["altitude_m"]
    for m in mach_grid:
        if not (mach_min <= m <= mach_max):
            raise HTTPException(
                status_code=422,
                detail=(
                    f"strict_physics_check: Mach {m} outside envelope "
                    f"[{mach_min}, {mach_max}]"
                ),
            )
    for a in altitude_grid_m:
        if not (alt_min <= a <= alt_max):
            raise HTTPException(
                status_code=422,
                detail=(
                    f"strict_physics_check: altitude {a} m outside envelope "
                    f"[{alt_min}, {alt_max}]"
                ),
            )


def _design_params(request: GainTableRegenerateRequest) -> dict[str, Any]:
    """Slice the optional design knobs out of the request body.

    Returns ONLY the keys the caller actually set — every ``None`` is
    omitted so ``controls_design.design_*_schedule`` falls back to its own
    documented defaults (the dataclass-default vs explicit-None distinction
    matters: passing ``q_attitude=None`` to the design function would mask
    its default behind a no-op kwarg).
    """
    raw = {
        "q_attitude": request.q_attitude,
        "q_rate": request.q_rate,
        "r_scale": request.r_scale,
        "dt": request.dt,
        "zeta_inner": request.zeta_inner,
        "loop_gain": request.loop_gain,
        "split_ratio": request.split_ratio,
        "rho": request.rho,
        "lambda_surface": request.lambda_surface,
        "k_frac": request.k_frac,
        "eta_frac": request.eta_frac,
        "phi": request.phi,
        "zeta_rate": request.zeta_rate,
        "rate_bw_factor": request.rate_bw_factor,
        "rate_bw_min": request.rate_bw_min,
        "rate_bw_max": request.rate_bw_max,
        "loop_separation": request.loop_separation,
        "integral_separation": request.integral_separation,
        "delta_max_deg": request.delta_max_deg,
        "include_aero_stiffness": request.include_aero_stiffness,
    }
    return {k: v for k, v in raw.items() if v is not None}


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.get(
    "/{rocket_id}/gain-table",
    responses={
        200: {"description": "JSON sidecar (controls_design.schedule_to_json_dict)"},
        404: {"description": "Unknown rocket or no gain table on disk"},
        500: {"description": "Corrupt sidecar (fail-loud, Rule #13)"},
    },
)
def get_gain_table_json(rocket_id: str) -> dict[str, Any]:
    """Return the rocket's ``gain_table.json`` sidecar.

    The body shape is locked by ``schedule_to_json_dict`` in
    ``controls_design.py`` (Rule #14 parity anchor) — schema_version +
    preset_id + controller_kind + axes + design_params + derived metadata +
    row-major ``anchors[]``. A corrupt sidecar surfaces as 500 (Rule #13
    fail-loud): the JSON is the wire contract; an OS error or malformed
    JSON is a bug, not a "graceful degradation" candidate.
    """
    folder = _rocket_dir(rocket_id)
    sidecar = folder / "gain_table.json"
    if not sidecar.is_file():
        raise HTTPException(
            status_code=404,
            detail=(
                f"no gain table for rocket '{rocket_id}' — "
                "POST /gain-table/regenerate to generate one."
            ),
        )
    try:
        return json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        # Corrupt sidecar = bug, not silent fallback. The type name in the
        # detail names the failure mode without leaking a stack trace.
        logger.error("corrupt gain_table.json for %s: %s", rocket_id, exc)
        raise HTTPException(
            status_code=500,
            detail=f"corrupt gain_table.json for '{rocket_id}': {type(exc).__name__}",
        ) from exc


@router.get(
    "/{rocket_id}/gain-table.bin",
    responses={
        200: {"description": "Packed JGTB binary blob"},
        404: {"description": "Unknown rocket or no binary on disk"},
        500: {"description": "Read failure (fail-loud, Rule #13)"},
    },
)
def get_gain_table_binary(rocket_id: str) -> Response:
    """Return the rocket's ``gain_table.bin`` blob.

    The body is the byte-for-byte `JGTB` format defined in
    ``core_cpp/include/jihad/control/gain_table.hpp`` (LQR today; JTLS for
    three-loop and a JHIF variant for H∞ are planned in J-GS.1.x). The
    ``X-SHA256`` header carries the same digest the sidecar stamps as
    ``sha256`` so a downstream cache or the parity gate
    (``tools/check_gain_table_parity.py``, J-GS.2.4) can compare without
    re-hashing — the cross-format parity anchor (Rule #14).

    Content-Disposition: attachment with a stable filename so the wizard
    can offer a "Download binary" link directly from the heatmap (J-GS.3).
    """
    folder = _rocket_dir(rocket_id)
    binary = folder / "gain_table.bin"
    if not binary.is_file():
        raise HTTPException(
            status_code=404,
            detail=f"no gain_table.bin for rocket '{rocket_id}'",
        )
    try:
        data = binary.read_bytes()
    except OSError as exc:
        logger.error("failed to read gain_table.bin for %s: %s", rocket_id, exc)
        raise HTTPException(
            status_code=500,
            detail=f"read failure for '{rocket_id}': {type(exc).__name__}",
        ) from exc
    return Response(
        content=data,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{rocket_id}_gain_table.bin"',
            "X-SHA256": hashlib.sha256(data).hexdigest(),
        },
    )


@router.get(
    "/{rocket_id}/gain-table/derived-grid",
    responses={
        200: {"description": "Aero-derived Mach × altitude grid (§8 FlightConditionGrid)"},
        404: {"description": "Unknown rocket"},
        422: {"description": "Aero coverage cannot support a design grid (fail-loud, Rule #13)"},
    },
)
def get_gain_table_derived_grid(rocket_id: str) -> dict[str, Any]:
    """Return the design Mach × altitude grid DERIVED from this rocket's aero data.

    §8 / §11.2 — the scheduling grid is NOT operator free-text; it is the set
    of Mach knots the aero tables ACTUALLY cover (∩ the reachable operating
    envelope). The Regenerate dialog reads this to render the grid read-only
    instead of inviting the operator to type Mach values with no aerodynamic
    data behind them (the founding defect: a literal Mach 0.5..3.0 on a rocket
    whose CSV coverage ends at 1.0 → the design would extrapolate or reject).
    The grid is content-addressed so a design artifact can pin the exact grid
    it was built against (Rule #37/#20).

    A rocket whose aero coverage cannot support any grid surfaces as 422 with
    the by-name reason (Rule #13 fail-loud) — never a fabricated wide grid.
    """
    _rocket_dir(rocket_id)  # 404 on unknown rocket (directory probe)
    try:
        grid = gain_schedule_envelope.build_flight_condition_grid(rocket_id)
    except gain_schedule_envelope.AeroDomainError as exc:
        # No v2 aero block / missing CSVs / non-overlapping coverage — the
        # grid cannot be derived. Name the reason (Rule #13), do not fabricate.
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (FileNotFoundError, OSError) as exc:
        raise HTTPException(
            status_code=422,
            detail=f"aero data unavailable for '{rocket_id}': {type(exc).__name__}",
        ) from exc
    env = grid.envelope
    return {
        "preset_id": grid.preset_id,
        "mach_axis": list(grid.mach_axis),
        "altitude_axis_m": list(grid.altitude_axis_m),
        "envelope": {
            "mach_min": env.mach_min,
            "mach_max": env.mach_max,
            "altitude_min_m": env.altitude_min_m,
            "altitude_max_m": env.altitude_max_m,
            "altitude_datum": env.altitude_datum,
            "clipped_by": list(env.clipped_by),
        },
        "aero_snapshot_sha256": grid.aero_snapshot_sha256,
        "content_sha256": grid.content_sha256,
    }


@router.post(
    "/{rocket_id}/gain-table/regenerate",
    responses={
        200: {"description": "Fresh JSON sidecar"},
        400: {"description": "Invalid controller / grid"},
        422: {"description": "Strict physics check failed"},
        500: {"description": "Design failure (fail-loud, Rule #13)"},
    },
)
def regenerate_gain_table(
    rocket_id: str, request: GainTableRegenerateRequest
) -> dict[str, Any]:
    """Design a fresh schedule + write JSON sidecar (+ LQR binary).

    Dispatches on ``request.controller`` to the matching batch designer in
    ``controls_design.py`` (Rule #23 — the same function the J-GS.1.5 CLI
    calls). Writes the JSON sidecar always; writes the binary only when
    every anchor succeeded AND the controller is LQR (the `JGTB` format
    has no failure slot today — three-loop ``JTLS`` + H∞ ``JHIF`` land in
    J-GS.1.x).

    Sandbox vs strict (R7.34): the default ``strict_physics_check=False``
    bypasses the ``PHYSICAL_ENVELOPE.yaml`` Mach + altitude bounds check
    so the operator can explore a grid outside the documented envelope —
    the run proceeds, the per-anchor design errors are counted honestly
    (Rule #38), and the sidecar carries ``success_count`` /
    ``failure_count`` so the operator can see what survived. The cert
    pipeline opts in to ``True`` to recover the legacy reject-on-violation
    behaviour (HTTP 422 before any design call).

    A design failure is fail-loud (Rule #13): any exception from the
    batch designer surfaces as 500 with the type name + message in the
    detail — the operator sees what broke, no silent empty body.
    """
    folder = _rocket_dir(rocket_id)

    # Lazy import — the batch designer pulls in numpy + m13_py bindings,
    # which we should not load just to serve the GET surface.
    from . import controls_design  # noqa: PLC0415

    # Validate the controller against the same enum the C++ schedulers
    # accept (Rule #14 parity — drift here would 500 downstream).
    if request.controller not in _SUPPORTED_CONTROLLERS:
        raise HTTPException(
            status_code=400,
            detail=(
                f"unsupported controller '{request.controller}' — "
                f"choose one of {sorted(_SUPPORTED_CONTROLLERS)}."
            ),
        )

    # Grid sanity (cheaper to reject here than to surface a cryptic
    # ValueError from _validate_grid downstream). Rule #13 fail-loud +
    # Rule #20 determinism — sorted ascending is the contract the C++
    # bilinear scheduler relies on; we do NOT silently sort.
    if any(not math.isfinite(m) for m in request.mach_grid):
        raise HTTPException(status_code=400, detail="mach_grid contains non-finite values")
    if any(not math.isfinite(a) for a in request.altitude_grid_m):
        raise HTTPException(
            status_code=400, detail="altitude_grid_m contains non-finite values"
        )
    if list(request.mach_grid) != sorted(request.mach_grid):
        raise HTTPException(
            status_code=400, detail="mach_grid must be sorted ascending"
        )
    if list(request.altitude_grid_m) != sorted(request.altitude_grid_m):
        raise HTTPException(
            status_code=400, detail="altitude_grid_m must be sorted ascending"
        )

    # Strict mode envelope check (Rule #32) — the cert pipeline opt-in.
    if request.strict_physics_check:
        _enforce_envelope_strict(request.mach_grid, request.altitude_grid_m)

    design_kwargs = _design_params(request)

    # Dispatch on controller. Per-anchor failures stay inside the batch
    # wrapper's ``design_error`` field (Rule #38 honest report); only
    # construction-time / argument-validity errors raise here.
    try:
        designers = {
            "lqr": controls_design.design_lqr_schedule,
            "three-loop": controls_design.design_three_loop_schedule,
            "pid-cascade": controls_design.design_pid_schedule,
            "sliding-mode-control": controls_design.design_smc_schedule,
            "h-infinity": controls_design.design_hinf_schedule,
        }
        schedule = designers[request.controller](
            rocket_id,
            request.mach_grid,
            request.altitude_grid_m,
            **design_kwargs,
        )
    except (ValueError, TypeError) as exc:
        # Argument-validity error (unknown preset, bad knob range, etc.)
        # — 400 reads better than 500 for an operator typo. The original
        # exception class name surfaces so the wizard can show a precise
        # diagnostic (Rule #13).
        logger.warning(
            "design rejected for %s/%s: %s", rocket_id, request.controller, exc
        )
        raise HTTPException(
            status_code=400,
            detail=f"design rejected: {type(exc).__name__}: {exc}",
        ) from exc
    except Exception as exc:  # noqa: BLE001 — Rule #13 fail-loud
        # Anything else (pybind import failure, DARE solver crash, missing
        # aero CSV…) is a server-side bug — 500 with the class name + no
        # stack trace leakage in the body.
        logger.exception("schedule design failed for %s: %s", rocket_id, exc)
        raise HTTPException(
            status_code=500,
            detail=f"design failed: {type(exc).__name__}: {exc}",
        ) from exc

    # Build the JSON dict from the schedule (single source of truth for
    # the wire shape — Rule #23, same function the CLI uses).
    json_dict = controls_design.schedule_to_json_dict(schedule)

    # Write the JSON sidecar unconditionally (the file is the catalog
    # SoT — even a partial schedule with N successes/M failures is useful
    # information for the operator; the sidecar carries the honest
    # success_count / failure_count breakdown).
    sidecar = folder / "gain_table.json"

    # pid-cascade with every anchor designed goes through the §9.2 atomic
    # transaction (pack → decode parity → dependency pin → atomic write of
    # json + bin + manifest). This replaces the historical "JSON first, binary
    # best-effort" split that let the two files diverge (§0.7).
    if request.controller == "pid-cascade" and schedule.failure_count == 0:
        try:
            deps = gain_artifact.resolve_dependency_files(folder)
            gain_artifact.commit_pid_cascade_bundle(
                folder, json_dict, dependency_files=deps)
        except gain_artifact.GainArtifactError as exc:
            # A schedule that packs+parities cleanly should never land here;
            # an envelope / completeness violation is a genuine 422.
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(
                status_code=500,
                detail=f"failed to commit gain artifact: {exc}",
            ) from exc
        return json_dict

    # Write the binary BEFORE re-serialising the JSON so the SHA-256 can
    # be stamped on the sidecar — the cross-format parity anchor that
    # ``tools/check_gain_table_parity.py`` (J-GS.2.4) enforces. The packed
    # formats available today: LQR → JGTB, pid-cascade → JPID. Three-loop
    # (JTLS) / H∞ (JHIF) / SMC packers land in their J-GS.1.x rows; until
    # then those controllers ship JSON-only (the runtime loader reads JSON).
    binary = folder / "gain_table.bin"
    _BINARY_PACKERS = {
        "lqr": "pack_lqr_schedule_to_bytes",
        "pid-cascade": "pack_pid_cascade_schedule_to_bytes",
    }
    packer_name = _BINARY_PACKERS.get(request.controller)
    if packer_name is not None and schedule.failure_count == 0:
        try:
            import tools.build_gain_schedule as _bgs  # noqa: PLC0415

            blob = getattr(_bgs, packer_name)(schedule)
            binary.write_bytes(blob)
            json_dict["sha256"] = hashlib.sha256(blob).hexdigest()
        except ImportError as exc:
            # tools/ not importable in this environment — deferred wire-up,
            # documented in the GAIN_SCHEDULING_PLAN. The JSON still ships.
            logger.warning(
                "tools.build_gain_schedule unavailable for binary write: %s", exc
            )
        except (ValueError, OSError) as exc:
            # Packing or write failure — log loud but don't 500 (the JSON
            # part of the contract has succeeded; the binary is the
            # secondary surface).
            logger.warning("gain_table.bin write skipped for %s: %s", rocket_id, exc)
    elif packer_name is not None:
        logger.info(
            "skipping gain_table.bin for %s: %d/%d anchors failed",
            rocket_id,
            schedule.failure_count,
            len(schedule.anchors),
        )
    else:
        # Three-loop / H∞ / SMC — packed binary format pending (J-GS.1.x).
        logger.info(
            "skipping binary for %s: controller=%s (JGTB/JPID packers today)",
            rocket_id,
            request.controller,
        )

    # Now serialise the sidecar (with the binary's SHA-256 stamped in when
    # available). ``indent=2`` matches the CLI's writer for visual diff.
    sidecar.write_text(json.dumps(json_dict, indent=2) + "\n", encoding="utf-8")

    return json_dict


# ---------------------------------------------------------------------------
# J-GS.3.4 — Per-cell edit endpoint (PUT /gain-table/cell).
#
# Reads the existing gain_table.json sidecar, applies a single per-cell
# override at (i_mach, i_alt), writes the updated JSON back, and re-packs
# the binary for LQR/pid-cascade. This closes the MOCK_DEBT::
# gain-schedule-2d-editor-pending gap — the operator's heatmap cell edits
# now persist to the catalog source of truth, not just in-memory sandbox.
# ---------------------------------------------------------------------------

# Rule #32 physical-envelope ceiling for any single scheduled-gain / cost-matrix
# / controller-state entry written through the per-cell edit path. LQR ``K``,
# three-loop ``k_*``, H∞ state-space, SMC and PID gains for tactical airframes
# live within O(1e-3 .. 1e3); 1e6 is a generous sanity ceiling that rejects
# absurd injections (a NaN pack, a 1e30 blow-up) without truncating a legitimate
# extreme. This value-level guard is defense-in-depth on the WRITE path
# (Rule #12 adversarial-input) and is deliberately independent of the endpoint's
# auth model — a corrupt value must be refused regardless of who sent it.
_MAX_ABS_GAIN = 1.0e6


def _assert_gain_finite_bounded(value: Any, field_name: str) -> None:
    """Recursively reject non-finite / absurd-magnitude gain values.

    Walks a scalar, ``list[float]`` or ``list[list[float]]`` and raises
    ``ValueError`` (surfaced by Pydantic as HTTP 422) on the FIRST NaN/Inf
    or ``|v| > _MAX_ABS_GAIN``. Pydantic v2 accepts NaN/Inf for ``float``
    fields by default, so this guard is what actually keeps a poisoned gain
    out of ``gain_table.json`` and the re-packed ``.bin`` (Rule #12/#32/#13).
    """
    if isinstance(value, bool):
        # bool is an int subclass; it is never a valid gain scalar.
        raise ValueError(f"{field_name}: boolean is not a valid gain value")
    if isinstance(value, (list, tuple)):
        for item in value:
            _assert_gain_finite_bounded(item, field_name)
        return
    if isinstance(value, (int, float)):
        v = float(value)
        if not math.isfinite(v):
            raise ValueError(f"{field_name}: non-finite gain value ({value!r})")
        if abs(v) > _MAX_ABS_GAIN:
            raise ValueError(
                f"{field_name}: gain magnitude {v} exceeds physical ceiling "
                f"{_MAX_ABS_GAIN} (Rule #32 envelope)"
            )
        return
    raise ValueError(
        f"{field_name}: unexpected gain value type {type(value).__name__}"
    )


class GainTableCellEditRequest(BaseModel):
    """Body for ``PUT /api/rockets/{id}/gain-table/cell``.

    Carries the (i_mach, i_alt) grid coordinates + the per-controller
    gain fields the operator edited in the GainCellEditor modal. Only
    the fields the operator touched are sent; the server merges them
    onto the existing anchor (last-write-wins per field).

    Every gain-bearing field is validated for finiteness + physical
    magnitude before it can reach the JSON sidecar / re-packed ``.bin``
    (Rule #12/#32 — see ``_assert_gain_finite_bounded``).
    """

    i_mach: int = Field(..., ge=0, description="Mach axis index (0-based).")
    i_alt: int = Field(..., ge=0, description="Altitude axis index (0-based).")

    # LQR
    K: Optional[list[list[float]]] = None
    P: Optional[list[list[float]]] = None

    # three-loop
    k_a: Optional[float] = None
    k_q: Optional[float] = None
    k_d: Optional[float] = None
    k_roll: Optional[float] = None

    # H∞
    A_K: Optional[list[list[float]]] = None
    B_K: Optional[list[list[float]]] = None
    C_K: Optional[list[list[float]]] = None
    D_K: Optional[list[list[float]]] = None

    # sliding-mode-control
    smc_K: Optional[list[float]] = None
    smc_Phi: Optional[list[float]] = None
    smc_eta: Optional[float] = None

    # pid-cascade
    pid_kp_rate_pitch: Optional[float] = None
    pid_ki_rate_pitch: Optional[float] = None
    pid_kd_rate_pitch: Optional[float] = None
    pid_kp_rate_yaw: Optional[float] = None
    pid_ki_rate_yaw: Optional[float] = None
    pid_kd_rate_yaw: Optional[float] = None
    pid_kp_rate_roll: Optional[float] = None
    pid_ki_rate_roll: Optional[float] = None
    pid_kd_rate_roll: Optional[float] = None
    pid_k_att_pitch: Optional[float] = None
    pid_k_att_yaw: Optional[float] = None
    pid_k_att_roll: Optional[float] = None

    # Fields validated for finiteness + magnitude (everything except the
    # two integer grid indices, which carry their own ``ge=0`` constraint).
    _GAIN_FIELDS = (
        "K", "P", "k_a", "k_q", "k_d", "k_roll",
        "A_K", "B_K", "C_K", "D_K",
        "smc_K", "smc_Phi", "smc_eta",
        "pid_kp_rate_pitch", "pid_ki_rate_pitch", "pid_kd_rate_pitch",
        "pid_kp_rate_yaw", "pid_ki_rate_yaw", "pid_kd_rate_yaw",
        "pid_kp_rate_roll", "pid_ki_rate_roll", "pid_kd_rate_roll",
        "pid_k_att_pitch", "pid_k_att_yaw", "pid_k_att_roll",
    )

    @model_validator(mode="after")
    def _validate_gain_values(self) -> "GainTableCellEditRequest":
        """Reject a NaN/Inf or absurd-magnitude gain before it is persisted.

        Rule #12/#32/#13: the write path must refuse a poisoned value at the
        boundary — a NaN that packs cleanly into ``gain_table.bin`` is exactly
        the adversarial input this endpoint previously accepted unbounded.

        §9.3 sign envelope: a scheduled PID-cascade gain is a *stabilising*
        loop gain, so a NEGATIVE value is destabilising positive feedback (the
        founding §0.2 defect was a hand-edited ``pid_k_att_roll = -2.9`` that
        the finite+magnitude guard accepted). The 12 ``pid_*`` fields are
        unambiguously pid-cascade gains by name, so any negative one is
        rejected here regardless of the table's controller_kind (Rule #32).
        """
        for name in self._GAIN_FIELDS:
            val = getattr(self, name, None)
            if val is not None:
                _assert_gain_finite_bounded(val, name)
        # §9.3 — reject negative PID-cascade positional gains (Rule #23:
        # reuse the one envelope validator that also guards the commit path).
        pid_fields = {
            name: getattr(self, name, None)
            for name in gain_artifact.GAIN_FIELDS
        }
        try:
            gain_artifact.validate_pid_gain_fields(pid_fields)
        except gain_artifact.GainArtifactError as exc:
            raise ValueError(str(exc)) from exc
        return self


@router.put(
    "/{rocket_id}/gain-table/cell",
    responses={
        200: {"description": "Updated JSON sidecar"},
        404: {"description": "Unknown rocket or no gain table"},
        400: {"description": "Cell coordinates out of bounds"},
        500: {"description": "Write failure (fail-loud, Rule #13)"},
    },
)
def update_gain_table_cell(
    rocket_id: str, request: GainTableCellEditRequest
) -> dict[str, Any]:
    """Apply a per-cell edit to the rocket's gain_table.json sidecar.

    Reads the existing sidecar, finds the anchor at (i_mach, i_alt),
    merges the operator's edited fields onto it, writes the updated
    JSON back, and re-packs the binary (for LQR/pid-cascade). The
    ``modified`` flag is stamped on the anchor so the heatmap surfaces
    the amber-dot indicator on reload.

    Rule #13: every failure is fail-loud (404/400/500 with detail).
    Rule #20: deterministic — same input → same output.
    Rule #14: snake_case field names match the TS GainCellSavePayload.
    """
    folder = _rocket_dir(rocket_id)
    sidecar = folder / "gain_table.json"

    if not sidecar.exists():
        raise HTTPException(
            status_code=404,
            detail=f"no gain_table.json for rocket '{rocket_id}'",
        )

    try:
        data = json.loads(sidecar.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        raise HTTPException(
            status_code=500,
            detail=f"failed to read gain_table.json: {exc}",
        ) from exc

    # Find the anchor at (i_mach, i_alt).
    anchors = data.get("anchors", [])
    target_idx: Optional[int] = None
    for idx, a in enumerate(anchors):
        if a.get("i_mach") == request.i_mach and a.get("i_alt") == request.i_alt:
            target_idx = idx
            break

    if target_idx is None:
        raise HTTPException(
            status_code=400,
            detail=(
                f"cell ({request.i_mach}, {request.i_alt}) not found in "
                f"gain table for '{rocket_id}'"
            ),
        )

    # Merge the edited fields onto the existing anchor (last-write-wins).
    edit_fields = request.model_dump(exclude_none=True)
    edit_fields.pop("i_mach", None)
    edit_fields.pop("i_alt", None)
    edit_fields["modified"] = True

    anchors[target_idx].update(edit_fields)
    data["anchors"] = anchors

    controller = data.get("controller_kind", "")

    # pid-cascade edits go through the §9.2 atomic transaction: pack → decode
    # parity → dependency pin → atomic write of json + bin + manifest, all or
    # nothing (Rule #13). This closes the §0.7 divergence — before this, the
    # binary re-pack was silently skipped (``json_dict_to_schedule`` never
    # existed) so a saved cell reached the JSON but never the ``.bin`` the
    # embedded loader reads.
    if controller == "pid-cascade":
        try:
            deps = gain_artifact.resolve_dependency_files(folder)
            gain_artifact.commit_pid_cascade_bundle(
                folder, data, dependency_files=deps)
        except gain_artifact.GainArtifactError as exc:
            # An out-of-envelope / incomplete / non-runnable schedule is a
            # client error (422) — the operator's edit produced an artifact
            # that cannot be committed (e.g. a negative positional gain, or a
            # table with a still-missing anchor gain).
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(
                status_code=500,
                detail=f"failed to commit gain artifact: {exc}",
            ) from exc
        return data

    # Non-pid-cascade controllers keep the JSON-only write (their JPID/JGTB
    # atomic path lands with their own packers in the J-GS.1.x rows; the
    # runtime loader reads the JSON sidecar today).
    try:
        sidecar.write_text(
            json.dumps(data, indent=2) + "\n", encoding="utf-8",
        )
    except OSError as exc:
        raise HTTPException(
            status_code=500,
            detail=f"failed to write gain_table.json: {exc}",
        ) from exc

    # LQR binary re-pack stays best-effort until its ``json_dict_to_schedule``
    # inverse lands (the JSON sidecar is the SoT the runtime loader reads).
    binary = folder / "gain_table.bin"
    _BINARY_PACKERS_CELL = {
        "lqr": "pack_lqr_schedule_to_bytes",
    }
    packer_name = _BINARY_PACKERS_CELL.get(controller)
    if packer_name is not None:
        try:
            import tools.build_gain_schedule as _bgs  # noqa: PLC0415
            from . import controls_design  # noqa: PLC0415

            json_to_schedule = getattr(
                controls_design, "json_dict_to_schedule", None,
            )
            if json_to_schedule is not None:
                schedule = json_to_schedule(data)
                blob = getattr(_bgs, packer_name)(schedule)
                binary.write_bytes(blob)
                data["sha256"] = hashlib.sha256(blob).hexdigest()
                # Re-write the JSON with the updated SHA-256.
                sidecar.write_text(
                    json.dumps(data, indent=2) + "\n", encoding="utf-8",
                )
            else:
                logger.info(
                    "json_dict_to_schedule unavailable — binary re-pack "
                    "skipped for %s (JSON sidecar is the SoT)",
                    rocket_id,
                )
        except ImportError as exc:
            logger.warning(
                "tools.build_gain_schedule unavailable for cell-edit binary: %s", exc
            )
        except (ValueError, OSError, KeyError) as exc:
            logger.warning("gain_table.bin re-pack skipped for %s: %s", rocket_id, exc)

    return data
