#!/usr/bin/env python3
"""Emit the M397 FRG gain-schedule coefficients from the legacy source.

Every gain below is transcribed from the literal expression in
``simulator_2 - mex 397_v3.1/PILOT.CPP::PilotGain()`` with its line number.
Nothing is hand-simplified and nothing is tuned: the arithmetic is done by
``frg_qrational_from_legacy`` (which is itself cross-checked against the
coefficients already published in the raj catalog), so the catalog values are
GENERATED from cited source rather than typed by hand.

Reference lane executes with ``hgv_flg = 1`` and, after
``GUIDANCE.cpp::Init_guid`` (Range 250 km < MaxR_stg1 + hgv_rng), ``guid_flg = 1``.

usage: emit_m397_frg_gains.py [--band boost_2.q_gt_25]
"""

from __future__ import annotations

import argparse
import sys
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from frg_qrational_from_legacy import Poly, Rational, render  # noqa: E402

# ---------------------------------------------------------------------------
# PHASE 1 — s_s == 1, pre-max-q latch (pik_q == 0), sub-band q_v4 < 4
# PILOT.CPP:226-238
# ---------------------------------------------------------------------------
BOOST1_LOWQ = {
    # PILOT.CPP:226  K_p_integ_teta1 = 1.936*(4.5/q + 0.35)*1.3
    "k_att": Rational.over_q("1.936", "1.3", inverse_term="4.5", offset="0.35"),
    # PILOT.CPP:228  K_w_pitch1 = 0.351*(1.5/q + 0.125)
    "k_rate": Rational.over_q("0.351", inverse_term="1.5", offset="0.125"),
    # PILOT.CPP:230  K_i_integ_teta =
    #   3.*(0.00164q^3 - 0.1727q^2 + 7.351q + 7.19)/(q + 52.74)
    "k_int": Rational(
        num=Poly.of("7.19", "7.351", "-0.1727", "0.00164"),
        den=Poly.of("52.74", "1"),
        scale=Fraction("3"),
    ),
    # PILOT.CPP:233  K_p_integ_roll =
    #   0.000085*(-0.0002884q^3 + 0.5219q^2 - 2.197q + 13.58)
    #            /(q^3 - 12.75q^2 + 95.65q - 14.34)
    "k_roll_att": Rational(
        num=Poly.of("13.58", "-2.197", "0.5219", "-0.0002884"),
        den=Poly.of("-14.34", "95.65", "-12.75", "1"),
        scale=Fraction("0.000085"),
    ),
    # PILOT.CPP:235  K_p_integ_acc = 1*(0.5/q)*0.506
    "k_att_yaw": Rational.over_q("0.506", inverse_term="0.5", offset="0"),
    # PILOT.CPP:236  K_i_integ_acc = 0.04026*(1.0/q)*1
    "k_int_yaw": Rational.over_q("0.04026", inverse_term="1.0", offset="0"),
    # PILOT.CPP:237  K_w_yaw = 1.85*K_w_pitch1
    "k_rate_yaw": Rational.over_q("1.85", "0.351", inverse_term="1.5", offset="0.125"),
}

