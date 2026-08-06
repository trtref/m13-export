"""J-FRG-CLOSED-LOOP-BACKEND-PARITY (Phase 3) — frozen parity-limits authority.

PLANS/FUSED_RESERVE_GNC/00_FUSED_RESERVE_GNC_PLAN.md §4.3 / §5 Phase 3 item #6
("comparator backend واحد يستهلك limits المجمّدة") / §6 L4.

The runtime reference comparator historically compared measured metrics against
a Python dict (``reference_trajectory._INDEPENDENT_REFERENCE_LIMITS``) that
merely *happened* to match ``docs/system/FRG_PARITY_LIMITS.yaml``; only an
out-of-band tool checked for drift. Plan §4.3 makes the frozen file the single
authority: "غياب الملف أو أي metric = NOT_EVALUABLE، لا أخضر". This module loads
the frozen diagnostic limits and fails closed (Rule #13/#67) when the file is
missing, malformed, promoted out of its documented not-qualified state, or when
the in-code declaration drifts from the file — so a comparator verdict can only
be produced against the sealed limits.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Mapping

import yaml

# Repo root: server -> m13_py -> py_glue -> <root>.
_ROOT = Path(__file__).resolve().parents[3]
FROZEN_PARITY_LIMITS_PATH = _ROOT / "docs/system/FRG_PARITY_LIMITS.yaml"


class FrozenParityLimitsError(ValueError):
    """Raised when the frozen parity-limits file cannot be trusted as source."""


def load_frozen_diagnostic_limits(
    path: Path = FROZEN_PARITY_LIMITS_PATH,
) -> Dict[str, float]:
    """Load the sealed diagnostic limits, fail-closed.

    Returns ``{metric: float(limit)}`` from the file's ``diagnostic_limits``
    block. Raises :class:`FrozenParityLimitsError` when the file is missing,
    not a mapping, lacks the documented not-qualified ``qualification`` block,
    or carries a non-numeric limit (§4.3 — no green without the sealed source).
    """
    if not path.is_file():
        raise FrozenParityLimitsError(
            f"frozen parity-limits file is missing: {path}"
        )
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise FrozenParityLimitsError(
            "frozen parity-limits root must be a mapping"
        )
    qualification = payload.get("qualification")
    raw_limits = payload.get("diagnostic_limits")
    if not isinstance(qualification, dict) or not isinstance(raw_limits, dict):
        raise FrozenParityLimitsError(
            "frozen parity-limits require qualification and diagnostic_limits "
            "mappings"
        )
    # Matches the documented Phase 2.6A contract: these are diagnostic limits,
    # not a qualified numerical-parity acceptance set. Promoting them requires
    # the full §4.3 derivation (and a corresponding code change here).
    if qualification.get("status") != "not_qualified":
        raise FrozenParityLimitsError(
            "frozen parity-limits are not in the documented not_qualified "
            "state; qualified limits require the full §4.3 derivation"
        )
    resolved: Dict[str, float] = {}
    for metric, entry in raw_limits.items():
        if not isinstance(entry, dict) or not isinstance(
            entry.get("value"), (int, float)
        ):
            raise FrozenParityLimitsError(
                f"frozen diagnostic limit {metric!r} has no numeric value"
            )
        resolved[str(metric)] = float(entry["value"])
    if not resolved:
        raise FrozenParityLimitsError(
            "frozen parity-limits contain no diagnostic limits"
        )
    return resolved


def resolve_diagnostic_limits(
    runtime_declaration: Mapping[str, Any],
    path: Path = FROZEN_PARITY_LIMITS_PATH,
) -> Dict[str, float]:
    """Return the frozen limits, fail-closed on any drift from the in-code copy.

    The comparator passes its in-code ``_INDEPENDENT_REFERENCE_LIMITS`` as
    ``runtime_declaration``. This makes the frozen file the authority: if the
    file and the declaration disagree on any metric or key, the run is rejected
    (Rule #67) rather than silently comparing against a stale copy.
    """
    frozen = load_frozen_diagnostic_limits(path)
    declared = {str(key): float(value) for key, value in runtime_declaration.items()}
    if frozen != declared:
        raise FrozenParityLimitsError(
            "frozen FRG_PARITY_LIMITS.yaml diagnostic values drifted from the "
            f"runtime comparator declaration: frozen={frozen} declared={declared}"
        )
    return frozen
