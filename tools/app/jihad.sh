#!/usr/bin/env bash
# =============================================================================
# JIHAD — one-icon control for the full stack (local machine, not a distributable).
#
# Open the "JIHAD" icon → it starts the system THE RIGHT WAY:
#   codegen → backend (:8000) → wait until /api/health is OK →
#   frontend (:5173) → wait until ready → open a clean app window.
#
# The "Stop JIHAD" icon → stops the system THE RIGHT WAY:
#   kills the whole process group (incl. the uvicorn --reload worker that
#   otherwise orphans and holds the port) → frees both ports.
#
# Commands (also usable from a terminal):
#   tools/app/jihad.sh start     start everything, wait until healthy, open the app
#   tools/app/jihad.sh stop      stop everything, free the ports
#   tools/app/jihad.sh restart   stop + start
#   tools/app/jihad.sh status    is it running? (ports + health)
#   tools/app/jihad.sh toggle    start if down, stop if up
#   tools/app/jihad.sh logs      live-tail backend + frontend logs
#   tools/app/jihad.sh open      just open the app window
#
# Servers run detached (setsid) with logs under .run/, so closing the
# terminal / app window does NOT kill them — only `stop` does.
# =============================================================================
set -uo pipefail

# --- locate the repo (this script lives in <repo>/tools/app/) ----------------
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
cd "$REPO_ROOT"

# --- config (override via env) ----------------------------------------------
BACKEND_PORT="${JIHAD_BACKEND_PORT:-8000}"
FRONTEND_PORT="${JIHAD_FRONTEND_PORT:-5173}"
APP_URL="http://127.0.0.1:${FRONTEND_PORT}"
HEALTH_URL="http://127.0.0.1:${BACKEND_PORT}/api/health"

RUN_DIR="$REPO_ROOT/.run"
BACKEND_PID_FILE="$RUN_DIR/backend.pid"
FRONTEND_PID_FILE="$RUN_DIR/frontend.pid"
CODEGEN_PID_FILE="$RUN_DIR/codegen.pid"
BACKEND_LOG="$RUN_DIR/backend.log"
FRONTEND_LOG="$RUN_DIR/frontend.log"
CODEGEN_LOG="$RUN_DIR/codegen.log"
AUTH_SECRET_FILE="$RUN_DIR/auth.secret"
AUTH_OPERATOR_PASSWORD_FILE="$RUN_DIR/operator.password"
AUTH_DB_FILE="$RUN_DIR/auth.sqlite3"
AUDIT_SIGNING_KEY_FILE="$RUN_DIR/audit-signing-key.base64"
AUDIT_DB_FILE="$RUN_DIR/audit_chain.db"

# Runtime identity is fail-closed. The launcher creates unique, owner-readable
# local credentials on first start; there is no repository-known password or
# HMAC fallback. Sessions stay bounded and can be revoked server-side.
export JIHAD_AUTH_MODE="${JIHAD_AUTH_MODE:-development}"
export JIHAD_AUTH_TTL="${JIHAD_AUTH_TTL:-3600}"
export JIHAD_AUTH_DB_PATH="${JIHAD_AUTH_DB_PATH:-$AUTH_DB_FILE}"
export JIHAD_AUDIT_DB_PATH="${JIHAD_AUDIT_DB_PATH:-$AUDIT_DB_FILE}"

BACKEND_HEALTH_TIMEOUT="${JIHAD_BACKEND_TIMEOUT:-60}"
FRONTEND_READY_TIMEOUT="${JIHAD_FRONTEND_TIMEOUT:-90}"
NATIVE_BUILD_JOBS="${JIHAD_NATIVE_BUILD_JOBS:-1}"

# Chromeless "app window" browsers, in order of preference. The app opens in
# its own window (no tabs / address bar) so it feels like a native app, and
# uses your real Chromium/Chrome so Cesium + WebGL run at full speed.
_APP_BROWSERS=(google-chrome google-chrome-stable chromium chromium-browser \
               brave-browser microsoft-edge-stable microsoft-edge vivaldi-stable)

