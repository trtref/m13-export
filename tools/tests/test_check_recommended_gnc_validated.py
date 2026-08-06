"""Rule #59 — unit tests for `tools/check_recommended_gnc_validated.py`
(Rule #38 honesty / J-GNC.2.5).

The gate asserts that every rocket carrying a ``recommended_gnc:`` block
also carries an honest ``acceptance:`` sub-block with (1) a valid
``intercept`` status (pass / partial / fail) AND (2) a finite ``miss_m``
scalar (the campaign's closest-approach metric — renamed from the
pre-F-7 ``min_range_m`` in J-F7.ACCEPTANCE-MISS-RENAME). A saved
recommended combo without an honest acceptance result would present an
unverified GNC stack as the rocket's default, which is exactly the F38
honesty hole this gate is built to plug.

The 5 mandatory test cases per Rule #59:
 1. negative — missing acceptance block / bad intercept enum / missing
    miss_m / legacy ``min_range_m`` field are each flagged with a
    distinct error.
 2. positive — a clean acceptance sub-block passes silently.
 3. allow-list — skip-when-absent: a rocket without ``recommended_gnc``
    yields checked=0, no violations.
 4. edge — non-dict block, non-dict acceptance, malformed YAML files in
    the scan tree are handled with deterministic errors (no crash).
 5. smoke — the gate's CLI runs against the live repo (where every
    rocket currently carries an honest acceptance result).
"""
from __future__ import annotations

