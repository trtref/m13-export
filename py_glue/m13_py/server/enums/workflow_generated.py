"""Auto-generated enum module for domain 'workflow' — do not edit by hand.

Source: ``shared/schemas/enums/workflow.yaml``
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
Durable audit-ledger verb emitted by workflow and flight-authority operations.
"""
AuditAction = Literal['approve', 'reject', 'edit', 'rerun', 'verify', 'cancel', 'invalidate', 'dismiss', 'revoke', 'retry', 'mode_switch', 'arm', 'launch', 'command']

AUDIT_ACTIONS: Final[tuple[AuditAction, ...]] = (
    'approve',
    'reject',
    'edit',
    'rerun',
    'verify',
    'cancel',
    'invalidate',
    'dismiss',
    'revoke',
    'retry',
    'mode_switch',
    'arm',
    'launch',
    'command',
)

AUDITACTION_META: Final[dict[AuditAction, dict[str, str]]] = {
    'approve': {'id': 'approve', 'description': 'Approve or accept an artifact or workflow decision.'},
    'reject': {'id': 'reject', 'description': 'Reject an artifact or workflow decision.'},
    'edit': {'id': 'edit', 'description': 'Record an authored mutation.'},
    'rerun': {'id': 'rerun', 'description': 'Regenerate or rerun an analysis artifact.'},
    'verify': {'id': 'verify', 'description': 'Validate or verify an artifact without accepting it.'},
    'cancel': {'id': 'cancel', 'description': 'Cancel an active operation.'},
    'invalidate': {'id': 'invalidate', 'description': 'Invalidate previously usable authority or evidence.'},
    'dismiss': {'id': 'dismiss', 'description': 'Dismiss an advisory with durable evidence.'},
    'revoke': {'id': 'revoke', 'description': 'Revoke authority or approval.'},
    'retry': {'id': 'retry', 'description': 'Retry an explicitly failed operation.'},
    'mode_switch': {'id': 'mode_switch', 'description': 'Switch the simulation or HIL execution mode.'},
    'arm': {'id': 'arm', 'description': 'Arm flight authority.'},
    'launch': {'id': 'launch', 'description': 'Issue launch authority.'},
    'command': {'id': 'command', 'description': 'Issue an in-flight operator command.'},
}
