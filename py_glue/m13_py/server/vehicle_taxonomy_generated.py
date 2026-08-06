"""Auto-generated vehicle taxonomy — do not edit by hand.

Source: ``shared/schemas/vehicle_taxonomy.yaml``
Generator: ``tools/taxonomy_codegen.py``

To regenerate::

    python3 tools/taxonomy_codegen.py

CI enforces::

    python3 tools/taxonomy_codegen.py --check  # exits 1 on drift
"""


from __future__ import annotations

from typing import Final, Literal

CanonicalFamily = Literal['air_to_air_short_range', 'air_to_air_medium_range', 'surface_to_air_atbm', 'surface_to_air_long_range', 'surface_to_air_multirole', 'manpads', 'anti_tank_atgm', 'air_to_ground_atgm', 'anti_ship_missile', 'anti_radiation_missile', 'artillery_rocket', 'loitering_munition', 'tactical_ballistic_missile', 'cruise_missile', 'single_stage_tactical', 'hypersonic_glide_vehicle']

CANONICAL_FAMILIES: Final[tuple[CanonicalFamily, ...]] = (
    'air_to_air_short_range',
    'air_to_air_medium_range',
    'surface_to_air_atbm',
    'surface_to_air_long_range',
    'surface_to_air_multirole',
    'manpads',
    'anti_tank_atgm',
    'air_to_ground_atgm',
    'anti_ship_missile',
    'anti_radiation_missile',
    'artillery_rocket',
    'loitering_munition',
    'tactical_ballistic_missile',
    'cruise_missile',
    'single_stage_tactical',
    'hypersonic_glide_vehicle',
)

DisplayGroup = Literal['tactical', 'interceptor', 'cruise', 'glide']

DISPLAY_GROUPS: Final[tuple[DisplayGroup, ...]] = (
    'tactical',
    'interceptor',
    'cruise',
    'glide',
)

MissionClass = Literal['single-stage', 'two-stage', 'multi-stage']

MISSION_CLASSES: Final[tuple[MissionClass, ...]] = (
    'single-stage',
    'two-stage',
    'multi-stage',
)

FAMILY_META: Final[dict[CanonicalFamily, dict[str, object]]] = {
    'air_to_air_short_range': {
        'id': 'air_to_air_short_range',
        'display_group': 'tactical',
        'label': 'Air-to-Air, Short Range',
        'description': 'IR or RF guided, fighter-jet launched, 5-30 km.',
        'typical_staging': 'single-stage',
    },
    'air_to_air_medium_range': {
        'id': 'air_to_air_medium_range',
        'display_group': 'tactical',
        'label': 'Air-to-Air, Medium Range',
        'description': 'Active radar / dual-mode, 30-100 km.',
        'typical_staging': 'single-stage',
    },
    'surface_to_air_atbm': {
        'id': 'surface_to_air_atbm',
        'display_group': 'interceptor',
        'label': 'Surface-to-Air, ATBM',
        'description': 'Anti tactical-ballistic-missile interceptor (Patriot PAC-3 class).',
        'typical_staging': 'two-stage',
    },
    'surface_to_air_long_range': {
        'id': 'surface_to_air_long_range',
        'display_group': 'interceptor',
        'label': 'Surface-to-Air, Long Range',
        'description': 'Long range air defense (S-300/400 class).',
        'typical_staging': 'two-stage',
    },
    'surface_to_air_multirole': {
        'id': 'surface_to_air_multirole',
        'display_group': 'interceptor',
        'label': 'Surface-to-Air, Multi-role',
        'description': 'Multi-target dual-mode interceptor (SM-6 class).',
        'typical_staging': 'two-stage',
    },
    'manpads': {
        'id': 'manpads',
        'display_group': 'tactical',
        'label': 'MANPADS',
        'description': 'Man-portable air-defense, infantry-launched, IR seeker.',
        'typical_staging': 'single-stage',
    },
    'anti_tank_atgm': {
        'id': 'anti_tank_atgm',
        'display_group': 'tactical',
        'label': 'Anti-Tank ATGM',
        'description': 'Wire/laser/optical fiber guided, infantry or vehicle-launched.',
        'typical_staging': 'single-stage',
    },
    'air_to_ground_atgm': {
        'id': 'air_to_ground_atgm',
        'display_group': 'tactical',
        'label': 'Air-to-Ground ATGM',
        'description': 'Helicopter/UCAV-launched ATGM (Hellfire class).',
        'typical_staging': 'single-stage',
    },
    'anti_ship_missile': {
        'id': 'anti_ship_missile',
        'display_group': 'tactical',
        'label': 'Anti-Ship Missile',
        'description': 'Sea-skimming or supersonic anti-ship strike (Exocet, LRASM).',
        'typical_staging': 'single-stage',
    },
    'anti_radiation_missile': {
        'id': 'anti_radiation_missile',
        'display_group': 'tactical',
        'label': 'Anti-Radiation Missile',
        'description': 'Home-on-jam SEAD/DEAD missile (AGM-88 HARM class).',
        'typical_staging': 'single-stage',
    },
    'artillery_rocket': {
        'id': 'artillery_rocket',
        'display_group': 'tactical',
        'label': 'Artillery Rocket',
        'description': 'Unguided or GPS-aided multi-launch rocket artillery (BM-21, GMLRS).',
        'typical_staging': 'single-stage',
    },
    'loitering_munition': {
        'id': 'loitering_munition',
        'display_group': 'tactical',
        'label': 'Loitering Munition',
        'description': 'Endurance suicide drone / one-way attack UAV (Switchblade, Lancet).',
        'typical_staging': 'single-stage',
    },
    'tactical_ballistic_missile': {
        'id': 'tactical_ballistic_missile',
        'display_group': 'tactical',
        'label': 'Tactical Ballistic Missile',
        'description': 'Short-range ballistic missile (Iskander class), 300-500 km.',
        'typical_staging': 'two-stage',
    },
    'cruise_missile': {
        'id': 'cruise_missile',
        'display_group': 'cruise',
        'label': 'Cruise Missile',
        'description': 'Long-endurance subsonic/supersonic cruise (Tomahawk class).',
        'typical_staging': 'single-stage',
    },
    'single_stage_tactical': {
        'id': 'single_stage_tactical',
        'display_group': 'tactical',
        'label': 'Single-Stage Tactical (Generic)',
        'description': 'Generic single-stage solid tactical rocket — template baseline.',
        'typical_staging': 'single-stage',
    },
    'hypersonic_glide_vehicle': {
        'id': 'hypersonic_glide_vehicle',
        'display_group': 'glide',
        'label': 'Hypersonic Glide Vehicle',
        'description': 'Boost-glide hypersonic, extended unpowered phase.',
        'typical_staging': 'two-stage',
    },
}

