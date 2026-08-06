"""Flight-package source-set registry.

This module maps signed FlightGncPackage backend identifiers to the source
manifests used by the firmware builder.  It deliberately imports no design
scenario or vehicle store and exposes no HTTP route.
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict, Optional

import yaml


REPO_ROOT = Path(__file__).resolve().parents[3]

FLIGHT_PACKAGE_NAVIGATION_IDS = frozenset({"ekf15", "ekf22", "ukf15", "ckf15"})
FLIGHT_PACKAGE_CONTROL_IDS = frozenset(
    {
        "passthrough",
        "pid-cascade",
        "lqr",
        "three-loop",
        "dynamic-inversion",
        "linear-mpc",
        "sliding-mode-control",
        "h-infinity",
    }
)
FLIGHT_PACKAGE_GUIDANCE_IDS = frozenset(
    {
        "passthrough",
        "ballistic",
        "pitch-program",
        "waypoint-3d",
        "pn",
        "apn",
        "optimal-pn",
        "pure-pursuit",
        "lead-collision",
        "clos",
        "igc",
        "bang-bang",
        "sliding-mode-guidance",
        "impact-angle",
        "glide",
        "cruise",
        "boost-alt-hold",
        "pn-biased",
    }
)
FLIGHT_PACKAGE_ALLOCATION_IDS = frozenset(
    {"ballistic-passthrough", "fins", "tvc", "rcs", "blended"}
)

GNC_ID_TO_MANIFEST: Dict[str, str] = {
    "pid-cascade": "_flight_essential",
    "lqr": "lqr_controller",
    "three-loop": "three_loop_autopilot",
    "dynamic-inversion": "indi_autopilot",
    "linear-mpc": "linear_mpc_controller",
    "sliding-mode-control": "sliding_mode_controller",
    "h-infinity": "h_infinity_controller",
    "passthrough": "_flight_essential",
    "pitch-program": "_flight_essential",
    "waypoint-3d": "_flight_essential",
    "pn": "_flight_essential",
    "apn": "_flight_essential",
    "optimal-pn": "optimal_pn_guidance",
    "ballistic": "_flight_essential",
    "pure-pursuit": "pure_pursuit_guidance",
    "lead-collision": "pure_pursuit_guidance",
    "clos": "clos_guidance",
    "igc": "igc_guidance",
    "bang-bang": "bang_bang_guidance",
    "sliding-mode-guidance": "sliding_mode_guidance",
    "impact-angle": "impact_angle_guidance",
    "glide": "_flight_essential",
    "cruise": "_flight_essential",
    "boost-alt-hold": "_flight_essential",
    "pn-biased": "_flight_essential",
    "ekf15": "ekf15",
    "ekf22": "ekf22",
    "ukf15": "ukf15",
    "ckf15": "ckf15",
    "ballistic-passthrough": "_flight_essential",
    "fins": "allocation",
    "tvc": "allocation",
    "rcs": "allocation",
    "blended": "allocation",
}

_FLIGHT_PACKAGE_IDS = (
    FLIGHT_PACKAGE_NAVIGATION_IDS
    | FLIGHT_PACKAGE_CONTROL_IDS
    | FLIGHT_PACKAGE_GUIDANCE_IDS
    | FLIGHT_PACKAGE_ALLOCATION_IDS
)
assert set(GNC_ID_TO_MANIFEST) == _FLIGHT_PACKAGE_IDS


def resolve_manifest_id(
    backend_id: str,
    manifests_by_id: Dict[str, dict],
) -> Optional[str]:
    mapped = GNC_ID_TO_MANIFEST.get(backend_id)
    if mapped == "_flight_essential":
        return None
    if mapped is not None and mapped in manifests_by_id:
        return mapped
    if backend_id in manifests_by_id:
        return backend_id
    return None


def load_board_profile(board_id: str) -> Optional[str]:
    board_path = REPO_ROOT / "embedded" / "boards" / board_id / "board.yaml"
    if not board_path.is_file():
        return None
    payload = yaml.safe_load(board_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        return None
    profile = payload.get("profile")
    return profile if isinstance(profile, str) and profile else None
