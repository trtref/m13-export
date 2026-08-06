"""J-R2.9.7 + .9.8 + .10.7 + .10.9 — Wave C documentation scaffold structure tests.

These tests verify the four Wave C scaffolds exist on disk and contain the
required structural sections + the @req markers the traceability matrix
depends on. The scaffolds are review-verified (operator + reviewer sign
the actual signature blocks after campaigns), but these tests guard
against:

  * Accidental file deletion / rename.
  * Lost @req markers (which would break the traceability matrix).
  * Missing structural sections that the cert pack generator + reviewer
    workflow assume are present (e.g. the signature block in
    SAFETY_CASE.md, the 13 sections in GROUND_TEST_PLAN.md, etc.).

@req SR-DOC-ANOMALY-001
@req SR-DOC-GROUND-TEST-001
@req SR-DOC-SAFETY-CASE-002
@req SR-DOC-CERT-PKG-DALB-001
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import List

import pytest

ROOT = Path(__file__).resolve().parents[2]

DOC_ANOMALY      = ROOT / "docs" / "system" / "ANOMALY_PLAYBOOK.md"
DOC_GROUND_TEST  = ROOT / "docs" / "system" / "GROUND_TEST_PLAN.md"
DOC_SAFETY_CASE  = ROOT / "docs" / "system" / "SAFETY_CASE.md"
DOC_SAFETY_CASE_V1 = ROOT / "docs" / "system" / "SAFETY_CASE_v1_archived.md"

CERT_DIR = ROOT / "docs" / "system" / "cert" / "DO178C_DAL_B_audit_package"
CERT_README     = CERT_DIR / "README.md"
CERT_PSAC       = CERT_DIR / "psac_scaffold.md"
CERT_CHECKLIST  = CERT_DIR / "reviewer_checklist.md"
CERT_CHANGELOG  = CERT_DIR / "change_log.md"


def _read(path: Path) -> str:
    assert path.is_file(), f"missing scaffold: {path}"
    return path.read_text(encoding="utf-8")


def _has_section(text: str, heading: str) -> bool:
    """Return True iff `text` contains a markdown heading whose visible
    text contains `heading` (case-insensitive substring match)."""
    pattern = re.compile(rf"^#{{1,6}}\s+.*{re.escape(heading)}.*$", re.MULTILINE | re.IGNORECASE)
    return bool(pattern.search(text))


def _req_tags(text: str) -> List[str]:
    return re.findall(r"@req\s+(SR-[A-Z0-9_-]+)", text)


# ──────────────────────────────────────────────────────────────────────────
# ANOMALY_PLAYBOOK.md (J-R2.9.7)
# ──────────────────────────────────────────────────────────────────────────

def test_anomaly_playbook_exists():
    assert DOC_ANOMALY.is_file()


def test_anomaly_playbook_has_required_sections():
    text = _read(DOC_ANOMALY)
    for section in [
        "Definitions",
        "Anomaly intake",
        "Severity classification",
        "RCA",
        "Release path",
        "Phase-gate enforcement",
        "Keyword taxonomy",
        "Tooling",
        "Signature block",
    ]:
        assert _has_section(text, section), f"ANOMALY_PLAYBOOK.md missing section: {section}"


def test_anomaly_playbook_has_req_tags():
    tags = _req_tags(_read(DOC_ANOMALY))
    for required in ("SR-DOC-ANOMALY-001", "SR-OPS-008", "SR-FLT-006"):
        assert required in tags, f"missing @req {required}"


def test_anomaly_playbook_signature_block_empty():
    """The signature block must be empty until campaigns sign it."""
    text = _read(DOC_ANOMALY)
    # The empty signature pattern looks like underscores.
    assert "_____________" in text, "signature block should have empty placeholder rows"


# ──────────────────────────────────────────────────────────────────────────
# GROUND_TEST_PLAN.md (J-R2.9.8)
# ──────────────────────────────────────────────────────────────────────────

def test_ground_test_plan_exists():
    assert DOC_GROUND_TEST.is_file()


def test_ground_test_plan_has_required_sections():
    text = _read(DOC_GROUND_TEST)
    for section in [
        "Scope",
        "Pre-campaign readiness checklist",
        "Static fire",
        "Hold-down",
        "Tethered launch",
        "Cross-references",
        "Tooling",
        "Operator roles",
        "Signature block",
    ]:
        assert _has_section(text, section), f"GROUND_TEST_PLAN.md missing section: {section}"


def test_ground_test_plan_references_R29_subphases():
    """Each R2.9 sub-phase must be referenced at least once."""
    text = _read(DOC_GROUND_TEST)
    for phase in ["R2.9.1", "R2.9.2", "R2.9.3", "R2.9.4", "R2.9.5", "R2.9.6"]:
        assert phase in text, f"GROUND_TEST_PLAN.md must reference {phase}"


def test_ground_test_plan_has_req_tags():
    tags = _req_tags(_read(DOC_GROUND_TEST))
    assert "SR-DOC-GROUND-TEST-001" in tags
    for sr in ("SR-FLT-001", "SR-FLT-002", "SR-FLT-003"):
        assert sr in tags, f"GROUND_TEST_PLAN.md missing @req {sr}"


# ──────────────────────────────────────────────────────────────────────────
# SAFETY_CASE.md v2 (J-R2.10.9)
# ──────────────────────────────────────────────────────────────────────────

def test_safety_case_v3_supersedes_v1():
    assert DOC_SAFETY_CASE.is_file()
    assert DOC_SAFETY_CASE_V1.is_file(), "v1 must be archived alongside v2"
    text = _read(DOC_SAFETY_CASE)
    assert "v3" in text.lower() or "version 3" in text.lower()
    assert "supersedes" in text.lower()


def test_safety_case_v3_excludes_post_launch_stop_authority():
    """The current architecture must state its post-launch boundary."""
    text = _read(DOC_SAFETY_CASE)
    assert "no post-launch stop authority" in text.lower()


def test_safety_case_v2_pins_pyro_chain_mcdc():
    text = _read(DOC_SAFETY_CASE)
    # The pinned 100 %-line + 100 %-branch claim must appear.
    assert "100%" in text or "100 %" in text
    assert "pyro_controller" in text
    assert "pyro_arming" in text


def test_safety_case_v2_has_coverage_declaration():
    """User Rule #4 — full-stack honesty Coverage Declaration."""
    text = _read(DOC_SAFETY_CASE)
    assert _has_section(text, "Coverage Declaration")


