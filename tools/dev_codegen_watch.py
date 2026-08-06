#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""tools/dev_codegen_watch.py — regenerate codegen when its non-Python SSOT changes.

The dev backend (``uvicorn --reload``) picks up hand-edited ``*.py`` automatically,
but several Python catalogs the server imports are *generated* from non-Python
sources:

  * ``docs/system/MDB.yaml``                            → ``py_glue/m13_py/mdb/parameters_generated.py``
  * ``shared/schemas/enums/*.yaml``                     → ``py_glue/m13_py/server/enums/*_generated.py``
  * ``core_cpp/include/jihad/dynamics/flight_phase.hpp``→ ``py_glue/m13_py/server/enums/flight_phase_generated.py``

Editing one of those sources does NOT regenerate the ``.py``, so the running
server keeps serving the stale catalog until someone runs the generator by hand.
That gap is exactly what makes "I edited the YAML but the UI didn't change" — a
new controller added to ``MDB.yaml`` never reaches ``/api/gnc/backends/control``
because the frozen ``parameters_generated.py`` was never rebuilt.

This watcher closes the gap: it regenerates every registered generator once at
startup (unless ``--no-initial``), then polls each source and re-runs the
matching generator whenever a source mtime advances. The regenerated Python
lands under ``py_glue/`` — which ``uvicorn --reload --reload-dir py_glue``
already watches — so the server reloads and the UI reflects the change with no
manual restart.

Design mirrors ``tools/watch_rocket_properties.py``: stdlib-only (no ``watchdog``
dependency) and fail-loud (Rule #13). A generator failure prints with the source
label and the watcher keeps running, retrying on the next change.

Usage (started automatically by ``web/dev.sh``; also runnable standalone):

    python3 tools/dev_codegen_watch.py
    python3 tools/dev_codegen_watch.py --interval 0.5 --quiet
    python3 tools/dev_codegen_watch.py --no-initial   # skip the startup regen
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path
from typing import List, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent

# (label, generator argv, [source paths — files or dirs to watch]).
# The generators only WRITE outputs (never their sources), so re-running one
# cannot advance a watched mtime — there is no regeneration loop.
_JOBS: List[Tuple[str, List[str], List[Path]]] = [
    (
        "mdb",
        [sys.executable, "tools/mdb_codegen.py", "--quiet"],
        [REPO_ROOT / "docs/system/MDB.yaml"],
    ),
    (
        "enums",
        [sys.executable, "tools/enum_codegen.py"],
        [REPO_ROOT / "shared/schemas/enums"],
    ),
    (
        "cpp-enums",
        [sys.executable, "tools/cpp_enum_codegen.py"],
        [REPO_ROOT / "core_cpp/include/jihad/dynamics/flight_phase.hpp"],
    ),
]


def _snapshot(paths: List[Path]) -> float:
    """Latest mtime across the given files/dirs (``*.yaml`` and ``*.hpp`` for dirs)."""
    latest = 0.0
    for p in paths:
        if p.is_dir():
            for pattern in ("*.yaml", "*.hpp"):
                for f in p.rglob(pattern):
                    try:
                        latest = max(latest, f.stat().st_mtime)
                    except OSError:
                        pass
        elif p.exists():
            try:
                latest = max(latest, p.stat().st_mtime)
            except OSError:
                pass
    return latest


def _run(label: str, argv: List[str], quiet: bool) -> bool:
    """Run one generator. Fail-loud: on error print the source label + output."""
    try:
        result = subprocess.run(
            argv, cwd=REPO_ROOT, check=True, capture_output=True, text=True
        )
        if not quiet:
            print(f"[codegen-watch] regenerated: {label}", flush=True)
            if result.stdout.strip():
                sys.stdout.write(result.stdout)
                sys.stdout.flush()
        return True
    except subprocess.CalledProcessError as exc:
        sys.stderr.write(f"[codegen-watch] FAILED to regenerate '{label}':\n")
        if exc.stdout:
            sys.stderr.write(exc.stdout)
        if exc.stderr:
            sys.stderr.write(exc.stderr)
        sys.stderr.flush()
        return False


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--interval",
        type=float,
        default=1.0,
        help="Polling interval in seconds (default 1.0).",
    )
    ap.add_argument(
        "--quiet",
        action="store_true",
        help="Only print on failures (suppress per-regeneration messages).",
    )
    ap.add_argument(
        "--no-initial",
        action="store_true",
        help="Skip the startup regeneration (use when the launcher already ran the generators synchronously).",
    )
    args = ap.parse_args()

    if not args.no_initial:
        if not args.quiet:
            print("[codegen-watch] initial regeneration…", flush=True)
        for label, argv, _srcs in _JOBS:
            _run(label, argv, args.quiet)

    state = {label: _snapshot(srcs) for label, _argv, srcs in _JOBS}
    if not args.quiet:
        print(
            f"[codegen-watch] watching {len(_JOBS)} SSOT sources "
            f"(interval={args.interval}s). Ctrl+C to stop.",
            flush=True,
        )

    try:
        while True:
            time.sleep(args.interval)
            for label, argv, srcs in _JOBS:
                now = _snapshot(srcs)
                if now > state[label]:
                    _run(label, argv, args.quiet)
                    state[label] = _snapshot(srcs)  # re-snapshot after regen
    except KeyboardInterrupt:
        if not args.quiet:
            print("\n[codegen-watch] stopped.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
