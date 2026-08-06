"""Auto-generated enum module for domain 'hardware' — do not edit by hand.

Source: ``shared/schemas/enums/hardware.yaml``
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
Aggregate health status reported by the hardware twin per component.
"""
ComponentHealth = Literal['online', 'offline', 'degraded', 'unknown']

COMPONENT_HEALTHS: Final[tuple[ComponentHealth, ...]] = (
    'online',
    'offline',
    'degraded',
    'unknown',
)

COMPONENTHEALTH_META: Final[dict[ComponentHealth, dict[str, str]]] = {
    'online': {'id': 'online', 'description': 'Component is responding and within nominal range.'},
    'offline': {'id': 'offline', 'description': 'Component is not responding — connection lost.'},
    'degraded': {'id': 'degraded', 'description': 'Component responding but with elevated errors / out-of-range readings.'},
    'unknown': {'id': 'unknown', 'description': 'Status not yet determined (pre-init / between probes).'},
}

"""
Calibration freshness state per sensor.
"""
CalibrationStatus = Literal['fresh', 'stale', 'missing']

CALIBRATION_STATUSES: Final[tuple[CalibrationStatus, ...]] = (
    'fresh',
    'stale',
    'missing',
)

CALIBRATIONSTATUS_META: Final[dict[CalibrationStatus, dict[str, str]]] = {
    'fresh': {'id': 'fresh', 'description': 'Calibrated within the validity window.'},
    'stale': {'id': 'stale', 'description': 'Calibration is past validity but still usable for warning-level use.'},
    'missing': {'id': 'missing', 'description': 'No calibration on file — sensor must not be used.'},
}

"""
Wiring bus used to drive an actuator.
"""
ActuatorInterface = Literal['CAN', 'PWM', 'UART', 'RS-485']

ACTUATOR_INTERFACES: Final[tuple[ActuatorInterface, ...]] = (
    'CAN',
    'PWM',
    'UART',
    'RS-485',
)

ACTUATORINTERFACE_META: Final[dict[ActuatorInterface, dict[str, str]]] = {
    'CAN': {'id': 'CAN', 'description': 'CAN/FDCAN bus — high-bandwidth deterministic.'},
    'PWM': {'id': 'PWM', 'description': 'PWM signal — legacy hobby-grade servos.'},
    'UART': {'id': 'UART', 'description': 'UART serial command — mid-tier digital servos.'},
    'RS-485': {'id': 'RS-485', 'description': 'RS-485 multi-drop — industrial actuator bus.'},
}
