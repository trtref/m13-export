#!/usr/bin/env python3
"""gnc_design_campaign.py — GNC design+verify campaign harness (J-GNC.1.2).

Generalises the proven Qabthah1 mission-journey (py_glue/tests/
test_qabthah1_mission_journey.py) to EVERY rocket in the fleet. For each rocket
it reads the recommended GNC stack + engagement scenario from
docs/system/GNC_ARCHETYPES.yaml, builds a real RunRequest, fires it through the
live FastAPI app (in-process TestClient — NO mock, Rule #5), and grades the
acceptance criteria C1-C7 (defined in `grade_run()` below; historical context
in `PENDING_PLAN.md::J-GNC` umbrella row) from the honest backend KPIs
(Rule #36):

  C1 intercept     miss.hit / miss.min_range_m  (homing/cep) | ascent + apogee
  C3 acceptance    AcceptanceReport 8 metrics + Jackson §VII gates (Rule #17)
  C4 physics-compat absence of rule-18 warnings (Rule #18)
  C5 determinism   identical KPIs across two runs (Rule #20)  [--determinism]

C2 (full-flight control) is graded structurally from flight-phase coverage +
no premature ground impact. C6 (industry baseline) is satisfied repo-wide by
BASELINE_REGISTRY.yaml. C7 (adversarial) is the existing per-algorithm fixtures.

Outputs (with --write):
  docs/system/GNC_STATUS_MAP.json   machine-readable per-rocket result
  docs/system/GNC_STATUS_MAP.md     human status map

Parallel-safe: pass --rockets a,b,c (disjoint subsets) + --out <file.json> so
several campaign workers write to separate result files; merge later with
--merge file1.json,file2.json,...

Gain-schedule mode (J-GS.4.1 + J-GS.4.2, GAIN_SCHEDULING_PLAN.md §3):
  Use --gain-schedule-mode to generate per-rocket Mach × altitude gain
  schedules instead of single-point gains. Each rocket gets a grid sized to
  its archetype (read from rocket_properties.yaml::meta.family — Rule #18
  derive-don't-declare). With --compare-vs-baseline the harness reports the
  with/without-schedule delta; today the comparison is a documented stub
  (Rule #38 honest) because the C++ controller does not yet consume
  gain_table.json — that wire-up is staged for J-GS.1.6.

Usage:
  PYTHONPATH=py_glue python3 tools/gnc_design_campaign.py --rockets Qabthah1
  PYTHONPATH=py_glue python3 tools/gnc_design_campaign.py --archetype A1 --write
  PYTHONPATH=py_glue python3 tools/gnc_design_campaign.py --all --write --determinism
  PYTHONPATH=py_glue python3 tools/gnc_design_campaign.py \
      --merge docs/system/gnc_campaign/A1.json,docs/system/gnc_campaign/A2.json --write
  # Gain-schedule mode (J-GS.4.1):
  PYTHONPATH=py_glue python3 tools/gnc_design_campaign.py \
      --rockets Qabthah1 --gain-schedule-mode \
      --gain-schedule-controller lqr
  # Generation + comparison (J-GS.4.2 — comparison stubbed until J-GS.1.6):
  PYTHONPATH=py_glue python3 tools/gnc_design_campaign.py \
      --archetype A1 --gain-schedule-mode --compare-vs-baseline --out a1.json
"""
from __future__ import annotations

import argparse
import importlib.util as _ilu
import json
import math
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

ROOT = Path(__file__).resolve().parent.parent
ARCHETYPES_PATH = ROOT / "docs" / "system" / "GNC_ARCHETYPES.yaml"
STATUS_JSON = ROOT / "docs" / "system" / "GNC_STATUS_MAP.json"
STATUS_MD = ROOT / "docs" / "system" / "GNC_STATUS_MAP.md"
MISSION_ARCHETYPES_PATH = ROOT / "docs" / "system" / "MISSION_ARCHETYPES.yaml"

# Make m13_py importable when the harness is run from repo root without setting
# PYTHONPATH explicitly (mirrors tools/build_gain_schedule.py — Rule #23).
# Lazy controls_design import in run_with_gain_schedule keeps this hidden from
# tests that don't need m13_py (archetype mapping, grid presets).
sys.path.insert(0, str(ROOT / "py_glue"))
# Root of the rocket SSOT — gain_table.json sidecars live at
# <CATALOG_ROOT>/<rocket_id>/gain_table.json (J-GS.1.5 / J-GS.4.3). Module-level
# so tests can monkeypatch it to a tmp_path sandbox.
CATALOG_ROOT = ROOT / "web" / "public" / "data" / "rocket_models"

# J-CAT-PID-MIGRATION (2026-07-02, Rule #104) — the catalog PID recipe. The
# tactical fin airframes in the catalog have ~zero roll authority (synthetic
# aero, Cll_delta≈0); the PID cascade roll loop then winds up on a channel it
# cannot control and departs (Qabthah1 defaults → 160 m miss, peakW≈276 rad/s;
# roll-off → 83 m hit, peakW≈0.5). The campaign fires every `pid-cascade` trial
# with the roll channel OFF so PID is the stable catalog controller; airframes
# where even roll-off PID diverges fall back to INDI (`_physics_ok`, honest).
CATALOG_PID_ROLL_OFF: Dict[str, float] = {
    "kp_roll": 0.0, "ki_roll": 0.0, "kd_roll": 0.0, "k_att_roll": 0.0,
}

# Shared legacy-per-phase → guidance_program converter (Rule #23 single logic).
# Loaded by file path so the harness stays importable in pure-doc CI without
# triggering the heavy m13_py.server package init (FastAPI + C++ binding). The
# module is standalone (no relative imports) by design — see its docstring.
_PERPHASE_TO_PROGRAM = None


def _load_perphase_to_program():
    """Lazily load + cache server/_guidance_program.perphase_to_program."""
    global _PERPHASE_TO_PROGRAM
    if _PERPHASE_TO_PROGRAM is None:
        path = ROOT / "py_glue" / "m13_py" / "server" / "_guidance_program.py"
        spec = _ilu.spec_from_file_location("_jihad_guidance_program", path)
        mod = _ilu.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _PERPHASE_TO_PROGRAM = mod.perphase_to_program
    return _PERPHASE_TO_PROGRAM


