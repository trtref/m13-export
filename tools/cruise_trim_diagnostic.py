#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-CAH.FIX.0 — cruise trim-physics diagnostic (verify-first, Rule #38).

Computes, from the REAL lrasm aero data + the C++ wing estimator, the level-
cruise trim physics — to choose the HONEST fix before touching any model:

  - body+tail Cm_alpha (static stiffness) + Cm_delta (fin authority) from the CSVs
  - wing CN_alpha + wing x_cp (from m13_py.design.wing_contribution)
  - the wing's pitch-moment contribution about the CG (the MISSING ΔCM)
  - the trim alpha the fins can reach at delta=15deg, body-only vs body+wing-moment
  - whether wing INCIDENCE produces lift at alpha_body=0 (the cruise lever)

The question it answers: can lrasm be made to cruise level by (a) a consistent
wing moment, (b) wing incidence, (c) more fin authority, or (d) lower static
margin — and which is physically honest (real cruise missiles mount the wing at
incidence + size the tail to trim it).

Usage:  PYTHONPATH=py_glue python3 tools/cruise_trim_diagnostic.py
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "py_glue"))
import m13_py  # noqa: E402
from m13_py.csv_table import read_csv_path  # noqa: E402

D = m13_py.design
ROCK = Path("web/public/data/rocket_models/lrasm_lite")

# Geometry / mass (from rocket_properties.yaml).
MACH = 0.80
D_REF = 0.55
S_REF = 0.2376
M_GLOW = 1000.0
G0 = 9.80665
CG_DRY = 2.1
CG_FULL = (700.0 * 2.1 + 300.0 * 2.5) / 1000.0  # 2.22 m
ALT_M = 8000.0


def _atmo(alt):
    if hasattr(D, "atmo_density"):
        return float(D.atmo_density(alt)), float(D.speed_of_sound(alt))
    t = 288.15 - 0.0065 * alt
    p = 101325.0 * (t / 288.15) ** 5.2561
    return p / (287.05 * t), math.sqrt(1.4 * 287.05 * t)


def _slope_from_csv(path, xcol, ycol, machcol=0, mach=MACH, xmax=10.0):
    """Least-squares slope (per rad) of ycol vs xcol(deg) at the nearest Mach."""
    rows = []
    table = read_csv_path(path)
    for record in table.rows:
        p = record.cells
        try:
            rows.append(tuple(float(p[i]) for i in range(max(xcol, ycol, machcol) + 1)))
        except (ValueError, IndexError):
            continue
    machs = sorted({r[machcol] for r in rows})
    mpick = min(machs, key=lambda mm: abs(mm - mach))
    s = [(r[xcol], r[ycol]) for r in rows if r[machcol] == mpick and 0.0 < r[xcol] <= xmax]
    num = sum(math.radians(x) * y for x, y in s)
    den = sum(math.radians(x) ** 2 for x, y in s)
    return (num / den if den else 0.0), mpick


def _wing_from_catalog():
    """Build the WingSetGeom from the lrasm catalog YAML (picks up the J-CAH.FIX
    position + incidence)."""
    import yaml  # local import; only needed here
    props = yaml.safe_load((ROCK / "rocket_properties.yaml").read_text())
    ws = (props.get("geometry") or {}).get("wing_set") or {}
    g = D.WingSetGeom()
    g.count = int(ws.get("count", 2))
    g.root_chord_m = float(ws.get("root_chord_m", 0.0))
    g.tip_chord_m = float(ws.get("tip_chord_m", 0.0))
    g.span_m = float(ws.get("span_m", 0.0))
    g.sweep_deg = float(ws.get("sweep_deg", 0.0))
    g.position_from_nose_m = float(ws.get("position_from_nose_m", 0.0))
    g.incidence_deg = float(ws.get("incidence_deg", 0.0))
    return g


