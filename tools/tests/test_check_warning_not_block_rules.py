"""Rule #59 — unit tests for `tools/check_warning_not_block_rules.py`
(Rule #13 + Rule #18/#32 / J-R7.34.10).

The gate prevents regression of the J-R7.34.5 Sandbox Mode reframing:
Rule #18 (vehicle-controller physics) and Rule #32 (physical envelope)
violations MUST flow through `RunResponse.warnings[]` on the REST run
path. HTTP 422 is reserved for the explicit strict-mode opt-in
(`RunRequest.strict_physics_check=True`), centralised in
`_warnings.maybe_raise_on_strict`.

The gate's scope is three files:
  * `_physics_compat.py` — owns `PhysicsIncompatibleError` (ValueError,
    NOT HTTPException). Any 422 here would mean policy migrated back
    into the validator.
  * `_warnings.py` — owns the warning collector. Any 422 outside
    `maybe_raise_on_strict` would be a regression.
  * `gnc_factories.py` — algorithm-selection layer. 422s here would
    reject valid combos at the factory.

For each file, every `raise HTTPException(422, ...)` line is classified:
  * Inside `ALLOWED_FUNCTIONS` (`maybe_raise_on_strict`) → ALLOWED.
  * Carrying `# allowed-by-rule-18-strict-mode` (or `-32-`) within
    ±2 lines around the raise                           → ALLOWED.
  * Otherwise                                            → VIOLATION.

The 5 mandatory test cases per Rule #59:
 1. negative — an un-waived `raise HTTPException(422, ...)` in a
    non-`maybe_raise_on_strict` function is detected; the `status_code=422`
    keyword-arg form is also caught.
 2. positive — a 422 inside `maybe_raise_on_strict` is allowed; a
    file with no 422 produces zero violations.
 3. waiver — an inline `# allowed-by-rule-18-strict-mode` (or `-32-`)
    within ±2 lines suppresses the hit.
 4. edge case — a syntax-error file surfaces a special `<syntax error>`
    violation (the gate doesn't silently drop unparseable scope
    files); a non-existent path returns []; 422 inside an `async def`
    is also classifiable.
 5. smoke — the gate's CLI runs on the live repo without crashing
    (currently exits 0 — the post-J-R7.34.5 contract).
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_warning_not_block_rules.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location("check_warning_not_block_rules", GATE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


_IND = " " * 4


# ---------------------------------------------------------------------------
# 1. Negative — un-waived 422 in a non-allowed function is flagged
# ---------------------------------------------------------------------------


def test_negative_raise_422_in_normal_function_detected(
    tmp_path: Path, gate
) -> None:
    """The classic anti-pattern: a non-strict-mode 422 in a regular
    function — exactly the regression the J-R7.34.5 reframing closed."""
    f = tmp_path / "fake_warnings.py"
    f.write_text(
        "from fastapi import HTTPException\n"
        "\n"
        "def collect_warnings(req):\n"
        f"{_IND}if req.bad:\n"
        f"{_IND}{_IND}raise HTTPException(422, 'physics incompatible')\n",
        encoding="utf-8",
    )
    violations = gate.check_file(f)
    assert len(violations) == 1
    assert violations[0].enclosing_function == "collect_warnings"
    assert "raise HTTPException(422" in violations[0].line


def test_negative_status_code_keyword_form_also_detected(
    tmp_path: Path, gate
) -> None:
    """The `status_code=422` keyword form is caught by the same regex
    (`RAISE_422_RE` allows the optional `status_code=` prefix)."""
    f = tmp_path / "fake.py"
    f.write_text(
        "from fastapi import HTTPException\n"
        "\n"
        "def reject(req):\n"
        f"{_IND}raise HTTPException(status_code=422, detail='nope')\n",
        encoding="utf-8",
    )
    violations = gate.check_file(f)
    assert len(violations) == 1
    assert violations[0].enclosing_function == "reject"


def test_negative_multiple_raises_each_counted(
    tmp_path: Path, gate
) -> None:
    """Two un-waived 422s in the same file produce two violations."""
    f = tmp_path / "fake.py"
    f.write_text(
        "from fastapi import HTTPException\n"
        "\n"
        "def a():\n"
        f"{_IND}raise HTTPException(422, 'first')\n"
        "\n"
        "def b():\n"
        f"{_IND}raise HTTPException(422, 'second')\n",
        encoding="utf-8",
    )
    violations = gate.check_file(f)
    assert len(violations) == 2
    assert {v.enclosing_function for v in violations} == {"a", "b"}


# ---------------------------------------------------------------------------
# 2. Positive — `maybe_raise_on_strict` is the sanctioned escalator
# ---------------------------------------------------------------------------


def test_positive_raise_in_allowed_function_passes(
    tmp_path: Path, gate
) -> None:
    """The 422 inside `maybe_raise_on_strict` is by-design — it's the
    centralised strict-mode escalator the Sandbox plan defined."""
    f = tmp_path / "fake_warnings.py"
    f.write_text(
        "from fastapi import HTTPException\n"
        "\n"
        "def maybe_raise_on_strict(req, warnings):\n"
        f"{_IND}if req.strict_physics_check and warnings:\n"
        f"{_IND}{_IND}raise HTTPException(422, 'strict mode')\n",
        encoding="utf-8",
    )
    assert gate.check_file(f) == []


def test_positive_file_with_no_422_no_violations(
    tmp_path: Path, gate
) -> None:
    """A file with no 422 raises at all produces zero violations."""
    f = tmp_path / "clean.py"
    f.write_text(
        "from fastapi import HTTPException\n"
        "\n"
        "def collect_warnings(req):\n"
        f"{_IND}return []\n"
        "\n"
        "def maybe_raise_on_strict(req, warnings):\n"
        f"{_IND}return None\n",
        encoding="utf-8",
    )
    assert gate.check_file(f) == []


def test_positive_404_or_other_status_not_flagged(
    tmp_path: Path, gate
) -> None:
    """The gate is narrowly scoped to 422; 404/400/500 raises are
    untouched."""
    f = tmp_path / "fake.py"
    f.write_text(
        "from fastapi import HTTPException\n"
        "\n"
        "def reject(req):\n"
        f"{_IND}raise HTTPException(404, 'not found')\n"
        f"{_IND}raise HTTPException(500, 'internal error')\n",
        encoding="utf-8",
    )
    assert gate.check_file(f) == []


# ---------------------------------------------------------------------------
# 3. Waiver — inline `# allowed-by-rule-18-strict-mode` (or `-32-`) suppresses
# ---------------------------------------------------------------------------


def test_waiver_inline_rule_18_marker_suppresses(
    tmp_path: Path, gate
) -> None:
    """The inline waiver comment on the same line as the raise is
    honored."""
    f = tmp_path / "fake.py"
    f.write_text(
        "from fastapi import HTTPException\n"
        "\n"
        "def reject(req):\n"
        f"{_IND}raise HTTPException(422, 'physics_incompatible')  # allowed-by-rule-18-strict-mode\n",
        encoding="utf-8",
    )
    assert gate.check_file(f) == []


def test_waiver_inline_rule_32_marker_suppresses(
    tmp_path: Path, gate
) -> None:
    """The `-32-` variant of the waiver (for Rule #32 envelope violations)
    is also accepted."""
    f = tmp_path / "fake.py"
    f.write_text(
        "from fastapi import HTTPException\n"
        "\n"
        "def reject(req):\n"
        f"{_IND}raise HTTPException(422, 'envelope breach')  # allowed-by-rule-32-strict-mode\n",
        encoding="utf-8",
    )
    assert gate.check_file(f) == []


def test_waiver_within_two_lines_above_or_below_honored(
    tmp_path: Path, gate
) -> None:
    """A multi-line `raise HTTPException(...)` can carry the waiver on
    the closing paren line — the ±2-line window catches it."""
    f = tmp_path / "fake.py"
    f.write_text(
        "from fastapi import HTTPException\n"
        "\n"
        "def reject(req):\n"
        f"{_IND}raise HTTPException(\n"
        f"{_IND}{_IND}422,\n"
        f"{_IND}{_IND}'physics_incompatible',  # allowed-by-rule-18-strict-mode\n"
        f"{_IND})\n",
        encoding="utf-8",
    )
    assert gate.check_file(f) == []


# ---------------------------------------------------------------------------
# 4. Edge — syntax error, non-existent path, async def
# ---------------------------------------------------------------------------


def test_edge_syntax_error_surfaces_special_violation(
    tmp_path: Path, gate
) -> None:
    """The gate surfaces a `<syntax error>` placeholder violation
    when the file cannot be parsed — never silently drops it."""
    f = tmp_path / "broken.py"
    f.write_text("def f(:\n  syntax error\n", encoding="utf-8")
    violations = gate.check_file(f)
    assert len(violations) == 1
    assert "syntax error" in violations[0].line.lower()
    assert violations[0].line_no == 0


def test_edge_nonexistent_path_returns_empty_no_crash(
    tmp_path: Path, gate
) -> None:
    """A path that doesn't exist yields zero violations — the gate
    is safe to invoke against the SCOPE tuple even when one file is
    intentionally absent."""
    assert gate.check_file(tmp_path / "ghost.py") == []


def test_edge_async_function_classified(
    tmp_path: Path, gate
) -> None:
    """An async function is correctly identified by `_function_at_line`
    so its 422 is reported with the right `enclosing_function`."""
    f = tmp_path / "async_fake.py"
    f.write_text(
        "from fastapi import HTTPException\n"
        "\n"
        "async def handler(req):\n"
        f"{_IND}raise HTTPException(422, 'no')\n",
        encoding="utf-8",
    )
    violations = gate.check_file(f)
    assert len(violations) == 1
    assert violations[0].enclosing_function == "handler"


def test_edge_async_maybe_raise_on_strict_also_allowed(
    tmp_path: Path, gate
) -> None:
    """The allow-list matches by function name regardless of `def` vs
    `async def` — an async `maybe_raise_on_strict` is also sanctioned."""
    f = tmp_path / "async_strict.py"
    f.write_text(
        "from fastapi import HTTPException\n"
        "\n"
        "async def maybe_raise_on_strict(req, warnings):\n"
        f"{_IND}raise HTTPException(422, 'strict')\n",
        encoding="utf-8",
    )
    assert gate.check_file(f) == []


# ---------------------------------------------------------------------------
# 5. Smoke — the CLI runs on the live repo
# ---------------------------------------------------------------------------


def test_smoke_live_repo_run_succeeds() -> None:
    """The CLI on the production tree exits 0 — the J-R7.34.5
    Sandbox-mode reframing hasn't regressed (no blocking 422s in the
    three scope files outside `maybe_raise_on_strict`)."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH)],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=30,
    )
    assert result.returncode == 0, (
        f"check_warning_not_block_rules regressed:\n"
        f"--- STDOUT ---\n{result.stdout}\n"
        f"--- STDERR ---\n{result.stderr}"
    )
    assert "✅" in result.stdout or "reframing gate" in result.stdout.lower()


def test_smoke_report_mode_always_zero() -> None:
    """`--report` mode prints findings + exits 0 — the audit mode used
    while broader sweeps land."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--report"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=30,
    )
    assert result.returncode == 0
