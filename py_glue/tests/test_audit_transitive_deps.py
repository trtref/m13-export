"""J-R7.6.1 — Tests for tools/audit_transitive_deps.py.
@req SR-DEPS-AUDIT-001
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL = REPO_ROOT / "tools" / "audit_transitive_deps.py"


def _run(mode: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(TOOL), mode],
        capture_output=True, text=True, cwd=str(REPO_ROOT),
    )


def test_check_mode_exits_zero():
    r = _run("--check")
    assert r.returncode == 0, f"Audit failed:\n{r.stdout}"
    assert "OK" in r.stdout


def test_report_mode_exits_zero():
    r = _run("--report")
    assert r.returncode == 0, f"Audit report failed:\n{r.stdout}"
    assert "OK" in r.stdout or "consistent" in r.stdout


def test_json_mode_returns_empty_list():
    r = _run("--json")
    assert r.returncode == 0
    data = json.loads(r.stdout)
    assert isinstance(data, list)
    assert len(data) == 0, f"Unexpected gaps: {data}"


def test_json_output_is_valid_json():
    r = _run("--json")
    data = json.loads(r.stdout)
    assert isinstance(data, list)


def test_tool_importable():
    sys.path.insert(0, str(REPO_ROOT / "tools"))
    try:
        import audit_transitive_deps as atd
        assert callable(atd.audit_all)
        assert callable(atd.audit_manifest)
    finally:
        sys.path.pop(0)


def test_audit_all_returns_list():
    sys.path.insert(0, str(REPO_ROOT / "tools"))
    try:
        import audit_transitive_deps as atd
        gaps = atd.audit_all()
        assert isinstance(gaps, list)
        assert len(gaps) == 0, f"Unexpected gaps: {gaps}"
    finally:
        sys.path.pop(0)


def test_flight_essential_cpps_populated():
    sys.path.insert(0, str(REPO_ROOT / "tools"))
    try:
        import audit_transitive_deps as atd
        essentials = atd._flight_essential_cpps()
        assert len(essentials) > 30
    finally:
        sys.path.pop(0)


def test_header_to_src_map_populated():
    sys.path.insert(0, str(REPO_ROOT / "tools"))
    try:
        import audit_transitive_deps as atd
        atd._build_header_to_src_map()
        assert len(atd._HEADER_TO_SRC) > 50
    finally:
        sys.path.pop(0)


def test_h_infinity_has_ltr_recovery_dep():
    import yaml
    yaml_path = REPO_ROOT / "core_cpp" / "src" / "gnc" / "h_infinity_controller.deps.yaml"
    with open(yaml_path) as f:
        data = yaml.safe_load(f)
    dep_paths = {d["path"] for d in data.get("transitive_deps", [])}
    assert "core_cpp/src/design/ltr_recovery.cpp" in dep_paths


def test_imm_has_ekf15_dep():
    import yaml
    yaml_path = REPO_ROOT / "core_cpp" / "src" / "nav" / "imm.deps.yaml"
    with open(yaml_path) as f:
        data = yaml.safe_load(f)
    dep_paths = {d["path"] for d in data.get("transitive_deps", [])}
    assert "core_cpp/src/nav/ekf15.cpp" in dep_paths


def test_seeker_model_has_gimbal_and_scene_deps():
    import yaml
    yaml_path = REPO_ROOT / "core_cpp" / "src" / "gnc" / "seeker_model.deps.yaml"
    with open(yaml_path) as f:
        data = yaml.safe_load(f)
    dep_paths = {d["path"] for d in data.get("transitive_deps", [])}
    assert "core_cpp/src/gnc/gimbal_control.cpp" in dep_paths
    assert "core_cpp/src/gnc/scene_matcher.cpp" in dep_paths
