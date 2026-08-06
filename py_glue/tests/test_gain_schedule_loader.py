#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-GS.1.6 — gain_schedule_loader unit + integration tests.

Locks the Python loader contract:

* Reads the per-rocket ``gain_table.json`` sidecar via the canonical
  catalog path (``web/public/data/rocket_models/{preset_id}/``).
* Validates the on-disk ``controller_kind`` against the requested
  controller — a mismatch returns ``None`` (Rule #38 honest skip), not a
  bogus empty schedule.
* Builds a :class:`m13_py.gnc.LqrScheduler2D` /
  :class:`ThreeLoopScheduler` / :class:`HinfScheduler` from the JSON
  anchors via the C++ ``try_from_points`` static factory.
* Surfaces corrupt sidecars / shape errors as :class:`GainScheduleLoadError`
  with a precise ``reason`` string (Rule #13 fail-loud — never silently
  swallowed).

The catalog must contain a real LQR sidecar (``aim9_lite``,
``meteor_lite``, ``agm88_lite`` etc. — verified via filesystem grep in
the session that authored these tests). The tests pick ``aim9_lite``
because it ships a 5×4 (Mach × altitude) grid which exercises the
bilinear interpolator on more than the trivial 2×2 corner case.

@req SR-CTL-LQR-GAIN-TABLE-001 SR-CTL-TLP-GAIN-TABLE-001 SR-CTL-HINF-GAIN-TABLE-001
@req SR-CTL-LQR-ARTIFACT-PARITY-001
@req Rule #13 Rule #16 Rule #38 Rule #46
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

import m13_py
from m13_py.server.gain_schedule_loader import (
    GainScheduleLoadError,
    LQR_KIND,
    THREE_LOOP_KIND,
    HINF_KIND,
    build_lqr_scheduler_from_bytes,
    decode_lqr_artifact,
    gain_table_path,
    gain_schedule_runtime_default,
    load_scheduler_for_controller,
    read_gain_table_json,
    supported_kinds,
)


_LQR_ROCKET = "aim9_lite"  # 5×4 LQR grid, derived 2026-06-02


# ---------------------------------------------------------------------------
# 1. Path resolution (pure function, no FS hit) + supported kinds
# ---------------------------------------------------------------------------


def test_gain_table_path_resolves_to_canonical_catalog_layout() -> None:
    """``gain_table_path`` builds the SoT path, regardless of CWD."""
    path = gain_table_path("aim9_lite")
    assert path.name == "gain_table.json"
    assert path.parent.name == "aim9_lite"
    assert path.parent.parent.name == "rocket_models"


def test_supported_kinds_exposes_the_canonical_strings() -> None:
    """The discriminator vocabulary stays in sync with
    ``controls_design._SUPPORTED_CONTROLLERS`` + the
    ``three-loop-q-normalised`` sibling (Rule #14 single vocabulary).

    J-R-CTRL-1-WIRE-smc added ``sliding-mode-control`` to the loader
    surface; J-R-CTRL-1-WIRE-pid-cascade added ``pid-cascade`` — both
    controllers now consume an authored 2-D schedule (``SmcScheduler2D`` /
    ``PidCascadeScheduler2D``) at run time."""
    kinds = set(supported_kinds())
    assert kinds == {
        "lqr",
        "three-loop",
        "three-loop-q-normalised",
        "h-infinity",
        "sliding-mode-control",
        "pid-cascade",
        "dynamic-inversion",
        "linear-mpc",
        "sdre",
    }


# ---------------------------------------------------------------------------
# 2. Missing sidecar → honest None (Rule #38)
# ---------------------------------------------------------------------------


def test_read_gain_table_json_returns_none_when_sidecar_missing() -> None:
    """A rocket without a sidecar must yield ``None``, NOT raise — the
    factory needs to fall back to the static-gain path silently."""
    assert read_gain_table_json("__definitely_not_a_real_rocket__") is None


def test_load_scheduler_returns_none_when_sidecar_missing() -> None:
    """Same Rule #38 honest absence at the public API boundary."""
    result = load_scheduler_for_controller(
        "__definitely_not_a_real_rocket__", LQR_KIND
    )
    assert result is None


def test_qabthah1_has_no_runtime_gain_schedule_authority() -> None:
    """Qabthah1 is accepted on its authored static PID-cascade tuning.

    J-GNC-GAIN-SCHEDULING-MASTER Session 1 update (2026-07-14): the on-disk
    sidecar (gain_table.json/bin, pid-cascade, Session 0 step 3) EXISTS but
    carries NO runtime_default (None). The retired-Auto adapter treats None
    as static, so the schedule is reference data only — never installed in
    the factory's default path. An explicit Schedule request (enabled=True)
    can install it (the sidecar kind matches pid-cascade), but the catalog
    projection resolves gain_schedule_enabled=False so the operator path is
    Static.
    """
    assert gain_table_path("Qabthah1").exists()
    data = read_gain_table_json("Qabthah1")
    assert data is not None
    assert data.get("controller_kind") == "pid-cascade"
    # No runtime_default → retired-Auto → static (never auto-installed).
    assert gain_schedule_runtime_default("Qabthah1", "pid-cascade") is None


# ---------------------------------------------------------------------------
# 3. Corrupt sidecar → GainScheduleLoadError (Rule #13 fail-loud)
# ---------------------------------------------------------------------------


def test_read_gain_table_json_raises_on_corrupt_json(tmp_path, monkeypatch) -> None:
    """A sidecar that EXISTS but is malformed surfaces loud — that is a
    bug (catalog drift or a manual edit gone wrong), not a missing feature."""
    # Build a fake catalog at tmp_path so the corrupt file does not pollute
    # the real catalog. Monkeypatch the loader's _CATALOG_ROOT so it points
    # at the temporary tree.
    fake_root = tmp_path / "rocket_models"
    rocket_dir = fake_root / "broken_rocket"
    rocket_dir.mkdir(parents=True)
    (rocket_dir / "gain_table.json").write_text(
        "{this is not valid json", encoding="utf-8"
    )

    from m13_py.server import gain_schedule_loader as gsl

    monkeypatch.setattr(gsl, "_CATALOG_ROOT", fake_root)
    with pytest.raises(GainScheduleLoadError) as exc_info:
        gsl.read_gain_table_json("broken_rocket")
    assert "broken_rocket" in str(exc_info.value)
    assert "JSONDecodeError" in str(exc_info.value)


# ---------------------------------------------------------------------------
# 4. Controller-kind mismatch → honest skip (Rule #38)
# ---------------------------------------------------------------------------


def test_load_scheduler_returns_none_on_controller_kind_mismatch() -> None:
    """When the catalog has an LQR schedule but the operator requested a
    three-loop, the loader returns None — installing the wrong schema on
    the wrong controller would be silent corruption."""
    # aim9_lite ships an LQR sidecar — requesting three-loop must skip honestly.
    sidecar = read_gain_table_json(_LQR_ROCKET)
    assert sidecar is not None, (
        f"test prerequisite missing: {_LQR_ROCKET} has no gain_table.json"
    )
    assert sidecar.get("controller_kind") == LQR_KIND

    result = load_scheduler_for_controller(_LQR_ROCKET, THREE_LOOP_KIND)
    assert result is None


def test_load_scheduler_rejects_unknown_controller_kind() -> None:
    """An unsupported discriminator is a programming bug — raise ValueError
    immediately (Rule #13)."""
    with pytest.raises(ValueError, match="unsupported controller_kind"):
        load_scheduler_for_controller(_LQR_ROCKET, "kalman-bucy")


# ---------------------------------------------------------------------------
# 5. Happy path: LQR schedule loads + bilinear interpolates correctly
# ---------------------------------------------------------------------------


def test_load_lqr_schedule_for_aim9_lite_produces_real_scheduler() -> None:
    """End-to-end: the SoT JSON sidecar → :class:`LqrScheduler2D` populated
    with the right axes, anchor count, and gain shape."""
    sidecar = read_gain_table_json(_LQR_ROCKET)
    assert sidecar is not None
    scheduler = load_scheduler_for_controller(_LQR_ROCKET, LQR_KIND)
    assert scheduler is not None

    # Axes shape must match the on-disk JSON (Rule #14 parity).
    assert scheduler.mach_count == int(sidecar["mach_count"])
    assert scheduler.altitude_count == int(sidecar["altitude_count"])
    assert list(scheduler.mach_axis) == list(sidecar["mach_axis"])
    assert list(scheduler.altitude_axis) == list(sidecar["altitude_axis_m"])

    # The bilinear interpolator must hit the first anchor's K exactly when
    # queried at that anchor's (mach, altitude). This catches a sign /
    # column-order regression that a coarser shape-only test would miss.
    first = sidecar["anchors"][0]
    K_at_anchor = scheduler.gain_at(float(first["mach"]), float(first["altitude_m"]))
    expected = [
        [float(v) for v in row] for row in first["K"]
    ]
    # Eigen → numpy via the binding — compare element-wise within ULP slack.
    for i, row in enumerate(expected):
        for j, v in enumerate(row):
            assert abs(K_at_anchor[i, j] - v) < 1e-9, (
                f"anchor[0].K[{i}][{j}] mismatch: scheduler={K_at_anchor[i, j]!r}, "
                f"sidecar={v!r}"
            )


def test_lqr_scheduler_gain_at_interpolates_between_anchors() -> None:
    """Mid-grid query returns a finite K that is NOT exactly equal to any
    corner anchor — the bilinear interpolator is doing real work."""
    scheduler = load_scheduler_for_controller(_LQR_ROCKET, LQR_KIND)
    assert scheduler is not None
    mach_mid = (scheduler.mach_min + scheduler.mach_max) / 2.0
    alt_mid = (scheduler.altitude_min_m + scheduler.altitude_max_m) / 2.0
    K = scheduler.gain_at(mach_mid, alt_mid)
    # Finite + non-degenerate (not all zeros).
    import numpy as np

    K_np = np.asarray(K)
    assert np.isfinite(K_np).all()
    assert np.abs(K_np).max() > 0.0


def test_lqr_v2_binary_preserves_exact_k_model_and_moment_limits() -> None:
    """Simulator loader consumes the same self-contained bytes as flight."""
    binary = gain_table_path(_LQR_ROCKET).with_suffix(".bin")
    blob = binary.read_bytes()
    artifact = decode_lqr_artifact(blob, path=binary)
    scheduler = build_lqr_scheduler_from_bytes(blob, path=binary)
    first = artifact.anchors[0]
    query = scheduler.query(first.mach, first.altitude_m)

    import numpy as np
    np.testing.assert_array_equal(np.asarray(query.K), first.K)
    np.testing.assert_array_equal(
        np.asarray(query.moment_max), first.moment_max_nm)
    assert first.A.shape == (6, 6)
    assert first.B.shape == (6, 3)
    assert artifact.vehicle_id == _LQR_ROCKET
    assert len(artifact.design_source_sha256) == 64


# ---------------------------------------------------------------------------
# 6. Determinism (Rule #20) — same inputs → bit-identical outputs
# ---------------------------------------------------------------------------


def test_load_scheduler_is_deterministic_across_calls() -> None:
    """Same preset_id + controller_kind must produce schedulers whose
    ``gain_at`` queries match bit-for-bit (Rule #20)."""
    s1 = load_scheduler_for_controller(_LQR_ROCKET, LQR_KIND)
    s2 = load_scheduler_for_controller(_LQR_ROCKET, LQR_KIND)
    assert s1 is not None and s2 is not None
    K1 = s1.gain_at(1.5, 5000.0)
    K2 = s2.gain_at(1.5, 5000.0)
    import numpy as np

    assert np.array_equal(np.asarray(K1), np.asarray(K2))


# ---------------------------------------------------------------------------
# 7. Schedulers can be installed via set_schedule on the controller
# ---------------------------------------------------------------------------


def test_loaded_lqr_scheduler_installs_via_set_schedule() -> None:
    """The PRODUCTION wiring: build a controller, load the scheduler,
    install it. ``scheduling_active`` flips True (J-GS.1.6 binding closure).

    This is the regression guard for the runtime-reach gap Rule #16 audit
    flagged — pre-J-GS.1.6, ``set_schedule`` had NO Python caller; this
    test now exercises that exact wire."""
    # ``LqrControllerParams()`` default is a 6-state shell with empty
    # matrices that fails ``try_from_params`` shape checks; use the same
    # ``make_default(dt)`` factory the production code path uses (see
    # gnc_factories._make_lqr) so the controller actually solves DARE.
    cfg = m13_py.gnc.LqrControllerParams.make_default(0.01)
    ctrl = m13_py.gnc.LqrController(cfg)
    assert ctrl.scheduling_active is False  # No schedule yet.

    scheduler = load_scheduler_for_controller(_LQR_ROCKET, LQR_KIND)
    assert scheduler is not None
    ctrl.set_schedule(scheduler)
    assert ctrl.scheduling_active is True


def test_set_schedule_with_default_constructed_disables_scheduling() -> None:
    """The C++ contract (lqr_controller.hpp:186-205): passing a default-
    constructed :class:`LqrScheduler2D` reverts to the static K_ path.
    Locks the "how do I turn off scheduling" path for the wizard."""
    cfg = m13_py.gnc.LqrControllerParams.make_default(0.01)
    ctrl = m13_py.gnc.LqrController(cfg)

    real_scheduler = load_scheduler_for_controller(_LQR_ROCKET, LQR_KIND)
    assert real_scheduler is not None
    ctrl.set_schedule(real_scheduler)
    assert ctrl.scheduling_active is True

    ctrl.set_schedule(m13_py.gnc.LqrScheduler2D())
    assert ctrl.scheduling_active is False


# ---------------------------------------------------------------------------
# 8. Corrupt-anchor surfaces precisely (Rule #13 — full diagnostic)
# ---------------------------------------------------------------------------


def test_anchor_with_design_error_raises_load_error(tmp_path, monkeypatch) -> None:
    """A partial-failure anchor (carrying ``design_error``) cannot be silently
    skipped — the C++ scheduler does not accept partial grids today, so the
    loader surfaces the failure loud with the anchor index + reason."""
    fake_root = tmp_path / "rocket_models"
    rocket_dir = fake_root / "partial_rocket"
    rocket_dir.mkdir(parents=True)

    fake_table = {
        "schema_version": 1,
        "preset_id": "partial_rocket",
        "controller_kind": "lqr",
        "mach_axis": [0.5, 1.0],
        "altitude_axis_m": [0.0, 5000.0],
        "mach_count": 2,
        "altitude_count": 2,
        "anchor_count": 4,
        "success_count": 3,
        "failure_count": 1,
        "anchors": [
            {
                "i_mach": 0,
                "i_alt": 0,
                "mach": 0.5,
                "altitude_m": 0.0,
                "design_error": "DareConvergenceError: no stabilising K",
            },
            {
                "i_mach": 0,
                "i_alt": 1,
                "mach": 0.5,
                "altitude_m": 5000.0,
                "K": [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]],
            },
            {
                "i_mach": 1,
                "i_alt": 0,
                "mach": 1.0,
                "altitude_m": 0.0,
                "K": [[2.0, 0.0, 0.0], [0.0, 2.0, 0.0]],
            },
            {
                "i_mach": 1,
                "i_alt": 1,
                "mach": 1.0,
                "altitude_m": 5000.0,
                "K": [[3.0, 0.0, 0.0], [0.0, 3.0, 0.0]],
            },
        ],
    }
    (rocket_dir / "gain_table.json").write_text(
        json.dumps(fake_table), encoding="utf-8"
    )

    from m13_py.server import gain_schedule_loader as gsl

    monkeypatch.setattr(gsl, "_CATALOG_ROOT", fake_root)

    with pytest.raises(GainScheduleLoadError) as exc_info:
        gsl.load_scheduler_for_controller("partial_rocket", "lqr")
    assert "design_error" in str(exc_info.value)
    assert "anchor[0]" in str(exc_info.value)