def _guidance_program(per_phase: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Convert a legacy {boost,coast,terminal: law_id} map → ordered program.

    Snake_case segments {law_id, guard, guard_value} matching the run-wire
    RunRequest.guidance_program (schemas.GuidancePhaseSpec). The legacy
    guidance_per_phase wire was removed in Session 1 (server 422s on it); the
    campaign now sequences guidance the SAME way the frontend does.
    """
    return _load_perphase_to_program()(dict(per_phase or {}))


# Jackson §VII acceptance gates (Rule #17 — mirrors acceptance.py).
GM_MIN_DB = 6.0
PM_MIN_DEG = 30.0
OVERSHOOT_MAX_PCT = 30.0
SS_ERROR_MAX_PCT = 5.0
CROSS_COUPLING_MAX_PCT = 10.0
ACCEPTANCE_KEYS = (
    "rise_time_s", "settling_time_s", "overshoot_pct", "steady_state_error_pct",
    "cross_coupling_pct", "gain_margin_db", "phase_margin_deg",
    "command_to_motion_lag_ms",
)


# ── archetype registry ───────────────────────────────────────────────────────
def load_archetypes() -> Dict[str, Any]:
    with ARCHETYPES_PATH.open() as fh:
        return yaml.safe_load(fh)


def resolve_recipe(rocket_id: str, reg: Dict[str, Any]) -> Dict[str, Any]:
    """Merge archetype defaults + per-rocket override into one recipe."""
    entry = reg["rockets"].get(rocket_id)
    if entry is None:
        raise KeyError(f"rocket {rocket_id!r} not in GNC_ARCHETYPES.yaml")
    arch_id = entry["archetype"]
    arch = reg["archetypes"][arch_id]
    recipe: Dict[str, Any] = {
        "archetype": arch_id,
        "archetype_name": arch["name"],
        "intercept_metric": arch["intercept_metric"],
        "recommended": dict(arch["recommended"]),
        "engagement": dict(arch["engagement"]),
    }
    override = entry.get("override") or {}
    if "recommended" in override:
        recipe["recommended"].update(override["recommended"])
    if "engagement" in override:
        recipe["engagement"].update(override["engagement"])
    if "intercept_metric" in override:
        recipe["intercept_metric"] = override["intercept_metric"]
    return recipe


def build_body(rocket_id: str, recipe: Dict[str, Any], *, quick: bool) -> Dict[str, Any]:
    rec = recipe["recommended"]
    eng = recipe["engagement"]
    body: Dict[str, Any] = {
        "preset": rocket_id,
        "dt": 0.01,
        "duration": float(eng.get("duration", 30.0)),
        "launch_pitch_deg": float(eng["launch_pitch_deg"]),
        "navigation_backend": rec["navigation"],
        "control_backend": rec["control"],
        "allocation_backend": rec["allocation"],
        "guidance_program": _guidance_program(rec.get("guidance_per_phase")),
        "target_pose": {"position_ned": [float(x) for x in eng["target_ned"]]},
        "success_radius_m": float(eng["success_radius_m"]),
    }
    if rec["control"] == "pid-cascade":
        # J-CAT-PID-MIGRATION (Rule #104) — roll-off recipe so PID is stable on
        # zero-roll-authority tactical airframes (mirrors _trial_body).
        body["control_params"] = dict(CATALOG_PID_ROLL_OFF)
    if quick:
        # Coarser step halves runtime; still a real 6-DOF flight.
        body["dt"] = 0.02
        body["history_min_dt"] = 0.1
    return _attach_catalog_reference_runtime(
        _attach_declared_launcher(body, rocket_id),
        rocket_id,
    )


def _attach_declared_launcher(
    body: Dict[str, Any], rocket_id: str,
) -> Dict[str, Any]:
    """Forward catalog launcher physics into every matching campaign trial."""
    yml = (
        ROOT / "web" / "public" / "data" / "rocket_models"
        / rocket_id / "rocket_properties.yaml"
    )
    try:
        doc = yaml.safe_load(yml.read_text(encoding="utf-8")) or {}
    except (FileNotFoundError, OSError, yaml.YAMLError) as exc:
        raise RuntimeError(
            f"{rocket_id}: cannot resolve catalog launch declaration: "
            f"{type(exc).__name__}: {exc}"
        ) from exc
    launch = doc.get("launch") if isinstance(doc, dict) else None
    if not isinstance(launch, dict):
        return body
    launcher_type = launch.get("launcher_type")
    mode = launch.get("mode")
    run_launch = body.get("launch_mode")
    run_mode = run_launch.get("mode") if isinstance(run_launch, dict) else "ground"
    if mode != run_mode or launcher_type in (None, "", "free_body"):
        return body
    launch_mode: Dict[str, Any] = dict(run_launch) if isinstance(run_launch, dict) else {"mode": mode}
    launch_mode["launcher_type"] = launcher_type
    launcher_config = launch.get("launcher_config")
    if isinstance(launcher_config, dict) and launcher_config:
        launch_mode["launcher_config"] = dict(launcher_config)
    body["launch_mode"] = launch_mode
    return body


def _attach_catalog_reference_runtime(
    body: Dict[str, Any], rocket_id: str,
) -> Dict[str, Any]:
    """Attach the catalog reference's verified sensor/seeker run inputs.

    ``reference_scenario`` is the catalog authority for the concrete Stage-3
    runtime suite.  The physical ``hardware.yaml`` and top-level ``seekers``
    blocks describe installed hardware; they do not prove which chips, aiding
    schedule, or seeker mode participated in the verified GNC campaign.

    A campaign must therefore consume the same explicit reference inputs that
    the locked UI projects.  This closes the former split where the UI showed
    a library sensor suite but ``gnc_design_campaign`` silently flew ideal
    truth sensors.  Disabled seeker is an explicit and valid campaign choice:
    installed passive-RF hardware remains in the vehicle catalog, while a
    CLOS terminal program does not pretend to exercise a seeker model.
    """
    yml = (
        CATALOG_ROOT / rocket_id / "rocket_properties.yaml"
    )
    try:
        doc = yaml.safe_load(yml.read_text(encoding="utf-8")) or {}
    except (FileNotFoundError, OSError, yaml.YAMLError) as exc:
        raise RuntimeError(
            f"{rocket_id}: cannot resolve catalog reference runtime: "
            f"{type(exc).__name__}: {exc}"
        ) from exc
    reference = doc.get("reference_scenario") if isinstance(doc, dict) else None
    if not isinstance(reference, dict):
        return body

    sensors = reference.get("sensors")
    if isinstance(sensors, dict) and sensors:
        # Round-trip through YAML-safe primitives so later trial mutations
        # cannot modify the parsed catalog object by alias.
        body["sensors"] = json.loads(json.dumps(sensors))

    seeker = reference.get("seeker")
    if isinstance(seeker, dict):
        enabled = seeker.get("enabled")
        if not isinstance(enabled, bool):
            raise RuntimeError(
                f"{rocket_id}: reference_scenario.seeker.enabled must be boolean"
            )
        config = seeker.get("config")
        if enabled:
            if not isinstance(config, dict) or not config:
                raise RuntimeError(
                    f"{rocket_id}: enabled reference seeker requires a config"
                )
            body["seeker_override"] = json.loads(json.dumps(config))
            los_noise = seeker.get("los_noise")
            if isinstance(los_noise, dict) and los_noise:
                body["seeker_los_noise"] = json.loads(json.dumps(los_noise))
        else:
            # Be explicit about absence on reused dictionaries.
            body.pop("seeker_override", None)
            body.pop("seeker_los_noise", None)
    return body


# ── grading ──────────────────────────────────────────────────────────────────
def _finite(x: Any) -> bool:
    return isinstance(x, (int, float)) and math.isfinite(x)


def grade_acceptance(acc: Optional[Dict[str, Any]]) -> Tuple[str, Dict[str, Any]]:
    """C3 — returns (status, detail). status ∈ pass|fail|n/a."""
    if acc is None:
        return "n/a", {"reason": "open-loop / passthrough controller (no AcceptanceReport)"}
    missing = [k for k in ACCEPTANCE_KEYS if acc.get(k) is None]
    if missing:
        return "fail", {"missing_metrics": missing}
    gates = {
        "gain_margin_db": (acc["gain_margin_db"], ">=", GM_MIN_DB),
        "phase_margin_deg": (acc["phase_margin_deg"], ">=", PM_MIN_DEG),
        "overshoot_pct": (acc["overshoot_pct"], "<=", OVERSHOOT_MAX_PCT),
        "steady_state_error_pct": (acc["steady_state_error_pct"], "<=", SS_ERROR_MAX_PCT),
        "cross_coupling_pct": (acc["cross_coupling_pct"], "<=", CROSS_COUPLING_MAX_PCT),
    }
    failed = {}
    for name, (val, op, thr) in gates.items():
        ok = (val >= thr) if op == ">=" else (val <= thr)
        if not ok:
            failed[name] = {"value": val, "op": op, "threshold": thr}
    detail = {k: acc.get(k) for k in ACCEPTANCE_KEYS}
    detail["command_kind"] = acc.get("command_kind")
    if failed:
        detail["failed_gates"] = failed
        return "fail", detail
    return "pass", detail


# C1 partial band — a closing intercept that does NOT reach success_radius_m but
# whose closest approach is within PARTIAL_FRAC of the engagement range is graded
# "partial" (Rule #38: an honest documented limit, not a fake pass and not a
# blunt fail). The residual is the open lateral-homing/gain-scheduling program
# (MOCK_DEBT::advanced-controller-no-accel-to-attitude-adapter).
PARTIAL_FRAC = 0.08      # closed to within 8% of initial slant range
PARTIAL_ABS_M = 60.0     # ...or within 60 m absolute


def _slant_range(target_ned: List[float]) -> float:
    return math.sqrt(sum(float(x) ** 2 for x in target_ned))


def grade_run(rocket_id: str, recipe: Dict[str, Any], data: Dict[str, Any]) -> Dict[str, Any]:
    metric = recipe["intercept_metric"]
    miss = data.get("miss") or {}
    acc = data.get("acceptance")
    warnings = data.get("warnings") or []
    rule18 = sorted({
        w.get("rule") for w in warnings
        if w.get("rule") in ("rule-18-controller", "rule-18-guidance-actuator")
    })
    min_range = miss.get("min_range_m")
    miss_dist = miss.get("miss_distance_m")
    hit = miss.get("hit")
    radius = miss.get("success_radius_m")
    max_alt = data.get("max_altitude")
    steps = data.get("steps") or 0
    phase_final = data.get("flight_phase_final")
    peak_q = ((data.get("envelope") or {}).get("peak_q_pa"))
    target_ned = ((recipe.get("engagement") or {}).get("target_ned")) or [0, 0, 0]
    slant = _slant_range(target_ned)

    # C1 — intercept (pass | partial | fail), Rule #38 honest band
    if metric in ("homing", "cep"):
        if hit is True:
            c1 = "pass"
        elif _finite(min_range) and (min_range <= max(PARTIAL_ABS_M, PARTIAL_FRAC * slant)):
            c1 = "partial"
        else:
            c1 = "fail"
        c1_detail = {"hit": hit, "min_range_m": min_range,
                     "miss_distance_m": miss_dist, "success_radius_m": radius,
                     "slant_range_m": round(slant, 1),
                     "closed_frac": round(min_range / slant, 4) if (_finite(min_range) and slant) else None}
    else:  # ascent (unguided / ballistic)
        flew = _finite(max_alt) and max_alt > 50.0 and steps > 50
        c1 = "pass" if flew else "fail"
        c1_detail = {"max_altitude_m": max_alt, "steps": steps,
                     "min_range_m": min_range, "note": "unguided controlled ascent + CEP"}

    # C2 — full-flight control (structural: real powered 6-DOF, reached a flight phase)
    c2 = "pass" if (steps > 50 and _finite(max_alt) and max_alt > 10.0) else "fail"

    # C3 — acceptance metrics
    c3, c3_detail = grade_acceptance(acc)

    # C4 — physics compatibility (Rule #18)
    c4 = "fail" if rule18 else "pass"

    # Overall: the verified-stack criteria are C2+C3+C4 (flies, controller passes
    # Jackson, physics-compatible). C1 "pass" = full intercept; "partial" = stack
    # verified + documented intercept limit (Rule #38). C1 "fail" => overall fail.
    stack_ok = (c2 == "pass" and c4 == "pass" and c3 in ("pass", "n/a"))
    if c1 == "pass" and stack_ok:
        overall = "pass"
    elif c1 == "partial" and stack_ok:
        overall = "partial"
    else:
        overall = "fail"

    # Carry the derived guidance_program alongside the human-authored
    # guidance_per_phase in the recommended dict (SSOT for transcription):
    # write_recommended_gnc transcribes the program verbatim, and keeping the
    # per-phase input is honest provenance of what it was derived from.
    rec_out = dict(recipe["recommended"])
    rec_out["guidance_program"] = _guidance_program(rec_out.get("guidance_per_phase"))

    return {
        "rocket": rocket_id,
        "archetype": recipe["archetype"],
        "archetype_name": recipe["archetype_name"],
        "intercept_metric": metric,
        "recommended": rec_out,
        "overall": overall,
        "C1_intercept": {"status": c1, **c1_detail},
        "C2_full_flight": {"status": c2, "steps": steps,
                           "max_altitude_m": max_alt, "flight_phase_final": phase_final},
        "C3_acceptance": {"status": c3, **c3_detail},
        "C4_physics_compat": {"status": c4, "rule18_warnings": rule18},
        "peak_q_pa": peak_q,
    }


# ── execution ────────────────────────────────────────────────────────────────
def make_client():
    from fastapi.testclient import TestClient
    from m13_py.server.app import create_app
    # raise_server_exceptions=False → backend 500s come back as honest HTTP
    # responses (recorded as 'error' with the reason) instead of crashing the run.
    return TestClient(create_app(), raise_server_exceptions=False)


def _flew(data: Dict[str, Any]) -> bool:
    """A genuine powered 6-DOF flight (Rule #38: a non-flying run is never a
    valid 'best' — its min_range is just the initial range, not a closure).

    ``RunResponse.steps`` counts retained history samples rather than solver
    steps, so it changes with ``history_min_dt``.  Use physical elapsed time
    plus a non-empty trajectory to keep grading invariant under downsampling.
    """
    history = data.get("history") or []
    return (
        _finite(data.get("final_time"))
        and float(data["final_time"]) > 1.0
        and len(history) >= 2
        and _finite(data.get("max_altitude"))
        and data.get("max_altitude", 0.0) > 10.0
    )


def _physics_ok(data: Dict[str, Any]) -> bool:
    """No BLOCKING Rule #18 physics-incompatibility warning (controller suits the
    airframe's stability class; guidance suits the actuator). The search must
    never SAVE a physics-incompatible stack as 'best' — e.g. three-loop (stable-
    only) on an unstable canard — even if it happens to close tighter.

    J-RULE18-SEVERITY (2026-08-01) — keyed on `severity == "error"`, not on the
    rule id alone: Rule #18 now emits `warn` for a `marginal` airframe (positive
    but sub-caliber static margin ⇒ statically stable, merely lightly damped).
    Treating that advisory as a hard veto would blacklist controllers the
    airframe demonstrably flies on, which is the false rejection the severity
    split exists to remove."""
    return not any(
        w.get("rule") in {"rule-18-controller", "rule-18-guidance-actuator"}
        and w.get("severity") == "error"
        for w in (data.get("warnings") or [])
    )


def thrust_to_weight(rocket_id: str) -> Optional[float]:
    """Boost thrust-to-weight ratio at ground launch, or None if the rocket is
    not a runnable preset (e.g. an unpowered glide weapon whose zero-thrust
    curve the preset builder rejects). T/W < 1 ⇒ the vehicle cannot rise off a
    vertical ground launch — it is an air-launched cruise/loitering/glide weapon
    the ground-launch sim model does not represent (Rule #38 honest limit, NOT a
    GNC-stack failure)."""
    try:
        from m13_py.server.presets import get_preset
        pr = get_preset(rocket_id)
    except (ImportError, KeyError, ValueError, RuntimeError) as exc:
        # Rule #13 specific catch: ImportError (m13_py unavailable in pure-doc
        # CI), KeyError (rocket not registered in preset catalog), ValueError /
        # RuntimeError (preset builder rejects an unpowered glide weapon — Rule
        # #38 honest limit, not a GNC failure). Caller treats None as "T/W not
        # applicable for this rocket".
        print(
            f"  [gnc-campaign] {rocket_id} T/W unavailable: "
            f"{type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return None
    wet = (pr.mass_dry or 0.0) + (pr.mass_propellant or 0.0)
    max_thrust = max(pr.thrust_profile_n) if pr.thrust_profile_n else 0.0
    if wet <= 0.0:
        return None
    return max_thrust / (wet * 9.80665)


def _post(client, body: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    try:
        r = client.post("/api/runs", json=body)
    except Exception as exc:  # allow-silent-except: failure returned as the (None, error) tuple, surfaced to the caller
        return None, f"{type(exc).__name__}: {exc}"
    if r.status_code != 200:
        return None, f"http {r.status_code}: {r.text[:300]}"
    return r.json(), None


def _post_monte_carlo(
    client,
    body: Dict[str, Any],
    robustness: Dict[str, Any],
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Run the catalog-declared deterministic robustness bank.

    The nominal ``/api/runs`` result is not evidence of wind robustness.  Keep
    the identical RunRequest and wrap it in the public Monte-Carlo contract so
    the campaign fails closed when any declared trial is invalid, unreliable,
    or outside the authored maximum miss.
    """
    try:
        n_runs = int(robustness["n_runs"])
        base_seed = int(robustness["base_seed"])
        dispersions = robustness["dispersions"]
        max_miss_m = float(robustness["max_miss_m"])
    except (KeyError, TypeError, ValueError) as exc:
        return None, f"invalid wind_robustness contract: {exc}"
    if n_runs < 2 or not isinstance(dispersions, dict):
        return None, (
            "invalid wind_robustness contract: n_runs must be >= 2 and "
            "dispersions must be a mapping"
        )
    if not math.isfinite(max_miss_m) or max_miss_m <= 0.0:
        return None, "invalid wind_robustness contract: max_miss_m must be finite and > 0"
    try:
        response = client.post(
            "/api/runs/montecarlo",
            json={
                "run": body,
                "n_runs": n_runs,
                "base_seed": base_seed,
                "dispersions": dict(dispersions),
            },
        )
    except Exception as exc:  # allow-silent-except: returned and surfaced in status map
        return None, f"{type(exc).__name__}: {exc}"
    if response.status_code != 200:
        return None, f"http {response.status_code}: {response.text[:300]}"
    data = response.json()
    misses = data.get("per_run_miss_m") or []
    reliable = data.get("per_run_reliable") or []
    valid = (
        data.get("n_runs") == n_runs
        and data.get("n_valid") == n_runs
        and data.get("n_unreliable") == 0
        and len(misses) == n_runs
        and len(reliable) == n_runs
        and all(value is True for value in reliable)
        and all(
            isinstance(value, (int, float))
            and math.isfinite(value)
            and value <= max_miss_m
            for value in misses
        )
    )
    return {
        "status": "pass" if valid else "fail",
        "n_runs": n_runs,
        "base_seed": base_seed,
        "dispersions": dict(dispersions),
        "max_miss_limit_m": max_miss_m,
        "n_valid": data.get("n_valid"),
        "n_unreliable": data.get("n_unreliable"),
        "miss_mean_m": data.get("miss_mean_m"),
        "miss_radial_p50_m": data.get("miss_radial_p50_m"),
        "miss_max_m": data.get("miss_max_m"),
        "intercept_rate": data.get("intercept_rate"),
        "per_run_miss_m": misses,
    }, None


