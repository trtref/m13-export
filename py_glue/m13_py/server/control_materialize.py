# SPDX-License-Identifier: Apache-2.0
"""Catalog control-tuning materializer (J-CAT-CONTROL.0-MATERIALIZE).

CATALOG_CONTROL_COMPLETENESS_PLAN.md Phase 0 — read-only truth extractor:
build the LIVE pybind ``PIDCascadeParams`` exactly the production run path
does (``schemas.ControlParams`` → ``gnc_factories._apply_pid_gains``) from a
catalog ``recommended_gnc.control_tuning`` block, and snapshot every flat
wire field with its provenance tier:

  * ``catalog``            — the per-axis key is written in the YAML block.
  * ``catalog_broadcast``  — covered by a ``pid_kp/ki/kd`` broadcast key.
  * ``cpp_default``        — operator field absent; C++ default is live.
  * ``expert_default``     — expert field absent; C++ default is live.

The snapshot is the executable answer to «which values actually entered
``PIDCascadeAutopilot`` in the catalog reference run?» — no value is read
from the pure-Python mirror table; every value comes from the REAL pybind
object after the REAL apply path ran (Rule #36 output provenance).

``verify_cpp_defaults_parity()`` is the Rule #14 anchor: the pure-Python
``control_contract.PID_CASCADE_CPP_DEFAULTS`` table (used by the pure-doc
tools) must match the live pybind defaults bit-exactly, else this module
raises — a C++ default drift can never silently change the meaning of the
contract table.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

import numpy as np

from .control_contract import (
    PID_CASCADE_ALT_HOLD_FIELDS,
    PID_CASCADE_CPP_DEFAULTS,
    PID_CASCADE_EXPERT_FIELDS,
    PID_CASCADE_OPERATOR_FIELDS,
    classify_sources,
)

#: Flat wire field → how to read it off the pybind ``PIDCascadeParams``.
#: Scalars map to an attribute name; Vector3 members map to (attribute, index)
#: with the C++ element order (roll=0, pitch=1, yaw=2).
_SCALAR_ATTRS: Dict[str, str] = {
    "kp_pitch": "Kp_rate_pitch", "ki_pitch": "Ki_rate_pitch", "kd_pitch": "Kd_rate_pitch",
    "kp_yaw": "Kp_rate_yaw", "ki_yaw": "Ki_rate_yaw", "kd_yaw": "Kd_rate_yaw",
    "kp_roll": "Kp_rate_roll", "ki_roll": "Ki_rate_roll", "kd_roll": "Kd_rate_roll",
    "k_att_pitch": "K_att_pitch", "k_att_yaw": "K_att_yaw", "k_att_roll": "K_att_roll",
    "k_att_i_pitch": "K_att_i_pitch", "k_att_i_yaw": "K_att_i_yaw",
    "k_att_i_roll": "K_att_i_roll",
    "att_integrator_leak_hz": "att_integrator_leak_hz",
    "omega_cmd_max": "omega_cmd_max",
    "omega_lpf_alpha": "omega_lpf_alpha",
    "omega_lpf_cutoff_hz": "omega_lpf_cutoff_hz",
    # Alpha-hold authority policy knobs (J-ALPHA-AUTH). Scalars 1:1.
    "alpha_trim_ff_gain": "alpha_trim_ff_gain",
    "integral_authority_qbar_coeff": "integral_authority_qbar_coeff",
    "moment_max_qbar_coeff": "moment_max_qbar_coeff",
    "alpha_ff_limit_rad": "alpha_ff_limit_rad",
    # Control-layer altitude-hold PID (J-CTRL-ALT-HOLD). Scalars 1:1; the
    # boolean output-mode flag reads back as float(bool) = 0.0/1.0.
    "alt_hold_kp_per_qbar": "alt_hold_kp_per_qbar",
    "alt_hold_ki": "alt_hold_ki",
    "alt_hold_kd": "alt_hold_kd",
    "alt_hold_err_norm_scale": "alt_hold_err_norm_scale",
    "alt_hold_integral_clamp": "alt_hold_integral_clamp",
    "alt_hold_p_term_clamp_rad": "alt_hold_p_term_clamp_rad",
    "alt_hold_d_term_clamp_rad": "alt_hold_d_term_clamp_rad",
    "alt_hold_k_rate_damp": "alt_hold_k_rate_damp",
    "alt_hold_rate_filter_beta": "alt_hold_rate_filter_beta",
    "alt_hold_cmd_limit_rad": "alt_hold_cmd_limit_rad",
    "alt_hold_direct_fin_output": "alt_hold_direct_fin_output",
}

_VECTOR3_ATTRS: Dict[str, tuple] = {
    "att_integrator_clamp_roll": ("att_integrator_clamp", 0),
    "att_integrator_clamp_pitch": ("att_integrator_clamp", 1),
    "att_integrator_clamp_yaw": ("att_integrator_clamp", 2),
    "moment_max_roll": ("moment_max", 0),
    "moment_max_pitch": ("moment_max", 1),
    "moment_max_yaw": ("moment_max", 2),
    "integrator_clamp_roll": ("integrator_clamp", 0),
    "integrator_clamp_pitch": ("integrator_clamp", 1),
    "integrator_clamp_yaw": ("integrator_clamp", 2),
    "kaw_att_back_calc_roll": ("Kaw_att_back_calc", 0),
    "kaw_att_back_calc_pitch": ("Kaw_att_back_calc", 1),
    "kaw_att_back_calc_yaw": ("Kaw_att_back_calc", 2),
    "kaw_back_calc_roll": ("Kaw_back_calc", 0),
    "kaw_back_calc_pitch": ("Kaw_back_calc", 1),
    "kaw_back_calc_yaw": ("Kaw_back_calc", 2),
}


def snapshot_pid_cascade(cfg: Any) -> Dict[str, float]:
    """Flatten a live pybind ``PIDCascadeParams`` into wire-named floats."""
    out: Dict[str, float] = {}
    for field, attr in _SCALAR_ATTRS.items():
        out[field] = float(getattr(cfg, attr))
    for field, (attr, idx) in _VECTOR3_ATTRS.items():
        vec = np.asarray(getattr(cfg, attr), dtype=float).reshape(-1)
        out[field] = float(vec[idx])
    return out


def _fresh_params() -> Any:
    import m13_py  # deferred: keeps this module importable pre-build

    return m13_py.gnc.PIDCascadeParams()


def verify_cpp_defaults_parity() -> None:
    """Rule #14 — the pure-Python defaults table mirrors the live C++ defaults.

    Raises ``RuntimeError`` naming every drifted field (Rule #13 fail-loud).
    """
    live = snapshot_pid_cascade(_fresh_params())
    drift = {
        field: (PID_CASCADE_CPP_DEFAULTS[field], live[field])
        for field in PID_CASCADE_CPP_DEFAULTS
        if PID_CASCADE_CPP_DEFAULTS[field] != live[field]
    }
    if drift:
        lines = ", ".join(
            f"{f}: table={t!r} live={l!r}" for f, (t, l) in sorted(drift.items())
        )
        raise RuntimeError(
            "control_contract.PID_CASCADE_CPP_DEFAULTS drifted from the live "
            f"pybind PIDCascadeParams defaults — update the table ({lines})"
        )


def materialize_pid_cascade(
    control_tuning: Optional[Dict[str, Any]],
    *,
    rocket_id: str,
) -> Dict[str, Any]:
    """Materialize the FULL effective ``PIDCascadeParams`` for a catalog block.

    Runs the PRODUCTION apply path (``ControlParams`` → ``_apply_pid_gains``)
    on a fresh pybind params object and returns::

        {
          "rocket_id": ...,
          "controller": "pid-cascade",
          "fields": { <wire field>: {"value": float, "source": str}, ... },
        }

    Sources per ``control_contract.classify_sources``. Every ``value`` is
    read back from the live pybind object AFTER the apply ran, so the
    snapshot is the exact truth the autopilot ctor receives (plan Phase 0
    acceptance: «هذه هي قيم PIDCascadeParams الكاملة التي أعطت نتيجة
    الكتالوج»).
    """
    from .gnc_factories import _apply_pid_gains
    from .schemas import ControlParams

    verify_cpp_defaults_parity()

    tuning = dict(control_tuning or {})
    params = ControlParams(**tuning)  # validates envelopes (Rule #32)
    cfg = _fresh_params()
    _apply_pid_gains(cfg, params)
    values = snapshot_pid_cascade(cfg)
    sources = classify_sources(tuning)

    # J-CTRL-ALT-HOLD-MIGRATION — the alt-hold PID is an OPTIONAL feature group:
    # snapshot it ONLY for a rocket that opts in (authors an alt_hold_* key).
    # Mirrors control_contract.materialize_full_tuning so the two stay bit-equal
    # (test_materialize_matches_production_apply_semantics).
    authors_alt_hold = any(
        field in tuning and tuning[field] is not None
        for field in PID_CASCADE_ALT_HOLD_FIELDS
    )
    active_fields = PID_CASCADE_OPERATOR_FIELDS + PID_CASCADE_EXPERT_FIELDS + (
        PID_CASCADE_ALT_HOLD_FIELDS if authors_alt_hold else ()
    )
    fields = {
        field: {"value": values[field], "source": sources[field]}
        for field in active_fields
    }
    return {
        "rocket_id": rocket_id,
        "controller": "pid-cascade",
        "fields": fields,
    }