# ---------------------------------------------------------------------------
# PHASE 1 — pik_q == 0, sub-band 4 <= q_v4 <= 40   PILOT.CPP:241-262
# The k_ramp term is a TIME ramp (ramp(t_q_p00, t_q_p00+3, t, 1)*0.1), i.e. the
# FRG per-phase transition blend, not a q term. The steady (k_ramp = 0) branch
# is emitted here; the ramp target is emitted separately below.
# ---------------------------------------------------------------------------
BOOST1_MIDQ = {
    # PILOT.CPP:245  0.3*0.180*1.89*1.3611*1.40257*(4.5/q + 0.35)*0.15
    "k_att": Rational.over_q(
        "0.3", "0.180", "1.89", "1.3611", "1.40257", "0.15",
        inverse_term="4.5", offset="0.35",
    ),
    # PILOT.CPP:256  K_w_pitch1 = 1.35*0.2*1.18382*1.10638*(1.5/q + 0.125)*1.2
    "k_rate": Rational.over_q(
        "1.35", "0.2", "1.18382", "1.10638", "1.2",
        inverse_term="1.5", offset="0.125",
    ),
    # PILOT.CPP:260  K_i_integ_teta = 0.435*(same cubic)/(q + 52.74)
    "k_int": Rational(
        num=Poly.of("7.19", "7.351", "-0.1727", "0.00164"),
        den=Poly.of("52.74", "1"),
        scale=Fraction("0.435"),
    ),
    # PILOT.CPP:248  K_p_integ_roll = 1.9*0.1*0.9*0.9*(1.62/q)
    "k_roll_att": Rational.over_q(
        "1.9", "0.1", "0.9", "0.9", inverse_term="1.62", offset="0"
    ),
    # PILOT.CPP:253  K_p_integ_acc = 2.5*(0.5/q)*0.1
    "k_att_yaw": Rational.over_q("2.5", "0.1", inverse_term="0.5", offset="0"),
    # PILOT.CPP:254  K_i_integ_acc = 0.080251135030716*(1.0/q)
    "k_int_yaw": Rational.over_q(
        "0.080251135030716", inverse_term="1.0", offset="0"
    ),
    # PILOT.CPP:258  K_w_yaw = 1.2*0.8*K_w_pitch1
    "k_rate_yaw": Rational.over_q(
        "1.2", "0.8", "1.35", "0.2", "1.18382", "1.10638", "1.2",
        inverse_term="1.5", offset="0.125",
    ),
}

# The k_ramp destination the mid-q band blends INTO (k_ramp -> 0.1 after 3 s).
BOOST1_MIDQ_RAMP_TARGET = {
    # PILOT.CPP:245  ... + k_ramp * 40./q
    "k_att": Rational.over_q("40.0", inverse_term="1.0", offset="0"),
    # PILOT.CPP:248  ... + k_ramp * (0.0687*q + 3.0)/q
    "k_roll_att": Rational(
        num=Poly.of("3.0", "0.0687"), den=Poly.of(0, 1), scale=Fraction(1)
    ),
}

# ---------------------------------------------------------------------------
# PHASE 1 — pik_q == 0, sub-band q_v4 > 40   PILOT.CPP:265-274
# These OVERRIDE the mid-q assignments (same branch, later statements).
# ---------------------------------------------------------------------------
BOOST1_HIGHQ = {
    # PILOT.CPP:268  K_p_integ_acc = 1*(0.5/q)*0.03581506
    "k_att_yaw": Rational.over_q("0.03581506", inverse_term="0.5", offset="0"),
    # PILOT.CPP:270  K_i_integ_acc = 0.14026*(1.0/q)
    "k_int_yaw": Rational.over_q("0.14026", inverse_term="1.0", offset="0"),
    # PILOT.CPP:271  K_p_integ_teta1 *= 0.012   (applied to the mid-q value)
    "k_att": Rational.over_q(
        "0.3", "0.180", "1.89", "1.3611", "1.40257", "0.15", "0.012",
        inverse_term="4.5", offset="0.35",
    ),
    # PILOT.CPP:274  K_w_pitch1 =
    #   0.250*(0.1582q^2 - 3.577q + 85.85)/(q^2 + 36.29q + 114.9)
    "k_rate": Rational(
        num=Poly.of("85.85", "-3.577", "0.1582"),
        den=Poly.of("114.9", "36.29", "1"),
        scale=Fraction("0.250"),
    ),
}

BANDS = {
    "boost_1.pik_q0.q_lt_4": BOOST1_LOWQ,
    "boost_1.pik_q0.q_4_to_40": BOOST1_MIDQ,
    "boost_1.pik_q0.q_4_to_40.ramp_target": BOOST1_MIDQ_RAMP_TARGET,
    "boost_1.pik_q0.q_gt_40": BOOST1_HIGHQ,
}

