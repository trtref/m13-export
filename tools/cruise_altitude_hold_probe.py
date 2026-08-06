#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-CAH.0.1 — cruise altitude-hold probe (Rule #38 verify-first).

J-CAH Phase 0 (historical context: PENDING_PLAN.md::J-CAH closure row).
Classifies the lrasm level-cruise SINK into the hypotheses H1-H5 with NUMBERS,
before a single line of control
code is written. This is a measurement tool, not a test.

Per cruise-window tick it measures three angles of attack and compares them:

  - alpha ACHIEVED  : from quat + vel_ned, using the SAME body-axis convention
                      as aerodynamics.cpp (alpha = atan2(v_body_z, v_body_x),
                      v_body = R^T v_ned, scalar-first quaternion).
  - alpha COMMANDED : replicate the CruiseGuidance altitude-hold law
                      (trim + k_alt*alt_err - k_vz*vz_down), clamped to
                      [-max_alpha, +max_alpha] — what the law ASKS for.
  - alpha REQUIRED  : analytic m*g / (q * S_ref * CN_alpha) for lift = weight,
                      reusing the wing_lift_probe CN_alpha (body+fins+wing).

plus fin saturation %, altitude drift / sink rate, and the available linear
lift at alpha=max versus the weight.

Verdict maps the gap to the plan's hypotheses:

  H1  commanded  <  required           -> altitude loop gains too weak (Phase A)
  H2  fins saturated OR achieved<<cmd  -> autopilot tracking / saturation (B)
  H4  required    >  max_alpha (stall) -> airframe lift insufficient (Tier B, D)
  H5  cruise band absent (reach~=rel)  -> mission envelope (no level segment)

H3 (command-type conflict) is settled by code inspection: CruiseGuidance emits
BOTH a quat_cmd AND an accel_cmd each tick (guidance.cpp), so an accel autopilot
(three-loop, the crash-free default) always receives a vertical-lift demand.

Usage:
    PYTHONPATH=py_glue python3 tools/cruise_altitude_hold_probe.py [--rocket lrasm_lite] [--json]
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "py_glue"))

from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server.app import app  # noqa: E402

# Reuse the wing-lift probe's analytic CN_alpha + atmosphere (Rule #23).
import wing_lift_probe as wlp  # noqa: E402

G0 = 9.80665

# F107-WR-105 turbofan (AGM-158C LRASM sustainer) — identical to the
# autothrottle probe so speed is HELD and the residual is purely vertical.
_TURBOFAN = {
    "kind": "turbofan",
    "propellant_mass_kg": 300.0,
    "airbreathing": {
        "name": "F107_WR_105",
        "max_thrust_n": 6220.0,
        "idle_throttle": 0.05,
        "ram_max": 1.6,
    },
}

# CruiseConfig defaults the altitude-hold law uses today (guidance.hpp).
_K_ALT = 0.002        # rad alpha per metre of altitude error
_K_VZ = 0.02          # rad alpha per m/s of descent rate
_ALPHA_TRIM_DEG = 3.0
_MAX_ALPHA_DEG = 15.0
# Mechanical fin-deflection ceiling (PHYSICAL_ENVELOPE fin_deflection_rad ~0.5).
_FIN_MAX_RAD = 0.5
_SAT_FRAC = 0.95      # |fin| >= 0.95*max counts as "saturated"


def _alpha_achieved_deg(quat: list[float], vel_ned: list[float]) -> float:
    """Angle of attack (deg) from the body quaternion + NED velocity.

    Mirrors aerodynamics.cpp: v_body = R^T v_ned, alpha = atan2(vb_z, vb_x),
    with R the body->NED matrix of a scalar-first [w,x,y,z] quaternion.
    """
    if len(quat) != 4 or len(vel_ned) < 3:
        return float("nan")
    w, x, y, z = quat
    n, e, d = vel_ned[0], vel_ned[1], vel_ned[2]
    # R (body->NED) rows:
    r00 = 1.0 - 2.0 * (y * y + z * z)
    r01 = 2.0 * (x * y - w * z)
    r02 = 2.0 * (x * z + w * y)
    r10 = 2.0 * (x * y + w * z)
    r11 = 1.0 - 2.0 * (x * x + z * z)
    r12 = 2.0 * (y * z - w * x)
    r20 = 2.0 * (x * z - w * y)
    r21 = 2.0 * (y * z + w * x)
    r22 = 1.0 - 2.0 * (x * x + y * y)
    # v_body = R^T v_ned:
    vbx = r00 * n + r10 * e + r20 * d
    vby = r01 * n + r11 * e + r21 * d  # noqa: F841 (kept for clarity)
    vbz = r02 * n + r12 * e + r22 * d
    if not (math.isfinite(vbx) and math.isfinite(vbz)):
        return float("nan")
    return math.degrees(math.atan2(vbz, vbx))


