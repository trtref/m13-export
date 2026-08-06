"""J-PIPELINE.E2E.23.4.LINK-DEBT-CLOSE — H∞ flight-default parity.

The flight binary builds H∞ from the baked constants in
`core_cpp/src/gnc/h_infinity_controller_flight_default.cpp`
(`HInfControllerParams::make_flight_default()`), NOT from the design_only
`make_lqg_default` (DARE/LQG-LTR, Rule #6).

These tests enforce that the baked constants are bit-for-bit identical to the
sim's runtime `make_lqg_default(0.01, 100.0)` (Rule #20/#101), and that the
generated TU on disk is not stale. Any drift in `make_lqg_default` fails here
loudly instead of silently diverging the board from the sim.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
GEN = ROOT / "tools" / "gen_hinf_flight_default.py"
TU = ROOT / "core_cpp" / "src" / "gnc" / "h_infinity_controller_flight_default.cpp"

pytest.importorskip("m13_py", reason="pybind extension required")


def _baked_array(name: str, rows: int, cols: int) -> np.ndarray:
    text = TU.read_text(encoding="utf-8")
    m = re.search(rf"{name}\[\d+\]\s*=\s*\{{(.*?)\}};", text, re.S)
    assert m, f"{name} block not found in {TU.name}"
    vals = [float(tok) for tok in m.group(1).replace("\n", " ").split(",") if tok.strip()]
    assert len(vals) == rows * cols, f"{name}: got {len(vals)} values, want {rows*cols}"
    return np.array(vals, dtype=float).reshape(rows, cols)


def test_baked_constants_equal_make_lqg_default_bit_for_bit():
    import m13_py  # noqa: F401
    from m13_py import gnc
    p = gnc.HInfControllerParams.make_lqg_default(0.01, 100.0)
    expected = {
        "kA_K": (np.asarray(p.A_K), 6, 6),
        "kB_K": (np.asarray(p.B_K), 6, 6),
        "kC_K": (np.asarray(p.C_K), 3, 6),
        "kD_K": (np.asarray(p.D_K), 3, 6),
    }
    for name, (exp, r, c) in expected.items():
        baked = _baked_array(name, r, c)
        # bit-for-bit: identical IEEE-754 doubles (Rule #20)
        assert np.array_equal(baked, exp), f"{name} drifted from make_lqg_default"

    mm = re.search(r"kMomentMax\[3\]\s*=\s*\{([^}]*)\};", TU.read_text())
    assert mm
    baked_mm = np.array([float(x) for x in mm.group(1).split(",")], dtype=float)
    assert np.array_equal(baked_mm, np.asarray(p.moment_max).reshape(-1))


def test_generated_tu_is_not_stale():
    res = subprocess.run(
        [sys.executable, str(GEN), "--check"],
        cwd=str(ROOT),
        env={"PYTHONPATH": str(ROOT / "py_glue"), "PATH": __import__("os").environ.get("PATH", "")},
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, f"generator --check failed:\n{res.stdout}\n{res.stderr}"
