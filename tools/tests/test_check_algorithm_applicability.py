"""Rule #59 — unit tests for `tools/check_algorithm_applicability.py`
(Rule #18 algorithm-declaration side / J-R7.RULE18-ENF).

The gate gives Rule #18 (Physics-Architecture Coupling) its teeth on
the algorithm-DECLARATION side: every `.deps.yaml` under
`core_cpp/src/{gnc,nav}/` whose `kind` is one of {controller,
guidance, estimator} and whose `category` is not `design_only` MUST
declare:
  * `applicable_classifications` — non-empty ⊆ {stable, marginal, unstable}
  * `applicable_response_types`  — non-empty ⊆ {minimum_phase, non_minimum_phase}

The matching vehicle-side `stability` derivation (Barrowman →
classification) + the wizard filter + the endpoint 422 guard are
separate vertical slices; this gate only enforces the declaration.

The 5 mandatory test cases per Rule #59:
 1. negative — a `.deps.yaml` with a missing `applicable_classifications`
    field is detected; an invalid enum value is detected; a missing
    `applicable_response_types` is detected.
 2. positive — a well-formed `.deps.yaml` with both fields populated
    against the allowed taxonomies is NOT flagged.
 3. scope-skip — a `.deps.yaml` whose `category` is `design_only` is
    skipped even when the fields are absent (the design-time path is
    out of scope by Rule #6); a `.deps.yaml` whose `kind` is not in
    {controller, guidance, estimator} is also skipped.
 4. edge case — empty `.deps.yaml`, non-YAML garbage, an empty list
    for `applicable_classifications` (allowed-by-spec but caught as
    schema error), and an absent scope directory all degrade
    gracefully.
 5. smoke — the gate's CLI runs against the live `core_cpp/src/{gnc,nav}/`
    tree without crashing — currently exits 0 (the post-
    J-R7.RULE18-ENF contract: 31 algorithms declare valid sets).
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_algorithm_applicability.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location("check_algorithm_applicability", GATE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


def _write_deps(tmp_path: Path, name: str, data: dict, subdir: str = "gnc") -> Path:
    """Author a `.deps.yaml` under `tmp_path/core_cpp/src/{subdir}/`."""
    target = tmp_path / "core_cpp" / "src" / subdir
    target.mkdir(parents=True, exist_ok=True)
    f = target / f"{name}.deps.yaml"
    f.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return f


# ---------------------------------------------------------------------------
# 1. Negative — missing / invalid fields
# ---------------------------------------------------------------------------


def test_negative_missing_applicable_classifications(tmp_path: Path, gate) -> None:
    """A controller without `applicable_classifications` MUST be flagged
    with the Rule #18 citation."""
    _write_deps(tmp_path, "no_classes", {
        "algorithm": "no_classes",
        "kind": "controller",
        "applicable_response_types": ["minimum_phase"],
    })
    errs, checked = gate.scan(tmp_path)
    assert checked == 1
    assert any(
        "no_classes" in e and "applicable_classifications" in e and "missing" in e
        for e in errs
    ), errs


def test_negative_invalid_classification_value(tmp_path: Path, gate) -> None:
    """An enum value outside {stable, marginal, unstable} is rejected."""
    _write_deps(tmp_path, "wild", {
        "algorithm": "wild",
        "kind": "guidance",
        "applicable_classifications": ["stable", "chaotic"],  # chaotic ∉ valid
        "applicable_response_types": ["minimum_phase"],
    })
    errs, checked = gate.scan(tmp_path)
    assert checked == 1
    assert any(
        "wild" in e and "applicable_classifications" in e
        and "invalid value" in e and "chaotic" in e
        for e in errs
    ), errs


def test_negative_missing_applicable_response_types(tmp_path: Path, gate) -> None:
    """An estimator missing `applicable_response_types` MUST be flagged."""
    _write_deps(tmp_path, "no_resp", {
        "algorithm": "no_resp",
        "kind": "estimator",
        "applicable_classifications": ["stable", "marginal"],
    }, subdir="nav")
    errs, checked = gate.scan(tmp_path)
    assert checked == 1
    assert any(
        "no_resp" in e and "applicable_response_types" in e
        for e in errs
    ), errs


def test_negative_invalid_response_type_value(tmp_path: Path, gate) -> None:
    """`anti_phase` ∉ {minimum_phase, non_minimum_phase} is rejected."""
    _write_deps(tmp_path, "bad_resp", {
        "algorithm": "bad_resp",
        "kind": "controller",
        "applicable_classifications": ["stable"],
        "applicable_response_types": ["anti_phase"],
    })
    errs, _ = gate.scan(tmp_path)
    assert any(
        "bad_resp" in e and "applicable_response_types" in e
        and "invalid value" in e and "anti_phase" in e
        for e in errs
    ), errs


# ---------------------------------------------------------------------------
# 2. Positive — well-formed declarations
# ---------------------------------------------------------------------------


def test_positive_full_declaration_passes(tmp_path: Path, gate) -> None:
    """A controller declaring both fields with subsets of the canonical
    enums must produce zero errors and be counted as in-scope."""
    _write_deps(tmp_path, "lqr_like", {
        "algorithm": "lqr_like",
        "kind": "controller",
        "category": "flight_optional",
        "applicable_classifications": ["marginal", "unstable"],
        "applicable_response_types": ["minimum_phase", "non_minimum_phase"],
    })
    errs, checked = gate.scan(tmp_path)
    assert errs == []
    assert checked == 1


