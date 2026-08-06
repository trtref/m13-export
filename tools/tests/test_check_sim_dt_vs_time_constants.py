# SPDX-License-Identifier: Apache-2.0
"""Contract tests for ``tools/check_sim_dt_vs_time_constants.py`` (J-R7.CH1.D).

Locks the behaviour of the Zarchan Ch.1 «sim_dt vs τ_min» CI gate that
closes GAP D of ``ZARCHAN_CH1_CLOSURE_PLAN.md``. The gate enforces
``sim_dt ≤ τ_min / k_factor`` across every preset in the rocket SSOT,
with ``k_factor = 5`` (Ch.1 «several times smaller» — conservative).

Pattern mirrors ``tools/tests/test_check_gain_table_gates.py``: the gate
script lives in ``tools/`` and is not a package, so it is loaded by
file path. Each test materialises a fake preset triplet under
``tmp_path`` (catalog root / preset / ``rocket_properties.yaml`` +
``hardware.yaml``) and invokes either the ``scan_preset`` helper or the
``main`` CLI directly.

The 8 tests pin:

  1. ``test_no_time_constants_passes`` — preset with no τ fields
     passes vacuously (Rule #38 honest emptiness).
  2. ``test_sim_dt_5x_smaller_than_tau_passes`` — ratio = 5 exactly →
     limit met (boundary case).
  3. ``test_sim_dt_2x_smaller_than_tau_fails`` — ratio = 2 → fails
     with the Zarchan-citing error message.
  4. ``test_actuator_tau_list_takes_min`` — ``tau_servo_per_fin: [.001,
     .005, .003]`` → uses 0.001 s as τ_min.
  5. ``test_cutoff_hz_converts_to_tau`` — ``imu_lpf_cutoff_hz: 100`` →
     τ = 1/(2π × 100) ≈ 1.59 ms; sim_dt = 0.01 s fails (10 ms ≫
     1.59/5 = 0.318 ms).
  6. ``test_default_sim_dt_used_when_unspecified`` — preset without
     ``recommended_mission.sim_dt_s`` → uses the system default
     0.01 s (mirrors ``RunRequest.dt``).
  7. ``test_waiver_skips_preset`` — preset with a violation but matching
     waiver entry → no active violation reported.
  8. ``test_report_flag_exit_code_zero`` — ``--report`` returns exit 0
     even on a known violation (advisory mode), distinguishing it from
     the ``--check`` (default) blocking exit code 1.

@req J-R7.CH1.D (Zarchan Ch.1 sim_dt vs τ_min enforcement gap closure)
@req Rule #34 (Approximation Fidelity Contract — runtime data side)
@req Rule #38 (Inspection Verdict — honest emptiness + honest violations)
"""
from __future__ import annotations

import importlib.util
import math
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOLS = _REPO_ROOT / "tools"


def _load_tool(name: str):
    """Import a ``tools/<name>.py`` module by file path."""
    path = _TOOLS / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_test_{name}", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gate = _load_tool("check_sim_dt_vs_time_constants")


# ---------------------------------------------------------------------------
# Fixture helpers — build a minimal preset triplet under ``tmp_path``.
#
# Layout:
#   <tmp>/<catalog>/<preset_id>/rocket_properties.yaml
#   <tmp>/<catalog>/<preset_id>/hardware.yaml
#   (stages subfolders + a waiver YAML are added by tests that need them)
# ---------------------------------------------------------------------------
_MINIMAL_ROCKET_YAML = (
    "schema_version:\n  major: 2\n  minor: 0\n"
    "meta:\n  id: {preset_id}\n"
)


def _write_preset(
    catalog_dir: Path,
    preset_id: str,
    *,
    sim_dt_s: float | None = None,
    hardware_yaml: str | None = None,
) -> Path:
    """Materialise a preset on disk and return its directory.

    ``sim_dt_s``: when None → no ``recommended_mission`` block written
    (so the gate falls back to the system default). When set → an
    ``recommended_mission.sim_dt_s`` block is added.

    ``hardware_yaml``: raw YAML text for the sibling ``hardware.yaml``.
    When None, no ``hardware.yaml`` is created (the preset has zero
    declared time constants — vacuous-pass case).
    """
    preset_dir = catalog_dir / preset_id
    preset_dir.mkdir(parents=True, exist_ok=True)

    body = _MINIMAL_ROCKET_YAML.format(preset_id=preset_id)
    if sim_dt_s is not None:
        body += (
            "recommended_mission:\n"
            f"  sim_dt_s: {sim_dt_s}\n"
        )
    (preset_dir / "rocket_properties.yaml").write_text(body, encoding="utf-8")

    if hardware_yaml is not None:
        (preset_dir / "hardware.yaml").write_text(
            hardware_yaml, encoding="utf-8"
        )

    return preset_dir


def _empty_catalog(tmp_path: Path) -> Path:
    """Create an empty catalog root — used to verify vacuous passes
    and to anchor per-test fixtures."""
    root = tmp_path / "catalog"
    root.mkdir()
    return root


