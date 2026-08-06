#!/usr/bin/env python3
"""check_stability_parity.py — Rule #18 stability drift gate (CI).

Re-derives every rocket's static-margin stability from its live geometry + mass
and compares it to the cached `stability:` block written by
`tools/compute_rocket_stability.py`. Any drift ≥ 0.05 cal, a classification
change, or a rocket whose block is missing/underivable fails the gate — this is
how a geometry/mass edit (or a hand-edit) that desyncs the cached classification
is caught (AGENTS.md Rule #18, F14 stability-data-drift).

It delegates to `compute_rocket_stability.py --check` so there is a single
derivation implementation (Rule #23 — no duplicated physics).

Usage:  PYTHONPATH=py_glue python3 tools/check_stability_parity.py
"""

from __future__ import annotations

import runpy
import sys
from pathlib import Path

if __name__ == "__main__":
    tool = Path(__file__).resolve().parent / "compute_rocket_stability.py"
    sys.argv = [str(tool), "--check"]
    runpy.run_path(str(tool), run_name="__main__")
