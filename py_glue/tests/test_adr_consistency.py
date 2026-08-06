"""R7.0.2 — Architecture Decision Records consistency gate.

Each ADR in `docs/system/adr/R7-NNN-<slug>.md` must follow the
Michael Nygard format with a fixed section structure. This test
suite enforces:

  1. **File naming** — `R7-NNN-<kebab-slug>.md`, NNN zero-padded.
  2. **Section structure** — every ADR carries the 9 canonical
     top-level headings in order (Title, Status, Context, Options
     Considered, Decision, Rationale, Consequences, Implementation,
     Cross-references, Signature).
  3. **Status enum** — `## Status` line carries one of
     `PROPOSED | ACCEPTED | SUPERSEDED | DEPRECATED`.
  4. **Supersession integrity** — every R7-NNN reference in an ADR status
     block resolves to an ADR on disk.
  5. **Signature block** — the §Signature block lists the two
     canonical roles (GNC technical lead + DAL-B reviewer).
  6. **README inventory matches files** — README §1 inventory table
     lists every ADR file present (and no extras).

Companion to `test_authority_separation_evidence.py` and the rest of the
drift-gate family.

@req SR-DOC-ADR-001
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
ADR_DIR = REPO_ROOT / "docs" / "system" / "adr"
README = ADR_DIR / "README.md"

VALID_STATUSES = {"PROPOSED", "ACCEPTED", "SUPERSEDED", "DEPRECATED"}

# The 9 canonical top-level headings every ADR must carry, in order.
REQUIRED_SECTIONS = (
    "## Status",
    "## Context",
    "## Options Considered",
    "## Decision",
    "## Rationale",
    "## Consequences",
    "## Implementation",
    "## Cross-references",
    "## Signature",
)

REQUIRED_SIGNATURE_ROLES = (
    "GNC technical lead",
    "DAL-B reviewer",
)


# ---------------------------------------------------------------------------
# Discovery helpers
# ---------------------------------------------------------------------------
def _adr_files() -> list[Path]:
    """Every R7-NNN-<slug>.md ADR file under docs/system/adr/."""
    return sorted(
        p for p in ADR_DIR.glob("R7-*.md")
        if p.is_file() and p.name != "README.md"
    )


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Directory-level invariants
# ---------------------------------------------------------------------------
def test_adr_dir_exists() -> None:
    assert ADR_DIR.is_dir(), (
        f"ADR directory missing at {ADR_DIR}. Did the J-R7.0.2 commit drop "
        "the docs/system/adr/ tree?"
    )


def test_readme_exists() -> None:
    assert README.is_file(), f"ADR index README missing at {README}"


def test_required_adrs_present() -> None:
    """The historical decisions and their current superseder must exist."""
    files = _adr_files()
    expected_ids = {"R7-001", "R7-002", "R7-003", "R7-004", "R7-005"}
    found_ids = {f.stem.split("-", 2)[0] + "-" + f.stem.split("-", 2)[1] for f in files}
    missing = expected_ids - found_ids
    assert not missing, (
        f"R7.0.2 declares these ADRs as required but they are missing: "
        f"{sorted(missing)}"
    )


# ---------------------------------------------------------------------------
# File naming
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("path", _adr_files())
def test_adr_filename_matches_convention(path: Path) -> None:
    """File name must match R7-NNN-<kebab-slug>.md."""
    pattern = re.compile(r"^R7-\d{3}-[a-z][a-z0-9\-]*\.md$")
    assert pattern.match(path.name), (
        f"ADR filename {path.name!r} violates the `R7-NNN-<kebab-slug>.md` "
        "convention (lowercase slug, hyphens only, zero-padded NNN)"
    )


# ---------------------------------------------------------------------------
# Per-ADR section structure + content
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("path", _adr_files())
def test_adr_has_title_heading(path: Path) -> None:
    """`# ADR R7-NNN — <Title>` line must be the first non-blank line."""
    text = _read(path)
    first_line = next(
        (line for line in text.splitlines() if line.strip()), ""
    )
    pattern = re.compile(r"^# ADR R7-\d{3} — .+$")
    assert pattern.match(first_line), (
        f"{path.name} first heading {first_line!r} must match "
        "`# ADR R7-NNN — <Title>`"
    )


@pytest.mark.parametrize("path", _adr_files())
def test_adr_carries_all_sections_in_order(path: Path) -> None:
    """The 9 required top-level headings must appear in order."""
    text = _read(path)
    positions = []
    for section in REQUIRED_SECTIONS:
        # Use anchored search to disambiguate "## Status" from sub-headings.
        m = re.search(r"^" + re.escape(section) + r"\b", text, flags=re.MULTILINE)
        if m is None:
            pytest.fail(
                f"{path.name} missing required section {section!r}. "
                "Refer to docs/system/adr/README.md §2.2 for the layout."
            )
        positions.append((section, m.start()))

    # Order check.
    for (a, pa), (b, pb) in zip(positions, positions[1:]):
        assert pa < pb, (
            f"{path.name} has section {b!r} appearing BEFORE {a!r}; "
            "the canonical order is enforced in README §2.2"
        )


@pytest.mark.parametrize("path", _adr_files())
def test_adr_status_value_in_enum(path: Path) -> None:
    """`## Status` block must contain one of the four allowed values."""
    text = _read(path)
    m = re.search(r"^## Status\s*\n(.*?)(?=^## )", text, flags=re.MULTILINE | re.DOTALL)
    assert m is not None, f"{path.name} `## Status` block could not be parsed"
    block = m.group(1)
    found = [s for s in VALID_STATUSES if re.search(rf"\b{s}\b", block)]
    assert found, (
        f"{path.name} `## Status` block does not contain any of the allowed "
        f"values {sorted(VALID_STATUSES)}; block was {block.strip()!r}"
    )


@pytest.mark.parametrize("path", _adr_files())
def test_adr_signature_block_lists_both_roles(path: Path) -> None:
    """Signature table must reference both canonical roles."""
    text = _read(path)
    m = re.search(r"^## Signature(.*)\Z", text, flags=re.MULTILINE | re.DOTALL)
    assert m is not None, f"{path.name} `## Signature` section missing"
    block = m.group(1)
    for role in REQUIRED_SIGNATURE_ROLES:
        assert role in block, (
            f"{path.name} `## Signature` block missing required role {role!r}"
        )


# ---------------------------------------------------------------------------
# Supersession integrity
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("path", _adr_files())
def test_adr_status_references_resolve(path: Path) -> None:
    """Every R7-NNN identifier in a status block resolves on disk."""
    text = _read(path)
    status_match = re.search(
        r"^## Status\s*\n(.*?)(?=^## )", text, flags=re.MULTILINE | re.DOTALL
    )
    assert status_match is not None
    referenced = set(re.findall(r"\bR7-\d{3}\b", status_match.group(1)))
    own_id = path.name[:6]
    referenced.discard(own_id)
    valid = {candidate.name[:6] for candidate in _adr_files()}
    bad = referenced - valid
    assert not bad, (
        f"{path.name} status references missing ADR(s): {sorted(bad)}. "
        f"On-disk ADR ids: {sorted(valid)}."
    )


# ---------------------------------------------------------------------------
# README ↔ filesystem consistency
# ---------------------------------------------------------------------------
def test_readme_inventory_matches_filesystem() -> None:
    """README §1 must list exactly the ADR files on disk (no extras / no gaps)."""
    text = _read(README)
    # Inventory table rows start with "| **R7-NNN** | …"
    inventory_ids = set(re.findall(r"\|\s*\*\*(R7-\d{3})\*\*\s*\|", text))
    fs_ids = {p.stem.split("-", 2)[0] + "-" + p.stem.split("-", 2)[1] for p in _adr_files()}

    missing_from_readme = fs_ids - inventory_ids
    extra_in_readme = inventory_ids - fs_ids
    assert not missing_from_readme, (
        f"README §1 inventory does not list these on-disk ADRs: "
        f"{sorted(missing_from_readme)}. Add a row in the inventory table."
    )
    assert not extra_in_readme, (
        f"README §1 inventory lists ADRs that don't exist on disk: "
        f"{sorted(extra_in_readme)}. Either add the file or remove the row."
    )


# ---------------------------------------------------------------------------
# Status discipline — accepted ADRs are append-only
# ---------------------------------------------------------------------------
def test_accepted_adrs_do_not_carry_todo_markers() -> None:
    """An ACCEPTED ADR with `TODO` / `FIXME` / `XXX` in the body is suspect.

    The whole point of ACCEPTED is "the decision is final". Open
    questions belong in a follow-up PROPOSED ADR, not in the
    binding one.
    """
    suspect = []
    for path in _adr_files():
        text = _read(path)
        status_match = re.search(
            r"^## Status\s*\n(.*?)(?=^## )", text, flags=re.MULTILINE | re.DOTALL
        )
        if not status_match or "ACCEPTED" not in status_match.group(1):
            continue
        # Body markers indicating undecided state.
        for marker in ("TODO", "FIXME", "XXX"):
            if re.search(rf"\b{marker}\b", text):
                suspect.append((path.name, marker))
                break
    assert not suspect, (
        "ACCEPTED ADRs must not carry TODO/FIXME/XXX markers (the "
        "decision is final). Either reclassify to PROPOSED or move "
        "the open question to a follow-up ADR. Suspects: "
        f"{suspect}"
    )