# ───────────────────────────────────────────────────────────────────────────
# 1. Vacuous pass — preset declares no τ fields
# ───────────────────────────────────────────────────────────────────────────
def test_no_time_constants_passes(tmp_path: Path) -> None:
    """A preset without ``hardware.yaml`` (or with one that declares no
    τ fields) cannot be checked, so the gate passes it vacuously
    (Rule #38 — honest emptiness, NOT a silent fudge).
    """
    catalog = _empty_catalog(tmp_path)
    _write_preset(catalog, "fixture_no_hw")  # no hardware.yaml at all
    rc = gate.main([
        "--catalog-root", str(catalog),
        "--waiver", str(tmp_path / "missing_waiver.yaml"),
        "--check",
    ])
    assert rc == 0
    # And a preset that DOES have hardware.yaml but no τ fields also passes.
    _write_preset(
        catalog, "fixture_hw_no_tau",
        hardware_yaml=(
            "actuator:\n"
            "  type: passive\n"
            "  n_actuators: 0\n"
            "  delta_max: 20.0\n"
        ),
    )
    rc = gate.main([
        "--catalog-root", str(catalog),
        "--waiver", str(tmp_path / "missing_waiver.yaml"),
        "--check",
    ])
    assert rc == 0


# ───────────────────────────────────────────────────────────────────────────
# 2-3. Boundary tests — ratio = 5 exactly passes, ratio < 5 fails
# ───────────────────────────────────────────────────────────────────────────
def test_sim_dt_5x_smaller_than_tau_passes(tmp_path: Path) -> None:
    """sim_dt = τ/5 exactly → limit met → PASS. Pins the inclusive
    boundary documented in ``check_preset`` (``sim_dt <= limit``)."""
    catalog = _empty_catalog(tmp_path)
    _write_preset(
        catalog, "fixture_ok",
        sim_dt_s=0.001,
        hardware_yaml="actuator:\n  tau_servo: 0.005\n",
    )
    rc = gate.main([
        "--catalog-root", str(catalog),
        "--waiver", str(tmp_path / "missing_waiver.yaml"),
        "--check",
    ])
    assert rc == 0