def _sweep(cn_a_body, cm_a_body, cmd15):
    """Per-altitude cruise feasibility with the catalog wing (incl. incidence)."""
    wg = _wing_from_catalog()
    wc = D.wing_contribution(wg, MACH, D_REF)
    cn_a_wing = wc.CN_alpha_per_rad
    x_cp = wc.x_cp_m_from_nose
    cn_a_total = cn_a_body + cn_a_wing
    cm_a_wing = cn_a_wing * (CG_FULL - x_cp) / D_REF
    cm_a_total = cm_a_body + cm_a_wing
    inc = wg.incidence_deg
    print(f"  catalog wing: pos={wg.position_from_nose_m:.2f}m  incidence={inc:.1f}deg  "
          f"x_cp={x_cp:.3f}m vs CG_full={CG_FULL:.3f}m")
    print(f"  CN_alpha total={cn_a_total:.2f}/rad   Cm_alpha total={cm_a_total:+.3f}/rad  "
          f"({'STABLE' if cm_a_total < 0 else 'UNSTABLE'}, "
          f"SM={abs(cm_a_total)/cn_a_total:.3f} cal)")
    print(f"  {'alt(m)':>7} {'q(Pa)':>8} {'CN_req':>7} {'a_eff_req':>9} "
          f"{'a_body':>7} {'wing_Cm':>8} {'fin_max':>8} {'trim?':>6}")
    for alt in (50.0, 500.0, 2000.0, 4000.0, 8000.0):
        rho, a = _atmo(alt)
        v = MACH * a
        q = 0.5 * rho * v * v
        cn_req = (M_GLOW * G0) / (q * S_REF)
        a_eff_req = math.degrees(cn_req / cn_a_total)   # total effective angle
        a_body = a_eff_req - inc                          # body must supply this
        # Wing lift at the cruise CN acts at x_cp → moment about CG the fins trim:
        wing_cm = cn_req * (CG_FULL - x_cp) / D_REF
        feasible = abs(wing_cm) <= abs(cmd15) and a_body <= 12.0
        print(f"  {alt:>7.0f} {q:>8.0f} {cn_req:>7.3f} {a_eff_req:>8.2f}° "
              f"{a_body:>6.2f}° {wing_cm:>+8.4f} {abs(cmd15):>8.4f} "
              f"{'YES' if feasible else 'no':>6}")


