"""Auto-generated enum module for domain 'gnc' — do not edit by hand.

Source: ``shared/schemas/enums/gnc.yaml``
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
State estimator backend — selects which Kalman filter / oracle drives the GNC loop.
"""
NavigationBackend = Literal['truth', 'noisy', 'ekf15', 'ekf22', 'ukf15', 'ckf15', 'factor-graph', 'mht', 'chain']

NAVIGATION_BACKENDS: Final[tuple[NavigationBackend, ...]] = (
    'truth',
    'noisy',
    'ekf15',
    'ekf22',
    'ukf15',
    'ckf15',
    'factor-graph',
    'mht',
    'chain',
)

NAVIGATIONBACKEND_META: Final[dict[NavigationBackend, dict[str, str]]] = {
    'truth': {'id': 'truth', 'description': 'Perfect-state oracle (sim only — never on flight hardware).'},
    'noisy': {'id': 'noisy', 'description': 'Truth + Gaussian noise — parity sentinel.'},
    'ekf15': {'id': 'ekf15', 'description': '15-state EKF (pos, vel, att, accel_bias, gyro_bias).'},
    'ekf22': {'id': 'ekf22', 'description': '22-state EKF — ekf15 + wind, baro_bias, mag_bias.'},
    'ukf15': {'id': 'ukf15', 'description': '15-state Unscented KF (USQUE-style error-state, Wan-van der Merwe scaling).'},
    'ckf15': {'id': 'ckf15', 'description': '15-state Cubature KF (3rd-order spherical-radial rule, no tuning parameters).'},
    'factor-graph': {'id': 'factor-graph', 'description': 'R3.5.3 — Post-flight batch smoother (Dellaert-Kaess 2017). Offline only, not a real-time backend.'},
    'mht': {'id': 'mht', 'description': 'R3.5.4 — Multi-Hypothesis Tracker (Blackman 2004). Target-state estimation feeding guidance alongside the primary nav backend.'},
    'chain': {'id': 'chain', 'description': 'EstimatorChain — IMM-style switching between candidates.'},
}

"""
Per-segment guidance law. Each law declares its normative reference role and its typed command-domain contract; not every law defines a pointwise trajectory.
"""
GuidanceBackend = Literal['passthrough', 'ballistic', 'pitch-program', 'waypoint-3d', 'pn', 'apn', 'optimal-pn', 'pure-pursuit', 'lead-collision', 'clos', 'igc', 'bang-bang', 'sliding-mode-guidance', 'impact-angle', 'lambert', 'glide', 'cruise', 'boost-alt-hold', 'pn-biased']

GUIDANCE_BACKENDS: Final[tuple[GuidanceBackend, ...]] = (
    'passthrough',
    'ballistic',
    'pitch-program',
    'waypoint-3d',
    'pn',
    'apn',
    'optimal-pn',
    'pure-pursuit',
    'lead-collision',
    'clos',
    'igc',
    'bang-bang',
    'sliding-mode-guidance',
    'impact-angle',
    'lambert',
    'glide',
    'cruise',
    'boost-alt-hold',
    'pn-biased',
)

GUIDANCEBACKEND_META: Final[dict[GuidanceBackend, dict[str, str]]] = {
    'passthrough': {'id': 'passthrough', 'description': 'Passes outer command through unchanged — debug only.'},
    'ballistic': {'id': 'ballistic', 'description': 'Unguided ballistic flight with optional minimum airspeed clamp.'},
    'pitch-program': {'id': 'pitch-program', 'description': 'Open-loop pitch program (boost phase only).'},
    'waypoint-3d': {'id': 'waypoint-3d', 'description': '3D waypoint follower with cross-track / along-track gains.'},
    'pn': {'id': 'pn', 'description': 'Proportional Navigation (terminal homing).'},
    'apn': {'id': 'apn', 'description': 'Augmented PN with target-acceleration compensation.'},
    'optimal-pn': {'id': 'optimal-pn', 'description': 'Optimal-control PN derived from Riccati equation.'},
    'pure-pursuit': {'id': 'pure-pursuit', 'description': 'Direct line-of-sight pursuit — coast/terminal.'},
    'lead-collision': {'id': 'lead-collision', 'description': 'Constant-bearing collision course (head-on intercept).'},
    'clos': {'id': 'clos', 'description': 'Command Line-Of-Sight (beam riding).'},
    'igc': {'id': 'igc', 'description': 'Integrated Guidance & Control — terminal coupled loop.'},
    'bang-bang': {'id': 'bang-bang', 'description': 'Saturated 2-state guidance for high-g engagement.'},
    'sliding-mode-guidance': {'id': 'sliding-mode-guidance', 'description': 'Sliding-mode guidance law (Slotine-Li terminal homing).'},
    'impact-angle': {'id': 'impact-angle', 'description': 'Terminal guidance with impact-angle constraint.'},
    'lambert': {'id': 'lambert', 'description': 'Ballistic coast — no active steering at runtime; the two-impulse Lambert transfer is solved design-time (Stage 2.9 mission planning).'},
    'glide': {'id': 'glide', 'description': 'Unpowered equilibrium-glide range management (Saenger max-L/D flight-path angle) for air-launched glide weapons; PN takes the terminal endgame.'},
    'cruise': {'id': 'cruise', 'description': 'Level / altitude-hold cruise to a waypoint (n ~ 1 g, optional sea-skim) for air-launched cruise / loitering weapons; PN takes the terminal endgame.'},
    'boost-alt-hold': {'id': 'boost-alt-hold', 'description': 'Boost-phase climb / altitude setpoint law. The selected controller realizes the setpoint through its declared altitude, attitude, acceleration, or explicitly catalogued legacy direct-fin route; pair with an explicit exit guard and a terminal law.'},
    'pn-biased': {'id': 'pn-biased', 'description': 'Biased Proportional Navigation with impact-angle constraint (M130 pn2 mirror) — a decaying bias integrator (Bref) starts when the segment receives command authority, lofts the round, then converges to pure PN at the desired terminal flight-path angle; applicable in all phases, needs a target.'},
}