# The app window opens in its OWN isolated browser profile (not your everyday
# browser). Why: a clean profile means a fresh, predictable start — it asks for
# login once then remembers you, and it never shows drafts/tabs from your other
# browsing. It also keeps the app out of a cluttered main browser (faster).
# The profile persists here so your session survives restarts.
JIHAD_APP_PROFILE="${JIHAD_APP_PROFILE:-$HOME/.local/share/jihad-app/profile}"

# --- colors (respect NO_COLOR / non-tty) ------------------------------------
if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then
  C_RESET=$'\033[0m'; C_BOLD=$'\033[1m'; C_DIM=$'\033[2m'
  C_GREEN=$'\033[32m'; C_RED=$'\033[31m'; C_YELLOW=$'\033[33m'; C_CYAN=$'\033[36m'
else
  C_RESET=; C_BOLD=; C_DIM=; C_GREEN=; C_RED=; C_YELLOW=; C_CYAN=
fi

log()  { printf '%s[jihad]%s %s\n' "$C_CYAN" "$C_RESET" "$*"; }
ok()   { printf '%s[jihad]%s %s%s%s\n' "$C_CYAN" "$C_RESET" "$C_GREEN" "$*" "$C_RESET"; }
warn() { printf '%s[jihad]%s %s%s%s\n' "$C_CYAN" "$C_RESET" "$C_YELLOW" "$*" "$C_RESET"; }
err()  { printf '%s[jihad]%s %s%s%s\n' "$C_CYAN" "$C_RESET" "$C_RED" "$*" "$C_RESET" >&2; }

# Desktop notification (so the icon gives feedback without a terminal).
_notify()      { command -v notify-send >/dev/null 2>&1 && notify-send -a "JIHAD" "$1" "${2:-}" 2>/dev/null || true; }
_notify_error(){ command -v notify-send >/dev/null 2>&1 && notify-send -u critical -a "JIHAD" "$1" "${2:-}" 2>/dev/null || true; }

# =============================================================================
# low-level helpers
# =============================================================================

# Is a TCP port accepting connections on localhost?
_port_open() {
  (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null && { exec 3>&- 3<&-; return 0; }
  return 1
}

# Does the backend answer /api/health with 200? (python3 is always present —
# the backend needs it — so we avoid a hard curl dependency.)
_health_ok() {
  python3 - "$HEALTH_URL" <<'PY' 2>/dev/null
import sys, urllib.request
try:
    with urllib.request.urlopen(sys.argv[1], timeout=2) as r:
        sys.exit(0 if r.status == 200 else 1)
except Exception:
    sys.exit(1)
PY
}

_pid_alive()   { [ -n "${1:-}" ] && kill -0 "$1" 2>/dev/null; }
_backend_up()  { _health_ok; }
_frontend_up() { _port_open "$FRONTEND_PORT"; }
_stack_up()    { _backend_up && _frontend_up; }

# Native pybind compilation is memory-heavy (the binding translation unit is
# intentionally large).  App startup must not compete with the editor by
# launching several compiler/linker processes at once.  Keep the default at a
# single low-priority job; an operator may opt in to more parallelism explicitly.
_low_impact_build() {
  local -a scheduler=(nice -n 15)
  if command -v ionice >/dev/null 2>&1; then
    scheduler+=(ionice -c3)
  fi
  "${scheduler[@]}" "$@"
}

_ensure_native_extension() {
  local native_import_log="$RUN_DIR/native-import.log"
  local native_error
  mkdir -p "$RUN_DIR"
  chmod 700 "$RUN_DIR"

  if PYTHONPATH=py_glue python3 -c 'import m13_py' \
      2>"$native_import_log"; then
    return 0
  fi

  native_error="$(<"$native_import_log")"
  case "$native_error" in
    *"native ABI fingerprint mismatch"*|*"No module named 'jihad_py'"*)
      log "native Python extension is absent or stale; rebuilding jihad_py…"
      if ! command -v cmake >/dev/null 2>&1 \
         || ! command -v ninja >/dev/null 2>&1; then
        err "cmake and ninja are required to rebuild the native Python extension"
        return 1
      fi
      mkdir -p "$RUN_DIR/ccache" "$RUN_DIR/ccache-tmp"
      chmod 700 "$RUN_DIR/ccache" "$RUN_DIR/ccache-tmp"
      if ! [[ "$NATIVE_BUILD_JOBS" =~ ^[1-9][0-9]*$ ]]; then
        err "JIHAD_NATIVE_BUILD_JOBS must be a positive integer"
        return 1
      fi
      if ! _low_impact_build cmake -S py_glue -B py_glue/build -GNinja \
            -DCMAKE_BUILD_TYPE=Release \
            "-DCMAKE_CXX_FLAGS_RELEASE=-O3 -DNDEBUG" \
            -DJIHAD_REFERENCE_FAST_RUNNER=ON \
         || ! CCACHE_DIR="$RUN_DIR/ccache" \
              CCACHE_TEMPDIR="$RUN_DIR/ccache-tmp" \
              MALLOC_ARENA_MAX=2 \
              _low_impact_build cmake --build py_glue/build \
                --target jihad_py --parallel "$NATIVE_BUILD_JOBS"; then
        err "native Python extension rebuild failed"
        return 1
      fi
      if ! PYTHONPATH=py_glue python3 -c 'import m13_py' \
          2>"$native_import_log"; then
        err "rebuilt native Python extension still fails its ABI check"
        tail -n 20 "$native_import_log" 2>/dev/null | sed 's/^/    /'
        return 1
      fi
      ok "native Python extension matches the current source fingerprint"
      ;;
    *)
      err "native Python extension import failed"
      tail -n 20 "$native_import_log" 2>/dev/null | sed 's/^/    /'
      return 1
      ;;
  esac
}

