"""Freshness gate for ``docs/system/COMMAND_VERIFICATION.md`` (SR-CMD-DOC-001).

The doc is the DAL-B design artifact that J-R5.12.13's independent
reviewer consumes (per SAE ARP4754A §5.4). If a future session
silently removes a section, this gate fails — preventing the doc
from rotting into vaporware while the codebase evolves.

@req SR-CMD-DOC-001
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

DOC_PATH = (
    Path(__file__).resolve().parents[2] / "docs" / "system" / "COMMAND_VERIFICATION.md"
)


# ---------------------------------------------------------------------------
# Fixture
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def doc_text() -> str:
    assert DOC_PATH.exists(), f"missing R5.12 design doc: {DOC_PATH}"
    text = DOC_PATH.read_text(encoding="utf-8")
    # Sanity floor: a stub doc < 1 KB is almost certainly a vaporware
    # placeholder. The actual doc is ~13 KB; we leave a generous margin
    # so a half-rewrite during a future session still fails meaningfully.
    assert len(text) > 5_000, f"doc shrunk suspiciously: {len(text)} bytes"
    return text


# ---------------------------------------------------------------------------
# Section coverage — the 13 numbered sections promised in SR-CMD-DOC-001
# ---------------------------------------------------------------------------


EXPECTED_SECTIONS = [
    (1,  r"Why a State Machine"),
    (2,  r"State Machine"),
    (3,  r"Timeouts"),
    (4,  r"Wire Format"),
    (5,  r"REST Surface"),
    (6,  r"Audit Chain"),
    (7,  r"UI Integration"),
    (8,  r"FC Stub"),
    (9,  r"E2E Verification"),
    (10, r"RBAC"),
    (11, r"Standards Provenance"),
    (12, r"Open Work"),
    (13, r"Cross-References"),
]


@pytest.mark.parametrize("number, title_fragment", EXPECTED_SECTIONS)
def test_section_present(doc_text: str, number: int, title_fragment: str) -> None:
    """Every numbered section must exist as a level-2 heading."""
    pattern = rf"^##\s+{number}\.\s+.*{title_fragment}"
    assert re.search(pattern, doc_text, re.MULTILINE), (
        f"section {number} ({title_fragment!r}) missing from "
        f"COMMAND_VERIFICATION.md"
    )


# ---------------------------------------------------------------------------
# Technical content the reviewer needs verbatim — names that the C++
# header + REST surface use must appear literally so a `Ctrl+F` for them
# from the source code lands on the doc.
# ---------------------------------------------------------------------------


REQUIRED_STAGE_NAMES = [
    "Loaded",
    "Uplinked",
    "AckedByFc",
    "Executing",
    "Completed",
    "Timeout",
    "Nack",
    "Rejected",
    "Failed",
]


@pytest.mark.parametrize("stage", REQUIRED_STAGE_NAMES)
def test_stage_name_appears(doc_text: str, stage: str) -> None:
    """Each of the 9 `CommandStage` enum names must appear verbatim."""
    assert stage in doc_text, f"stage name {stage!r} missing from doc"


REQUIRED_ENDPOINTS = [
    "/api/commands",
    "/uplink",
    "/ack",
    "/executing",
    "/completed",
    "/timeout",
    "/nack",
    "/rejected",
    "/failed",
]


@pytest.mark.parametrize("ep", REQUIRED_ENDPOINTS)
def test_endpoint_documented(doc_text: str, ep: str) -> None:
    assert ep in doc_text, f"REST endpoint {ep!r} missing from doc"


REQUIRED_PROVENANCE = [
    "ECSS",           # PUS-1
    "PUS-1",
    "DO-178C",
    "MIL-STD-882E",
    "ARP4754A",
    "cFS",            # NASA Core Flight System
    "Yamcs",
]


@pytest.mark.parametrize("standard", REQUIRED_PROVENANCE)
def test_standards_provenance_cited(doc_text: str, standard: str) -> None:
    """Every standard the SR-CMD-DOC-001 enumerates must be cited."""
    assert standard in doc_text, f"standards citation {standard!r} missing"


# ---------------------------------------------------------------------------
# Cross-reference invariants — the doc must point at real files in the
# repo, not at hypothetical paths.
# ---------------------------------------------------------------------------


REQUIRED_FILE_REFERENCES = [
    "core_cpp/include/jihad/command/command_verifier.hpp",
    "py_glue/m13_py/server/command_verifier.py",
    "web/src/api/commands.ts",
    "web/src/views/GcsCommandView.vue",
    "web/e2e/command_verifier.spec.ts",
    "embedded/fc_stub/",
    "py_glue/m13_py/server/audit.py",
]


@pytest.mark.parametrize("rel_path", REQUIRED_FILE_REFERENCES)
def test_cross_reference_exists_on_disk(doc_text: str, rel_path: str) -> None:
    """Every file the doc cites must actually exist in the repo."""
    assert rel_path in doc_text, f"doc does not cite {rel_path!r}"
    fs_path = DOC_PATH.resolve().parents[2] / rel_path
    assert fs_path.exists(), (
        f"doc cites {rel_path!r} but the file is missing from the repo"
    )


# ---------------------------------------------------------------------------
# Default-timeout invariants — these numbers anchor the doc to the
# C++ header. If the header bumps a default and the doc doesn't follow,
# the reviewer would be misled.
# ---------------------------------------------------------------------------


def test_timeout_defaults_match_header(doc_text: str) -> None:
    """Defaults stated in §3 must match `command_verifier.hpp`."""
    # Cross-check against the canonical C++ header. We don't import
    # the binding to keep this test runnable without a built shared
    # object; instead we grep the header directly.
    header = (
        DOC_PATH.resolve().parents[2]
        / "core_cpp" / "include" / "jihad" / "command" / "command_verifier.hpp"
    )
    assert header.exists(), f"missing header: {header}"
    htxt = header.read_text(encoding="utf-8")

    for field, default_ms in (
        ("uplink_to_ack_ms",     500),
        ("ack_to_executing_ms",  1000),
        ("executing_to_done_ms", 30000),
    ):
        # Header line e.g. `std::int64_t uplink_to_ack_ms = 500;`
        m = re.search(rf"{field}\s*=\s*(\d+)", htxt)
        assert m, f"could not find default for {field} in header"
        assert int(m.group(1)) == default_ms, (
            f"header default for {field}={m.group(1)} disagrees with "
            f"freshness-test expectation {default_ms} — update both"
        )
        # And the doc must state the same number.
        assert str(default_ms) in doc_text, (
            f"doc does not mention default {default_ms} for {field!r}"
        )
