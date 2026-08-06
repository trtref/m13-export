"""Rule #16 + Rule #31 — Page 1.2 per-stage `length_m` on the run wire.

Closes the F12 wire-up gap discovered 2026-05-24 during deep inspection
of Page 1.2 (Frame). Pre-fix, `StageOverrideSpec` carried no `length_m`
field, so per-stage axial lengths typed into Page 1.2's multi-stage block
reached the 3D viewer + total-length auto-sync but never the simulator.

This suite exercises the run wire end-to-end:

  1. /api/runs accepts `length_m` on every stage of `stages_override`.
  2. `_apply_stage_overrides` propagates the value verbatim into
     `StagePreset.length_m` so the runtime can see what the operator typed.
  3. The length-sum consistency check fires (logs a warning) when the
     authored stage lengths drift from `preset.L_ref` by > 10 mm — the
     immediate Rule #16 server-side consumer of the data.
  4. Invalid lengths (≤ 0, > 30 m, non-finite) are rejected with 422.

The C++ post-separation `L_ref` recomputation is verified in
`core_cpp/tests/test_per_stage_length_l_ref.cpp` (Layer 6 closure J-R7.31.8).

@req SR-DSN-MULTISTAGE-LENGTH-001 Rule #16 + Rule #31 Page 1.2 closure
"""

from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app
from m13_py.server.presets import _apply_stage_overrides, _build_preset_from_entry
from m13_py.server.rockets import _discover_catalog


@pytest.fixture()
def client():
    return TestClient(create_app())


def _two_stage_override(*, with_length: bool, total_length_m: float = 2.0) -> list[dict]:
    """Build a 2-stage override; optionally include per-stage `length_m`."""
    booster: dict = {
        "name": "Booster",
        "mass_dry_kg": 100.0,
        "mass_propellant_kg": 300.0,
        "burn_time_s": 5.0,
        "nominal_thrust_n": 50_000.0,
        "isp_s": 240.0,
        "separation_trigger": "Burnout",
    }
    sustainer: dict = {
        "name": "Sustainer",
        "mass_dry_kg": 30.0,
        "mass_propellant_kg": 60.0,
        "burn_time_s": 10.0,
        "nominal_thrust_n": 5_000.0,
        "isp_s": 260.0,
        "separation_trigger": "Burnout",
    }
    if with_length:
        # Split total 60/40 (typical booster/sustainer ratio).
        booster["length_m"] = total_length_m * 0.6
        sustainer["length_m"] = total_length_m * 0.4
    return [booster, sustainer]


# ──────────────────────────────────────────────────────────────────────
# Wire-level (FastAPI TestClient) — Layers 4 + 5 round-trip
# ──────────────────────────────────────────────────────────────────────


def test_endpoint_accepts_length_m_on_every_stage(client):
    """POST /api/runs with per-stage `length_m` returns 200."""
    payload = {
        "preset": "single_stage_tactical",
        "stages_override": _two_stage_override(with_length=True),
    }
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 200, r.text


def test_endpoint_accepts_omitted_length_m(client):
    """`length_m` absent on every stage → 200 (legacy bit-exact path)."""
    payload = {
        "preset": "single_stage_tactical",
        "stages_override": _two_stage_override(with_length=False),
    }
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 200, r.text


def test_endpoint_accepts_mixed_authoring(client):
    """One stage authored, one absent → 200 (None on the unauthored side)."""
    override = _two_stage_override(with_length=False)
    override[0]["length_m"] = 1.2
    payload = {
        "preset": "single_stage_tactical",
        "stages_override": override,
    }
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 200, r.text


def test_endpoint_rejects_zero_length(client):
    """length_m <= 0 is a 422 (Rule #13 fail-loud, matches Pydantic gt=0)."""
    override = _two_stage_override(with_length=True)
    override[0]["length_m"] = 0.0
    payload = {
        "preset": "single_stage_tactical",
        "stages_override": override,
    }
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 422
    assert "length_m" in r.text


def test_endpoint_rejects_negative_length(client):
    """length_m < 0 is a 422 (Pydantic gt=0)."""
    override = _two_stage_override(with_length=True)
    override[0]["length_m"] = -1.5
    payload = {
        "preset": "single_stage_tactical",
        "stages_override": override,
    }
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 422


def test_endpoint_rejects_length_above_30m(client):
    """length_m > 30 m is a 422 (matches Page 1.2 setStageLength clamp)."""
    override = _two_stage_override(with_length=True)
    override[0]["length_m"] = 50.0
    payload = {
        "preset": "single_stage_tactical",
        "stages_override": override,
    }
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 422
    assert "30" in r.text or "less" in r.text.lower()


# ──────────────────────────────────────────────────────────────────────
# J-R7.31.11 — Gap C closure: per-stage length lower-bound parity with
# `docs/system/PHYSICAL_ENVELOPE.yaml::vehicle-stage-axial-length`
# (min = 0.05 m). Pre-fix bound was ``gt=0.0`` — anything > 0 slipped
# through, even though the Vue clamp (Page12Frame.vue::setStageLength)
# rejects below 0.05 m. These tests pin the wire-side defense.
# ──────────────────────────────────────────────────────────────────────


def test_endpoint_accepts_stage_length_at_registry_min(client):
    """length_m == 0.05 m (registry min) → 200 (boundary inclusive)."""
    override = _two_stage_override(with_length=True)
    override[0]["length_m"] = 0.05
    override[1]["length_m"] = 0.05
    payload = {
        "preset": "single_stage_tactical",
        "stages_override": override,
    }
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 200, r.text


