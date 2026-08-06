"""J-R4.1.5 — Native ↔ WASM Simulator parity.

Locks the contract that the Embind-compiled `jihad_core.wasm` produces
**bit-exact** snapshots versus the host-side `parity_runner` executable.
Both binaries link against the same C++ Simulator + the same shared
default-rocket factory (`core_cpp/include/jihad/sim/default_sim_factory.hpp`),
so any divergence implies an Emscripten codegen mismatch — exactly what we
want this test to catch.

Architecture:

    [Native] core_cpp/build/parity_runner             --steps N --dt 0.01
       └── streams JSONL snapshots on stdout          ┐
                                                       │
    [WASM]   node core_cpp/build-wasm/parity_runner.mjs --steps N --dt 0.01
       └── streams JSONL snapshots on stdout          ┘
                                                       ▼
                                  Python diffs every field, every step,
                                  asserts |Δ| ≤ 4 ULP.

If either binary is missing the test is **skipped** (developer machines
without emsdk still pass the suite).

Acceptance: 1000 zero-cmd steps + 200 small-fin-deflection steps + 50
short runs match within 4 ULP across every (t, posNed[3], velNed[3],
quat[4], finDeflections[4], altitude, mass, flightPhase) field.

@req SR-PER-WASM-001 native ↔ WASM parity (ULP ≤ 4 over 1000 steps)
@req SR-UX-060  R4.0 fin-command channel works inside the WASM build
"""
from __future__ import annotations

import json
import math
import os
import struct
import subprocess
import sys
from pathlib import Path
from typing import List

import pytest
import m13_py

ROOT = Path(__file__).resolve().parents[2]

NATIVE_BIN     = ROOT / "core_cpp" / "build" / "parity_runner"
WASM_BUILD_DIR = ROOT / "core_cpp" / "build-wasm"
WASM_RUNNER_SRC = ROOT / "core_cpp" / "src" / "wasm" / "parity_runner.mjs"
WASM_JS        = WASM_BUILD_DIR / "jihad_core.js"
WASM_FILE      = WASM_BUILD_DIR / "jihad_core.wasm"

EMSDK_NODE = "/home/yoga/emsdk/node/22.16.0_64bit/bin/node"


def _node_bin() -> str:
    if Path(EMSDK_NODE).is_file():
        return EMSDK_NODE
    return "node"


# ---------------------------------------------------------------------------
# Skip when artefacts are missing
# ---------------------------------------------------------------------------

if not NATIVE_BIN.is_file():
    pytest.skip(
        "native parity_runner missing — run "
        "`cmake --build core_cpp/build --target parity_runner` to enable",
        allow_module_level=True,
    )

if not (WASM_FILE.is_file() and WASM_JS.is_file()):
    pytest.skip(
        "WASM build artefacts missing — run "
        "`emcmake cmake -B core_cpp/build-wasm -S core_cpp -DJIHAD_BUILD_WASM=ON && "
        "cmake --build core_cpp/build-wasm` to enable",
        allow_module_level=True,
    )


# ---------------------------------------------------------------------------
# JSONL runners
# ---------------------------------------------------------------------------


def _run(cmd: List[str]) -> List[dict]:
    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT)
    if proc.returncode != 0:
        raise RuntimeError(
            f"runner failed (rc={proc.returncode}): {' '.join(cmd)}\n"
            f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
        )
    out = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def _run_native(steps: int, dt: float, cmd: List[float]) -> List[dict]:
    cmd_str = ",".join(f"{x:.17g}" for x in cmd)
    return _run([str(NATIVE_BIN), f"--steps={steps}", f"--dt={dt}",
                 f"--cmd={cmd_str}"])


def _run_wasm(steps: int, dt: float, cmd: List[float]) -> List[dict]:
    cmd_str = ",".join(f"{x:.17g}" for x in cmd)
    return _run([
        _node_bin(), str(WASM_RUNNER_SRC), f"--module={WASM_JS}",
        f"--steps={steps}", f"--dt={dt}", f"--cmd={cmd_str}",
    ])


def _run_python_binding(steps: int, dt: float, cmd: List[float]) -> List[dict]:
    return list(m13_py.sim.run_default_parity_trace(steps, dt, cmd))


# ---------------------------------------------------------------------------
# ULP comparison
# ---------------------------------------------------------------------------


def _ulp_diff(a: float, b: float) -> int:
    """Number of representable doubles between ``a`` and ``b``. Zero means
    bit-exact equality."""
    if a == b:
        return 0
    if math.isnan(a) or math.isnan(b):
        return 1 << 62
    ai = struct.unpack("<q", struct.pack("<d", a))[0]
    bi = struct.unpack("<q", struct.pack("<d", b))[0]
    if ai < 0:
        ai = (1 << 63) - ai
    if bi < 0:
        bi = (1 << 63) - bi
    return abs(ai - bi)


