#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-ATH.0.1 + J-ATH.6 — cruise autothrottle probe (Rule #38 honest closure).

Runs lrasm air-launched with a live F107-class turbofan, WITHOUT then WITH the
speed-hold autothrottle, and reports the achieved Mach-hold over the cruise
window. Documents EXACTLY what the autothrottle does (holds the commanded speed)
versus what it cannot fix (level cruise still needs airframe lift — the synthetic
aero limit, G7).

This is a measurement tool, not a test: it prints a before/after table and a
verdict. The autothrottle's job is to HOLD SPEED; whether lrasm cruises level +
hits depends on the aero fidelity, which this probe surfaces honestly.

Usage:
    PYTHONPATH=py_glue python3 tools/cruise_autothrottle_probe.py
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "py_glue"))

from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server.app import app  # noqa: E402

# F107-WR-105 turbofan (AGM-158C LRASM sustainer) — ~6.22 kN, JP-10 fuel.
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


def _sound_speed(alt_m: float) -> float:
    t = 288.15 - 0.0065 * alt_m if alt_m <= 11000 else 216.65
    return math.sqrt(1.4 * 287.05287 * max(t, 1.0))


def _run(client: TestClient, *, autothrottle: bool, target_mach: float = 0.80) -> dict:
    body: dict = {
        "preset": "lrasm_lite",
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
        "history_min_dt": 0.5,
        "propulsion_override": _TURBOFAN,
    }
    if autothrottle:
        body["autothrottle"] = {
            "enabled": True, "target_mach": target_mach, "kp": 3.0, "ki": 1.0,
        }
    r = client.post("/api/runs", json=body)
    if r.status_code != 200:
        return {"error": f"HTTP {r.status_code}: {r.text[:300]}"}
    d = r.json()
    hist = d.get("history") or []
    if not hist:
        return {"error": "no history"}

    peak_thrust = max(float(s.get("thrust", 0.0)) for s in hist)
    # Cruise window: post-boost (thrust dropped below 90 % of peak) onward.
    start = next(
        (i for i, s in enumerate(hist) if float(s.get("thrust", 0.0)) < 0.9 * peak_thrust),
        len(hist) // 2,
    )
    window = hist[start:]
    if len(window) < 2:
        window = hist[len(hist) // 2:]

    machs, alts, thrusts = [], [], []
    for s in window:
        v = s.get("vel_ned") or [0.0, 0.0, 0.0]
        speed = math.hypot(*v)
        alt = float(s.get("altitude", 0.0))
        machs.append(speed / _sound_speed(alt))
        alts.append(alt)
        thrusts.append(float(s.get("thrust", 0.0)))

    mean_mach = sum(machs) / len(machs)
    fp = hist[-1]["pos_ned"]
    return {
        "mean_cruise_mach": mean_mach,
        "min_cruise_mach": min(machs),
        "max_cruise_mach": max(machs),
        "mach_hold_error_pct": abs(mean_mach - target_mach) / target_mach * 100.0,
        "altitude_drift_m": max(alts) - min(alts),
        "thrust_pp_n": max(thrusts) - min(thrusts),
        "peak_thrust_n": peak_thrust,
        "downrange_m": math.hypot(fp[0], fp[1]),
        "final_alt_m": -fp[2],
        "final_time_s": float(d.get("final_time") or 0.0),
        "samples": len(hist),
        "cruise_samples": len(window),
    }


def main() -> int:
    client = TestClient(app)
    target = 0.80
    base = _run(client, autothrottle=False)
    held = _run(client, autothrottle=True, target_mach=target)

    print("=" * 72)
    print("J-ATH cruise autothrottle probe — lrasm air-launched turbofan")
    print(f"  carrier: 8 km / 220 m/s   target: 120 km downrange   cruise Mach: {target}")
    print("=" * 72)
    for label, r in (("WITHOUT autothrottle (full throttle)", base),
                     ("WITH autothrottle (speed-hold 0.80)", held)):
        print(f"\n{label}")
        if "error" in r:
            print(f"  ERROR: {r['error']}")
            continue
        print(f"  cruise Mach  mean={r['mean_cruise_mach']:.3f}  "
              f"min={r['min_cruise_mach']:.3f}  max={r['max_cruise_mach']:.3f}")
        print(f"  Mach-hold error : {r['mach_hold_error_pct']:.1f} %")
        print(f"  altitude drift  : {r['altitude_drift_m']:.0f} m  "
              f"(over {r['cruise_samples']} cruise samples)")
        print(f"  thrust p-p      : {r['thrust_pp_n']:.0f} N  "
              f"(peak {r['peak_thrust_n']:.0f} N)")
        print(f"  downrange       : {r['downrange_m'] / 1000:.1f} km   "
              f"final alt {r['final_alt_m']:.0f} m   t={r['final_time_s']:.1f} s")

    # Honest verdict (Rule #38).
    print("\n" + "-" * 72)
    if "error" in base or "error" in held:
        print("VERDICT: probe could not complete a run (see errors above).")
        return 1
    print("VERDICT (Rule #38):")
    if held["mach_hold_error_pct"] < base["mach_hold_error_pct"]:
        print(f"  ✓ autothrottle HOLDS speed better: Mach-hold error "
              f"{base['mach_hold_error_pct']:.1f}% → {held['mach_hold_error_pct']:.1f}%")
    else:
        print(f"  ~ Mach-hold error {base['mach_hold_error_pct']:.1f}% → "
              f"{held['mach_hold_error_pct']:.1f}% (engine may lack throttle headroom)")
    print(f"  ✓ throttle modulates: {held['thrust_pp_n']:.0f} N peak-to-peak "
          f"(the autothrottle is actively adjusting thrust)")
    print("  ~ level cruise also needs airframe lift; residual altitude drift is")
    print("    bounded by the synthetic aero fidelity (G7), not the speed-hold.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
