"""Fleet-wide gain-mode adapter contract (J-GNC-GAIN-SCHEDULING-MASTER · G1).

Session 1 of the master plan retires the tri-state "Auto" from the runtime.
Two invariants remain:

  1. ``RunRequest.runtime_gain_mode`` is a **total function** onto
     ``{"static", "schedule"}``. Given any operator input
     (``gain_schedule_enabled ∈ {True, False, None}``) crossed with any
     catalog value (``runtime_default ∈ {"schedule", "static", "auto", None}``)
     it returns exactly one of the two runtime modes — no third state
     leaks past this API-boundary adapter.

  2. The current catalog fleet declares NO ``runtime_default: schedule``
     opt-in. Combined with invariant #1, this means every catalog rocket's
     legacy path (``gain_schedule_enabled = None``) resolves to STATIC —
     bit-identical to the explicit ``False`` path. This is the fleet-wide
     restatement of ``test_qabthah1_auto_equals_static_and_schedule_installs_pid_cascade``:
     if the Qabthah1 test proves the invariant for one rocket, this test
     proves it for every rocket that ships a gain-table sidecar today
     (30 rockets as of 2026-07-15).

The user's 2026-07-15 decision retired the sidecar mass-migration; a
per-rocket ``runtime_default: schedule`` opt-in is still permitted (it is
what Sessions 4/8 will write for a specific rocket whose schedule has been
regenerated + acceptance-verified). The moment such an opt-in appears,
this test will fail on that rocket — that is the intended alarm, not a
regression. The failure directs the reviewer to also update
``test_qabthah1_catalog_asis`` (or its future sibling) so the plan's
schedule-first pilot rocket is exercised end-to-end.

Rule #14 (Cross-Language Schema Parity) + Rule #23 (Reusability) + Rule #38
(Inspection Verdict Discipline) + Rule #59 (Test-the-Tester).
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

import pytest

import m13_py  # noqa: F401 — ensures the m13_py.server package is importable

from m13_py.server.gain_schedule_loader import (
    gain_schedule_runtime_default,
    read_gain_table_json,
    supported_kinds,
)
from m13_py.server.schemas import RunRequest


# ---------------------------------------------------------------------------
# Catalog discovery
# ---------------------------------------------------------------------------

_CATALOG_ROOT = (
    Path(__file__).resolve().parents[2]
    / "web"
    / "public"
    / "data"
    / "rocket_models"
)


def _catalog_rockets_with_sidecar() -> list[tuple[str, str]]:
    """Yield ``(rocket_id, controller_kind)`` for every catalog gain sidecar.

    Reads the sidecar JSON directly (not through the wizard/catalog scenario
    layer) so the test speaks to the ground-truth files, not to any projection
    that might rewrite ``runtime_default``. Skips rockets without a sidecar
    (Rule #38 honest absence — no schedule authority declared).
    """
    kinds = set(supported_kinds())
    out: list[tuple[str, str]] = []
    for entry in sorted(_CATALOG_ROOT.iterdir()):
        if not entry.is_dir():
            continue
        rocket_id = entry.name
        if rocket_id.startswith("_"):
            continue  # _schema/, etc.
        sidecar = entry / "gain_table.json"
        if not sidecar.is_file():
            continue
        data = read_gain_table_json(rocket_id)
        if data is None:
            continue
        kind = data.get("controller_kind")
        if not isinstance(kind, str) or kind not in kinds:
            continue
        out.append((rocket_id, kind))
    return out


# ---------------------------------------------------------------------------
# 1. Total-function contract for RunRequest.runtime_gain_mode
# ---------------------------------------------------------------------------


def _minimal_request(gain_schedule_enabled: Optional[bool]) -> RunRequest:
    """Build the smallest valid RunRequest that exercises the helper.

    The helper never touches physics fields; a catalog-neutral preset with
    default kinematics is sufficient. Using a real preset keeps the request
    valid under the aggregate model validators (e.g. launch-heading
    resolution) without materialising a full scenario.
    """
    return RunRequest(
        preset="aim9_lite",
        duration=1.0,
        gain_schedule_enabled=gain_schedule_enabled,
    )


@pytest.mark.parametrize(
    "enabled, catalog_default, expected",
    [
        # Explicit operator choice always wins — catalog default is ignored.
        (True, None, "schedule"),
        (True, "schedule", "schedule"),
        (True, "static", "schedule"),
        (True, "auto", "schedule"),
        (False, None, "static"),
        (False, "schedule", "static"),
        (False, "static", "static"),
        (False, "auto", "static"),
        # None = legacy compat: catalog-default only fires on explicit
        # ``"schedule"`` opt-in; every other value (including retired ``"auto"``)
        # collapses to STATIC (Rule #38 honest default — safe if in doubt).
        (None, None, "static"),
        (None, "schedule", "schedule"),
        (None, "static", "static"),
        (None, "auto", "static"),
    ],
)
def test_runtime_gain_mode_is_total_two_valued(
    enabled: Optional[bool],
    catalog_default: Optional[str],
    expected: str,
) -> None:
    """``runtime_gain_mode`` is a total function onto {static, schedule}.

    The parametrisation covers the entire 3 × 4 input space (three operator
    values × four catalog values including the retired ``"auto"`` string).
    Rule #59 — the API-boundary adapter is now testable in isolation and
    every branch of the resolution rule carries its own assertion.
    """
    req = _minimal_request(enabled)
    mode = req.runtime_gain_mode(catalog_default)
    assert mode == expected, (
        f"runtime_gain_mode(enabled={enabled!r}, "
        f"catalog_default={catalog_default!r}) returned {mode!r}, "
        f"expected {expected!r}"
    )
    # Total-function contract — the return is always one of the two runtime
    # modes, never None / "auto" / any third value (plan §3.1 G1).
    assert mode in {"static", "schedule"}


def test_runtime_gain_mode_returns_static_for_unknown_catalog_string() -> None:
    """Unknown catalog values collapse to STATIC (Rule #12 hardening).

    A future sidecar that mis-authors ``runtime_default: "auto-if-fast"``
    (typo, downgraded value, malformed migration) must NOT sneak past as
    schedule. Only the exact string ``"schedule"`` opts in; anything else —
    including the retired ``"auto"``, ``None``, and adversarial garbage —
    defaults to STATIC.
    """
    req = _minimal_request(None)
    assert req.runtime_gain_mode("auto-if-fast") == "static"
    assert req.runtime_gain_mode("") == "static"
    assert req.runtime_gain_mode("SCHEDULE") == "static"  # case-sensitive
    assert req.runtime_gain_mode(None) == "static"


# ---------------------------------------------------------------------------
# 2. Fleet scan — None ≡ False for every catalog rocket today
# ---------------------------------------------------------------------------


def test_catalog_fleet_declares_no_schedule_opt_in() -> None:
    """No catalog rocket currently declares ``runtime_default: schedule``.

    This is the fleet-scale restatement of the Qabthah1 hazard closure. The
    2026-07-15 user decision retired the ``runtime_default`` sidecar mass-
    migration; the ``schedule`` opt-in is reserved for individual rockets
    whose schedule has been regenerated + acceptance-verified under
    Sessions 4/8. Until such a rocket lands, the entire fleet must resolve
    to STATIC via the ``None → static`` adapter.

    Rule #38 — this test's failure is INFORMATIONAL, not incorrect. When a
    Session-4/8 pilot rocket flips its ``runtime_default`` to ``"schedule"``,
    add it to ``_KNOWN_SCHEDULE_OPT_INS`` below (and open a companion
    ``test_<rocket>_catalog_asis`` that exercises the schedule path
    end-to-end, mirroring ``test_qabthah1_catalog_asis``).
    """
    _KNOWN_SCHEDULE_OPT_INS: set[str] = set()  # populated per Session 4/8 pilot

    fleet = _catalog_rockets_with_sidecar()
    assert fleet, (
        "expected at least one catalog rocket to ship a gain_table.json "
        "sidecar; the fleet-scan test is meaningless with an empty catalog"
    )

    schedule_declared: list[str] = []
    for rocket_id, kind in fleet:
        catalog_default = gain_schedule_runtime_default(rocket_id, kind)
        if catalog_default == "schedule" and rocket_id not in _KNOWN_SCHEDULE_OPT_INS:
            schedule_declared.append(f"{rocket_id} ({kind})")

    assert not schedule_declared, (
        "these catalog rockets declare runtime_default=schedule but are not "
        "listed in _KNOWN_SCHEDULE_OPT_INS. Session 4/8 opt-ins must be "
        "explicitly enumerated (with an accompanying end-to-end acceptance "
        f"test): {schedule_declared}"
    )


def test_catalog_fleet_none_equals_false_at_runtime() -> None:
    """For every catalog rocket, ``None`` and ``False`` resolve to STATIC.

    The Qabthah1 pilot (test_qabthah1_auto_equals_static_and_schedule_installs
    _pid_cascade) proves this end-to-end through the /api/runs endpoint. This
    test proves the API-boundary adapter delivers the same invariant across
    the whole fleet without paying the 6-DOF cost per rocket — the runtime
    consumers (`_install_gain_schedule_if_available`, warning collector,
    /api/runs response provenance) all read the resolved mode via the same
    `runtime_gain_mode` helper, so if the adapter says "static both ways"
    for a rocket the runtime cannot secretly install a schedule for it.

    Fails only when a future rocket lands with `runtime_default: schedule`
    — which is exactly the alarm the paired
    `test_catalog_fleet_declares_no_schedule_opt_in` already raises. Kept
    as a second, independent gate because Rule #59 (test-the-tester)
    requires the adapter's fleet-level behaviour to have its own witness.
    """
    fleet = _catalog_rockets_with_sidecar()
    assert fleet, "empty catalog — fleet-scan cannot exercise the adapter"

    divergences: list[str] = []
    for rocket_id, kind in fleet:
        catalog_default = gain_schedule_runtime_default(rocket_id, kind)
        req_none = _minimal_request(None)
        req_false = _minimal_request(False)
        mode_none = req_none.runtime_gain_mode(catalog_default)
        mode_false = req_false.runtime_gain_mode(catalog_default)
        if mode_none != mode_false:
            divergences.append(
                f"{rocket_id} ({kind}): None→{mode_none!r} vs False→{mode_false!r} "
                f"(catalog_default={catalog_default!r})"
            )

    assert not divergences, (
        "the tri-state hazard is BACK for these rockets — legacy clients "
        "(gain_schedule_enabled=None) fly a different runtime path than "
        f"explicit Static (=False):\n  " + "\n  ".join(divergences)
    )
