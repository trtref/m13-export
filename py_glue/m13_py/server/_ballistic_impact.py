# SPDX-License-Identifier: Apache-2.0
#
# Open-loop ballistic impact-vs-aim miss (CEP) — J-R7.71.
#
# The closed-loop ``ClosedLoopRunner`` reports a closest-point-of-approach miss
# (``RunResponse.miss``, metric_kind='cpa') for guided intercept/glide/cruise
# runs. A genuinely unguided ``ballistic`` mission stays on the open-loop
# ``sim.run()`` path and never built a runner — so the operator's Stage 2.4
# target (a fixed aim point) produced NO accuracy KPI even though the rocket
# physically lands somewhere and the aim point is known. That was the Rule #16
# F12 partial-reach finding from the Page 2.4 deep inspection (Rule #31): the
# target reaches ``target_pose`` for every regime, but only the guided branch
# consumed it for a miss metric.
#
# This module closes that gap by computing the ground-impact-vs-aim horizontal
# CEP from the REAL 6-DOF descent (not a re-propagation, not an estimate — so
# Rule #34 does not apply; the value is as real as apogee). Honest by
# construction (Rule #36): returns ``None`` whenever the metric does not apply,
# never a fabricated impact.
from __future__ import annotations

import math
from typing import List, Optional, Protocol, Sequence

from .schemas import MissReport, TargetPose


class _Snapshot(Protocol):
    """Structural type for the trajectory samples this helper reads.

    Both ``schemas.SnapshotOut`` and the raw C++ ``SimSnapshot`` binding
    satisfy it, so the caller can pass either without a copy.
    """

    t: float
    altitude: float
    pos_ned: Sequence[float]


def _is_static_aim(target_pose: TargetPose) -> bool:
    """A ballistic impact-vs-aim CEP is only well-defined against a FIXED aim
    point. A moving target needs the closed-loop CPA instead (and the
    ballistic regime cannot even select one — ``mission.yaml`` coupling), so a
    non-zero velocity/acceleration here is a direct-API edge case we decline
    rather than mis-report (Rule #36)."""
    for component in (*target_pose.velocity_ned, *target_pose.acceleration_ned):
        if abs(float(component)) > 0.0:
            return False
    return True


def compute_ballistic_impact_miss(
    history: List[_Snapshot],
    target_pose: Optional[TargetPose],
    success_radius_m: Optional[float],
    target_radius_m: Optional[float] = None,
    success_tof_s: Optional[float] = None,
) -> Optional[MissReport]:
    """Ground-impact-vs-aim horizontal miss (CEP) from an open-loop descent.

    Walks the real trajectory, finds the post-apogee crossing of the aim
    altitude, linearly interpolates the horizontal position at that crossing
    (the same sub-step technique the closed-loop CPA uses for terminal
    accuracy without shrinking the integration step), and returns the
    horizontal distance to the fixed aim point.

    Returns ``None`` — and the UI then renders ``"—"`` (Rule #36) — when the
    metric does not apply:

      * no aim point (``target_pose is None``);
      * a moving aim point (``velocity_ned``/``acceleration_ned`` non-zero);
      * fewer than two samples or a degenerate ``position_ned``;
      * a trajectory that never descends back through the aim altitude within
        the sim window (i.e. it did not impact — never a fabricated miss).

    All scalar comparisons are NaN-safe (Rule #12): a non-finite intermediate
    surfaces as ``None`` (unavailable), never a poisoned number.
    """
    if target_pose is None or len(history) < 2:
        return None
    if not _is_static_aim(target_pose):
        return None

    position_ned = target_pose.position_ned
    if len(position_ned) < 3:
        return None
    aim_n_m = float(position_ned[0])
    aim_e_m = float(position_ned[1])
    aim_d_m = float(position_ned[2])
    if not (math.isfinite(aim_n_m) and math.isfinite(aim_e_m) and math.isfinite(aim_d_m)):
        return None
    # pos_ned is NED (down positive) so the aim plane's pad-relative altitude
    # is ``-down``; snapshot ``altitude`` is the same ``-pos(2)`` datum
    # (core_cpp simulator.cpp:296), so the two are directly comparable.
    aim_altitude_m = -aim_d_m

    apogee_index = 0
    apogee_altitude_m = float(history[0].altitude)
    for i in range(1, len(history)):
        altitude_m = float(history[i].altitude)
        if math.isfinite(altitude_m) and altitude_m > apogee_altitude_m:
            apogee_altitude_m = altitude_m
            apogee_index = i

    # First descent crossing of the aim altitude after apogee.
    for i in range(apogee_index + 1, len(history)):
        altitude_prev_m = float(history[i - 1].altitude)
        altitude_curr_m = float(history[i].altitude)
        if not (math.isfinite(altitude_prev_m) and math.isfinite(altitude_curr_m)):
            continue
        # Descending through the aim plane: prev above, curr at/below.
        if altitude_prev_m > aim_altitude_m >= altitude_curr_m:
            span_m = altitude_prev_m - altitude_curr_m
            frac = 0.0 if span_m <= 0.0 else (altitude_prev_m - aim_altitude_m) / span_m
            frac = min(max(frac, 0.0), 1.0)
            p_prev = history[i - 1].pos_ned
            p_curr = history[i].pos_ned
            impact_n_m = float(p_prev[0]) + frac * (float(p_curr[0]) - float(p_prev[0]))
            impact_e_m = float(p_prev[1]) + frac * (float(p_curr[1]) - float(p_prev[1]))
            impact_time_s = float(history[i - 1].t) + frac * (
                float(history[i].t) - float(history[i - 1].t)
            )
            horizontal_miss_m = math.hypot(impact_n_m - aim_n_m, impact_e_m - aim_e_m)
            if not math.isfinite(horizontal_miss_m):
                return None
            hit: Optional[bool] = None
            if success_radius_m is not None and math.isfinite(success_radius_m):
                hit = bool(horizontal_miss_m <= success_radius_m)
            # J-R7.MISSION-TARGET-SIM-REACH — physical-footprint gate (Stage 2.5
            # target.radius_m), distinct from the accuracy/CEP gate above.
            physical_hit: Optional[bool] = None
            if target_radius_m is not None and math.isfinite(target_radius_m):
                physical_hit = bool(horizontal_miss_m <= target_radius_m)
            # Time-on-target gate: the achieved ToF is the ground-impact time.
            tof_met: Optional[bool] = None
            if (
                success_tof_s is not None
                and math.isfinite(success_tof_s)
                and math.isfinite(impact_time_s)
            ):
                tof_met = bool(impact_time_s <= success_tof_s)
            return MissReport(
                metric_kind="ballistic_impact",
                intercepted=False,
                miss_distance_m=horizontal_miss_m,
                # Zero by construction — the crossing is taken AT the aim plane —
                # so reporting a vertical miss would be noise, not signal.
                miss_vertical_m=None,
                time_of_cpa_s=impact_time_s,
                min_range_m=None,
                success_radius_m=success_radius_m,
                hit=hit,
                target_radius_m=target_radius_m,
                physical_hit=physical_hit,
                success_tof_s=success_tof_s,
                tof_met=tof_met,
            )

    # Never returned through the aim altitude ⇒ no impact in the sim window.
    return None
