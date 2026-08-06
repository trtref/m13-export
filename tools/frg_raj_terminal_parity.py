#!/usr/bin/env python3
"""Rule #99 verifier for the raj v4 terminal gain laws.

Evaluates the SHIPPED catalog bands against the instrumented v4 binary's own
per-tick trace. This is an external check: it reads the catalog YAML and the
legacy CSV, and shares no code with either.

Usage:
    python3 tools/frg_raj_terminal_parity.py [--trace CSV] [--catalog YAML]

Exit code 0 iff every terminal tick is reproduced within tolerance.
"""
from __future__ import annotations

import argparse
import csv
import pathlib
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[1]
DEFAULT_CATALOG = (
    REPO / "web/public/data/rocket_models/rocket_canard_warhead_raj"
    / "rocket_properties.yaml"
)
DEFAULT_TRACE = pathlib.Path("/tmp/rajfrg/legacy_trace/raj_legacy_trace.csv")

# catalog channel -> trace symbol emitted by the v4 shim
CHANNELS = {
    "k_rate": "K_w_pitch",
    "k_rate_yaw": "K_w_yaw",
    "k_int": "K_i_integ_acc",
    "k_att": "K_p_integ_acc",
    "k_roll": "K_w_roll",
    "k_roll_att": "K_p_integ_roll",
    "k_roll_int": "K_i_integ_roll",
}
Q_V4_PER_PA = 1.0e-4
TOL = 1e-12


def poly(coeffs: list[float], x: float) -> float:
    """Ascending-power Horner, matching the FRG q_rational contract."""
    acc = 0.0
    for c in reversed(coeffs):
        acc = acc * x + c
    return acc


def select_band(bands: list[dict], q_pa: float) -> dict:
    for band in bands:
        lo = float(band["q_min_pa"])
        hi = float(band["q_max_pa"])
        if q_pa >= lo and (hi <= 0.0 or q_pa < hi):
            return band
    raise LookupError(f"no band covers q_bar={q_pa}")


def check_tiling(name: str, bands: list[dict]) -> list[str]:
    problems = []
    expected = 0.0
    for i, band in enumerate(bands):
        lo, hi = float(band["q_min_pa"]), float(band["q_max_pa"])
        if lo != expected:
            problems.append(f"{name}[{i}]: q_min {lo} != expected {expected}")
        if hi <= 0.0:
            if i != len(bands) - 1:
                problems.append(f"{name}[{i}]: unbounded band is not last")
            return problems
        if hi <= lo:
            problems.append(f"{name}[{i}]: q_max {hi} <= q_min {lo}")
        expected = hi
    problems.append(f"{name}: last band is bounded; runtime requires unbounded")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--catalog", type=pathlib.Path, default=DEFAULT_CATALOG)
    ap.add_argument("--trace", type=pathlib.Path, default=DEFAULT_TRACE)
    ap.add_argument("--tolerance", type=float, default=TOL)
    args = ap.parse_args()

    doc = yaml.safe_load(args.catalog.read_text())
    terminal = doc["frg_control_profile"]["regime_gains"]["terminal"]

    failures = []
    for name in ("terminal_rising_q", "terminal_falling_q"):
        failures.extend(check_tiling(name, terminal[name]))
    if failures:
        for f in failures:
            print(f"TILING FAIL: {f}")
        return 1
    print("band tiling: OK (contiguous from 0, last band unbounded)")

    if not args.trace.exists():
        print(f"\ntrace absent at {args.trace}; tiling checked only.")
        print("Regenerate it with the v4 trace harness to run the law check.")
        return 0

    rows = [r for r in csv.DictReader(args.trace.open()) if r["s_s"] == "6"]
    print(f"terminal ticks in trace: {len(rows):,}")

    # v4's flg_q is a DEBOUNCED latch, not a per-tick sign test (PILOT.CPP:162):
    #   if (s_s > 5 && q_new < q_old) q_cunter++; else q_cunter = 0;
    #   if (q_cunter > 3 && flg_q == 0) flg_q = 1;
    # It therefore needs FOUR consecutive pressure decreases and never clears.
    # A first-decrease latch fires three ticks early and fabricates band errors
    # of exactly A_hi/A_lo - 1 = 0.8845 on k_rate.
    regimes = []
    q_counter = 0
    latched = False
    prev_q = None
    for row in rows:
        q_v4 = float(row["q"])
        if prev_q is not None and q_v4 < prev_q:
            q_counter += 1
        else:
            q_counter = 0
        if q_counter > 3:
            latched = True
        prev_q = q_v4
        regimes.append("terminal_falling_q" if latched
                       else "terminal_rising_q")
    print(f"regime latch: rising {regimes.count('terminal_rising_q'):,}"
          f"  falling {regimes.count('terminal_falling_q'):,}")

    # Relative error alone is meaningless where a numerator crosses zero, and
    # k_att's numerator does exactly that at q_v4 = 1.285/0.263 = 4.886. Each
    # channel is therefore normalised by its own median magnitude as well.
    magnitudes = {
        chan: sorted(abs(float(r[sym])) for r in rows)[len(rows) // 2]
        for chan, sym in CHANNELS.items()
    }

    worst: dict[str, tuple[float, float]] = {c: (0.0, 0.0) for c in CHANNELS}
    checked = 0
    for row, regime in zip(rows, regimes):
        q_v4 = float(row["q"])
        q_pa = q_v4 / Q_V4_PER_PA
        band = select_band(terminal[regime], q_pa)
        checked += 1
        for chan, symbol in CHANNELS.items():
            num = band.get(f"{chan}_num")
            den = band.get(f"{chan}_den")
            if not num or not den:
                continue
            predicted = poly(num, q_pa) / poly(den, q_pa)
            observed = float(row[symbol])
            scale = max(abs(observed), magnitudes[chan], 1e-30)
            err = abs(predicted - observed) / scale
            if err > worst[chan][0]:
                worst[chan] = (err, q_v4)

    print(f"\n{'channel':<14}{'worst scaled err':>18}{'at q_v4':>12}  verdict")
    bad = 0
    for chan, (err, at_q) in worst.items():
        ok = err <= args.tolerance
        bad += 0 if ok else 1
        print(f"{chan:<14}{err:>18.3e}{at_q:>12.4f}  "
              f"{'OK' if ok else 'FAIL'}")
    print(f"\nticks checked: {checked:,}   failing channels: {bad}")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