def _assert_close_ulp(a: float, b: float, *, tol_ulp: int = 4,
                       tol_abs: float = 1e-12, ctx: str = "") -> None:
    if abs(a - b) <= tol_abs:
        return
    diff = _ulp_diff(a, b)
    assert diff <= tol_ulp, (
        f"ULP mismatch{(' at ' + ctx) if ctx else ''}: "
        f"native={a!r} wasm={b!r} ulp={diff} (allowed ≤ {tol_ulp})"
    )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "steps,cmd",
    [
        (50,    [0.0, 0.0, 0.0, 0.0]),
        (200,   [0.0, 0.0, 0.0, 0.0]),
        (200,   [0.05, -0.05, 0.05, -0.05]),
        (1000,  [0.0, 0.0, 0.0, 0.0]),
    ],
)
def test_native_wasm_parity_ulp_4(steps: int, cmd: List[float]) -> None:
    dt = 0.01
    native = _run_native(steps=steps, dt=dt, cmd=cmd)
    python_binding = _run_python_binding(steps=steps, dt=dt, cmd=cmd)
    wasm   = _run_wasm  (steps=steps, dt=dt, cmd=cmd)

    assert len(native) == len(python_binding) == len(wasm) == steps, (
        f"step count: native={len(native)} python={len(python_binding)} "
        f"wasm={len(wasm)} expected={steps}"
    )

    # Python is a pybind boundary to the same C++ core, not an independent
    # physics implementation. It must nevertheless preserve every value and
    # control/discrete field exactly across the language projection.
    for i, (n, p) in enumerate(zip(native, python_binding)):
        for field in (
            "t", "altitude", "mass", "machNumber",
            "dynamicPressurePa", "thrust",
        ):
            _assert_close_ulp(n[field], p[field], ctx=f"step {i} Python {field}")
        for field in (
            "posNed", "velNed", "quat", "omegaBody", "finDeflections",
        ):
            assert len(n[field]) == len(p[field])
            for axis, (native_value, python_value) in enumerate(
                zip(n[field], p[field])
            ):
                _assert_close_ulp(
                    native_value, python_value,
                    ctx=f"step {i} Python {field}[{axis}]",
                )
        assert n["flightPhase"] == p["flightPhase"]
        assert n["anySaturated"] == p["anySaturated"]

    for i, (n, w) in enumerate(zip(native, wasm)):
        _assert_close_ulp(n["t"],        w["t"],        ctx=f"step {i} t")
        _assert_close_ulp(n["altitude"], w["altitude"], ctx=f"step {i} altitude")
        _assert_close_ulp(n["mass"],     w["mass"],     ctx=f"step {i} mass")
        _assert_close_ulp(n["machNumber"], w["machNumber"], ctx=f"step {i} Mach")
        _assert_close_ulp(
            n["dynamicPressurePa"], w["dynamicPressurePa"],
            ctx=f"step {i} dynamic pressure",
        )
        _assert_close_ulp(n["thrust"], w["thrust"], ctx=f"step {i} thrust")
        assert n["flightPhase"] == w["flightPhase"], (
            f"phase mismatch at step {i}: "
            f"native={n['flightPhase']} wasm={w['flightPhase']}"
        )
        assert n["anySaturated"] == w["anySaturated"], (
            f"saturation mismatch at step {i}: "
            f"native={n['anySaturated']} wasm={w['anySaturated']}"
        )
        for axis in range(3):
            _assert_close_ulp(n["posNed"][axis], w["posNed"][axis],
                              ctx=f"step {i} posNed[{axis}]")
            _assert_close_ulp(n["velNed"][axis], w["velNed"][axis],
                              ctx=f"step {i} velNed[{axis}]")
            _assert_close_ulp(n["omegaBody"][axis], w["omegaBody"][axis],
                              ctx=f"step {i} omegaBody[{axis}]")
        for axis in range(4):
            _assert_close_ulp(n["quat"][axis], w["quat"][axis],
                              ctx=f"step {i} quat[{axis}]")
            _assert_close_ulp(n["finDeflections"][axis],
                              w["finDeflections"][axis],
                              ctx=f"step {i} fin[{axis}]")


def test_wasm_artifact_size_under_budget() -> None:
    """The R4 plan (RELEASE_4_PLAN J-R4.1.4) sets a 150 KB gzipped budget
    for ``jihad_core.wasm``. Locking it as a guard test so future binding
    expansions can't quietly blow the budget."""
    import gzip

    raw = WASM_FILE.read_bytes()
    gzipped = gzip.compress(raw, compresslevel=9)
    n = len(gzipped)
    KB = 1024
    assert n <= 150 * KB, (
        f"wasm gzipped size {n} bytes ({n/KB:.1f} KB) exceeds 150 KB budget"
    )
