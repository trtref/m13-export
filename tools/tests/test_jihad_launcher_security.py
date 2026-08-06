"""Security regressions for the local full-stack launcher."""
from __future__ import annotations

import os
import sqlite3
import stat
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
LAUNCHER = ROOT / "tools" / "app" / "jihad.sh"


def _launcher_env() -> dict[str, str]:
    env = dict(os.environ)
    for key in (
        "JIHAD_AUTH_SECRET",
        "JIHAD_BOOTSTRAP_OPERATOR_PASSWORD",
        "JIHAD_AUDIT_SIGNING_KEY",
    ):
        env.pop(key, None)
    return env


def _run_ensure(run_dir: Path) -> subprocess.CompletedProcess[str]:
    script = f"""
source {LAUNCHER!s}
RUN_DIR={run_dir!s}
AUTH_SECRET_FILE="$RUN_DIR/auth.secret"
AUTH_OPERATOR_PASSWORD_FILE="$RUN_DIR/operator.password"
AUTH_DB_FILE="$RUN_DIR/auth.sqlite3"
AUDIT_SIGNING_KEY_FILE="$RUN_DIR/audit-signing-key.base64"
AUDIT_DB_FILE="$RUN_DIR/audit_chain.db"
JIHAD_AUTH_DB_PATH="$AUTH_DB_FILE"
JIHAD_AUDIT_DB_PATH="$AUDIT_DB_FILE"
export JIHAD_AUTH_DB_PATH JIHAD_AUDIT_DB_PATH
_ensure_local_auth
"""
    return subprocess.run(
        ["bash", "-c", script],
        cwd=ROOT,
        env=_launcher_env(),
        text=True,
        capture_output=True,
        check=False,
    )


def test_first_start_creates_owner_only_identity_material(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"

    result = _run_ensure(run_dir)

    assert result.returncode == 0, result.stderr
    assert stat.S_IMODE(run_dir.stat().st_mode) == 0o700
    for filename in (
        "auth.secret",
        "operator.password",
        "audit-signing-key.base64",
    ):
        path = run_dir / filename
        assert path.is_file()
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_existing_users_without_password_file_fail_loud(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    database = run_dir / "auth.sqlite3"
    with sqlite3.connect(database) as conn:
        conn.execute(
            """CREATE TABLE auth_users (
                username TEXT PRIMARY KEY,
                disabled INTEGER NOT NULL DEFAULT 0
            )"""
        )
        conn.execute(
            "INSERT INTO auth_users(username, disabled) VALUES ('operator', 0)"
        )

    result = _run_ensure(run_dir)

    assert result.returncode != 0
    assert "identity database has users" in result.stderr
    assert not (run_dir / "operator.password").exists()


def test_stale_native_extension_is_rebuilt_before_start(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    calls = tmp_path / "cmake.calls"
    script = f"""
source {LAUNCHER!s}
RUN_DIR={run_dir!s}
attempt=0
python3() {{
  if [ "$1" = "-c" ]; then
    attempt=$((attempt + 1))
    if [ "$attempt" -eq 1 ]; then
      echo "RuntimeError: jihad_py native ABI fingerprint mismatch" >&2
      return 1
    fi
    return 0
  fi
  command python3 "$@"
}}
cmake() {{ printf '%s\n' "$*" >> {calls!s}; return 0; }}
ninja() {{ return 0; }}
_low_impact_build() {{ "$@"; }}
_ensure_native_extension
"""

    result = subprocess.run(
        ["bash", "-c", script],
        cwd=ROOT,
        env=_launcher_env(),
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    recorded = calls.read_text(encoding="utf-8")
    assert "-S py_glue -B py_glue/build" in recorded
    assert "-DCMAKE_CXX_FLAGS_RELEASE=-O3 -DNDEBUG" in recorded
    assert "-DJIHAD_REFERENCE_FAST_RUNNER=ON" in recorded
    assert "--build py_glue/build --target jihad_py" in recorded
    assert "--parallel 1" in recorded
    assert "matches the current source fingerprint" in result.stdout


def test_unrelated_native_import_failure_does_not_trigger_rebuild(
    tmp_path: Path,
) -> None:
    run_dir = tmp_path / "run"
    calls = tmp_path / "cmake.calls"
    script = f"""
source {LAUNCHER!s}
RUN_DIR={run_dir!s}
python3() {{ echo "ImportError: dependency exploded" >&2; return 1; }}
cmake() {{ printf '%s\n' "$*" >> {calls!s}; return 0; }}
ninja() {{ return 0; }}
_ensure_native_extension
"""

    result = subprocess.run(
        ["bash", "-c", script],
        cwd=ROOT,
        env=_launcher_env(),
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode != 0
    assert "native Python extension import failed" in result.stderr
    assert not calls.exists()


def test_backend_reload_scope_excludes_tests_and_has_bounded_shutdown() -> None:
    source = LAUNCHER.read_text(encoding="utf-8")

    assert "--reload-dir py_glue/m13_py" in source
    assert "--reload-dir py_glue\n" not in source
    assert "--timeout-graceful-shutdown 5" in source
