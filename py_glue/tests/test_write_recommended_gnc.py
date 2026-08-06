# SPDX-License-Identifier: Apache-2.0
"""Contract tests for tools/write_recommended_gnc.py (J-GNC.2.4 + J-AIR.6.5).

Locks the catalog-writer's block-building behaviour, with emphasis on the
J-AIR.6.5 air-launch integration that this session added: a recipe whose
verified RunRequest used an air-drop release (``launch_mode.mode == "air"``)
must produce a block whose verified stack is read from the request itself (no
separate ``recommended`` dict in the air-launch result), whose
``engagement.launch_pitch_deg`` is the carrier release pitch (not the missing
rail loft), and whose null Jackson §VII margins are recorded honestly (no
``C3_acceptance`` is run for the air-drop class — see GNC_STATUS_MAP.md
grading legend). The block must round-trip the schema AND pass the two
catalog CI gates whose contract the gates test already locks.

This is the converse SoT writer of ``write_recommended_mission`` and the test
mirrors that contract precisely (Rule #23 — single pattern, two writers).

The writer + gates live in ``tools/`` (not a package), so they are loaded by
file path — the same importlib pattern the gates themselves use.

@req SR-DSN-GNC-CAMPAIGN-001
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
import yaml

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOLS = _REPO_ROOT / "tools"


def _load_tool(name: str):
    path = _TOOLS / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


writer = _load_tool("write_recommended_gnc")
parity = _load_tool("check_recommended_gnc_parity")
validated = _load_tool("check_recommended_gnc_validated")

_GEN_AT = "2026-06-02T01:00:00Z"

# Real backend ids from py_glue/m13_py/server/enums/gnc_generated.py — chosen
# so the test sets exercise the parity gate (it loads the SAME enum module
# from disk via importlib and validates against it).
_NAV = "ekf15"
_CTRL = "three-loop"
_ALLOC = "fins"


def _ground_result() -> dict:
    """A ground rail-launch GNC campaign result (the J-GNC default shape).

    The verified stack lives in a separate ``recommended`` dict; the Jackson
    §VII margins live in ``C3_acceptance``; launch carries the proven rail
    loft (``launch_pitch_deg``).
    """
    return {
        "rocket": "ground_rocket",
        "overall": "pass",
        "archetype": "A1",
        "recommended": {
            "navigation": _NAV,
            "control": _CTRL,
            "allocation": _ALLOC,
            # J-GNC session 6 — the campaign carries the human-authored
            # guidance_per_phase (provenance) AND the derived guidance_program
            # (the SSOT the writer transcribes verbatim).
            "guidance_per_phase": {"boost": "pn", "coast": "pn", "terminal": "pn"},
            "guidance_program": [
                {"law_id": "pn", "guard": "burnout", "guard_value": None},
                {"law_id": "pn", "guard": "flight_phase_reached", "guard_value": 11},
                {"law_id": "pn", "guard": "manual", "guard_value": None},
            ],
        },
        "C1_intercept": {"status": "pass", "min_range_m": 3.5, "success_radius_m": 10.0},
        "C3_acceptance": {"gain_margin_db": 9.6, "phase_margin_deg": 50.3},
        "request": {
            "launch_pitch_deg": 40.0,
            "target_pose": {"position_ned": [1500.0, 0.0, -450.0]},
            "success_radius_m": 10.0,
        },
    }


def _air_result(*, guidance: str = "glide", overall: str = "pass") -> dict:
    """An air-drop GNC campaign result (the J-AIR.5.2 shape).

    There is NO separate ``recommended`` dict — the verified stack lives on
    the request itself. There is NO ``C3_acceptance`` — Jackson §VII margins
    are not measured for the air-drop class. The launch is the carrier pitch
    (typically a level release).
    """
    return {
        "rocket": "air_rocket",
        "overall": overall,
        "archetype": "A6",
        "air_launch": True,
        "air_launch_guidance": guidance,
        "C1_intercept": {"status": overall, "min_range_m": 1.4, "success_radius_m": 50.0},
        "request": {
            "launch_mode": {
                "mode": "air",
                "carrier_altitude_m": 12000.0,
                "carrier_speed_mps": 250.0,
                "carrier_pitch_deg": 0.0,
            },
            "navigation_backend": _NAV,
            "control_backend": _CTRL,
            "allocation_backend": _ALLOC,
            # J-GNC session 6 — the air-launch path sends the guidance PROGRAM
            # on the request (the removed guidance_per_phase would 422). The
            # writer transcribes it from the request for the air-launch shape.
            "guidance_program": [
                {"law_id": guidance, "guard": "flight_phase_reached", "guard_value": 11},
                {"law_id": "pn", "guard": "manual", "guard_value": None},
            ],
            "target_pose": {"position_ned": [10903.2, 0.0, -0.0]},
            "success_radius_m": 50.0,
        },
    }


# ── _build_engagement ────────────────────────────────────────────────────────
def test_build_engagement_ground_records_rail_loft():
    eng = writer._build_engagement(_ground_result(), _ground_result()["request"])
    assert eng == {
        "launch_pitch_deg": 40.0,
        "target_ned": [1500.0, 0.0, -450.0],
        "success_radius_m": 10.0,
    }


def test_build_engagement_air_records_carrier_pitch():
    res = _air_result()
    eng = writer._build_engagement(res, res["request"])
    assert eng["launch_pitch_deg"] == 0.0          # level carrier release
    assert eng["target_ned"] == [10903.2, 0.0, -0.0]
    assert eng["success_radius_m"] == 50.0


def test_build_engagement_air_nonzero_carrier_pitch_preserved():
    res = _air_result()
    res["request"]["launch_mode"]["carrier_pitch_deg"] = -5.0
    eng = writer._build_engagement(res, res["request"])
    assert eng["launch_pitch_deg"] == -5.0


# ── _build_block: shape + gate compatibility ─────────────────────────────────
def test_build_block_ground_passes_both_gates():
    """A ground-launch block carries the full Jackson §VII margins (C3)."""
    block = writer._build_block(_ground_result(), _GEN_AT)
    assert block["navigation"] == _NAV
    assert block["control"] == _CTRL
    assert block["allocation"] == _ALLOC
    # J-GNC session 6 — guidance is the ordered program (transcribed from the
    # campaign's guidance_program SSOT), not the legacy boost/coast/terminal map.
    assert block["guidance"] == {
        "program": [
            {"law_id": "pn", "guard": "burnout", "guard_value": None},
            {"law_id": "pn", "guard": "flight_phase_reached", "guard_value": 11},
            {"law_id": "pn", "guard": "manual", "guard_value": None},
        ]
    }
    assert block["engagement"]["launch_pitch_deg"] == 40.0
    assert block["acceptance"]["intercept"] == "pass"
    # F-7 closure (J-F7.ACCEPTANCE-MISS-RENAME): field is `miss_m`,
    # not the pre-F-7 `min_range_m`. Pinning the canonical name here
    # surfaces a regression of the rename loudly.
    assert block["acceptance"]["miss_m"] == 3.5
    assert "min_range_m" not in block["acceptance"]
    assert block["acceptance"]["gain_margin_db"] == 9.6   # C3 present (ground)
    assert block["acceptance"]["phase_margin_deg"] == 50.3
    # Both gates must accept the block (parity loads the real enum module).
    valid_ids = parity.load_valid_ids()
    assert parity.validate_block("ground_rocket", block, valid_ids) == []
    assert validated.validate_acceptance("ground_rocket", block) == []


def test_build_block_air_launch_passes_both_gates():
    """The crux (Rule #14 + #38): an air-drop result must produce a block that
    satisfies BOTH gates — parity (enum IDs valid, target_ned length-3,
    success_radius_m > 0, status + intercept ∈ {pass,partial,fail}) and
    validated (finite miss_m + valid intercept — F-7 rename from
    `min_range_m`) — with the verified stack read from the REQUEST (no
    ``recommended`` dict in this shape) and NULL Jackson §VII margins
    recorded honestly."""
    block = writer._build_block(_air_result(), _GEN_AT)
    # Verified stack came from the request itself.
    assert block["navigation"] == _NAV
    assert block["control"] == _CTRL
    assert block["allocation"] == _ALLOC
    # Air-drop has no boost phase; the program is the coast law (glide) until
    # Terminal(11), then pn to end-of-flight (J-GNC session 6 program shape).
    assert block["guidance"] == {
        "program": [
            {"law_id": "glide", "guard": "flight_phase_reached", "guard_value": 11},
            {"law_id": "pn", "guard": "manual", "guard_value": None},
        ]
    }
    # Engagement uses the carrier pitch, not a missing rail loft.
    assert block["engagement"]["launch_pitch_deg"] == 0.0
    # Acceptance: C1 present, C3 nulls honest (no Jackson §VII for air-drop).
    assert block["acceptance"]["intercept"] == "pass"
    # F-7 rename — `miss_m` is the canonical name post-J-F7.
    assert block["acceptance"]["miss_m"] == 1.4
    assert "min_range_m" not in block["acceptance"]
    assert block["acceptance"]["gain_margin_db"] is None
    assert block["acceptance"]["phase_margin_deg"] is None
    # Both gates green — the air-launch shape is first-class.
    valid_ids = parity.load_valid_ids()
    assert parity.validate_block("air_rocket", block, valid_ids) == []
    assert validated.validate_acceptance("air_rocket", block) == []


def test_main_rockets_filter_writes_only_requested_status_row(tmp_path, monkeypatch):
    status = tmp_path / "GNC_STATUS_MAP.json"
    rockets = tmp_path / "rocket_models"
    for rid in ("ground_rocket", "air_rocket"):
        root = rockets / rid
        root.mkdir(parents=True)
        (root / "rocket_properties.yaml").write_text(
            "meta:\n  id: " + rid + "\n",
            encoding="utf-8",
        )
    status.write_text(
        json.dumps(
            {
                "generated_at": _GEN_AT,
                "results": [_ground_result(), _air_result()],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(writer, "STATUS_MAP", status)
    monkeypatch.setattr(writer, "ROCKETS_DIR", rockets)

    assert writer.main(["--write", "--rockets", "ground_rocket"]) == 0

    ground = yaml.safe_load((rockets / "ground_rocket" / "rocket_properties.yaml").read_text())
    air = yaml.safe_load((rockets / "air_rocket" / "rocket_properties.yaml").read_text())
    assert ground["recommended_gnc"]["control"] == _CTRL
    assert air == {"meta": {"id": "air_rocket"}}


def test_build_block_air_cruise_shape_passes_both_gates():
    """Air-launch cruise (lrasm-class) must also satisfy both gates."""
    block = writer._build_block(_air_result(guidance="cruise", overall="partial"), _GEN_AT)
    assert block["status"] == "partial"
    # The coast law (cruise) is the first program segment.
    assert block["guidance"]["program"][0]["law_id"] == "cruise"
    assert block["acceptance"]["intercept"] == "partial"
    valid_ids = parity.load_valid_ids()
    assert parity.validate_block("air_rocket", block, valid_ids) == []
    assert validated.validate_acceptance("air_rocket", block) == []


def test_build_block_missing_request_raises():
    bad = _ground_result()
    del bad["request"]
    with pytest.raises(writer.RecommendedGncError):
        writer._build_block(bad, _GEN_AT)


def test_build_block_missing_c1_intercept_raises():
    bad = _air_result()
    del bad["C1_intercept"]
    with pytest.raises(writer.RecommendedGncError):
        writer._build_block(bad, _GEN_AT)


def test_build_block_ground_missing_recommended_raises():
    """A GROUND-launch result without ``recommended`` is malformed — only the
    air-launch shape is allowed to omit it (the verified stack then lives on
    the request itself, which is what air_launch=True signals)."""
    bad = _ground_result()
    del bad["recommended"]
    with pytest.raises(writer.RecommendedGncError):
        writer._build_block(bad, _GEN_AT)


def test_build_block_air_launch_without_recommended_ok():
    """An air-launch result has NO ``recommended`` dict by design — the verified
    stack lives on the request itself (J-AIR.5.2 shape). Confirm this does
    NOT raise (the converse of the ground-launch malformedness check)."""
    res = _air_result()
    assert "recommended" not in res
    block = writer._build_block(res, _GEN_AT)
    # Sanity: the request-derived backends are not empty.
    assert block["navigation"]
    assert block["control"]
    assert block["allocation"]


# ── sibling sub-block preservation (Rule #15 J-GS ↔ J-GNC coordination) ──────
# These lock the post-2026-06-02 contract: the writer must round-trip any
# non-owned sub-block found in the cached ``recommended_gnc:`` mapping so that
# a sibling tool (J-GS ``_gain_pilot_register.py`` writing
# ``control_gain_table:``) is never silently overwritten. Without this, a
# ``--write`` after a ``build_gain_schedule.py --write`` would destroy the
# J-GS deliverable — the exact drift the J-GS ↔ J-GNC reconciliation closed.

_GAIN_TABLE_FIXTURE = {
    "schema_version": 1,
    "controller_kind": "three-loop",
    "path": "gain_table.bin",
    "json_sidecar_path": "gain_table.json",
    "mach_axis": [0.3, 0.6, 0.9, 1.2],
    "altitude_axis_m": [0.0, 2500.0, 5000.0, 7500.0, 10000.0],
    "anchor_count": 20,
    "success_count": 20,
    "failure_count": 0,
    "sha256": "0123456789abcdef" * 4,
    "derived": True,
    "derived_at": "2026-06-02T06:08:32.120074+00:00",
    "derived_by": "tools/build_gain_schedule.py",
}


def test_extract_preserved_extras_drops_owned_keys_keeps_extensions():
    """The extractor partitions a cached block: owned keys go away, sibling
    extensions stay. Future sub-blocks added by other tools are auto-preserved
    without this writer having to learn their schema (Rule #23 reusability)."""
    cached = {
        # owned (dropped):
        "derived": True,
        "derived_at": "2026-06-02T00:00:00Z",
        "derived_by": "tools/gnc_design_campaign.py",
        "status": "pass",
        "navigation": _NAV,
        "control": _CTRL,
        "allocation": _ALLOC,
        "guidance": {"boost": "pn", "coast": "pn", "terminal": "pn"},
        "engagement": {"launch_pitch_deg": 40.0, "target_ned": [1.0, 0.0, -1.0], "success_radius_m": 10.0},
        "acceptance": {"intercept": "pass", "miss_m": 3.5, "gain_margin_db": 9.6, "phase_margin_deg": 50.3},
        # sibling extensions (kept):
        "control_gain_table": _GAIN_TABLE_FIXTURE,
        "future_sibling_block": {"key": "value"},
    }
    extras = writer._extract_preserved_extras(cached)
    assert "control_gain_table" in extras
    assert extras["control_gain_table"] == _GAIN_TABLE_FIXTURE
    assert extras["future_sibling_block"] == {"key": "value"}
    # None of the OWNED keys leaks through.
    for k in writer.OWNED_KEYS:
        assert k not in extras


def test_extract_preserved_extras_handles_none_and_non_mapping():
    """Defensive: a missing or malformed cached block yields {} — never blows
    up on a fresh rocket (no cached block) or a corrupted YAML where the
    block is not a mapping."""
    assert writer._extract_preserved_extras(None) == {}
    assert writer._extract_preserved_extras("not a dict") == {}
    assert writer._extract_preserved_extras([1, 2, 3]) == {}
    assert writer._extract_preserved_extras({}) == {}


def test_build_block_preserves_control_gain_table():
    """The crux of the J-GS ↔ J-GNC fix (Rule #15 root-cause): when a cached
    ``control_gain_table:`` exists, the writer re-emits it verbatim alongside
    the new owned content. Without this, every J-GNC ``--write`` after a J-GS
    schedule build would silently destroy the gain table."""
    block = writer._build_block(
        _ground_result(),
        _GEN_AT,
        preserved_extras={"control_gain_table": _GAIN_TABLE_FIXTURE},
    )
    # Owned content still present + correct.
    assert block["status"] == "pass"
    assert block["navigation"] == _NAV
    assert block["acceptance"]["miss_m"] == 3.5
    # Sibling block round-trips byte-for-byte.
    assert "control_gain_table" in block
    assert block["control_gain_table"] == _GAIN_TABLE_FIXTURE
    # The gates still hold — control_gain_table is Optional in the schema,
    # so an extra key does not break parity/validated.
    valid_ids = parity.load_valid_ids()
    assert parity.validate_block("ground_rocket", block, valid_ids) == []
    assert validated.validate_acceptance("ground_rocket", block) == []


def test_build_block_drops_gain_table_for_a_different_controller():
    stale = {**_GAIN_TABLE_FIXTURE, "controller_kind": "three-loop"}
    result = _air_result()
    result["request"]["control_backend"] = "pid-cascade"

    block = writer._build_block(
        result,
        _GEN_AT,
        preserved_extras={"control_gain_table": stale},
    )

    assert block["control"] == "pid-cascade"
    assert "control_gain_table" not in block


def test_build_block_materialises_default_pn_gain_when_request_omits_it():
    block = writer._build_block(_air_result(), _GEN_AT)

    assert block["guidance_tuning"]["pn_gain"] == 4.0


def test_build_block_preserves_arbitrary_sibling_subblocks():
    """Future-proofing: any non-owned key gets carried forward, not just
    ``control_gain_table``. This is the Rule #23 contract — the writer does
    not enumerate sibling-tool schemas; the OWNED_KEYS set is the boundary."""
    fixture = {
        "control_gain_table": _GAIN_TABLE_FIXTURE,
        "tuned_pn_coefficients": {"alpha": 1.5, "beta": 0.8},
        "calibration_offsets_mm": {"x": 1.2, "y": -0.3},
    }
    block = writer._build_block(
        _air_result(), _GEN_AT, preserved_extras=fixture,
    )
    for key, value in fixture.items():
        assert block[key] == value
    # Owned content unaffected.
    assert block["status"] == "pass"
    assert block["acceptance"]["miss_m"] == 1.4


def test_build_block_owned_extras_are_ignored_defensively():
    """If a caller mistakenly passes an OWNED key in ``preserved_extras``,
    the builder must NOT let it shadow the authoritative campaign output —
    the campaign result is always SoT for those fields (Rule #3)."""
    block = writer._build_block(
        _ground_result(),
        _GEN_AT,
        preserved_extras={
            "status": "fail",                  # would lie if accepted
            "control_gain_table": _GAIN_TABLE_FIXTURE,  # non-owned, kept
        },
    )
    # Owned key wins (status from result.overall == 'pass', NOT from extras).
    assert block["status"] == "pass"
    # Non-owned still preserved.
    assert block["control_gain_table"] == _GAIN_TABLE_FIXTURE


def test_build_block_no_preserved_extras_matches_legacy_shape():
    """Backwards-compat: when ``preserved_extras`` is None or empty, the
    block must be byte-identical to the pre-fix J-GNC.2.4 / J-AIR.6.5 shape.
    Asserting this protects the 38 existing catalog blocks from accidental
    drift when no sibling tool has registered anything."""
    base = writer._build_block(_ground_result(), _GEN_AT)
    with_none = writer._build_block(_ground_result(), _GEN_AT, preserved_extras=None)
    with_empty = writer._build_block(_ground_result(), _GEN_AT, preserved_extras={})
    assert base == with_none == with_empty
    # No surprise keys appear. control_tuning AND control_tuning_contract are
    # OPTIONAL owned keys (J-CAT-PID-MIGRATION, Rule #104): they are emitted
    # only for a CONTRACTED controller (pid-cascade). The legacy ground fixture
    # is three-loop, so neither is emitted and the block is the pre-fix 10-key
    # shape.
    assert set(base) == set(writer.OWNED_KEYS) - {
        "control_tuning",
        "control_tuning_contract",
    }


def test_qabthah1_external_authority_block_is_preserved(capsys):
    """The campaign writer must NEVER clobber another authority's block.

    Qabthah1's ``recommended_gnc`` is owned by a signed production replay, not
    by ``tools/gnc_design_campaign.py``.  The generic campaign currently
    describes a different, failing engagement and therefore has no authority
    to replace the accepted recipe.  ``derived_by`` is the ownership contract;
    it must not depend on the owner's prose containing the word ``manual``.
    This check is deliberately scoped to Qabthah1 so unrelated status-map drift
    cannot hide or invalidate the ownership assertion."""
    import json as _json

    rc = writer.main(["--check", "--json", "--rockets", "Qabthah1"])
    report = _json.loads(capsys.readouterr().out)
    preserved = set(report.get("preserved_external") or [])
    drift_ids = {d["id"] for d in report.get("drift") or []}
    ok_ids = set(report.get("ok") or [])

    assert "Qabthah1" in preserved, (
        "Qabthah1's signed-replay recommended_gnc block was NOT preserved by "
        "the generic campaign writer."
    )
    assert "Qabthah1" in ok_ids
    assert "Qabthah1" not in drift_ids
    # The scoped authority check has no drift/missing.
    assert rc == 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