def _run(client: TestClient, rocket: str) -> dict:
    body: dict = {
        "preset": rocket,
        "dt": 0.02,
        "duration": 120.0,
        "launch_mode": {
            "mode": "air",
            "carrier_altitude_m": 8000.0,
            "carrier_speed_mps": 220.0,
            "carrier_pitch_deg": 0.0,
        },
        "navigation_backend": "truth",
        "control_backend": "three-loop",
        "allocation_backend": "fins",
        "guidance_per_phase": {"coast": "cruise", "terminal": "pn"},
        "target_pose": {"position_ned": [120000.0, 0.0, -50.0]},
        "success_radius_m": 300.0,
        "stop_on_ground_impact": True,
        "history_min_dt": 0.2,
        "propulsion_override": _TURBOFAN,
        # Speed held so the residual is purely vertical (autothrottle plan = done).
        "autothrottle": {"enabled": True, "target_mach": 0.80, "kp": 3.0, "ki": 1.0},
    }
    r = client.post("/api/runs", json=body)
    if r.status_code != 200:
        return {"error": f"HTTP {r.status_code}: {r.text[:300]}"}
    return r.json()


def _analyse(d: dict, cn_alpha: float, s_ref: float) -> dict:
    hist = d.get("history") or []
    if len(hist) < 4:
        return {"error": "no history"}

    peak_thrust = max(float(s.get("thrust", 0.0)) for s in hist)
    # Cruise window: post-boost (thrust dropped below 90 % of peak) onward.
    start = next(
        (i for i, s in enumerate(hist)
         if float(s.get("thrust", 0.0)) < 0.9 * peak_thrust),
        len(hist) // 2,
    )
    window = hist[start:]
    if len(window) < 3:
        window = hist[len(hist) // 2:]

    # Hold altitude = altitude at the first cruise-window sample (the law's
    # capture-on-first-call). lrasm is dropped at 8 km and never climbs, so the
    # captured hold altitude is the cruise-entry altitude.
    alt_hold = float(window[0].get("altitude", 0.0))
    max_alpha_rad = math.radians(_MAX_ALPHA_DEG)
    trim_rad = math.radians(_ALPHA_TRIM_DEG)

    a_cmd, a_ach, a_req, sinks, sats = [], [], [], [], []
    alts, fins_abs_deg, gammas, phases = [], [], [], []
    for s in window:
        vel = s.get("vel_ned") or [0.0, 0.0, 0.0]
        alt = float(s.get("altitude", 0.0))
        q = float(s.get("dynamic_pressure", 0.0))
        mass = float(s.get("mass", 0.0))
        vz_down = float(vel[2])
        alt_err = alt_hold - alt
        alts.append(alt)
        sinks.append(vz_down)
        phases.append(int(s.get("flight_phase", -1)))
        v_horiz = math.hypot(vel[0], vel[1])
        gammas.append(math.degrees(math.atan2(-vz_down, max(v_horiz, 1e-6))))
        _fins = s.get("fin_deflections") or []
        if _fins:
            fins_abs_deg.append(math.degrees(max(abs(f) for f in _fins)))

        # alpha COMMANDED (replicate CruiseGuidance level-cruise law).
        cmd = trim_rad + _K_ALT * alt_err - _K_VZ * vz_down
        cmd = max(-max_alpha_rad, min(max_alpha_rad, cmd))
        a_cmd.append(math.degrees(cmd))

        # alpha ACHIEVED (quat + vel).
        a_ach.append(_alpha_achieved_deg(s.get("quat") or [], vel))

        # alpha REQUIRED (lift = weight) at this tick's q + mass.
        if q * s_ref * cn_alpha > 0.0 and mass > 0.0:
            a_req.append(math.degrees(mass * G0 / (q * s_ref * cn_alpha)))

    def _mean(xs):
        xs = [x for x in xs if math.isfinite(x)]
        return sum(xs) / len(xs) if xs else float("nan")

    # Fin saturation: auto-detect the mechanical limit as the max deflection the
    # actuator actually reaches (the fins pin AT the limit), then count ticks at
    # >= 95% of it. Avoids a hardcoded limit that mislabels a pinned fin as free.
    fin_limit_deg = max(fins_abs_deg) if fins_abs_deg else float("nan")
    if fins_abs_deg and math.isfinite(fin_limit_deg) and fin_limit_deg > 2.0:
        sats = [1.0 if f >= _SAT_FRAC * fin_limit_deg else 0.0 for f in fins_abs_deg]

    fp = hist[-1]["pos_ned"]
    return {
        "alt_hold_m": alt_hold,
        "alpha_cmd_deg": _mean(a_cmd),
        "alpha_cmd_max_deg": max((x for x in a_cmd if math.isfinite(x)), default=float("nan")),
        "alpha_achieved_deg": _mean(a_ach),
        "alpha_required_deg": _mean(a_req),
        "fin_saturation_pct": _mean(sats) * 100.0 if sats else float("nan"),
        "fin_limit_deg": fin_limit_deg,
        "mean_abs_fin_deg": _mean(fins_abs_deg) if fins_abs_deg else float("nan"),
        "max_abs_fin_deg": max(fins_abs_deg) if fins_abs_deg else float("nan"),
        "mean_gamma_deg": _mean(gammas),
        "flight_phases": sorted(set(phases)),
        "altitude_drift_m": (max(alts) - min(alts)) if alts else float("nan"),
        "mean_sink_mps": _mean(sinks),
        "cruise_entry_alt_m": alt_hold,
        "final_alt_m": -fp[2],
        "altitude_lost_m": alt_hold - (-fp[2]),
        "downrange_m": math.hypot(fp[0], fp[1]),
        "final_time_s": float(d.get("final_time") or 0.0),
        "samples": len(hist),
        "cruise_samples": len(window),
    }


def _classify(a: dict, cn_alpha: float, s_ref: float, m_glow: float) -> list[str]:
    """Map the measured gap to H1-H5 (the decisive Phase-0 output)."""
    out = []
    req = a.get("alpha_required_deg", float("nan"))
    cmd = a.get("alpha_cmd_deg", float("nan"))
    ach = a.get("alpha_achieved_deg", float("nan"))
    sat = a.get("fin_saturation_pct", float("nan"))

    # If the vehicle HOLDS its altitude it is already cruising level — the lift
    # is being made (e.g. by a fixed-incidence wing carrying the weight at low
    # body alpha), so the "achieved body alpha vs required" comparison below is
    # moot (it assumes ALL lift comes from body alpha, ignoring wing incidence).
    if a.get("altitude_lost_m", 1e9) < 100.0:
        return [f"H0 OK: level cruise HOLDS — only {a.get('altitude_lost_m', 0.0):.0f} m "
                f"lost over the cruise window (mean sink {a.get('mean_sink_mps', 0.0):.1f} "
                f"m/s, gamma {a.get('mean_gamma_deg', 0.0):.1f} deg). The wing lift "
                f"carries the weight — no control/aero gap."]

    if math.isfinite(req) and req > _MAX_ALPHA_DEG:
        out.append(f"H4 AERO: required alpha {req:.1f} deg > max {_MAX_ALPHA_DEG:.0f} deg "
                   f"-> airframe CANNOT make weight even at stall. Tier B (Phase D).")
    if math.isfinite(req) and math.isfinite(cmd) and cmd + 0.5 < req:
        out.append(f"H1 GAINS: commanded alpha {cmd:.1f} deg < required {req:.1f} deg "
                   f"-> altitude loop never asks for enough lift (Phase A).")
    flim = a.get("fin_limit_deg", float("nan"))
    if math.isfinite(sat) and sat > 50.0 and math.isfinite(ach) and math.isfinite(req) and ach + 0.5 < req:
        out.append(f"H2 AUTHORITY: fins pinned at the {flim:.0f} deg limit "
                   f"{sat:.0f}% of ticks yet achieved alpha {ach:.1f} deg < required "
                   f"{req:.1f} deg -> max fin power CANNOT trim the airframe to the "
                   f"cruise alpha (too statically stable for its fins). Phase B = "
                   f"control authority / static margin, NOT loop gains.")
    elif math.isfinite(sat) and sat > 20.0:
        out.append(f"H2 SAT: fins saturated {sat:.0f}% of cruise ticks "
                   f"-> autopilot at its authority limit (Phase B).")
    elif (math.isfinite(ach) and math.isfinite(cmd)
            and abs(ach - cmd) > 2.0 and (not math.isfinite(sat) or sat <= 20.0)):
        out.append(f"H2/H3 TRACK: achieved alpha {ach:.1f} deg vs commanded "
                   f"{cmd:.1f} deg -> autopilot under-tracks the demand (Phase B).")
    if (math.isfinite(ach) and math.isfinite(req)
            and ach + 0.5 >= req and a.get("altitude_lost_m", 0.0) > 500.0):
        out.append(f"H4 AERO-FIDELITY: achieved alpha {ach:.1f} deg ~ required "
                   f"{req:.1f} deg yet still sinks -> measured lift < analytic "
                   f"(synthetic-aero residual, Tier B).")
    if a.get("altitude_lost_m", 0.0) < 100.0:
        out.append("H0 OK: level cruise already holds (< 100 m lost) — no gap.")
    if not out:
        out.append("UNCLASSIFIED: see the numbers above (no single hypothesis dominates).")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="Cruise altitude-hold Phase-0 probe")
    ap.add_argument("--rocket", default="lrasm_lite")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    # Analytic airframe constants (reuse wing_lift_probe).
    wp = wlp.probe(args.rocket)
    cn_alpha = float(wp["cn_alpha_total_per_rad"])
    s_ref = float(wp["s_ref_m2"])
    m_glow = float(wp["mass_glow_kg"])

    client = TestClient(app)
    d = _run(client, args.rocket)
    if "error" in d:
        print(f"PROBE ERROR: {d['error']}", file=sys.stderr)
        return 1
    a = _analyse(d, cn_alpha, s_ref)
    if "error" in a:
        print(f"PROBE ERROR: {a['error']}", file=sys.stderr)
        return 1

    verdict = _classify(a, cn_alpha, s_ref, m_glow)

    if args.json:
        print(json.dumps({"rocket": args.rocket, "airframe": wp,
                          "measured": a, "verdict": verdict},
                         indent=2, ensure_ascii=False))
        return 0

    print("=" * 74)
    print(f"J-CAH.0.1 cruise altitude-hold probe — {args.rocket} air-launched")
    print(f"  carrier 8 km / 220 m/s · target 120 km · cruise Mach 0.80 (held)")
    print(f"  airframe: GLOW {m_glow:.0f} kg · S_ref {s_ref:.3f} m² · "
          f"CN_alpha {cn_alpha:.3f}/rad (body+fins+wing)")
    print("=" * 74)
    print(f"  cruise entry altitude : {a['cruise_entry_alt_m']:.0f} m")
    print(f"  final altitude        : {a['final_alt_m']:.0f} m")
    print(f"  ALTITUDE LOST         : {a['altitude_lost_m']:.0f} m   "
          f"(drift {a['altitude_drift_m']:.0f} m, mean sink {a['mean_sink_mps']:.1f} m/s)")
    print(f"  downrange / time      : {a['downrange_m']/1000:.1f} km / {a['final_time_s']:.0f} s")
    print("-" * 74)
    print("  ANGLE OF ATTACK (deg)            the decisive three-way comparison")
    print(f"    required (lift=weight): {a['alpha_required_deg']:.2f}")
    print(f"    commanded (the law)   : {a['alpha_cmd_deg']:.2f}  (peak {a['alpha_cmd_max_deg']:.2f})")
    print(f"    achieved  (quat+vel)  : {a['alpha_achieved_deg']:.2f}")
    print(f"  fin saturation          : {a['fin_saturation_pct']:.0f}% of cruise ticks")
    print(f"  fin deflection (actual) : mean {a['mean_abs_fin_deg']:.2f} deg  "
          f"peak {a['max_abs_fin_deg']:.2f} deg")
    print(f"  flight-path angle gamma : {a['mean_gamma_deg']:.1f} deg (mean, +up)")
    print(f"  flight phases in window : {a['flight_phases']}")
    print("-" * 74)
    print("VERDICT (Rule #38 — classify before coding):")
    for line in verdict:
        print(f"  • {line}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
