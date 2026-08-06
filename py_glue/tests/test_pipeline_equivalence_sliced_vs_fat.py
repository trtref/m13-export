"""J-PIPELINE.E2E.26.1 — package-sliced ↔ fat-binary equivalence.

The whole point of the FlightGncPackage-selected slice is to *remove*
dormant GNC algorithms / seeker drivers from the flight image without changing
what the SELECTED algorithms compute. This test proves that property the only
way that actually counts: it builds the production behavioural oracle
(``host_replay_axioms_probe`` — real ``flight_bindings.cpp`` +
``register_flight_tasks`` over 100 control ticks) twice for one package —

  * FAT    — no ``-DJIHAD_INCLUDE_*`` flags, every algorithm compiled in.
  * SLICED — the exact ``JIHAD_INCLUDE_<ALGO>=0`` flag set that
             ``gnc_factories.sliced_include_defines`` derives for the
             ekf15 / pn / pid-cascade / fins package (17 dormant algorithms +
             the IR seeker driver guarded out).

— runs both with identical scheduler rates + params, and asserts the produced
trajectory is **bit-for-bit identical**: the same actuator commands, the same
scalar params, and the same algorithm ids. The control stop boundary is exact;
independent wall-clock nav/guidance counters are checked against their authored
rate contract within one boundary sample rather than compared across processes.
If a slice ever perturbed the live control/estimation/guidance path (e.g. a
guard placed inside an active branch, a registration ordering dependency, a
shared-state leak from a now-absent TU), the fin-command stream would diverge
and this test goes red.

Why this is the right oracle: ``check_binary_slim.py`` (Phase 24.1 DCE gate)
already proves the sliced-out symbols are *absent*; this test proves their
absence is *behaviourally inert* for the bytes that remain. Absence + inertness
together are the full Decision-B safety argument.

Cost: one extra CMake configure+build of the embedded host tree (~1 min),
done once per session via a session-scoped fixture. Skips cleanly when CMake or
a host C++ compiler is unavailable, or when the fat oracle has not been built
(using the documented pre-build convention below).

@req SR-FLIGHT-SLICE-001 — J-PIPELINE.E2E.24.1 / 26.1
@req Rule #101 (Sim-Success-Implies-Flight-Config)
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

from m13_py.server.gnc_factories import sliced_include_defines  # noqa: E402

# The package selection under test. Only `ekf15`
# is a sliceable backend that stays IN; `pn` / `pid-cascade` / `fins` are
# never-slice base laws. No seeker → the IR driver is sliced too.
SELECTED_BACKENDS = ["ekf15", "pn", "pid-cascade", "fins"]

PROBE_ARGS = [
    "--samples=100",
    "--pn-gain=5.0",
    "--accel-cmd-max=80.0",
    "--fin-q-dyn-floor=75.0",
    "--fin-delta-scale0=1.25",
    "--nav-rate-hz=1000",
    "--guidance-rate-hz=100",
    "--control-rate-hz=250",
    "--telemetry-rate-hz=50",
    "--health-rate-hz=10",
]

# The fat oracle is pre-built out-of-band:
#   cmake --build embedded/build --target host_replay_axioms_probe
FAT_PROBE = ROOT / "embedded" / "build" / "bench" / "tests" / "host_replay_axioms_probe"

_PROBE_REL = Path("bench") / "tests" / "host_replay_axioms_probe"


def _have_build_tools() -> bool:
    return shutil.which("cmake") is not None and (
        shutil.which("c++") is not None or shutil.which("g++") is not None
    )


def _run_probe(binary: Path) -> dict[str, Any]:
    proc = subprocess.run(
        [str(binary), *PROBE_ARGS],
        cwd=ROOT, text=True, capture_output=True, check=True,
    )
    return json.loads(proc.stdout)


@pytest.fixture(scope="session")
def sliced_probe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Configure+build a sliced host oracle with the package's derived
    JIHAD_INCLUDE_<ALGO>=0 flag set. Session-scoped so the ~1-min build
    happens at most once."""
    if not _have_build_tools():
        pytest.skip("cmake / host C++ compiler not available")

    defs = sliced_include_defines(SELECTED_BACKENDS, seeker_kind=None)
    # Sanity: the slice MUST actually exclude something, else the test is vacuous.
    assert defs, "expected a non-empty slice for the selected GNC package"

    build_dir = tmp_path_factory.mktemp("embed_sliced")
    configure_args = [
        "cmake", "-S", str(ROOT / "embedded"), "-B", str(build_dir),
        "-DCMAKE_BUILD_TYPE=Release",
        "-DJIHAD_INCLUDE_DEFS=" + ";".join(defs),
    ]
    # A sliced-vs-fat check must not spend an unbounded amount of time cloning
    # a header-only dependency that the already-built fat oracle necessarily
    # has. Reuse that exact FetchContent source when available; clean
    # environments still retain CMake's normal package/cache/fetch fallback.
    local_json_source = (
        ROOT / "embedded" / "build" / "_deps" / "nlohmann_json-src"
    )
    if (local_json_source.is_dir()):
        configure_args.append(
            "-DFETCHCONTENT_SOURCE_DIR_NLOHMANN_JSON="
            + str(local_json_source)
        )
    cfg = subprocess.run(
        configure_args,
        text=True, capture_output=True, check=False,
    )
    if cfg.returncode != 0:
        pytest.skip(f"sliced embedded configure failed:\n{cfg.stderr[-2000:]}")
    build = subprocess.run(
        ["cmake", "--build", str(build_dir),
         "--target", "host_replay_axioms_probe", "-j4"],
        text=True, capture_output=True, check=False,
    )
    if build.returncode != 0:
        pytest.fail(  # a build failure here is a REAL slice regression, not a skip
            "sliced host_replay_axioms_probe failed to build — a #if guard "
            f"likely dropped a symbol the live path still references:\n{build.stderr[-3000:]}"
        )
    probe = build_dir / _PROBE_REL
    assert probe.is_file(), f"sliced probe missing after build: {probe}"
    return probe