_ensure_verify_preflight() {
  local wasm_log="$RUN_DIR/verify-wasm-preflight.log"
  local store_log="$RUN_DIR/verify-store-preflight.log"
  mkdir -p "$RUN_DIR"
  : > "$wasm_log"
  : > "$store_log"

  log "checking Verify runtime artifacts and durable evidence…"
  if ! PYTHONPATH=py_glue python3 tools/check_wasm_freshness.py --check \
      >>"$wasm_log" 2>&1; then
    log "published WASM is stale; rebuilding it from current physics…"
    if ! PYTHONPATH=py_glue python3 tools/deploy_wasm.py \
        >>"$wasm_log" 2>&1 \
       || ! PYTHONPATH=py_glue python3 tools/check_wasm_freshness.py --check \
        >>"$wasm_log" 2>&1; then
      err "Verify WASM synchronization failed"
      tail -n 20 "$wasm_log" 2>/dev/null | sed 's/^/    /' >&2
      return 1
    fi
  fi

  # Stage 5 previously discovered corrupt signed evidence only on its first
  # POST. Authenticate the complete durable store before opening the browser,
  # while preserving Rule #13's fail-closed behaviour for any bad row.
  if ! PYTHONPATH=py_glue python3 -c \
      'from m13_py.server import verify; verify._load_all_from_db()' \
      >>"$store_log" 2>&1; then
    err "Verify durable-evidence preflight failed"
    tail -n 20 "$store_log" 2>/dev/null | sed 's/^/    /' >&2
    return 1
  fi

  # Fleet profiles are intentionally not regenerated here. Their v3 scoped
  # identities are checked per selected rocket by Stage 5 readiness, so app
  # startup never launches an unrelated full-fleet physical campaign.
  ok "Verify preflight is fresh (native/WASM/store)"
}

_auth_db_has_enabled_users() {
  python3 - "$JIHAD_AUTH_DB_PATH" <<'PY'
import sqlite3
import sys

try:
    uri = f"file:{sys.argv[1]}?mode=ro"
    with sqlite3.connect(uri, uri=True) as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM auth_users WHERE disabled=0"
        ).fetchone()[0]
except sqlite3.OperationalError as exc:
    if "no such table" in str(exc):
        sys.exit(1)
    print(f"cannot inspect existing identity database: {type(exc).__name__}", file=sys.stderr)
    sys.exit(2)
except sqlite3.Error as exc:
    print(f"cannot inspect existing identity database: {type(exc).__name__}", file=sys.stderr)
    sys.exit(2)
sys.exit(0 if count else 1)
PY
}

