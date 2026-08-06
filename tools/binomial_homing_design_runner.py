#!/usr/bin/env python3
"""Binomial homing-loop design analysis runner (Rule #10 consumer surface).

Prints the preliminary-design miss-distance curves + tables that the fifth-order
binomial PN homing-loop design tools compute:

  * step / ramp / parabolic normalized miss vs normalized flight time,
  * the optimal target evasive-maneuver induced-miss coefficient per N',
  * the acceleration-saturation miss vs the n_CLIM/n_T ratio,
  * the radome-slope + turning-rate-T_a parasitic miss / stability,
  * the practical evasive (barrel-roll / Vertical-S) induced miss.

These are design_only analysis tools (Rule #6 — never fly). The numerics are
anchored to the reference's published figures + worked examples
(core_cpp/tests/test_binomial_homing_{adjoint,engagement}.cpp).

Usage:
    python tools/binomial_homing_design_runner.py
    python tools/binomial_homing_design_runner.py --nav-ratio 4
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "py_glue"))

import m13_py  # noqa: E402

D = m13_py.design


def design_curves(nav_ratio: int) -> None:
    cfg = D.BinomialAdjointConfig()
    cfg.nav_ratio = nav_ratio
    samples = D.run_binomial_adjoint(cfg)
    print(f"\n# Normalized miss design curves (N'={nav_ratio}, order-5 binomial)")
    print(f"{'tF/T':>6} {'step':>10} {'ramp':>10} {'parabolic':>12}")
    for s in samples:
        # Print at integer normalized flight times (tF/T = 1, 2, ... , 10).
        nft = s.normalized_flight_time
        if nft >= 0.9 and abs(nft - round(nft)) < 0.05:
            print(f"{round(nft):6d} {s.step_miss:10.3f} "
                  f"{s.ramp_miss:10.3f} {s.parabolic_miss:12.3f}")


def optimal_evasive() -> None:
    print("\n# Optimal evasive-maneuver induced miss coefficient (Miss = C·T²·n_T)")
    for n in (3, 4, 5):
        print(f"  N'={n}: C = {D.optimal_evasive_miss(n):.1f}")


def saturation() -> None:
    print("\n# Acceleration-saturation miss (N'=3, T=0.5s, tF=2.5s, 4g target)")
    for glim_label, glim in (("unlimited", 0.0), ("20g", 20.0), ("16g", 16.0),
                             ("12g", 12.0), ("8g", 8.0)):
        c = D.EngagementConfig()
        c.nav_ratio = 3
        c.tau_s = 0.5
        c.maneuver.amplitude_g = 4.0
        c.accel_limit_g = glim
        print(f"  n_CLIM={glim_label:>9}: miss = {abs(D.engagement_miss(2.5, c)):7.2f} ft")


def parasitics() -> None:
    print("\n# Radome (R=-0.01) + turning-rate T_a parasitic miss (N'=3, T=0.5s)")
    for ta in (0.0, 5.0, 10.0):
        c = D.EngagementConfig()
        c.nav_ratio = 3
        c.tau_s = 0.5
        c.radome_slope = -0.01
        c.turning_rate_tau_s = ta
        late = abs(D.engagement_miss(10.0, c))
        verdict = "UNSTABLE (grows)" if late > 12.0 else "stable (decays)"
        print(f"  T_a={ta:4.1f}s: |miss(10s)| = {late:6.2f} ft  -> {verdict}")
    ta_tvc = D.turning_rate_time_constant_tvc(1.0, 20000.0, 57.3, 32.2)
    print(f"  TVC T_a (V_M=20000 ft/s, T/W=57.3) = {ta_tvc:.2f} s")


def evasive() -> None:
    print("\n# Practical evasive maneuvers (N'=3, T=0.5s, 4g, omega=1 rad/s)")
    for label, kind in (("barrel-roll", D.ManeuverKind.BarrelRoll),
                        ("vertical-S", D.ManeuverKind.VerticalS)):
        peak = 0.0
        tf = 0.3
        while tf <= 10.0:
            c = D.EngagementConfig()
            c.nav_ratio = 3
            c.tau_s = 0.5
            c.maneuver.kind = kind
            c.maneuver.amplitude_g = 4.0
            peak = max(peak, abs(D.engagement_miss(tf, c)))
            tf += 0.1
        print(f"  {label:11s}: peak |miss| = {peak:6.2f} ft")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--nav-ratio", type=int, default=3,
                   help="effective navigation ratio for the design curves")
    args = p.parse_args()
    design_curves(args.nav_ratio)
    optimal_evasive()
    saturation()
    parasitics()
    evasive()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