"""
Inner-loop controller that maps attitude/rate error to control moments.
"""
ControlBackend = Literal['passthrough', 'pid-cascade', 'three-loop', 'lqr', 'dynamic-inversion', 'adaptive', 'linear-mpc', 'sliding-mode-control', 'h-infinity', 'sdre']

CONTROL_BACKENDS: Final[tuple[ControlBackend, ...]] = (
    'passthrough',
    'pid-cascade',
    'three-loop',
    'lqr',
    'dynamic-inversion',
    'adaptive',
    'linear-mpc',
    'sliding-mode-control',
    'h-infinity',
    'sdre',
)

CONTROLBACKEND_META: Final[dict[ControlBackend, dict[str, str]]] = {
    'passthrough': {'id': 'passthrough', 'description': 'Zero moment output — passive aerodynamic stability only. Debug / baseline only (J-NCS.A1).'},
    'pid-cascade': {'id': 'pid-cascade', 'description': 'Cascaded PID (attitude → rate).'},
    'three-loop': {'id': 'three-loop', 'description': 'Garnell three-loop missile autopilot (acc + rate + damping).'},
    'lqr': {'id': 'lqr', 'description': 'Linear Quadratic Regulator (gain-scheduled per phase).'},
    'dynamic-inversion': {'id': 'dynamic-inversion', 'description': 'Nonlinear Dynamic Inversion (NDI / I/O linearisation).'},
    'adaptive': {'id': 'adaptive', 'description': 'Model-Reference Adaptive Control (MRAC).'},
    'linear-mpc': {'id': 'linear-mpc', 'description': 'Receding-horizon Linear MPC with input/state constraints.'},
    'sliding-mode-control': {'id': 'sliding-mode-control', 'description': 'Slotine-Li sliding-mode controller with boundary layer.'},
    'h-infinity': {'id': 'h-infinity', 'description': 'H-infinity mixed-sensitivity controller (LQG/LTR baseline realisation).'},
    'sdre': {'id': 'sdre', 'description': 'State-Dependent Riccati Equation nonlinear regulator (discrete SD-DRE; tabulated or bounded online solve). Selectable only — NOT a catalog default (Rule #104).'},
}

"""
Effector mixer that distributes commanded moments to physical actuators.
"""
AllocationBackend = Literal['ballistic-passthrough', 'fins', 'tvc', 'rcs', 'blended']

ALLOCATION_BACKENDS: Final[tuple[AllocationBackend, ...]] = (
    'ballistic-passthrough',
    'fins',
    'tvc',
    'rcs',
    'blended',
)

ALLOCATIONBACKEND_META: Final[dict[AllocationBackend, dict[str, str]]] = {
    'ballistic-passthrough': {'id': 'ballistic-passthrough', 'description': 'Fins frozen at zero deflection — passive flight, no actuation (J-NCS.A1).'},
    'fins': {'id': 'fins', 'description': '4-fin tail allocator (X or + config).'},
    'tvc': {'id': 'tvc', 'description': 'Thrust-vector control via gimbal angles.'},
    'rcs': {'id': 'rcs', 'description': 'Reaction-control system (cold-gas thrusters).'},
    'blended': {'id': 'blended', 'description': 'Blended fins + TVC (low-speed handover).'},
}

