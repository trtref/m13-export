#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for tools/check_clonesource_consumers.py.

The gate is the structural anti-scope-creep prevention for the §54
silent-data-leak the J-CLONESOURCE-SEMANTIC-SPLIT plan closes. These
tests pin the contract:

  * Every legitimate write site appears in the allowlist (so a fresh
    clone doesn't get flagged after the plan ships).
  * A new direct read site under web/src/ (outside the allowlist + no
    opt-out tag) is rejected.
  * The `J-CLONESOURCE-OPT-OUT: <reason>` magic comment on the line
    above the read passes the gate.
  * The repo-as-shipped passes the gate (i.e. running the gate on the
    real codebase from this test exits 0).
  * Comments + strings + JSDoc lines are NOT treated as reads.
  * Test files (__tests__/ paths) are skipped entirely.

We test by pointing the gate's `_WEB_SRC` at a temp tree with hand-
crafted .ts / .vue files that exercise each branch.
"""

from __future__ import annotations

import importlib
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO_ROOT))

import tools.check_clonesource_consumers as gate  # noqa: E402


@pytest.fixture()
def fake_web_src(tmp_path, monkeypatch):
    src = tmp_path / "web" / "src"
    src.mkdir(parents=True)
    monkeypatch.setattr(gate, "_WEB_SRC", src)
    return src


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


# ---------------------------------------------------------------------------
# 1. Empty tree → gate green
# ---------------------------------------------------------------------------
def test_empty_tree_passes(fake_web_src, capsys):
    rc = gate.main([])
    assert rc == 0


# ---------------------------------------------------------------------------
# 2. A read outside the allowlist FAILS
# ---------------------------------------------------------------------------
def test_disallowed_read_fails(fake_web_src, capsys):
    _write(
        fake_web_src / "components" / "Foo.vue",
        "const x = vehicle.draft.cloneSource\n",
    )
    rc = gate.main([])
    assert rc == 1
    err = capsys.readouterr().err
    assert "components/Foo.vue:1" in err
    assert "J-CLONESOURCE-OPT-OUT" in err  # the suggested fix


# ---------------------------------------------------------------------------
# 3. Magic opt-out comment ABOVE the read passes
# ---------------------------------------------------------------------------
def test_opt_out_tag_passes(fake_web_src):
    _write(
        fake_web_src / "components" / "Foo.vue",
        (
            "// J-CLONESOURCE-OPT-OUT: deliberate library-clone arm reader\n"
            "const x = vehicle.draft.cloneSource\n"
        ),
    )
    rc = gate.main([])
    assert rc == 0


# ---------------------------------------------------------------------------
# 4. Allowlisted file passes even WITHOUT the tag
# ---------------------------------------------------------------------------
def test_allowlisted_file_passes(fake_web_src):
    # composers/lineage.ts is in the allowlist.
    _write(
        fake_web_src / "composers" / "lineage.ts",
        "return draft.cloneSource ?? null\n",
    )
    rc = gate.main([])
    assert rc == 0


# ---------------------------------------------------------------------------
# 5. Comments do NOT count as reads
# ---------------------------------------------------------------------------
def test_jsdoc_comments_not_treated_as_reads(fake_web_src):
    _write(
        fake_web_src / "types" / "scenario.ts",
        (
            "/**\n"
            " * Mirrors VehicleDraft.cloneSource for display fallback.\n"
            " */\n"
            "export type Foo = string\n"
        ),
    )
    rc = gate.main([])
    assert rc == 0


def test_line_comments_not_treated_as_reads(fake_web_src):
    _write(
        fake_web_src / "components" / "Foo.vue",
        "// the field vehicle.draft.cloneSource is the legacy channel\n",
    )
    rc = gate.main([])
    assert rc == 0


# ---------------------------------------------------------------------------
# 6. Tests dir is skipped entirely
# ---------------------------------------------------------------------------
def test_tests_directory_skipped(fake_web_src):
    _write(
        fake_web_src / "components" / "__tests__" / "Foo.spec.ts",
        "vehicle.draft.cloneSource = 'X'\n",
    )
    rc = gate.main([])
    assert rc == 0


# ---------------------------------------------------------------------------
# 7. node_modules / dist skipped
# ---------------------------------------------------------------------------
def test_node_modules_skipped(fake_web_src):
    _write(
        fake_web_src / "node_modules" / "pkg" / "index.ts",
        "vehicle.draft.cloneSource\n",
    )
    rc = gate.main([])
    assert rc == 0


# ---------------------------------------------------------------------------
# 8. Opt-out tag two lines above still applies
# ---------------------------------------------------------------------------
def test_opt_out_tag_two_lines_above(fake_web_src):
    _write(
        fake_web_src / "components" / "Foo.vue",
        (
            "// J-CLONESOURCE-OPT-OUT: gated UI banner\n"
            "// secondary clarifying note\n"
            "const x = vehicle.draft.cloneSource\n"
        ),
    )
    rc = gate.main([])
    assert rc == 0


# ---------------------------------------------------------------------------
# 9. --list mode is advisory (exits 0) even when there are disallowed reads
# ---------------------------------------------------------------------------
def test_list_mode_is_advisory(fake_web_src, capsys):
    _write(
        fake_web_src / "components" / "Foo.vue",
        "const x = vehicle.draft.cloneSource\n",
    )
    rc = gate.main(["--list"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "DISALLOWED" in out
    assert "components/Foo.vue:1" in out


# ---------------------------------------------------------------------------
# 10. The repo-as-shipped passes the gate (final integration check)
# ---------------------------------------------------------------------------
def test_real_repo_passes_gate():
    """Run the gate against the real web/src tree — the post-plan
    codebase must be green so a fresh clone after merge doesn't
    immediately flag the migration."""
    importlib.reload(gate)
    rc = gate.main([])
    assert rc == 0