def test_positive_guidance_and_estimator_both_in_scope(tmp_path: Path, gate) -> None:
    """A guidance file under `gnc/` and an estimator file under `nav/`
    are both walked and counted."""
    _write_deps(tmp_path, "pn_like", {
        "algorithm": "pn_like",
        "kind": "guidance",
        "applicable_classifications": ["stable", "marginal", "unstable"],
        "applicable_response_types": ["minimum_phase", "non_minimum_phase"],
    })
    _write_deps(tmp_path, "ekf_like", {
        "algorithm": "ekf_like",
        "kind": "estimator",
        "applicable_classifications": ["stable", "marginal", "unstable"],
        "applicable_response_types": ["minimum_phase", "non_minimum_phase"],
    }, subdir="nav")
    errs, checked = gate.scan(tmp_path)
    assert errs == []
    assert checked == 2


# ---------------------------------------------------------------------------
# 3. Scope skip — design_only + out-of-set kinds
# ---------------------------------------------------------------------------


def test_scope_design_only_category_is_skipped(tmp_path: Path, gate) -> None:
    """A `.deps.yaml` flagged `category: design_only` is out of scope by
    Rule #6 — even with missing applicability fields it must not count."""
    _write_deps(tmp_path, "dare_offline_runner", {
        "algorithm": "dare_offline_runner",
        "kind": "controller",
        "category": "design_only",
        # NO applicable_classifications / applicable_response_types — fine
        # because the category is design_only.
    })
    errs, checked = gate.scan(tmp_path)
    assert errs == []
    assert checked == 0


def test_scope_out_of_set_kind_skipped(tmp_path: Path, gate) -> None:
    """Kinds outside {controller, guidance, estimator} (allocator,
    scheduler, registry, sensor-model, ...) are skipped."""
    _write_deps(tmp_path, "allocator_like", {
        "algorithm": "allocator_like",
        "kind": "allocator",  # NOT in IN_SCOPE_KINDS
        # No applicability fields needed for non-in-scope kinds.
    })
    _write_deps(tmp_path, "scheduler_like", {
        "algorithm": "scheduler_like",
        "kind": "scheduler",
    })
    errs, checked = gate.scan(tmp_path)
    assert errs == []
    assert checked == 0


# ---------------------------------------------------------------------------
# 4. Edge — empty file, garbage YAML, empty list, absent scope dir
# ---------------------------------------------------------------------------


def test_edge_empty_deps_file_no_crash(tmp_path: Path, gate) -> None:
    """An empty `.deps.yaml` parses to None — the gate must skip it
    (no `kind` ⇒ not in scope) without crashing."""
    target = tmp_path / "core_cpp" / "src" / "gnc"
    target.mkdir(parents=True, exist_ok=True)
    (target / "empty.deps.yaml").write_text("", encoding="utf-8")
    errs, checked = gate.scan(tmp_path)
    assert errs == []
    assert checked == 0


def test_edge_yaml_parse_error_surfaces_clean_message(tmp_path: Path, gate) -> None:
    """Malformed YAML produces a parse-error string in `errs`, not a
    crash — the gate degrades gracefully."""
    target = tmp_path / "core_cpp" / "src" / "gnc"
    target.mkdir(parents=True, exist_ok=True)
    (target / "broken.deps.yaml").write_text(
        "algorithm: x\nkind: controller\napplicable_classifications: [stable\n",
        encoding="utf-8",
    )
    errs, _ = gate.scan(tmp_path)
    assert any("broken.deps.yaml" in e and "YAML parse error" in e for e in errs), errs


def test_edge_empty_classifications_list_is_flagged(tmp_path: Path, gate) -> None:
    """An empty list (`applicable_classifications: []`) is not valid —
    Rule #18 requires AT LEAST one stability class the algorithm covers."""
    _write_deps(tmp_path, "empty_list", {
        "algorithm": "empty_list",
        "kind": "controller",
        "applicable_classifications": [],
        "applicable_response_types": ["minimum_phase"],
    })
    errs, _ = gate.scan(tmp_path)
    assert any(
        "empty_list" in e and "applicable_classifications" in e
        and "non-empty" in e
        for e in errs
    ), errs


def test_edge_absent_scope_directory_returns_zero(tmp_path: Path, gate) -> None:
    """A repo without `core_cpp/src/{gnc,nav}/` returns clean zero
    counts (the gate is safe to invoke against any cwd)."""
    errs, checked = gate.scan(tmp_path)
    assert errs == []
    assert checked == 0


# ---------------------------------------------------------------------------
# 5. Smoke — the CLI runs against the live tree (currently 0)
# ---------------------------------------------------------------------------


def test_smoke_live_repo_run_succeeds() -> None:
    """The blocking CLI on the production tree exits 0 — every
    in-scope `.deps.yaml` declares valid applicability sets (the post-
    J-R7.RULE18-ENF contract). 31 algorithms covered as of 2026-06-01."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH)],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=30,
    )
    assert result.returncode == 0, (
        f"check_algorithm_applicability regressed:\n"
        f"--- STDOUT ---\n{result.stdout}\n"
        f"--- STDERR ---\n{result.stderr}"
    )
    # The "✅" success line names the count of algorithms walked.
    assert "Rule #18" in result.stdout


def test_smoke_report_flag_never_fails() -> None:
    """`--report` is the advisory mode: even on (synthetic) failures
    the exit code is 0. The CLI surface must accept the flag."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--report"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=30,
    )
    assert result.returncode == 0
