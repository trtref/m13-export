#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""JIHAD — bench dispatcher CLI (J-R5.0.6).

Single entry point for running R5 isolation tests. Invokes the
embedded bench binary (`embedded/build/bench/<name>/...`) when one
exists, then finalises the bundle through `bench_common.finalize_bundle`.

In R5.0 only the `noop` test is wired. R5.1+ will register additional
benches by adding entries to `BENCHES`.

Usage::

    # End-to-end smoke (noop)
    python3 tools/bench_dispatcher.py run --test noop --unit TEST-0001

    # Verify an on-disk bundle's signature
    python3 tools/bench_dispatcher.py verify --bundle bench_artifacts/TEST-0001/<id>

    # List registered benches
    python3 tools/bench_dispatcher.py list

@req SR-BEN-001, SR-BEN-002, SR-BEN-003
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "py_glue"))

from m13_py.server.bench import bench_common as bc  # noqa: E402


# ---------------------------------------------------------------------------
# Bench registry
# ---------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class BenchEntry:
    name: str
    description: str
    # Function that runs the bench in `bundle_dir` and returns the
    # `BenchVerdict`. Signature: (bundle_dir, profile, ctx) -> verdict.
    runner: Callable[[Path, str, dict], bc.BenchVerdict]
    default_profile: str = "default"