_ensure_local_auth() {
  mkdir -p "$RUN_DIR"
  chmod 700 "$RUN_DIR"
  umask 077

  if [ -e "$AUTH_DB_FILE" ]; then
    chmod 600 "$AUTH_DB_FILE"
  fi

  if [ -z "${JIHAD_AUTH_SECRET:-}" ]; then
    if [ ! -s "$AUTH_SECRET_FILE" ]; then
      python3 - "$AUTH_SECRET_FILE" <<'PY'
import pathlib, secrets, sys
path = pathlib.Path(sys.argv[1])
path.write_text(secrets.token_urlsafe(48), encoding="ascii")
path.chmod(0o600)
PY
    fi
    JIHAD_AUTH_SECRET="$(<"$AUTH_SECRET_FILE")"
    export JIHAD_AUTH_SECRET
  fi

  if [ -z "${JIHAD_BOOTSTRAP_OPERATOR_PASSWORD:-}" ]; then
    if [ -s "$JIHAD_AUTH_DB_PATH" ] \
       && [ ! -s "$AUTH_OPERATOR_PASSWORD_FILE" ]; then
      _auth_db_has_enabled_users
      local identity_db_status=$?
      if [ "$identity_db_status" -eq 0 ]; then
        err "identity database has users but .run/operator.password is missing"
        err "restore the original password file or reset the operator password through an authenticated administrator"
        return 1
      fi
      if [ "$identity_db_status" -eq 2 ]; then
        return 1
      fi
    fi
    if [ ! -s "$AUTH_OPERATOR_PASSWORD_FILE" ]; then
      python3 - "$AUTH_OPERATOR_PASSWORD_FILE" <<'PY'
import pathlib, secrets, sys
path = pathlib.Path(sys.argv[1])
path.write_text(secrets.token_urlsafe(24), encoding="ascii")
path.chmod(0o600)
PY
    fi
    JIHAD_BOOTSTRAP_OPERATOR_PASSWORD="$(<"$AUTH_OPERATOR_PASSWORD_FILE")"
    export JIHAD_BOOTSTRAP_OPERATOR_PASSWORD
  fi

  if [ -z "${JIHAD_AUDIT_SIGNING_KEY:-}" ] \
     && [ -s "$JIHAD_AUDIT_DB_PATH" ] \
     && [ ! -s "$AUDIT_SIGNING_KEY_FILE" ]; then
    err "audit database exists but its signing key is missing: $JIHAD_AUDIT_DB_PATH"
    err "restore the original key or archive the database before starting a new chain"
    return 1
  fi

  if [ -z "${JIHAD_AUDIT_SIGNING_KEY:-}" ]; then
    if [ ! -s "$AUDIT_SIGNING_KEY_FILE" ]; then
      python3 - "$AUDIT_SIGNING_KEY_FILE" <<'PY'
import base64, pathlib, secrets, sys
path = pathlib.Path(sys.argv[1])
path.write_text(base64.b64encode(secrets.token_bytes(32)).decode("ascii"), encoding="ascii")
path.chmod(0o600)
PY
    fi
    JIHAD_AUDIT_SIGNING_KEY="$(<"$AUDIT_SIGNING_KEY_FILE")"
    export JIHAD_AUDIT_SIGNING_KEY
  fi

  [ "${#JIHAD_AUTH_SECRET}" -ge 32 ] || {
    err "JIHAD_AUTH_SECRET must contain at least 32 characters"
    return 1
  }
  [ "${#JIHAD_BOOTSTRAP_OPERATOR_PASSWORD}" -ge 12 ] || {
    err "operator bootstrap password must contain at least 12 characters"
    return 1
  }

  if [ -e "$JIHAD_AUDIT_DB_PATH" ]; then
    chmod 600 "$JIHAD_AUDIT_DB_PATH"
  fi
}

# Spawn a command in its own session (new process group) so we can later kill
# the whole tree — including uvicorn's --reload worker — with one signal.
# $1 pid-file  $2 log-file  $3 human-name  $4.. command
_spawn() {
  local pidfile="$1" logfile="$2" name="$3"; shift 3
  : > "$logfile"
  # `$$` inside the new session is the group leader; `exec` keeps that PID.
  setsid bash -c '
    echo $$ > "'"$pidfile"'"
    cd "'"$REPO_ROOT"'"
    exec "$@"
  ' _ "$@" >>"$logfile" 2>&1 < /dev/null &
  local i
  for i in 1 2 3 4 5 6 7 8 9 10; do
    [ -s "$pidfile" ] && break
    sleep 0.1
  done
  log "started $name (pid $(cat "$pidfile" 2>/dev/null || echo '?')) → ${logfile#"$REPO_ROOT"/}"
}

