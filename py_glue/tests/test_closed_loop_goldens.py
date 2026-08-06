#!/usr/bin/env python3
"""J-TB.7 — Closed-loop golden trajectory regression gate.

@req SR-CTL-TB-005
@req SR-CTL-TB-007

Loads every frozen golden CSV under ``data/golden/closed_loop/``,
re-runs the C++ ``ClosedLoopRunner`` with the matching scenario spec
from ``tools/build_closed_loop_goldens.py``, and asserts every column
matches bit-exactly. This is the C++ self-parity drift detector that
the DAL-A reviewer will pair with their independent engine when the
verification engagement opens (per
``docs/system/standards/dal_a_pending_reviews.yaml::J-TB.7``).

WHAT THIS TEST GUARDS
---------------------

1. **Drift detection** — any change to ``ClosedLoopRunner``, the
   integrator, or any GNC backend that perturbs the canonical default
   rocket's trajectory is caught here. Bit-exact self-parity against
   the frozen golden CSVs is the floor; the reviewer's independent
   ULP-budget comparison is the ceiling.

2. **Manifest integrity** — every CSV has a SHA-256 in
   ``manifest.yaml``. We re-hash the CSV bytes and assert against the
   manifest, catching tampering OR codegen drift in the manifest
   itself.

3. **Reviewer reproducibility** — by checking that re-running the
   generator (`tools/build_closed_loop_goldens.py --check`) is a
   no-op, we prove the goldens are reproducible on this machine. The
   reviewer mirrors this on their machine + on their independent
   reference engine.
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path
from typing import Tuple

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))
sys.path.insert(0, str(ROOT / "tools"))

import build_closed_loop_goldens as gen  # noqa: E402

GOLDEN_DIR    = ROOT / "data" / "golden" / "closed_loop"
MANIFEST_PATH = GOLDEN_DIR / "manifest.yaml"


# ─────────────────────────────────────────────────────────────────────
# Inventory gate — every spec must have a CSV on disk + manifest entry
# ─────────────────────────────────────────────────────────────────────

def test_every_scenario_has_a_golden_csv() -> None:
    for spec in gen.SCENARIOS:
        path = GOLDEN_DIR / f"{spec.name}.csv"
        assert path.is_file(), (
            f"missing golden trajectory '{path}'. Run "
            "`python tools/build_closed_loop_goldens.py` to refresh."
        )


def test_manifest_exists_and_lists_every_scenario() -> None:
    assert MANIFEST_PATH.is_file(), (
        "missing manifest. Run "
        "`python tools/build_closed_loop_goldens.py` to refresh."
    )
    text = MANIFEST_PATH.read_text(encoding="utf-8")
    for spec in gen.SCENARIOS:
        # Manifest is hand-formatted YAML — substring match is enough
        # to verify the scenario is listed; the SHA test below is the
        # bit-level check.
        assert f"name: {spec.name}" in text, (
            f"manifest does not mention scenario '{spec.name}'"
        )


# ─────────────────────────────────────────────────────────────────────
# Per-scenario: SHA matches manifest + deterministic regeneration.
# ─────────────────────────────────────────────────────────────────────


def _read_manifest_sha(scenario_name: str) -> str:
    """Hand-parse the SHA for ``scenario_name`` from the manifest."""
    inside = False
    for line in MANIFEST_PATH.read_text(encoding="utf-8").splitlines():
        line = line.rstrip()
        if line.lstrip().startswith("- name:"):
            inside = (line.split(":", 1)[1].strip() == scenario_name)
            continue
        if inside and line.lstrip().startswith("sha256:"):
            return line.split(":", 1)[1].strip()
    raise KeyError(f"sha256 for '{scenario_name}' not found in manifest")


@pytest.mark.parametrize("spec", gen.SCENARIOS, ids=lambda s: s.name)
def test_csv_sha_matches_manifest(spec) -> None:
    """Manifest-vs-disk hash integrity (catches manual edits to CSVs)."""
    on_disk = (GOLDEN_DIR / f"{spec.name}.csv").read_bytes()
    actual_sha = hashlib.sha256(on_disk).hexdigest()
    manifest_sha = _read_manifest_sha(spec.name)
    assert actual_sha == manifest_sha, (
        f"{spec.name}: CSV SHA-256 mismatch — disk={actual_sha[:12]}, "
        f"manifest={manifest_sha[:12]}. Either the CSV was edited "
        "by hand OR the manifest is stale. Re-run "
        "`python tools/build_closed_loop_goldens.py`."
    )


@pytest.mark.parametrize("spec", gen.SCENARIOS, ids=lambda s: s.name)
def test_re_running_generator_is_byte_identical(spec) -> None:
    """The generator MUST be deterministic: re-running it must yield
    the same bytes. Catches inadvertent randomness in the GNC stack."""
    fresh_csv = gen._trajectory_csv_bytes(spec)
    on_disk = (GOLDEN_DIR / f"{spec.name}.csv").read_bytes()

    if fresh_csv == on_disk:
        return    # exact bit-match — perfect path

    # Fall back to per-row diff so the failure message points at the
    # first divergent tick rather than a 100 KB byte blob.
    fresh_lines  = fresh_csv.splitlines()
    on_disk_lines = on_disk.splitlines()
    min_len = min(len(fresh_lines), len(on_disk_lines))
    for i in range(min_len):
        if fresh_lines[i] != on_disk_lines[i]:
            pytest.fail(
                f"{spec.name}: row {i} drifted from golden\n"
                f"  golden: {on_disk_lines[i].decode('utf-8')[:160]}\n"
                f"  fresh : {fresh_lines[i].decode('utf-8')[:160]}\n"
                "If this drift is intentional, re-run "
                "`python tools/build_closed_loop_goldens.py` to refresh."
            )
    pytest.fail(
        f"{spec.name}: row count diverged "
        f"(golden={len(on_disk_lines)}, fresh={len(fresh_lines)}). "
        "Either the runner's termination behavior changed or the "
        "logger frequency changed."
    )


# ─────────────────────────────────────────────────────────────────────
# Field-level numeric equality — independent of the CSV byte format
# (catches a future re-formatter that preserves numeric content but
# changes whitespace/precision).
# ─────────────────────────────────────────────────────────────────────


def _csv_to_array(path: Path) -> Tuple[list, np.ndarray]:
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    header = lines[0].split(",")
    rows = [list(map(float, ln.split(","))) for ln in lines[1:] if ln]
    return header, np.asarray(rows, dtype=np.float64)


@pytest.mark.parametrize("spec", gen.SCENARIOS, ids=lambda s: s.name)
def test_numeric_columns_bit_exact_to_golden(spec) -> None:
    """Numeric round-trip equality. Both sides go through %.17g →
    float64, so the comparison is bit-exact for IEEE-754 doubles."""
    fresh_csv = gen._trajectory_csv_bytes(spec)
    fresh_path = GOLDEN_DIR / f"_fresh_{spec.name}.csv"
    fresh_path.write_bytes(fresh_csv)
    try:
        head_g, arr_g = _csv_to_array(GOLDEN_DIR / f"{spec.name}.csv")
        head_f, arr_f = _csv_to_array(fresh_path)
    finally:
        fresh_path.unlink(missing_ok=True)

    assert head_g == head_f, (
        f"{spec.name}: header drifted (golden={head_g}, fresh={head_f})"
    )
    assert arr_g.shape == arr_f.shape, (
        f"{spec.name}: shape drift (golden={arr_g.shape}, fresh={arr_f.shape})"
    )
    # Compare column-by-column so the failure points at the offending
    # field name (e.g. "qw drifted at row 47").
    for j, name in enumerate(head_g):
        np.testing.assert_array_equal(
            arr_g[:, j], arr_f[:, j],
            err_msg=f"{spec.name}: column '{name}' diverged from golden")
