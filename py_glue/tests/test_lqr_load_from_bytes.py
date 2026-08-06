"""Python-side end-to-end tests for R7.3.3a + R7.3.3b.

Exercises both noexcept LQR API surfaces:

  * `LqrController.load_from_bytes` (R7.3.3a) — flight path: load K/P
    from a packed gain table without calling DARE.
  * `LqrController.try_from_params` (R7.3.3b) — design path: run DARE
    on (A,B,Q,R) and return LqrError instead of throwing.
  * `LqrScheduler.try_from_points` (R7.3.3b) — sort + validate
    anchor list with status return.

@req SR-CTL-LQR-LOADER-001 — R7.3.3a
@req SR-CTL-LQR-LOADER-002 — R7.3.3b
"""
from __future__ import annotations

import json
import struct
import sys
import zlib
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

from m13_py import gnc  # noqa: E402

REFERENCE_BIN = ROOT / "data" / "gain_tables" / "lqr_attitude_default.bin"
REFERENCE_JSON = ROOT / "data" / "gain_tables" / "lqr_attitude_default.json"


# ---------------------------------------------------------------------------
# 1. End-to-end happy path: bin → load_from_bytes → K matches JSON
# ---------------------------------------------------------------------------
@pytest.mark.skipif(
    not REFERENCE_BIN.is_file(),
    reason="reference binary not generated yet",
)
def test_load_from_bytes_returns_ok_and_controller() -> None:
    blob = REFERENCE_BIN.read_bytes()
    err, ctrl = gnc.LqrController.load_from_bytes(blob, 0)
    assert err == gnc.LqrError.Ok, gnc.lqr_error_name(err)
    assert ctrl is not None
    K = np.asarray(ctrl.gain)
    P = np.asarray(ctrl.cost_to_go)
    assert K.shape == (3, 6)
    assert P.shape == (6, 6)
    # No DARE iterations on the load_from_table path — by contract.
    assert ctrl.dare_iterations == 0


@pytest.mark.skipif(
    not (REFERENCE_BIN.is_file() and REFERENCE_JSON.is_file()),
    reason="reference files not yet generated",
)
def test_loaded_K_matches_source_json_at_every_anchor() -> None:
    """For every anchor in the reference table, the K matrix loaded
    via load_from_bytes must equal the K matrix written by
    tools/dare_offline_runner.py (R7.3.1).
    """
    blob = REFERENCE_BIN.read_bytes()
    src = json.loads(REFERENCE_JSON.read_text(encoding="utf-8"))
    anchors_json = src["anchors"]
    assert len(anchors_json) == 50, "reference table must hold 50 anchors"

    for idx, anchor_json in enumerate(anchors_json):
        err, ctrl = gnc.LqrController.load_from_bytes(blob, idx)
        assert err == gnc.LqrError.Ok, (
            f"anchor {idx}: {gnc.lqr_error_name(err)}"
        )
        K_loaded = np.asarray(ctrl.gain)
        K_source = np.asarray(anchor_json["K_matrix"], dtype=np.float64)
        # IEEE 754 round-trip is exact for double precision — assert
        # bit-for-bit equality, not just approx.
        np.testing.assert_array_equal(
            K_loaded, K_source,
            err_msg=f"K drift at anchor {idx} (mach={anchor_json['mach']}, "
                    f"alt={anchor_json['altitude_m']})"
        )
        P_loaded = np.asarray(ctrl.cost_to_go)
        P_source = np.asarray(anchor_json["P_matrix"], dtype=np.float64)
        np.testing.assert_array_equal(
            P_loaded, P_source,
            err_msg=f"P drift at anchor {idx}"
        )


# ---------------------------------------------------------------------------
# 2. Parity vs in-process DARE at the BASELINE anchor
#    (mach=1.0, altitude=0 → control_authority_scale=1.0)
# ---------------------------------------------------------------------------
@pytest.mark.skipif(
    not (REFERENCE_BIN.is_file() and REFERENCE_JSON.is_file()),
    reason="reference files not yet generated",
)
def test_baseline_anchor_K_matches_in_process_dare() -> None:
    """The (mach=1, alt=0) anchor is the contract: it MUST produce
    the same K as `solve_dare(LqrControllerParams::make_default(...))`.
    This is what makes the in-process DARE → load-from-table swap
    safe (R7.3.4 will rely on it).
    """
    src = json.loads(REFERENCE_JSON.read_text(encoding="utf-8"))

    # Find the baseline anchor index.
    baseline_idx = None
    for idx, a in enumerate(src["anchors"]):
        if a["mach"] == 1.0 and a["altitude_m"] == 0.0:
            baseline_idx = idx
            break
    assert baseline_idx is not None, "baseline anchor missing from reference"

    blob = REFERENCE_BIN.read_bytes()
    err, ctrl_loaded = gnc.LqrController.load_from_bytes(blob, baseline_idx)
    assert err == gnc.LqrError.Ok

    # In-process DARE with make_default(dt=0.01).
    params = gnc.LqrControllerParams.make_default(0.01)
    ctrl_dare = gnc.LqrController(params)

    K_loaded = np.asarray(ctrl_loaded.gain)
    K_dare = np.asarray(ctrl_dare.gain)
    np.testing.assert_array_equal(
        K_loaded, K_dare,
        err_msg="baseline anchor K differs from in-process DARE — "
                "the loader contract that R7.3.4 relies on is broken"
    )


