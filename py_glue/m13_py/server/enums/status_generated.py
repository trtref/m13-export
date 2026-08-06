"""Auto-generated enum module for domain 'status' — do not edit by hand.

Source: ``shared/schemas/enums/status.yaml``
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
Final verdict of a single simulation run.
"""
RunStatus = Literal['idle', 'running', 'pass', 'fail', 'cancelled']

RUN_STATUSES: Final[tuple[RunStatus, ...]] = (
    'idle',
    'running',
    'pass',
    'fail',
    'cancelled',
)

RUNSTATUS_META: Final[dict[RunStatus, dict[str, str]]] = {
    'idle': {'id': 'idle', 'description': 'No run launched yet.'},
    'running': {'id': 'running', 'description': 'Simulation in progress.'},
    'pass': {'id': 'pass', 'description': 'Run completed and met all KPIs.'},
    'fail': {'id': 'fail', 'description': 'Run completed but at least one KPI was violated.'},
    'cancelled': {'id': 'cancelled', 'description': 'Run cancelled by operator or watchdog.'},
}

"""
Status of an individual validate-probe run.
"""
ProbeStatus = Literal['idle', 'running', 'pass', 'fail', 'skip', 'error']

PROBE_STATUSES: Final[tuple[ProbeStatus, ...]] = (
    'idle',
    'running',
    'pass',
    'fail',
    'skip',
    'error',
)

"""
Status of a full verify suite (collection of probes).
"""
SuiteStatus = Literal['idle', 'running', 'pass', 'fail', 'skip', 'error']

SUITE_STATUSES: Final[tuple[SuiteStatus, ...]] = (
    'idle',
    'running',
    'pass',
    'fail',
    'skip',
    'error',
)

"""
Embedded build pipeline status.
"""
BuildStatus = Literal['idle', 'building', 'success', 'failed']

BUILD_STATUSES: Final[tuple[BuildStatus, ...]] = (
    'idle',
    'building',
    'success',
    'failed',
)

"""
Embedded firmware upload status.
"""
UploadStatus = Literal['idle', 'uploading', 'success', 'failed']

UPLOAD_STATUSES: Final[tuple[UploadStatus, ...]] = (
    'idle',
    'uploading',
    'success',
    'failed',
)