# Kill a process group recorded in a pid-file (TERM, then KILL), then remove it.
_kill_pidfile() {
  local pidfile="$1" pid i
  [ -f "$pidfile" ] || return 0
  pid="$(cat "$pidfile" 2>/dev/null || true)"
  if [ -n "$pid" ]; then
    kill -TERM "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true
    for i in $(seq 1 50); do _pid_alive "$pid" || break; sleep 0.1; done
    kill -KILL "-$pid" 2>/dev/null || kill -KILL "$pid" 2>/dev/null || true
  fi
  rm -f "$pidfile"
}

# Free a port even if the pid-files missed something (orphan reload worker).
_free_port() { command -v fuser >/dev/null 2>&1 && fuser -k "$1/tcp" 2>/dev/null || true; }

# Remove both launcher-owned process groups and any orphan that still owns one
# of the two fixed local ports.  Keeping this in one helper prevents `start`
# and `stop` from disagreeing about what a "half-dead" stack means.
_cleanup_instance() {
  _kill_pidfile "$CODEGEN_PID_FILE"
  _kill_pidfile "$FRONTEND_PID_FILE"
  _kill_pidfile "$BACKEND_PID_FILE"
  _free_port "$FRONTEND_PORT"
  _free_port "$BACKEND_PORT"
}

# Open the UI as a chromeless app window; fall back to the default browser.
_open_app_window() {
  local url="$1" b
  mkdir -p "$JIHAD_APP_PROFILE"
  for b in "${_APP_BROWSERS[@]}"; do
    if command -v "$b" >/dev/null 2>&1; then
      # Dedicated profile → clean, isolated, single-window app experience.
      setsid "$b" --app="$url" \
        --user-data-dir="$JIHAD_APP_PROFILE" \
        --no-first-run --no-default-browser-check --start-maximized \
        >/dev/null 2>&1 < /dev/null &
      log "opened app window via $b (isolated profile)"
      return 0
    fi
  done
  if command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$url" >/dev/null 2>&1 &
    log "opened $url in your default browser"
  else
    warn "couldn't auto-open a browser — visit: $url"
  fi
}

# Wait until a predicate succeeds, with a live spinner. $1 timeout(s) $2 label $3.. predicate
_wait_for() {
  local timeout="$1" label="$2"; shift 2
  local deadline=$(( $(date +%s) + timeout ))
  local spin='|/-\' i=0
  printf '%s[jihad]%s waiting for %s ' "$C_CYAN" "$C_RESET" "$label"
  while [ "$(date +%s)" -lt "$deadline" ]; do
    if "$@"; then
      printf '\r%s[jihad]%s %s%s is ready%s                 \n' "$C_CYAN" "$C_RESET" "$C_GREEN" "$label" "$C_RESET"
      return 0
    fi
    printf '%s\b' "${spin:i++%4:1}"
    sleep 0.4
  done
  printf '\r%s[jihad]%s %s%s did not come up within %ss%s\n' "$C_CYAN" "$C_RESET" "$C_RED" "$label" "$timeout" "$C_RESET"
  return 1
}

# =============================================================================
# commands
# =============================================================================