import importlib.util
import math
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_recommended_gnc_validated.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location(
        "check_recommended_gnc_validated", GATE_PATH
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


def _clean_block() -> dict:
    """A schema-complete ``recommended_gnc`` block, with the honest
    post-F-7 acceptance sub-block (``miss_m`` not ``min_range_m``)."""
    return {
        "navigation": "ekf15",
        "control": "lqr",
        "allocation": "fins",
        "acceptance": {"intercept": "pass", "miss_m": 3.4},
    }


# ---------------------------------------------------------------------------
# 1. Negative — missing / bad acceptance fields
# ---------------------------------------------------------------------------


def test_negative_missing_acceptance_block_detected(gate) -> None:
    """A ``recommended_gnc`` block with no ``acceptance:`` sub-block is
    flagged with the Rule #38 honesty message."""
    block = _clean_block()
    del block["acceptance"]
    errors = gate.validate_acceptance("test_rocket", block)
    assert len(errors) == 1
    msg = errors[0]
    assert "test_rocket" in msg
    assert "no acceptance block" in msg
    assert "Rule #38" in msg


def test_negative_bad_intercept_enum_detected(gate) -> None:
    """``intercept`` outside {pass, partial, fail} is flagged."""
    block = _clean_block()
    block["acceptance"]["intercept"] = "MAYBE"
    errors = gate.validate_acceptance("test_rocket", block)
    assert any("acceptance.intercept" in e and "MAYBE" in e for e in errors), errors


def test_negative_missing_miss_m_detected(gate) -> None:
    """Acceptance without ``miss_m`` (and without the legacy
    ``min_range_m`` either) is flagged with the must-be-finite
    error."""
    block = _clean_block()
    del block["acceptance"]["miss_m"]
    errors = gate.validate_acceptance("test_rocket", block)
    assert any(
        "acceptance.miss_m must be a finite number" in e for e in errors
    ), errors


def test_negative_legacy_min_range_m_triggers_rename_hint(gate) -> None:
    """When the legacy F-7 field name ``min_range_m`` is present (but
    ``miss_m`` is missing), the gate emits the rename remediation hint
    pointing at the ``write_recommended_gnc.py`` regenerator (Rule #13
    actionable error)."""
    block = _clean_block()
    legacy_value = block["acceptance"].pop("miss_m")
    block["acceptance"]["min_range_m"] = legacy_value
    errors = gate.validate_acceptance("test_rocket", block)
    assert any(
        "min_range_m" in e and "write_recommended_gnc.py" in e for e in errors
    ), errors


def test_negative_non_finite_miss_m_detected(gate) -> None:
    """``miss_m = NaN`` / ``inf`` is rejected (Rule #12 finiteness
    discipline)."""
    block = _clean_block()
    block["acceptance"]["miss_m"] = math.inf
    errors = gate.validate_acceptance("test_rocket", block)
    assert any("acceptance.miss_m must be a finite number" in e for e in errors), errors


# ---------------------------------------------------------------------------
# 2. Positive — clean acceptance block passes silently
# ---------------------------------------------------------------------------


def test_positive_clean_acceptance_block_returns_no_errors(gate) -> None:
    """The schema-complete + honest acceptance block produces zero
    errors."""
    assert gate.validate_acceptance("test_rocket", _clean_block()) == []


def test_positive_partial_status_with_miss_m_accepted(gate) -> None:
    """An honest ``partial`` grade with a finite miss is a valid
    'recorded but not perfect' result, not a violation."""
    block = _clean_block()
    block["acceptance"] = {"intercept": "partial", "miss_m": 12.7}
    assert gate.validate_acceptance("test_rocket", block) == []


# ---------------------------------------------------------------------------
# 3. Allow-list — skip-when-absent
# ---------------------------------------------------------------------------


def test_allow_list_rocket_without_block_is_skipped(gate, tmp_path: Path) -> None:
    """A rocket whose YAML has no ``recommended_gnc`` block yields
    checked=0, no violations — the block lands incrementally."""
    rocket_dir = tmp_path / "web" / "public" / "data" / "rocket_models" / "blank"
    rocket_dir.mkdir(parents=True)
    (rocket_dir / "rocket_properties.yaml").write_text(
        yaml.safe_dump({"meta": {"id": "blank"}}), encoding="utf-8"
    )
    checked, violations = gate.run(tmp_path)
    assert checked == 0
    assert violations == []


# ---------------------------------------------------------------------------
# 4. Edge — non-dict block, non-dict acceptance, malformed YAML
# ---------------------------------------------------------------------------


def test_edge_non_dict_block_returns_single_error(gate) -> None:
    """A block that's a list / string / number is invalid at the root."""
    errors = gate.validate_acceptance("rocket_x", "not_a_dict")
    assert len(errors) == 1
    assert "rocket_x" in errors[0] and "mapping" in errors[0]


def test_edge_non_dict_acceptance_returns_single_error(gate) -> None:
    """A block with ``acceptance: <not a dict>`` is treated as 'no
    acceptance block' (the same Rule #38 violation)."""
    block = _clean_block()
    block["acceptance"] = ["pass", "miss_m=3.4"]  # list, not dict
    errors = gate.validate_acceptance("rocket_x", block)
    assert len(errors) == 1
    assert "no acceptance block" in errors[0]


def test_edge_malformed_yaml_in_scan_tree_surfaces_violation(gate, tmp_path: Path) -> None:
    """If a rocket's YAML file is malformed, the gate logs the parse
    error as a deterministic violation rather than crashing the run."""
    rocket_dir = tmp_path / "web" / "public" / "data" / "rocket_models" / "broken"
    rocket_dir.mkdir(parents=True)
    (rocket_dir / "rocket_properties.yaml").write_text(
        "recommended_gnc: {[: broken yaml\n",
        encoding="utf-8",
    )
    checked, violations = gate.run(tmp_path)
    # The malformed file produces a violation but the run does not crash.
    assert any("could not parse YAML" in v for v in violations), violations


# ---------------------------------------------------------------------------
# 5. Smoke — gate CLI runs against the live SSOT
# ---------------------------------------------------------------------------


def test_smoke_live_repo_run_does_not_crash() -> None:
    """The blocking CLI exits cleanly on the production SSOT (exit 0
    today since every rocket carries an honest acceptance result; 1 if
    a future drift lands — never a Python traceback)."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--check"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=60,
    )
    assert result.returncode in (0, 1), (
        f"check_recommended_gnc_validated crashed:\n"
        f"--- STDOUT ---\n{result.stdout}\n"
        f"--- STDERR ---\n{result.stderr}"
    )
    assert "Traceback" not in result.stderr
    assert "recommended_gnc validated gate" in result.stdout
