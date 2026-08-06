# SPDX-License-Identifier: Apache-2.0
"""J-GS.4.3 — GNC_STATUS_MAP `gain_schedule` column contract tests.

Locks the behaviour of two extensions added to ``tools/gnc_design_campaign.py``
in J-GS.4.3:

  1. ``gain_schedule_status(rocket_id, *, catalog_root=...)`` — reads the
     per-rocket ``gain_table.json`` sidecar (J-GS.1.5 schema) + the optional
     ``gain_table_delta.json`` (J-GS.4.2 future artefact) and returns an
     explicit status dict whose ``summary`` field feeds the markdown column.

  2. ``write_status_map(results)`` — the existing aggregator now (a) injects
     ``gain_schedule`` into every JSON result in place and (b) appends the
     ``gain_schedule`` column to the markdown table.

Scope guard (Rule #11 + the J-GS.4.3 brief): these tests cover ONLY the new
column. The pre-existing per-rocket / per-archetype rollups + grade-key prose
are NOT exercised here — that is the campaign-harness suite's territory and
this file must not regress it.

Honest-coverage matrix (5 sidecar shapes × 3 writer-integration shapes):

  sidecar       | status         | column-summary contains
  --------------|----------------|----------------------------------
  absent        | not_attempted  | "—"
  full success  | generated      | "M×N grid (S/T ok) [<ctrl>]"
  partial       | partial_design | "... S/T ok, F failed ..."
  all_failed    | all_failed     | "... 0/F ok, F failed ..."
  corrupt JSON  | corrupt_sidecar| "corrupt sidecar (...)"
  + delta file  | (unchanged)    | "... — prev→curr m [transition]"

Rule alignment:
  * Rule #38 — every state is explicit (no blank columns).
  * Rule #14 — JSON keys mirror the sidecar's snake_case schema.
  * Rule #13 — corrupt sidecar surfaces a non-silent state.
  * Rule #20 — the function reads only filesystem state, no wall clock; the
              writer's ``generated_at`` is asserted-around (its existence is
              checked, its value is not).

@req SR-CTL-LQR-SCHED-DESIGN-001 (planned — J-GS.2.x)
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest


# ── Module-under-test loader ────────────────────────────────────────────────
_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOL_PATH = _REPO_ROOT / "tools" / "gnc_design_campaign.py"


def _load_campaign_module():
    """Import ``tools/gnc_design_campaign.py`` by file path.

    The script is NOT a package member (no ``tools/__init__.py``), so importing
    by path mirrors the same idiom used in ``tools/tests/test_check_gain_table_gates.py``.
    Importing the module has NO side effects (the only top-level work is
    constant binding); the heavy clients — FastAPI TestClient, m13_py
    pybind — are loaded lazily inside ``run_one`` / ``thrust_to_weight``,
    NEVER at module load, so a missing m13_py does not block these tests.
    """
    spec = importlib.util.spec_from_file_location(
        "_test_gnc_design_campaign", _TOOL_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# A single fresh load is enough — the module is stateless w.r.t. these tests
# (everything we touch is either a function arg or a monkeypatched module
# attribute). Loading once keeps the suite under 1 s even on cold cache.
campaign = _load_campaign_module()


# ── Fixture helpers ──────────────────────────────────────────────────────────
def _write_sidecar(
    catalog_root: Path,
    rocket_id: str,
    *,
    mach_count: int = 5,
    altitude_count: int = 4,
    success_count: int = 20,
    failure_count: int = 0,
    controller_kind: str = "lqr",
    extra: dict[str, Any] | None = None,
) -> Path:
    """Write a minimal-but-valid ``gain_table.json`` mirroring the J-GS.1.5
    sidecar shape (just the counts the column reader needs)."""
    rocket_dir = catalog_root / rocket_id
    rocket_dir.mkdir(parents=True, exist_ok=True)
    payload: dict[str, Any] = {
        "schema_version": 1,
        "preset_id": rocket_id,
        "controller_kind": controller_kind,
        "mach_axis": list(range(mach_count)),
        "altitude_axis_m": list(range(altitude_count)),
        "mach_count": mach_count,
        "altitude_count": altitude_count,
        "anchor_count": success_count + failure_count,
        "success_count": success_count,
        "failure_count": failure_count,
        "derived": True,
        "derived_at": "2026-06-02T00:00:00Z",
        "derived_by": "tools/build_gain_schedule.py",
        "derived_from": ["fixture"],
        "anchors": [],
    }
    if extra:
        payload.update(extra)
    sidecar = rocket_dir / "gain_table.json"
    sidecar.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return sidecar


def _write_delta(
    catalog_root: Path,
    rocket_id: str,
    *,
    baseline_min_range_m: float,
    with_schedule_min_range_m: float,
    verdict_transition: str | None = None,
) -> Path:
    """Write the future J-GS.4.2 ``gain_table_delta.json`` artefact."""
    rocket_dir = catalog_root / rocket_id
    rocket_dir.mkdir(parents=True, exist_ok=True)
    payload: dict[str, Any] = {
        "baseline_min_range_m": baseline_min_range_m,
        "with_schedule_min_range_m": with_schedule_min_range_m,
    }
    if verdict_transition is not None:
        payload["verdict_transition"] = verdict_transition
    delta = rocket_dir / "gain_table_delta.json"
    delta.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return delta


# ─────────────────────────────────────────────────────────────────────────────
# 1. gain_schedule_status — every state must be reachable + explicit
# ─────────────────────────────────────────────────────────────────────────────
class TestGainScheduleStatus:
    """Direct contract tests for ``gain_schedule_status``."""

    def test_not_attempted_when_sidecar_absent(self, tmp_path):
        """No sidecar on disk → ``status="not_attempted"`` + ``summary="—"``
        (Rule #38: the most common state today is named, never blank)."""
        out = campaign.gain_schedule_status(
            "rocket_with_no_sidecar", catalog_root=tmp_path)
        assert out["status"] == "not_attempted"
        assert out["summary"] == "—"
        # The sidecar-only fields MUST be absent — the writer must never see
        # stale counts from a previous rocket.
        for k in ("mach_count", "altitude_count",
                  "success_count", "failure_count"):
            assert k not in out, f"{k!r} leaked into not_attempted entry"

    def test_generated_when_every_anchor_succeeded(self, tmp_path):
        """Full grid + zero failures → ``status="generated"`` + the summary
        carries the grid + ratio + controller kind."""
        _write_sidecar(tmp_path, "rkt",
                       mach_count=5, altitude_count=4,
                       success_count=20, failure_count=0,
                       controller_kind="lqr")
        out = campaign.gain_schedule_status("rkt", catalog_root=tmp_path)
        assert out["status"] == "generated"
        # The grid + ratio + controller all show up in the summary so the
        # markdown column reads as a single self-contained line.
        assert "5×4" in out["summary"]
        assert "20/20 ok" in out["summary"]
        assert "[lqr]" in out["summary"]
        # Rule #14 — snake_case field names mirror the sidecar contract.
        assert out["mach_count"] == 5
        assert out["altitude_count"] == 4
        assert out["success_count"] == 20
        assert out["failure_count"] == 0
        assert out["controller_kind"] == "lqr"

    def test_partial_design_reports_failure_count(self, tmp_path):
        """``success_count > 0`` AND ``failure_count > 0`` → ``partial_design``;
        the summary explicitly names the failed-anchor count (Rule #38)."""
        _write_sidecar(tmp_path, "rkt",
                       mach_count=4, altitude_count=3,
                       success_count=10, failure_count=2,
                       controller_kind="three-loop")
        out = campaign.gain_schedule_status("rkt", catalog_root=tmp_path)
        assert out["status"] == "partial_design"
        assert "4×3" in out["summary"]
        assert "10/12 ok" in out["summary"]
        assert "2 failed" in out["summary"]
        assert out["success_count"] == 10
        assert out["failure_count"] == 2

    def test_all_failed_when_no_anchor_succeeded(self, tmp_path):
        """``success_count == 0`` + ``failure_count > 0`` → ``all_failed``
        (the J-GS.1.5 CLI exits 3 here, but a sidecar committed by hand can
        reach this state and the column must show it honestly)."""
        _write_sidecar(tmp_path, "rkt",
                       mach_count=3, altitude_count=3,
                       success_count=0, failure_count=9,
                       controller_kind="h-infinity")
        out = campaign.gain_schedule_status("rkt", catalog_root=tmp_path)
        assert out["status"] == "all_failed"
        assert "0/9 ok" in out["summary"]
        assert "9 failed" in out["summary"]

    def test_corrupt_sidecar_is_explicit_not_silent(self, tmp_path):
        """Garbage JSON → ``status="corrupt_sidecar"`` — Rule #13 (a malformed
        sidecar must NEVER be swallowed as ``not_attempted``: the operator
        needs to see the corruption to fix it)."""
        rocket_dir = tmp_path / "rkt"
        rocket_dir.mkdir(parents=True)
        (rocket_dir / "gain_table.json").write_text(
            "{this is not valid json", encoding="utf-8")
        out = campaign.gain_schedule_status("rkt", catalog_root=tmp_path)
        assert out["status"] == "corrupt_sidecar"
        assert "corrupt sidecar" in out["summary"]
        # Type name in the error string helps the operator triage.
        assert "JSONDecodeError" in out.get("error", "")

    def test_corrupt_sidecar_when_required_counts_are_missing(self, tmp_path):
        """A sidecar that parses but is missing the canonical counts is
        ALSO reported as corrupt — a partial write or hand edit must not pass
        as ``not_attempted`` (Rule #13)."""
        rocket_dir = tmp_path / "rkt"
        rocket_dir.mkdir(parents=True)
        # Missing ``failure_count`` (the most common partial-write footgun).
        (rocket_dir / "gain_table.json").write_text(json.dumps({
            "preset_id": "rkt",
            "mach_count": 3,
            "altitude_count": 3,
            "success_count": 9,
        }), encoding="utf-8")
        out = campaign.gain_schedule_status("rkt", catalog_root=tmp_path)
        assert out["status"] == "corrupt_sidecar"
        assert "mach_count" in out["summary"] \
            or "failure_count" in out["summary"]

    def test_delta_file_appends_baseline_vs_scheduled(self, tmp_path):
        """When ``gain_table_delta.json`` exists (J-GS.4.2 future artefact),
        the summary auto-appends ``prev→curr m [verdict_transition]`` AND
        the JSON entry carries the delta fields (Rule #14 schema parity)."""
        _write_sidecar(tmp_path, "rkt",
                       mach_count=5, altitude_count=4,
                       success_count=20, failure_count=0,
                       controller_kind="lqr")
        _write_delta(tmp_path, "rkt",
                     baseline_min_range_m=35.7,
                     with_schedule_min_range_m=8.2,
                     verdict_transition="partial→pass")
        out = campaign.gain_schedule_status("rkt", catalog_root=tmp_path)
        # status is unchanged — the schedule itself is still "generated"
        assert out["status"] == "generated"
        # delta annotation flows into the summary string
        assert "35.7→8.2 m" in out["summary"]
        assert "[partial→pass]" in out["summary"]
        # ...and into the structured aggregate (Rule #14 — TS / downstream
        # consumers parse machine-readable fields, not the rendered string).
        assert out["baseline_min_range_m"] == pytest.approx(35.7)
        assert out["with_schedule_min_range_m"] == pytest.approx(8.2)
        assert out["delta_m"] == pytest.approx(8.2 - 35.7)
        assert out["verdict_transition"] == "partial→pass"

    def test_corrupt_delta_does_not_poison_valid_schedule(self, tmp_path):
        """A corrupt delta is dropped silently — the SCHEDULE summary is still
        reported honestly (Rule #15: localise the failure, do not cascade)."""
        _write_sidecar(tmp_path, "rkt",
                       mach_count=2, altitude_count=2,
                       success_count=4, failure_count=0,
                       controller_kind="lqr")
        # Garbage delta file.
        (tmp_path / "rkt" / "gain_table_delta.json").write_text(
            "{not json", encoding="utf-8")
        out = campaign.gain_schedule_status("rkt", catalog_root=tmp_path)
        assert out["status"] == "generated"
        assert "2×2" in out["summary"]
        assert "4/4 ok" in out["summary"]
        # No delta keys leaked through.
        assert "delta_m" not in out
        assert "verdict_transition" not in out
        assert "→" not in out["summary"]

    def test_states_constant_is_complete_and_stable(self):
        """The enumerable-states tuple includes every status the function can
        return — keeps the writer + future tooling in sync (Rule #14)."""
        assert "not_attempted" in campaign.GAIN_SCHEDULE_STATES
        assert "generated" in campaign.GAIN_SCHEDULE_STATES
        assert "partial_design" in campaign.GAIN_SCHEDULE_STATES
        assert "all_failed" in campaign.GAIN_SCHEDULE_STATES
        assert "corrupt_sidecar" in campaign.GAIN_SCHEDULE_STATES
        # Every concrete state the function returns above must appear in the
        # constant — the loop below documents that contract executably.
        for state in campaign.GAIN_SCHEDULE_STATES:
            assert isinstance(state, str) and state, state


# ─────────────────────────────────────────────────────────────────────────────
# 2. write_status_map — column appears in the markdown + the JSON aggregate
# ─────────────────────────────────────────────────────────────────────────────
def _fake_result(rocket_id: str, *, overall: str = "pass") -> dict[str, Any]:
    """Build the minimal-but-valid grade-dict shape expected by
    ``write_status_map``. The exact numeric values don't matter — these tests
    only verify the ``gain_schedule`` column glue, not the existing grader."""
    return {
        "rocket": rocket_id,
        "archetype": "A1",
        "archetype_name": "Tail-controlled stable homing",
        "overall": overall,
        "recommended": {"control": "three-loop"},
        "C1_intercept": {"status": "pass", "min_range_m": 3.5, "closed_frac": 0.002},
        "C2_full_flight": {"status": "pass", "steps": 200, "max_altitude_m": 500.0,
                           "flight_phase_final": 13},
        "C3_acceptance": {"status": "pass"},
        "C4_physics_compat": {"status": "pass"},
    }


@pytest.fixture
def isolated_status_paths(tmp_path, monkeypatch):
    """Redirect ``CATALOG_ROOT`` + ``STATUS_JSON`` + ``STATUS_MD`` into
    ``tmp_path`` so ``write_status_map`` does not touch the real repo."""
    catalog = tmp_path / "catalog"
    catalog.mkdir()
    json_out = tmp_path / "GNC_STATUS_MAP.json"
    md_out = tmp_path / "GNC_STATUS_MAP.md"
    monkeypatch.setattr(campaign, "CATALOG_ROOT", catalog, raising=True)
    monkeypatch.setattr(campaign, "STATUS_JSON", json_out, raising=True)
    monkeypatch.setattr(campaign, "STATUS_MD", md_out, raising=True)
    return catalog, json_out, md_out


class TestStatusMapIntegration:
    """End-to-end: ``write_status_map`` produces a markdown table + JSON
    aggregate that both carry the new column."""

    def test_md_table_header_includes_gain_schedule_column(
            self, isolated_status_paths):
        """The markdown Per-rocket table header row carries ``gain_schedule``
        AND its separator-row column count matches.

        The document has TWO tables (per-archetype rollup, then per-rocket);
        scoping by ``## Per-rocket`` is what isolates the new column's table
        from the older 9-column rollup that legitimately precedes it.
        """
        _catalog, _json_out, md_out = isolated_status_paths
        campaign.write_status_map([_fake_result("rkt")])
        md = md_out.read_text(encoding="utf-8")
        assert "## Per-rocket" in md
        # Restrict to lines AFTER the Per-rocket heading so the per-archetype
        # rollup (9 cols) doesn't shadow the per-rocket table (11 cols).
        body = md.split("## Per-rocket", 1)[1].splitlines()
        header_line = next(
            line for line in body if line.startswith("| rocket |"))
        assert "gain_schedule" in header_line
        # The separator row immediately after the header has the same column
        # count (a mismatch silently breaks every markdown renderer).
        sep_line = next(
            line for line in body if line.startswith("|---|---|"))
        assert header_line.count("|") == sep_line.count("|"), (
            f"per-rocket table column count mismatch: "
            f"header={header_line.count('|')} sep={sep_line.count('|')}")

    def test_md_data_row_shows_not_attempted_when_no_sidecar(
            self, isolated_status_paths):
        """A rocket without a sidecar shows ``—`` in its column — Rule #38:
        a missing state is explicit, never blank, never absent."""
        _catalog, _json_out, md_out = isolated_status_paths
        campaign.write_status_map([_fake_result("rkt_no_schedule")])
        md = md_out.read_text(encoding="utf-8")
        data_line = next(
            line for line in md.splitlines()
            if line.startswith("| rkt_no_schedule |"))
        # The row ends with the gain_schedule cell — `—` is the canonical
        # not_attempted summary, never an empty cell.
        assert data_line.rstrip().endswith("| — |")

    def test_md_data_row_shows_summary_when_sidecar_present(
            self, isolated_status_paths):
        """A rocket WITH a sidecar shows the grid summary in its column."""
        catalog, _json_out, md_out = isolated_status_paths
        _write_sidecar(catalog, "rkt_with_schedule",
                       mach_count=5, altitude_count=4,
                       success_count=18, failure_count=2,
                       controller_kind="lqr")
        campaign.write_status_map([_fake_result("rkt_with_schedule")])
        md = md_out.read_text(encoding="utf-8")
        data_line = next(
            line for line in md.splitlines()
            if line.startswith("| rkt_with_schedule |"))
        # The grid + counts + controller all reach the markdown cell.
        assert "5×4" in data_line
        assert "18/20 ok" in data_line
        assert "[lqr]" in data_line

    def test_json_aggregate_carries_gain_schedule_field_per_result(
            self, isolated_status_paths):
        """Every result entry in ``GNC_STATUS_MAP.json`` has a
        ``gain_schedule`` field — Rule #14 (machine-readable parity for
        downstream tooling: the J-GS.4.4+ migration tracker reads this)."""
        catalog, json_out, _md_out = isolated_status_paths
        _write_sidecar(catalog, "with_sched",
                       mach_count=3, altitude_count=2,
                       success_count=6, failure_count=0,
                       controller_kind="lqr")
        results = [_fake_result("no_sched"),
                   _fake_result("with_sched")]
        campaign.write_status_map(results)
        doc = json.loads(json_out.read_text(encoding="utf-8"))
        assert doc["count"] == 2
        # The JSON aggregate is sorted by rocket id, so 'no_sched' comes first.
        by_rocket = {r["rocket"]: r for r in doc["results"]}
        assert "gain_schedule" in by_rocket["no_sched"]
        assert by_rocket["no_sched"]["gain_schedule"]["status"] == "not_attempted"
        assert "gain_schedule" in by_rocket["with_sched"]
        gs = by_rocket["with_sched"]["gain_schedule"]
        assert gs["status"] == "generated"
        assert gs["mach_count"] == 3
        assert gs["altitude_count"] == 2
        assert gs["success_count"] == 6
        assert gs["failure_count"] == 0

    def test_partial_write_merges_existing_status_rows(
            self, isolated_status_paths):
        """A scoped ``--rockets``/``--archetype`` write must update the selected
        rocket without erasing the existing fleet status map."""
        _catalog, json_out, md_out = isolated_status_paths
        campaign.write_status_map([_fake_result("existing")])

        campaign.write_status_map([_fake_result("raj", overall="partial")], merge_existing=True)

        doc = json.loads(json_out.read_text(encoding="utf-8"))
        assert [r["rocket"] for r in doc["results"]] == ["existing", "raj"]
        assert doc["count"] == 2
        md = md_out.read_text(encoding="utf-8")
        assert "| existing |" in md
        assert "| raj |" in md

    def test_write_status_map_mutates_input_results_in_place(
            self, isolated_status_paths):
        """The writer attaches ``gain_schedule`` to each result in place — so
        any caller holding a reference (``--out`` / ``--merge``) also gets the
        field without a second pass. Documents the intentional mutation."""
        _catalog, _json_out, _md_out = isolated_status_paths
        result = _fake_result("rkt")
        # Pre-condition: caller-side result has no gain_schedule field.
        assert "gain_schedule" not in result
        campaign.write_status_map([result])
        # Post-condition: the writer has injected it.
        assert "gain_schedule" in result
        assert result["gain_schedule"]["status"] == "not_attempted"

    def test_md_legend_documents_the_new_column(self, isolated_status_paths):
        """The markdown carries the operator-facing legend that explains what
        each ``gain_schedule`` cell means (Rule #38 + Rule #11 — the document
        explains itself; the operator doesn't need to read the source)."""
        _catalog, _json_out, md_out = isolated_status_paths
        campaign.write_status_map([_fake_result("rkt")])
        md = md_out.read_text(encoding="utf-8")
        assert "gain_schedule" in md
        assert "not_attempted" in md  # state name surfaced
        assert "J-GS.4.3" in md       # provenance tagged