cmd_start() {
  mkdir -p "$RUN_DIR"

  if ! _ensure_local_auth; then
    _notify_error "JIHAD failed to start" "unsafe identity configuration"
    return 1
  fi

  if _stack_up; then
    log "JIHAD is already running; validating Verify before opening it…"
    if _ensure_verify_preflight; then
      ok "JIHAD is already running — opening the app."
      _open_app_window "$APP_URL"
      return 0
    fi
    warn "the running stack is stale; restarting through the full preflight"
    cmd_restart
    return $?
  fi

  # Clean up any half-dead previous instance before a fresh start.
  _cleanup_instance

  # --- prerequisites --------------------------------------------------------
  if ! command -v python3 >/dev/null 2>&1; then err "python3 not found"; _notify_error "JIHAD failed to start" "python3 not found"; return 1; fi
  if ! command -v npm >/dev/null 2>&1; then err "npm not found (install Node.js 18+)"; _notify_error "JIHAD failed to start" "npm not found"; return 1; fi
  if ! python3 -c 'import uvicorn' 2>/dev/null; then
    err "uvicorn not installed — run: python3 -m pip install -r requirements.txt"
    _notify_error "JIHAD failed to start" "uvicorn not installed"
    return 1
  fi
  if [ ! -d "$REPO_ROOT/web/node_modules" ]; then
    log "installing frontend deps (first run only)…"
    (cd "$REPO_ROOT/web" && npm ci --no-audit --no-fund) || { err "npm ci failed"; _notify_error "JIHAD failed to start" "npm ci failed"; return 1; }
  fi

  # --- 0) regenerate derived code (fail-loud, matches web/dev.sh) -----------
  log "generating derived code (MDB + enums)…"
  if ! PYTHONPATH=py_glue python3 tools/mdb_codegen.py --quiet \
     || ! PYTHONPATH=py_glue python3 tools/enum_codegen.py \
     || ! PYTHONPATH=py_glue python3 tools/cpp_enum_codegen.py; then
    err "code generation failed — fix the source (MDB.yaml / enum YAML) and retry"
    _notify_error "JIHAD failed to start" "code generation failed"
    return 1
  fi

  # Fail before binding a socket if the compiled pybind module does not match
  # the current headers/bindings. When the mismatch is recoverable, rebuild
  # only the jihad_py target instead of launching a reload parent whose worker
  # immediately dies and leaves the browser waiting on a dead port.
  if ! _ensure_native_extension; then
    _notify_error "JIHAD failed to start" "native extension is stale or invalid"
    return 1
  fi

  # Stage 5 consumes generated physics artifacts and signed durable evidence.
  # Synchronize/validate them now so stale state cannot hide until the operator
  # reaches Verify and presses Run.
  if ! _ensure_verify_preflight; then
    _notify_error "JIHAD failed to start" "Verify preflight failed"
    return 1
  fi

  # --- 1) backend -----------------------------------------------------------
  log "starting backend on :$BACKEND_PORT …"
  _spawn "$BACKEND_PID_FILE" "$BACKEND_LOG" "backend" \
    env PYTHONPATH=py_glue \
    python3 -m uvicorn m13_py.server:app \
      --host 127.0.0.1 --port "$BACKEND_PORT" \
      --reload --reload-dir py_glue/m13_py \
      --timeout-graceful-shutdown 5

  if ! _wait_for "$BACKEND_HEALTH_TIMEOUT" "backend" _backend_up; then
    err "backend failed to start. Last lines of ${BACKEND_LOG#"$REPO_ROOT"/}:"
    tail -n 20 "$BACKEND_LOG" 2>/dev/null | sed 's/^/    /'
    _notify_error "JIHAD backend failed" "See .run/backend.log"
    cmd_stop >/dev/null 2>&1
    return 1
  fi

  if [ -f "$AUTH_OPERATOR_PASSWORD_FILE" ]; then
    log "operator password: ${AUTH_OPERATOR_PASSWORD_FILE#"$REPO_ROOT"/} (mode 0600)"
  fi

  # --- 1b) codegen watcher (YAML → code hot-reload; non-fatal) --------------
  _spawn "$CODEGEN_PID_FILE" "$CODEGEN_LOG" "codegen-watch" \
    env PYTHONPATH=py_glue python3 tools/dev_codegen_watch.py --no-initial

  # --- 2) frontend ----------------------------------------------------------
  log "starting frontend on :$FRONTEND_PORT …"
  _spawn "$FRONTEND_PID_FILE" "$FRONTEND_LOG" "frontend" \
    npm --prefix "$REPO_ROOT/web" run dev

  if ! _wait_for "$FRONTEND_READY_TIMEOUT" "frontend" _frontend_up; then
    err "frontend failed to start. Last lines of ${FRONTEND_LOG#"$REPO_ROOT"/}:"
    tail -n 20 "$FRONTEND_LOG" 2>/dev/null | sed 's/^/    /'
    _notify_error "JIHAD frontend failed" "See .run/frontend.log"
    cmd_stop >/dev/null 2>&1
    return 1
  fi

  _open_app_window "$APP_URL"
  _banner_running
  _notify "JIHAD is running ✔" "User: operator — password: .run/operator.password"
}