# ---------------------------------------------------------------------------
# 3. Rejection branches reachable through the Python binding
# ---------------------------------------------------------------------------
def test_load_from_bytes_rejects_truncated_blob() -> None:
    err, ctrl = gnc.LqrController.load_from_bytes(b"", 0)
    assert err != gnc.LqrError.Ok
    assert ctrl is None


def test_load_from_bytes_rejects_bad_magic() -> None:
    # 32 bytes of zeros — passes the TooSmall check but fails BadMagic.
    junk = b"\x00" * 100
    err, ctrl = gnc.LqrController.load_from_bytes(junk, 0)
    assert err != gnc.LqrError.Ok
    assert ctrl is None


@pytest.mark.skipif(
    not REFERENCE_BIN.is_file(),
    reason="reference binary not generated yet",
)
def test_load_from_bytes_rejects_anchor_index_out_of_range() -> None:
    blob = REFERENCE_BIN.read_bytes()
    err, ctrl = gnc.LqrController.load_from_bytes(blob, 999)
    assert err == gnc.LqrError.AnchorIndexOutOfRange
    assert ctrl is None


@pytest.mark.skipif(
    not REFERENCE_BIN.is_file(),
    reason="reference binary not generated yet",
)
def test_load_from_bytes_rejects_corrupted_crc() -> None:
    """Flip a single bit anywhere inside the anchor region — the CRC
    rejection in `load_gain_table` shows up as a NullTableHeader (the
    binding maps loader failures into the LqrError surface).
    """
    blob = bytearray(REFERENCE_BIN.read_bytes())
    # Flip a bit in the K matrix of anchor 5.
    blob[160 + 5 * 904 + 16] ^= 0x01
    err, ctrl = gnc.LqrController.load_from_bytes(bytes(blob), 0)
    assert err != gnc.LqrError.Ok
    assert ctrl is None


@pytest.mark.skipif(
    not REFERENCE_BIN.is_file(),
    reason="reference binary not generated yet",
)
def _unstable_artifact_blob() -> bytes:
    blob = bytearray(REFERENCE_BIN.read_bytes())
    anchor0 = 160
    a_offset = anchor0 + 16 + 18 * 8 + 36 * 8
    b_offset = a_offset + 36 * 8
    for i in range(36):
        struct.pack_into("<d", blob, a_offset + i * 8, 0.0)
    struct.pack_into("<d", blob, a_offset, 1.1)
    for i in range(18):
        struct.pack_into("<d", blob, b_offset + i * 8, 0.0)
    struct.pack_into("<I", blob, len(blob) - 4,
                     zlib.crc32(blob[:-4]) & 0xFFFFFFFF)
    return bytes(blob)


def test_load_from_bytes_rejects_unstable_stamped_closed_loop() -> None:
    """A valid CRC must not let an unstable artifact declare readiness."""
    err, ctrl = gnc.LqrController.load_from_bytes(_unstable_artifact_blob(), 0)
    assert err == gnc.LqrError.NonStabilisable
    assert ctrl is None


def test_scheduler_from_bytes_rejects_unstable_anchor_before_publication() -> None:
    """Simulator C++ scheduler loading enforces the same anchor gate as firmware."""
    err, scheduler = gnc.LqrScheduler2D.load_from_bytes(
        _unstable_artifact_blob())
    assert err == gnc.LqrError.NonStabilisable
    assert scheduler is None


@pytest.mark.skipif(
    not REFERENCE_BIN.is_file(),
    reason="reference binary not generated yet",
)
def test_load_from_bytes_rejects_legacy_v1_artifact() -> None:
    blob = bytearray(REFERENCE_BIN.read_bytes())
    struct.pack_into("<H", blob, 4, 1)
    struct.pack_into("<I", blob, len(blob) - 4,
                     zlib.crc32(blob[:-4]) & 0xFFFFFFFF)
    err, ctrl = gnc.LqrController.load_from_bytes(bytes(blob), 0)
    assert err != gnc.LqrError.Ok
    assert ctrl is None


# ---------------------------------------------------------------------------
# 4. Enum surface — every LqrError value has a name string
# ---------------------------------------------------------------------------
def test_every_lqr_error_value_has_a_name() -> None:
    """The C++ `lqr_error_name` must cover every enum value declared
    in Python. Missing values would return the sentinel string.
    """
    for value in gnc.LqrError.__members__.values():
        name = gnc.lqr_error_name(value)
        assert name.startswith("LqrError::")
        assert name != "LqrError::Unknown", (
            f"LqrError.{value.name} missing from lqr_error_name switch"
        )