def test_sim_dt_2x_smaller_than_tau_fails(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """sim_dt = τ/2 (= 2× too coarse for k=5) → fails. The error
    message MUST cite Zarchan Ch.1 page 5 verbatim per the J-R7.CH1.D
    brief.
    """
    catalog = _empty_catalog(tmp_path)
    _write_preset(
        catalog, "fixture_violating",
        sim_dt_s=0.005,
        hardware_yaml="actuator:\n  tau_servo: 0.01\n",
    )
    rc = gate.main([
        "--catalog-root", str(catalog),
        "--waiver", str(tmp_path / "missing_waiver.yaml"),
        "--check",
    ])
    assert rc == 1
    captured = capsys.readouterr().out
    assert "fixture_violating" in captured
    # The Ch.1 anchor is the gate's identity — every violation
    # message must carry it.
    assert "Zarchan Ch.1" in captured
    assert "page 5" in captured
    # And the «several times smaller» quote must appear so the
    # operator gets the verbatim rule, not a paraphrase.
    assert "several times smaller" in captured


# ───────────────────────────────────────────────────────────────────────────
# 4. List-valued τ takes min positive (per-fin variation)
# ───────────────────────────────────────────────────────────────────────────
def test_actuator_tau_list_takes_min(tmp_path: Path) -> None:
    """A list-valued τ field (``tau_servo_per_fin: [.001, .005, .003]``)
    must collapse to the smallest POSITIVE element (= 0.001 s) so the
    binding pole is correctly identified. Mirrors the live Qabthah1
    pattern (4-element per-fin τ vector).
    """
    catalog = _empty_catalog(tmp_path)
    preset_dir = _write_preset(
        catalog, "fixture_per_fin",
        sim_dt_s=0.01,
        hardware_yaml=(
            "actuator:\n"
            "  tau_servo: 0.03\n"
            "  tau_servo_per_fin: [0.001, 0.005, 0.003]\n"
        ),
    )
    # Direct ``scan_preset`` call so the test can introspect τ_min.
    sim_dt, taus = gate.scan_preset(preset_dir)
    assert sim_dt == pytest.approx(0.01)
    # Every list element AND the scalar tau_servo are captured.
    assert min(taus.values()) == pytest.approx(0.001)
    # And the gate fires because 0.01 > 0.001/5 = 0.0002.
    rc = gate.main([
        "--catalog-root", str(catalog),
        "--waiver", str(tmp_path / "missing_waiver.yaml"),
        "--check",
    ])
    assert rc == 1


# ───────────────────────────────────────────────────────────────────────────
# 5. Cutoff frequency conversion τ = 1 / (2π × f_c)
# ───────────────────────────────────────────────────────────────────────────
def test_cutoff_hz_converts_to_tau(tmp_path: Path) -> None:
    """A field named ``imu_lpf_cutoff_hz: 100`` must convert to
    τ = 1 / (2π × 100) ≈ 1.5915 ms via the first-order roll-off
    relation. sim_dt = 0.01 s (≫ 1.5915/5 = 0.318 ms) must fail.
    """
    catalog = _empty_catalog(tmp_path)
    preset_dir = _write_preset(
        catalog, "fixture_cutoff",
        sim_dt_s=0.01,
        hardware_yaml=(
            "sensors:\n"
            "  imu_lpf_cutoff_hz: 100\n"
        ),
    )
    sim_dt, taus = gate.scan_preset(preset_dir)
    assert sim_dt == pytest.approx(0.01)
    # The captured τ should be 1/(2π·100) within float tolerance.
    assert len(taus) == 1
    only_tau = next(iter(taus.values()))
    assert only_tau == pytest.approx(1.0 / (2.0 * math.pi * 100.0), rel=1e-9)
    rc = gate.main([
        "--catalog-root", str(catalog),
        "--waiver", str(tmp_path / "missing_waiver.yaml"),
        "--check",
    ])
    assert rc == 1


# ───────────────────────────────────────────────────────────────────────────
# 6. System-default sim_dt fall-back when recommended_mission is absent
# ───────────────────────────────────────────────────────────────────────────
def test_default_sim_dt_used_when_unspecified(tmp_path: Path) -> None:
    """A preset without ``recommended_mission.sim_dt_s`` must fall back
    to the system default (``RunRequest.dt = 0.01 s``). Verified by
    setting a τ that PASSES the default but would FAIL a coarser one,
    and by introspecting ``scan_preset``'s returned sim_dt.
    """
    catalog = _empty_catalog(tmp_path)
    preset_dir = _write_preset(
        catalog, "fixture_default_dt",
        # sim_dt_s deliberately omitted → must default to 0.01.
        hardware_yaml="actuator:\n  tau_servo: 0.08\n",
    )
    sim_dt, _ = gate.scan_preset(preset_dir)
    assert sim_dt == pytest.approx(0.01)  # the documented default
    # And the gate must pass: 0.01 ≤ 0.08/5 = 0.016.
    rc = gate.main([
        "--catalog-root", str(catalog),
        "--waiver", str(tmp_path / "missing_waiver.yaml"),
        "--check",
    ])
    assert rc == 0


# ───────────────────────────────────────────────────────────────────────────
# 7. Waiver skips a known violation
# ───────────────────────────────────────────────────────────────────────────
def test_waiver_skips_preset(tmp_path: Path) -> None:
    """A preset whose violation is documented in
    ``SIM_DT_WAIVER.yaml`` must be skipped (no active violation
    reported), and the gate must exit 0. The waiver file path is
    passed explicitly via ``--waiver`` to keep the test hermetic.
    """
    catalog = _empty_catalog(tmp_path)
    _write_preset(
        catalog, "fixture_waived",
        sim_dt_s=0.01,
        hardware_yaml="actuator:\n  tau_servo: 0.02\n",
    )
    waiver_path = tmp_path / "waiver.yaml"
    waiver_path.write_text(
        "schema_version: 1\n"
        "waivers:\n"
        "  - preset_id: fixture_waived\n"
        "    sim_dt_s: 0.01\n"
        "    tau_min_s: 0.02\n"
        "    reason: Test waiver for unit fixture.\n"
        "    added_in: TEST\n"
        "    remove_by_session: TEST.followup\n",
        encoding="utf-8",
    )
    # Without the waiver the gate fails (control).
    rc_without = gate.main([
        "--catalog-root", str(catalog),
        "--waiver", str(tmp_path / "missing_waiver.yaml"),
        "--check",
    ])
    assert rc_without == 1
    # With the waiver the gate passes (test).
    rc_with = gate.main([
        "--catalog-root", str(catalog),
        "--waiver", str(waiver_path),
        "--check",
    ])
    assert rc_with == 0


# ───────────────────────────────────────────────────────────────────────────
# 8. --report flag downgrades exit code on the SAME violating input
# ───────────────────────────────────────────────────────────────────────────
def test_report_flag_exit_code_zero(tmp_path: Path) -> None:
    """The same violating fixture must exit 1 under ``--check`` and
    exit 0 under ``--report`` (advisory mode). This pins the
    two-mode contract so a future audit can flip a gate from
    advisory to strict by changing exactly the flag.
    """
    catalog = _empty_catalog(tmp_path)
    _write_preset(
        catalog, "fixture_advisory",
        sim_dt_s=0.01,
        hardware_yaml="actuator:\n  tau_servo: 0.02\n",
    )
    waiver_path = tmp_path / "missing_waiver.yaml"
    rc_check = gate.main([
        "--catalog-root", str(catalog),
        "--waiver", str(waiver_path),
        "--check",
    ])
    assert rc_check == 1
    rc_report = gate.main([
        "--catalog-root", str(catalog),
        "--waiver", str(waiver_path),
        "--report",
    ])
    assert rc_report == 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