def test_sliced_matches_fat_bit_for_bit(sliced_probe: Path) -> None:
    if not FAT_PROBE.is_file():
        pytest.skip(
            "fat host_replay_axioms_probe not built; run "
            "`cmake --build embedded/build --target host_replay_axioms_probe`"
        )

    fat = _run_probe(FAT_PROBE)
    sliced = _run_probe(sliced_probe)

    assert fat["ok"] is True and sliced["ok"] is True, (fat.get("ok"), sliced.get("ok"))

    # Same operator-selected algorithms wired on both sides (the slice removed
    # only the dormant ones, never re-bound the active path).
    assert sliced["algorithm_ids"] == fat["algorithm_ids"] == {
        "nav": "ekf15", "guidance": "guidance_program", "control": "pid-cascade", "allocator": "fins",
    }
    assert sliced["fallback_count"] == fat["fallback_count"] == 0

    # The behavioural core: every actuator command and scalar parameter is
    # bit-for-bit identical. Floats are compared exactly on purpose — the
    # slice must be a pure compile-time TU removal, not a numeric change.
    assert sliced["fin_commands"] == fat["fin_commands"], "fin command stream diverged"
    assert sliced["scalar_params"] == fat["scalar_params"], "scalar params diverged"

    # Host replay stops when the actuator sink receives control sample 100.
    # The POSIX scheduler runs nav/guidance on independent wall-clock threads,
    # so one of those threads may publish its boundary tick before or after the
    # stop is observed. Exact cross-process equality of auxiliary tick counters
    # is therefore not a deterministic contract; the authored rate ratio is.
    for label, payload in (("fat", fat), ("sliced", sliced)):
        ticks = payload["ticks"]
        assert ticks["control"] == 100, f"{label}: control stop boundary drifted"
        assert abs(ticks["guidance"] - 40) <= 1, (
            f"{label}: guidance/control rate contract drifted: {ticks}"
        )
        assert abs(ticks["nav"] - 400) <= 2, (
            f"{label}: nav/control rate contract drifted: {ticks}"
        )

    # Every deterministic field in the probe JSON still matches exactly. The
    # wall-clock auxiliary counters were validated against their rate contract
    # above and are deliberately excluded from this equality.
    sliced_deterministic = {k: v for k, v in sliced.items() if k != "ticks"}
    fat_deterministic = {k: v for k, v in fat.items() if k != "ticks"}
    assert sliced_deterministic == fat_deterministic, (
        "sliced↔fat deterministic probe output diverged"
    )
