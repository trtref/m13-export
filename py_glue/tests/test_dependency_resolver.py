"""R7.2.2 — Dependency resolver tests.

Twelve properties this suite enforces on ``tools/dependency_resolver.py``:

  1. **Discovery** — finds the ``*.deps.yaml`` manifest set.
  2. **Resolve correctness** — LQR + EKF15 on mcu produces the right
     source partition.
  3. **Flight-essential invariance** — pyro_arming sources always ship.
  4. **Design-only exclusion** — no design_only source in the build.
  5. **Profile rejection** — UKF15 on mcu raises.
  6. **Profile acceptance** — UKF15 on linux succeeds.
  7. **CLI --list-algorithms** — prints the algorithm IDs.
  8. **CLI --resolve --json** — emits valid JSON with correct keys.
  9. **CLI unknown algorithm** — exit 1 with diagnostic.
  10. **CLI missing --algorithms** — exit 2.
  11. **CLI --list-profiles** — prints mcu, linux, accelerated.
  12. **Tuning artifacts** — LQR includes gain_table binary.

@req SR-DEP-RESOLVER-001
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL = REPO_ROOT / "tools" / "dependency_resolver.py"
SCAN_ROOT = REPO_ROOT / "core_cpp" / "src"


def _load_tool_module():
    module_name = "dependency_resolver_under_test"
    spec = importlib.util.spec_from_file_location(module_name, TOOL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


tool = _load_tool_module()


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(TOOL), *args],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
    )


# ---------------------------------------------------------------------------
# 1. Discovery
# ---------------------------------------------------------------------------
def test_discover_finds_manifests():
    manifests = tool.discover_manifests(SCAN_ROOT)
    # Smoke floor — the inventory grows/consolidates over time; assert it is
    # discovered at all + carries the key algorithms, not an exact count.
    assert len(manifests) >= 100
    algo_ids = {m["algorithm"] for m in manifests}
    assert "lqr_controller" in algo_ids
    assert "pyro_arming" in algo_ids
    assert "ukf15" in algo_ids


# ---------------------------------------------------------------------------
# 2. Resolve LQR + EKF15 on mcu
# ---------------------------------------------------------------------------
def test_resolve_lqr_ekf15_mcu():
    manifests = tool.discover_manifests(SCAN_ROOT)
    result = tool.resolve(["lqr_controller", "ekf15"], "mcu", manifests)
    assert "core_cpp/src/gnc/lqr_controller.cpp" in result.flight_optional
    assert "core_cpp/src/gnc/lqr_scheduler.cpp" in result.flight_optional
    assert "core_cpp/src/nav/ekf15.cpp" in result.flight_optional
    assert "core_cpp/src/math/quaternion.cpp" in result.flight_essential
    assert "core_cpp/src/nav/wmm.cpp" in result.flight_essential
    assert result.total_sources == len(result.flight_essential) + len(result.flight_optional)


# ---------------------------------------------------------------------------
# 3. Flight-essential always included
# ---------------------------------------------------------------------------
def test_resolve_includes_flight_essential():
    manifests = tool.discover_manifests(SCAN_ROOT)
    result = tool.resolve(["lqr_controller"], "mcu", manifests)
    assert "core_cpp/src/safety/pyro_arming.cpp" in result.flight_essential
    assert "core_cpp/src/safety/pyro_controller.cpp" in result.flight_essential


# ---------------------------------------------------------------------------
# 4. No design_only sources in the build output
# ---------------------------------------------------------------------------
def test_resolve_excludes_design_only():
    manifests = tool.discover_manifests(SCAN_ROOT)
    result = tool.resolve(["lqr_controller"], "mcu", manifests)
    all_included = set(result.flight_essential + result.flight_optional)
    for m in manifests:
        for dep in m.get("transitive_deps", []):
            if dep.get("category") == "design_only":
                assert dep["path"] not in all_included, (
                    f"design_only source {dep['path']} leaked into build"
                )


# ---------------------------------------------------------------------------
# 5. UKF15 on mcu → error
# ---------------------------------------------------------------------------
def test_resolve_rejects_ukf15_on_mcu():
    manifests = tool.discover_manifests(SCAN_ROOT)
    with pytest.raises(tool.DependencyResolverError, match="mcu"):
        tool.resolve(["ukf15"], "mcu", manifests)


# ---------------------------------------------------------------------------
# 6. UKF15 on linux → OK
# ---------------------------------------------------------------------------
def test_resolve_ukf15_on_linux():
    manifests = tool.discover_manifests(SCAN_ROOT)
    result = tool.resolve(["ukf15"], "linux", manifests)
    assert "core_cpp/src/nav/ukf15.cpp" in result.flight_optional
    assert "core_cpp/src/math/quaternion.cpp" in result.flight_essential


# ---------------------------------------------------------------------------
# 7. CLI --list-algorithms
# ---------------------------------------------------------------------------
def test_list_algorithms_cli():
    result = _run_cli("--list-algorithms")
    assert result.returncode == 0, result.stderr
    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    assert len(lines) >= 100
    assert "lqr_controller" in lines
    assert "pyro_arming" in lines
    assert "ukf15" in lines


# ---------------------------------------------------------------------------
# 8. CLI --resolve --json
# ---------------------------------------------------------------------------
def test_resolve_cli_json_output():
    result = _run_cli(
        "--resolve", "--algorithms", "lqr_controller", "--profile", "mcu", "--json"
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert "flight_essential" in payload
    assert "flight_optional" in payload
    assert "excluded" in payload
    assert "tuning_artifacts" in payload
    assert payload["total_sources"] > 0
    assert "core_cpp/src/gnc/lqr_controller.cpp" in payload["flight_optional"]


# ---------------------------------------------------------------------------
# 9. Unknown algorithm → exit 1
# ---------------------------------------------------------------------------
def test_resolve_unknown_algorithm_cli():
    result = _run_cli(
        "--resolve", "--algorithms", "nonexistent_algo", "--profile", "mcu"
    )
    assert result.returncode == 1
    assert "nonexistent_algo" in result.stderr


# ---------------------------------------------------------------------------
# 10. --resolve without --algorithms → exit 2
# ---------------------------------------------------------------------------
def test_resolve_missing_algorithms_cli():
    result = _run_cli("--resolve", "--profile", "mcu")
    assert result.returncode == 2


# ---------------------------------------------------------------------------
# 11. CLI --list-profiles
# ---------------------------------------------------------------------------
def test_list_profiles_cli():
    result = _run_cli("--list-profiles")
    assert result.returncode == 0, result.stderr
    lines = {line.strip() for line in result.stdout.splitlines() if line.strip()}
    assert lines == {"mcu", "linux", "accelerated"}


# ---------------------------------------------------------------------------
# 12. Tuning artifacts
# ---------------------------------------------------------------------------
def test_resolve_lqr_includes_tuning_artifact():
    manifests = tool.discover_manifests(SCAN_ROOT)
    result = tool.resolve(["lqr_controller"], "mcu", manifests)
    assert "data/gain_tables/lqr_attitude_default.bin" in result.tuning_artifacts
