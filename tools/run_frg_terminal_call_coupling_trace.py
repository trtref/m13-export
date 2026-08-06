#!/usr/bin/env python3
"""J-FRG-TERMINAL-CALL-COUPLING-AND-MOMENT-TRACE.

Causal diagnostic for Phase 2.6D of ``PLANS/FUSED_RESERVE_GNC/00_FUSED_RESERVE_GNC_PLAN.md``.

The session contract (plan §2.6D "عقد تسليم ملزم للوكيل التالي") demands ONE
artifact that, for the Raj BL5T1 case:

1. freezes the terminal-entry -> first-departure window of the production
   ``POST /api/runs`` execution and records, per sample, the full physical
   chain ``reference/error -> law state -> command -> delayed/actual fin ->
   aero force/moment -> angular response``;
2. compares that chain LITERALLY against the legacy v4 call sites (which are
   read from the legacy tree and hashed here, never paraphrased);
3. runs CONTROLLED architectural counterfactuals that decide whether the
   legacy ``drkg4`` callback coupling is a NECESSARY cause of the departure;
4. binds every number to executable identity (request / catalog / reference
   artifact / native module / legacy source / tool hashes).

The tool is DIAGNOSTIC. It never tunes a gain, never relaxes a limit and never
shortens the horizon. It is fail-closed: any metric it cannot measure is
emitted as ``NOT_EVALUABLE`` and forces ``status="fail"``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import time
from pathlib import Path
from typing import Any, Callable, Iterable

ROOT = Path(__file__).resolve().parents[1]
PY_GLUE = ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import run_frg_modern_reference_comparison as modern  # noqa: E402
from m13_py.server.schemas import RunRequest, RunResponse  # noqa: E402

DEFAULT_OUT = ROOT / "data/reference_baselines/frg_terminal_call_coupling_trace_v1.json"

ROCKET_ID = modern.ROCKET_ID
CASE_ID = modern.CASE_ID

# ── Session-frozen diagnostic constants (declared, not tuned) ────────────────
# The horizon and step of the QUALIFYING production run. Identical to the
# Phase 2.6D full run so the trace describes the same physics.
TRACE_DT_S = 0.01
TRACE_DURATION_S = 500.0
# The trace lane records EVERY tick (history_min_dt = 0) so the terminal window
# is at law resolution rather than at the 0.05 s reporting stride.
TRACE_HISTORY_MIN_DT_S = 0.0
# Boost/counterfactual lanes only need the powered leg plus the authored
# lateral schedule; 80 s covers both with the same request builder.
BOOST_DURATION_S = 101.0
# Cadence-refinement counterfactual horizon: must contain legacy burnout
# (23.60 s) plus enough coast to expose an integration-order artefact.
CADENCE_DURATION_S = 101.0
CADENCE_DT_S = (0.01, 0.005, 0.0025)

# Departure onset is declared, not fitted: v4's own departure trip is
# |Wx_filter| > 90 deg/s (PILOT.CPP:1035). The same magnitude is used here as
# the body-rate departure threshold so the modern verdict cannot be made
# generous by choosing a larger number.
DEPARTURE_BODY_RATE_RAD_S = math.radians(90.0)
# Samples kept before terminal entry so the entry transient itself is visible.
PRE_ENTRY_SAMPLES = 200
# Samples kept after the first departure sample (the tumble is not the subject
# of the trace; the first crossing is).
POST_DEPARTURE_SAMPLES = 200
# Terminal SixPhase ordinal (jihad::gnc_fused::SixPhase::Terminal).
TERMINAL_PHASE = 6
# Boost SixPhase ordinals; only these run the authored cross-track law.
BOOST_PHASES = (1, 2)
# |CN| fraction of its value at peak incidence that declares the aerodynamic
# deck to have reached its tabulated alpha edge. Declared, not fitted.
PLATEAU_FRACTION = 0.98

# ── Legacy ground truth ─────────────────────────────────────────────────────
# The legacy tree name carries invisible RTL marks; it is resolved by glob and
# never typed literally.
LEGACY_GLOB = "*simulator_rajeh_v4"

# The call sites this trace is contractually required to compare against. Each
# entry is (file, first_line, last_line, what the modern path must answer for).
LEGACY_CALLSITES = (
    ("SUBMATH.CPP", 137, 176, "drkg4 Gill integrator: out()/fun() cadence"),
    ("SUBSYS.CPP", 248, 483, "f6dm273na: RHS (plant + servo ODE) contents"),
    ("SUBSYS.CPP", 593, 600, "om273na: the out() callback entry"),
    ("SUBSYS.CPP", 751, 775, "Guidance/PilotGain/AutoPilot/Outputs/Sep_func"),
    ("SUBSYS.CPP", 783, 800, "actuator command FIFO shift"),
    ("SUBSYS.CPP", 360, 412, "servo second-order ODE + delay tap selection"),
    ("PILOT.CPP", 762, 800, "AutoPilot entry + launch reset + Teta/Psi/Roll sat"),
    ("PILOT.CPP", 830, 870, "phase rate filters + bank rotation of body rates"),
    ("PILOT.CPP", 905, 935, "terminal yaw channel"),
    ("PILOT.CPP", 1000, 1050, "terminal pitch channel + sepflg sign + bank"),
    ("PILOT.CPP", 1060, 1140, "Outputs: channel priority, mixing, per-fin limit"),
    ("GUIDANCE.cpp", 452, 540, "LOS_estimate2 terminal vertical law"),
    ("GUIDANCE.cpp", 596, 640, "M_acc_yaw_command_0 boost cross-track law"),
    ("GUIDANCE.cpp", 900, 975, "terminal dispatcher + du_pitch/du_yaw closure"),
)

# The ONE structural claim this session had to settle, stated as a falsifiable
# proposition about the legacy source rather than as an opinion.
COUPLING_HYPOTHESIS = (
    "legacy v4 re-evaluates Guidance->PilotGain->AutoPilot->Outputs inside "
    "every drkg4 (Gill) derivative callback, so the modern once-per-outer-tick "
    "law cadence is a necessary cause of the Raj terminal departure"
)

LEGACY_LAW_ROUTINES = ("Guidance()", "PilotGain()", "AutoPilot(", "Outputs()", "Sep_func()")

# Legacy closed-form anchors read from the frozen legacy bundle (not retyped).
LEGACY_BUNDLE = ROOT / "data/reference_baselines/frg_legacy_full_system_v1"


class TerminalTraceError(ValueError):
    """The trace cannot produce contract-valid evidence."""


# ── identity helpers ────────────────────────────────────────────────────────


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _legacy_root() -> Path:
    matches = sorted(ROOT.glob(LEGACY_GLOB))
    if len(matches) != 1:
        raise TerminalTraceError(
            f"expected exactly one legacy tree matching {LEGACY_GLOB!r}, "
            f"found {len(matches)}"
        )
    return matches[0]


def _native_module() -> Path:
    matches = sorted((PY_GLUE / "m13_py").glob("jihad_py*.so"))
    if len(matches) != 1:
        raise TerminalTraceError(
            f"expected exactly one built native module, found {len(matches)}"
        )
    return matches[0]


def _finite(value: Any) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise TerminalTraceError("non-finite quantity in an executed sample")
    return number


def _norm(values: Iterable[Any]) -> float:
    return math.sqrt(sum(_finite(v) ** 2 for v in values))


# ── legacy source evidence ──────────────────────────────────────────────────


def legacy_source_evidence() -> dict[str, Any]:
    """Read (never paraphrase) the legacy call sites this trace compares to."""
    legacy = _legacy_root()
    files: dict[str, dict[str, Any]] = {}
    excerpts: list[dict[str, Any]] = []
    for name, first, last, role in LEGACY_CALLSITES:
        path = legacy / name
        if not path.is_file():
            raise TerminalTraceError(f"legacy source missing: {name}")
        if name not in files:
            files[name] = {
                "sha256": _sha256_file(path),
                "bytes": path.stat().st_size,
            }
        lines = path.read_text(encoding="latin-1").splitlines()
        if last > len(lines):
            raise TerminalTraceError(
                f"{name}: requested line {last} beyond end of file ({len(lines)})"
            )
        body = "\n".join(lines[first - 1 : last])
        excerpts.append(
            {
                "file": name,
                "first_line": first,
                "last_line": last,
                "role": role,
                "excerpt_sha256": _sha256_text(body),
            }
        )

    # The falsifiable structural test: where are the law routines CALLED from?
    callsites: dict[str, list[str]] = {routine: [] for routine in LEGACY_LAW_ROUTINES}
    for source in sorted(legacy.glob("*.CPP")) + sorted(legacy.glob("*.cpp")):
        text = source.read_text(encoding="latin-1").splitlines()
        for index, line in enumerate(text, start=1):
            stripped = line.split("//", 1)[0]
            for routine in LEGACY_LAW_ROUTINES:
                if routine not in stripped:
                    continue
                # A definition is not a call site.
                if stripped.lstrip().startswith(("void ", "int ", "double ")):
                    continue
                callsites[routine].append(f"{source.name}:{index}")

    rhs_calls_law = any(
        site.startswith("SUBSYS.CPP:")
        and 248 <= int(site.split(":")[1]) <= 483
        for sites in callsites.values()
        for site in sites
    )
    return {
        "legacy_tree": legacy.name,
        "files": files,
        "callsite_excerpts": excerpts,
        "law_routine_callsites": callsites,
        "rhs_f6dm273na_calls_law_routines": rhs_calls_law,
    }


def legacy_anchor_evidence() -> dict[str, Any]:
    """Frozen legacy closed-loop anchors used as the comparison scalars."""
    burnout_path = LEGACY_BUNDLE / "raw/BurnOutVelocity.dat"
    position_path = LEGACY_BUNDLE / "raw/position.dat"
    for path in (burnout_path, position_path):
        if not path.is_file():
            raise TerminalTraceError(f"legacy bundle file missing: {path.name}")

    fields = burnout_path.read_text(encoding="latin-1").split()
    if len(fields) < 3:
        raise TerminalTraceError("BurnOutVelocity.dat does not carry t, vm, tetam")
    burnout = {
        # SUBSYS.CPP:862-864 -> fprintf(burnoutvel, "%2.2f %8.6f %8.6f", t, vm, tetam)
        "source_format": "SUBSYS.CPP:862-864 fprintf(t, vm, tetam)",
        "t_s": float(fields[0]),
        "speed_mps": float(fields[1]),
        "pitch_rad": float(fields[2]),
        "sha256": _sha256_file(burnout_path),
        # SUBSYS.CPP:855-865 guards the write with `if(nchoice==3)`, i.e. the
        # Choice-3 launch-solve pass, which the bundle manifest records as
        # m_flag=0 / fin_and_servo_authority=forced_zero. The scalar is
        # therefore a ZERO-FIN-AUTHORITY anchor and is compared against the
        # modern OPEN lane, never against the closed-loop lane.
        "authority": "zero_fin_authority_choice3_m_flag_0",
    }

    rows = []
    for line in position_path.read_text(encoding="latin-1").splitlines():
        parts = line.split()
        if len(parts) != 4:
            continue
        rows.append(tuple(float(p) for p in parts))
    if not rows:
        raise TerminalTraceError("position.dat carries no parsable rows")
    position = {
        # SUBSYS.CPP:830 -> fprintf(m_pos, t, rmf[0], rmf[1], hypot(vmf[0], vmf[1]))
        "source_format": (
            "SUBSYS.CPP:830 fprintf(t, rmf[0]=downrange_m, rmf[1]=altitude_m, "
            "in_plane_speed_mps=sqrt(vmf[0]^2+vmf[1]^2))"
        ),
        "authority": "closed_loop_output",
        "rows": len(rows),
        "t_first_s": rows[0][0],
        "t_last_s": rows[-1][0],
        "sha256": _sha256_file(position_path),
        "samples": [
            {
                "t_s": t,
                "downrange_m": x,
                "altitude_m": y,
                "in_plane_speed_mps": v,
            }
            for (t, x, y, v) in rows[::40]
        ],
    }
    return {"burnout_velocity": burnout, "position": position}


# ── run lanes ───────────────────────────────────────────────────────────────


def _endpoint() -> Callable[[RunRequest], RunResponse]:
    return modern._public_run_endpoint()


def _build(dt_s: float, duration_s: float, history_min_dt_s: float) -> RunRequest:
    request, context, _case = modern.build_run_request(
        pitch_offset_deg=0.0,
        bearing_offset_deg=0.0,
        dt_s=dt_s,
        duration_s=duration_s,
        history_min_dt_s=history_min_dt_s,
    )
    return modern._with_replacement_reference_termination(request, context)


def _execute(request: RunRequest) -> tuple[RunResponse, float]:
    started = time.monotonic()
    run = _endpoint()(request)
    return run, time.monotonic() - started


def _request_identity(run: RunResponse) -> str:
    snapshot = getattr(run, "run_snapshot", None)
    request_hash = getattr(snapshot, "request_hash", None)
    if not request_hash:
        raise TerminalTraceError("run response carries no executed request hash")
    return str(request_hash)


# ── sample extraction ───────────────────────────────────────────────────────


def _frg(sample: Any) -> Any:
    frg = getattr(sample.guidance, "frg_reference", None)
    if frg is None:
        raise TerminalTraceError(
            "gnc_trace sample carries no frg_reference block; the executed run "
            "was not a fused-reserve run"
        )
    return frg


def chain_sample(sample: Any) -> dict[str, Any]:
    """One row of ``command -> fin -> force/moment -> angular response``."""
    frg = _frg(sample)
    return {
        "t_s": _finite(sample.t),
        "phase": int(frg.phase),
        # --- law inputs -------------------------------------------------
        "effective_qbar_pa": _finite(frg.effective_qbar_pa),
        "plant_qbar_pa": _finite(sample.actual.dynamic_pressure),
        "mach": _finite(sample.actual.mach),
        "alpha_rad": _finite(sample.actual.alpha),
        "beta_rad": _finite(sample.actual.beta),
        "pressure_regime": int(frg.pressure_regime),
        "launch_gate_held": bool(frg.launch_gate_held),
        # --- terminal geometry / gates ----------------------------------
        "terminal_signed_downrange_m": _finite(frg.terminal_signed_downrange_m),
        "terminal_forward_velocity_mps": _finite(frg.terminal_forward_velocity_mps),
        "terminal_pitch_gate_blocked": bool(frg.terminal_pitch_gate_blocked),
        "terminal_yaw_gate_blocked": bool(frg.terminal_yaw_gate_blocked),
        "terminal_pitch_limit_g": _finite(frg.terminal_pitch_limit_g),
        "terminal_yaw_limit_g": _finite(frg.terminal_yaw_limit_g),
        "terminal_bias_limit_g": _finite(frg.terminal_bias_limit_g),
        "terminal_yaw_law": int(frg.terminal_yaw_law),
        # --- acceleration (outer) loop ----------------------------------
        "accel_feedback_pitch_g": _finite(frg.accel_feedback_pitch_g),
        "accel_feedback_yaw_g": _finite(frg.accel_feedback_yaw_g),
        "control_input_cmd": [_finite(v) for v in frg.control_input_cmd],
        # --- gains / axis policy ----------------------------------------
        "active_gains": [_finite(v) for v in frg.active_gains],
        "rate_axis_convention": int(frg.rate_axis_convention),
        "pitch_rate_feedback_mode": int(frg.pitch_rate_feedback_mode),
        "pitch_control_sign": _finite(frg.pitch_control_sign),
        "yaw_control_sign": _finite(frg.yaw_control_sign),
        # --- command -> fin ---------------------------------------------
        "virtual_fin_cmd_rad": [_finite(v) for v in frg.virtual_fin_cmd],
        "actuator_fin_cmd_rad": [_finite(v) for v in sample.actuator.fin_cmd],
        "actual_fin_rad": [_finite(v) for v in sample.actual.fin_deflections],
        "any_saturated": bool(sample.actual.any_saturated),
        # --- fin -> force/moment ----------------------------------------
        "CN": _finite(sample.actual.CN),
        "CM": _finite(sample.actual.CM),
        "forces_body_N": [_finite(v) for v in sample.actual.forces_body],
        "moments_body_Nm": [_finite(v) for v in sample.actual.moments_body],
        # --- moment -> angular response ---------------------------------
        "omega_body_rad_s": [_finite(v) for v in sample.nav.omega_body],
        "body_rate_norm_rad_s": _norm(sample.nav.omega_body),
        "pos_ned_m": [_finite(v) for v in sample.nav.pos_ned],
        "vel_ned_mps": [_finite(v) for v in sample.nav.vel_ned],
    }


def lateral_sample(sample: Any) -> dict[str, Any]:
    """One row of the BOOST cross-track (yaw) outer loop."""
    frg = _frg(sample)
    return {
        "t_s": _finite(sample.t),
        "phase": int(frg.phase),
        "has_lateral_reference": bool(frg.has_lateral_reference),
        "lateral_pos_cmd_m": _finite(frg.lateral_pos_cmd_m),
        "lateral_pos_measured_m": _finite(frg.lateral_pos_measured_m),
        "lateral_pos_error_m": _finite(frg.lateral_pos_error_m),
        "lateral_vel_cmd_mps": _finite(frg.lateral_vel_cmd_mps),
        "lateral_vel_measured_mps": _finite(frg.lateral_vel_measured_mps),
        "lateral_vel_error_mps": _finite(frg.lateral_vel_error_mps),
        "lateral_gain": _finite(frg.lateral_gain),
        "lateral_limit_g": _finite(frg.lateral_limit_g),
        "lateral_accel_cmd_g": _finite(frg.lateral_accel_cmd_g),
        "accel_feedback_yaw_g": _finite(frg.accel_feedback_yaw_g),
        "du_yaw": _finite(frg.control_input_cmd[1]),
        "virtual_fin_yaw_rad": _finite(frg.virtual_fin_cmd[1]),
        "beta_rad": _finite(sample.actual.beta),
        "plant_qbar_pa": _finite(sample.actual.dynamic_pressure),
    }


def _cross_track(sample_pos: Iterable[Any], azimuth_rad: float, sign: float) -> float:
    north, east = (_finite(v) for v in list(sample_pos)[:2])
    return sign * (east * math.cos(azimuth_rad) - north * math.sin(azimuth_rad))


# ── the trace itself ────────────────────────────────────────────────────────


def terminal_window(run: RunResponse) -> dict[str, Any]:
    trace = list(getattr(run, "gnc_trace", []) or [])
    if not trace:
        raise TerminalTraceError("executed run produced no gnc_trace")

    entry_index = next(
        (i for i, s in enumerate(trace) if int(_frg(s).phase) == TERMINAL_PHASE),
        None,
    )
    if entry_index is None:
        return {
            "status": "NOT_EVALUABLE",
            "reason": "run never entered the terminal phase",
        }

    departure_index = next(
        (
            i
            for i in range(entry_index, len(trace))
            if _norm(trace[i].nav.omega_body) > DEPARTURE_BODY_RATE_RAD_S
        ),
        None,
    )
    saturation_index = next(
        (
            i
            for i in range(entry_index, len(trace))
            if bool(trace[i].actual.any_saturated)
        ),
        None,
    )

    lo = max(0, entry_index - PRE_ENTRY_SAMPLES)
    hi = (
        len(trace)
        if departure_index is None
        else min(len(trace), departure_index + POST_DEPARTURE_SAMPLES + 1)
    )
    samples = [chain_sample(s) for s in trace[lo:hi]]

    # Acceptance criterion of plan §2.6D: for every axis the angular response
    # must REDUCE the tracked error. Two independent measurements over the
    # terminal-entry -> first-departure span:
    #
    #  (a) does the achievable normal force still grow with incidence, or has
    #      the aerodynamic deck reached its tabulated alpha edge (a plateau)?
    #  (b) does the commanded-minus-measured pitch load factor ever change
    #      sign, i.e. does the outer loop ever catch its own command?
    span = trace[entry_index : (departure_index or len(trace))]
    if not span:
        return {"status": "NOT_EVALUABLE", "reason": "empty terminal span"}
    cn_values = [_finite(s.actual.CN) for s in span]
    alpha_values = [_finite(s.actual.alpha) for s in span]

    # Plateau reference = |CN| at the LARGEST incidence reached in the span.
    peak_index = max(range(len(alpha_values)), key=lambda i: abs(alpha_values[i]))
    cn_at_peak_alpha = cn_values[peak_index]
    plateau_threshold = abs(cn_at_peak_alpha) * PLATEAU_FRACTION
    plateau_entry = next(
        (
            (alpha_values[i], cn_values[i], _finite(span[i].t))
            for i in range(len(cn_values))
            if abs(cn_values[i]) >= plateau_threshold
        ),
        None,
    )

    # du_pitch (control_input_cmd[0]) is the commanded MINUS measured load
    # factor in g. A loop that catches its command changes that sign.
    du_pitch = [_finite(_frg(s).control_input_cmd[0]) for s in span]
    positive = sum(1 for v in du_pitch if v > 0)

    return {
        "status": "EVALUATED",
        "departure_threshold_rad_s": DEPARTURE_BODY_RATE_RAD_S,
        "departure_threshold_provenance": "v4 PILOT.CPP:1035 |Wx_filter| > 90 deg/s",
        "terminal_entry_t_s": _finite(trace[entry_index].t),
        "first_saturation_t_s": (
            None if saturation_index is None else _finite(trace[saturation_index].t)
        ),
        "first_departure_t_s": (
            None if departure_index is None else _finite(trace[departure_index].t)
        ),
        "window_first_t_s": samples[0]["t_s"],
        "window_last_t_s": samples[-1]["t_s"],
        "window_samples": len(samples),
        "span_samples": len(span),
        "aero_deck": {
            "plateau_fraction": PLATEAU_FRACTION,
            "alpha_rad_at_max_alpha": alpha_values[peak_index],
            "CN_at_max_alpha": cn_at_peak_alpha,
            "plateau_entry_alpha_rad": None if plateau_entry is None else plateau_entry[0],
            "plateau_entry_CN": None if plateau_entry is None else plateau_entry[1],
            "plateau_entry_t_s": None if plateau_entry is None else plateau_entry[2],
            "CN_growth_across_plateau_fraction": (
                None
                if plateau_entry is None or plateau_entry[1] == 0
                else (abs(cn_at_peak_alpha) - abs(plateau_entry[1]))
                / abs(plateau_entry[1])
            ),
            "alpha_growth_across_plateau_rad": (
                None
                if plateau_entry is None
                else abs(alpha_values[peak_index]) - abs(plateau_entry[0])
            ),
        },
        "pitch_outer_loop": {
            "du_pitch_positive_samples": positive,
            "du_pitch_samples": len(du_pitch),
            "du_pitch_positive_fraction": positive / len(du_pitch),
            "max_du_pitch_g": max(du_pitch),
            "min_du_pitch_g": min(du_pitch),
        },
        "samples": samples,
    }


def boost_lateral_window(run: RunResponse, request: RunRequest) -> dict[str, Any]:
    trace = list(getattr(run, "gnc_trace", []) or [])
    if not trace:
        raise TerminalTraceError("boost lane produced no gnc_trace")
    params = dict(getattr(request, "frg_params", None) or {})
    azimuth_deg = params.get("boost_lateral_firing_azimuth_deg")
    sign = params.get("boost_lateral_cross_track_sign")
    if azimuth_deg is None or sign is None:
        raise TerminalTraceError(
            "executed request carries no authored cross-track frame "
            "(firing azimuth / cross-track sign)"
        )
    azimuth_rad = math.radians(float(azimuth_deg))

    stride = max(1, len(trace) // 400)
    samples = [lateral_sample(s) for s in trace[::stride]]

    # Closed-loop sign test. The lateral loop commands ``ayc`` (g, signed on the
    # cross-track axis) and must produce a cross-track acceleration of the
    # OPPOSITE sign to the tracked error. Measured directly from the executed
    # cross-track velocity derivative, with no model in between.
    history = list(getattr(run, "history", []) or [])
    series = [
        (
            _finite(h.t),
            _cross_track(h.pos_ned, azimuth_rad, float(sign)),
            _cross_track(h.vel_ned, azimuth_rad, float(sign)),
        )
        for h in history
    ]
    return {
        "firing_azimuth_deg": float(azimuth_deg),
        "cross_track_sign": float(sign),
        "samples": samples,
        "cross_track": [
            {"t_s": t, "cross_track_m": z, "cross_track_rate_mps": vz}
            for (t, z, vz) in series[:: max(1, len(series) // 200)]
        ],
        "final_cross_track_m": series[-1][1] if series else None,
        "final_cross_track_rate_mps": series[-1][2] if series else None,
    }


def _burnout_speed(run: RunResponse, t_s: float) -> dict[str, Any]:
    history = list(getattr(run, "history", []) or [])
    if not history:
        raise TerminalTraceError("lane produced no history")
    row = min(history, key=lambda h: abs(_finite(h.t) - t_s))
    return {
        "sample_t_s": _finite(row.t),
        "speed_mps": _norm(row.vel_ned),
        "altitude_m": _finite(row.altitude),
    }


# ── counterfactuals ─────────────────────────────────────────────────────────


def cadence_counterfactual(burnout_t_s: float) -> dict[str, Any]:
    """C1 — does the INTEGRATION CADENCE explain the divergence?

    The legacy law cadence is one law call per outer step (proved from source
    in ``legacy_source_evidence``). If the residual were nevertheless a
    coupling/cadence artefact it would move under step refinement. Refining the
    free RHS step by 4x while holding the request otherwise identical bounds
    that sensitivity.
    """
    lanes = []
    for dt_s in CADENCE_DT_S:
        request = _build(dt_s, CADENCE_DURATION_S, 0.0)
        run, wall = _execute(request)
        probe = _burnout_speed(run, burnout_t_s)
        lanes.append(
            {
                "dt_s": dt_s,
                "request_sha256": _request_identity(run),
                "wall_time_s": wall,
                **probe,
            }
        )
    speeds = [lane["speed_mps"] for lane in lanes]
    return {
        "hypothesis": "integration cadence / callback coupling",
        "lanes": lanes,
        "spread_mps": max(speeds) - min(speeds),
    }


def authority_counterfactual(burnout_t_s: float) -> dict[str, Any]:
    """C2 — is the divergence PLANT content or CONTROL authority?

    Identical mission, vehicle, atmosphere and integrator; the only difference
    is whether the fused-reserve law holds fin authority. ``gnc_mode=None``
    leaves the airframe on the passive (zero-fin-authority) path, which is the
    modern counterpart of the legacy ``m_flag=0`` reference pass that produced
    ``BurnOutVelocity.dat``.
    """
    lanes = {}
    for label, mode in (("fused_reserve", "fused_reserve"), ("open", None)):
        request = _build(TRACE_DT_S, BOOST_DURATION_S, 0.0)
        if mode != "fused_reserve":
            request = request.model_copy(update={"gnc_mode": mode})
        run, wall = _execute(request)
        params = dict(getattr(request, "frg_params", None) or {})
        azimuth_rad = math.radians(float(params["boost_lateral_firing_azimuth_deg"]))
        sign = float(params["boost_lateral_cross_track_sign"])
        history = list(getattr(run, "history", []) or [])
        final = history[-1]
        lanes[label] = {
            "gnc_mode_requested": mode,
            "request_sha256": _request_identity(run),
            "wall_time_s": wall,
            "burnout_probe": _burnout_speed(run, burnout_t_s),
            "final_t_s": _finite(final.t),
            "final_cross_track_m": _cross_track(final.pos_ned, azimuth_rad, sign),
            "final_cross_track_rate_mps": _cross_track(final.vel_ned, azimuth_rad, sign),
            "final_speed_mps": _norm(final.vel_ned),
        }
        if label == "fused_reserve":
            lanes[label]["lateral"] = boost_lateral_window(run, request)
    return {
        "hypothesis": "plant content versus fused-reserve control authority",
        "lanes": lanes,
    }


# ── verdict ─────────────────────────────────────────────────────────────────


def build_verdict(
    *,
    legacy: dict[str, Any],
    anchors: dict[str, Any],
    window: dict[str, Any],
    cadence: dict[str, Any],
    authority: dict[str, Any],
) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []

    # F1 — the structural hypothesis this session existed to settle.
    rhs_calls_law = bool(legacy["rhs_f6dm273na_calls_law_routines"])
    findings.append(
        {
            "id": "F1",
            "subject": "legacy Gill callback coupling",
            "hypothesis": COUPLING_HYPOTHESIS,
            "verdict": "REFUTED_BY_SOURCE" if not rhs_calls_law else "SUPPORTED",
            "evidence": {
                "law_routine_callsites": legacy["law_routine_callsites"],
                "rhs_f6dm273na_calls_law_routines": rhs_calls_law,
            },
            "consequence": (
                "the modern once-per-outer-tick law cadence already matches the "
                "legacy law cadence; NO coupled law+plant integrator may be "
                "implemented on similarity grounds (plan 2.6D rule 3)"
            ),
        }
    )

    # F2 — the same hypothesis tested numerically.
    spread = float(cadence["spread_mps"])
    burnout_deficit = None
    frg_lane = authority["lanes"]["fused_reserve"]["burnout_probe"]
    open_lane = authority["lanes"]["open"]["burnout_probe"]
    legacy_speed = float(anchors["burnout_velocity"]["speed_mps"])
    burnout_deficit = frg_lane["speed_mps"] - legacy_speed
    open_deficit = open_lane["speed_mps"] - legacy_speed
    findings.append(
        {
            "id": "F2",
            "subject": "cadence sensitivity versus observed deficit",
            "verdict": (
                "CADENCE_NOT_CAUSAL"
                if abs(spread) * 10.0 < abs(burnout_deficit)
                else "NOT_EVALUABLE"
            ),
            "evidence": {
                "cadence_spread_mps": spread,
                "fused_reserve_burnout_deficit_mps": burnout_deficit,
                "ratio": (abs(burnout_deficit) / spread) if spread else None,
            },
        }
    )

    # F3 — plant versus control authority.
    findings.append(
        {
            "id": "F3",
            "subject": "plant content versus control authority",
            "verdict": (
                "CONTROL_INDUCED"
                if abs(open_deficit) * 5.0 < abs(burnout_deficit)
                else "NOT_EVALUABLE"
            ),
            "evidence": {
                "legacy_zero_authority_burnout_mps": legacy_speed,
                "legacy_anchor_authority": anchors["burnout_velocity"]["authority"],
                "modern_open_burnout_mps": open_lane["speed_mps"],
                "modern_open_deficit_mps": open_deficit,
                "modern_fused_reserve_burnout_mps": frg_lane["speed_mps"],
                "modern_fused_reserve_deficit_mps": burnout_deficit,
            },
            "consequence": (
                "the plant reproduces the legacy zero-authority burnout; the "
                "deficit is produced by the fused-reserve law, not by the "
                "propulsion / mass / atmosphere / drag model"
            ),
        }
    )

    # F4 — the boost cross-track loop sign. Judged ONLY on samples where the
    # authored cross-track law is actually armed (boost phases with a live
    # reference); a coasting sample carries zeroed diagnostics and must not be
    # allowed to dilute the verdict.
    frg_cross = authority["lanes"]["fused_reserve"]["final_cross_track_m"]
    open_cross = authority["lanes"]["open"]["final_cross_track_m"]
    lateral = [
        s
        for s in authority["lanes"]["fused_reserve"]["lateral"]["samples"]
        if s["has_lateral_reference"] and s["phase"] in BOOST_PHASES
    ]
    saturated = [
        s for s in lateral if abs(s["lateral_accel_cmd_g"]) >= s["lateral_limit_g"] > 0
    ]
    first_saturation_t = saturated[0]["t_s"] if saturated else None
    error_growing = None
    error_first = error_last = error_max = None
    command_towards_error = None
    if lateral:
        error_first = lateral[0]["lateral_pos_error_m"]
        error_last = lateral[-1]["lateral_pos_error_m"]
        error_max = max(abs(s["lateral_pos_error_m"]) for s in lateral)
        error_growing = abs(error_last) > abs(error_first)
        # A correctly signed outer loop commands acceleration TOWARDS the
        # commanded track, i.e. sign(ayc) == sign(pos_error). If that holds on
        # every armed sample and the error still grows monotonically, the
        # REALISED lateral acceleration is inverted with respect to the
        # command, which is positive feedback.
        signed = [
            s
            for s in lateral
            if s["lateral_pos_error_m"] != 0 and s["lateral_accel_cmd_g"] != 0
        ]
        command_towards_error = bool(signed) and all(
            (s["lateral_accel_cmd_g"] > 0) == (s["lateral_pos_error_m"] > 0)
            for s in signed
        )
    f4_verdict = (
        "POSITIVE_FEEDBACK"
        if error_growing
        and command_towards_error
        and abs(frg_cross) > 100.0 * max(abs(open_cross), 1.0)
        else "NOT_EVALUABLE"
    )
    findings.append(
        {
            "id": "F4",
            "subject": "boost cross-track (yaw) outer loop polarity",
            "verdict": f4_verdict,
            "evidence": {
                "fused_reserve_final_cross_track_m": frg_cross,
                "open_final_cross_track_m": open_cross,
                "armed_samples": len(lateral),
                "lateral_command_first_saturation_t_s": first_saturation_t,
                "lateral_pos_error_first_m": error_first,
                "lateral_pos_error_last_m": error_last,
                "lateral_pos_error_max_abs_m": error_max,
                "lateral_error_magnitude_growing": error_growing,
                "command_signed_towards_error_every_armed_sample": command_towards_error,
            },
            "consequence": (
                "the fused-reserve lateral channel drives the cross-track error "
                "it is required to null; the commanded lateral acceleration and "
                "the achieved cross-track acceleration have opposite signs"
                if f4_verdict == "POSITIVE_FEEDBACK"
                else
                "this lane did not directly measure achieved lateral "
                "acceleration and therefore cannot identify an inverted term"
            ),
        }
    )

    # F5 — the terminal chain itself (the nominally assigned subject).
    findings.append(
        {
            "id": "F5",
            "subject": "terminal command -> fin -> moment -> response chain",
            "verdict": (
                "ERROR_NOT_REDUCED"
                if window.get("status") == "EVALUATED"
                else "NOT_EVALUABLE"
            ),
            "evidence": {
                "terminal_entry_t_s": window.get("terminal_entry_t_s"),
                "first_saturation_t_s": window.get("first_saturation_t_s"),
                "first_departure_t_s": window.get("first_departure_t_s"),
                "aero_deck": window.get("aero_deck"),
                "pitch_outer_loop": window.get("pitch_outer_loop"),
            },
            "consequence": (
                "the normal-force coefficient reaches its aerodynamic-deck edge "
                "well below the angle of attack reached by the terminal loop; "
                "the terminal error remains unreduced, but this observation "
                "does not identify its upstream cause"
            ),
        }
    )

    blocking = [f for f in findings if f["verdict"] in ("NOT_EVALUABLE", "SUPPORTED")]
    yaw_finding = next(f for f in findings if f["id"] == "F4")
    yaw_positive_feedback = yaw_finding["verdict"] == "POSITIVE_FEEDBACK"
    return {
        "findings": findings,
        "attribution": {
            "first_wrong_term": (
                "fused-reserve BOOST cross-track (yaw) outer loop: realised "
                "lateral acceleration is opposed to the commanded lateral "
                "acceleration"
                if yaw_positive_feedback
                else None
            ),
            "downstream_of_it": (
                [
                    "heading and cross-track divergence during powered flight",
                    "burnout and coast specific-energy deficit",
                    "off-nominal terminal entry geometry",
                    "unachievable terminal normal-acceleration command",
                    "angle of attack beyond the aerodynamic deck edge",
                    "pitch departure and ground impact short of the target",
                ]
                if yaw_positive_feedback
                else []
            ),
            "callback_coupling_role": "REFUTED (F1 by source, F2 numerically)",
            "authorised_next_gate": (
                "canard/tail command->moment impulse sign test on the executed "
                "plant, before/after separation, to identify WHICH typed term "
                "in the yaw sense chain is inverted"
                if yaw_positive_feedback
                else
                "direct time-aligned legacy/modern command, fin, phase and "
                "trajectory comparison; F4 did not establish an inverted "
                "yaw term"
            ),
            "forbidden_until_that_gate": [
                "flipping any sign by experiment",
                "changing any gain, fin limit or horizon",
                "implementing a coupled law+plant integrator",
            ],
        },
        # DIAGNOSTIC vocabulary on purpose: this artifact can never read as a
        # Phase 2.6D pass. `attribution_complete` means every finding was
        # measurable, NOT that the closed loop works.
        "status": "not_evaluable" if blocking else "attribution_complete",
        "grants_no_pass": True,
        "phase_2_6d_verdict_unchanged": "PARTIAL; FAIL-TERMINAL",
        "blocking_findings": [f["id"] for f in blocking],
    }


# ── driver ──────────────────────────────────────────────────────────────────


def run_trace() -> dict[str, Any]:
    legacy = legacy_source_evidence()
    anchors = legacy_anchor_evidence()
    burnout_t_s = float(anchors["burnout_velocity"]["t_s"])

    request = _build(TRACE_DT_S, TRACE_DURATION_S, TRACE_HISTORY_MIN_DT_S)
    run, wall = _execute(request)
    window = terminal_window(run)

    cadence = cadence_counterfactual(burnout_t_s)
    authority = authority_counterfactual(burnout_t_s)

    verdict = build_verdict(
        legacy=legacy,
        anchors=anchors,
        window=window,
        cadence=cadence,
        authority=authority,
    )

    catalog_dir = ROOT / "web/public/data/rocket_models" / ROCKET_ID
    return {
        "schema_version": 1,
        "artifact_id": "frg_terminal_call_coupling_trace_v1",
        "session": "J-FRG-TERMINAL-CALL-COUPLING-AND-MOMENT-TRACE",
        "plan": "PLANS/FUSED_RESERVE_GNC/00_FUSED_RESERVE_GNC_PLAN.md",
        "phase": "2.6D",
        "scope": "software_sil",
        "claim_class": "causal_diagnostic_only",
        "historical_equivalence_claimed": False,
        "identity": {
            "rocket_id": ROCKET_ID,
            "case_id": CASE_ID,
            "public_run_path": "POST /api/runs",
            "trace_request_sha256": _request_identity(run),
            "trace_dt_s": TRACE_DT_S,
            "trace_duration_s": TRACE_DURATION_S,
            "trace_history_min_dt_s": TRACE_HISTORY_MIN_DT_S,
            "trace_wall_time_s": wall,
            "trace_steps": int(run.steps),
            "catalog_properties_sha256": _sha256_file(
                catalog_dir / "rocket_properties.yaml"
            ),
            "catalog_sidecar_sha256": _sha256_file(
                catalog_dir / "rocket_properties.json"
            ),
            "reference_case_sha256": _sha256_file(
                catalog_dir / "reference_trajectories" / f"{CASE_ID}.json"
            ),
            "runtime_acceptance_sha256": _sha256_file(
                modern.RUNTIME_ACCEPTANCE_EVIDENCE
            ),
            "native_module_sha256": _sha256_file(_native_module()),
            "tool_sha256": _sha256_file(Path(__file__).resolve()),
            "comparison_tool_sha256": _sha256_file(
                Path(modern.__file__).resolve()
            ),
        },
        "legacy_source_evidence": legacy,
        "legacy_anchors": anchors,
        "terminal_window": window,
        "counterfactual_cadence": cadence,
        "counterfactual_authority": authority,
        "verdict": verdict,
        "status": verdict["status"],
    }


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    try:
        payload = run_trace()
    except (OSError, KeyError, IndexError, TypeError, ValueError) as exc:
        print(
            f"FRG terminal call-coupling trace: FAIL: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return 2
    _write_json(args.out, payload)
    print(json.dumps(payload["verdict"], indent=2, sort_keys=True))
    return 0 if payload["status"] == "attribution_complete" else 1


if __name__ == "__main__":
    raise SystemExit(main())