"""
Sensor classes wired into the navigation chain.
"""
SensorKind = Literal['imu', 'gps', 'baro', 'mag']

SENSOR_KINDS: Final[tuple[SensorKind, ...]] = (
    'imu',
    'gps',
    'baro',
    'mag',
)

SENSORKIND_META: Final[dict[SensorKind, dict[str, str]]] = {
    'imu': {'id': 'imu', 'description': 'Inertial Measurement Unit (accel + gyro).'},
    'gps': {'id': 'gps', 'description': 'GNSS receiver (position + velocity).'},
    'baro': {'id': 'baro', 'description': 'Barometric altimeter.'},
    'mag': {'id': 'mag', 'description': 'Magnetometer (heading reference).'},
}

"""
Flight-phase coarse classification used for sensor scheduling.
"""
SensorPhase = Literal['boost', 'coast', 'terminal']

SENSOR_PHASES: Final[tuple[SensorPhase, ...]] = (
    'boost',
    'coast',
    'terminal',
)

SENSORPHASE_META: Final[dict[SensorPhase, dict[str, str]]] = {
    'boost': {'id': 'boost', 'description': 'Powered ascent — high vibration, no GPS lock guarantee.'},
    'coast': {'id': 'coast', 'description': 'Unpowered ballistic / glide — sensors stable.'},
    'terminal': {'id': 'terminal', 'description': 'Final homing — high accel, all sensors engaged.'},
}

"""
Semantic meaning of a guidance segment's reference; independent of its command channel.
"""
GuidanceReferenceRole = Literal['none', 'setpoint_profile', 'prescribed_geometric_path', 'prescribed_state_trajectory', 'terminal_constraint_set', 'stabilization_objective']

GUIDANCE_REFERENCE_ROLES: Final[tuple[GuidanceReferenceRole, ...]] = (
    'none',
    'setpoint_profile',
    'prescribed_geometric_path',
    'prescribed_state_trajectory',
    'terminal_constraint_set',
    'stabilization_objective',
)

GUIDANCEREFERENCEROLE_META: Final[dict[GuidanceReferenceRole, dict[str, str]]] = {
    'none': {'id': 'none', 'description': 'The law defines no trackable reference objective.'},
    'setpoint_profile': {'id': 'setpoint_profile', 'description': 'One or more time-varying or procedural setpoint profiles.'},
    'prescribed_geometric_path': {'id': 'prescribed_geometric_path', 'description': 'A geometric path parameterized by waypoint index or path fraction, not time.'},
    'prescribed_state_trajectory': {'id': 'prescribed_state_trajectory', 'description': 'A time-parameterized ideal state trajectory.'},
    'terminal_constraint_set': {'id': 'terminal_constraint_set', 'description': 'Terminal interception or impact constraints, not pointwise position samples.'},
    'stabilization_objective': {'id': 'stabilization_objective', 'description': 'A state-alignment or stabilization objective.'},
}

"""
Named authoritative guidance command channels carried on Python/TypeScript wires.
"""
GuidanceOutputDomain = Literal['acceleration_ned', 'attitude_quaternion', 'body_rate', 'angular_acceleration_body', 'direct_fin', 'altitude_setpoint', 'thrust']

GUIDANCE_OUTPUT_DOMAINS: Final[tuple[GuidanceOutputDomain, ...]] = (
    'acceleration_ned',
    'attitude_quaternion',
    'body_rate',
    'angular_acceleration_body',
    'direct_fin',
    'altitude_setpoint',
    'thrust',
)

GUIDANCEOUTPUTDOMAIN_META: Final[dict[GuidanceOutputDomain, dict[str, str]]] = {
    'acceleration_ned': {'id': 'acceleration_ned', 'description': 'Acceleration command resolved in NED coordinates.'},
    'attitude_quaternion': {'id': 'attitude_quaternion', 'description': 'Vehicle attitude quaternion setpoint.'},
    'body_rate': {'id': 'body_rate', 'description': 'Body angular-rate setpoint.'},
    'angular_acceleration_body': {'id': 'angular_acceleration_body', 'description': 'Body angular-acceleration command.'},
    'direct_fin': {'id': 'direct_fin', 'description': 'Guidance-owned direct fin command that bypasses the autopilot.'},
    'altitude_setpoint': {'id': 'altitude_setpoint', 'description': 'Altitude setpoint requiring a compatible realization path.'},
    'thrust': {'id': 'thrust', 'description': 'Thrust command channel.'},
}

"""
How the named guidance output domains compose into one execution contract.
"""
GuidanceOutputComposition = Literal['none', 'single', 'alternatives', 'compound']