def _run_noop(bundle_dir: Path, profile: str, ctx: dict) -> bc.BenchVerdict:
    """Drive the embedded `noop` bench through a tiny shim binary.

    The shim lives in `embedded/bench/noop/cli/noop_main.cpp` and is
    built only on host (it depends on `<fstream>`). If the binary is
    missing we fall back to a pure-Python emitter so R5.0 acceptance
    can run on any developer box.
    """
    # Try the compiled shim first.
    shim = REPO_ROOT / "embedded" / "build" / "bench" / "noop_runner_cli"
    if shim.is_file() and os.access(shim, os.X_OK):
        result = subprocess.run(
            [str(shim), str(bundle_dir), profile],
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            return bc.BenchVerdict.PASS
        sys.stderr.write(result.stderr)
        return bc.BenchVerdict.FAIL

    # Pure-Python fallback (R5.0 ergonomics: no embedded toolchain required).
    # Honour `--rows` override regardless of profile; otherwise use the
    # profile-default count.
    if ctx.get("rows") is not None:
        rows = int(ctx["rows"])
    else:
        rows = 25 if profile == "default" else 50
    csv_path = bundle_dir / bc.DATA_CSV_NAME
    metrics_path = bundle_dir / bc.METRICS_JSON_NAME
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        f.write("tick\n")
        for i in range(rows):
            f.write(f"{i}\n")
    metrics = {
        "bench": "noop",
        "verdict": "PASS",
        "row_count": rows,
        "thresholds": [],
    }
    metrics_path.write_text(json.dumps(metrics) + "\n", encoding="utf-8")
    return bc.BenchVerdict.PASS


BENCHES: dict[str, BenchEntry] = {
    "noop": BenchEntry(
        name="noop",
        description="Reference bench — exercises infra only (R5.0 acceptance gate).",
        runner=_run_noop,
        default_profile="default",
    ),
    # R5.1+ will add: direct, sensor, pil, lab, ground, e2e_latency,
    # scheduler_jitter, thermal_stress, watchdog, property, preflight_gate.
}


# ---------------------------------------------------------------------------
# Firmware hash + toolchain version helpers
# ---------------------------------------------------------------------------
def firmware_hash() -> str:
    """SHA-256 of the most recent `jihad_core` static archive, if present.

    For the R5.0 acceptance gate we accept "no firmware" since the
    dispatcher must run on dev workstations. The value defaults to
    `noop:0` to make the absence explicit (auditors can reject any
    bundle that pins this value).
    """
    candidates = [
        REPO_ROOT / "core_cpp" / "build" / "libjihad_core.a",
        REPO_ROOT / "build" / "libjihad_core.a",
    ]
    for p in candidates:
        if p.is_file():
            h = hashlib.sha256()
            with p.open("rb") as f:
                for chunk in iter(lambda: f.read(65536), b""):
                    h.update(chunk)
            return h.hexdigest()
    return "noop:0"


def toolchain_version() -> str:
    cc = shutil.which("g++") or shutil.which("clang++")
    if cc is None:
        return "unknown"
    try:
        out = subprocess.run([cc, "--version"], capture_output=True, text=True, timeout=2)
        first_line = out.stdout.splitlines()[0] if out.stdout else "unknown"
        return first_line.strip()
    except Exception:  # allow-silent-except: best-effort compiler-version probe; 'unknown' is an explicit honest label, not a silent null
        return "unknown"


# ---------------------------------------------------------------------------
# Subcommands
# ---------------------------------------------------------------------------
def cmd_list(_args: argparse.Namespace) -> int:
    print(f"{'NAME':<16} DESCRIPTION")
    for entry in BENCHES.values():
        print(f"{entry.name:<16} {entry.description}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    if args.test not in BENCHES:
        print(f"unknown bench '{args.test}'", file=sys.stderr)
        return 2
    entry = BENCHES[args.test]
    profile = args.profile or entry.default_profile

    run_id = bc.make_run_id()
    started = bc.utc_now_iso()
    out_root = Path(args.out) if args.out else bc.artifact_root()
    bundle_dir = bc.ensure_bundle_dir(args.unit, run_id, root=out_root)

    print(f"  bench:       {entry.name}")
    print(f"  unit:        {args.unit}")
    print(f"  run_id:      {run_id}")
    print(f"  profile:     {profile}")
    print(f"  bundle_dir:  {bundle_dir}")

    ctx = {"rows": args.rows} if args.rows else {}
    try:
        verdict = entry.runner(bundle_dir, profile, ctx)
    except Exception as exc:  # allow-silent-except: NOT silent — FATAL printed to stderr + verdict=ABORT finalized into the bundle
        print(f"  FATAL: bench raised {type(exc).__name__}: {exc}", file=sys.stderr)
        verdict = bc.BenchVerdict.ABORT

    bundle = bc.finalize_bundle(
        bc.FinalizeInputs(
            bench=entry.name,
            unit_serial=args.unit,
            firmware_hash=firmware_hash(),
            toolchain_version=toolchain_version(),
            profile=profile,
            started_utc=started,
            verdict=verdict,
            bundle_dir=bundle_dir,
            run_id=run_id,
        )
    )

    print(f"  verdict:     {bundle.metadata.verdict}")
    print(f"  sha256:      {bundle.metadata.artifact_sha256}")
    if bundle.metadata.signature:
        print("  signed:      yes (Ed25519)")
    else:
        print("  signed:      no  (set JIHAD_AUDIT_SIGNING_KEY to enable)")
    return 0 if verdict == bc.BenchVerdict.PASS else 1


def cmd_verify(args: argparse.Namespace) -> int:
    bundle = bc.load_bundle(args.bundle)
    ok, reason = bc.verify_bundle(bundle)
    if ok:
        print(f"OK   {bundle.bundle_dir}  verdict={bundle.metadata.verdict}")
        return 0
    print(f"FAIL {bundle.bundle_dir}  reason={reason}", file=sys.stderr)
    return 1


# ---------------------------------------------------------------------------
# argparse wiring
# ---------------------------------------------------------------------------
def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="jihad-bench",
        description="JIHAD R5 isolation-test dispatcher.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run", help="Run a registered bench end-to-end.")
    p_run.add_argument("--test", required=True, help="bench name (see `list`)")
    p_run.add_argument("--unit", required=True, help="unit serial, e.g. TEST-0001")
    p_run.add_argument("--profile", default=None, help="bench-specific profile")
    p_run.add_argument("--out", default=None, help="artifact root override")
    p_run.add_argument("--rows", type=int, default=None, help="(noop) row count")
    p_run.set_defaults(func=cmd_run)

    p_verify = sub.add_parser("verify", help="Verify an on-disk bundle.")
    p_verify.add_argument("--bundle", required=True, help="path to bundle dir")
    p_verify.set_defaults(func=cmd_verify)

    p_list = sub.add_parser("list", help="List registered benches.")
    p_list.set_defaults(func=cmd_list)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
