#!/usr/bin/env python3
"""tools/gen_hinf_flight_default.py — emit the baked flight-default H∞ TU.

J-PIPELINE.E2E.23.4.LINK-DEBT-CLOSE (2026-06-17).

`make_h_infinity_auto` in the flight binary must NOT call
`HInfControllerParams::make_lqg_default` — that factory runs the DARE /
LQG-LTR synthesis and lives in the design_only TU
`h_infinity_controller_design.cpp` (Rule #6 / Rule #8: not flight-linkable).

The flight-correct path is "gains pre-computed offline, carried into the
binary" (Rule #6). This generator runs the *same* `make_lqg_default(0.01,
100.0)` the sim uses (via the pybind module) and bakes its A_K / B_K / C_K /
D_K / moment_max as constants into the flight TU
`core_cpp/src/gnc/h_infinity_controller_flight_default.cpp`, which defines the
noexcept factory `HInfControllerParams::make_flight_default()`.

Because both the offline generation and the sim runtime call the identical
x86 pybind kernel, the baked constants are bit-for-bit identical to the sim
(Rule #20/#101). `test_hinf_flight_default_parity.py` re-asserts that on every
CI run, so any drift in `make_lqg_default` fails loudly.

Usage::

    PYTHONPATH=py_glue python3 tools/gen_hinf_flight_default.py        # write
    PYTHONPATH=py_glue python3 tools/gen_hinf_flight_default.py --check # verify
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "core_cpp" / "src" / "gnc" / "h_infinity_controller_flight_default.cpp"

# The canonical default the sim uses (HInfControllerParams.make_lqg_default
# defaults: dt=0.01, rho=100.0). Keep in lockstep with the header defaults.
DT = 0.01
RHO = 100.0


def _params():
    import m13_py  # noqa: F401  (pybind extension)
    from m13_py import gnc
    return gnc.HInfControllerParams.make_lqg_default(DT, RHO)


def _lits(arr) -> list[str]:
    import numpy as np
    flat = np.asarray(arr, dtype=float).flatten(order="C")
    out = []
    for x in flat:
        lit = "%.17g" % x
        if float(lit) != x:  # round-trip guard (Rule #20)
            raise SystemExit(f"non-round-tripping literal for {x!r}")
        out.append(lit)
    return out


def _fmt_block(name: str, lits: list[str], per_row: int) -> str:
    rows = [lits[i:i + per_row] for i in range(0, len(lits), per_row)]
    body = ",\n    ".join(", ".join(r) for r in rows)
    return f"constexpr double {name}[{len(lits)}] = {{\n    {body}\n}};"


def render() -> str:
    import numpy as np
    p = _params()
    a_k = _lits(p.A_K)
    b_k = _lits(p.B_K)
    c_k = _lits(p.C_K)
    d_k = _lits(p.D_K)
    mm = _lits(np.asarray(p.moment_max).reshape(-1))
    return f"""\
/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
//
// h_infinity_controller_flight_default.cpp — GENERATED, do not hand-edit.
//
// Baked output of HInfControllerParams::make_lqg_default({DT}, {RHO}) for the
// canonical 6-state unit-inertia attitude+rate plant. This lets the flight
// binary construct the H∞ controller WITHOUT the design_only DARE / LQG-LTR
// solver (Rule #6 "gains pre-computed", Rule #8 no on-board synthesis).
//
// The constants are bit-for-bit identical to the sim's runtime
// make_lqg_default({DT}, {RHO}) (Rule #20/#101); test_hinf_flight_default_parity.py
// enforces it.
//
// REGENERATE: PYTHONPATH=py_glue python3 tools/gen_hinf_flight_default.py
#include "jihad/gnc/h_infinity_controller_params.hpp"

namespace jihad::gnc {{
namespace {{

// Row-major (C order). A_K/B_K are 6×6, C_K/D_K are 3×6.
{_fmt_block("kA_K", a_k, 6)}
{_fmt_block("kB_K", b_k, 6)}
{_fmt_block("kC_K", c_k, 6)}
{_fmt_block("kD_K", d_k, 6)}
constexpr double kMomentMax[3] = {{{", ".join(mm)}}};

}}  // namespace

HInfControllerParams HInfControllerParams::make_flight_default() noexcept {{
    HInfControllerParams p;
    p.A_K.resize(6, 6);
    p.B_K.resize(6, 6);
    p.C_K.resize(3, 6);
    p.D_K.resize(3, 6);
    for (int r = 0; r < 6; ++r) {{
        for (int c = 0; c < 6; ++c) {{
            p.A_K(r, c) = kA_K[r * 6 + c];
            p.B_K(r, c) = kB_K[r * 6 + c];
        }}
    }}
    for (int r = 0; r < 3; ++r) {{
        for (int c = 0; c < 6; ++c) {{
            p.C_K(r, c) = kC_K[r * 6 + c];
            p.D_K(r, c) = kD_K[r * 6 + c];
        }}
    }}
    p.moment_max = Vector3(kMomentMax[0], kMomentMax[1], kMomentMax[2]);
    return p;
}}

}}  // namespace jihad::gnc
"""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true",
                    help="exit 1 if the on-disk TU differs from freshly generated")
    args = ap.parse_args(argv)
    try:
        text = render()
    except ImportError as exc:
        print(f"pybind module unavailable ({exc}); cannot (re)generate", file=sys.stderr)
        return 2
    if args.check:
        current = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
        if current != text:
            print(f"{OUT.relative_to(ROOT)} is stale — run "
                  "`PYTHONPATH=py_glue python3 tools/gen_hinf_flight_default.py`",
                  file=sys.stderr)
            return 1
        print(f"{OUT.relative_to(ROOT)} is up to date.")
        return 0
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
