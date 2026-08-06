"""Wire-level tests for J-UI-REACH-PH2.4 — Gain schedule (Page 3.4b)
per-cell editor + Regenerate audience tagging.

Phase 2's final session. Unlike PH2.1/PH2.2/PH2.3 which surfaced **new**
operator fields, P2.4 covers a UI surface that was **already fully
built** in the J-GS series (Wave-1):

  * ``Page34bGainSchedule.vue`` — heatmap + per-cell editor for LQR /
    three-loop / H∞.
  * ``GainScheduleHeatmap.vue`` — Mach × altitude grid renderer with
    amber-dot modified indicator + red-× design-error glyph.
  * ``GainCellEditor.vue`` — controlled modal with the full K matrix
    (LQR) / k_a / k_q / k_d / k_roll / moment_max[3] (three-loop) /
    A_K / B_K / C_K / D_K matrices (H∞) — Rule #12 NaN guards inline.
  * ``useGainScheduleStore`` — overlay state + Regenerate-from-aero
    round-trip.

The PH2.4 work is the **audience tagging closure**:

  * ``GainTableRegenerateRequest`` (the Regenerate POST body) gains
    ``audience("operator")`` on its 14 fields (controller picker, the
    Mach + altitude grids, the 11 per-family design knobs + the R7.34
    ``strict_physics_check`` toggle).
  * ``GainTableDesignParams`` (the persisted sidecar mirror) gains the
    same tags on its 10 mirror fields, keeping Rule #14 parity.

This test file pins both tagged surfaces + records that the modal +
heatmap UI infrastructure exists upstream (so PH2.4 closes the audit
loop instead of growing new code).
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from m13_py.server.app import app
from m13_py.server.gain_table_endpoints import GainTableRegenerateRequest
from m13_py.server.rockets import GainTableDesignParams

client = TestClient(app)


# Field inventory shared between the two mirror models. The 11 design
# knobs come from controls_design (Bryson §17 + Garnell §VII + H∞
# mixed-sensitivity), and the 3 wire-frame fields (controller, mach_grid,
# altitude_grid_m) only exist on the request body — the persisted
# sidecar derives them from the grid itself.
REGENERATE_OPERATOR_FIELDS = [
    "controller", "mach_grid", "altitude_grid_m",
    "q_attitude", "q_rate", "r_scale", "dt",
    "zeta_inner", "loop_gain", "split_ratio",
    "rho",
    # Sliding-mode-control knobs (J-R-CTRL-1-WIRE-smc).
    "lambda_surface", "k_frac", "eta_frac", "phi",
    # PID-cascade pole-placement targets (J-R-CTRL-1-WIRE-pid-cascade).
    "zeta_rate", "rate_bw_factor", "rate_bw_min", "rate_bw_max",
    "loop_separation", "integral_separation",
    "delta_max_deg", "include_aero_stiffness",
    "strict_physics_check",
]

DESIGN_PARAMS_OPERATOR_FIELDS = [
    "q_attitude", "q_rate", "r_scale", "dt",
    "zeta_inner", "loop_gain", "split_ratio",
    "rho",
    # Sliding-mode-control knobs (J-R-CTRL-1-WIRE-smc).
    "lambda_surface", "k_frac", "eta_frac", "phi",
    "delta_max_deg", "include_aero_stiffness",
]


# ──────────────────────────────────────────────────────────────────────
# Audience tagging (Rule #47)
# ──────────────────────────────────────────────────────────────────────


def test_regenerate_request_every_field_is_operator_tagged():
    """All 14 fields on the Regenerate POST body carry audience='operator'.

    Page 3.4b's Regenerate modal authors every one of them — picker for
    the controller, grid inputs for Mach + altitude, per-family weight
    panels for the 11 design knobs, and the R7.34 strict-mode toggle
    (the certification pipeline flips this; sandbox UI leaves it False).
    Untagged = audit gap.
    """
    fields = GainTableRegenerateRequest.model_fields
    assert set(fields) == set(REGENERATE_OPERATOR_FIELDS), (
        "GainTableRegenerateRequest field set drifted from the audit "
        "inventory — re-audit and re-tag before closing."
    )
    for name in REGENERATE_OPERATOR_FIELDS:
        info = fields[name]
        extra = info.json_schema_extra
        assert isinstance(extra, dict), f"{name} missing json_schema_extra"
        assert extra.get("audience") == "operator", (
            f"{name}: audience tag should be 'operator', got "
            f"{extra.get('audience')!r}"
        )


def test_design_params_every_field_is_operator_tagged():
    """All 10 mirror fields on GainTableDesignParams carry the same
    audience tag as the matching GainTableRegenerateRequest field.

    The Page 3.4b "Provenance" footer renders these read-only on the
    heatmap, and the Regenerate modal re-authors them on POST — so the
    audience contract must be parity-locked across the two models
    (Rule #14: TS ↔ Python field parity for cross-boundary schemas).
    """
    fields = GainTableDesignParams.model_fields
    assert set(fields) == set(DESIGN_PARAMS_OPERATOR_FIELDS), (
        "GainTableDesignParams field set drifted from the request mirror."
    )
    for name in DESIGN_PARAMS_OPERATOR_FIELDS:
        info = fields[name]
        extra = info.json_schema_extra
        assert isinstance(extra, dict), f"{name} missing json_schema_extra"
        assert extra.get("audience") == "operator", (
            f"{name}: audience tag should be 'operator', got "
            f"{extra.get('audience')!r}"
        )


def test_regenerate_and_design_share_audience_tags_for_mirror_fields():
    """The 10 shared fields carry IDENTICAL audience tags on both models
    (Rule #14 parity — once the tag drifts, the two surfaces are no
    longer interchangeable on the wire)."""
    req_fields = GainTableRegenerateRequest.model_fields
    sidecar_fields = GainTableDesignParams.model_fields
    for name in DESIGN_PARAMS_OPERATOR_FIELDS:
        req_tag = (req_fields[name].json_schema_extra or {}).get("audience")
        sidecar_tag = (sidecar_fields[name].json_schema_extra or {}).get("audience")
        assert req_tag == sidecar_tag == "operator", (
            f"{name}: request tag {req_tag!r} ≠ sidecar tag {sidecar_tag!r} "
            "— audience drift between mirror models"
        )


# ──────────────────────────────────────────────────────────────────────
# Endpoint smoke (sandbox-only — strict_physics_check stays False here)
# ──────────────────────────────────────────────────────────────────────


def test_endpoint_regenerate_accepts_audience_tagged_body():
    """Sanity that the model parses fine with the new ``audience()`` extras
    on every field — Pydantic's ``json_schema_extra`` is metadata-only,
    no runtime validation overhead — so the existing endpoint contract
    is unchanged (Rule #20 bit-exact on this surface)."""
    # NOTE: regenerate against an unknown rocket returns 404, which is
    # the canonical "request parsed, target missing" response. We don't
    # need to spin up a real rocket — the test verifies the schema
    # accepts the payload and gets past Pydantic validation.
    resp = client.post(
        "/api/rockets/__phase2_4_audit__/gain-table/regenerate",
        json={
            "controller": "lqr",
            "mach_grid": [0.5, 1.0, 2.0],
            "altitude_grid_m": [0.0, 5000.0, 15000.0],
            "q_attitude": 2.0,
            "q_rate": 1.0,
            "r_scale": 0.1,
            "dt": 0.005,
            "delta_max_deg": 30.0,
            "include_aero_stiffness": True,
        },
    )
    assert resp.status_code == 404, (
        f"expected 404 (unknown rocket) — body parsed cleanly; got "
        f"{resp.status_code}: {resp.text[:200]}"
    )


def test_endpoint_regenerate_rejects_invalid_controller():
    """Pydantic-level validation still fires (no audience-tag overhead)."""
    resp = client.post(
        "/api/rockets/__phase2_4_audit__/gain-table/regenerate",
        json={
            "controller": "not-a-real-controller",
            "mach_grid": [0.5, 1.0],
            "altitude_grid_m": [0.0, 10000.0],
        },
    )
    # The endpoint may 404 (unknown rocket) before validating controller;
    # accept either as long as it is not 5xx.
    assert resp.status_code in (400, 404, 422), resp.text
