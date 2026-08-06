"""Tests for AGENTS.md Rule #8 — board.yaml profile field (R7.4.1).

@req SR-BOARD-PROFILE-001
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
BOARDS_DIR = REPO_ROOT / "embedded" / "boards"
VALIDATOR = REPO_ROOT / "tools" / "board_manifest_validator.py"

VALID_PROFILES = {"mcu", "linux", "accelerated"}

EXPECTED_BOARDS = [
    "badr3-h753",
    "micoair-h743",
    "pixhawk-6x",
]


def _load_board(board_id: str) -> dict:
    path = BOARDS_DIR / board_id / "board.yaml"
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _all_board_dirs() -> list[Path]:
    return sorted(
        d for d in BOARDS_DIR.iterdir()
        if d.is_dir()
        and not d.name.startswith("_")
        and (d / "board.yaml").is_file()
    )


# ── 1. Every board.yaml has the profile key ──────────────────────────

def test_all_boards_have_profile_field():
    for board_dir in _all_board_dirs():
        manifest = _load_board(board_dir.name)
        assert "profile" in manifest, (
            f"{board_dir.name}/board.yaml is missing 'profile' field"
        )


# ── 2. All current boards are mcu (STM32H7-based) ───────────────────

@pytest.mark.parametrize("board_id", EXPECTED_BOARDS)
def test_all_current_boards_are_mcu(board_id: str):
    manifest = _load_board(board_id)
    assert manifest["profile"] == "mcu"


# ── 3. Profile value is in the valid set ─────────────────────────────

@pytest.mark.parametrize("board_id", EXPECTED_BOARDS)
def test_profile_is_valid_value(board_id: str):
    manifest = _load_board(board_id)
    assert manifest["profile"] in VALID_PROFILES, (
        f"{board_id} profile '{manifest['profile']}' not in {VALID_PROFILES}"
    )


# ── 4. Validator passes on all current boards ────────────────────────

def test_validator_passes_on_current_boards():
    result = subprocess.run(
        [sys.executable, str(VALIDATOR), "--all", "-v"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
    )
    assert result.returncode == 0, (
        f"Validator failed:\nstdout: {result.stdout}\nstderr: {result.stderr}"
    )


# ── 5. Profile field parses correctly from YAML ──────────────────────

@pytest.mark.parametrize("board_id", EXPECTED_BOARDS)
def test_profile_field_position(board_id: str):
    path = BOARDS_DIR / board_id / "board.yaml"
    raw = path.read_text(encoding="utf-8")
    manifest = yaml.safe_load(raw)
    assert isinstance(manifest["profile"], str)
    assert manifest["profile"] == manifest["profile"].strip()


# ── 6. Board directory set matches EXPECTED_BOARDS ───────────────────

def test_board_count_matches_expected():
    boards = _all_board_dirs()
    assert len(boards) == len(EXPECTED_BOARDS), (
        f"Expected {len(EXPECTED_BOARDS)} boards, found {len(boards)}: "
        f"{[d.name for d in boards]}"
    )
    assert sorted(d.name for d in boards) == sorted(EXPECTED_BOARDS)
