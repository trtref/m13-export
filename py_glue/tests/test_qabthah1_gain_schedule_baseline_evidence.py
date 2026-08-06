"""Session 0 baseline evidence for the gain-scheduling master plan.

Plan: ``GAIN_SCHEDULING_MASTER_PLAN.md`` §12 Session 0 step 2
(``J-GNC-GAIN-SCHEDULING-MASTER``). This archives the §0 evidence as live
tests so the broken/fixed state cannot silently drift.

Two KINDS of test live here (§12 step 2, §13 — no red suite, no xfail):

* CHARACTERIZATION (green now, assert the CURRENT broken behaviour): each is
  labelled with the session that will INVERT it. They are green today because
  the defect is real today; they turn red the moment that session fixes the
  item, which is the signal to update the assertion. They also act as a
  tripwire against premature regeneration of the Qabthah1 schedule, which the
  plan's governing decision forbids before Sessions 0-4 close (Rule #105).

* REGRESSION (assert the FIXED state): guards the two cleanups Session 0 lands
  now (negative-cell removal §0.2 + bin↔JSON convergence §0.7). These stay
  green forever.

The JPID-burn-rejection evidence (§0.8) is fixed in the same session and lives
in ``test_burn_accepts_every_builder_magic.py``.
"""

from __future__ import annotations

import csv
import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import tools.build_gain_schedule as bgs  # noqa: E402

_CATALOG = _REPO_ROOT / "web" / "public" / "data" / "rocket_models" / "Qabthah1"
_GAIN_JSON = _CATALOG / "gain_table.json"
_GAIN_BIN = _CATALOG / "gain_table.bin"

_PID_FIELDS = (
    "pid_kp_rate_pitch", "pid_ki_rate_pitch", "pid_kd_rate_pitch",
    "pid_kp_rate_yaw", "pid_ki_rate_yaw", "pid_kd_rate_yaw",
    "pid_kp_rate_roll", "pid_ki_rate_roll", "pid_kd_rate_roll",
    "pid_k_att_pitch", "pid_k_att_yaw", "pid_k_att_roll",
)


def _load_gain_json() -> dict:
    return json.loads(_GAIN_JSON.read_text())


def _aero_mach_max() -> float:
    """Max Mach actually covered by the Qabthah1 aero tables (not the grid)."""
    machs: list[float] = []
    for name in ("aero_coeffs.csv", "fin_deflection_coeffs.csv"):
        with (_CATALOG / name).open() as fh:
            machs += [float(row["Mach"]) for row in csv.DictReader(fh)]
    return max(machs)


# ── CHARACTERIZATION — invert in Session 4 (local moment budget) ───────────────
def test_gain_table_is_mathematically_flat_cap_bound() -> None:
    """§0.1 — the central proof. The designer's caps are global scalars, so the
    aero data cannot reach ANY gain: every one of the 12 PID fields is constant
    across all 20 (Mach, altitude) anchors — only dynamic pressure varies.

    INVERT IN SESSION 4: once the moment budget becomes local
    (``M_avail = q̄·S·d·Cmδ(M)·δ_max``) a real schedule shows > 1 unique value
    in at least the pitch/attitude gains. If this test goes red *before*
    Session 4, the Qabthah1 schedule was regenerated in violation of the plan's
    governing decision (Rule #105 — physics first).
    """
    anchors = _load_gain_json()["anchors"]
    assert len(anchors) == 20

    unique_counts = {
        field: len({a[field] for a in anchors}) for field in _PID_FIELDS
    }
    assert all(count == 1 for count in unique_counts.values()), (
        "table is no longer flat — invert this characterization test if "
        f"Session 4 landed, else a premature regen occurred: {unique_counts}"
    )

    # ... while the only quantity that DOES vary across flight conditions is the
    # dynamic pressure, which the flat caps never let influence the gains.
    q_bar = {a["dynamic_pressure_pa"] for a in anchors}
    assert len(q_bar) > 1, "q̄ should vary across the grid even in a flat table"


def test_gain_grid_extends_beyond_aero_coverage() -> None:
    """§0.3 — 3 of the 5 Mach grid points (1.5, 2.0, 3.0) sit beyond the aero
    tables' Mach ceiling (1.0), so they are silent nearest-Mach reuse.

    INVERT IN SESSION 2: the derived grid must be a subset of the aero-supported
    envelope (no extrapolation), after which no grid Mach exceeds the aero max.
    """
    mach_axis = _load_gain_json()["mach_axis"]
    aero_max = _aero_mach_max()

    beyond = [m for m in mach_axis if m > aero_max + 1e-9]
    assert beyond == [1.5, 2.0, 3.0], (
        f"expected 1.5/2.0/3.0 beyond aero max {aero_max}; got {beyond} — "
        "invert this test if Session 2 clipped the grid to the aero envelope."
    )


# ── REGRESSION — guards the Session 0 cleanups (stay green) ────────────────────
def test_no_negative_or_manually_modified_cells() -> None:
    """§0.2 — the corrupt hand-edited anchor (Mach 0.5 / 20 km) carried
    ``k_att_roll = -2.9`` (destabilising positive feedback) and ``kp = 0.4``
    behind a ``modified: true`` flag, injected with no validation. Session 0
    step 3 restored it to the canonical designer output. No anchor may ever
    again ship a negative PID gain or a raw ``modified`` flag in the catalog.
    """
    anchors = _load_gain_json()["anchors"]

    modified = [
        (a["i_mach"], a["i_alt"]) for a in anchors if a.get("modified")
    ]
    assert not modified, f"catalog anchors still flagged modified: {modified}"

    negative = {
        (a["i_mach"], a["i_alt"]): {
            f: a[f] for f in _PID_FIELDS if a[f] < 0
        }
        for a in anchors
        if any(a[f] < 0 for f in _PID_FIELDS)
    }
    assert not negative, f"catalog anchors with negative PID gains: {negative}"


def test_bin_and_json_are_content_consistent() -> None:
    """§0.7 — the JSON body and the packed ``gain_table.bin`` must agree. Before
    Session 0 the JSON carried the -2.9 cell while the bin (packed earlier) did
    not, yet ``sha256`` still matched the bin so the parity gate was fooled.
    Now the cleaned JSON must re-pack byte-for-byte to the on-disk bin, and the
    stamped ``sha256`` must equal the bin's real digest.
    """
    j = _load_gain_json()
    bin_bytes = _GAIN_BIN.read_bytes()

    anchors = [SimpleNamespace(**a) for a in j["anchors"]]
    schedule = SimpleNamespace(
        controller_kind=j["controller_kind"],
        failure_count=j.get("failure_count", 0),
        anchors=anchors,
        mach_count=j["mach_count"],
        altitude_count=j["altitude_count"],
    )
    repacked = bgs.pack_pid_cascade_schedule_to_bytes(schedule)

    assert repacked == bin_bytes, (
        "cleaned JSON does not reproduce gain_table.bin byte-for-byte — the "
        "JSON body and the packed binary have diverged (§0.7)."
    )
    assert j["sha256"] == hashlib.sha256(bin_bytes).hexdigest(), (
        "stamped sha256 does not match the real bin digest — parity anchor "
        "broken."
    )
