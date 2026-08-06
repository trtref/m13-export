"""Launch-azimuth semantics shared by mission compilers.

``firing_azimuth_deg`` defines the mission/firing reference plane. A positive
``aiming_azimuth_offset_deg`` yaws the vehicle inside that plane using the
recovered Raj convention, so the physical body heading is:

    body heading = firing azimuth - aiming offset

The offset is compiled exactly once at the mission→RunRequest boundary. The
plant continues to consume the existing physical ``launch_heading_deg`` field.
"""
from __future__ import annotations

import math


def physical_launch_heading_deg(
    firing_azimuth_deg: float,
    aiming_azimuth_offset_deg: float = 0.0,
) -> float:
    """Return the wrapped physical body heading in compass degrees."""
    firing = float(firing_azimuth_deg)
    offset = float(aiming_azimuth_offset_deg)
    if not math.isfinite(firing) or not math.isfinite(offset):
        raise ValueError("launch azimuth and aiming offset must be finite")
    return (firing - offset) % 360.0
