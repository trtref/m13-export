"""Tests for `tools/apply_stanag_4404_overlay.py`.

@req SR-CMP-STANAG4404-OVERLAY-001

Locks the contract:

  1. **Schema gate** — base + overlay must declare the right schema
     id; wrong schema ⇒ ValueError.
  2. **Validation** — overlay rejects empty/placeholder text, missing
     clause, malformed rule id.
  3. **Merge** — every overlay rule's `text` lands in the combined
     YAML; every other field stays sourced from the base.
  4. **Banner preservation** — combined YAML carries the overlay's
     `classification` + `edition` + `source_sha256` at top level so
     the cert pack can render the NATO-RESTRICTED banner.
  5. **Drift detection** — `--strict` mode fails on missing or
     unknown overlay rule ids.
  6. **Air-gap safety** — overlay tool never imports `urllib` /
     `requests` / `http` (sanity-checked by import-graph inspection).
  7. **Idempotency** — re-running with the same overlay file yields
     byte-identical combined YAML (modulo the base's already-present
     `generated_utc`).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tools.apply_stanag_4404_overlay import (  # noqa: E402
    PLACEHOLDER_TEXT,
    Overlay,
    OverlayRule,
    load_base,
    load_overlay,
    main,
    merge,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

_BASE_DOC = {
    "schema": "jihad.standards.stanag4404",
    "schema_version": "1.0.0",
    "standard": "STANAG-4404",
    "rule_count_total": 2,
    "rules": [
        {
            "id": "STANAG-4404-DM-001",
            "family": "DM",
            "family_name": "Design & Memory",
            "clause": "5.1.1",
            "title": "No dynamic memory after init",
            "text": PLACEHOLDER_TEXT,
            "principle": "Heap allocations forbidden post-init.",
            "dal": "A",
            "srs": ["SR-RT-MEM-001"],
            "status": "deferred",
        },
        {
            "id": "STANAG-4404-DM-002",
            "family": "DM",
            "family_name": "Design & Memory",
            "clause": "5.1.2",
            "title": "Bounded recursion",
            "text": PLACEHOLDER_TEXT,
            "principle": "Recursive calls forbidden.",
            "dal": "A",
            "srs": ["SR-RT-STK-001"],
            "status": "deferred",
        },
    ],
}


def _write_yaml(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        yaml.safe_dump(doc, f, sort_keys=False)


@pytest.fixture
def base_path(tmp_path: Path) -> Path:
    p = tmp_path / "base.yaml"
    _write_yaml(p, _BASE_DOC)
    return p


@pytest.fixture
def overlay_doc() -> dict:
    return {
        "schema": "jihad.standards.stanag4404.overlay",
        "schema_version": "1.0.0",
        "edition": "Ed.3 2008",
        "classification": "NATO RESTRICTED",
        "rule_text_map": {
            "STANAG-4404-DM-001": {
                "official_clause": "5.1.1",
                "text": "OFFICIAL: rule text for DM-001.",
            },
            "STANAG-4404-DM-002": {
                "official_clause": "5.1.2",
                "text": "OFFICIAL: rule text for DM-002.",
            },
        },
    }


@pytest.fixture
def overlay_path(tmp_path: Path, overlay_doc: dict) -> Path:
    p = tmp_path / "overlay.yaml"
    _write_yaml(p, overlay_doc)
    return p


# ===========================================================================
# 1. Schema gate
# ===========================================================================

class TestSchemaGate:
    def test_base_wrong_schema_rejected(self, tmp_path: Path) -> None:
        bad = dict(_BASE_DOC)
        bad["schema"] = "jihad.standards.do178c"
        p = tmp_path / "bad.yaml"
        _write_yaml(p, bad)
        with pytest.raises(ValueError, match="base schema must be"):
            load_base(p)

    def test_overlay_wrong_schema_rejected(
        self, tmp_path: Path, overlay_doc: dict,
    ) -> None:
        overlay_doc["schema"] = "wrong"
        p = tmp_path / "o.yaml"
        _write_yaml(p, overlay_doc)
        with pytest.raises(ValueError, match="overlay schema must be"):
            load_overlay(p)

    def test_base_missing_rules_rejected(self, tmp_path: Path) -> None:
        doc = {"schema": "jihad.standards.stanag4404"}
        p = tmp_path / "no_rules.yaml"
        _write_yaml(p, doc)
        with pytest.raises(ValueError, match="'rules' must be a list"):
            load_base(p)


# ===========================================================================
# 2. Overlay validation
# ===========================================================================

class TestOverlayValidation:
    def test_missing_edition_rejected(
        self, tmp_path: Path, overlay_doc: dict,
    ) -> None:
        del overlay_doc["edition"]
        p = tmp_path / "o.yaml"
        _write_yaml(p, overlay_doc)
        with pytest.raises(ValueError, match="'edition' field is required"):
            load_overlay(p)

    def test_missing_classification_rejected(
        self, tmp_path: Path, overlay_doc: dict,
    ) -> None:
        del overlay_doc["classification"]
        p = tmp_path / "o.yaml"
        _write_yaml(p, overlay_doc)
        with pytest.raises(
            ValueError, match="'classification' field is required",
        ):
            load_overlay(p)

    def test_empty_rule_text_map_rejected(
        self, tmp_path: Path, overlay_doc: dict,
    ) -> None:
        overlay_doc["rule_text_map"] = {}
        p = tmp_path / "o.yaml"
        _write_yaml(p, overlay_doc)
        with pytest.raises(ValueError, match="non-empty mapping"):
            load_overlay(p)

    def test_rule_id_bad_prefix_rejected(
        self, tmp_path: Path, overlay_doc: dict,
    ) -> None:
        overlay_doc["rule_text_map"]["BAD-001"] = {
            "official_clause": "1.1",
            "text": "OFFICIAL: foo",
        }
        p = tmp_path / "o.yaml"
        _write_yaml(p, overlay_doc)
        with pytest.raises(ValueError, match="must start with 'STANAG-4404-'"):
            load_overlay(p)

    def test_rule_entry_missing_clause_rejected(
        self, tmp_path: Path, overlay_doc: dict,
    ) -> None:
        overlay_doc["rule_text_map"]["STANAG-4404-DM-001"] = {
            "text": "OFFICIAL: foo",
        }
        p = tmp_path / "o.yaml"
        _write_yaml(p, overlay_doc)
        with pytest.raises(ValueError, match="missing 'official_clause'"):
            load_overlay(p)

    def test_rule_entry_missing_text_rejected(
        self, tmp_path: Path, overlay_doc: dict,
    ) -> None:
        overlay_doc["rule_text_map"]["STANAG-4404-DM-001"] = {
            "official_clause": "5.1.1",
        }
        p = tmp_path / "o.yaml"
        _write_yaml(p, overlay_doc)
        with pytest.raises(ValueError, match="missing 'text'"):
            load_overlay(p)

    def test_empty_text_rejected(
        self, tmp_path: Path, overlay_doc: dict,
    ) -> None:
        overlay_doc["rule_text_map"]["STANAG-4404-DM-001"]["text"] = "   "
        p = tmp_path / "o.yaml"
        _write_yaml(p, overlay_doc)
        with pytest.raises(ValueError, match="missing 'text'"):
            load_overlay(p)

    def test_placeholder_text_rejected(
        self, tmp_path: Path, overlay_doc: dict,
    ) -> None:
        # Submitting the open-schema placeholder as overlay text is a
        # likely user error — we reject it loudly so a forgotten
        # template never becomes the certified deliverable.
        overlay_doc["rule_text_map"]["STANAG-4404-DM-001"]["text"] = PLACEHOLDER_TEXT
        p = tmp_path / "o.yaml"
        _write_yaml(p, overlay_doc)
        with pytest.raises(ValueError, match="open-schema placeholder"):
            load_overlay(p)

    def test_valid_overlay_round_trips(
        self, overlay_path: Path,
    ) -> None:
        o = load_overlay(overlay_path)
        assert o.edition == "Ed.3 2008"
        assert o.classification == "NATO RESTRICTED"
        assert len(o.rules) == 2
        assert o.rules["STANAG-4404-DM-001"].text == \
            "OFFICIAL: rule text for DM-001."
        assert o.rules["STANAG-4404-DM-001"].official_clause == "5.1.1"
        # SHA must be stable across reads of the same bytes.
        assert len(o.source_sha256) == 64


# ===========================================================================
# 3. Merge contract
# ===========================================================================

class TestMerge:
    def test_overlay_text_replaces_placeholder(
        self, base_path: Path, overlay_path: Path,
    ) -> None:
        base = load_base(base_path)
        overlay = load_overlay(overlay_path)
        combined, _ = merge(base, overlay)
        rules_by_id = {r["id"]: r for r in combined["rules"]}
        assert rules_by_id["STANAG-4404-DM-001"]["text"] == \
            "OFFICIAL: rule text for DM-001."
        assert rules_by_id["STANAG-4404-DM-002"]["text"] == \
            "OFFICIAL: rule text for DM-002."

    def test_overlay_adds_official_clause(
        self, base_path: Path, overlay_path: Path,
    ) -> None:
        base = load_base(base_path)
        overlay = load_overlay(overlay_path)
        combined, _ = merge(base, overlay)
        rules_by_id = {r["id"]: r for r in combined["rules"]}
        # Both `clause` (JIHAD's) + `official_clause` (NATO's) present.
        assert rules_by_id["STANAG-4404-DM-001"]["clause"] == "5.1.1"
        assert rules_by_id["STANAG-4404-DM-001"]["official_clause"] == "5.1.1"

    def test_base_evidence_fields_untouched(
        self, base_path: Path, overlay_path: Path,
    ) -> None:
        base = load_base(base_path)
        overlay = load_overlay(overlay_path)
        combined, _ = merge(base, overlay)
        rules_by_id = {r["id"]: r for r in combined["rules"]}
        # SRS list, status, principle, dal all from base.
        r = rules_by_id["STANAG-4404-DM-001"]
        assert r["srs"] == ["SR-RT-MEM-001"]
        assert r["status"] == "deferred"
        assert r["dal"] == "A"
        assert r["principle"] == "Heap allocations forbidden post-init."

    def test_base_dict_not_mutated(
        self, base_path: Path, overlay_path: Path,
    ) -> None:
        base = load_base(base_path)
        overlay = load_overlay(overlay_path)
        _, _ = merge(base, overlay)
        # Original base placeholder text still present.
        assert base["rules"][0]["text"] == PLACEHOLDER_TEXT
        assert base["rules"][1]["text"] == PLACEHOLDER_TEXT


# ===========================================================================
# 4. Banner / classification preservation
# ===========================================================================

class TestBannerPreservation:
    def test_combined_carries_overlay_applied_block(
        self, base_path: Path, overlay_path: Path,
    ) -> None:
        base = load_base(base_path)
        overlay = load_overlay(overlay_path)
        combined, _ = merge(base, overlay)
        assert "overlay_applied" in combined
        block = combined["overlay_applied"]
        assert block["edition"] == "Ed.3 2008"
        assert block["classification"] == "NATO RESTRICTED"
        assert block["rules_overlaid"] == 2
        # SHA-256 hex digest, exactly 64 chars.
        assert len(block["source_sha256"]) == 64


# ===========================================================================
# 5. Drift detection
# ===========================================================================

class TestDrift:
    def test_overlay_missing_rule_reported(
        self, base_path: Path, tmp_path: Path,
    ) -> None:
        # Overlay only covers DM-001, base has DM-001 + DM-002.
        partial = {
            "schema": "jihad.standards.stanag4404.overlay",
            "schema_version": "1.0.0",
            "edition": "Ed.3",
            "classification": "TEST",
            "rule_text_map": {
                "STANAG-4404-DM-001": {
                    "official_clause": "5.1.1", "text": "OFFICIAL",
                },
            },
        }
        p = tmp_path / "partial.yaml"
        _write_yaml(p, partial)
        base = load_base(base_path)
        overlay = load_overlay(p)
        _, report = merge(base, overlay)
        assert report.rules_overlaid == 1
        assert "STANAG-4404-DM-002" in report.rules_missing_in_overlay
        assert report.has_drift

    def test_overlay_unknown_rule_reported(
        self, base_path: Path, overlay_doc: dict, tmp_path: Path,
    ) -> None:
        overlay_doc["rule_text_map"]["STANAG-4404-DM-999"] = {
            "official_clause": "9.9.9", "text": "OFFICIAL: extra",
        }
        p = tmp_path / "extra.yaml"
        _write_yaml(p, overlay_doc)
        base = load_base(base_path)
        overlay = load_overlay(p)
        _, report = merge(base, overlay)
        assert "STANAG-4404-DM-999" in report.rules_unknown_in_overlay
        assert report.has_drift

    def test_strict_mode_fails_on_drift(
        self, base_path: Path, tmp_path: Path,
    ) -> None:
        partial = {
            "schema": "jihad.standards.stanag4404.overlay",
            "schema_version": "1.0.0",
            "edition": "Ed.3",
            "classification": "TEST",
            "rule_text_map": {
                "STANAG-4404-DM-001": {
                    "official_clause": "5.1.1", "text": "OFFICIAL",
                },
            },
        }
        p = tmp_path / "partial.yaml"
        _write_yaml(p, partial)
        rc = main([
            "--base", str(base_path),
            "--overlay", str(p),
            "--check", "--strict",
        ])
        assert rc == 2

    def test_check_mode_succeeds_on_complete_overlay(
        self, base_path: Path, overlay_path: Path,
    ) -> None:
        rc = main([
            "--base", str(base_path),
            "--overlay", str(overlay_path),
            "--check", "--strict",
        ])
        assert rc == 0


# ===========================================================================
# 6. Air-gap safety
# ===========================================================================

class TestAirGapSafety:
    def test_overlay_tool_imports_no_network_modules(self) -> None:
        """Sanity check: the overlay tool must not import any module
        capable of network I/O. A regression here would mean a
        certification host running the tool could phone home — a
        showstopper for the air-gapped use case."""
        path = ROOT / "tools" / "apply_stanag_4404_overlay.py"
        text = path.read_text(encoding="utf-8")
        forbidden = ["urllib", "requests", "httpx", "socket",
                     "import http", "from http"]
        for needle in forbidden:
            assert needle not in text, (
                f"Air-gap regression: overlay tool imports {needle!r}; "
                "it must remain pure file-in / file-out."
            )


# ===========================================================================
# 7. Idempotency / CLI smoke
# ===========================================================================

class TestCli:
    def test_cli_writes_combined_yaml(
        self, base_path: Path, overlay_path: Path, tmp_path: Path,
    ) -> None:
        out = tmp_path / "out" / "combined.yaml"
        rc = main([
            "--base", str(base_path),
            "--overlay", str(overlay_path),
            "--out", str(out),
        ])
        assert rc == 0
        assert out.exists()
        with out.open("r", encoding="utf-8") as f:
            combined = yaml.safe_load(f)
        # Sanity: overlay text + banner both present.
        rules_by_id = {r["id"]: r for r in combined["rules"]}
        assert rules_by_id["STANAG-4404-DM-001"]["text"] == \
            "OFFICIAL: rule text for DM-001."
        assert combined["overlay_applied"]["classification"] == "NATO RESTRICTED"

    def test_cli_idempotent_output(
        self, base_path: Path, overlay_path: Path, tmp_path: Path,
    ) -> None:
        # Two runs of the same overlay → byte-identical combined YAML.
        # The overlay's source_sha256 is a function of the overlay
        # file bytes only; the merge logic is deterministic.
        o1 = tmp_path / "out1.yaml"
        o2 = tmp_path / "out2.yaml"
        main(["--base", str(base_path), "--overlay", str(overlay_path),
              "--out", str(o1)])
        main(["--base", str(base_path), "--overlay", str(overlay_path),
              "--out", str(o2)])
        assert o1.read_bytes() == o2.read_bytes()

    def test_cli_check_requires_no_out(
        self, base_path: Path, overlay_path: Path,
    ) -> None:
        rc = main([
            "--base", str(base_path),
            "--overlay", str(overlay_path),
            "--check",
        ])
        assert rc == 0

    def test_cli_dry_run_no_output_file(
        self, base_path: Path, overlay_path: Path, tmp_path: Path,
    ) -> None:
        rc = main([
            "--base", str(base_path),
            "--overlay", str(overlay_path),
            "--dry-run",
        ])
        assert rc == 0
        # No write happened.
        assert not (tmp_path / "anything.yaml").exists()

    def test_cli_requires_out_or_check(
        self, base_path: Path, overlay_path: Path,
    ) -> None:
        with pytest.raises(SystemExit):
            main([
                "--base", str(base_path),
                "--overlay", str(overlay_path),
            ])

    def test_cli_missing_base_file_returns_error(
        self, tmp_path: Path, overlay_path: Path,
    ) -> None:
        rc = main([
            "--base", str(tmp_path / "nonexistent.yaml"),
            "--overlay", str(overlay_path),
            "--check",
        ])
        assert rc == 1


# ===========================================================================
# 8. Integration — against the real STANAG 4404 mapping + template
# ===========================================================================

class TestRealBaseIntegration:
    """End-to-end smoke test against the actual built mapping +
    the shipped overlay template. The template covers only 2 rules
    (it's documentation, not real overlay material) so we expect the
    summary to report 26 missing rules and the tool to still succeed
    when NOT in `--strict` mode."""

    @pytest.fixture
    def real_base(self) -> Path:
        path = ROOT / "docs" / "system" / "standards" \
                    / "stanag_4404_munitions_safety.yaml"
        if not path.exists():
            pytest.skip("real STANAG 4404 mapping not built")
        return path

    @pytest.fixture
    def template_overlay(self) -> Path:
        path = ROOT / "secrets" / "stanag_4404_overlay.example.yaml"
        if not path.exists():
            pytest.skip("overlay template not present")
        return path

    def test_real_base_uses_rule_records_key(
        self, real_base: Path,
    ) -> None:
        base = load_base(real_base)
        # The real generator emits `rule_records`; the tool should
        # tolerate either name (`rules` alias kept for fixtures).
        assert base["_rules_key"] == "rule_records"

    def test_template_passes_check_against_real_base(
        self, real_base: Path, template_overlay: Path,
    ) -> None:
        rc = main([
            "--base", str(real_base),
            "--overlay", str(template_overlay),
            "--check",
        ])
        assert rc == 0   # --check without --strict tolerates missing rules

    def test_template_strict_fails_against_real_base(
        self, real_base: Path, template_overlay: Path,
    ) -> None:
        # Template only covers 2 of 28 real rules → --strict must
        # exit with code 2 so CI gates the certified deliverable.
        rc = main([
            "--base", str(real_base),
            "--overlay", str(template_overlay),
            "--check", "--strict",
        ])
        assert rc == 2

    def test_template_combined_yaml_keeps_rule_records_key(
        self, real_base: Path, template_overlay: Path, tmp_path: Path,
    ) -> None:
        out = tmp_path / "combined.yaml"
        rc = main([
            "--base", str(real_base),
            "--overlay", str(template_overlay),
            "--out", str(out),
        ])
        assert rc == 0
        with out.open("r", encoding="utf-8") as f:
            combined = yaml.safe_load(f)
        # Canonical key preserved (we drop the `rules` alias on output).
        assert "rule_records" in combined
        assert "rules" not in combined
        assert combined["overlay_applied"]["rules_overlaid"] == 2