def _is_blocked(err: Optional[str]) -> bool:
    """404 'unknown preset' = the rocket is in index.json but not registered in
    the runnable preset catalog (a documented gap, not a GNC failure)."""
    return bool(err) and "404" in err and "unknown preset" in err.lower()


def _trial_body(rocket_id, rec, eng_success_radius, dur, ctrl, term, rng, alt, quick):
    gpp = dict(rec["guidance_per_phase"])
    gpp["terminal"] = term
    body = {
        "preset": rocket_id, "dt": 0.02 if quick else 0.01, "duration": dur,
        "launch_pitch_deg": round(math.degrees(math.atan2(alt, rng)), 1),
        "navigation_backend": rec["navigation"],
        "control_backend": ctrl, "allocation_backend": rec["allocation"],
        "guidance_program": _guidance_program(gpp),
        "target_pose": {"position_ned": [rng, 0.0, -alt]},
        "success_radius_m": float(eng_success_radius),
    }
    if ctrl == "pid-cascade":
        # J-CAT-PID-MIGRATION (Rule #104) — roll-off recipe so PID is stable on
        # zero-roll-authority tactical airframes. Recorded on the body so the
        # winning trial's request.control_params flows to control_tuning.
        body["control_params"] = dict(CATALOG_PID_ROLL_OFF)
    if quick:
        body["history_min_dt"] = 0.1
    # Return gpp (the per-phase input) so _grade_trial records it as provenance;
    # grade_run re-derives the program from it (single derivation point).
    return _attach_catalog_reference_runtime(
        _attach_declared_launcher(body, rocket_id),
        rocket_id,
    ), gpp


def _grade_trial(rocket_id, recipe, rec, gpp, rng, alt, data):
    eng = dict(recipe["engagement"])
    eng["target_ned"] = [rng, 0.0, -alt]
    eng["launch_pitch_deg"] = round(math.degrees(math.atan2(alt, rng)), 1)
    win = dict(recipe)
    win["engagement"] = eng
    win["recommended"] = {**rec, "guidance_per_phase": gpp}
    g = grade_run(rocket_id, win, data)
    g["searched"] = True
    return g


def _stack_ok(g: Dict[str, Any]) -> bool:
    """The verified-stack criteria (C2 flies + C3 Jackson + C4 physics-compatible),
    independent of C1 intercept. A search 'best' is preferred among stack-valid
    trials so we never SAVE a controller that flies tighter but fails acceptance
    (e.g. INDI on a stable airframe closes ~28 m but its acceptance fails Jackson)."""
    return (g.get("C2_full_flight", {}).get("status") == "pass"
            and g.get("C4_physics_compat", {}).get("status") == "pass"
            and g.get("C3_acceptance", {}).get("status") in ("pass", "n/a"))


def search_scenario(client, rocket_id: str, recipe: Dict[str, Any], *,
                    quick: bool) -> Optional[Dict[str, Any]]:
    """Two-stage engagement search (Rule #38 honest best, early-exit on a clean
    intercept). Two-tier selection: among trials that fly + are physics-compatible
    (Rule #18), PREFER the tightest C1 with a FULLY-VALID stack (C2+C3+C4), and
    only fall back to the best physics-compatible-but-C3-failing trial when no
    valid stack exists for this airframe (e.g. an unstable canard whose only
    physics-compatible controller, INDI, does not meet Jackson acceptance — saved
    honestly as a physics-compatible 'fail', never a stable-only three-loop).
      stage 1 — sweep collision-triangle geometry (steep/short first) with the
                recommended controller, then INDI fallback (no DARE, universal);
      stage 2 — at the best geometry, refine controller + terminal law.
    """
    if recipe["intercept_metric"] == "ascent":
        return None  # unguided ascent: no homing search
    rec = recipe["recommended"]
    radius = recipe["engagement"]["success_radius_m"]
    dur = float(recipe["engagement"].get("duration", 30.0))
    base_term = rec["guidance_per_phase"].get("terminal", "pn")

    # Two tiers: (valid stack, min_range) and (physics-ok fallback, min_range).
    state = {"valid": None, "valid_mr": float("inf"),
             "phys": None, "phys_mr": float("inf"),
             "stage1_ctrl": rec["control"]}

    def consider(ctrl, gpp, rng, alt, data) -> bool:
        """Grade a flown+physics-ok trial; update tiers. Returns True on a clean
        intercept (caller early-exits)."""
        mr = (data.get("miss") or {}).get("min_range_m")
        if not _finite(mr):
            return False
        g = _grade_trial(rocket_id, recipe, {**rec, "control": ctrl}, gpp, rng, alt, data)
        g["request"] = _trial_body(rocket_id, {**rec, "control": ctrl}, radius,
                                   dur, ctrl, base_term, rng, alt, quick)[0]
        if _stack_ok(g) and mr < state["valid_mr"]:
            state["valid_mr"], state["valid"] = mr, g
            state["stage1_ctrl"] = ctrl
        if mr < state["phys_mr"]:
            state["phys_mr"], state["phys"] = mr, g
        return (data.get("miss") or {}).get("hit") is True and _stack_ok(g)

    def pick():
        return state["valid"] if state["valid"] is not None else state["phys"]

    geoms = [(rng, rng * math.tan(math.radians(elev)))
             for elev in (78.0, 62.0, 46.0, 30.0)
             for rng in (300.0, 600.0, 1200.0, 2500.0, 5000.0)]
    # Stage 1 — recommended controller across geometry, then INDI fallback if the
    # recommended yields NO physics-ok flight (rescues DARE-divergent canards).
    stage1_controllers, seen = [], set()
    for ctrl in (rec["control"], "dynamic-inversion"):
        if ctrl not in seen and ctrl != "passthrough":
            stage1_controllers.append(ctrl)
            seen.add(ctrl)
    best_geom: Optional[Tuple[float, float]] = None
    for ctrl in stage1_controllers:
        found_any = False
        for rng, alt in geoms:
            body, gpp = _trial_body(rocket_id, {**rec, "control": ctrl}, radius,
                                    dur, ctrl, base_term, rng, alt, quick)
            data, err = _post(client, body)
            if err or data is None or not _flew(data) or not _physics_ok(data):
                continue
            found_any = True
            mr = (data.get("miss") or {}).get("min_range_m")
            if _finite(mr) and mr < min(state["valid_mr"], state["phys_mr"]):
                best_geom = (rng, alt)
            if consider(ctrl, gpp, rng, alt, data):
                return pick()
        if found_any:
            break  # the recommended controller flew — don't fall to INDI

    # Stage 2 — refine the TERMINAL LAW at the best geometry with the controller
    # that flew in stage 1. The controller is NOT re-shopped here: the archetype
    # SSOT (docs/system/GNC_ARCHETYPES.yaml, Rule #104) is the source of truth
    # for which controller a catalog rocket flies (PID for the migrated A1/A4/A9
    # airframes), and the only automatic substitution is the stage-1 INDI rescue
    # for airframes where the recommended controller cannot fly at all. Letting
    # stage 2 swap to whatever scores the tightest miss would silently override
    # the declared controller (e.g. INDI beating a perfectly stable PID by a few
    # metres) — a truth-in-labeling violation of the catalog decision.
    if best_geom is not None:
        rng, alt = best_geom
        base_ctrl = state["stage1_ctrl"]
        terms = [t for t in ("apn", "optimal-pn", "pn") if t != base_term]
        for ctrl in (base_ctrl,):
            for term in terms:
                body, gpp = _trial_body(rocket_id, {**rec, "control": ctrl},
                                        radius, dur, ctrl, term, rng, alt, quick)
                data, err = _post(client, body)
                if err or data is None or not _flew(data) or not _physics_ok(data):
                    continue
                if consider(ctrl, gpp, rng, alt, data):
                    return pick()
    return pick()


