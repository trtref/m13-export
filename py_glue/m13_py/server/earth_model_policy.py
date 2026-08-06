"""System-owned trajectory Earth-model policy.

The integration frame is a run/operator policy, not a rocket-catalog
property.  ``DEFAULT_INTEGRATION_FRAME`` is the policy for newly-authored
missions and current clients, which send it explicitly.  The run resolver
separately preserves the historical meaning of an old wire request that omits
the field entirely (flat NED); omission compatibility is not a second product
default.
"""
from __future__ import annotations

from typing import Final


DEFAULT_INTEGRATION_FRAME: Final[str] = "ecef"
ROUND_EARTH_GRAVITY_MODELS: Final[tuple[str, str]] = (
    "firing_frame_j2",
    "wgs84_j2",
)
# Operator decision 2026-07-24: the source-deck firing-frame J2 law is a
# supported operational model, not merely a reference-compatibility oracle.
# It is therefore the effective default for every new ECEF run and owns both
# its recovered gravity field and recovered atmosphere-altitude conversion.
# Flat-NED runs carry no round-Earth gravity selection.
DEFAULT_ROUND_EARTH_GRAVITY_MODEL: Final[str] = "firing_frame_j2"
