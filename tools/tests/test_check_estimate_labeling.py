"""Rule #59 — unit tests for `tools/check_estimate_labeling.py` (Rule #34).

The gate enforces the Rule #34 UI-labeling clause: an `advisory_only`
approximation in `docs/system/APPROXIMATION_REGISTRY.yaml` whose `consumers`
list includes ANY `web/src/...` UI surface MUST have at least one of those
consumer files carry an estimate-label marker (`estimate`, `advisory`,
`design-time`, `lower bound`, `≈`, `EstimateBadge`). Otherwise the operator
reads a design-time approximation as the realized flight result.

The companion of `check_approximation_contract.py`: that gate validates the
registry SHAPE; this gate validates the registry's UI consumers carry the
label.

The 5 mandatory test cases per Rule #59:
 1. negative — an advisory_only entry with a web/src consumer that lacks
    any marker IS detected.
 2. positive — a consumer file containing `EstimateBadge` / `estimate` /
    other marker is NOT flagged.
 3. allow-list — `estimate_label_waiver: <reason>` skips the entry; entries
    with `decision_class: decision_ok_after_parity` are also skipped.
 4. edge case — no consumers, all consumer files missing, missing registry.
 5. smoke — the gate's CLI runs on the live repo without crashing.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_estimate_labeling.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location("check_estimate_labeling", GATE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


def _write_registry(tmp_path: Path, entries: list[dict]) -> None:
    """Materialise `tmp_path/docs/system/APPROXIMATION_REGISTRY.yaml`.
    The gate's `scan(root)` reads from `root / REGISTRY` so we point
    `root = tmp_path`."""
    reg_dir = tmp_path / "docs" / "system"
    reg_dir.mkdir(parents=True, exist_ok=True)
    (reg_dir / "APPROXIMATION_REGISTRY.yaml").write_text(
        yaml.safe_dump({"approximations": entries}, sort_keys=False),
        encoding="utf-8",
    )


def _write_consumer(tmp_path: Path, rel: str, text: str) -> Path:
    """Write a fake Vue/TS consumer file under `tmp_path/<rel>`."""
    target = tmp_path / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target


# ---------------------------------------------------------------------------
# 1. Negative — advisory_only + web consumer with NO marker
# ---------------------------------------------------------------------------


def test_negative_unlabelled_advisory_consumer_is_flagged(gate, tmp_path) -> None:
    """The founding pattern: design-time estimate reaches the UI; no
    consumer carries an estimate label. The gate emits a violation."""
    _write_consumer(
        tmp_path,
        "web/src/components/composer/SomeCard.vue",
        "<template><div>{{ value }} km</div></template>\n",  # no marker
    )
    _write_registry(tmp_path, [{
        "id": "design_time_unlabelled",
        "decision_class": "advisory_only",
        "consumers": ["web/src/components/composer/SomeCard.vue"],
    }])
    errs = gate.scan(tmp_path)
    assert len(errs) == 1
    assert "design_time_unlabelled" in errs[0]
    assert "NO consumer carries an estimate label" in errs[0]


def test_negative_multiple_consumers_all_unlabelled_is_flagged(gate, tmp_path) -> None:
    _write_consumer(tmp_path, "web/src/views/Page.vue", "no marker here")
    _write_consumer(tmp_path, "web/src/components/Other.vue", "still no marker")
    _write_registry(tmp_path, [{
        "id": "multi_consumer_unlabelled",
        "decision_class": "advisory_only",
        "consumers": [
            "web/src/views/Page.vue",
            "web/src/components/Other.vue",
        ],
    }])
    errs = gate.scan(tmp_path)
    assert len(errs) == 1


# ---------------------------------------------------------------------------
# 2. Positive — at least one consumer carries a marker
# ---------------------------------------------------------------------------


def test_positive_estimate_badge_marker_passes(gate, tmp_path) -> None:
    _write_consumer(
        tmp_path,
        "web/src/views/Page.vue",
        "<template><EstimateBadge :value=\"x\" /></template>\n",
    )
    _write_registry(tmp_path, [{
        "id": "labelled_via_badge",
        "decision_class": "advisory_only",
        "consumers": ["web/src/views/Page.vue"],
    }])
    assert gate.scan(tmp_path) == []


def test_positive_design_time_marker_passes(gate, tmp_path) -> None:
    _write_consumer(
        tmp_path,
        "web/src/views/Page.vue",
        "// Note: design-time estimate, ±15% accuracy.\n",
    )
    _write_registry(tmp_path, [{
        "id": "labelled_via_design_time",
        "decision_class": "advisory_only",
        "consumers": ["web/src/views/Page.vue"],
    }])
    assert gate.scan(tmp_path) == []


def test_positive_any_marker_in_any_consumer_satisfies(gate, tmp_path) -> None:
    """If ANY consumer file carries the marker, the entry is satisfied —
    even if other consumer files are silent."""
    _write_consumer(tmp_path, "web/src/views/Silent.vue", "no marker")
    _write_consumer(tmp_path, "web/src/views/Labelled.vue", "<!-- approx estimate -->")
    _write_registry(tmp_path, [{
        "id": "one_labelled_is_enough",
        "decision_class": "advisory_only",
        "consumers": [
            "web/src/views/Silent.vue",
            "web/src/views/Labelled.vue",
        ],
    }])
    assert gate.scan(tmp_path) == []


# ---------------------------------------------------------------------------
# 3. Allow-list / waiver — estimate_label_waiver + non-advisory_only
# ---------------------------------------------------------------------------


def test_waiver_estimate_label_waiver_skips_entry(gate, tmp_path) -> None:
    _write_consumer(tmp_path, "web/src/views/Page.vue", "no marker")
    _write_registry(tmp_path, [{
        "id": "waived_entry",
        "decision_class": "advisory_only",
        "consumers": ["web/src/views/Page.vue"],
        "estimate_label_waiver": "tooltip already explains design-time",
    }])
    assert gate.scan(tmp_path) == []


def test_decision_ok_after_parity_is_skipped(gate, tmp_path) -> None:
    """`decision_class: decision_ok_after_parity` is governed by the parity
    test, NOT by this gate — so even an unlabelled consumer is fine."""
    _write_consumer(tmp_path, "web/src/views/Page.vue", "no marker")
    _write_registry(tmp_path, [{
        "id": "decision_ok_entry",
        "decision_class": "decision_ok_after_parity",
        "consumers": ["web/src/views/Page.vue"],
    }])
    assert gate.scan(tmp_path) == []


# ---------------------------------------------------------------------------
# 4. Edge case — no consumers, all-missing consumers, missing registry
# ---------------------------------------------------------------------------


def test_edge_no_web_consumers_is_skipped(gate, tmp_path) -> None:
    """An advisory_only entry whose consumers are all C++/Python (no
    `web/src/` paths) has no operator-facing UI surface — the gate skips."""
    _write_registry(tmp_path, [{
        "id": "cpp_only_consumer",
        "decision_class": "advisory_only",
        "consumers": ["core_cpp/src/design/foo.cpp", "py_glue/server/bar.py"],
    }])
    assert gate.scan(tmp_path) == []


def test_edge_consumer_files_all_missing_is_skipped(gate, tmp_path) -> None:
    """When every consumer path is in the registry but the file doesn't
    exist on disk, the gate treats it as a reachability concern (not
    this gate's job) and skips — no false positive."""
    _write_registry(tmp_path, [{
        "id": "files_all_missing",
        "decision_class": "advisory_only",
        "consumers": ["web/src/views/DoesNotExist.vue"],
    }])
    assert gate.scan(tmp_path) == []


def test_edge_missing_registry_returns_error_message(gate, tmp_path) -> None:
    """When the registry file is absent, `scan` returns a clear single
    error mentioning the missing path (rather than crashing)."""
    errs = gate.scan(tmp_path)
    assert len(errs) == 1
    assert "missing registry" in errs[0].lower() or "approximation_registry" in errs[0].lower()


def test_edge_empty_approximations_is_clean(gate, tmp_path) -> None:
    _write_registry(tmp_path, [])
    assert gate.scan(tmp_path) == []


# ---------------------------------------------------------------------------
# 5. Smoke — the gate's CLI runs against the live repo
# ---------------------------------------------------------------------------


def test_smoke_live_repo_run_returns_int() -> None:
    """The live `APPROXIMATION_REGISTRY.yaml` has a pre-existing YAML
    parse hazard (flow-sequence with embedded quoted strings) that is
    pre-existing live debt independent of this gate. We assert the CLI
    is invokable and returns a non-fatal exit code (no Python crash)."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH)],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=30,
    )
    # Exit 0 (clean) or 1 (violations / yaml ParserError). The gate is in
    # `tracked_legacy` status today; either is acceptable for the smoke test.
    assert result.returncode in (0, 1), (
        f"check_estimate_labeling crashed:\n--- STDOUT ---\n{result.stdout}\n"
        f"--- STDERR ---\n{result.stderr}"
    )


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