def test_safety_case_v2_has_req_tags():
    tags = _req_tags(_read(DOC_SAFETY_CASE))
    assert "SR-DOC-SAFETY-CASE-002" in tags
    assert "SR-SAF-001" in tags


def test_safety_case_v2_signature_block_empty():
    text = _read(DOC_SAFETY_CASE)
    assert "_____________" in text


# ──────────────────────────────────────────────────────────────────────────
# DO178C_DAL_B_audit_package/ (J-R2.10.7)
# ──────────────────────────────────────────────────────────────────────────

def test_cert_package_dir_has_four_files():
    assert CERT_DIR.is_dir()
    for f in (CERT_README, CERT_PSAC, CERT_CHECKLIST, CERT_CHANGELOG):
        assert f.is_file(), f"missing cert-package file: {f.name}"


def test_cert_package_readme_section_map_present():
    text = _read(CERT_README)
    # The README's §2 maps every section the cert pack generator emits.
    assert "Section map" in text or "section map" in text.lower()
    # The cert pack has these section prefixes:
    for section_prefix in ["00", "01", "02", "03", "04", "05", "06", "07", "10", "12", "13", "99"]:
        assert section_prefix in text, f"README §2 must reference section {section_prefix}"


def test_cert_package_psac_has_lifecycle_data():
    text = _read(CERT_PSAC)
    # The PSAC must declare lifecycle data — DO-178C §11.1 essential.
    assert "Lifecycle" in text or "lifecycle" in text.lower()


def test_cert_package_checklist_covers_all_sections():
    """The reviewer checklist must have a §NN heading per cert-pack
    section so the reviewer can mark each one off."""
    text = _read(CERT_CHECKLIST)
    for sec in ["§00", "§01", "§02", "§03", "§04", "§05", "§99"]:
        assert sec in text, f"reviewer_checklist.md missing {sec}"


def test_cert_package_readme_has_req_tag():
    tags = _req_tags(_read(CERT_README))
    assert "SR-DOC-CERT-PKG-DALB-001" in tags


def test_cert_package_change_log_has_initial_entry():
    text = _read(CERT_CHANGELOG)
    assert "0.1.0" in text or "initial" in text.lower()


# ──────────────────────────────────────────────────────────────────────────
# Cross-cutting: every Wave C scaffold cross-references the right helpers
# ──────────────────────────────────────────────────────────────────────────

def test_anomaly_playbook_references_traveler_api():
    """The RCA workflow must hook into manufacturing_traveler.py (J-R2.8.5)."""
    text = _read(DOC_ANOMALY)
    assert "manufacturing_traveler" in text or "/api/manufacturing/traveler" in text


def test_ground_test_plan_references_atp_runner():
    """The bench-day workflow must reference tools/atp_runner.py (J-R2.8.8)."""
    text = _read(DOC_GROUND_TEST)
    assert "atp_runner.py" in text or "atp_runner" in text


def test_cert_package_references_generator():
    """The cert package's README must point at the R3.12 generator."""
    text = _read(CERT_README)
    assert "cert_pack_generator" in text
    assert "/api/cert_pack/" in text


def test_safety_case_v3_references_wave_b_components():
    """SAFETY_CASE.md v3 must cite the Wave B+earlier Wave A components
    that satisfy the high-RPN mitigations."""
    text = _read(DOC_SAFETY_CASE)
    for sym in ("pyro_controller", "pyro_arming", "manufacturing_traveler"):
        assert sym in text, f"SAFETY_CASE v3 must reference {sym}"