GUIDANCE_OUTPUT_COMPOSITIONS: Final[tuple[GuidanceOutputComposition, ...]] = (
    'none',
    'single',
    'alternatives',
    'compound',
)

GUIDANCEOUTPUTCOMPOSITION_META: Final[dict[GuidanceOutputComposition, dict[str, str]]] = {
    'none': {'id': 'none', 'description': 'No authoritative command channel.'},
    'single': {'id': 'single', 'description': 'Exactly one authoritative command channel.'},
    'alternatives': {'id': 'alternatives', 'description': 'Equivalent alternatives; the controller selects exactly one deterministically.'},
    'compound': {'id': 'compound', 'description': 'All listed channels form one atomic multi-channel command.'},
}

"""
Closed ontology of quantities a guidance-law I/O contract may prescribe or constrain.
"""
GuidanceNormativeQuantity = Literal['pitch_angle_profile_deg', 'altitude_agl_m', 'flight_path_angle_rad', 'airspeed_mps', 'bearing_rad', 'waypoint_position_ned_m', 'planned_position_ned_m', 'planned_velocity_ned_m', 'terminal_position_ned_m', 'impact_angle_rad', 'line_of_sight_rate_rad_s', 'body_x_velocity_alignment']

GUIDANCE_NORMATIVE_QUANTITIES: Final[tuple[GuidanceNormativeQuantity, ...]] = (
    'pitch_angle_profile_deg',
    'altitude_agl_m',
    'flight_path_angle_rad',
    'airspeed_mps',
    'bearing_rad',
    'waypoint_position_ned_m',
    'planned_position_ned_m',
    'planned_velocity_ned_m',
    'terminal_position_ned_m',
    'impact_angle_rad',
    'line_of_sight_rate_rad_s',
    'body_x_velocity_alignment',
)

GUIDANCENORMATIVEQUANTITY_META: Final[dict[GuidanceNormativeQuantity, dict[str, str]]] = {
    'pitch_angle_profile_deg': {'id': 'pitch_angle_profile_deg', 'description': 'Authored or procedural pitch-angle profile in degrees.'},
    'altitude_agl_m': {'id': 'altitude_agl_m', 'description': 'Altitude above ground level in metres.'},
    'flight_path_angle_rad': {'id': 'flight_path_angle_rad', 'description': 'Flight-path angle in radians.'},
    'airspeed_mps': {'id': 'airspeed_mps', 'description': 'Airspeed in metres per second.'},
    'bearing_rad': {'id': 'bearing_rad', 'description': 'Horizontal bearing in radians.'},
    'waypoint_position_ned_m': {'id': 'waypoint_position_ned_m', 'description': 'Waypoint position in NED metres.'},
    'planned_position_ned_m': {'id': 'planned_position_ned_m', 'description': 'Ground-planner position state in NED metres.'},
    'planned_velocity_ned_m': {'id': 'planned_velocity_ned_m', 'description': 'Ground-planner velocity state in NED metres per second.'},
    'terminal_position_ned_m': {'id': 'terminal_position_ned_m', 'description': 'Terminal target position in NED metres.'},
    'impact_angle_rad': {'id': 'impact_angle_rad', 'description': 'Terminal impact-angle constraint in radians.'},
    'line_of_sight_rate_rad_s': {'id': 'line_of_sight_rate_rad_s', 'description': 'Terminal line-of-sight-rate constraint in radians per second.'},
    'body_x_velocity_alignment': {'id': 'body_x_velocity_alignment', 'description': 'Constraint that vehicle +X aligns with the velocity vector.'},
}

"""
Per-algorithm shipping status — drives wizard grey-out logic.
"""
AvailabilityStatus = Literal['available', 'beta', 'experimental', 'unavailable', 'deprecated']

AVAILABILITY_STATUSES: Final[tuple[AvailabilityStatus, ...]] = (
    'available',
    'beta',
    'experimental',
    'unavailable',
    'deprecated',
)

AVAILABILITYSTATUS_META: Final[dict[AvailabilityStatus, dict[str, str]]] = {
    'available': {'id': 'available', 'description': 'C++ class exists, wired, tested, parity passing.'},
    'beta': {'id': 'beta', 'description': 'C++ class exists but not fully validated.'},
    'experimental': {'id': 'experimental', 'description': 'C++ class exists but API not stable yet.'},
    'unavailable': {'id': 'unavailable', 'description': 'Planned — no backend yet. MUST NOT appear in dropdowns.'},
    'deprecated': {'id': 'deprecated', 'description': 'Kept for migration only — hidden from new selections.'},
}