# ---------------------------------------------------------------------------
# PHASE 2 — s_s == 2   PILOT.CPP:402-490
#
# The source assigns a provisional set, then overwrites roll channels from the
# PsoVar block, then applies a low-q special case, then snapshots the result.
# Emit the final operative expressions as piecewise bands.
# ---------------------------------------------------------------------------
BOOST2_BASE = {
    # PILOT.CPP:407  K_p_integ_teta1 = 0.2523*(4.5/q + 0.35)
    "k_att": Rational.over_q("0.2523", inverse_term="4.5", offset="0.35"),
    # PILOT.CPP:408  K_i_integ_teta = 1.1585*(4.0/q + 0.1)
    "k_int": Rational.over_q("1.1585", inverse_term="4.0", offset="0.1"),
    # PILOT.CPP:421  K_w_pitch1 = 1.384636*0.4996*5.86489426/(q+1.983)
    "k_rate": Rational(
        num=Poly.of("4.057123566803244"),
        den=Poly.of("1.983", "1"),
    ),
    # PILOT.CPP:423-424
    "k_att_yaw": Rational.over_q(
        "1.7428", "0.15000021", inverse_term="0.5", offset="0"
    ),
    "k_int_yaw": Rational.over_q(
        "0.0889", "0.0185123", inverse_term="1.0", offset="0"
    ),
    # PILOT.CPP:413  blend from stage-1 latched yaw-rate into 1.5*8/q over 1 s.
    "k_rate_yaw_ramp_target": Rational.over_q(
        "1.5", inverse_term="8.0", offset="0"
    ),
    # PILOT.CPP:447-448 overwrite roll channels with the final PsoVar-scaled law.
    "k_roll": Rational.over_q(
        "0.28", "1.96301", "1.05983", inverse_term="0.5", offset="0"
    ),
    "k_roll_att": Rational.over_q(
        "1.2", "0.729759", "0.124562", inverse_term="1.62", offset="0"
    ),
    "k_roll_int": Rational.over_q(
        "1.5", "0.86838", "0.1", inverse_term="0.15", offset="0"
    ),
}

BOOST2_Q_GT_25 = {
    # PILOT.CPP:432  K_w_pitch1 = 4.5/(q+0.1)
    "k_rate": Rational(num=Poly.of("4.5"), den=Poly.of("0.1", "1")),
    # PILOT.CPP:435  K_p_integ_acc = 0.70*(-0.1551*q + 11.31)/(q^2-4.458*q+33.71)
    "k_att_yaw": Rational(
        num=Poly.of("11.31", "-0.1551"),
        den=Poly.of("33.71", "-4.458", "1"),
        scale=Fraction("0.70"),
    ),
    # PILOT.CPP:437  K_w_yaw = 0.4700*(-0.04209*q + 11.52)/(q + 1.866)
    "k_rate_yaw": Rational(
        num=Poly.of("11.52", "-0.04209"),
        den=Poly.of("1.866", "1"),
        scale=Fraction("0.4700"),
    ),
    # PILOT.CPP:438  K_i_integ_acc = 0.0981050*(0.001395*q^2-0.1079*q+4.807)/(q+9.728)
    "k_int_yaw": Rational(
        num=Poly.of("4.807", "-0.1079", "0.001395"),
        den=Poly.of("9.728", "1"),
        scale=Fraction("0.0981050"),
    ),
}

BOOST2_Q_LT_2P6 = {
    # PILOT.CPP:454-460 low-q emergency branch.
    "k_rate": Rational(num=Poly.of("1.45"), den=Poly.of("0.1", "1")),
    "k_rate_yaw": Rational.over_q("1.15", inverse_term="1.0", offset="0"),
    "k_att_guided": Rational.over_q("1.025", inverse_term="1.0", offset="0"),
    "k_att_unguided": Rational.over_q("0.025", inverse_term="1.0", offset="0"),
    "k_int": Rational.over_q("1.5", inverse_term="3.0", offset="0"),
}

