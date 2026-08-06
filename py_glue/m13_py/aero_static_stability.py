"""Shared aerodynamic-table static-stability derivation.

The catalog and runtime author ``CN``/``CM`` against Mach and angle of attack.
For a fixed moment-reference station, the aerodynamic centre is

    x_cp = x_ref - d_ref * Cm_alpha_ref / CN_alpha

and each loading-state margin is ``(x_cp - x_cg) / d_ref``.

This module is intentionally independent of the server and pybind layers so
the catalog generator, control-design path, and tests use exactly the same
small-angle slope convention and moment-reference algebra.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

SMALL_ANGLE_FIT_DEG = 6.0


def origin_slope_per_rad(
    angle_axis_deg: Sequence[float],
    values_row: Sequence[float],
) -> float:
    """Least-squares slope through the origin over the small-angle window."""
    if len(angle_axis_deg) != len(values_row):
        raise ValueError("angle axis and coefficient row lengths differ")

    sxx = 0.0
    sxy = 0.0
    for angle_deg, coefficient in zip(angle_axis_deg, values_row):
        if 0.0 < abs(angle_deg) <= SMALL_ANGLE_FIT_DEG:
            angle_rad = math.radians(angle_deg)
            sxx += angle_rad * angle_rad
            sxy += angle_rad * coefficient
    if sxx <= 0.0:
        raise ValueError(
            "no small-angle rows available for a linear slope fit "
            f"(window |x| <= {SMALL_ANGLE_FIT_DEG} deg)"
        )
    return sxy / sxx


def static_alpha_slope_per_rad(
    alpha_axis_deg: Sequence[float],
    values_row: Sequence[float],
) -> float:
    """Return the static CN/CM slope using the runtime alpha convention.

    Signed-alpha tables use their positive-alpha branch. This matches
    ``AerodynamicsModel::cm_alpha_per_rad`` and prevents cancellation when the
    negative and positive branches are intentionally asymmetric.
    """
    if len(alpha_axis_deg) != len(values_row):
        raise ValueError("alpha axis and coefficient row lengths differ")

    has_negative = any(alpha < 0.0 for alpha in alpha_axis_deg)
    has_positive = any(alpha > 0.0 for alpha in alpha_axis_deg)
    if not (has_negative and has_positive):
        return origin_slope_per_rad(alpha_axis_deg, values_row)

    sxx = 0.0
    sxy = 0.0
    for alpha_deg, coefficient in zip(alpha_axis_deg, values_row):
        if 0.0 < alpha_deg <= SMALL_ANGLE_FIT_DEG:
            alpha_rad = math.radians(alpha_deg)
            sxx += alpha_rad * alpha_rad
            sxy += alpha_rad * coefficient
    if sxx <= 0.0:
        raise ValueError(
            "signed-alpha table has no positive small-angle rows available "
            f"(window |x| <= {SMALL_ANGLE_FIT_DEG} deg)"
        )
    return sxy / sxx


def row_at_mach(
    flat: Sequence[float],
    alpha_count: int,
    mach_index: int,
) -> list[float]:
    """Slice one Mach row from a Mach-major flattened coefficient grid."""
    start = mach_index * alpha_count
    end = start + alpha_count
    row = list(flat[start:end])
    if len(row) != alpha_count:
        raise ValueError("coefficient grid is incomplete at requested Mach")
    return row


@dataclass(frozen=True)
class StaticStabilityPoint:
    """Static stability at one authored Mach for wet and dry load states."""

    mach: float
    cn_alpha_per_rad: float
    cm_alpha_reference_per_rad: float
    x_cp_m_from_nose: float
    static_margin_full_calibers: float
    static_margin_dry_calibers: float

    @property
    def worst_margin_calibers(self) -> float:
        return min(
            self.static_margin_full_calibers,
            self.static_margin_dry_calibers,
        )

    @property
    def critical_loading(self) -> str:
        if (
            self.static_margin_full_calibers
            <= self.static_margin_dry_calibers
        ):
            return "full"
        return "dry"


def derive_static_stability_points(
    *,
    mach_axis: Sequence[float],
    alpha_axis_deg: Sequence[float],
    cn_flat: Sequence[float],
    cm_flat: Sequence[float],
    reference_diameter_m: float,
    moment_reference_point_m: float,
    xcg_full_m: float,
    xcg_dry_m: float,
) -> list[StaticStabilityPoint]:
    """Derive static stability at every authored Mach.

    ``CN`` is the catalog/raw signed-alpha convention: positive alpha has
    positive CN. ``CM`` is the authored moment about the fixed reference
    station. The runtime internally negates signed-table CN for its body-axis
    force convention, then applies the equivalent live-CG moment transfer;
    the closed-form CP expression below is algebraically identical.
    """
    scalars = (
        reference_diameter_m,
        moment_reference_point_m,
        xcg_full_m,
        xcg_dry_m,
    )
    if not all(math.isfinite(value) for value in scalars):
        raise ValueError("stability geometry and CG inputs must be finite")
    if reference_diameter_m <= 0.0:
        raise ValueError("reference_diameter_m must be positive")
    if not mach_axis or not alpha_axis_deg:
        raise ValueError("aerodynamic Mach/alpha axes must be non-empty")

    alpha_count = len(alpha_axis_deg)
    expected_cells = len(mach_axis) * alpha_count
    if len(cn_flat) != expected_cells or len(cm_flat) != expected_cells:
        raise ValueError(
            "CN/CM grid size does not match Mach x alpha dimensions"
        )

    points: list[StaticStabilityPoint] = []
    for mach_index, mach in enumerate(mach_axis):
        cn_alpha = static_alpha_slope_per_rad(
            alpha_axis_deg,
            row_at_mach(cn_flat, alpha_count, mach_index),
        )
        cm_alpha = static_alpha_slope_per_rad(
            alpha_axis_deg,
            row_at_mach(cm_flat, alpha_count, mach_index),
        )
        if not math.isfinite(mach) or mach < 0.0:
            raise ValueError(f"Mach axis contains invalid value {mach!r}")
        if not math.isfinite(cn_alpha) or cn_alpha <= 1.0e-9:
            raise ValueError(
                f"CN_alpha must be finite and positive at Mach {mach:g}"
            )
        if not math.isfinite(cm_alpha):
            raise ValueError(f"CM_alpha is non-finite at Mach {mach:g}")

        x_cp = (
            moment_reference_point_m
            - reference_diameter_m * cm_alpha / cn_alpha
        )
        point = StaticStabilityPoint(
            mach=float(mach),
            cn_alpha_per_rad=cn_alpha,
            cm_alpha_reference_per_rad=cm_alpha,
            x_cp_m_from_nose=x_cp,
            static_margin_full_calibers=(
                (x_cp - xcg_full_m) / reference_diameter_m
            ),
            static_margin_dry_calibers=(
                (x_cp - xcg_dry_m) / reference_diameter_m
            ),
        )
        if not all(
            math.isfinite(value)
            for value in (
                point.x_cp_m_from_nose,
                point.static_margin_full_calibers,
                point.static_margin_dry_calibers,
            )
        ):
            raise ValueError(f"non-finite stability result at Mach {mach:g}")
        points.append(point)
    return points


def critical_static_stability_point(
    points: Sequence[StaticStabilityPoint],
) -> StaticStabilityPoint:
    """Return the deterministic worst point over Mach and loading state."""
    if not points:
        raise ValueError("at least one static-stability point is required")
    # Python's min is stable, so equal margins retain authored Mach order.
    return min(points, key=lambda point: point.worst_margin_calibers)
