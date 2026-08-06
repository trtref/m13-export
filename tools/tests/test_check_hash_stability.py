"""Unit tests for ``tools/check_hash_stability.py`` (Rule #59 — Test-the-Tester).

Five-case minimum (Rule #59 §Required test cases):

  1. **Positive** — the live fixtures file passes (current truth).
  2. **Negative** — a drifted ``expected_hash`` produces a [FAIL] result.
  3. **Allow-list / exemption** — there is no allow-list for #78 (every
     drift is fatal), but we cover the "missing fields" failure path
     here as the structural-error analogue.
  4. **Edge case** — malformed YAML (empty / non-mapping / missing
     ``fixtures``) surfaces as ``FileNotFoundError`` / ``ValueError``,
     not a silent pass.
  5. **Live-repo smoke** — running ``main()`` against the real
     fixtures file exits 0 today (caught here too so a future PR can't
     silently regress).

@req Rule #59 (Test-the-Tester Discipline)
     + Rule #78 (Hash Stability Under Schema Evolution Discipline)
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import check_hash_stability  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def good_fixture_payload() -> dict:
    """The exact payload + expected hash that ``mission-minimal-v1`` pins."""
    return {
        "id": "test-mission-minimal-v1",
        "kind": "mission_draft",
        "algorithm_version": 1,
        "expected_hash": (
            "9ff7093706f1ae3db7a60f74bcd860923e369a883dfa800574c3d7cf48ddf1b6"
        ),
        "payload": {
            "launchSite": {
                "altM": 0.0,
                "latDeg": 30.0,
                "lonDeg": 30.0,
                "siteName": "TestSite",
            },
            "missionType": "ballistic",
            "targetType": "stationary",
            "visitedPages": [],
        },
    }


def _write_fixtures(tmp_path: Path, fixtures: list) -> Path:
    """Write a fixtures YAML to ``tmp_path`` and return the path."""
    path = tmp_path / "fixtures.yaml"
    path.write_text(
        yaml.safe_dump(
            {"schema_version": 1, "fixtures": fixtures},
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    return path


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_positive_well_formed_fixture_passes(tmp_path, good_fixture_payload):
    """A correctly-shaped fixture with the right hash → [OK]."""
    path = _write_fixtures(tmp_path, [good_fixture_payload])
    results = check_hash_stability.run_checks(path)
    assert len(results) == 1
    r = results[0]
    assert r.ok is True
    assert r.error is None
    assert r.actual_hash == good_fixture_payload["expected_hash"]


def test_negative_drifted_hash_produces_fail(tmp_path, good_fixture_payload):
    """Flipping one byte in ``expected_hash`` produces a [FAIL] result.

    This is the canonical regression scenario — the fixture exists to
    catch a hash that moved unexpectedly. The recomputed actual hash
    must surface alongside the captured one so a maintainer can diff.
    """
    bad = dict(good_fixture_payload)
    # Flip the first hex char from 9 to 0 — guaranteed mismatch.
    bad["expected_hash"] = "0" + good_fixture_payload["expected_hash"][1:]
    path = _write_fixtures(tmp_path, [bad])
    results = check_hash_stability.run_checks(path)
    assert len(results) == 1
    r = results[0]
    assert r.ok is False
    assert r.error is None  # not a structural error
    assert r.actual_hash == good_fixture_payload["expected_hash"]
    assert r.expected_hash != r.actual_hash


def test_missing_field_surfaces_as_structural_error(tmp_path, good_fixture_payload):
    """A fixture missing ``payload`` is reported as a shape error.

    Structural errors are surfaced via ``FixtureResult.error`` (not
    via a false-positive [OK]) so a malformed fixture can't sneak
    past the gate.
    """
    bad = {k: v for k, v in good_fixture_payload.items() if k != "payload"}
    path = _write_fixtures(tmp_path, [bad])
    results = check_hash_stability.run_checks(path)
    assert len(results) == 1
    r = results[0]
    assert r.ok is False
    assert r.error is not None
    assert "missing fields" in r.error
    assert "payload" in r.error


def test_unknown_kind_surfaces_as_explicit_error(tmp_path, good_fixture_payload):
    """A fixture with ``kind: future_thing`` doesn't crash — reports error."""
    bad = dict(good_fixture_payload)
    bad["kind"] = "future_thing"
    path = _write_fixtures(tmp_path, [bad])
    results = check_hash_stability.run_checks(path)
    r = results[0]
    assert r.ok is False
    assert "unknown kind" in (r.error or "").lower()


def test_unknown_algorithm_version_surfaces_loudly(tmp_path, good_fixture_payload):
    """Algorithm version above the supported set raises (then caught + reported)."""
    bad = dict(good_fixture_payload)
    bad["algorithm_version"] = 99  # not implemented
    path = _write_fixtures(tmp_path, [bad])
    results = check_hash_stability.run_checks(path)
    r = results[0]
    assert r.ok is False
    assert "unsupported" in (r.error or "").lower()
    assert "99" in (r.error or "")


def test_malformed_yaml_raises_value_error(tmp_path):
    """YAML that's a list instead of a mapping → ``ValueError``."""
    path = tmp_path / "bad.yaml"
    path.write_text(yaml.safe_dump(["just", "a", "list"]), encoding="utf-8")
    with pytest.raises(ValueError, match="mapping"):
        check_hash_stability.load_fixtures(path)


def test_missing_fixtures_file_raises_file_not_found(tmp_path):
    """Pointing at a non-existent path raises FileNotFoundError."""
    with pytest.raises(FileNotFoundError, match="Rule #78"):
        check_hash_stability.load_fixtures(tmp_path / "nope.yaml")


def test_live_repo_smoke_gate_exits_zero():
    """The real fixtures file in ``docs/system/`` must pass today.

    Catches accidental regressions in the live recipe + fixtures
    before they reach CI."""
    gate = REPO_ROOT / "tools" / "check_hash_stability.py"
    proc = subprocess.run(
        [sys.executable, str(gate), "--check"],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
    )
    assert proc.returncode == 0, (
        f"Live hash-stability gate failed:\n"
        f"STDOUT:\n{proc.stdout}\n"
        f"STDERR:\n{proc.stderr}"
    )
    # Sanity: every fixture currently in the file is OK.
    assert "drift(s) detected" in proc.stdout
    assert "0 drift(s) detected" in proc.stdout


def test_live_repo_json_mode_is_valid_json():
    """``--json`` mode emits parseable JSON with the expected shape."""
    gate = REPO_ROOT / "tools" / "check_hash_stability.py"
    proc = subprocess.run(
        [sys.executable, str(gate), "--json"],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
    )
    assert proc.returncode == 0
    data = json.loads(proc.stdout)
    assert data["ok"] is True
    assert data["failed"] == 0
    assert data["passed"] == data["total"]
    assert data["total"] >= 4  # founding fixture set
    for r in data["results"]:
        assert r["ok"] is True
        assert r["actual_hash"] == r["expected_hash"]