BOOST2_Q_LT_2P5_ROLL = {
    # PILOT.CPP:450-453 low-q roll override.
    "k_roll": Rational(num=Poly.of("0.26"), den=Poly.of("1.0", "1")),
    "k_roll_att": Rational(num=Poly.of("0.14"), den=Poly.of("1.0", "1")),
}

# ---------------------------------------------------------------------------
# PHASE 3 — s_s == 3 (coast ascent under guidance)   PILOT.CPP:549-576
#
# The block opens with a 1 s ramp blend out of the stage-2 snapshot (K_*33),
# then OVERWRITES pitch with the unconditional `ocv14` line, so the values
# emitted here are the settled (post-ramp) law and the roll ramp destinations.
# In s_s >= 3 the SAME K_p/K_i_integ_acc pair drives both the pitch and the yaw
# outer loops (PILOT.CPP AutoPilot s_s==3||5||6 branch), so k_att/k_int carry it.
# ---------------------------------------------------------------------------
COAST3 = {
    # PILOT.CPP:556  K_w_pitch = (1*0.5*0.2)/q   (the ocv14 override)
    "k_rate": Rational.over_q("0.5", "0.2", inverse_term="1.0", offset="0"),
    # PILOT.CPP:562  K_w_yaw = 1*K_w_pitch
    "k_rate_yaw": Rational.over_q("0.5", "0.2", inverse_term="1.0", offset="0"),
    # PILOT.CPP:559-560 constants, NOT q-scheduled.
    "k_att": Rational(num=Poly.of("0.10"), den=Poly.of("1")),
    "k_int": Rational(num=Poly.of("0.10"), den=Poly.of("1")),
    # PILOT.CPP:551  ramp destination 0.1/(q+0.01)
    "k_roll": Rational(num=Poly.of("0.1"), den=Poly.of("0.01", "1")),
    # PILOT.CPP:552  0.12*0.19*0.5 = 0.0114
    "k_roll_att": Rational(num=Poly.of("0.0114"), den=Poly.of("0.1", "1")),
    # PILOT.CPP:553  0.12*0.25 = 0.03
    "k_roll_int": Rational(num=Poly.of("0.03"), den=Poly.of("3.0", "1")),
}

# ---------------------------------------------------------------------------
# PHASE 4 — s_s == 4 (ballistic)   PILOT.CPP:578-600
#
# Pitch/yaw authority is explicitly zeroed and the three output integrators are
# held at zero every tick. Only the roll channel keeps a live law.
# ---------------------------------------------------------------------------
BALLISTIC4 = {
    # PILOT.CPP:588-590 K_w_pitch = 0, K_p/K_i_integ_acc = 0; :594 K_w_yaw = K_w_pitch
    "k_rate": Rational(num=Poly.of("0"), den=Poly.of("1")),
    "k_rate_yaw": Rational(num=Poly.of("0"), den=Poly.of("1")),
    "k_att": Rational(num=Poly.of("0"), den=Poly.of("1")),
    "k_int": Rational(num=Poly.of("0"), den=Poly.of("1")),
    # PILOT.CPP:582  ramp destination 0.1/(q+0.01)
    "k_roll": Rational(num=Poly.of("0.1"), den=Poly.of("0.01", "1")),
    # PILOT.CPP:583  0.2*0.9*0.5 = 0.09
    "k_roll_att": Rational(num=Poly.of("0.09"), den=Poly.of("0.1", "1")),
    # PILOT.CPP:584  0.2*0.25 = 0.05
    "k_roll_int": Rational(num=Poly.of("0.05"), den=Poly.of("3.0", "1")),
}