# ---------------------------------------------------------------------------
# 5. Compile-time / behavioural noexcept guarantee
# ---------------------------------------------------------------------------
def test_load_from_bytes_does_not_raise_on_any_bad_input() -> None:
    """The binding wraps a noexcept C++ factory — Python must NEVER
    see a thrown C++ exception, only LqrError values. Pathological
    inputs (None bytes, negative index reflected as huge uint32, ...)
    should still return an error pair, not raise.
    """
    # None-ish inputs that we expect Python's type system to coerce
    # or the binding to reject gracefully.
    for bad in (b"", b"\x00", b"\xff" * 36, b"JGTB" + b"\x00" * 32):
        err, ctrl = gnc.LqrController.load_from_bytes(bad, 0)
        # Some inputs may pass type checks but fail at the loader —
        # the contract is "no Python exception", not "always Ok".
        assert isinstance(err, gnc.LqrError)
        assert ctrl is None or err == gnc.LqrError.Ok


# ---------------------------------------------------------------------------
# 6. R7.3.3b — LqrController.try_from_params
# ---------------------------------------------------------------------------
def test_try_from_params_accepts_make_default() -> None:
    """The default plant must round-trip through the noexcept factory
    with `LqrError.Ok` and produce a working controller."""
    params = gnc.LqrControllerParams.make_default(0.01)
    err, ctrl = gnc.LqrController.try_from_params(params)
    assert err == gnc.LqrError.Ok, gnc.lqr_error_name(err)
    assert ctrl is not None
    K = np.asarray(ctrl.gain)
    assert K.shape == (3, 6)
    assert ctrl.dare_iterations > 0


def test_try_from_params_matches_throwing_constructor_K() -> None:
    """The noexcept factory must produce a K matrix byte-equivalent to
    the legacy throwing constructor for the same params (R7.3.3b
    contract that R7.3.3c relies on)."""
    params = gnc.LqrControllerParams.make_default(0.01)
    via_throw = gnc.LqrController(params)
    err, via_factory = gnc.LqrController.try_from_params(params)
    assert err == gnc.LqrError.Ok
    np.testing.assert_array_equal(
        np.asarray(via_factory.gain), np.asarray(via_throw.gain)
    )


def test_try_from_params_rejects_bad_A_shape() -> None:
    params = gnc.LqrControllerParams.make_default(0.01)
    params.A = np.eye(5)  # wrong (5×5 vs 6×6)
    err, ctrl = gnc.LqrController.try_from_params(params)
    assert err == gnc.LqrError.BadParamShape
    assert ctrl is None


# ---------------------------------------------------------------------------
# 7. R7.3.3b — LqrScheduler.try_from_points
# ---------------------------------------------------------------------------
def _make_point(mach: float, scalar: float):
    p = gnc.LqrSchedulePoint()
    p.mach = mach
    p.K = scalar * np.ones((3, 6))
    return p


def test_try_from_points_accepts_multi_anchor_schedule() -> None:
    pts = [_make_point(0.5, 5.0),
           _make_point(1.0, 10.0),
           _make_point(2.0, 20.0)]
    err, sched = gnc.LqrScheduler.try_from_points(pts)
    assert err == gnc.LqrError.Ok, gnc.lqr_error_name(err)
    assert sched is not None
    assert sched.size() == 3
    assert sched.mach_min == 0.5
    assert sched.mach_max == 2.0


def test_try_from_points_rejects_empty_list() -> None:
    err, sched = gnc.LqrScheduler.try_from_points([])
    assert err == gnc.LqrError.ScheduleEmpty
    assert sched is None


def test_try_from_points_rejects_duplicate_mach() -> None:
    pts = [_make_point(1.0, 5.0), _make_point(1.0, 10.0)]
    err, sched = gnc.LqrScheduler.try_from_points(pts)
    assert err == gnc.LqrError.DuplicateMach
    assert sched is None


def test_try_from_points_rejects_non_finite_mach() -> None:
    pts = [_make_point(float("nan"), 5.0)]
    err, sched = gnc.LqrScheduler.try_from_points(pts)
    assert err == gnc.LqrError.NonFiniteAnchor
    assert sched is None


def test_try_from_points_matches_throwing_constructor() -> None:
    """Noexcept factory output equals the legacy throwing constructor
    state for the same input."""
    pts_a = [_make_point(0.5, 5.0),
             _make_point(1.0, 10.0),
             _make_point(2.0, 20.0)]
    pts_b = [_make_point(0.5, 5.0),
             _make_point(1.0, 10.0),
             _make_point(2.0, 20.0)]
    via_throw = gnc.LqrScheduler(pts_a)
    err, via_factory = gnc.LqrScheduler.try_from_points(pts_b)
    assert err == gnc.LqrError.Ok
    # Equal queries at any Mach.
    for m in [0.0, 0.5, 0.7, 1.0, 1.5, 2.0, 3.0]:
        np.testing.assert_array_equal(
            np.asarray(via_throw.gain_at_mach(m)),
            np.asarray(via_factory.gain_at_mach(m)),
        )
