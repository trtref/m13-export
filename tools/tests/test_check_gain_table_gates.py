# SPDX-License-Identifier: Apache-2.0
"""Contract tests for the J-GS.2.4 + J-GS.2.5 gain-table CI gates.

Locks the behaviour of:
  * ``tools/check_gain_table_parity.py``      (J-GS.2.4 / Rule #14)
  * ``tools/check_gain_table_derived.py``     (J-GS.2.5 / Rule #18)
  * ``tools/check_gain_table_lipschitz.py``   (J-GS.2.5)
  * ``tools/check_gain_table_envelope.py``    (J-GS.2.5 / Rule #32)

The four gate scripts live in ``tools/`` and are not a package, so they are
loaded by file path (mirrors the J-GNC.2.5 test pattern in
``py_glue/tests/test_check_recommended_gnc_gates.py``).

Each gate gets at least:
  * a "happy path" test  (valid fixture → exit 0 under ``--check``)
  * a "broken" test      (intentionally bad fixture → exit 1 under ``--check``;
                          identical input under ``--report`` → exit 0)
  * a "vacuous pass" test (empty tree → exit 0 + the Rule #38 message)

@req SR-DSN-GAIN-SCHEDULE-PARITY-001
@req SR-DSN-GAIN-SCHEDULE-DERIVED-001
@req SR-DSN-GAIN-SCHEDULE-LIPSCHITZ-001
@req SR-DSN-GAIN-SCHEDULE-ENVELOPE-001
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import importlib.util
import json
import os
from pathlib import Path
from typing import Any

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOLS = _REPO_ROOT / "tools"


def _load_tool(name: str):
    """Import a tools/<name>.py module by file path (no PYTHONPATH dance)."""
    path = _TOOLS / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_test_{name}", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


parity = _load_tool("check_gain_table_parity")
derived = _load_tool("check_gain_table_derived")
lipschitz = _load_tool("check_gain_table_lipschitz")
envelope = _load_tool("check_gain_table_envelope")


# ---------------------------------------------------------------------------
# Fixture helper — writes a minimal `rocket_properties.yaml` + matching
# `gain_table.json` + `gain_table.bin` triplet under `<catalog>/<rocket_id>/`.
# The optional `broken` knob deliberately corrupts one field at a time so
# tests can pin which check fired.
# ---------------------------------------------------------------------------
def _isoformat_utc(timestamp: float) -> str:
    return _dt.datetime.fromtimestamp(timestamp, tz=_dt.timezone.utc).isoformat()


def _write_fake_gain_table(
    catalog_dir: Path,
    rocket_id: str,
    *,
    mach_axis: tuple[float, ...] = (0.5, 1.0, 1.5),
    alt_axis: tuple[float, ...] = (0.0, 5000.0),
    controller_kind: str = "lqr",
    derived_by: str = "tools/build_gain_schedule.py",
    derived_from: tuple[str, ...] = ("aero_coeffs.csv",),
    broken: str | None = None,
    extra_overrides: dict[str, Any] | None = None,
    anchor_overrides: dict[tuple[int, int], dict[str, Any]] | None = None,
) -> Path:
    """Materialise a fake rocket on disk and return its directory.

    ``broken`` valid values (each isolates a single failure mode):
      * ``"sha"``               — corrupt sidecar.sha256
      * ``"mach_count"``        — sidecar mach_count doesn't match axis length
      * ``"derived_false"``     — derived=false marker
      * ``"derived_by_bogus"``  — derived_by names an unknown generator
      * ``"derived_from_miss"`` — derived_from points at a non-existent file
      * ``"stale"``             — derived_at predates the aero CSV mtime
      * ``"mach_axis_oor"``     — mach_axis values exceed [-100, +100] (used
                                  by the envelope tests with custom bounds)
    """
    rocket_dir = catalog_dir / rocket_id
    rocket_dir.mkdir(parents=True, exist_ok=True)

    (rocket_dir / "rocket_properties.yaml").write_text(
        "schema_version:\n  major: 2\n  minor: 0\nmeta:\n  id: " + rocket_id + "\n",
        encoding="utf-8",
    )

    # Always create the aero file so derived_from resolves cleanly, unless
    # the test wants a missing source.
    aero_csv = rocket_dir / "aero_coeffs.csv"
    aero_csv.write_text(
        "Mach,alpha_deg,CN,Cm,Ca\n0.5,0,0,0,0.3\n1.0,0,0,0,0.3\n",
        encoding="utf-8",
    )

    # Synthesise anchors. For LQR every K cell scales mildly with i_mach +
    # i_alt so the Lipschitz gate has something to bound. The anchor_overrides
    # knob lets a test inject a 5x jump on a single cell to trigger the gate.
    anchors: list[dict[str, Any]] = []
    for i, m in enumerate(mach_axis):
        for j, a in enumerate(alt_axis):
            if controller_kind == "lqr":
                base_payload: dict[str, Any] = {
                    "i_mach": i, "i_alt": j, "mach": m, "altitude_m": a,
                    "K": [[0.1 * (i + 1) + 0.05 * (j + 1)] * 6 for _ in range(3)],
                    "P": [[0.1] * 6 for _ in range(6)],
                }
            elif controller_kind == "three-loop":
                base_payload = {
                    "i_mach": i, "i_alt": j, "mach": m, "altitude_m": a,
                    "k_a": 1.0 + 0.1 * i,
                    "k_q": 1.0,
                    "k_d": 0.5,
                    "k_roll": 0.05,
                    "moment_max": [0.5, 5.0, 5.0],
                }
            elif controller_kind == "h-infinity":
                base_payload = {
                    "i_mach": i, "i_alt": j, "mach": m, "altitude_m": a,
                    "A_K": [[0.1 * (i + 1)] * 3 for _ in range(3)],
                    "B_K": [[0.05 * (j + 1)] * 3 for _ in range(3)],
                    "C_K": [[0.1] * 3 for _ in range(3)],
                    "D_K": [[0.01] * 3 for _ in range(3)],
                }
            else:
                base_payload = {
                    "i_mach": i, "i_alt": j, "mach": m, "altitude_m": a,
                }
            if anchor_overrides and (i, j) in anchor_overrides:
                base_payload.update(anchor_overrides[(i, j)])
            anchors.append(base_payload)

    # Binary content is opaque to the gate; we keep it small + deterministic.
    binary_bytes = b"\x00" * 100
    actual_sha = hashlib.sha256(binary_bytes).hexdigest()
    if broken == "sha":
        sha = "deadbeef" * 8  # plausible-looking but wrong
    else:
        sha = actual_sha

    sidecar: dict[str, Any] = {
        "schema_version": 1,
        "controller_kind": controller_kind,
        "path": "gain_table.bin",
        "mach_axis": list(mach_axis),
        "altitude_axis_m": list(alt_axis),
        "mach_count": len(mach_axis) if broken != "mach_count" else len(mach_axis) + 1,
        "altitude_count": len(alt_axis),
        "anchor_count": len(mach_axis) * len(alt_axis),
        "success_count": len(anchors),
        "failure_count": 0,
        "design_params": {
            "q_attitude": 2.0, "q_rate": 0.1, "r_scale": 0.1, "dt": 0.01,
        },
        "derived": True if broken != "derived_false" else False,
        "derived_at": _isoformat_utc(aero_csv.stat().st_mtime + 1.0),
        "derived_by": (
            derived_by
            if broken != "derived_by_bogus"
            else "tools/hand_edited.py"
        ),
        "derived_from": (
            list(derived_from)
            if broken != "derived_from_miss"
            else ["does_not_exist.csv"]
        ),
        "sha256": sha,
        "anchors": anchors,
    }
    if extra_overrides:
        sidecar.update(extra_overrides)

    (rocket_dir / "gain_table.json").write_text(
        json.dumps(sidecar, indent=2), encoding="utf-8"
    )
    (rocket_dir / "gain_table.bin").write_bytes(binary_bytes)

    if broken == "stale":
        # Push the aero CSV's mtime AFTER the cached derived_at. The gate
        # treats a tied timestamp as still-fresh, so the bump must clear the
        # 1-second buffer we baked into derived_at above.
        future_ts = aero_csv.stat().st_mtime + 1_000.0
        os.utime(aero_csv, (future_ts, future_ts))

    return rocket_dir


def _make_empty_catalog(tmp_path: Path) -> Path:
    """Create the catalog root layout without any rockets — used for the
    vacuous-pass tests (Rule #38 honest emptiness)."""
    root = tmp_path / "catalog"
    root.mkdir()
    return root


# ───────────────────────────────────────────────────────────────────────────
# parity gate
# ───────────────────────────────────────────────────────────────────────────
def test_parity_happy_path_passes(tmp_path: Path) -> None:
    catalog = tmp_path / "catalog"
    _write_fake_gain_table(catalog, "aim9_lite")
    assert parity.main(["--catalog-root", str(catalog), "--check"]) == 0


def test_parity_sha_mismatch_fails(tmp_path: Path) -> None:
    catalog = tmp_path / "catalog"
    _write_fake_gain_table(catalog, "aim9_lite", broken="sha")
    # blocking mode
    assert parity.main(["--catalog-root", str(catalog), "--check"]) == 1
    # advisory mode downgrades the same drift to exit 0
    assert parity.main(["--catalog-root", str(catalog), "--report"]) == 0


def test_parity_axis_count_mismatch_fails(tmp_path: Path) -> None:
    catalog = tmp_path / "catalog"
    _write_fake_gain_table(catalog, "aim9_lite", broken="mach_count")
    assert parity.main(["--catalog-root", str(catalog), "--check"]) == 1


def test_parity_vacuous_pass_on_empty_tree(tmp_path: Path) -> None:
    root = _make_empty_catalog(tmp_path)
    # No rocket folders at all → Rule #38 vacuous PASS.
    assert parity.main(["--catalog-root", str(root), "--check"]) == 0


def test_parity_gate_vacuous_pass_for_three_loop_without_binary(
    tmp_path: Path,
) -> None:
    """J-GS.VERIFY.F2 regression — a three-loop sidecar with no gain_table.bin
    must pass the SHA256 check vacuously (the JTLS binary writer is J-GS.1.9
    scope; until it lands, three-loop schedules ship JSON-only). LQR's
    behaviour is unchanged: a missing LQR binary still fails the gate.
    """
    catalog = tmp_path / "catalog"
    # 1. Three-loop sidecar with no binary + no sha256 → vacuous PASS.
    rocket_dir = _write_fake_gain_table(
        catalog, "tomahawk_lite_test", controller_kind="three-loop",
    )
    (rocket_dir / "gain_table.bin").unlink()
    sidecar_path = rocket_dir / "gain_table.json"
    sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
    sidecar.pop("sha256", None)
    sidecar_path.write_text(json.dumps(sidecar, indent=2), encoding="utf-8")
    assert parity.main(["--catalog-root", str(catalog), "--check"]) == 0

    # 2. Three-loop sidecar with sha256 BUT no binary → VIOLATION (the cache
    #    is lying about an artifact it cannot prove). This is the converse of
    #    the vacuous-pass case and protects against a sloppy generator that
    #    leaves a stale hash behind after deleting the binary.
    sidecar["sha256"] = "deadbeef" * 8
    sidecar_path.write_text(json.dumps(sidecar, indent=2), encoding="utf-8")
    assert parity.main(["--catalog-root", str(catalog), "--check"]) == 1
    # And under --report the same drift downgrades to exit 0.
    assert parity.main(["--catalog-root", str(catalog), "--report"]) == 0


def test_parity_gate_lqr_missing_binary_still_fails(tmp_path: Path) -> None:
    """J-GS.VERIFY.F2 regression — LQR must NOT benefit from the three-loop
    vacuous pass: the LQR JGTB binary writer is the canonical path today, so
    a missing gain_table.bin under controller_kind=lqr remains a violation
    (catches a forgotten ``--write`` flag or a broken build).
    """
    catalog = tmp_path / "catalog"
    rocket_dir = _write_fake_gain_table(catalog, "aim9_lite_test")  # default = lqr
    (rocket_dir / "gain_table.bin").unlink()
    assert parity.main(["--catalog-root", str(catalog), "--check"]) == 1


# ───────────────────────────────────────────────────────────────────────────
# derived gate
# ───────────────────────────────────────────────────────────────────────────
def test_derived_happy_path_passes(tmp_path: Path) -> None:
    catalog = tmp_path / "catalog"
    _write_fake_gain_table(catalog, "aim9_lite")
    assert derived.main(["--catalog-root", str(catalog), "--check"]) == 0


def test_derived_false_marker_fails(tmp_path: Path) -> None:
    catalog = tmp_path / "catalog"
    _write_fake_gain_table(catalog, "aim9_lite", broken="derived_false")
    assert derived.main(["--catalog-root", str(catalog), "--check"]) == 1


def test_derived_unknown_generator_fails(tmp_path: Path) -> None:
    catalog = tmp_path / "catalog"
    _write_fake_gain_table(catalog, "aim9_lite", broken="derived_by_bogus")
    assert derived.main(["--catalog-root", str(catalog), "--check"]) == 1


def test_derived_missing_source_fails(tmp_path: Path) -> None:
    catalog = tmp_path / "catalog"
    _write_fake_gain_table(catalog, "aim9_lite", broken="derived_from_miss")
    assert derived.main(["--catalog-root", str(catalog), "--check"]) == 1


def test_derived_stale_vs_aero_fails(tmp_path: Path) -> None:
    catalog = tmp_path / "catalog"
    _write_fake_gain_table(catalog, "aim9_lite", broken="stale")
    assert derived.main(["--catalog-root", str(catalog), "--check"]) == 1
    # Report mode keeps the diagnostic but doesn't fail.
    assert derived.main(["--catalog-root", str(catalog), "--report"]) == 0


def test_derived_vacuous_pass_on_empty_tree(tmp_path: Path) -> None:
    root = _make_empty_catalog(tmp_path)
    assert derived.main(["--catalog-root", str(root), "--check"]) == 0


def test_derived_gate_handles_repo_relative_paths(tmp_path: Path) -> None:
    """J-GS.VERIFY.F3 regression — the derived gate must resolve
    ``derived_from`` entries written by *either* generator family:

      * rocket-relative form (``aero_coeffs.csv``)     — J-GS.1.5 batch builder
      * repo-relative   form (``rockets/<id>/aero…``)  — gnc_design_campaign
      * absolute paths                                 — sandbox-test sidecars

    Before the fix the gate joined ``rocket_dir / entry`` unconditionally, so
    a repo-relative entry produced a double-prefix path that never existed
    and surfaced as a false "path missing" violation.
    """
    catalog = tmp_path / "catalog"
    rocket_dir = _write_fake_gain_table(catalog, "aim9_lite_test")
    sidecar_path = rocket_dir / "gain_table.json"

    aero_csv = rocket_dir / "aero_coeffs.csv"  # always created by the helper
    # Express the SAME aero file as a path relative to the catalog root (the
    # "repo root" for this test). The gate must accept this and resolve it
    # via the REPO_ROOT-relative strategy without falsely flagging it.
    repo_relative = aero_csv.relative_to(catalog)
    assert "/" in str(repo_relative)  # sanity: it really is repo-relative

    sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
    sidecar["derived_from"] = [str(repo_relative)]
    # Refresh derived_at so the freshness check stays happy after we touched
    # the sidecar (otherwise the JSON write moves the cached timestamp behind
    # the aero CSV mtime and we'd be testing two failure modes at once).
    sidecar["derived_at"] = _isoformat_utc(aero_csv.stat().st_mtime + 1.0)
    sidecar_path.write_text(json.dumps(sidecar, indent=2), encoding="utf-8")

    # Point the gate's REPO_ROOT at the catalog so the second strategy fires
    # (the catalog *is* the repo root for this sandbox). monkeypatch via the
    # module attribute keeps the production REPO_ROOT untouched.
    original_repo_root = derived.REPO_ROOT
    try:
        derived.REPO_ROOT = catalog
        assert derived.main(["--catalog-root", str(catalog), "--check"]) == 0
    finally:
        derived.REPO_ROOT = original_repo_root


def test_derived_gate_reports_all_tried_paths_on_failure(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """When NO resolution strategy finds the file, the gate must surface
    every path it tried (Rule #13 fail-loud — the operator needs to see the
    diagnostic, not a one-line "missing" that hides which forms were tested).
    """
    catalog = tmp_path / "catalog"
    _write_fake_gain_table(
        catalog, "aim9_lite_test", broken="derived_from_miss",
    )
    rc = derived.main(["--catalog-root", str(catalog), "--check"])
    assert rc == 1
    captured = capsys.readouterr().out
    assert "does_not_exist.csv" in captured
    assert "tried:" in captured


# ───────────────────────────────────────────────────────────────────────────
# lipschitz gate
# ───────────────────────────────────────────────────────────────────────────
def test_lipschitz_happy_path_passes(tmp_path: Path) -> None:
    catalog = tmp_path / "catalog"
    # default K[i, j] step is ~0.1 in Frobenius per ΔMach=0.5 → rate ~0.2 ≪
    # default --mach-bound=50.0 → PASS
    _write_fake_gain_table(catalog, "aim9_lite")
    assert lipschitz.main(["--catalog-root", str(catalog), "--check"]) == 0


def test_lipschitz_mach_jump_fails(tmp_path: Path) -> None:
    catalog = tmp_path / "catalog"
    # Inject a 1e6 jump on the LAST Mach step (i=2, j=0) so the second
    # adjacent pair has |ΔK|_F ≫ bound.
    huge_K = [[1.0e6] * 6 for _ in range(3)]
    _write_fake_gain_table(
        catalog, "aim9_lite",
        anchor_overrides={(2, 0): {"K": huge_K}},
    )
    assert lipschitz.main(["--catalog-root", str(catalog), "--check"]) == 1


def test_lipschitz_three_loop_happy_passes(tmp_path: Path) -> None:
    catalog = tmp_path / "catalog"
    # default k_a step is 0.1 per ΔMach=0.5 → rate 0.2 ≪ 50.0 → PASS
    _write_fake_gain_table(catalog, "aim9_lite", controller_kind="three-loop")
    assert lipschitz.main(["--catalog-root", str(catalog), "--check"]) == 0


def test_lipschitz_unknown_kind_fails(tmp_path: Path) -> None:
    catalog = tmp_path / "catalog"
    _write_fake_gain_table(
        catalog, "aim9_lite",
        extra_overrides={"controller_kind": "mystery-controller"},
    )
    # Unknown kind is treated as a violation (no silent widening).
    assert lipschitz.main(["--catalog-root", str(catalog), "--check"]) == 1
    # Tightening the bound also still fails (same violation type).
    assert lipschitz.main([
        "--catalog-root", str(catalog), "--check", "--mach-bound", "0.0001",
    ]) == 1


def test_lipschitz_vacuous_pass_on_empty_tree(tmp_path: Path) -> None:
    root = _make_empty_catalog(tmp_path)
    assert lipschitz.main(["--catalog-root", str(root), "--check"]) == 0


# ── J-GS.VERIFY.F4 — per-archetype / per-rocket Lipschitz bounds ──────────
def _write_rocket_family(rocket_dir: Path, family: str) -> None:
    """Overwrite the helper-generated rocket_properties.yaml with a richer
    meta block so the per-archetype resolver has something to inspect.

    The default fixture writes only `meta.id`; the resolver needs
    `meta.family` to map → archetype id (A1_tactical / A4_cruise / …).
    """
    (rocket_dir / "rocket_properties.yaml").write_text(
        "schema_version:\n  major: 2\n  minor: 0\n"
        "meta:\n"
        f"  id: {rocket_dir.name}\n"
        f"  family: {family}\n",
        encoding="utf-8",
    )


def test_lipschitz_gate_reads_per_archetype_bounds_yaml(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """J-GS.VERIFY.F4 regression — the gate honours per-archetype bounds
    when ``--bounds-yaml`` points at a YAML config.

    Setup: two three-loop rockets sharing a synthetic jump that breaks
    the default ``--three-loop-mach-bound 50.0`` but is well within an
    8000-per-Mach archetype budget. The fixture rocket A is declared
    ``family: cruise_missile`` (→ A4_cruise archetype) and rocket B is
    declared ``family: anti_tank_atgm`` (→ A1_tactical archetype).

    Fixture mach axis (helper default): (0.5, 1.0, 1.5) — Δmach=0.5,
    so a k_a step from baseline 1.2 to 2500 ≈ 2499/0.5 = 4998 per Mach
    (≫ default 50, ≪ archetype 8000).

    Expectations:
      * default invocation (no YAML)        — both rockets fail (baseline)
      * --bounds-yaml with A4=8000 only     — A passes, B still fails
      * --bounds-yaml with A1=8000 only     — B passes, A still fails
      * --bounds-yaml with both archetypes  — both pass + the per-rocket
        log line surfaces ``archetype=<id>``
      * per-rocket override wins over archetype (tested via a small
        per-rocket bump that unblocks only one of the two)
    """
    catalog = tmp_path / "catalog"

    # Two three-loop rockets, each with a 2499/Δmach=0.5 = 4998-per-Mach
    # jump on the second adjacent pair (≫ default 50, ≪ archetype 8000).
    huge_three_loop = {"k_a": 2500.0}
    rocket_a = _write_fake_gain_table(
        catalog, "fixture_cruise",
        controller_kind="three-loop",
        anchor_overrides={(2, 0): huge_three_loop, (2, 1): huge_three_loop},
    )
    _write_rocket_family(rocket_a, "cruise_missile")
    rocket_b = _write_fake_gain_table(
        catalog, "fixture_atgm",
        controller_kind="three-loop",
        anchor_overrides={(2, 0): huge_three_loop, (2, 1): huge_three_loop},
    )
    _write_rocket_family(rocket_b, "anti_tank_atgm")

    # 1. Baseline — no YAML, both rockets fail on the default bound.
    assert lipschitz.main([
        "--catalog-root", str(catalog), "--check",
    ]) == 1
    capsys.readouterr()  # drain

    # 2. YAML only opens A4_cruise — only rocket A passes, rocket B still fails.
    yaml_a4_only = tmp_path / "bounds_a4_only.yaml"
    yaml_a4_only.write_text(
        "default:\n  mach_bound: 50.0\n  alt_bound: 0.01\n"
        "A4_cruise:\n  mach_bound: 8000.0\n  alt_bound: 1.0\n",
        encoding="utf-8",
    )
    rc = lipschitz.main([
        "--catalog-root", str(catalog), "--check",
        "--bounds-yaml", str(yaml_a4_only),
    ])
    assert rc == 1
    out = capsys.readouterr().out
    assert "fixture_cruise" in out
    assert "archetype=A4_cruise" in out          # resolver fired for A
    assert "fixture_atgm" in out
    # rocket B uses the YAML default (50.0) → still fails; the violation
    # line carries `bound_src=yaml-default` to show the audit trail.
    assert "yaml-default" in out

    # 3. YAML only opens A1_tactical — only rocket B passes, rocket A fails.
    yaml_a1_only = tmp_path / "bounds_a1_only.yaml"
    yaml_a1_only.write_text(
        "default:\n  mach_bound: 50.0\n  alt_bound: 0.01\n"
        "A1_tactical:\n  mach_bound: 8000.0\n  alt_bound: 1.0\n",
        encoding="utf-8",
    )
    rc = lipschitz.main([
        "--catalog-root", str(catalog), "--check",
        "--bounds-yaml", str(yaml_a1_only),
    ])
    assert rc == 1
    out = capsys.readouterr().out
    assert "archetype=A1_tactical" in out
    # rocket A's violation should carry the yaml-default fall-through
    assert "yaml-default" in out

    # 4. YAML covers both archetypes — both rockets pass.
    yaml_both = tmp_path / "bounds_both.yaml"
    yaml_both.write_text(
        "default:\n  mach_bound: 50.0\n  alt_bound: 0.01\n"
        "A4_cruise:\n  mach_bound: 8000.0\n  alt_bound: 1.0\n"
        "A1_tactical:\n  mach_bound: 8000.0\n  alt_bound: 1.0\n",
        encoding="utf-8",
    )
    rc = lipschitz.main([
        "--catalog-root", str(catalog), "--check",
        "--bounds-yaml", str(yaml_both),
    ])
    assert rc == 0
    out = capsys.readouterr().out
    # The verbose resolution lines surface for every rocket.
    assert "bounds resolved via archetype=A4_cruise" in out
    assert "bounds resolved via archetype=A1_tactical" in out

    # 5. Per-rocket override beats archetype + survives a tighter archetype
    #    bound. Set A4_cruise = 50 (still tight) but per-rocket
    #    `fixture_cruise` = 8000 → rocket A passes via per-rocket lookup.
    yaml_per_rocket = tmp_path / "bounds_per_rocket.yaml"
    yaml_per_rocket.write_text(
        "default:\n  mach_bound: 50.0\n  alt_bound: 0.01\n"
        "A4_cruise:\n  mach_bound: 50.0\n  alt_bound: 0.01\n"
        "A1_tactical:\n  mach_bound: 8000.0\n  alt_bound: 1.0\n"
        "fixture_cruise:\n  mach_bound: 8000.0\n  alt_bound: 1.0\n",
        encoding="utf-8",
    )
    rc = lipschitz.main([
        "--catalog-root", str(catalog), "--check",
        "--bounds-yaml", str(yaml_per_rocket),
    ])
    assert rc == 0
    out = capsys.readouterr().out
    assert "bounds resolved via per-rocket=fixture_cruise" in out
    assert "bounds resolved via archetype=A1_tactical" in out


def test_lipschitz_gate_fails_loud_on_missing_bounds_yaml(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """J-GS.VERIFY.F4 / Rule #13 — the gate must fail loudly (exit 2)
    when ``--bounds-yaml`` is provided but the file doesn't exist; no
    silent degradation to the CLI-default path."""
    catalog = tmp_path / "catalog"
    _write_fake_gain_table(catalog, "aim9_lite")
    rc = lipschitz.main([
        "--catalog-root", str(catalog), "--check",
        "--bounds-yaml", str(tmp_path / "does_not_exist.yaml"),
    ])
    assert rc == 2
    captured = capsys.readouterr().err
    assert "does not exist" in captured


def test_lipschitz_gate_per_rocket_overrides_archetype(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The per-rocket lookup beats the archetype lookup even when both
    match — mirrors the live `Qabthah1` use case where A1_tactical's
    default 50.0 needs a 60.0 bump for a single rocket without
    weakening the archetype-general bound.
    """
    catalog = tmp_path / "catalog"
    # Fixture mach axis (helper default): (0.5, 1.0, 1.5) — Δmach=0.5
    # between i=1 and i=2. Setting k_a[i=2] = 30 (baseline 1.2) gives
    # delta ≈ 28.8 / 0.5 = 57.6 per Mach — over A1's 50 but inside
    # the per-rocket 60.
    rocket_dir = _write_fake_gain_table(
        catalog, "qabthah_fixture",
        controller_kind="three-loop",
        anchor_overrides={(2, 0): {"k_a": 30.0}, (2, 1): {"k_a": 30.0}},
    )
    _write_rocket_family(rocket_dir, "anti_tank_atgm")
    yaml_path = tmp_path / "bounds.yaml"
    yaml_path.write_text(
        "A1_tactical:\n  mach_bound: 50.0\n  alt_bound: 0.01\n"
        "qabthah_fixture:\n  mach_bound: 60.0\n  alt_bound: 0.012\n",
        encoding="utf-8",
    )
    rc = lipschitz.main([
        "--catalog-root", str(catalog), "--check",
        "--bounds-yaml", str(yaml_path),
    ])
    assert rc == 0
    out = capsys.readouterr().out
    assert "per-rocket=qabthah_fixture" in out
    # Archetype tag should NOT fire for this rocket (per-rocket wins).
    rocket_lines = [
        line for line in out.splitlines()
        if "qabthah_fixture" in line and "bounds resolved" in line
    ]
    assert rocket_lines
    assert all("per-rocket" in line for line in rocket_lines)


def test_lipschitz_gate_auto_discovers_canonical_bounds_yaml(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """J-GS.5.2-CRUISE-FOLLOWUP H1 — when invoked WITHOUT ``--bounds-yaml``,
    the gate auto-discovers the canonical ``docs/system/LIPSCHITZ_BOUNDS.yaml``
    (the YAML IS the canonical truth — Rule #18 derive-cache-verify +
    Rule #15 root-cause). Without H1, the live gate exited 1 even though the
    canonical YAML was on disk and the operator was expected to remember
    ``--bounds-yaml``; with H1 the gate consumes the YAML by default and
    exits 0 + a visible ⓘ INFO banner naming the source (Rule #38 honesty).

    Three pathways must coexist:
      1. ``--bounds-yaml`` absent + canonical YAML present → auto-discover
         (this test's primary surface).
      2. ``--bounds-yaml`` absent + canonical YAML missing → fall through
         to CLI defaults (legacy behaviour preserved).
      3. ``--bounds-yaml`` explicit → wins over auto-discovery
         (Rule #24 — operator override stays cleanly opt-in).

    Setup: a cruise three-loop fixture with a |Δk_a|/ΔMach ≈ 4998-per-Mach
    jump on the second adjacent pair (≫ default 50, ≪ archetype 8000). The
    fixture rocket carries ``family: cruise_missile`` so the resolver maps
    it to A4_cruise. The canonical YAML is faked by monkeypatching
    ``lipschitz.DEFAULT_BOUNDS_YAML`` at a tmp path so the live
    ``docs/system/LIPSCHITZ_BOUNDS.yaml`` stays untouched.
    """
    catalog = tmp_path / "catalog"
    # Same archetype-vs-default jump pattern used by the existing per-
    # archetype test (4998-per-Mach > default 50, < A4_cruise 8000).
    huge_three_loop = {"k_a": 2500.0}
    rocket_dir = _write_fake_gain_table(
        catalog, "fixture_cruise_auto",
        controller_kind="three-loop",
        anchor_overrides={(2, 0): huge_three_loop, (2, 1): huge_three_loop},
    )
    _write_rocket_family(rocket_dir, "cruise_missile")

    # ── Pathway 2: canonical YAML missing → CLI-default fall-through ─────
    # Point DEFAULT_BOUNDS_YAML at a path that does NOT exist so the
    # auto-discovery branch never fires. The cruise fixture's jump
    # violates the CLI default (50.0) → exit 1.
    no_yaml = tmp_path / "no_such_yaml.yaml"
    assert not no_yaml.exists()
    monkeypatch.setattr(lipschitz, "DEFAULT_BOUNDS_YAML", no_yaml)
    assert lipschitz.main([
        "--catalog-root", str(catalog), "--check",
    ]) == 1
    out_no_yaml = capsys.readouterr().out
    # Confirm the legacy CLI-default banner is what fired (no
    # auto-discovery line).
    assert "bounds (three-loop):" in out_no_yaml
    assert "auto-discovered" not in out_no_yaml

    # ── Pathway 1: canonical YAML present → auto-discover + INFO ─────────
    tmp_yaml = tmp_path / "LIPSCHITZ_BOUNDS.yaml"
    tmp_yaml.write_text(
        "default:\n  mach_bound: 50.0\n  alt_bound: 0.01\n"
        "A4_cruise:\n  mach_bound: 8000.0\n  alt_bound: 1.0\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(lipschitz, "DEFAULT_BOUNDS_YAML", tmp_yaml)
    rc = lipschitz.main([
        "--catalog-root", str(catalog), "--check",
    ])
    assert rc == 0
    out_auto = capsys.readouterr().out
    # The ⓘ INFO banner must surface so the operator sees which YAML
    # fired (Rule #38 honesty — the source of the decision is visible).
    assert "auto-discovered bounds" in out_auto
    assert tmp_yaml.name in out_auto
    # The bound-source label uses the "(auto-discovered)" tag so a downstream
    # grep can distinguish the implicit vs explicit pathway.
    assert "(auto-discovered)" in out_auto
    # The cruise rocket must resolve via the A4_cruise archetype (proving
    # the YAML was actually parsed end-to-end, not just opened).
    assert "fixture_cruise_auto" in out_auto
    assert "archetype=A4_cruise" in out_auto

    # ── Pathway 3: explicit --bounds-yaml wins over auto-discovery ──────
    # Build a SECOND tmp YAML with a different default so we can prove the
    # explicit flag took precedence — also confirms the "(explicit)" tag
    # surfaces in place of "(auto-discovered)".
    explicit_yaml = tmp_path / "explicit_bounds.yaml"
    explicit_yaml.write_text(
        "default:\n  mach_bound: 8000.0\n  alt_bound: 1.0\n",
        encoding="utf-8",
    )
    rc = lipschitz.main([
        "--catalog-root", str(catalog), "--check",
        "--bounds-yaml", str(explicit_yaml),
    ])
    assert rc == 0
    out_explicit = capsys.readouterr().out
    assert "(explicit)" in out_explicit
    # Auto-discovery banner must NOT fire when --bounds-yaml is explicit.
    assert "auto-discovered" not in out_explicit
    # And the catalog's family resolves to A4_cruise but THIS YAML has no
    # A4_cruise entry, so the rocket should resolve via "yaml-default".
    assert "yaml-default" in out_explicit


# ───────────────────────────────────────────────────────────────────────────
# envelope gate — needs a stub PHYSICAL_ENVELOPE.yaml because the real
# registry doesn't carry the gain-schedule axes yet (J-GS.2.7 will add them).
# ───────────────────────────────────────────────────────────────────────────
def _write_envelope(
    tmp_path: Path,
    *,
    mach_min: float = 0.0,
    mach_max: float = 5.0,
    alt_min: float = 0.0,
    alt_max: float = 20_000.0,
    include_mach: bool = True,
    include_alt: bool = True,
) -> Path:
    """Author a minimal PHYSICAL_ENVELOPE.yaml with the two gain-schedule entries."""
    entries: list[dict[str, Any]] = []
    if include_mach:
        entries.append({
            "id": "gain-schedule-mach-axis",
            "min": mach_min,
            "max": mach_max,
        })
    if include_alt:
        entries.append({
            "id": "gain-schedule-altitude-axis",
            "min": alt_min,
            "max": alt_max,
        })
    path = tmp_path / "envelope.yaml"
    # Minimal YAML — the gate's loader is permissive (it doesn't require the
    # full Rule #32 schema, only id/min/max).
    text_lines = ["schema_version: 1", "entries:"]
    for e in entries:
        text_lines.append(f"  - id: {e['id']}")
        text_lines.append(f"    min: {e['min']}")
        text_lines.append(f"    max: {e['max']}")
    path.write_text("\n".join(text_lines) + "\n", encoding="utf-8")
    return path


def test_envelope_happy_path_passes(tmp_path: Path) -> None:
    catalog = tmp_path / "catalog"
    envelope_path = _write_envelope(tmp_path)
    _write_fake_gain_table(catalog, "aim9_lite")  # mach 0.5..1.5, alt 0..5000 — inside
    assert envelope.main([
        "--catalog-root", str(catalog),
        "--envelope-path", str(envelope_path),
        "--check",
    ]) == 0


def test_envelope_mach_out_of_range_fails(tmp_path: Path) -> None:
    catalog = tmp_path / "catalog"
    envelope_path = _write_envelope(tmp_path, mach_max=1.0)  # axis goes to 1.5 → fail
    _write_fake_gain_table(catalog, "aim9_lite")
    assert envelope.main([
        "--catalog-root", str(catalog),
        "--envelope-path", str(envelope_path),
        "--check",
    ]) == 1
    # Same input, report mode → exit 0
    assert envelope.main([
        "--catalog-root", str(catalog),
        "--envelope-path", str(envelope_path),
        "--report",
    ]) == 0


def test_envelope_altitude_out_of_range_fails(tmp_path: Path) -> None:
    catalog = tmp_path / "catalog"
    envelope_path = _write_envelope(tmp_path, alt_max=1_000.0)
    _write_fake_gain_table(catalog, "aim9_lite")  # alt 0 + 5000 → exceeds 1000
    assert envelope.main([
        "--catalog-root", str(catalog),
        "--envelope-path", str(envelope_path),
        "--check",
    ]) == 1


def test_envelope_missing_registry_entry_passes_with_warning(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Missing PHYSICAL_ENVELOPE entries → exit 0 + warning (J-GS.2.5 founding
    state per GAIN_SCHEDULING_PLAN.md — entries land in J-GS.2.7)."""
    catalog = tmp_path / "catalog"
    envelope_path = _write_envelope(tmp_path, include_mach=False, include_alt=False)
    # Out-of-bounds anchors would normally fail, but with the entries absent
    # the gate must skip cleanly.
    _write_fake_gain_table(
        catalog, "aim9_lite",
        mach_axis=(0.5, 1.5),  # fine even if registry absent
        alt_axis=(0.0, 50_000.0),
    )
    rc = envelope.main([
        "--catalog-root", str(catalog),
        "--envelope-path", str(envelope_path),
        "--check",
    ])
    assert rc == 0
    captured = capsys.readouterr().out
    assert "gain-schedule-mach-axis" in captured
    assert "gain-schedule-altitude-axis" in captured
    assert "SKIPPED" in captured


def test_envelope_vacuous_pass_on_empty_tree(tmp_path: Path) -> None:
    root = _make_empty_catalog(tmp_path)
    envelope_path = _write_envelope(tmp_path)
    assert envelope.main([
        "--catalog-root", str(root),
        "--envelope-path", str(envelope_path),
        "--check",
    ]) == 0


# ───────────────────────────────────────────────────────────────────────────
# Cross-gate: a single sandbox tree must pass all four gates simultaneously.
# This is the "all green together" smoke test the CI workflow will exercise.
# ───────────────────────────────────────────────────────────────────────────
def test_all_four_gates_pass_together_on_happy_fixture(tmp_path: Path) -> None:
    catalog = tmp_path / "catalog"
    envelope_path = _write_envelope(tmp_path)
    _write_fake_gain_table(catalog, "aim9_lite")
    assert parity.main(["--catalog-root", str(catalog), "--check"]) == 0
    assert derived.main(["--catalog-root", str(catalog), "--check"]) == 0
    assert lipschitz.main(["--catalog-root", str(catalog), "--check"]) == 0
    assert envelope.main([
        "--catalog-root", str(catalog),
        "--envelope-path", str(envelope_path),
        "--check",
    ]) == 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