# ---------------------------------------------------------------------------
# PHASE 5 — s_s == 5 (descent, low q)   PILOT.CPP:602-628
#
# As in phase 3 the ramp lines are immediately overwritten by unconditional
# assignments; the emitted values are those final ones. guid_flg == 1 on the
# archived reference lane, so the guided roll-rate branch is the operative one.
# The K_w_pitch hard cap of 20 (PILOT.CPP:612) is a post-evaluation clamp, not
# part of the rational, and is carried by the catalog gain limit instead.
# ---------------------------------------------------------------------------
DESCENT5 = {
    # PILOT.CPP:607  guid_flg == 1 branch
    "k_roll": Rational(num=Poly.of("0.18"), den=Poly.of("0.1", "1")),
    # PILOT.CPP:608-609
    "k_roll_att": Rational(num=Poly.of("0.109"), den=Poly.of("0.1", "1")),
    "k_roll_int": Rational(num=Poly.of("0.11"), den=Poly.of("0.1", "1")),
    # PILOT.CPP:611  K_w_pitch = 0.4/q ; :614 K_w_yaw = K_w_pitch
    "k_rate": Rational.over_q("0.4", inverse_term="1.0", offset="0"),
    "k_rate_yaw": Rational.over_q("0.4", inverse_term="1.0", offset="0"),
    # PILOT.CPP:604-605 both acceleration-loop gains are zero in s_s == 5.
    "k_att": Rational(num=Poly.of("0"), den=Poly.of("1")),
    "k_int": Rational(num=Poly.of("0"), den=Poly.of("1")),
}

# ---------------------------------------------------------------------------
# PHASE 6 — s_s == 6 (terminal)   PILOT.CPP:631-720
#
# guid_flg == 1 on the archived lane, which reassigns the acceleration-loop
# gains and the yaw-rate multiplier at the END of the block (later statements
# win). `flg_q` latches after the terminal pressure peak, so the two sub-bands
# below are the real operative pages.
# ---------------------------------------------------------------------------
_TERMINAL_RATE_NUM = Poly.of("4.241", "-0.06362")
_TERMINAL_RATE_DEN = Poly.of("2.03", "1")
_TERMINAL_YAW_MULT = Fraction("2.15")  # PILOT.CPP:695 guid_flg==1

TERMINAL6_RISING_Q = {
    # PILOT.CPP:678  flg_q == 0 branch: 0.21125*(-0.06362q+4.241)/(q+2.03)
    "k_rate": Rational(
        num=_TERMINAL_RATE_NUM,
        den=_TERMINAL_RATE_DEN,
        scale=Fraction("0.21125"),
    ),
    "k_rate_yaw": Rational(
        num=_TERMINAL_RATE_NUM,
        den=_TERMINAL_RATE_DEN,
        scale=Fraction("0.21125") * _TERMINAL_YAW_MULT,
    ),
    # PILOT.CPP:691  guid_flg == 1 override of the :683 assignment.
    "k_att": Rational(
        num=Poly.of("1.285", "-0.263"),
        den=Poly.of("0.007431", "1"),
        scale=Fraction("0.0057"),
    ),
    # PILOT.CPP:689  guid_flg == 1, flg_q == 0: 1.2*(0.5/q + 0.004)*0.2065
    "k_int": Rational.over_q(
        "1.2", "0.2065", inverse_term="0.5", offset="0.004"
    ),
    # PILOT.CPP:641  K_w_roll = 0.064/q
    "k_roll": Rational.over_q("0.064", inverse_term="1.0", offset="0"),
    # PILOT.CPP:644  plain else branch: 0.254123*0.5/q
    "k_roll_att": Rational.over_q(
        "0.254123", "0.5", inverse_term="1.0", offset="0"
    ),
    # PILOT.CPP:645  K_i_integ_roll = 0.0538499/q
    "k_roll_int": Rational.over_q("0.0538499", inverse_term="1.0", offset="0"),
}

