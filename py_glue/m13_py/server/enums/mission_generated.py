"""Auto-generated enum module for domain 'mission' — do not edit by hand.

Source: ``shared/schemas/enums/mission.yaml``
Generator: ``tools/enum_codegen.py``

To regenerate::

    python3 tools/enum_codegen.py

CI enforces::

    python3 tools/enum_codegen.py --check  # exits 1 on drift

@req SR-DSN-ENUMS-001
"""

from __future__ import annotations

from typing import Final, Literal

"""
Trajectory profile selected on Stage 2.1 — orthogonal to vehicle.family.
"""
MissionType = Literal['ballistic', 'glide', 'cruise', 'intercept', 'data-collection']

MISSION_TYPES: Final[tuple[MissionType, ...]] = (
    'ballistic',
    'glide',
    'cruise',
    'intercept',
    'data-collection',
)

MISSIONTYPE_META: Final[dict[MissionType, dict[str, str]]] = {
    'ballistic': {'id': 'ballistic', 'description': 'Boost + coast + ballistic descent (no terminal homing).'},
    'glide': {'id': 'glide', 'description': 'Boost + extended unpowered glide phase.'},
    'cruise': {'id': 'cruise', 'description': 'Sustained-thrust cruise at constant altitude/speed.'},
    'intercept': {'id': 'intercept', 'description': 'Closed-loop intercept against a moving target (terminal homing).'},
    'data-collection': {'id': 'data-collection', 'description': 'Atmospheric science / instrumented free-flight test.'},
}

"""
Target classification on Stage 2.4 — drives downstream pages.
"""
TargetType = Literal['stationary', 'moving', 'area', 'none']

TARGET_TYPES: Final[tuple[TargetType, ...]] = (
    'stationary',
    'moving',
    'area',
    'none',
)

TARGETTYPE_META: Final[dict[TargetType, dict[str, str]]] = {
    'stationary': {'id': 'stationary', 'description': 'Fixed point on the ground (city, building, structure).'},
    'moving': {'id': 'moving', 'description': 'Moving platform (aircraft, vehicle, ship).'},
    'area': {'id': 'area', 'description': 'Spatial region (circle / polygon / no-fly zone).'},
    'none': {'id': 'none', 'description': 'No target — test flight or environmental sortie.'},
}

"""
Earth model for trajectory integration, selected by the operator on Stage 2.5 (GEODETIC_TARGET_ECEF_MASTER_PLAN §5.1). A PURE operator choice — there is no `auto` member, no range threshold, and no curvature warning (DECISION 2026-06-19, §5.2). `ecef` is the system-owned default; `flat_ned` remains an explicit legacy- compatibility choice. Rocket catalogs do not author this policy.
"""
IntegrationFrame = Literal['flat_ned', 'ecef']

INTEGRATION_FRAMES: Final[tuple[IntegrationFrame, ...]] = (
    'flat_ned',
    'ecef',
)

INTEGRATIONFRAME_META: Final[dict[IntegrationFrame, dict[str, str]]] = {
    'flat_ned': {'id': 'flat_ned', 'description': 'Flat local tangent (NED) frame — the legacy bit-exact integrator.'},
    'ecef': {'id': 'ecef', 'description': 'Round-earth ECEF frame with Earth rotation + J2 (Phase 3).'},
}

"""
Stage 2.1 regime → admissible Stage 2.4 target types (+ preferred default).
"""
MISSION_TYPE_ALLOWED_TARGETS: Final[dict[MissionType, frozenset[TargetType]]] = {
    'ballistic': frozenset({'stationary', 'area'}),
    'glide': frozenset({'stationary', 'area'}),
    'cruise': frozenset({'stationary', 'moving', 'area'}),
    'intercept': frozenset({'moving', 'stationary'}),
    'data-collection': frozenset({'none'}),
}

MISSION_TYPE_DEFAULT_TARGET: Final[dict[MissionType, TargetType]] = {
    'ballistic': 'stationary',
    'glide': 'stationary',
    'cruise': 'stationary',
    'intercept': 'moving',
    'data-collection': 'none',
}