GROUP_META: Final[dict[DisplayGroup, dict[str, object]]] = {
    'tactical': {
        'id': 'tactical',
        'label': 'Tactical',
        'description': 'Short to medium range, guided, X or + fin config.',
        'order': 1,
        'default_family': 'single_stage_tactical',
    },
    'interceptor': {
        'id': 'interceptor',
        'label': 'Interceptor',
        'description': 'Manoeuvre-intensive engagement of fast targets.',
        'order': 2,
        'default_family': 'surface_to_air_atbm',
    },
    'cruise': {
        'id': 'cruise',
        'label': 'Cruise',
        'description': 'Long-endurance, air-breathing or sustained-thrust cruise.',
        'order': 3,
        'default_family': 'cruise_missile',
    },
    'glide': {
        'id': 'glide',
        'label': 'Glide',
        'description': 'Boost-glide / hypersonic — extended unpowered phase.',
        'order': 4,
        'default_family': 'hypersonic_glide_vehicle',
    },
}

CLASS_META: Final[dict[MissionClass, dict[str, object]]] = {
    'single-stage': {
        'id': 'single-stage',
        'label': 'Single-stage',
        'description': 'One motor, one continuous burn — simplest dynamics.',
        'num_stages': 1,
    },
    'two-stage': {
        'id': 'two-stage',
        'label': 'Two-stage',
        'description': 'Booster + sustainer, separation event modelled in trajectory.',
        'num_stages': 2,
    },
    'multi-stage': {
        'id': 'multi-stage',
        'label': 'Multi-stage',
        'description': 'Three or more stages with sequenced separations.',
        'num_stages': 3,
    },
}

FAMILIES_BY_GROUP: Final[dict[DisplayGroup, tuple[CanonicalFamily, ...]]] = {
    'tactical': ('air_to_air_short_range', 'air_to_air_medium_range', 'manpads', 'anti_tank_atgm', 'air_to_ground_atgm', 'anti_ship_missile', 'anti_radiation_missile', 'artillery_rocket', 'loitering_munition', 'tactical_ballistic_missile', 'single_stage_tactical'),
    'interceptor': ('surface_to_air_atbm', 'surface_to_air_long_range', 'surface_to_air_multirole'),
    'cruise': ('cruise_missile',),
    'glide': ('hypersonic_glide_vehicle',),
}

FAMILY_LAUNCHERS: Final[dict[CanonicalFamily, tuple[str, ...]]] = {
    'air_to_air_short_range': ('free_body', 'aircraft_rail', 'aircraft_pylon'),
    'air_to_air_medium_range': ('free_body', 'aircraft_pylon', 'aircraft_rail', 'canister_vls'),
    'surface_to_air_atbm': ('free_body', 'canister_vls', 'tel'),
    'surface_to_air_long_range': ('free_body', 'canister_vls', 'tel'),
    'surface_to_air_multirole': ('free_body', 'canister_vls'),
    'manpads': ('free_body', 'tube', 'soft_tube'),
    'anti_tank_atgm': ('free_body', 'soft_tube', 'tube', 'rail'),
    'air_to_ground_atgm': ('free_body', 'aircraft_rail', 'aircraft_pylon'),
    'anti_ship_missile': ('free_body', 'canister_vls', 'aircraft_pylon', 'tel'),
    'anti_radiation_missile': ('free_body', 'aircraft_pylon', 'aircraft_rail'),
    'artillery_rocket': ('free_body', 'tube', 'tel', 'rail'),
    'loitering_munition': ('free_body', 'tube', 'canister_vls', 'rail'),
    'tactical_ballistic_missile': ('free_body', 'tel', 'silo', 'canister_vls', 'tower'),
    'cruise_missile': ('free_body', 'canister_vls', 'aircraft_pylon', 'tube', 'tel'),
    'single_stage_tactical': ('free_body', 'rail', 'tube', 'tel', 'canister_vls'),
    'hypersonic_glide_vehicle': ('free_body', 'tel', 'silo', 'canister_vls'),
}
