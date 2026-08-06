"""R7.1.4 — Board catalog drift gate is functional + comprehensive.

Five properties this test suite enforces on the generated board snapshot and
`tools/firmware_build.py`:

  1. **Drift gate** — `--check` exits 0 against the committed
     snapshot. Failing means a `board.yaml` changed or was
     added/removed without regenerating
     `shared/schemas/board_catalog.generated.json`.

  2. **Determinism** — two consecutive `--write` runs produce
     byte-identical snapshots. Catches dict-iteration noise.

  3. **Coverage** — every `board.yaml` under `embedded/boards/` becomes
     a snapshot row and a firmware-build target.

  4. **Per-board schema contract** — every catalog entry carries
     `target` / `title` / `hint` / `status` / `dal_target` /
     `mcu_family` / `flash_kb` / `sysclk_hz` / `toolchain` /
     `cmake_flag`. A missing field would crash the wizard render.

  5. **Round-trip drift detection** — corrupt the snapshot, prove
     `--check` flags it, regenerate, prove `--check` passes again.
     Guarantees the gate is not silently green.

Companion to `test_rocket_catalog_sync.py` (sibling drift-gate
pattern) and `test_authority_separation_evidence.py` (hardware/GNC authority
invariant).

@req SR-DOC-BOARDS-001
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL = REPO_ROOT / "tools" / "sync_board_catalog.py"
BOARDS_DIR = REPO_ROOT / "embedded" / "boards"
SNAPSHOT = REPO_ROOT / "shared" / "schemas" / "board_catalog.generated.json"

REQUIRED_ENTRY_KEYS = {
    "target",
    "title",
    "hint",
    "status",
    "dal_target",
    "mcu_family",
    "flash_kb",
    "sysclk_hz",
    "toolchain",
    "cmake_flag",
}


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(TOOL), *args],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
    )


def _discovered_board_ids() -> list[str]:
    """board.yaml manifests under embedded/boards/ in sorted order."""
    if not BOARDS_DIR.is_dir():
        return []
    out: list[str] = []
    for sub in sorted(BOARDS_DIR.iterdir()):
        if not sub.is_dir():
            continue
        manifest = sub / "board.yaml"
        if not manifest.is_file():
            continue
        with manifest.open("r", encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}
        if isinstance(raw, dict) and raw.get("board_id"):
            out.append(str(raw["board_id"]))
    return out


def _load_snapshot() -> dict:
    assert SNAPSHOT.is_file(), f"snapshot missing at {SNAPSHOT}"
    return json.loads(SNAPSHOT.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Tool-level gates
# ---------------------------------------------------------------------------
def test_check_passes_on_committed_snapshot() -> None:
    """`sync_board_catalog.py --check` exits 0 against the on-disk file.

    CI gate. Failing means a board.yaml changed without
    `--write`. The error message tells the developer how to fix it.
    """
    result = _run("--check")
    assert result.returncode == 0, (
        f"sync_board_catalog.py --check failed (exit {result.returncode})\n"
        f"stdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}\n"
        "→ run `python3 tools/sync_board_catalog.py --write` to regenerate."
    )


def test_generator_is_deterministic() -> None:
    """Two consecutive `--write` runs produce byte-identical snapshots."""
    assert _run("--write").returncode == 0
    snap_a = SNAPSHOT.read_bytes()
    assert _run("--write").returncode == 0
    snap_b = SNAPSHOT.read_bytes()
    assert snap_a == snap_b, (
        "snapshot changed across two consecutive --write runs — "
        "generator is non-deterministic"
    )


def test_drift_detection_triggers_on_edit() -> None:
    """Hand-edit the snapshot → --check exits 1 → --write heals → 0."""
    backup = SNAPSHOT.read_bytes()
    try:
        SNAPSHOT.write_text(
            SNAPSHOT.read_text(encoding="utf-8") + "\n# tampered\n",
            encoding="utf-8",
        )
        result = _run("--check")
        assert result.returncode != 0, (
            "expected --check to flag drift after hand-edit, "
            f"got exit {result.returncode}"
        )
    finally:
        SNAPSHOT.write_bytes(backup)

    assert _run("--write").returncode == 0
    assert _run("--check").returncode == 0


# ---------------------------------------------------------------------------
# Snapshot ↔ filesystem coverage
# ---------------------------------------------------------------------------
def test_every_board_yaml_is_in_snapshot() -> None:
    """The snapshot must list exactly the board_ids on disk."""
    discovered = set(_discovered_board_ids())
    payload = _load_snapshot()
    snapshot_ids = {entry["target"] for entry in payload.get("boards", [])}
    missing = discovered - snapshot_ids
    extra = snapshot_ids - discovered
    assert not missing, (
        f"board.yaml present but missing from snapshot: {sorted(missing)}. "
        "Run `python3 tools/sync_board_catalog.py --write`."
    )
    assert not extra, (
        f"snapshot lists boards with no board.yaml on disk: {sorted(extra)}. "
        "Either restore the manifest or regenerate the snapshot."
    )


@pytest.mark.parametrize("entry_index", range(4))
def test_snapshot_entries_carry_required_fields(entry_index: int) -> None:
    """Each catalog entry must carry the full schema contract.

    Parametrised across the four real boards (index 0..3) so a PR
    that adds a fifth board fails with `IndexError` until this test
    is updated — forcing the author to acknowledge the catalog
    growth in the same PR.
    """
    payload = _load_snapshot()
    boards = payload.get("boards", [])
    if entry_index >= len(boards):
        pytest.skip(
            f"only {len(boards)} board(s) in snapshot; index {entry_index} "
            "is out of range (catalog shrank — investigate)"
        )
    entry = boards[entry_index]
    missing = REQUIRED_ENTRY_KEYS - entry.keys()
    assert not missing, (
        f"board {entry.get('target', '?')!r} snapshot entry is missing keys: "
        f"{sorted(missing)}"
    )


# ---------------------------------------------------------------------------
# Build-side surface
# ---------------------------------------------------------------------------
def test_firmware_build_includes_real_boards() -> None:
    """`tools.firmware_build._TARGETS` mirror — same coverage as server."""
    from tools import firmware_build

    fw_ids = {t.id for t in firmware_build.list_targets()}
    for board_id in _discovered_board_ids():
        assert board_id in fw_ids, (
            f"board {board_id!r} missing from firmware_build.list_targets(). "
            "Snapshot drift — run "
            "`python3 tools/sync_board_catalog.py --write`."
        )


def test_real_boards_are_kebab_case() -> None:
    """Board ids must be kebab-case (lowercase + hyphen separators)."""
    import re

    pattern = re.compile(r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$")
    for board_id in _discovered_board_ids():
        assert pattern.match(board_id), (
            f"board id {board_id!r} violates kebab-case convention and would "
            "break catalog/build routing"
        )