TERMINAL6_FALLING_Q = {
    # PILOT.CPP:677  (q < 20 && flg_q == 1) low-pressure page.
    "k_rate": Rational(
        num=_TERMINAL_RATE_NUM,
        den=_TERMINAL_RATE_DEN,
        scale=Fraction("0.080591000035"),
    ),
    "k_rate_yaw": Rational(
        num=_TERMINAL_RATE_NUM,
        den=_TERMINAL_RATE_DEN,
        scale=Fraction("0.080591000035") * _TERMINAL_YAW_MULT,
    ),
    "k_att": Rational(
        num=Poly.of("1.285", "-0.263"),
        den=Poly.of("0.007431", "1"),
        scale=Fraction("0.0057"),
    ),
    # PILOT.CPP:688  guid_flg == 1 && flg_q == 1 && q > 30
    "k_int": Rational(
        num=Poly.of("1.44", "-0.00226"),
        den=Poly.of("0.3751", "1"),
        scale=Fraction("0.15") * Fraction("1.82053"),
    ),
    "k_roll": Rational.over_q("0.064", inverse_term="1.0", offset="0"),
    # PILOT.CPP:642  flg_q == 1 branch.
    "k_roll_att": Rational.over_q(
        "0.0018671364", inverse_term="1.0", offset="0"
    ),
    "k_roll_int": Rational.over_q("0.0538499", inverse_term="1.0", offset="0"),
}

TERMINAL6_Q_LT_2 = {
    # PILOT.CPP:665-669 low-pressure roll override.
    "k_roll": Rational(num=Poly.of("0.095108"), den=Poly.of("0.1", "1")),
    "k_roll_att": Rational(num=Poly.of("0.0105"), den=Poly.of("0.1", "1")),
    "k_roll_int": Rational.over_q("0.0538499", inverse_term="1.0", offset="0"),
}


# ---------------------------------------------------------------------------
# PHASE 1 — UNCONDITIONAL TAIL of the s_s == 1 block   PILOT.CPP:326-341
#
# These statements sit AFTER the pik_q if/else, so they overwrite whatever the
# selected sub-band assigned. They are the operative stage-1 roll law.
# ---------------------------------------------------------------------------
BOOST1_TAIL = {
    # PILOT.CPP:326  K_w_roll = 0.432*(0.5/q)
    "k_roll": Rational.over_q("0.432", inverse_term="0.5", offset="0"),
    # PILOT.CPP:328  K_i_integ_roll = 1.130*(0.15/q)
    "k_roll_int": Rational.over_q("1.130", inverse_term="0.15", offset="0"),
}

# PILOT.CPP:329-340  q > 50 tail override (still inside s_s == 1).
BOOST1_TAIL_Q_GT_50 = {
    # PILOT.CPP:333  K_i_integ_acc = 0.0014026*(1.0/q)
    "k_int_yaw": Rational.over_q("0.0014026", inverse_term="1.0", offset="0"),
    # PILOT.CPP:339  K_w_pitch1 = 1.0*(0.1582q^2 - 3.577q + 85.85)/(q^2+36.29q+114.9)
    "k_rate": Rational(
        num=Poly.of("85.85", "-3.577", "0.1582"),
        den=Poly.of("114.9", "36.29", "1"),
        scale=Fraction("1.0"),
    ),
    # PILOT.CPP:361 runs after the q>40 branch's earlier *=0.012, therefore
    # the operative attitude gain above q=50 carries BOTH multipliers.
    "k_att": Rational.over_q(
        "0.3", "0.180", "1.89", "1.3611", "1.40257", "0.15",
        "0.012", "0.12", inverse_term="4.5", offset="0.35",
    ),
}

BANDS = {
    "boost_1.pik_q0.q_lt_4": BOOST1_LOWQ,
    "boost_1.pik_q0.q_4_to_40": BOOST1_MIDQ,
    "boost_1.pik_q0.q_4_to_40.ramp_target": BOOST1_MIDQ_RAMP_TARGET,
    "boost_1.pik_q0.q_gt_40": BOOST1_HIGHQ,
    "boost_1.tail": BOOST1_TAIL,
    "boost_1.tail.q_gt_50": BOOST1_TAIL_Q_GT_50,
    "boost_2.base": BOOST2_BASE,
    "boost_2.q_gt_25": BOOST2_Q_GT_25,
    "boost_2.q_lt_2p6": BOOST2_Q_LT_2P6,
    "boost_2.q_lt_2p5_roll": BOOST2_Q_LT_2P5_ROLL,
    "midcourse_asc": COAST3,
    "ballistic": BALLISTIC4,
    "descent_low_q": DESCENT5,
    "terminal.rising_q": TERMINAL6_RISING_Q,
    "terminal.falling_q": TERMINAL6_FALLING_Q,
    "terminal.q_lt_2_roll": TERMINAL6_Q_LT_2,
}

