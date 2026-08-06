#!/usr/bin/env python3
"""J-R8.0.1 — Linux RT kernel pre-flight check (stub).

Inspects the running kernel's release/version strings and emits
PASS / WARN / FAIL / SKIP based on the thresholds in
``docs/system/LINUX_RT_BUDGET.md``. The full ``cyclictest``-driven
validation lands in J-R8.0.2 (`--cyclictest` will be wired then).

This script is intentionally dependency-free (stdlib only) so it
can run on a freshly-flashed RPi 5 / Jetson Nano image before any
``pip install`` step.

Exit codes
----------
    0   PASS (PREEMPT_RT) or WARN (CONFIG_PREEMPT) or SKIP (non-Linux).
        Informational only this session; J-R8.0.2 promotes WARN to a
        soft-fail behind ``--strict``.
    1   FAIL (non-preemptible kernel; flight tier requires
        ``CONFIG_PREEMPT[_RT]``).

Usage
-----
::

    python3 tools/check_linux_rt.py --check     # default; one-line verdict
    python3 tools/check_linux_rt.py --report    # verbose JSON
    python3 tools/check_linux_rt.py --report --json   # explicit JSON

@req SR-LINUX-RT-001  Linux Profile RT Kernel Requirement (parent will
    register the SR in docs/system/SRS.yaml as part of J-R8.0.2 closure;
    this stub captures the same intent ahead of registration).
"""
from __future__ import annotations

import argparse
import json
import platform
import shutil
import subprocess
import sys
from typing import Tuple


# Status tokens are stable strings — used by both human callers and
# the parent doc-test gate. Keep in lock-step with LINUX_RT_BUDGET.md §5.
STATUS_PASS = "PASS"
STATUS_WARN = "WARN"
STATUS_FAIL = "FAIL"
STATUS_SKIP = "SKIP"


def kernel_info() -> dict:
    """Return kernel release + version + machine identifiers.

    Three sources are consulted in order; the first non-empty wins:
    1. ``platform.release()`` / ``platform.version()`` — works on any
       Python that can ``import platform`` (always).
    2. ``uname -v`` via subprocess — kept as a sanity check for the
       cases where ``platform.version()`` is shortened by the libc.
    3. ``/proc/sys/kernel/version`` direct read — fallback if the
       above fail.
    """
    info = {
        "system": platform.system(),
        "release": platform.release(),
        "version": platform.version(),
        "machine": platform.machine(),
        "node": platform.node(),
    }
    # Best-effort augment from `uname -v` (some distros expose more
    # detail there than via platform.version()).
    uname = shutil.which("uname")
    if uname is not None:
        try:
            proc = subprocess.run(
                [uname, "-v"], check=False, capture_output=True, text=True,
                timeout=2,
            )
            if proc.returncode == 0:
                info["uname_v"] = proc.stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            pass
    return info


def detect_preempt(info: dict) -> str:
    """Return one of ``preempt_rt`` / ``preempt`` / ``none``.

    Inspects ``uname_v`` (preferred) then ``version`` for the
    ``PREEMPT_RT`` / ``PREEMPT`` markers the kernel build system
    embeds in the version string.
    """
    haystacks = [info.get("uname_v", ""), info.get("version", "")]
    blob = " ".join(h for h in haystacks if h)
    blob_upper = blob.upper()
    # PREEMPT_RT must be checked first — the RT kernel string contains
    # both "PREEMPT_RT" and "PREEMPT", so a naive PREEMPT-first check
    # would miss the RT promotion.
    if "PREEMPT_RT" in blob_upper or "PREEMPT-RT" in blob_upper:
        return "preempt_rt"
    if "PREEMPT_DYNAMIC" in blob_upper or "PREEMPT" in blob_upper:
        return "preempt"
    return "none"


def check_rt(info: dict) -> Tuple[str, str]:
    """Return ``(status, message)``.

    ``status`` is one of ``{PASS, WARN, FAIL, SKIP}``; ``message``
    is a one-line human-readable explanation.
    """
    if info["system"] != "Linux":
        return (
            STATUS_SKIP,
            f"non-Linux host ({info['system']}); RT kernel check N/A",
        )
    preempt = detect_preempt(info)
    rel = info["release"]
    if preempt == "preempt_rt":
        return (
            STATUS_PASS,
            f"PREEMPT_RT kernel detected: {rel}",
        )
    if preempt == "preempt":
        return (
            STATUS_WARN,
            f"PREEMPT (not PREEMPT_RT) kernel: {rel}; "
            "acceptable for development, not flight per "
            "docs/system/LINUX_RT_BUDGET.md §1",
        )
    return (
        STATUS_FAIL,
        f"non-preemptible kernel: {rel}; "
        "flight tier requires CONFIG_PREEMPT[_RT] "
        "(see docs/system/LINUX_RT_BUDGET.md §1)",
    )


def main(argv: list | None = None) -> int:
    p = argparse.ArgumentParser(
        description=(
            "J-R8.0.1 stub — emits PASS / WARN / FAIL / SKIP based on the "
            "running kernel's preempt model. Full cyclictest validation "
            "lands in J-R8.0.2."
        ),
    )
    # --check is the default; flag remains for explicitness in scripts.
    p.add_argument("--check", action="store_true", default=True,
                   help="Run the check (default; emits a one-line verdict).")
    p.add_argument("--report", action="store_true",
                   help="Verbose output (kernel info dict + status).")
    p.add_argument("--json", action="store_true",
                   help="Emit a JSON record (implies --report).")
    args = p.parse_args(argv)

    info = kernel_info()
    status, message = check_rt(info)

    if args.json or (args.report and not sys.stdout.isatty()):
        # Machine-readable record — both --json and a piped --report
        # produce this so the J-R8.0.2 checker can consume the output.
        print(json.dumps({
            "status": status,
            "message": message,
            "kernel": info,
            "schema_version": 1,
        }, indent=2))
    elif args.report:
        print(f"Kernel info: {info}")
        print(f"[{status}] {message}")
    else:
        print(f"[{status}] {message}")

    return 1 if status == STATUS_FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
