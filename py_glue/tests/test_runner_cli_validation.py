"""Regression tests for fail-loud host-runner command lines."""

from __future__ import annotations

import json
from pathlib import Path
import signal
import socket
import subprocess
import time

import pytest


ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "core_cpp" / "build"
BRIDGE = BUILD / "bridge_daemon"
PARITY = BUILD / "parity_runner"
FLEET = BUILD / "fleet_runner"
WASM_RUNNER = ROOT / "core_cpp" / "src" / "wasm" / "parity_runner.mjs"


def _require(binary: Path) -> None:
    if not binary.exists():
        pytest.skip(f"{binary.name} is not built")


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--steps=abc"], "--steps must be an integer"),
        (["--steps=0"], "--steps must be an integer"),
        (["--dt=nan"], "--dt must be finite"),
        (["--cmd=1,2,3"], "--cmd requires exactly four"),
        (["--cmd=1,2,nope,4"], "--cmd values must be finite"),
        (["--bogus"], "unknown argument"),
    ],
)
def test_native_parity_runner_rejects_bad_arguments(
    args: list[str], message: str
) -> None:
    _require(PARITY)
    result = subprocess.run(
        [str(PARITY), *args],
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=3,
        check=False,
    )
    assert result.returncode == 2
    assert message in result.stderr
    assert result.stdout == ""


def test_native_parity_runner_valid_arguments_emit_json() -> None:
    _require(PARITY)
    result = subprocess.run(
        [str(PARITY), "--steps=1", "--dt=0.01", "--cmd=0,0,0,0"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=3,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["t"] == pytest.approx(0.01)


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--ticks", "abc"], "--ticks must be an integer"),
        (["--ticks", "-5"], "--ticks must be an integer"),
        (["--ws-port", "99999"], "--ws-port must be an integer"),
        (["--ws-port", "abc"], "--ws-port must be an integer"),
    ],
)
def test_bridge_daemon_rejects_bad_numeric_arguments(
    args: list[str], message: str
) -> None:
    _require(BRIDGE)
    result = subprocess.run(
        [str(BRIDGE), *args, "--silent"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=3,
        check=False,
    )
    assert result.returncode == 2
    assert message in result.stderr


def test_bridge_ticks_zero_stops_cleanly_on_signal() -> None:
    _require(BRIDGE)
    process = subprocess.Popen(
        [str(BRIDGE), "--ticks", "0", "--silent"],
        cwd=ROOT,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        time.sleep(0.1)
        process.send_signal(signal.SIGTERM)
        stdout, stderr = process.communicate(timeout=3)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    assert process.returncode == 0, stderr
    payload = json.loads(stdout)
    assert payload["stop_reason"] == "signal"


def test_bridge_finite_synthetic_run_uses_producer_completion() -> None:
    _require(BRIDGE)
    result = subprocess.run(
        [str(BRIDGE), "--ticks", "20", "--silent"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=3,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    payload = json.loads(result.stdout)
    assert payload["stop_reason"] == "producer_complete"
    assert payload["synthetic_cmds_attempted"] == 20
    assert payload["synthetic_cmds_enqueued"] + payload["cmds_dropped"] == 20
    assert payload["cmds_received"] == payload["synthetic_cmds_enqueued"]
    assert payload["fb_consumed"] is not None


def test_bridge_ws_start_failure_exits_nonzero_immediately() -> None:
    _require(BRIDGE)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as blocker:
        blocker.bind(("127.0.0.1", 0))
        blocker.listen(1)
        port = blocker.getsockname()[1]
        result = subprocess.run(
            [str(BRIDGE), "--ws-port", str(port), "--silent"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            timeout=3,
            check=False,
        )
    assert result.returncode == 1
    assert "failed" in result.stderr
    assert result.stdout == ""


def test_bridge_ws_mode_honors_explicit_tick_limit() -> None:
    _require(BRIDGE)
    result = subprocess.run(
        [str(BRIDGE), "--ws-port", "0", "--ticks", "5", "--silent"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=3,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    payload = json.loads(result.stdout)
    assert payload["stop_reason"] == "tick_limit"
    assert payload["tick_count"] == 5
    assert payload["fb_consumed"] is None


def test_fleet_runner_rejects_bad_steps_before_loading_catalog() -> None:
    _require(FLEET)
    result = subprocess.run(
        [str(FLEET), "--rocket=unused", "--steps=abc"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=3,
        check=False,
    )
    assert result.returncode == 2
    assert "--steps must be an integer" in result.stderr


@pytest.mark.parametrize(
    ("argument", "message"),
    [
        ("--steps=abc", "--steps must be an integer"),
        ("--dt=0x10", "--dt must be a finite decimal number"),
        ("--cmd=1,2,,4", "--cmd must be a finite decimal number"),
        ("--cmd=1,2,0x10,4", "--cmd must be a finite decimal number"),
    ],
)
def test_wasm_parity_runner_rejects_bad_arguments_before_module_import(
    argument: str, message: str
) -> None:
    result = subprocess.run(
        ["node", str(WASM_RUNNER), argument],
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=3,
        check=False,
    )
    assert result.returncode == 2
    assert message in result.stderr