def _read_mission_envelope(rocket_id: str) -> Dict[str, Any]:
    """Read the cached air-launch mission_envelope block (J-AIR.5.1)."""
    yml = ROOT / "web" / "public" / "data" / "rocket_models" / rocket_id / "rocket_properties.yaml"
    try:
        doc = yaml.safe_load(yml.read_text(encoding="utf-8")) or {}
        return doc.get("mission_envelope") or {}
    except (FileNotFoundError, OSError, yaml.YAMLError) as exc:
        # Rule #13 specific catch: rocket has no catalog YAML (missing folder),
        # IO error, or malformed YAML. Caller treats {} as "no air-launch
        # envelope yet" (J-AIR.5.1 has not run for this rocket).
        print(
            f"  [gnc-campaign] {rocket_id} envelope read failed: "
            f"{type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return {}


def _read_mission_registry_entry(rocket_id: str) -> Dict[str, Any]:
    """Return the rocket's mission entry used to replay launch provenance."""
    try:
        registry = yaml.safe_load(MISSION_ARCHETYPES_PATH.read_text(encoding="utf-8")) or {}
    except (FileNotFoundError, OSError, yaml.YAMLError) as exc:
        raise RuntimeError(
            f"cannot resolve air-launch reference registry: {type(exc).__name__}: {exc}"
        ) from exc
    entry = (registry.get("rockets") or {}).get(rocket_id) or {}
    if not isinstance(entry, dict):
        raise RuntimeError(f"{rocket_id}: mission registry entry must be a mapping")
    return entry


def _read_air_launch_reference(rocket_id: str) -> Dict[str, Any]:
    """Return the per-rocket air-launch replay recipe from the mission SSOT."""
    entry = _read_mission_registry_entry(rocket_id)
    reference = entry.get("air_launch_reference") or {}
    if not isinstance(reference, dict):
        raise RuntimeError(f"{rocket_id}: air_launch_reference must be a mapping")
    return reference


def _air_launch_gnc_run(client, rocket_id: str, recipe: Dict[str, Any], *,
                        quick: bool) -> Optional[Dict[str, Any]]:
    """Fly an air-drop glide/cruise mission with the archetype's GNC stack and
    grade the air-launch CAPABILITY (J-AIR.5.2, Rule #38). Returns None when the
    rocket has no air-launch envelope yet."""
    env = _read_mission_envelope(rocket_id)
    if not (env.get("status") == "derived" and "air" in (env.get("launch_modes") or [])):
        return None
    rec = recipe["recommended"]
    guidance = env.get("air_launch_guidance", "glide")
    rel_alt = float(env.get("release_altitude_m") or 10000.0)
    rel_spd = float(env.get("release_speed_mps") or (250.0 if guidance == "glide" else 220.0))
    max_range = float(env.get("max_range_m") or 8000.0)
    reference = _read_air_launch_reference(rocket_id)
    tgt_range = max(1000.0, float(reference.get("target_range_frac", 0.6)) * max_range)
    tgt_alt = 50.0 if guidance == "cruise" else 0.0
    carrier_heading_deg = float(reference.get("carrier_heading_deg", 0.0))
    # Mission range/cross are authored in the firing frame. Rotate downrange
    # through the same launch azimuth used by catalog_scenarios; otherwise a
    # non-zero heading makes this campaign certify a different target than the
    # locked catalog replay.
    carrier_heading_rad = math.radians(carrier_heading_deg)
    rounded_target_range = round(tgt_range, 1)
    target_position_ned = [
        rounded_target_range * math.cos(carrier_heading_rad),
        rounded_target_range * math.sin(carrier_heading_rad),
        -tgt_alt,
    ]
    success_radius_m = float(reference.get("success_radius_m", 50.0))
    control_backend = reference.get("control_backend", "pid-cascade")
    control_params = reference.get("control_params", CATALOG_PID_ROLL_OFF)
    if not isinstance(control_backend, str) or not control_backend:
        raise RuntimeError(f"{rocket_id}: control_backend must be a non-empty string")
    if not isinstance(control_params, dict):
        raise RuntimeError(f"{rocket_id}: control_params must be a mapping")
    guidance_params: Dict[str, float] = {}
    if guidance == "glide" and rel_alt > 0.0:
        # The derived air-launch envelope already carries the achieved
        # max-range/release-altitude pair. Materialise its implied equilibrium
        # L/D so the campaign, catalog replay and live UI use one glide slope
        # rather than silently falling back to the C++ default.
        guidance_params["lift_drag_ratio"] = max(
            0.5,
            min(20.0, max_range / rel_alt),
        )
    body = {
        "preset": rocket_id, "dt": 0.02 if quick else 0.01, "duration": 200.0,
        # Mission type is part of the live scenario request. Omitting it here
        # made the campaign certify a different phase-machine path than the
        # catalog/UI replay it later generated.
        "mission_type": guidance,
        "launch_mode": {
            "mode": "air", "carrier_altitude_m": rel_alt,
            "carrier_speed_mps": rel_spd,
            "carrier_pitch_deg": float(reference.get("carrier_pitch_deg", 0.0)),
            "carrier_heading_deg": carrier_heading_deg,
        },
        "navigation_backend": rec["navigation"],
        # Most airframes use the stable PID roll-off default.  A per-rocket
        # reference may author a controller and complete tuning when a
        # deterministic robustness campaign proves it (AGM-88 SMC).
        "control_backend": control_backend,
        "control_params": dict(control_params),
        "allocation_backend": rec["allocation"],
        "guidance_program": (
            list(reference["guidance_program"])
            if isinstance(reference.get("guidance_program"), list)
            else _guidance_program({"coast": guidance, "terminal": "pn"})
        ),
        "target_pose": {"position_ned": target_position_ned},
        "success_radius_m": success_radius_m,
        "stop_on_ground_impact": True, "history_min_dt": 0.5,
    }
    if guidance_params:
        body["guidance_params"] = guidance_params
    body = _attach_catalog_reference_runtime(
        _attach_declared_launcher(body, rocket_id),
        rocket_id,
    )
    site = _read_mission_registry_entry(rocket_id).get("launch_site_override")
    if isinstance(site, dict):
        required = ("lat_deg", "lon_deg", "alt_m")
        if not all(isinstance(site.get(key), (int, float)) for key in required):
            raise RuntimeError(
                f"{rocket_id}: launch_site_override requires numeric "
                "lat_deg/lon_deg/alt_m"
            )
        body["launch_latitude_deg"] = float(site["lat_deg"])
        body["launch_longitude_deg"] = float(site["lon_deg"])
        body["launch_altitude_m"] = float(site["alt_m"])
    data, err = _post(client, body)
    if err or data is None:
        return {
            "rocket": rocket_id,
            "archetype": recipe["archetype"],
            "overall": "error",
            "air_launch": True,
            "note": "air-launch GNC run failed",
            "error": err or "run endpoint returned no data",
            "request": body,
        }
    robustness_result: Optional[Dict[str, Any]] = None
    robustness = reference.get("wind_robustness")
    if robustness is not None:
        if not isinstance(robustness, dict):
            return {
                "rocket": rocket_id,
                "archetype": recipe["archetype"],
                "overall": "error",
                "air_launch": True,
                "note": "invalid air-launch wind robustness contract",
                "error": "wind_robustness must be a mapping",
                "request": body,
            }
        robustness_result, robustness_err = _post_monte_carlo(
            client,
            body,
            robustness,
        )
        if robustness_err or robustness_result is None:
            return {
                "rocket": rocket_id,
                "archetype": recipe["archetype"],
                "overall": "error",
                "air_launch": True,
                "note": "air-launch wind robustness run failed",
                "error": robustness_err or "Monte-Carlo endpoint returned no data",
                "request": body,
            }
    flew = _flew(data)
    miss = data.get("miss") or {}
    min_range = miss.get("min_range_m")
    hist = data.get("history") or []
    fp = hist[-1].get("pos_ned") if hist else [0.0, 0.0, 0.0]
    downrange = math.hypot(float(fp[0]), float(fp[1])) if hist else 0.0
    within = (
        isinstance(min_range, (int, float))
        and math.isfinite(min_range)
        and min_range <= success_radius_m
    )
    flew_far = flew and downrange > 1000.0
    robust = (
        robustness_result is None
        or robustness_result.get("status") == "pass"
    )
    overall = (
        "pass"
        if (within and flew_far and robust)
        else ("partial" if flew_far else "air_launch_required")
    )
    return {
        "rocket": rocket_id, "archetype": recipe["archetype"], "overall": overall,
        "air_launch": True, "air_launch_guidance": guidance,
        "C1_intercept": {
            "status": (
                "pass"
                if within and robust
                else "partial" if flew_far else "fail"
            ),
            "min_range_m": min_range,
            "success_radius_m": success_radius_m,
        },
        "wind_robustness": robustness_result,
        "note": (
            f"air-launch catalog-replay GNC verified — flies {downrange/1000:.1f} km "
            f"with min_range {min_range} m"
            + (
                f"; wind bank {robustness_result['n_runs']}/"
                f"{robustness_result['n_runs']} pass, worst miss "
                f"{robustness_result['miss_max_m']} m"
                if robustness_result is not None and robust
                else ""
            )
            if within and flew_far and robust
            else f"air-launch {guidance} capability demonstrated — flies "
                 f"{downrange/1000:.1f} km; precision/robustness remains pending"
        ),
        "request": body,
    }


def run_one(client, rocket_id: str, recipe: Dict[str, Any], *,
            quick: bool, determinism: bool, search: bool = False) -> Dict[str, Any]:
    # Pre-flight physics gate (Rule #38): a vehicle that cannot rise off a
    # vertical ground launch (T/W < 1, or an unpowered glide weapon the preset
    # builder rejects) is not a GNC-stack failure — it needs an air-launch +
    # glide/cruise model the ground-launch sim does not yet have. Classify it
    # honestly instead of running a doomed ground launch that grades as "fail".
    tw = thrust_to_weight(rocket_id)
    if tw is None:
        return {"rocket": rocket_id, "archetype": recipe["archetype"],
                "overall": "blocked",
                "note": "not a runnable preset (unpowered glide weapon — zero-thrust "
                        "curve rejected by the preset builder; needs air-launch + glide model)",
                "thrust_to_weight": None}
    envelope = _read_mission_envelope(rocket_id)
    if envelope.get("status") in {"blocked", "error"}:
        return {
            "rocket": rocket_id,
            "archetype": recipe["archetype"],
            "overall": envelope["status"],
            "note": (
                "mission envelope is not runnable: "
                + str(envelope.get("note") or "no usable launch envelope")
            ),
            "thrust_to_weight": round(tw, 3),
        }
    catalog_requires_air_launch = (
        envelope.get("status") == "derived"
        and "air" in (envelope.get("launch_modes") or [])
    )
    # The derived envelope owns launch-mode authority.  T/W < 1 by itself is
    # not an air-launch declaration: a shallow ground rail/tube/catapult may
    # still provide a valid departure.  Treating T/W as the mode silently
    # contradicted catalog `launch.mode=ground` for loiterers and HGV models.
    if catalog_requires_air_launch:
        # J-AIR.5.2 (G6) — air-launch GNC verification. A T/W < 1 / unpowered
        # weapon cannot GROUND-launch, but the dedicated glide / cruise laws
        # (J-AIR.2.1/3.1) + the air-launch IC let it fly an air-drop mission.
        # Verify the GNC stack flies it (capability) instead of stubbing
        # air_launch_required. Grade partial when it flies (precision intercept is
        # the documented realisation gap — MOCK_DEBT), never pass (Rule #38).
        air = _air_launch_gnc_run(client, rocket_id, recipe, quick=quick)
        if air is not None:
            air["thrust_to_weight"] = round(tw, 3)
            return air
        return {"rocket": rocket_id, "archetype": recipe["archetype"],
                "overall": "air_launch_required",
                "note": (
                    f"catalog air-launch mission (T/W={tw:.2f}); "
                    "air-launch flight not measurable yet"
                ),
                "thrust_to_weight": round(tw, 3)}

    body = build_body(rocket_id, recipe, quick=quick)
    t0 = time.time()
    data, err = _post(client, body)
    elapsed = time.time() - t0
    if err or data is None:
        if _is_blocked(err):
            return {"rocket": rocket_id, "archetype": recipe["archetype"],
                    "overall": "blocked", "error": err,
                    "note": "rocket in index.json but not a runnable preset",
                    "request": body}
        # Backend crashed (e.g. LQR DARE / degenerate quaternion). Try the search
        # — its controller fallback may rescue the rocket with three-loop.
        if search:
            rescued = search_scenario(client, rocket_id, recipe, quick=quick)
            if rescued is not None:
                rescued["elapsed_s"] = round(time.time() - t0, 2)
                rescued["default_error"] = err
                return rescued
        return {"rocket": rocket_id, "archetype": recipe["archetype"],
                "overall": "error", "error": err, "request": body}
    result = grade_run(rocket_id, recipe, data)
    result["elapsed_s"] = round(elapsed, 2)
    result["request"] = body
    default_flew = _flew(data)

    # Scenario search: if the default engagement did not cleanly intercept, look
    # for the tightest achievable geometry (Rule #38 honest best — only a run
    # that actually flew can replace the default).
    if search and result.get("C1_intercept", {}).get("status") != "pass":
        searched = search_scenario(client, rocket_id, recipe, quick=quick)
        if searched is not None:
            prev = result["C1_intercept"].get("min_range_m")
            new = searched["C1_intercept"].get("min_range_m")
            better = (not default_flew) or (not _finite(prev)) or \
                     (_finite(new) and new < prev)
            if better:
                searched["elapsed_s"] = round(time.time() - t0, 2)
                result = searched

    # C5 — determinism (optional; doubles runtime)
    if determinism:
        # Scenario search may replace the default engagement with a verified
        # request. Determinism must replay that exact selected request; comparing
        # the searched result against the discarded default is cross-run identity
        # drift, not non-determinism (Rule #20 / Rule #73).
        replay_body = result.get("request") if isinstance(result.get("request"), dict) else body
        r2 = client.post("/api/runs", json=replay_body)
        d2 = grade_run(rocket_id, recipe, r2.json()) if r2.status_code == 200 else None
        a = result["C1_intercept"].get("min_range_m")
        b = (d2 or {}).get("C1_intercept", {}).get("min_range_m")
        same = (a is None and b is None) or (
            _finite(a) and _finite(b) and abs(a - b) < 1e-6)
        result["C5_determinism"] = {"status": "pass" if same else "fail",
                                    "run1_min_range_m": a, "run2_min_range_m": b}
        if not same:
            result["overall"] = "fail"
    return result


def run_campaign(rocket_ids: List[str], *, quick: bool, determinism: bool,
                 search: bool = True, verbose: bool = True) -> List[Dict[str, Any]]:
    reg = load_archetypes()
    client = make_client()
    results: List[Dict[str, Any]] = []
    for i, rid in enumerate(rocket_ids, 1):
        recipe = resolve_recipe(rid, reg)
        res = run_one(client, rid, recipe, quick=quick, determinism=determinism,
                      search=search)
        results.append(res)
        if verbose:
            c1 = res.get("C1_intercept", {})
            mr = c1.get("min_range_m")
            mr_s = f"{mr:7.1f}m" if _finite(mr) else "   --  "
            print(f"  [{i:2}/{len(rocket_ids)}] {rid:34} {res['archetype']:3} "
                  f"{res['overall']:5} C1={c1.get('status','?'):4} "
                  f"min_range={mr_s} ({res.get('elapsed_s','?')}s)", flush=True)
    return results


# ── gain schedule status (J-GS.4.3) ──────────────────────────────────────────
# Reads the per-rocket gain_table.json sidecar (J-GS.1.5 schema) + the optional
# gain_table_delta.json (future J-GS.4.2 artefact carrying baseline-vs-scheduled
# delta). Returns a dict that mirrors the sidecar's snake_case schema (Rule #14),
# explicit about every state — including the most common one today
# ("not_attempted" — no sidecar yet) so the status-map column is never blank
# (Rule #38 honesty: a missing schedule is a documented state, not silence).
#
# Forward-compat: the delta file does not exist yet (J-GS.4.2 hasn't shipped).
# When it lands, this reader picks it up with NO change to the column writer.
# Rule #20: same inputs (catalog state) → same output (no wall-clock read).
GAIN_SCHEDULE_STATES = (
    "not_attempted",      # no gain_table.json on disk
    "generated",          # every anchor designed successfully (failure_count == 0)
    "partial_design",     # success_count > 0 and failure_count > 0
    "all_failed",         # success_count == 0 and failure_count > 0
    "corrupt_sidecar",    # gain_table.json exists but is unreadable / wrong shape
)


def gain_schedule_status(
    rocket_id: str,
    *,
    catalog_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """Return the per-rocket gain_schedule column entry.

    Reads ``<catalog_root>/<rocket_id>/gain_table.json`` (the J-GS.1.5 sidecar
    written by ``tools/build_gain_schedule.py``) and, if present, the sibling
    ``gain_table_delta.json`` (the future J-GS.4.2 comparison artefact). Returns
    a dict with at minimum ``status`` and ``summary`` — both ALWAYS populated.

    The schema mirrors the sidecar's field names (``mach_count``,
    ``altitude_count``, ``success_count``, ``failure_count``) so the
    GNC_STATUS_MAP.json aggregate stays parity-checked against the sidecar
    contract (Rule #14 — schema parity at the cross-tool boundary).

    Rule #38: every state is explicit. ``not_attempted`` means "no schedule on
    disk yet" (the common case today, 0/38 rockets) — it is NEVER returned as
    a blank string.

    Rule #13: a malformed sidecar is reported as ``corrupt_sidecar`` (never
    swallowed silently as ``not_attempted``).

    Rule #20: this function reads only filesystem state, no wall clock — the
    output is fully deterministic for a given catalog tree.
    """
    root = catalog_root if catalog_root is not None else CATALOG_ROOT
    sidecar = root / rocket_id / "gain_table.json"
    if not sidecar.is_file():
        return {"status": "not_attempted", "summary": "—"}

    try:
        doc = json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "status": "corrupt_sidecar",
            "summary": f"corrupt sidecar ({type(exc).__name__})",
            "error": f"{type(exc).__name__}: {exc}",
        }
    if not isinstance(doc, dict):
        return {
            "status": "corrupt_sidecar",
            "summary": "corrupt sidecar (top-level not an object)",
        }

    mc = doc.get("mach_count")
    ac = doc.get("altitude_count")
    sc = doc.get("success_count")
    fc = doc.get("failure_count")
    controller = doc.get("controller_kind")

    # Tolerate a sidecar missing the counts (older partial writes, hand edits).
    # Reported as corrupt so the operator sees something they can fix.
    if not all(isinstance(x, int) for x in (mc, ac, sc, fc)):
        return {
            "status": "corrupt_sidecar",
            "summary": "corrupt sidecar (missing mach_count/altitude_count/"
                       "success_count/failure_count)",
        }

    total = sc + fc
    if fc == 0 and sc > 0:
        status = "generated"
    elif sc > 0:
        status = "partial_design"
    else:
        status = "all_failed"
    summary = f"{mc}×{ac} grid ({sc}/{total} ok"
    if fc > 0:
        summary += f", {fc} failed"
    summary += ")"
    if controller:
        summary += f" [{controller}]"

    out: Dict[str, Any] = {
        "status": status,
        "summary": summary,
        "controller_kind": controller,
        "mach_count": mc,
        "altitude_count": ac,
        "success_count": sc,
        "failure_count": fc,
    }

    # Optional baseline-vs-scheduled delta (J-GS.4.2 artefact, not yet written).
    # When present the column auto-upgrades from "5×4 grid (20/20 ok) [lqr]"
    # to "5×4 grid (20/20 ok) [lqr] — 35.7→8.2 m [partial→pass]".
    delta_file = root / rocket_id / "gain_table_delta.json"
    if delta_file.is_file():
        try:
            d = json.loads(delta_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            # Corrupt delta does NOT poison a valid schedule — the column still
            # reports the schedule honestly, only the delta annotation is
            # dropped. (Rule #15: localise the failure, do not cascade.)
            d = None
        if isinstance(d, dict):
            prev = d.get("baseline_min_range_m")
            curr = d.get("with_schedule_min_range_m")
            if isinstance(prev, (int, float)) and isinstance(curr, (int, float)) \
                    and math.isfinite(prev) and math.isfinite(curr):
                summary += f" — {prev:.1f}→{curr:.1f} m"
                out["baseline_min_range_m"] = float(prev)
                out["with_schedule_min_range_m"] = float(curr)
                out["delta_m"] = float(curr - prev)
            transition = d.get("verdict_transition")
            if isinstance(transition, str) and transition:
                summary += f" [{transition}]"
                out["verdict_transition"] = transition
            out["summary"] = summary
    return out


# ── status map output ────────────────────────────────────────────────────────
def _load_existing_status_results() -> List[Dict[str, Any]]:
    if not STATUS_JSON.exists():
        return []
    try:
        payload = json.loads(STATUS_JSON.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    rows = payload.get("results")
    if not isinstance(rows, list):
        return []
    return [r for r in rows if isinstance(r, dict) and isinstance(r.get("rocket"), str)]


def write_status_map(results: List[Dict[str, Any]], *, merge_existing: bool = False) -> None:
    by_rocket = {r["rocket"]: r for r in (_load_existing_status_results() if merge_existing else [])}
    by_rocket.update({r["rocket"]: r for r in results})
    # J-GS.4.3 — attach the gain_schedule status to every result BEFORE we
    # serialise the JSON aggregate, so the field appears in GNC_STATUS_MAP.json
    # AND any --out / --merge payload that passes through this writer.
    # In-place mutation is intentional (callers that hold a ref also benefit).
    for r in by_rocket.values():
        r["gain_schedule"] = gain_schedule_status(r["rocket"])
    payload = {
        "generated_by": "tools/gnc_design_campaign.py",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "count": len(by_rocket),
        "results": [by_rocket[k] for k in sorted(by_rocket)],
    }
    STATUS_JSON.write_text(json.dumps(payload, indent=2) + "\n")

    n = len(by_rocket)
    def _count(s: str) -> int:
        return sum(1 for r in by_rocket.values() if r["overall"] == s)
    n_pass, n_partial = _count("pass"), _count("partial")
    n_fail, n_err, n_blocked = _count("fail"), _count("error"), _count("blocked")
    n_air = _count("air_launch_required")
    # archetype rollup
    archs: Dict[str, Dict[str, int]] = {}
    for r in by_rocket.values():
        a = r.get("archetype", "?")
        d = archs.setdefault(a, {"pass": 0, "partial": 0, "fail": 0,
                                 "error": 0, "blocked": 0,
                                 "air_launch_required": 0, "n": 0})
        d[r["overall"]] = d.get(r["overall"], 0) + 1
        d["n"] += 1
    lines = [
        "# GNC_STATUS_MAP.md — per-rocket GNC design+verify status",
        "",
        "> Auto-generated by `tools/gnc_design_campaign.py` "
        "(historical context: `PENDING_PLAN.md::J-GNC` umbrella row). "
        "DO NOT hand-edit — re-run the harness.",
        f"> Generated: {payload['generated_at']}",
        "",
        f"**{n_pass} pass · {n_partial} partial (verified stack + documented "
        f"intercept limit, Rule #38) · {n_fail} fail · {n_air} air-launch-required · "
        f"{n_err} error · {n_blocked} blocked · {n} total**",
        "",
        "Grade key — `overall`:",
        "- ✅ **pass** — flies (C2) + controller passes Jackson §VII (C3) + "
        "physics-compatible (C4) + clean intercept ≤ success_radius (C1).",
        "- 🟡 **partial** — verified stack (C2+C3+C4) + closing intercept within "
        "the partial band; residual = open lateral-homing/gain-scheduling program "
        "(Rule #38, honest limit — not a fake pass).",
        "- 🔴 **fail** — C1 misses widely or a stack criterion (C2/C3/C4) failed.",
        "- ✈️ **air_launch_required** — T/W < 1 (or unpowered glide): cannot "
        "ground-launch vertically; an air-launched cruise/loitering/glide weapon "
        "the ground-launch sim model does not yet represent (Rule #38 honest gap).",
        "- ❌ **error** — run did not complete (backend exception: DARE/quaternion).",
        "- ⛔ **blocked** — in index.json but not a runnable preset (zero-thrust glide).",
        "",
        "## Per-archetype rollup",
        "",
        "| arch | n | ✅ pass | 🟡 partial | 🔴 fail | ✈️ air | ❌ err | ⛔ blk |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for a in sorted(archs):
        d = archs[a]
        lines.append(f"| {a} | {d['n']} | {d['pass']} | {d['partial']} | "
                     f"{d['fail']} | {d['air_launch_required']} | {d['error']} "
                     f"| {d['blocked']} |")
    lines += [
        "",
        "## Per-rocket",
        "",
        # J-GS.4.3 — `gain_schedule` is the new column (Rule #38: every rocket
        # carries an explicit state — `not_attempted` is the common case today).
        "| rocket | arch | overall | C1 | min_range | closed% | C2 | C3 | C4 | controller | gain_schedule |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    emoji = {"pass": "✅", "partial": "🟡", "fail": "🔴", "error": "❌",
             "blocked": "⛔", "air_launch_required": "✈️"}
    for k in sorted(by_rocket):
        r = by_rocket[k]
        # gain_schedule was attached above (in-place) before the JSON serialise;
        # fall back to a fresh read for defence-in-depth if a caller hand-built
        # this list (Rule #15 — never assume mutation succeeded).
        gs = r.get("gain_schedule") or gain_schedule_status(k)
        gs_summary = gs.get("summary") or "—"
        if r["overall"] in ("error", "blocked", "air_launch_required"):
            reason = r.get("note") or str(r.get("error", ""))
            lines.append(f"| {k} | {r.get('archetype','?')} | "
                         f"{emoji[r['overall']]} {r['overall']} | "
                         f"{reason[:46]} | — | — | — | — | — | — | {gs_summary} |")
            continue
        # J-AIR.5.2 (G6) — air-launch GNC verification rows carry C1 only (no
        # ground-launch C2/C3/C4 acceptance gates apply to an air-drop glide).
        if r.get("air_launch"):
            c1 = r.get("C1_intercept") or {}
            mr = c1.get("min_range_m")
            mr_s = f"{mr:.1f} m" if _finite(mr) else "—"
            lines.append(
                f"| {k} | {r['archetype']} | {emoji.get(r['overall'],'?')} {r['overall']} | "
                f"{c1.get('status','?')} | {mr_s} | air-{r.get('air_launch_guidance','?')} "
                f"| ✈️ | — | — | three-loop | {gs_summary} |")
            continue
        c1 = r["C1_intercept"]
        mr = c1.get("min_range_m")
        mr_s = f"{mr:.1f} m" if _finite(mr) else "—"
        cf = c1.get("closed_frac")
        cf_s = f"{cf*100:.1f}%" if _finite(cf) else "—"
        ctrl = (r.get("recommended") or {}).get("control", "?")
        lines.append(
            f"| {k} | {r['archetype']} | {emoji.get(r['overall'],'?')} {r['overall']} | "
            f"{c1['status']} | {mr_s} | {cf_s} | {r['C2_full_flight']['status']} | "
            f"{r['C3_acceptance']['status']} | {r['C4_physics_compat']['status']} | {ctrl} | "
            f"{gs_summary} |")
    lines.append("")
    lines.append("Detail (every metric, request body, honest limits) in "
                 "`GNC_STATUS_MAP.json`. Rule #38: a partial is a verified stack "
                 "with a recorded physical limit, never a fake intercept.")
    lines.append("")
    lines.append("`gain_schedule` column (J-GS.4.3): `—` = not_attempted "
                 "(no `gain_table.json` sidecar yet — the common case today). "
                 "`M×N grid (s/total ok) [controller]` = a J-GS.1.5 schedule "
                 "exists; `partial_design` is honest about per-anchor failures "
                 "(Rule #38). When the J-GS.4.2 baseline-vs-scheduled comparison "
                 "lands the column auto-appends `prev→curr m [verdict_transition]`.")
    lines.append("")
    STATUS_MD.write_text("\n".join(lines))


# ── J-GS.4.1 + J-GS.4.2: per-archetype gain-schedule generation + grading ───
#
# GAIN_SCHEDULING_PLAN.md §3 J-GS.4.1 / J-GS.4.2. For each rocket in
# --gain-schedule-mode, the harness resolves a Mach × altitude grid sized to
# the rocket's archetype (read from rocket_properties.yaml::meta.family —
# Rule #18 derive-don't-declare, NO hand-coded rocket → archetype dict), shells
# the grid through controls_design.design_<controller>_schedule (Rule #23 —
# reuse the J-GS.1.4 batch wrappers, no duplication of the design math), and
# writes the JSON sidecar to web/public/data/rocket_models/<id>/gain_table.json
# (same path tools/build_gain_schedule.py uses — single source of truth).
#
# The acceptance grading leg (J-GS.4.2) is STUBBED today (Rule #38 honest):
# the C++ controller does not yet consume gain_table.json from the catalog —
# the wire-up is staged for J-GS.1.6 (LqrController::set_schedule + ThreeLoop/
# H∞ siblings via gnc_factories.py). Until then the harness:
#   1. generates + writes the schedule (real, functional);
#   2. records anchor counts + per-anchor failures honestly (Rule #38);
#   3. returns a stubbed `with_schedule_acceptance` / `without_schedule_
#      acceptance` pair that the J-GS.1.6 follow-up will swap for a real
#      run_one() invocation (signature already matches — Rule #23 / #24).
# The campaign + verdict comparison framework is built end-to-end; today it
# reports "deferred_consumer: True" instead of fabricating numeric deltas.

# Per-archetype Mach × altitude grids (GAIN_SCHEDULING_PLAN.md §3 J-GS.4.1).
# Keys are descriptive labels (A1_tactical, A2_sam, ...) — NOT the
# GNC_ARCHETYPES.yaml A1..A10 ids (those are the wire-level RECIPE registry
# resolve_recipe consumes; both taxonomies map onto the SAME fleet via
# archetype_for_rocket(rocket_id) which reads meta.family).
ARCHETYPE_GRIDS: Dict[str, Dict[str, List[float]]] = {
    "A1_tactical": {  # tail-controlled AAM/SAM/ATGM, low-mid altitude
        "mach_grid": [0.5, 1.0, 1.5, 2.0, 3.0],
        "altitude_grid_m": [0.0, 5000.0, 10000.0, 20000.0],
    },
    "A2_sam": {  # surface-to-air, medium-high altitude, supersonic
        "mach_grid": [0.5, 1.5, 2.5, 3.5, 4.5],
        "altitude_grid_m": [0.0, 10000.0, 20000.0, 30000.0],
    },
    "A3_srbm": {  # ballistic boost + coast, high altitude
        "mach_grid": [0.5, 1.5, 3.0, 5.0],
        "altitude_grid_m": [0.0, 20000.0, 40000.0, 60000.0],
    },
    "A4_cruise": {  # subsonic cruise / anti-ship, low altitude
        "mach_grid": [0.3, 0.6, 0.9, 1.2],
        "altitude_grid_m": [0.0, 1000.0, 5000.0, 10000.0],
    },
    "A6_hgv": {  # hypersonic glide vehicle
        "mach_grid": [4.0, 6.0, 8.0, 10.0],
        "altitude_grid_m": [20000.0, 40000.0, 60000.0, 80000.0],
    },
    "default": {  # safe coarse grid for anything we don't recognise
        "mach_grid": [0.5, 1.0, 1.5, 2.0],
        "altitude_grid_m": [0.0, 5000.0, 10000.0],
    },
}


# Family → archetype precedence (MORE-SPECIFIC FIRST so a family that combines
# tokens — e.g. `tactical_ballistic_missile` — resolves to the most
# discriminating archetype, A3_srbm here, not the broader A1_tactical bucket).
# Tokens are substring matches against `meta.family.lower()`. Rule #38: every
# rocket either matches one of these or falls back to "default" — never silent
# silent guesswork. Mirrors the catalog families that exist today (see
# `web/public/data/rocket_models/*/rocket_properties.yaml::meta.family`).
_FAMILY_PRECEDENCE: List[Tuple[Tuple[str, ...], str]] = [
    # HGV / hypersonic glide / scramjet — most specific.
    (("hgv", "hypersonic", "glide"), "A6_hgv"),
    # Cruise / anti-ship standoff — low-altitude subsonic regime.
    (("cruise", "anti_ship", "anti-ship"), "A4_cruise"),
    # SRBM / ballistic — catches `tactical_ballistic_missile`,
    # `intercontinental_ballistic_missile`, etc. before the tactical bucket.
    (("srbm", "ballistic"), "A3_srbm"),
    # SAM — surface-to-air long-range, hit-to-kill, area-defence.
    (("sam", "surface_to_air"), "A2_sam"),
    # Tactical / ATGM / AAM — broad bucket caught LAST so the more-specific
    # families above win when a family combines tokens.
    (("tactical", "atgm", "anti_tank", "air_to_air"), "A1_tactical"),
]


def archetype_for_rocket(rocket_id: str) -> str:
    """Map a rocket id → an ARCHETYPE_GRIDS key by reading meta.family.

    Best-effort + Rule #38 honest: returns "default" on any failure (missing
    YAML, missing meta.family, no token match). Does NOT raise — the campaign
    must keep going across the whole fleet (Rule #38 + Rule #13's recovery
    branch: documented fallback, never a silent guess).

    The mapping is precedence-ordered (more specific first) so a family that
    contains multiple tokens (e.g. `tactical_ballistic_missile`) resolves to
    the most-discriminating archetype (A3_srbm, not A1_tactical) — which is
    what the operator means physically.

    Reads from `web/public/data/rocket_models/<id>/rocket_properties.yaml`
    (Rule #18 derive-don't-declare — NO hand-coded rocket → archetype dict;
    adding a new rocket to the catalog automatically classifies it).
    """
    yml = (ROOT / "web" / "public" / "data" / "rocket_models"
           / rocket_id / "rocket_properties.yaml")
    try:
        if not yml.is_file():
            return "default"
        doc = yaml.safe_load(yml.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):  # noqa: BLE001 — Rule #38 fall-back
        return "default"
    family_raw = ((doc.get("meta") or {}).get("family", "") or "")
    family = str(family_raw).lower().strip()
    if not family:
        return "default"
    for tokens, key in _FAMILY_PRECEDENCE:
        if any(tok in family for tok in tokens):
            return key
    return "default"


def _schedule_output_dir(rocket_id: str) -> Path:
    """Default catalog path for the rocket's `gain_table.json` sidecar.

    Reuses the module-level ``CATALOG_ROOT`` constant (defined by J-GS.4.3
    for the status-map reader) — Rule #23 single source of truth: campaign
    writer + status-map reader + standalone CLI + downstream
    ``tools/check_gain_table_*`` gates all walk the EXACT same path.
    """
    return CATALOG_ROOT / rocket_id


# J-GS.1.6 deferred-consumer marker (Rule #38). Set True ONLY after
# LqrController::set_schedule + ThreeLoop/H∞ siblings + gnc_factories.py
# wiring all land — at which point _run_acceptance can swap the stub for a
# real run_one() invocation (signature already matches; the swap is a single
# function body change, Rule #23 / #24 additive).
_HAVE_SCHEDULE_AWARE_FACTORY = False


def _run_acceptance(rocket_id: str, *, gain_schedule: bool = False) -> Dict[str, Any]:
    """Wire-level acceptance grading leg for --gain-schedule-mode.

    Today (J-GS.4.x) this is a documented STUB (Rule #38): the C++ controller
    does not yet consume `gain_table.json` from the catalog — the wire-up is
    staged for J-GS.1.6 (`LqrController::set_schedule` + ThreeLoop/H∞ siblings
    via `gnc_factories.py`). Until then, returning fabricated numeric deltas
    would violate Rule #36 (output provenance) + Rule #38 (consistency ≠
    completeness). Instead we surface `deferred_consumer: True` + a clear
    `reason` so the operator sees the gap explicitly.

    The signature matches the future real implementation so the swap is a
    one-function-body change once J-GS.1.6 lands (Rule #23 / #24 additive —
    callers in `run_with_gain_schedule` don't change).
    """
    return {
        "intercept": "unknown",
        "min_range_m": None,
        "overall_grade": "unknown",
        "deferred_consumer": not _HAVE_SCHEDULE_AWARE_FACTORY,
        "gain_schedule": bool(gain_schedule),
        "reason": (
            "Campaign acceptance runner does not yet consume gain_table from "
            "catalog. Wire-up deferred to J-GS.1.6 (LqrController::set_schedule "
            "+ ThreeLoop/H∞ siblings) + factory integration in "
            "gnc_factories.py. Schedule generation + write are functional; "
            "the verdict comparison stays honest (deferred) until consumption "
            "lands — Rule #38 over fake numeric deltas."
        ),
    }


def run_with_gain_schedule(
    rocket_id: str,
    *,
    controller: str = "lqr",
    compare_vs_baseline: bool = False,
    dry_run: bool = False,
    output_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Generate + (optionally) grade a per-rocket gain schedule.

    Returns a dict with the J-GS.4.1 standard schema (every key present even
    on failure — Rule #14 / Rule #38 honest report). Per-anchor design
    failures (DARE non-convergence, non-physical Mach) are recorded in the
    returned `success_count`/`failure_count` but do NOT abort the schedule
    (Rule #38) — partial schedules still write. Whole-call failures (unknown
    rocket, m13_py missing, invalid grid, unknown controller) are recorded in
    `errors` and the function returns early with `schedule_generated=False`.

    Workflow:
      1. Resolve archetype + grid (`archetype_for_rocket` + `ARCHETYPE_GRIDS`).
      2. Generate the schedule via
         `controls_design.design_<controller>_schedule` (Rule #18 / Rule #23 —
         each anchor re-derived from the rocket's OWN aero CSVs).
      3. Write `gain_table.json` to `<output_dir>` (default: the rocket's
         catalog directory `web/public/data/rocket_models/<id>/`) UNLESS
         `dry_run=True` or `success_count == 0`.
      4. Always call `_run_acceptance(gain_schedule=True)` to populate
         `with_schedule_acceptance` (stubbed today — see Rule #38 note).
         If `compare_vs_baseline=True`, also call
         `_run_acceptance(gain_schedule=False)` for the baseline leg + compute
         the delta + verdict transition.
    """
    # Lazy import: controls_design pulls in m13_py (pybind module). Keeping it
    # local lets the module + pure helpers (archetype_for_rocket, the grid
    # presets) import cleanly in environments without the pybind wheel.
    from m13_py.server import controls_design  # noqa: PLC0415

    archetype = archetype_for_rocket(rocket_id)
    grid = ARCHETYPE_GRIDS.get(archetype, ARCHETYPE_GRIDS["default"])
    result: Dict[str, Any] = {
        "rocket_id": rocket_id,
        "controller": controller,
        "archetype": archetype,
        "mach_grid": list(grid["mach_grid"]),
        "altitude_grid_m": list(grid["altitude_grid_m"]),
        "schedule_generated": False,
        "anchor_count": 0,
        "success_count": 0,
        "failure_count": 0,
        "output_path": None,
        "with_schedule_acceptance": None,
        "without_schedule_acceptance": None,
        "delta_min_range_m": None,
        "delta_relative_pct": None,
        "verdict_transition": None,
        "errors": [],
    }

    # ── Step 1: generate the schedule ───────────────────────────────────────
    try:
        if controller == "lqr":
            schedule = controls_design.design_lqr_schedule(
                rocket_id,
                mach_grid=grid["mach_grid"],
                altitude_grid_m=grid["altitude_grid_m"],
            )
        elif controller == "three-loop":
            schedule = controls_design.design_three_loop_schedule(
                rocket_id,
                mach_grid=grid["mach_grid"],
                altitude_grid_m=grid["altitude_grid_m"],
            )
        elif controller == "h-infinity":
            schedule = controls_design.design_hinf_schedule(
                rocket_id,
                mach_grid=grid["mach_grid"],
                altitude_grid_m=grid["altitude_grid_m"],
            )
        else:
            result["errors"].append(
                f"unsupported controller {controller!r} "
                "(expected one of: lqr, three-loop, h-infinity)"
            )
            return result
    except (KeyError, ValueError, RuntimeError) as exc:  # noqa: BLE001 — Rule #38
        result["errors"].append(
            f"schedule generation failed: {type(exc).__name__}: {exc}"
        )
        return result

    result["schedule_generated"] = True
    result["anchor_count"] = len(schedule.anchors)
    result["success_count"] = int(schedule.success_count)
    result["failure_count"] = int(schedule.failure_count)

    # ── Step 2: write the JSON sidecar to the catalog (unless dry-run) ──────
    # Only write when at least one anchor succeeded (mirrors
    # tools/build_gain_schedule.py: exit code 3 = total failure, no file).
    if (not dry_run) and schedule.success_count > 0:
        out_dir = (Path(output_dir).resolve()
                   if output_dir is not None else _schedule_output_dir(rocket_id))
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            json_path = out_dir / "gain_table.json"
            json_doc = controls_design.schedule_to_json_dict(schedule)
            json_path.write_text(
                json.dumps(json_doc, indent=2) + "\n", encoding="utf-8"
            )
            result["output_path"] = str(json_path)
        except (OSError, ValueError) as exc:  # noqa: BLE001 — Rule #38
            result["errors"].append(
                f"sidecar write failed: {type(exc).__name__}: {exc}"
            )

    # ── Step 3: acceptance grading (J-GS.4.2, stubbed until J-GS.1.6) ───────
    with_schedule = _run_acceptance(rocket_id, gain_schedule=True)
    result["with_schedule_acceptance"] = with_schedule
    if compare_vs_baseline:
        baseline = _run_acceptance(rocket_id, gain_schedule=False)
        result["without_schedule_acceptance"] = baseline
        a = with_schedule.get("min_range_m") if with_schedule else None
        b = baseline.get("min_range_m") if baseline else None
        if _finite(a) and _finite(b):
            # Positive delta = baseline farther = schedule improved (closer).
            delta = float(b) - float(a)
            result["delta_min_range_m"] = delta
            if b != 0:
                result["delta_relative_pct"] = 100.0 * delta / float(b)
        prev = baseline.get("intercept", "unknown") if baseline else "unknown"
        curr = with_schedule.get("intercept", "unknown") if with_schedule else "unknown"
        result["verdict_transition"] = f"{prev}->{curr}"

    return result


def run_gain_schedule_campaign(
    rocket_ids: List[str],
    *,
    controller: str = "lqr",
    compare_vs_baseline: bool = False,
    dry_run: bool = False,
    verbose: bool = True,
) -> List[Dict[str, Any]]:
    """Iterate `rocket_ids` + return per-rocket gain-schedule results.

    Mirrors `run_campaign` but invokes `run_with_gain_schedule` instead of
    `run_one`. Unexpected exceptions are CAUGHT + recorded so a single rocket
    failure cannot abort the fleet sweep (Rule #38). Verbose mode prints a
    per-rocket status line (matches the regular campaign's `run_campaign`
    output format so log scrapers can parse either mode uniformly).
    """
    results: List[Dict[str, Any]] = []
    for i, rid in enumerate(rocket_ids, 1):
        try:
            res = run_with_gain_schedule(
                rid,
                controller=controller,
                compare_vs_baseline=compare_vs_baseline,
                dry_run=dry_run,
            )
        except Exception as exc:  # allow-silent-except: Rule #38 honest report — failure recorded in res dict (schedule_generated=False + errors), surfaced to the caller
            res = {
                "rocket_id": rid,
                "controller": controller,
                "archetype": archetype_for_rocket(rid),
                "schedule_generated": False,
                "anchor_count": 0,
                "success_count": 0,
                "failure_count": 0,
                "output_path": None,
                "with_schedule_acceptance": None,
                "without_schedule_acceptance": None,
                "delta_min_range_m": None,
                "delta_relative_pct": None,
                "verdict_transition": None,
                "errors": [f"{type(exc).__name__}: {exc}"],
            }
        results.append(res)
        if verbose:
            arch = res.get("archetype", "?")
            gen_mark = "OK " if res.get("schedule_generated") else "ERR"
            s_n = res.get("success_count", 0)
            f_n = res.get("failure_count", 0)
            errs = len(res.get("errors") or [])
            print(
                f"  [{i:2}/{len(rocket_ids)}] {rid:34} {arch:12} {gen_mark} "
                f"success={s_n:>2}/fail={f_n:<2} errors={errs}",
                flush=True,
            )
    return results


# ── CLI ──────────────────────────────────────────────────────────────────────
def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="GNC design+verify campaign harness")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--rockets", help="comma-separated rocket ids")
    g.add_argument("--archetype", help="run all rockets of an archetype id (e.g. A1)")
    g.add_argument("--all", action="store_true", help="run every rocket")
    g.add_argument("--merge", help="comma-separated result JSONs to merge into status map")
    ap.add_argument("--quick", action="store_true", help="coarse dt=0.02 (faster)")
    ap.add_argument("--determinism", action="store_true", help="run twice, check C5")
    ap.add_argument("--no-search", action="store_true",
                    help="disable engagement scenario search (use archetype default only)")
    ap.add_argument("--write", action="store_true", help="write GNC_STATUS_MAP.{json,md}")
    ap.add_argument("--out", help="write raw results to this JSON (parallel workers)")
    # J-GS.4.1 + J-GS.4.2 — gain-schedule mode (GAIN_SCHEDULING_PLAN.md §3).
    ap.add_argument(
        "--gain-schedule-mode", action="store_true",
        help="Generate + grade per-rocket gain schedules instead of "
             "single-point gains. Each rocket gets a Mach × altitude grid "
             "sized per its archetype (read from rocket_properties.yaml::"
             "meta.family — Rule #18). Writes gain_table.json into the "
             "rocket's catalog directory.",
    )
    ap.add_argument(
        "--compare-vs-baseline", action="store_true",
        help="(--gain-schedule-mode) Re-run acceptance with AND without the "
             "schedule + report delta min_range_m + verdict transition. "
             "Honest gap (Rule #38): the comparison legs are stubbed today — "
             "real verdict deltas land with J-GS.1.6 (controller integration).",
    )
    ap.add_argument(
        "--gain-schedule-controller", default="lqr",
        choices=["lqr", "three-loop", "h-infinity"],
        help="(--gain-schedule-mode) controller family to design a schedule "
             "for (default: lqr; mirrors tools/build_gain_schedule.py --controller).",
    )
    ap.add_argument(
        "--gain-schedule-dry-run", action="store_true",
        help="(--gain-schedule-mode) generate schedules in-memory only — do "
             "NOT write gain_table.json to the catalog (useful for CI smokes "
             "+ test runs that should not touch the live tree).",
    )
    args = ap.parse_args(argv)

    reg = load_archetypes()

    if args.merge:
        merged: Dict[str, Any] = {}
        for p in args.merge.split(","):
            doc = json.loads(Path(p.strip()).read_text())
            for r in doc.get("results", doc if isinstance(doc, list) else []):
                merged[r["rocket"]] = r
        results = list(merged.values())
        if args.write:
            # A merge input is normally one shard of a larger campaign.  Keep
            # every already-published rocket that is not present in this shard;
            # replacing the aggregate here silently erased unrelated catalog
            # provenance after a targeted rerun.
            write_status_map(results, merge_existing=True)
        print(f"merged {len(results)} rockets from {args.merge}")
        return 0

    if args.all:
        rocket_ids = list(reg["rockets"].keys())
    elif args.archetype:
        rocket_ids = [k for k, v in reg["rockets"].items()
                      if v["archetype"] == args.archetype]
    elif args.rockets:
        rocket_ids = [s.strip() for s in args.rockets.split(",") if s.strip()]
    else:
        ap.error("one of --rockets / --archetype / --all / --merge is required")
        return 2

    # ── J-GS.4.1 + J-GS.4.2: gain-schedule mode diverges here ───────────────
    if args.gain_schedule_mode:
        print(
            f"gain-schedule campaign: {len(rocket_ids)} rocket(s) "
            f"controller={args.gain_schedule_controller} "
            f"{'[compare-vs-baseline] ' if args.compare_vs_baseline else ''}"
            f"{'[dry-run] ' if args.gain_schedule_dry_run else ''}",
            flush=True,
        )
        gs_results = run_gain_schedule_campaign(
            rocket_ids,
            controller=args.gain_schedule_controller,
            compare_vs_baseline=args.compare_vs_baseline,
            dry_run=args.gain_schedule_dry_run,
        )
        n_gen = sum(1 for r in gs_results if r.get("schedule_generated"))
        total_anchors = sum(r.get("anchor_count", 0) for r in gs_results)
        total_ok = sum(r.get("success_count", 0) for r in gs_results)
        total_fail = sum(r.get("failure_count", 0) for r in gs_results)
        print(
            f"\n{n_gen}/{len(gs_results)} schedules generated "
            f"({total_ok}/{total_anchors} anchors succeeded, {total_fail} failed)",
            flush=True,
        )
        if args.out:
            Path(args.out).write_text(json.dumps(
                {
                    "mode": "gain-schedule",
                    "controller": args.gain_schedule_controller,
                    "compare_vs_baseline": bool(args.compare_vs_baseline),
                    "dry_run": bool(args.gain_schedule_dry_run),
                    "gain_schedule_results": gs_results,
                    "generated_at": time.strftime(
                        "%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                },
                indent=2) + "\n")
            print(f"wrote {args.out}")
        return 0

    print(f"campaign: {len(rocket_ids)} rocket(s) "
          f"{'[quick] ' if args.quick else ''}"
          f"{'[determinism] ' if args.determinism else ''}"
          f"{'[no-search] ' if args.no_search else '[search] '}", flush=True)
    results = run_campaign(rocket_ids, quick=args.quick, determinism=args.determinism,
                           search=not args.no_search)

    n_pass = sum(1 for r in results if r["overall"] == "pass")
    print(f"\n{n_pass}/{len(results)} pass", flush=True)

    if args.out:
        Path(args.out).write_text(json.dumps(
            {"results": results, "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())},
            indent=2) + "\n")
        print(f"wrote {args.out}")
    if args.write:
        write_status_map(results, merge_existing=not args.all)
        print(f"wrote {STATUS_JSON} + {STATUS_MD}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
