#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""tools/watch_rocket_properties.py — auto-sync JSON sidecars on YAML save.

Polling-based watcher for ``web/public/data/rocket_models/**/rocket_properties.yaml``.
When any YAML changes (mtime advances), the matching ``rocket_properties.json``
is regenerated immediately via ``tools/regenerate_rocket_json.py``. Use it for
the *manual* edit path (engineer opens YAML in Cursor/vim/etc. and saves) where
the in-process ``write_yaml_and_sync`` helper (used by the 4 catalog mutators)
does not apply.

Defense-in-depth pairing with the helper-based path:

  Path                          Guard
  ----------------------------- -----------------------------------------
  compute_*.py / write_*.py     ``_rocket_yaml_sync.write_yaml_and_sync``
  Manual YAML edit in editor    this watcher (poll-then-regenerate)
  Both bypassed somehow         ``regenerate_rocket_json.py --check`` (CI)

No third-party dependencies (stdlib only) so it runs anywhere the rest of the
repo runs — no ``pip install watchdog`` required, and no PyPI surface to audit
for a tool that lives in the dev loop.

Usage (run in a background terminal / tmux pane while you edit rockets):

    python3 tools/watch_rocket_properties.py
    # press Ctrl+C to stop

    # poll faster (default 1.0s) — useful on fast editors:
    python3 tools/watch_rocket_properties.py --interval 0.25

    # silent mode (only print on actual regenerations + errors):
    python3 tools/watch_rocket_properties.py --quiet

    # restrict scope (handy when iterating on one rocket):
    python3 tools/watch_rocket_properties.py web/public/data/rocket_models/javelin_lite

The watcher is **fail-loud** (Rule #13): if a regeneration fails (malformed YAML,
schema violation), the error prints with the offending path and the watcher
keeps running. It will retry on the *next* mtime change — so once you fix the
YAML and save again, the JSON syncs immediately.

Idempotent: re-running with no YAML change does nothing (zero work, zero noise
in default mode).

@req SR-DSN-FLEET-LOADER-001
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

# Reuse the helper so the watcher and the in-process mutators take the EXACT
# same code path to refresh sidecars (Rule #23 reusability — one source of
# truth for the YAML→JSON transform).
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _rocket_yaml_sync import (  # noqa: E402
    JsonSidecarSyncError,
    PROPERTIES_FILENAME,
    sync_sidecars_for,
)

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BASE = ROOT / "web" / "public" / "data" / "rocket_models"


def discover_yaml_files(base: Path) -> list[Path]:
    """Find every ``rocket_properties.yaml`` under ``base`` (recursive).

    Sorted for deterministic output. Skips underscore-prefixed asset folders
    (``_schema/`` and friends) the same way ``regenerate_rocket_json`` does.
    """
    if not base.is_dir():
        raise FileNotFoundError(f"Watch root not found: {base}")
    hits: list[Path] = []
    for yml in base.rglob(PROPERTIES_FILENAME):
        if not yml.is_file():
            continue
        rel = yml.relative_to(base)
        if any(part.startswith("_") for part in rel.parts):
            continue
        hits.append(yml)
    hits.sort()
    return hits


def snapshot_mtimes(paths: list[Path]) -> dict[Path, float]:
    """Build a {path: mtime_seconds} snapshot. Missing files report 0.0.

    A YAML that vanishes between two polls reports mtime 0.0 on the second
    poll; the watcher treats that as "skip" (no JSON to regenerate, the user
    deleted the rocket).
    """
    out: dict[Path, float] = {}
    for p in paths:
        try:
            out[p] = p.stat().st_mtime
        except FileNotFoundError:
            out[p] = 0.0
    return out


def watch_loop(base: Path, *, interval: float, quiet: bool) -> int:
    """Poll-loop heart of the watcher.

    Returns the process exit code on stop (always 0 on clean Ctrl+C). Never
    returns under normal operation — the loop blocks forever.
    """
    paths = discover_yaml_files(base)
    if not paths:
        print(f"watch: no {PROPERTIES_FILENAME} under {base}", file=sys.stderr)
        return 2

    print(
        f"watch: tracking {len(paths)} rocket YAML(s) under {base}\n"
        f"watch: poll interval {interval:g}s — press Ctrl+C to stop.",
        flush=True,
    )

    last = snapshot_mtimes(paths)

    # Initial sync: if any YAML is already ahead of its JSON sidecar at
    # startup, sync once so the watcher does not silently let a pre-existing
    # drift through.
    try:
        sync_sidecars_for(paths)
        if not quiet:
            print(
                f"watch: initial sync complete ({len(paths)} sidecar(s) checked).",
                flush=True,
            )
    except JsonSidecarSyncError as exc:
        # Initial-sync failure is non-fatal — keep watching so the operator
        # can fix the offending YAML in their editor and the next save will
        # retrigger sync. Print loud (Rule #13) so they see what to fix.
        print(f"watch: initial sync FAILED — {exc}", file=sys.stderr, flush=True)

    while True:
        try:
            time.sleep(interval)
            # Re-discover so newly-created rockets get picked up without
            # restarting the watcher. New rockets get an immediate sync on
            # first appearance (their previous mtime is treated as 0).
            paths = discover_yaml_files(base)
            cur = snapshot_mtimes(paths)

            changed: list[Path] = []
            for p, mt in cur.items():
                if mt == 0.0:
                    continue  # vanished; nothing to sync
                if last.get(p, 0.0) != mt:
                    changed.append(p)

            if changed:
                try:
                    sync_sidecars_for(changed)
                    for p in changed:
                        rel = p.relative_to(ROOT) if p.is_relative_to(ROOT) else p
                        print(f"watch: synced {rel}", flush=True)
                except JsonSidecarSyncError as exc:
                    print(
                        f"watch: sync FAILED — {exc}\n"
                        f"watch: will retry on next save of the offending YAML.",
                        file=sys.stderr,
                        flush=True,
                    )

            last = cur
        except KeyboardInterrupt:
            print("\nwatch: stopped (Ctrl+C).", flush=True)
            return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=(
            "Auto-regenerate rocket_properties.json whenever rocket_properties.yaml "
            "changes on disk (defense-in-depth complement to the in-process "
            "write_yaml_and_sync helper)."
        )
    )
    ap.add_argument(
        "base",
        type=Path,
        nargs="?",
        default=DEFAULT_BASE,
        help=(
            "Root directory to watch (default: web/public/data/rocket_models/). "
            "Accepts a single rocket directory too — handy when iterating on one."
        ),
    )
    ap.add_argument(
        "--interval",
        type=float,
        default=1.0,
        help="Poll interval in seconds (default: 1.0).",
    )
    ap.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress the initial-sync confirmation line.",
    )
    args = ap.parse_args(argv)

    if args.interval <= 0:
        print("error: --interval must be > 0", file=sys.stderr)
        return 2

    return watch_loop(args.base.resolve(), interval=args.interval, quiet=args.quiet)


if __name__ == "__main__":
    sys.exit(main())
