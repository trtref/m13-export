"""R9.1.4 — Vehicle envelope (per-rocket safety limits).
@req SR-ENVELOPE-001
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict

from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter(prefix="/api/rockets", tags=["rockets"])


@dataclass
class VehicleEnvelope:
    q_max_pa: float = 80_000.0
    g_max: float = 15.0
    mach_max: float = 4.0
    pitch_dev_max_deg: float = 15.0
    alt_max_m: float = 50_000.0
    speed_max_mps: float = 1_500.0

    def to_dict(self) -> Dict[str, float]:
        return {
            "qMaxPa": self.q_max_pa,
            "gMax": self.g_max,
            "machMax": self.mach_max,
            "pitchDevMaxDeg": self.pitch_dev_max_deg,
            "altMaxM": self.alt_max_m,
            "speedMaxMps": self.speed_max_mps,
        }


_ENVELOPES: Dict[str, VehicleEnvelope] = {
    "tactical": VehicleEnvelope(
        q_max_pa=80_000, g_max=15, mach_max=4.0, pitch_dev_max_deg=15.0,
    ),
    # sounding REMOVED J-R7.7.5.23 (sounding_rocket family out of scope).
    "glide": VehicleEnvelope(
        q_max_pa=50_000, g_max=8, mach_max=6.0, pitch_dev_max_deg=10.0,
    ),
}

_DEFAULT = VehicleEnvelope()


def get_envelope(rocket_id: str) -> VehicleEnvelope:
    """Return the envelope for a rocket id.  Falls back to tactical defaults."""
    lower = rocket_id.lower()
    for family, env in _ENVELOPES.items():
        if family in lower:
            return env
    return _DEFAULT


class EnvelopeResponse(BaseModel):
    rocket_id: str
    envelope: Dict[str, float]
    family: str


@router.get("/{rocket_id}/envelope", response_model=EnvelopeResponse)
def get_rocket_envelope(rocket_id: str) -> EnvelopeResponse:
    env = get_envelope(rocket_id)
    lower = rocket_id.lower()
    family = "tactical"
    for f in _ENVELOPES:
        if f in lower:
            family = f
            break
    return EnvelopeResponse(
        rocket_id=rocket_id,
        envelope=env.to_dict(),
        family=family,
    )