def test_endpoint_rejects_stage_length_below_registry_min(client):
    """length_m == 0.01 m (below registry's 0.05 m floor) → 422.

    This value would have been silently accepted before J-R7.31.11
    because the bound was ``gt=0.0`` (any positive number). The Vue
    clamp rejected it at the UI; this test asserts the wire now does
    the same so curl / scripts / pybind direct callers can no longer
    slip a sub-credible 1 cm stage past the simulator.
    """
    override = _two_stage_override(with_length=True)
    override[0]["length_m"] = 0.01
    payload = {
        "preset": "single_stage_tactical",
        "stages_override": override,
    }
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 422
    assert "length_m" in r.text


# ──────────────────────────────────────────────────────────────────────
# Layer 5 unit — _apply_stage_overrides propagates `length_m`
# ──────────────────────────────────────────────────────────────────────


def _get_base_preset():
    catalog = _discover_catalog()
    name = "single_stage_tactical" if "single_stage_tactical" in catalog else next(iter(catalog))
    return _build_preset_from_entry(name, catalog[name])


def test_apply_stage_overrides_propagates_length_m():
    """`_apply_stage_overrides` carries `length_m` into the constructed StagePreset."""
    base_preset = _get_base_preset()
    overrides = _two_stage_override(with_length=True, total_length_m=2.5)
    rebuilt = _apply_stage_overrides(base_preset, overrides)

    assert rebuilt.stages[0].length_m == pytest.approx(2.5 * 0.6)
    assert rebuilt.stages[1].length_m == pytest.approx(2.5 * 0.4)


def test_apply_stage_overrides_length_m_omitted_stays_none():
    """When the operator omits `length_m`, `StagePreset.length_m` is None (bit-exact)."""
    base_preset = _get_base_preset()
    overrides = _two_stage_override(with_length=False)
    rebuilt = _apply_stage_overrides(base_preset, overrides)

    assert rebuilt.stages[0].length_m is None
    assert rebuilt.stages[1].length_m is None


def test_apply_stage_overrides_to_dict_includes_length_m():
    """`StagePreset.to_dict` exports `length_m` (round-trip key for downstream)."""
    base_preset = _get_base_preset()
    overrides = _two_stage_override(with_length=True, total_length_m=2.0)
    rebuilt = _apply_stage_overrides(base_preset, overrides)

    d0 = rebuilt.stages[0].to_dict()
    assert "length_m" in d0
    assert d0["length_m"] == pytest.approx(1.2)


# ──────────────────────────────────────────────────────────────────────
# Rule #16 immediate consumer — length-sum consistency check
# ──────────────────────────────────────────────────────────────────────


def test_length_sum_matches_preset_l_ref_no_warning(caplog):
    """When sum(stage.length_m) == preset.L_ref, no drift warning is emitted."""
    base_preset = _get_base_preset()
    # Build override where stage lengths sum to preset.L_ref exactly.
    target = float(base_preset.L_ref)
    overrides = _two_stage_override(with_length=False)
    overrides[0]["length_m"] = target * 0.7
    overrides[1]["length_m"] = target * 0.3

    with caplog.at_level(logging.WARNING, logger="m13_py.server.presets"):
        _apply_stage_overrides(base_preset, overrides)

    drift_messages = [r for r in caplog.records if "length sum" in r.message]
    assert drift_messages == []


def test_length_sum_drift_emits_warning(caplog):
    """When sum(stage.length_m) drifts from preset.L_ref > 10 mm, warn."""
    base_preset = _get_base_preset()
    target = float(base_preset.L_ref)
    overrides = _two_stage_override(with_length=False)
    # Drift by 100 mm (10× tolerance).
    overrides[0]["length_m"] = target * 0.5 + 0.05
    overrides[1]["length_m"] = target * 0.5 + 0.05

    with caplog.at_level(logging.WARNING, logger="m13_py.server.presets"):
        _apply_stage_overrides(base_preset, overrides)

    drift_messages = [r for r in caplog.records if "length sum" in r.message]
    assert len(drift_messages) == 1
    assert "Rule #16" in drift_messages[0].message


def test_length_sum_within_tolerance_no_warning(caplog):
    """5 mm drift (< 10 mm tolerance) → silent (no spurious warning)."""
    base_preset = _get_base_preset()
    target = float(base_preset.L_ref)
    overrides = _two_stage_override(with_length=False)
    # Drift by 5 mm total (under tolerance).
    overrides[0]["length_m"] = target * 0.5 + 0.0025
    overrides[1]["length_m"] = target * 0.5 + 0.0025

    with caplog.at_level(logging.WARNING, logger="m13_py.server.presets"):
        _apply_stage_overrides(base_preset, overrides)

    drift_messages = [r for r in caplog.records if "length sum" in r.message]
    assert drift_messages == []


def test_partial_authoring_skips_consistency_check(caplog):
    """When some stages omit length_m, consistency check is skipped (no warning)."""
    base_preset = _get_base_preset()
    overrides = _two_stage_override(with_length=False)
    overrides[0]["length_m"] = 99.9  # would mismatch any sane preset.L_ref
    # overrides[1] has no length_m → not "all authored" → check skipped.

    with caplog.at_level(logging.WARNING, logger="m13_py.server.presets"):
        _apply_stage_overrides(base_preset, overrides)

    drift_messages = [r for r in caplog.records if "length sum" in r.message]
    assert drift_messages == []
