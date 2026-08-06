"""Regression tests for the local full-stack launcher."""

from __future__ import annotations

import subprocess
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
LAUNCHER = REPO_ROOT / "tools" / "app" / "jihad.sh"


def _run_sourced(script: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", "-c", f"source {LAUNCHER!s}\n{script}"],
        cwd=REPO_ROOT,
        check=False,
        text=True,
        capture_output=True,
    )


def test_cleanup_instance_kills_groups_then_frees_both_ports() -> None:
    result = _run_sourced(
        """
_kill_pidfile() { printf 'pid:%s\\n' "$1"; }
_free_port() { printf 'port:%s\\n' "$1"; }
_cleanup_instance
"""
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        f"pid:{REPO_ROOT}/.run/codegen.pid",
        f"pid:{REPO_ROOT}/.run/frontend.pid",
        f"pid:{REPO_ROOT}/.run/backend.pid",
        "port:5173",
        "port:8000",
    ]


def test_stop_cleans_frontend_only_half_stack() -> None:
    result = _run_sourced(
        """
_backend_up() { return 1; }
_frontend_up() { return 0; }
_cleanup_instance() { printf 'cleaned\\n'; }
_notify() { :; }
cmd_stop
"""
    )

    assert result.returncode == 0, result.stderr
    assert "stopping JIHAD" in result.stdout
    assert "cleaned" in result.stdout
    assert "JIHAD stopped" in result.stdout


def test_stop_cleans_backend_only_half_stack() -> None:
    result = _run_sourced(
        """
_backend_up() { return 0; }
_frontend_up() { return 1; }
_cleanup_instance() { printf 'cleaned\\n'; }
_notify() { :; }
cmd_stop
"""
    )

    assert result.returncode == 0, result.stderr
    assert "cleaned" in result.stdout


def test_stop_cleans_stale_codegen_pid_when_ports_are_down(tmp_path: Path) -> None:
    stale_pid = tmp_path / "codegen.pid"
    stale_pid.write_text("12345\n", encoding="utf-8")
    result = _run_sourced(
        f"""
BACKEND_PID_FILE={tmp_path / "backend.pid"}
FRONTEND_PID_FILE={tmp_path / "frontend.pid"}
CODEGEN_PID_FILE={stale_pid}
_backend_up() {{ return 1; }}
_frontend_up() {{ return 1; }}
_cleanup_instance() {{ printf 'cleaned\\n'; }}
_notify() {{ :; }}
cmd_stop
"""
    )

    assert result.returncode == 0, result.stderr
    assert "cleaned" in result.stdout


def test_stop_is_noop_only_when_ports_and_pid_files_are_all_absent(
    tmp_path: Path,
) -> None:
    result = _run_sourced(
        f"""
BACKEND_PID_FILE={tmp_path / "backend.pid"}
FRONTEND_PID_FILE={tmp_path / "frontend.pid"}
CODEGEN_PID_FILE={tmp_path / "codegen.pid"}
_backend_up() {{ return 1; }}
_frontend_up() {{ return 1; }}
_cleanup_instance() {{ printf 'unexpected-cleanup\\n'; }}
cmd_stop
"""
    )

    assert result.returncode == 0, result.stderr
    assert "already stopped" in result.stdout
    assert "unexpected-cleanup" not in result.stdout


def test_verify_preflight_regenerates_stale_wasm_without_running_fleet_campaign(
    tmp_path: Path,
) -> None:
    calls = tmp_path / "python.calls"
    result = _run_sourced(
        f"""
RUN_DIR={tmp_path / 'run'}
wasm_checks=0
python3() {{
  printf '%s\n' "$*" >> {calls}
  case "$*" in
    "tools/check_wasm_freshness.py --check")
      wasm_checks=$((wasm_checks + 1))
      [ "$wasm_checks" -gt 1 ]
      return
      ;;
  esac
  return 0
}}
_ensure_verify_preflight
"""
    )

    assert result.returncode == 0, result.stderr
    assert calls.read_text(encoding="utf-8").splitlines() == [
        "tools/check_wasm_freshness.py --check",
        "tools/deploy_wasm.py",
        "tools/check_wasm_freshness.py --check",
        "-c from m13_py.server import verify; verify._load_all_from_db()",
    ]


def test_verify_preflight_fails_before_ui_on_corrupt_store(
    tmp_path: Path,
) -> None:
    result = _run_sourced(
        f"""
RUN_DIR={tmp_path / 'run'}
python3() {{
  if [ "$1" = "-c" ]; then
    echo "VerifyRecordCorruptError: signed evidence changed" >&2
    return 1
  fi
  return 0
}}
_ensure_verify_preflight
"""
    )

    assert result.returncode != 0
    assert "Verify durable-evidence preflight failed" in result.stderr
    assert "VerifyRecordCorruptError" in result.stderr


def test_start_runs_verify_preflight_after_native_sync() -> None:
    source = LAUNCHER.read_text(encoding="utf-8")
    start_body = source.split("cmd_start() {", 1)[1].split("cmd_stop() {", 1)[0]

    running_branch = start_body.split("if _stack_up; then", 1)[1].split(
        "# Clean up any half-dead previous instance", 1
    )[0]
    assert "_ensure_verify_preflight" in running_branch
    assert "cmd_restart" in running_branch
    fresh_start_body = start_body.split(
        "# Clean up any half-dead previous instance", 1
    )[1]
    assert fresh_start_body.index("_ensure_native_extension") < fresh_start_body.index(
        "_ensure_verify_preflight"
    )
    assert fresh_start_body.index("_ensure_verify_preflight") < fresh_start_body.index(
        "starting backend"
    )
