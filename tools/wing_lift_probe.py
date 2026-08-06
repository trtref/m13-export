#!/usr/bin/env python3
"""wing_lift_probe.py — measure the level-cruise lift gap (Rule #38 verify-first).

WING_LIFTING_SURFACE_MODELING_PLAN.md Phase 0. Before adding any wing, this
quantifies — with numbers, not adjectives — how much normal-force slope a winged
cruise missile is missing for steady level flight, and how much a candidate wing
closes it.

For a level cruise the lift must balance the weight:

    CN_required = m * g / (q * S_ref)            (total normal-force coefficient)
    alpha_trim  = CN_required / CN_alpha          (trim angle of attack)

with q = 0.5 * rho * v^2, v = Mach * a(alt). A trim alpha above the stall band
(~12-15 deg) means the airframe CANNOT hold itself up at that condition — it
sinks. We report alpha_trim from the BODY+fins slope (read from the catalog
aero CSV) and from BODY+fins+WING (the wing slope from the C++ lifting-surface
estimator), so the gap the wing closes is explicit.

Usage:
    PYTHONPATH=py_glue python3 tools/wing_lift_probe.py [--rocket lrasm_lite] [--json]
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY_GLUE = ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

from m13_py.csv_table import read_csv_path  # noqa: E402

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

try:
    import m13_py
    _D = m13_py.design
except (ImportError, AttributeError):  # pragma: no cover
    m13_py = None
    _D = None

ROCKETS_DIR = Path("web/public/data/rocket_models")
G0 = 9.80665
STALL_ALPHA_DEG = 12.0  # linear-lift ceiling; above this the estimate is moot
# Representative cruise conditions (low sea-skim → high release band).
CRUISE_ALTITUDES_M = [50.0, 1000.0, 8000.0]


def _atmo(alt_m: float):
    """(rho, a) at altitude — use the C++ atmosphere when available, else ISA-lite."""
    if _D is not None:
        return float(_D.atmo_density(alt_m)), float(_D.speed_of_sound(alt_m))
    # ISA-lite troposphere fallback (good enough for a probe).
    t = 288.15 - 0.0065 * alt_m
    p = 101325.0 * (t / 288.15) ** 5.2561
    rho = p / (287.05 * t)
    a = math.sqrt(1.4 * 287.05 * t)
    return rho, a


def _read_cn_alpha_body(aero_csv: Path, mach: float) -> float:
    """Body+fins CN_alpha (per rad) from the catalog aero CSV at ~`mach`.

    Picks the CSV Mach row closest to `mach`, fits CN/alpha over the small-alpha
    samples (least-squares through the origin), returns per-radian slope.
    """
    if not aero_csv.is_file():
        return 0.0
    table = read_csv_path(aero_csv)
    header = [cell.strip().lower() for cell in table.header.cells]
    try:
        mach_idx = header.index("mach")
        alpha_idx = header.index("alpha_deg")
        cn_idx = header.index("cn")
    except ValueError:
        return 0.0
    rows = []
    for record in table.rows:
        try:
            rows.append(
                (
                    float(record.cells[mach_idx]),
                    float(record.cells[alpha_idx]),
                    float(record.cells[cn_idx]),
                )
            )
        except (IndexError, ValueError):
            continue
    if not rows:
        return 0.0
    machs = sorted({m for m, _, _ in rows})
    m_pick = min(machs, key=lambda mm: abs(mm - mach))
    samples = [(a, cn) for mm, a, cn in rows if mm == m_pick and 0.0 < a <= 10.0]
    if not samples:
        return 0.0
    # Least-squares slope through origin: sum(a*cn)/sum(a*a), per degree → per rad.
    num = sum(math.radians(a) * cn for a, cn in samples)
    den = sum(math.radians(a) ** 2 for a, cn in samples)
    return num / den if den > 0 else 0.0


def _wing_cn_alpha(props: dict, mach: float, d_ref: float) -> float:
    """Wing CN_alpha (per rad, ref S_ref) from the C++ estimator, or 0.0."""
    if _D is None:
        return 0.0
    geom = props.get("geometry") or {}
    ws = geom.get("wing_set") if isinstance(geom, dict) else None
    if not isinstance(ws, dict):
        return 0.0
    g = _D.WingSetGeom()
    g.count = int(ws.get("count", 2) or 2)
    g.root_chord_m = float(ws.get("root_chord_m", 0.0) or 0.0)
    g.tip_chord_m = float(ws.get("tip_chord_m", 0.0) or 0.0)
    g.span_m = float(ws.get("span_m", 0.0) or 0.0)
    g.sweep_deg = float(ws.get("sweep_deg", 0.0) or 0.0)
    g.position_from_nose_m = float(ws.get("position_from_nose_m", 0.0) or 0.0)
    return float(_D.wing_contribution(g, mach, d_ref).CN_alpha_per_rad)


def probe(rocket_id: str) -> dict:
    yml = ROCKETS_DIR / rocket_id / "rocket_properties.yaml"
    props = yaml.safe_load(yml.read_text(encoding="utf-8")) or {}
    geom = props.get("geometry") or {}
    mass = props.get("mass") or {}

    diameter = float(geom.get("diameter_m", 0.0) or 0.0)
    s_ref = float(geom.get("ref_area_m2", 0.0) or 0.0) or math.pi * (diameter / 2.0) ** 2
    m_glow = float(mass.get("mass_dry_kg", 0.0) or 0.0) + \
        float(mass.get("mass_propellant_kg", 0.0) or 0.0)

    env = props.get("envelope") or {}
    cruise_mach = float(env.get("speed_max_mach", 0.0) or 0.0) or 0.85

    cn_a_body = _read_cn_alpha_body(yml.parent / "aero_coeffs.csv", cruise_mach)
    cn_a_wing = _wing_cn_alpha(props, cruise_mach, diameter)
    cn_a_total = cn_a_body + cn_a_wing

    conditions = []
    for alt in CRUISE_ALTITUDES_M:
        rho, a = _atmo(alt)
        v = cruise_mach * a
        q = 0.5 * rho * v * v
        cn_req = m_glow * G0 / (q * s_ref) if (q * s_ref) > 0 else float("inf")
        trim_body = math.degrees(cn_req / cn_a_body) if cn_a_body > 0 else float("inf")
        trim_total = math.degrees(cn_req / cn_a_total) if cn_a_total > 0 else float("inf")
        conditions.append({
            "altitude_m": alt,
            "q_pa": round(q, 1),
            "cn_required": round(cn_req, 4),
            "alpha_trim_body_deg": round(trim_body, 2),
            "alpha_trim_with_wing_deg": round(trim_total, 2),
            "level_cruise_body_only": trim_body <= STALL_ALPHA_DEG,
            "level_cruise_with_wing": trim_total <= STALL_ALPHA_DEG,
        })

    return {
        "rocket": rocket_id,
        "mass_glow_kg": round(m_glow, 1),
        "s_ref_m2": round(s_ref, 4),
        "cruise_mach": cruise_mach,
        "cn_alpha_body_per_rad": round(cn_a_body, 4),
        "cn_alpha_wing_per_rad": round(cn_a_wing, 4),
        "cn_alpha_total_per_rad": round(cn_a_total, 4),
        "has_wing": cn_a_wing > 0.0,
        "stall_alpha_deg": STALL_ALPHA_DEG,
        "conditions": conditions,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Wing-lift level-cruise gap probe")
    ap.add_argument("--rocket", default="lrasm_lite")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    if yaml is None:
        print("PyYAML unavailable", file=sys.stderr)
        return 1

    result = probe(args.rocket)
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0

    print(f"\nWing-lift level-cruise gap — {result['rocket']}")
    print(f"  GLOW = {result['mass_glow_kg']} kg · S_ref = {result['s_ref_m2']} m² · "
          f"cruise M = {result['cruise_mach']}")
    print(f"  CN_alpha  body+fins = {result['cn_alpha_body_per_rad']:.3f} /rad"
          f"  + wing = {result['cn_alpha_wing_per_rad']:.3f} /rad"
          f"  = {result['cn_alpha_total_per_rad']:.3f} /rad"
          f"  (wing present: {result['has_wing']})")
    print(f"  Stall band ceiling: {result['stall_alpha_deg']}° trim alpha\n")
    print(f"  {'alt (m)':>8} {'q (Pa)':>10} {'CN_req':>8} "
          f"{'trim body':>10} {'trim+wing':>10}  verdict")
    for c in result["conditions"]:
        verdict = ("LEVEL with wing" if c["level_cruise_with_wing"]
                   and not c["level_cruise_body_only"] else
                   "LEVEL body-only" if c["level_cruise_body_only"] else
                   "SINKS (stall)")
        print(f"  {c['altitude_m']:>8.0f} {c['q_pa']:>10.0f} {c['cn_required']:>8.3f} "
              f"{c['alpha_trim_body_deg']:>9.1f}° {c['alpha_trim_with_wing_deg']:>9.1f}°  "
              f"{verdict}")
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