cmd_stop() {
  if ! _backend_up && ! _frontend_up \
     && [ ! -f "$BACKEND_PID_FILE" ] \
     && [ ! -f "$FRONTEND_PID_FILE" ] \
     && [ ! -f "$CODEGEN_PID_FILE" ]; then
    log "JIHAD is already stopped."
    return 0
  fi
  log "stopping JIHAD…"
  _cleanup_instance
  ok "JIHAD stopped."
  _notify "JIHAD stopped" "Backend + frontend shut down."
}

cmd_restart() { cmd_stop; sleep 1; cmd_start; }

cmd_status() {
  local b f
  if _backend_up; then b="${C_GREEN}UP${C_RESET}"; else b="${C_RED}DOWN${C_RESET}"; fi
  if _frontend_up; then f="${C_GREEN}UP${C_RESET}"; else f="${C_RED}DOWN${C_RESET}"; fi
  printf '\n  %sJIHAD status%s\n' "$C_BOLD" "$C_RESET"
  printf '    backend   :%s   %b   %s%s%s\n' "$BACKEND_PORT" "$b" "$C_DIM" "$HEALTH_URL" "$C_RESET"
  printf '    frontend  :%s   %b   %s%s%s\n\n' "$FRONTEND_PORT" "$f" "$C_DIM" "$APP_URL" "$C_RESET"
  _stack_up
}

cmd_logs() {
  mkdir -p "$RUN_DIR"
  touch "$BACKEND_LOG" "$FRONTEND_LOG"
  log "tailing logs (Ctrl+C to stop watching — servers keep running)…"
  tail -n 40 -F "$BACKEND_LOG" "$FRONTEND_LOG" 2>/dev/null
}

cmd_open() { _open_app_window "$APP_URL"; }

cmd_toggle() { if _stack_up; then cmd_stop; else cmd_start; fi; }

_banner_running() {
  printf '\n'
  printf '  %s%s╭────────────────────────────────────────╮%s\n' "$C_BOLD" "$C_GREEN" "$C_RESET"
  printf '  %s%s│          JIHAD is RUNNING  ✔           │%s\n' "$C_BOLD" "$C_GREEN" "$C_RESET"
  printf '  %s%s╰────────────────────────────────────────╯%s\n' "$C_BOLD" "$C_GREEN" "$C_RESET"
  printf '    Open:   %s%s%s\n' "$C_CYAN" "$APP_URL" "$C_RESET"
  printf '    User:   %soperator%s\n' "$C_BOLD" "$C_RESET"
  printf '    Pass:   %s.run/operator.password%s   %s(owner-readable file)%s\n' "$C_BOLD" "$C_RESET" "$C_DIM" "$C_RESET"
  printf '    Stop:   %stools/app/jihad.sh stop%s   (or the "Stop JIHAD" icon)\n' "$C_DIM" "$C_RESET"
  printf '    Logs:   %stools/app/jihad.sh logs%s\n\n' "$C_DIM" "$C_RESET"
}

usage() {
  cat <<EOF
${C_BOLD}JIHAD app control${C_RESET}
  tools/app/jihad.sh ${C_CYAN}start${C_RESET}     start everything, wait until healthy, open the app
  tools/app/jihad.sh ${C_CYAN}stop${C_RESET}      stop everything, free the ports
  tools/app/jihad.sh ${C_CYAN}restart${C_RESET}   stop + start
  tools/app/jihad.sh ${C_CYAN}status${C_RESET}    show whether backend + frontend are up
  tools/app/jihad.sh ${C_CYAN}toggle${C_RESET}    start if down, stop if up
  tools/app/jihad.sh ${C_CYAN}logs${C_RESET}      live-tail backend + frontend logs
  tools/app/jihad.sh ${C_CYAN}open${C_RESET}      open the app window
EOF
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  case "${1:-start}" in
    start)   cmd_start ;;
    stop)    cmd_stop ;;
    restart) cmd_restart ;;
    status)  cmd_status ;;
    toggle)  cmd_toggle ;;
    logs)    cmd_logs ;;
    open)    cmd_open ;;
    -h|--help|help) usage ;;
    *) err "unknown command: $1"; usage; exit 2 ;;
  esac
fi
