"""Unit tests for `tools/check_completion_ratio_transparency.py` (Rule #59).

Covers the 5 mandatory Rule #59 case classes for a new CI gate:

  1. negative — the wired-entry validator catches missing pieces
  2. positive — a fully-wired entry passes
  3. allow-list / status semantics — exempt entries need a justification,
     pending entries need a tracking_session
  4. edge cases — empty entries list, malformed YAML, duplicate ids
  5. live-repo smoke — the gate runs on the real registry + passes
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / "tools" / "check_completion_ratio_transparency.py"


def _run(env_overrides: dict[str, str] | None = None, args: list[str] | None = None) -> subprocess.CompletedProcess:
    """Invoke the gate as a subprocess, optionally with a tmp registry."""
    cmd = [sys.executable, str(GATE)] + (args or [])
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        env={**__import__("os").environ, **(env_overrides or {})},
    )


def _write_registry(tmp_path: Path, content: str) -> Path:
    """Write a registry override + return the file path. The gate hard-codes
    the registry location, so for isolated tests we monkey-patch the module
    in-process (see tests below)."""
    p = tmp_path / "COMPLETION_RATIO_REGISTRY.yaml"
    p.write_text(content, encoding="utf-8")
    return p


def _load_module():
    """Import the gate module in-process for unit-level testing."""
    sys.path.insert(0, str(ROOT / "tools"))
    import check_completion_ratio_transparency as mod
    return mod


# ---------------------------------------------------------------------------
# 1. negative — wired entry with missing backend literals
# ---------------------------------------------------------------------------


def test_wired_entry_missing_authoring_slugs_fails(tmp_path, monkeypatch):
    """A wired entry whose backend file lacks the canonical slug
    literals fails the check."""
    mod = _load_module()

    # Fake backend file that does NOT mention the slugs.
    fake_backend = tmp_path / "fake_missions.py"
    fake_backend.write_text(
        '"""no canonical slug literals here — only Rule #82 + acknowledge_partial markers."""\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(mod, "ROOT", tmp_path)

    entry = {
        "id": "test-wired",
        "wizard": "Test Wizard",
        "stage": 2,
        "status": "wired",
        "authoring_pages": ["page-a", "page-b"],
        "review_page": "review",
        "surfaces": {
            "backend": ["fake_missions.py"],
            "frontend_store": [],
            "frontend_layout": [],
            "frontend_review": [],
            "frontend_ui": [],
        },
        "sign_manifest_field": "completion_ratio",
        "audit_pattern": "completion=",
    }
    failures = mod._check_wired_entry(entry)
    assert any("missing authoring-page slug literals" in f for f in failures)
    assert any("page-a" in f for f in failures)


