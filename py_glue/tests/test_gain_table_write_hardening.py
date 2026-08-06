#!/usr/bin/env python3
"""J-GNC-INJECT-GUARD — write-path hardening for the gain-table surface.

Closes two audit findings on ``gain_table_endpoints.py``:

* **F-INJECT** — the per-cell PUT accepted unbounded ``K/P/k_a/…`` floats
  (only the grid indices were constrained), so a NaN or a 1e30 gain packed
  cleanly into ``gain_table.json`` and the re-packed ``.bin``. The
  ``GainTableCellEditRequest`` now validates every gain-bearing field for
  finiteness + physical magnitude (Rule #12 adversarial-input, Rule #32
  envelope). This guard is defense-in-depth on the WRITE path and is
  deliberately independent of the endpoint's auth model.

* **F-STRICTNOOP** — ``_enforce_envelope_strict`` silently returned (passed)
  when the physical-envelope registry could not be consulted, so a
  ``strict_physics_check`` gate certified an unchecked grid. It now fails
  closed with 503 (Rule #13).

Pydantic v2 accepts NaN/Inf for ``float`` fields by default, so the model
validator is what actually keeps a poisoned value out of the catalog.

@req SR-CTL-GAIN-TABLE-API-001
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
pytest.importorskip("pydantic")

from fastapi import HTTPException  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from m13_py.server import gain_table_endpoints as gte  # noqa: E402
from m13_py.server.gain_table_endpoints import (  # noqa: E402
    _MAX_ABS_GAIN,
    GainTableCellEditRequest,
    _enforce_envelope_strict,
)


# ---------------------------------------------------------------------------
# F-INJECT — the cell-edit request rejects poisoned gain values.
# ---------------------------------------------------------------------------

def test_valid_cell_edit_is_accepted() -> None:
    """A finite, in-range edit passes (baseline — the guard is not over-broad)."""
    req = GainTableCellEditRequest(
        i_mach=0, i_alt=0, k_a=1.5, k_q=0.3, k_d=0.05, k_roll=0.0,
        K=[[1.0, 0.0, 0.0, 0.5, 0.0, 0.0]],
    )
    assert req.k_a == 1.5
    assert req.K == [[1.0, 0.0, 0.0, 0.5, 0.0, 0.0]]


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_scalar_gain_rejects_non_finite(bad: float) -> None:
    """NaN / ±Inf in a scalar gain (k_a) is refused at the boundary."""
    with pytest.raises(ValidationError):
        GainTableCellEditRequest(i_mach=0, i_alt=0, k_a=bad)


def test_matrix_gain_rejects_non_finite() -> None:
    """A NaN buried inside the LQR ``K`` matrix is refused (recursive walk)."""
    with pytest.raises(ValidationError):
        GainTableCellEditRequest(
            i_mach=1, i_alt=2,
            K=[[1.0, 0.0, 0.0, float("nan"), 0.0, 0.0]],
        )


def test_vector_gain_rejects_non_finite() -> None:
    """A NaN inside an SMC vector field is refused."""
    with pytest.raises(ValidationError):
        GainTableCellEditRequest(
            i_mach=0, i_alt=0, smc_K=[1.0, float("inf"), 2.0],
        )


def test_scalar_gain_rejects_absurd_magnitude() -> None:
    """A gain above the physical ceiling is refused (Rule #32)."""
    with pytest.raises(ValidationError):
        GainTableCellEditRequest(i_mach=0, i_alt=0, k_a=_MAX_ABS_GAIN * 10.0)


def test_matrix_gain_rejects_absurd_magnitude() -> None:
    """An absurd entry inside a matrix field is refused."""
    with pytest.raises(ValidationError):
        GainTableCellEditRequest(
            i_mach=0, i_alt=0, P=[[1.0, 1e30], [0.0, 1.0]],
        )


def test_ceiling_boundary_is_inclusive() -> None:
    """Exactly at the ceiling is accepted; the guard rejects only ``> ceiling``."""
    req = GainTableCellEditRequest(i_mach=0, i_alt=0, k_q=_MAX_ABS_GAIN)
    assert req.k_q == _MAX_ABS_GAIN


# ---------------------------------------------------------------------------
# F-STRICTNOOP — the strict envelope gate fails closed when unavailable.
# ---------------------------------------------------------------------------

def test_strict_gate_fails_closed_when_registry_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """strict_physics_check + no envelope registry ⇒ 503, not a silent pass."""
    monkeypatch.setattr(gte, "_load_envelope_bounds", lambda: None)
    with pytest.raises(HTTPException) as excinfo:
        _enforce_envelope_strict([0.5, 1.0], [0.0, 5000.0])
    assert excinfo.value.status_code == 503
    assert "fail-closed" in str(excinfo.value.detail)


def test_strict_gate_rejects_out_of_envelope_grid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When bounds ARE available, an out-of-range Mach still 422s (unchanged)."""
    monkeypatch.setattr(
        gte, "_load_envelope_bounds",
        lambda: {"mach": (0.0, 8.0), "altitude_m": (0.0, 30000.0)},
    )
    with pytest.raises(HTTPException) as excinfo:
        _enforce_envelope_strict([0.5, 99.0], [0.0, 5000.0])
    assert excinfo.value.status_code == 422


def test_strict_gate_passes_in_envelope_grid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A fully in-envelope grid passes cleanly (guard is not over-broad)."""
    monkeypatch.setattr(
        gte, "_load_envelope_bounds",
        lambda: {"mach": (0.0, 8.0), "altitude_m": (0.0, 30000.0)},
    )
    # Should not raise.
    _enforce_envelope_strict([0.5, 2.0, 4.0], [0.0, 10000.0, 20000.0])
