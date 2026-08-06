"""R5.12 J-R5.12.12 — FC stub ↔ ground CommandVerifier round-trip parity.

The host-side stub Flight Computer
(``embedded/fc_stub/cli/fc_stub_cli.cpp``) emits ack / exec_start /
exec_done / nack / exec_fail frames as one JSON object per stdout
line. The ground server's ``CommandVerifier`` (R5.12, DAL-A C++)
expects to receive those same five frame kinds and transition its
state machine accordingly.

This test runs the CLI as a subprocess, parses the emitted frames,
and drives the ground verifier through them — proving the wire shape
+ kind→transition mapping survive the C++→host-process→C++ boundary
without drift.

Frame ↔ transition mapping (the contract under test):

    AckKind (FC stub)   Ground CommandVerifier method   Resulting stage
    ─────────────────   ─────────────────────────────   ───────────────
    ack                 mark_acked                      AckedByFc
    nack                mark_nack                       Nack
    exec_start          mark_executing                  Executing
    exec_done           mark_completed                  Completed
    exec_fail           mark_failed                     Failed

Note: the ground side must drive Loaded → Uplinked itself (operator
action); only after that does the first FC frame arrive.

R5.12 Gap #5 closure (J-R5.12.GAP5.CLI-AUTOBUILD, 2026-06-06):
``_find_cli()`` previously called ``pytest.skip(...)`` when the
binary was missing, which meant the 8 round-trip tests had been
silently skipped in CI since R5.12 founding — the CI `python-tests`
job builds the pybind bindings but NOT the embedded targets, and
the `cpp-embedded` job which DOES build them doesn't run pytest. To
close this silent-skip blackout, `_find_cli()` now:

  1. checks both canonical build paths (fast — usually a CI pre-built
     binary exists),
  2. if missing, attempts an inline ``cmake --build ... --target
     fc_stub_cli`` (reuses an existing configured build dir if any),
  3. if still missing OR auto-build fails, calls ``pytest.fail()``
     with the manual remediation — NEVER silently skips.

The env var ``JIHAD_FC_STUB_SKIP=1`` is the explicit escape hatch
for environments where the build genuinely cannot happen (no cmake,
sandboxed test runner). Setting it falls back to the legacy skip
behaviour so the test does not block bring-up on bare runners.

@req SR-CMD-008
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

ROOT = Path(__file__).resolve().parents[2]
CLI_CANDIDATES = (
    ROOT / "embedded" / "build-fc-stub" / "fc_stub" / "fc_stub_cli",
    ROOT / "embedded" / "build" / "fc_stub" / "fc_stub_cli",
)

# Cache the build result for the test session so we don't re-invoke
# cmake for every test.
_CACHED_CLI: List[Optional[Path]] = [None]
_CACHED_BUILD_LOG: List[str] = [""]


def _existing_cli() -> Optional[Path]:
    for cand in CLI_CANDIDATES:
        if cand.exists() and os.access(cand, os.X_OK):
            return cand
    return None


def _try_build_cli() -> Optional[Path]:
    """Auto-build attempt. Returns Path on success, None on failure.
    Logs into the session cache so the failure message is descriptive."""
    if shutil.which("cmake") is None:
        _CACHED_BUILD_LOG[0] = "cmake not found on PATH"
        return None

    embedded_src = ROOT / "embedded"

    # Prefer an existing configured build dir (incremental, fast).
    for build_dir_name in ("build", "build-fc-stub"):
        build_dir = ROOT / "embedded" / build_dir_name
        if (build_dir / "CMakeCache.txt").exists():
            result = subprocess.run(
                ["cmake", "--build", str(build_dir),
                 "--target", "fc_stub_cli"],
                capture_output=True, text=True, timeout=180,
            )
            if result.returncode == 0:
                found = _existing_cli()
                if found is not None:
                    return found
            else:
                _CACHED_BUILD_LOG[0] = (
                    f"cmake --build {build_dir} failed (rc={result.returncode}):\n"
                    f"{result.stderr[-2000:]}"
                )

    # Fresh configure + build into ./embedded/build-fc-stub.
    build_dir = ROOT / "embedded" / "build-fc-stub"
    configure = subprocess.run(
        ["cmake", "-S", str(embedded_src), "-B", str(build_dir),
         "-DCMAKE_BUILD_TYPE=Release"],
        capture_output=True, text=True, timeout=180,
    )
    if configure.returncode != 0:
        _CACHED_BUILD_LOG[0] = (
            f"cmake configure failed (rc={configure.returncode}):\n"
            f"{configure.stderr[-2000:]}"
        )
        return None
    build = subprocess.run(
        ["cmake", "--build", str(build_dir),
         "--target", "fc_stub_cli"],
        capture_output=True, text=True, timeout=180,
    )
    if build.returncode != 0:
        _CACHED_BUILD_LOG[0] = (
            f"cmake --build failed (rc={build.returncode}):\n"
            f"{build.stderr[-2000:]}"
        )
        return None
    return _existing_cli()


def _find_cli() -> Path:
    if _CACHED_CLI[0] is not None:
        return _CACHED_CLI[0]
    found = _existing_cli()
    if found is None:
        # Explicit escape hatch for bare test runners — see docstring.
        if os.environ.get("JIHAD_FC_STUB_SKIP") == "1":
            pytest.skip(
                "fc_stub_cli not built + JIHAD_FC_STUB_SKIP=1 escape hatch set "
                "(intended for sandboxed CI runners without cmake/ninja)"
            )
            raise AssertionError("unreachable")
        found = _try_build_cli()
    if found is None:
        pytest.fail(
            "fc_stub_cli is missing AND auto-build failed.\n"
            "\n"
            "Manual remediation:\n"
            "    cmake -S embedded -B embedded/build-fc-stub "
            "-DCMAKE_BUILD_TYPE=Release\n"
            "    cmake --build embedded/build-fc-stub --target fc_stub_cli\n"
            "\n"
            f"Build log tail:\n{_CACHED_BUILD_LOG[0]}\n"
            "\n"
            "(R5.12 Gap #5 closure J-R5.12.GAP5.CLI-AUTOBUILD 2026-06-06 turned\n"
            " this from pytest.skip into pytest.fail so the 8 round-trip tests\n"
            " stop silently disappearing from CI. Set JIHAD_FC_STUB_SKIP=1 to\n"
            " fall back to skip on bare runners — but the default is loud fail\n"
            " because DAL-A FC↔ground wire integrity SHOULD block merge.)"
        )
        raise AssertionError("unreachable")
    _CACHED_CLI[0] = found
    return found


def _run_cli(seq_id: int, *extra: str) -> List[Dict[str, Any]]:
    cli = _find_cli()
    result = subprocess.run(
        [str(cli), str(seq_id), *extra],
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, (
        f"CLI failed (rc={result.returncode}): stderr={result.stderr!r}"
    )
    return [json.loads(line) for line in result.stdout.strip().splitlines() if line.strip()]


def _native_command():
    """Return the native ``jihad_py.command`` module or skip."""
    try:
        from m13_py import jihad_py  # type: ignore
        return jihad_py.command
    except (ImportError, AttributeError):
        pytest.skip("jihad_py.command binding unavailable")
        raise AssertionError("unreachable")


# ──────────────────────────────────────────────────────────────────────
# CLI smoke tests — wire-shape integrity
# ──────────────────────────────────────────────────────────────────────


def test_cli_happy_path_emits_three_frames():
    frames = _run_cli(42)
    assert len(frames) == 3
    kinds = [f["kind"] for f in frames]
    assert kinds == ["ack", "exec_start", "exec_done"]
    assert all(f["seq_id"] == 42 for f in frames)
    # Timestamps strictly increasing.
    ts = [f["timestamp_ns"] for f in frames]
    assert ts[0] < ts[1] < ts[2]


def test_cli_nack_injection_emits_single_frame():
    frames = _run_cli(99, "--nack", "thrust_out_of_range")
    assert len(frames) == 1
    assert frames[0]["kind"] == "nack"
    assert frames[0]["seq_id"] == 99
    assert frames[0]["reason"] == "thrust_out_of_range"


def test_cli_exec_fail_injection_emits_ack_execstart_execfail():
    frames = _run_cli(7, "--exec-fail", "sensor_degraded")
    assert len(frames) == 3
    kinds = [f["kind"] for f in frames]
    assert kinds == ["ack", "exec_start", "exec_fail"]
    assert frames[2]["reason"] == "sensor_degraded"


def test_cli_rejects_missing_seq_id():
    cli = _find_cli()
    result = subprocess.run([str(cli)], capture_output=True, text=True, timeout=5)
    assert result.returncode == 2


# ──────────────────────────────────────────────────────────────────────
# Round-trip — FC frames drive the ground CommandVerifier
# ──────────────────────────────────────────────────────────────────────


# Map: FC stub AckKind → ground CommandVerifier method name.
# This is the contract the test is locking in.
ACK_KIND_TO_GROUND_METHOD: Dict[str, str] = {
    "ack":        "mark_acked",
    "nack":       "mark_nack",
    "exec_start": "mark_executing",
    "exec_done":  "mark_completed",
    "exec_fail":  "mark_failed",
}


def _drive_verifier(verifier: Any, frames: List[Dict[str, Any]]) -> str:
    """Walk through FC frames and drive the ground verifier accordingly.

    Returns the final stage name.
    """
    for f in frames:
        method_name = ACK_KIND_TO_GROUND_METHOD[f["kind"]]
        method = getattr(verifier, method_name)
        if method_name in ("mark_acked", "mark_executing", "mark_completed"):
            method(f["timestamp_ns"])
        else:  # mark_nack / mark_failed take (ts, reason)
            method(f["timestamp_ns"], f["reason"] or "fc_reported")
    return verifier.stage().name


def test_round_trip_happy_path_reaches_completed():
    cmd = _native_command()
    verifier = cmd.CommandVerifier(101)
    # Ground drives Loaded → Uplinked first.
    verifier.mark_uplinked(0)
    assert verifier.stage().name == "Uplinked"

    frames = _run_cli(101)
    final = _drive_verifier(verifier, frames)
    assert final == "Completed"


def test_round_trip_nack_reaches_nack_terminal():
    cmd = _native_command()
    verifier = cmd.CommandVerifier(102)
    verifier.mark_uplinked(0)

    frames = _run_cli(102, "--nack", "fc_thrust_check_failed")
    final = _drive_verifier(verifier, frames)
    assert final == "Nack"


def test_round_trip_exec_fail_reaches_failed_terminal():
    cmd = _native_command()
    verifier = cmd.CommandVerifier(103)
    verifier.mark_uplinked(0)

    frames = _run_cli(103, "--exec-fail", "imu_health_below_threshold")
    final = _drive_verifier(verifier, frames)
    assert final == "Failed"


def test_round_trip_multiple_commands_isolated_state():
    """Two independent verifiers do not bleed state across commands."""
    cmd = _native_command()
    v1 = cmd.CommandVerifier(201)
    v2 = cmd.CommandVerifier(202)
    v1.mark_uplinked(0)
    v2.mark_uplinked(0)

    frames1 = _run_cli(201)
    frames2 = _run_cli(202, "--nack", "fc_busy")

    assert _drive_verifier(v1, frames1) == "Completed"
    assert _drive_verifier(v2, frames2) == "Nack"


# ──────────────────────────────────────────────────────────────────────
# Contract freshness — guard against silent drift of the ack-kind enum
# ──────────────────────────────────────────────────────────────────────


def test_ack_kinds_match_header_enum():
    """The 5 kinds emitted by the CLI must match the C++ AckKind enum.

    If a future contributor adds a new enum variant without updating
    this map, the round-trip test must fail loudly — silent extension
    of a flight-adjacent contract is forbidden.
    """
    header = (ROOT / "embedded" / "fc_stub" / "include" / "jihad" / "fc_stub"
              / "command_ack_emitter.hpp").read_text(encoding="utf-8")
    enum_kinds = {"Ack", "Nack", "ExecStart", "ExecDone", "ExecFail"}
    for variant in enum_kinds:
        assert f"{variant} " in header or f"{variant}\n" in header, (
            f"AckKind variant {variant!r} missing from header"
        )

    # No other variants snuck in.
    import re
    # Match enum body between `enum class AckKind` and the closing `};`.
    match = re.search(
        r"enum class AckKind[^{]*\{([^}]*)\}", header, re.MULTILINE,
    )
    assert match, "could not find AckKind enum block in header"
    body = match.group(1)
    found = set(re.findall(r"^\s*(\w+)\s*=", body, re.MULTILINE))
    assert found == enum_kinds, (
        f"AckKind enum drift — header has {found}, test expects {enum_kinds}. "
        "Update both this test and ACK_KIND_TO_GROUND_METHOD in lockstep."
    )