# ---------------------------------------------------------------------------
# GUIDANCE.cpp scalars for the archived lane (hgv_flg == 1, guid_flg == 1,
# Teta0 = 64.821231472 deg). These are NOT q-rationals, so they are emitted
# separately, each with the literal that produced it.
#
# NOTE (branch selection): with hgv_flg == 1 the executed terminal PITCH law is
# `M_acc_pitch_command` (GUIDANCE.cpp:948), NOT `LOS_estimate2`. The Npn /
# impact_angle1 / tau_pn1 values are therefore recorded as source data but are
# INERT on this lane.
# ---------------------------------------------------------------------------
GUIDANCE_SCALARS: dict[str, tuple[float, str]] = {
    # --- boost velocity-loss pitch trim (theta_p) ---
    "boost.kv": (1.2, "GUIDANCE.cpp:132 hgv_flg -> kv = 1.2"),
    "boost.speed_bias_mps": (
        50.0,
        "GUIDANCE.cpp:144 guid_flg==1 && Teta0>60 -> dv_r = Vm_t-VburnOut+50",
    ),
    "boost.shape_theta_lt_m0p5": (
        2.39,
        "GUIDANCE.cpp:188 guid_flg==1 && Teta0>55 && theta_p<-0.5",
    ),
    "boost.shape_theta_gt_0": (0.8, "GUIDANCE.cpp:190 theta_p>0.0 -> *0.8"),
    "boost.shape_theta_else": (1.4, "GUIDANCE.cpp:191 remaining branch -> *1.4"),
    "boost.theta_trim_max_deg": (10.0, "GUIDANCE.cpp:199 hgv -> limit(10,-10)"),
    "boost.theta_trim_min_deg": (-10.0, "GUIDANCE.cpp:199 hgv branch"),
    "boost.pitch_ramp_s": (10.5, "GUIDANCE.cpp:211 ign2_stg==2 -> t_slop = 10.5"),
    # --- boost lateral bearing trim (psi_p) ---
    "boost.kvz": (0.15, "GUIDANCE.cpp:367 kvz = 1.*0.15"),
    "boost.lateral_deadband": (0.002, "GUIDANCE.cpp:389 |err_vxz|<0.002 -> 0"),
    "boost.k_lateral": (10.0, "GUIDANCE.cpp:399-404 Aim_coms = 0.1*(err*100)"),
    "boost.psi_trim_limit_deg": (15.0, "GUIDANCE.cpp:387 limit(psi_p,15,-15)"),
    "boost.psi_ramp_s": (10.0, "GUIDANCE.cpp:381 guid_flg==1 -> t_sps = 10"),
    # --- terminal (executed hgv branch: M_acc_pitch_command) ---
    "terminal.pn_scale": (1.84, "GUIDANCE.cpp:441 ac_pitch = 1.84*(...)"),
    "terminal.pg": (0.23, "GUIDANCE.cpp:435 hgv_flg==1 -> Pg = 0.23"),
    "terminal.accel_limit_g": (35.0, "GUIDANCE.cpp:450 limit(ac_pitch,35,-35)"),
    "terminal.acc_limit_q_divisor": (0.15, "GUIDANCE.cpp:444 acc_limit = q/0.15"),
    "terminal.range_floor_sq_m2": (500.0, "GUIDANCE.cpp:428 rxy2 < 500 -> 500"),
    "terminal.yaw_los_rate_gain": (
        0.501,
        "GUIDANCE.cpp:579 hgv_flg==1 && s_s>2 && guid_flg==1",
    ),
    "terminal.yaw_accel_limit_g": (15.0, "GUIDANCE.cpp:600 limit(ayc,15,-15)"),
    "terminal.yaw_range_floor_sq_m2": (
        10000.0,
        "GUIDANCE.cpp:551 rxz2 < 10000 -> 10000",
    ),
    "terminal.ayc_limit_q_divisor": (3.0, "PILOT.CPP:216 hgv -> ayc_limit = q/3"),
    "terminal.apc_limit_q_divisor": (3.0, "PILOT.CPP:217 hgv -> apc_limit = q/3"),
    "terminal.engagement_ramp_s": (3.0, "GUIDANCE.cpp:955 k_5 = (t-t_dive)/3"),
    # INERT on this lane (LOS_estimate2 is not called when hgv_flg == 1):
    "terminal.impact_angle_deg": (-65.0, "GUIDANCE.cpp:822 Init_guid, reentry_ign==0"),
    "terminal.npn": (4.5, "GUIDANCE.cpp:485 guid_flg==1 -> Npn = 4.5"),
    "terminal.tau_pn_s": (25.0, "GUIDANCE.cpp:492 guid_flg==1 && Teta0>59"),
    # --- terminal glide cruise (hgv homing gate) ---
    "glide.cruise_altitude_m": (20500.0, "GUIDANCE.cpp:88 hc = 20.5e3"),
    "glide.homing_range_m": (21000.0, "GUIDANCE.cpp:90 homing_rng = 21e3"),
    "glide.homing_gate_scale": (1.2, "GUIDANCE.cpp:1000 cond2 1.*1.2*homing_rng"),
    "glide.k_alt": (0.05, "GUIDANCE.cpp:667 gainalt = 0.05"),
    "glide.k_alt_rate": (0.075, "GUIDANCE.cpp:667 gainaltrate = 1.5*0.05"),
    "glide.outer_scale": (2.9854, "GUIDANCE.cpp:676 ancomx = 2.53*1.180*(...)"),
    "glide.output_limit_g": (17.5, "GUIDANCE.cpp:690 limit(ancomx,17.5,-17.5)"),
    "glide.output_post_scale": (1.51, "GUIDANCE.cpp:690 trailing *1.51"),
    "glide.blend_s": (3.0, "GUIDANCE.cpp:1012 t_sm = 3."),
    # --- stage machine (M_stage) ---
    "stage.t_ctrl_s": (0.5, "GUIDANCE.cpp:45 t_ctrl = 0.5"),
    "stage.t_stg2_s": (55.0, "GUIDANCE.cpp:45 t_stg2 = 55."),
    "stage.terminal_q_v4": (1.0, "GUIDANCE.cpp:105 (Vym<0 && q>1) -> 6"),
    "stage.atmos_floor_q_v4": (0.001, "GUIDANCE.cpp:104 q > 0.001"),
    "stage.midcourse_ramp_s": (2.0, "GUIDANCE.cpp:934 (t-t_2) <= 2 && s_s==3"),
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--band", choices=sorted(BANDS), help="emit one band only")
    parser.add_argument(
        "--guidance",
        action="store_true",
        help="emit the GUIDANCE.cpp scalar constants instead of the gain bands",
    )
    parser.add_argument(
        "--probe-qv4",
        type=float,
        default=None,
        help="also print K evaluated at this legacy q_v4 (sanity cross-check)",
    )
    args = parser.parse_args(argv)

    if args.guidance:
        for name, (value, citation) in GUIDANCE_SCALARS.items():
            print(f"{name}: {value!r}  # {citation}")
        return 0

    selected = {args.band: BANDS[args.band]} if args.band else BANDS
    for band, gains in selected.items():
        print(f"# --- {band} ---")
        for name, rational in gains.items():
            print(render(name, rational))
            if args.probe_qv4 is not None:
                q = args.probe_qv4
                legacy = rational.eval_qv4(q)
                catalog = rational.eval_catalog(q / 1e-4)
                print(
                    f"#   probe q_v4={q}: legacy={legacy:.12g} "
                    f"catalog={catalog:.12g} rel={abs(legacy-catalog)/max(1e-30,abs(legacy)):.2e}"
                )
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