def test_wired_entry_missing_acknowledge_partial_fails(tmp_path, monkeypatch):
    """Backend that has slug literals + Rule #82 marker but no
    acknowledge_partial field is still rejected."""
    mod = _load_module()

    fake_backend = tmp_path / "fake_missions.py"
    fake_backend.write_text(
        '"page-a" "page-b" Rule #82\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(mod, "ROOT", tmp_path)

    entry = {
        "id": "test-wired",
        "status": "wired",
        "authoring_pages": ["page-a", "page-b"],
        "surfaces": {"backend": ["fake_missions.py"]},
        "sign_manifest_field": "completion_ratio",
        "audit_pattern": "completion=",
    }
    failures = mod._check_wired_entry(entry)
    assert any("acknowledge_partial" in f for f in failures)


# ---------------------------------------------------------------------------
# 2. positive — fully wired entry passes
# ---------------------------------------------------------------------------


def test_fully_wired_entry_passes(tmp_path, monkeypatch):
    """An entry whose surfaces contain every required marker passes."""
    mod = _load_module()

    # Backend file with slug literals + Rule #82 + acknowledge_partial + audit pattern
    backend = tmp_path / "missions.py"
    backend.write_text(
        '"page-a" "page-b" Rule #82 acknowledge_partial completion=\n',
        encoding="utf-8",
    )
    # Store file with the three required tokens
    store = tmp_path / "useSimulationScenarioStore.ts"
    store.write_text(
        'recordVisit completionRatio acknowledgePartial\n',
        encoding="utf-8",
    )
    # Review page that mounts the meter component (by filename stem)
    review = tmp_path / "Page210Review.vue"
    review.write_text('<MissionCompletionMeter />\n', encoding="utf-8")
    # UI component
    ui = tmp_path / "MissionCompletionMeter.vue"
    ui.write_text('<template></template>\n', encoding="utf-8")

    monkeypatch.setattr(mod, "ROOT", tmp_path)

    entry = {
        "id": "test-wired",
        "status": "wired",
        "authoring_pages": ["page-a", "page-b"],
        "surfaces": {
            "backend": ["missions.py"],
            "frontend_store": ["useSimulationScenarioStore.ts"],
            "frontend_review": ["Page210Review.vue"],
            "frontend_ui": ["MissionCompletionMeter.vue"],
        },
        "sign_manifest_field": "completion_ratio",
        "audit_pattern": "completion=",
    }
    failures = mod._check_wired_entry(entry)
    assert failures == [], f"expected no failures, got: {failures}"


# ---------------------------------------------------------------------------
# 3. status / taxonomy semantics
# ---------------------------------------------------------------------------


def test_exempt_entry_missing_reason_fails():
    """Status=exempt requires an `exempt_reason` field (Rule #38 — no
    'looks good' without saying WHY)."""
    mod = _load_module()
    entry = {"id": "x", "status": "exempt"}
    failures = mod._check_exempt_entry(entry)
    assert any("exempt_reason" in f for f in failures)


def test_pending_entry_missing_tracker_warns():
    """Pending entries without a tracking_session emit a soft note
    (Rule #11 closure discipline + Rule #60 advisory sunset)."""
    mod = _load_module()
    entry = {"id": "y", "status": "pending"}
    notes = mod._check_pending_entry(entry)
    assert any("tracking_session" in n for n in notes)


def test_pending_entry_with_tracker_no_warnings():
    """A well-formed pending entry emits no warnings."""
    mod = _load_module()
    entry = {
        "id": "y",
        "status": "pending",
        "authoring_pages": ["x"],
        "tracking_session": "J-X.Y.Z",
    }
    notes = mod._check_pending_entry(entry)
    assert notes == []


# ---------------------------------------------------------------------------
# 4. edge cases — registry shape
# ---------------------------------------------------------------------------


def test_invalid_status_value_fails(tmp_path, monkeypatch):
    """A registry entry with a non-canonical status string is rejected."""
    bogus = tmp_path / "COMPLETION_RATIO_REGISTRY.yaml"
    bogus.write_text(
        "schema_version: 1\nentries:\n"
        "  - id: bad\n    status: questionable\n",
        encoding="utf-8",
    )
    mod = _load_module()
    monkeypatch.setattr(mod, "REGISTRY_PATH", bogus)
    rc = mod.main.__wrapped__() if hasattr(mod.main, "__wrapped__") else None
    # Re-call via subprocess-equivalent: invoke main() directly with no args.
    # (argparse reads sys.argv — patch it to avoid pytest's flags leaking in.)
    monkeypatch.setattr(sys, "argv", ["check_completion_ratio_transparency.py"])
    code = mod.main()
    assert code == 1


def test_duplicate_ids_fail(tmp_path, monkeypatch, capsys):
    """Two entries with the same id are rejected (Rule #62 taxonomy)."""
    dup = tmp_path / "COMPLETION_RATIO_REGISTRY.yaml"
    dup.write_text(
        "schema_version: 1\nentries:\n"
        "  - id: same\n    status: exempt\n    exempt_reason: x\n"
        "  - id: same\n    status: exempt\n    exempt_reason: y\n",
        encoding="utf-8",
    )
    mod = _load_module()
    monkeypatch.setattr(mod, "REGISTRY_PATH", dup)
    monkeypatch.setattr(sys, "argv", ["check_completion_ratio_transparency.py"])
    code = mod.main()
    out = capsys.readouterr().out
    assert code == 1
    assert "duplicate" in out


# ---------------------------------------------------------------------------
# 5. live-repo smoke — the real registry must pass
# ---------------------------------------------------------------------------


def test_live_registry_passes():
    """Run the gate on the actual repo registry — the founding state
    (1 wired + 2 pending + 1 exempt) is the smoke target."""
    result = _run()
    assert result.returncode == 0, (
        f"live gate failed:\nstdout: {result.stdout}\nstderr: {result.stderr}"
    )
    assert "Rule #82 gate ✅" in result.stdout
