"""SDRE per-phase weight + terminal-diag influence tests (J-SDRE-TERMINAL,
Rule #99).

The pre-existing SDRE steady-state weights (Q_attitude, Q_rate, R_control,
online_solve) already have coverage via test_sdre_parity.py + wire tests;
this file proves the newly-added terminal + per-phase fields actually
change the C++ SDRE controller state.

  * ``sdre_per_phase_weights``     — toggle the terminal-weight schedule
  * ``sdre_q_attitude_terminal``   — terminal-phase attitude penalty
  * ``sdre_q_rate_terminal``       — terminal-phase body-rate penalty
  * ``sdre_r_control_terminal``    — terminal-phase control effort
"""
from __future__ import annotations

import pytest

import m13_py
from m13_py.server.gnc_factories import _apply_sdre_weights
from m13_py.server.schemas import ControlParams

gnc = m13_py.gnc


def _cfg() -> "gnc.SdreControllerParams":
    return gnc.SdreControllerParams()


def test_defaults_match_cpp_baseline():
    cfg = _cfg()
    assert list(cfg.Q_attitude_terminal) == [2.5, 2.5, 2.5]
    assert list(cfg.Q_rate_terminal) == [0.25, 0.25, 0.25]
    assert list(cfg.R_control_terminal) == [3.0, 3.0, 3.0]
    assert cfg.per_phase_weights is False


def test_q_attitude_reaches_cpp():
    """J-SDRE-TERMINAL (Rule #99 closure of the 3 pre-existing SDRE steady-
    state gaps too). The wire path is a straight `_apply_sdre_weights` write."""
    cfg = _cfg()
    _apply_sdre_weights(cfg, ControlParams(sdre_q_attitude=[5.0, 20.0, 5.0]))
    assert list(cfg.Q_attitude) == [5.0, 20.0, 5.0]


def test_q_rate_reaches_cpp():
    cfg = _cfg()
    _apply_sdre_weights(cfg, ControlParams(sdre_q_rate=[0.5, 2.0, 0.5]))
    assert list(cfg.Q_rate) == [0.5, 2.0, 0.5]


def test_r_control_reaches_cpp():
    cfg = _cfg()
    _apply_sdre_weights(cfg, ControlParams(sdre_r_control=[2.0, 3.0, 2.0]))
    assert list(cfg.R_control) == [2.0, 3.0, 2.0]


def test_per_phase_weights_toggle_reaches_cpp():
    cfg = _cfg()
    _apply_sdre_weights(cfg, ControlParams(sdre_per_phase_weights=True))
    assert cfg.per_phase_weights is True
    _apply_sdre_weights(cfg, ControlParams(sdre_per_phase_weights=False))
    assert cfg.per_phase_weights is False


def test_q_attitude_terminal_reaches_cpp():
    cfg = _cfg()
    _apply_sdre_weights(
        cfg, ControlParams(sdre_q_attitude_terminal=[5.0, 10.0, 5.0])
    )
    assert list(cfg.Q_attitude_terminal) == [5.0, 10.0, 5.0]


def test_q_rate_terminal_reaches_cpp():
    cfg = _cfg()
    _apply_sdre_weights(
        cfg, ControlParams(sdre_q_rate_terminal=[0.5, 1.0, 0.5])
    )
    assert list(cfg.Q_rate_terminal) == [0.5, 1.0, 0.5]


def test_r_control_terminal_reaches_cpp():
    cfg = _cfg()
    _apply_sdre_weights(
        cfg, ControlParams(sdre_r_control_terminal=[2.0, 4.0, 2.0])
    )
    assert list(cfg.R_control_terminal) == [2.0, 4.0, 2.0]


def test_all_terminal_none_is_bit_exact_default_path():
    """Rule #20: ControlParams with no SDRE terminal fields must leave the
    C++ SdreControllerParams defaults byte-identical."""
    cfg = _cfg()
    baseline_pp = cfg.per_phase_weights
    baseline_qat = list(cfg.Q_attitude_terminal)
    baseline_qrt = list(cfg.Q_rate_terminal)
    baseline_rt = list(cfg.R_control_terminal)
    _apply_sdre_weights(cfg, ControlParams())
    assert cfg.per_phase_weights == baseline_pp
    assert list(cfg.Q_attitude_terminal) == baseline_qat
    assert list(cfg.Q_rate_terminal) == baseline_qrt
    assert list(cfg.R_control_terminal) == baseline_rt


def test_partial_terminal_only_overwrites_authored_fields():
    """Partial payloads keep untouched terminal fields at defaults."""
    cfg = _cfg()
    _apply_sdre_weights(
        cfg,
        ControlParams(
            sdre_q_attitude_terminal=[9.0, 9.0, 9.0],
        ),
    )
    assert list(cfg.Q_attitude_terminal) == [9.0, 9.0, 9.0]
    # untouched
    assert list(cfg.Q_rate_terminal) == [0.25, 0.25, 0.25]
    assert list(cfg.R_control_terminal) == [3.0, 3.0, 3.0]


@pytest.mark.parametrize(
    "bad",
    [
        {"sdre_q_attitude_terminal": [1.0, 2.0]},           # wrong length
        {"sdre_q_attitude_terminal": [1.0, 2.0, 3.0, 4.0]},  # wrong length
        {"sdre_q_rate_terminal": [1.0, 2.0, 3.0, 4.0]},      # wrong length
        {"sdre_r_control_terminal": [1.0]},                   # wrong length
    ],
)
def test_adversarial_terminal_payloads_rejected(bad):
    with pytest.raises(Exception):
        ControlParams(**bad)