def main() -> int:
    rho, a = _atmo(ALT_M)
    v = MACH * a
    q = 0.5 * rho * v * v
    weight = M_GLOW * G0
    cn_req = weight / (q * S_REF)

    # Body+tail from CSV.
    cn_a_body, mp = _slope_from_csv(ROCK / "aero_coeffs.csv", 1, 3)
    cm_a_body, _ = _slope_from_csv(ROCK / "aero_coeffs.csv", 1, 4)

    # Fin authority: Cmd at delta=15 deg (interpolate the |delta| table).
    cmd15 = None
    rows = []
    table = read_csv_path(ROCK / "fin_deflection_coeffs.csv")
    for record in table.rows:
        p = record.cells
        try:
            rows.append((float(p[0]), float(p[1]), float(p[3])))
        except (ValueError, IndexError):
            continue
    machs = sorted({r[0] for r in rows})
    mpick = min(machs, key=lambda mm: abs(mm - MACH))
    pts = sorted((d, cm) for m, d, cm in rows if m == mpick and d > 0)
    # linear interp at 15 deg
    for i in range(len(pts) - 1):
        if pts[i][0] <= 15.0 <= pts[i + 1][0]:
            (d0, c0), (d1, c1) = pts[i], pts[i + 1]
            cmd15 = c0 + (c1 - c0) * (15.0 - d0) / (d1 - d0)
            break
    cmd15 = cmd15 if cmd15 is not None else pts[-1][1]

    # Wing.
    wg = D.WingSetGeom()
    wg.count, wg.root_chord_m, wg.tip_chord_m = 2, 1.0, 0.45
    wg.span_m, wg.sweep_deg, wg.position_from_nose_m = 2.4, 30.0, 1.9
    wg.incidence_deg = 0.0
    wc = D.wing_contribution(wg, MACH, D_REF)
    cn_a_wing = wc.CN_alpha_per_rad
    x_cp_wing = wc.x_cp_m_from_nose

    cn_a_total = cn_a_body + cn_a_wing
    # Wing pitch-moment slope about the (full-tank) CG, ref d_ref. Nose-up +.
    cm_a_wing = cn_a_wing * (CG_FULL - x_cp_wing) / D_REF
    cm_a_total = cm_a_body + cm_a_wing

    # Trim alpha at delta=15deg (|Cm_fin| balances |Cm_alpha|*alpha).
    def trim_deg(cm_alpha):
        return math.degrees(abs(cmd15) / abs(cm_alpha)) if cm_alpha else float("inf")

    # Static margin (calibers) = |Cm_alpha| / CN_alpha.
    def sm(cm_alpha, cn_alpha):
        return abs(cm_alpha) / cn_alpha if cn_alpha else float("inf")

    # Required alpha for weight (full CN incl. wing).
    alpha_req_deg = math.degrees(cn_req / cn_a_total)

    # Does wing incidence make lift at alpha_body = 0?
    wg.incidence_deg = 5.0
    cn_inc5 = D.wing_cn_increment(wg, MACH, 0.0, D_REF)
    wg.incidence_deg = 0.0
    cn_inc0 = D.wing_cn_increment(wg, MACH, 0.0, D_REF)

    print("=" * 74)
    print("J-CAH.FIX.0 cruise trim-physics diagnostic — lrasm_lite @ M0.80 / 8 km")
    print("=" * 74)
    print(f"  q={q:.0f} Pa  weight={weight:.0f} N  CN_required(weight)={cn_req:.3f}")
    print(f"  CN_alpha: body+tail={cn_a_body:.2f}  wing={cn_a_wing:.2f}  total={cn_a_total:.2f} /rad")
    print(f"  Cm_alpha: body+tail={cm_a_body:.3f}  wing={cm_a_wing:+.3f}  total={cm_a_total:.3f} /rad")
    print(f"  wing x_cp={x_cp_wing:.3f} m vs CG_full={CG_FULL:.3f} m  "
          f"({'FWD of CG (destabilizing)' if x_cp_wing < CG_FULL else 'AFT of CG (stabilizing)'})")
    print(f"  fin |Cm_delta| @15deg = {abs(cmd15):.4f}")
    print("-" * 74)
    print(f"  alpha REQUIRED for level lift = {alpha_req_deg:.2f} deg")
    print(f"  static margin: body-only={sm(cm_a_body,cn_a_body):.3f} cal   "
          f"body+wing={sm(cm_a_total,cn_a_total):.3f} cal")
    print(f"  max TRIM alpha @ delta=15deg: body-only Cm = {trim_deg(cm_a_body):.2f} deg   "
          f"body+wing Cm = {trim_deg(cm_a_total):.2f} deg")
    print("-" * 74)
    print(f"  wing CN @ alpha_body=0: incidence 0deg -> {cn_inc0:.4f}   "
          f"incidence 5deg -> {cn_inc5:.4f}   "
          f"({'INCIDENCE LIFTS' if cn_inc5 > cn_inc0 + 1e-6 else 'incidence IGNORED by model'})")
    if cn_inc5 > cn_inc0 + 1e-6:
        # incidence needed so wing CN(alpha_body=0) carries the weight
        per_deg = (cn_inc5 - cn_inc0) / 5.0
        inc_needed = cn_req / per_deg if per_deg else float("inf")
        print(f"  wing incidence to carry weight at alpha_body=0: ~{inc_needed:.1f} deg "
              f"(wing dCN/dinc={per_deg:.4f}/deg)")
    print("-" * 74)
    print("  CATALOG WING (J-CAH.FIX, with incidence) — cruise feasibility sweep:")
    _sweep(cn_a_body, cm_a_body, cmd15)
    print("=" * 74)
    return 0


if __name__ == "__main__":
    sys.exit(main())