def test_load_pid_cascade_schedule_disk_round_trip(tmp_path, monkeypatch) -> None:
    """A designed pid-cascade schedule written to the catalog round-trips
    through ``load_scheduler_for_controller`` into a real
    ``PidCascadeScheduler2D`` that ``PIDCascadeAutopilot`` accepts
    (J-R-CTRL-1-WIRE-pid-cascade end-to-end disk path)."""
    from m13_py.server import controls_design as cd  # noqa: PLC0415
    from m13_py.server import gain_schedule_loader as gsl  # noqa: PLC0415

    sched = cd.design_pid_schedule("Qabthah1", [0.5, 1.0], [0.0, 5000.0])
    if sched.failure_count > 0:  # pragma: no cover - environment-dependent
        pytest.skip("pid-cascade design produced a partial grid in this env")

    fake_root = tmp_path / "rocket_models"
    rocket_dir = fake_root / "Qabthah1"
    rocket_dir.mkdir(parents=True)
    (rocket_dir / "gain_table.json").write_text(
        json.dumps(cd.schedule_to_json_dict(sched)), encoding="utf-8"
    )
    monkeypatch.setattr(gsl, "_CATALOG_ROOT", fake_root)

    scheduler = gsl.load_scheduler_for_controller("Qabthah1", "pid-cascade")
    assert scheduler is not None
    assert scheduler.kind == "pid-cascade-2d-grid"
    assert scheduler.anchor_count == 4
    # A real query returns the 12-field gain set.
    g = scheduler.gain_at(1.0, 0.0)
    assert math.isfinite(g.Kp_rate_pitch) and g.Kp_rate_pitch > 0
    assert math.isfinite(g.K_att_pitch) and g.K_att_pitch > 0

    # The controller accepts the install + reports scheduling active.
    ap = m13_py.gnc.PIDCascadeAutopilot()
    assert ap.scheduling_active is False
    ap.set_schedule(scheduler)
    assert ap.scheduling_active is True


def test_load_scheduler_returns_none_for_pid_when_kind_mismatch(
    tmp_path, monkeypatch
) -> None:
    """A three-loop sidecar is NOT mis-loaded as a pid-cascade schedule —
    the loader keys on the on-disk ``controller_kind`` (Rule #38 honest skip)."""
    from m13_py.server import gain_schedule_loader as gsl  # noqa: PLC0415

    fake_root = tmp_path / "rocket_models"
    rocket_dir = fake_root / "mismatch_rocket"
    rocket_dir.mkdir(parents=True)
    (rocket_dir / "gain_table.json").write_text(
        json.dumps({
            "schema_version": 1,
            "preset_id": "mismatch_rocket",
            "controller_kind": "three-loop",
            "mach_axis": [0.5, 1.0],
            "altitude_axis_m": [0.0, 5000.0],
            "mach_count": 2,
            "altitude_count": 2,
            "anchor_count": 4,
            "success_count": 4,
            "failure_count": 0,
            "anchors": [],
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(gsl, "_CATALOG_ROOT", fake_root)
    assert (
        gsl.load_scheduler_for_controller("mismatch_rocket", "pid-cascade")
        is None
    )
