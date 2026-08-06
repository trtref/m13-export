"""R11-PYBIND — Parity tests for the SceneMatcher (DSMAC) binding.

The C++ primitive (R11.6.3) lives in
``core_cpp/src/gnc/scene_matcher.cpp`` and implements the DSMAC
template-correlation pipeline (Henkel 1982, DMA 1992, Lewis 1995).
These tests confirm the binding round-trips Eigen::MatrixXd images
and Vector2d positions, that the verdict cascade enums are
reachable, and that a self-match against a noisy variant of the
template still surfaces a Fix with NCC very close to 1.

@req SR-DSN-DSMAC-001 SR-DSN-DSMAC-002 SR-DSN-DSMAC-003
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import m13_py  # noqa: E402

gnc = m13_py.gnc


# ---------------------------------------------------------------------------
# Test helpers — fixed-RNG deterministic terrain patch so the asserts
# below stay reproducible across CI runs.
# ---------------------------------------------------------------------------
def make_patch(seed: int = 42, n: int = 32) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return rng.uniform(0.0, 255.0, size=(n, n)).astype(np.float64)


# ---------------------------------------------------------------------------
# 1. SceneMatchVerdict enum coverage.
# ---------------------------------------------------------------------------
def test_scene_match_verdict_enum_members_reachable() -> None:
    members = {m.name for m in gnc.SceneMatchVerdict.__members__.values()}
    assert members == {
        "Fix",
        "NoFix",
        "MultipleStrongMatches",
        "OutOfSearchWindow",
        "EmptyDatabase",
    }


# ---------------------------------------------------------------------------
# 2. ReferenceTemplate round-trips its Eigen::MatrixXd image +
#     Eigen::Vector2d world_position through the def_property pair.
# ---------------------------------------------------------------------------
def test_reference_template_round_trips_image_and_position() -> None:
    patch = make_patch()
    t = gnc.ReferenceTemplate()
    t.image = patch
    t.world_position_m = np.array([100.0, 200.0])
    t.pixels_per_meter = 2.5

    np.testing.assert_allclose(np.asarray(t.image), patch, rtol=1e-12)
    np.testing.assert_allclose(
        np.asarray(t.world_position_m), [100.0, 200.0], rtol=1e-12
    )
    assert t.pixels_per_meter == pytest.approx(2.5, rel=1e-12)


# ---------------------------------------------------------------------------
# 3. Empty database ⇒ EmptyDatabase verdict (short-circuit per header).
# ---------------------------------------------------------------------------
def test_empty_database_returns_empty_database_verdict() -> None:
    spec = gnc.SceneMatcherSpec()
    query = gnc.SceneMatcherQuery()
    query.live_image = make_patch(seed=1)
    query.expected_position_m = np.array([0.0, 0.0])
    query.expected_pixels_per_meter = 1.0

    r = gnc.match_scene(spec, [], query)
    assert r.verdict == gnc.SceneMatchVerdict.EmptyDatabase
    assert r.best_template_index == -1


# ---------------------------------------------------------------------------
# 4. Self-match — when the live image IS the template (NCC = 1.0
#     identically at the centre offset) the matcher returns Fix.
# ---------------------------------------------------------------------------
def test_self_match_returns_fix_with_unit_correlation() -> None:
    patch = make_patch(seed=7, n=48)
    t = gnc.ReferenceTemplate()
    t.image = patch
    t.world_position_m = np.array([500.0, 250.0])
    t.pixels_per_meter = 1.0

    spec = gnc.SceneMatcherSpec()
    spec.correlation_threshold = 0.6
    spec.search_window_pixels = 4
    spec.enable_multiscale = False
    spec.multiscale_levels = 1
    spec.min_template_size_pixels = 8

    query = gnc.SceneMatcherQuery()
    query.live_image = patch.copy()
    query.expected_position_m = np.array([500.0, 250.0])
    query.expected_pixels_per_meter = 1.0

    r = gnc.match_scene(spec, [t], query)
    assert r.verdict == gnc.SceneMatchVerdict.Fix
    assert r.peak_correlation == pytest.approx(1.0, rel=1e-9)
    assert r.best_template_index == 0


# ---------------------------------------------------------------------------
# 5. NCC of an image with itself = 1.0 (Lewis 1995 §4, perfect match).
# ---------------------------------------------------------------------------
def test_normalised_cross_correlation_self_is_unity() -> None:
    a = make_patch(seed=3, n=24)
    val = gnc.normalised_cross_correlation(a, a)
    assert val == pytest.approx(1.0, rel=1e-12)


# ---------------------------------------------------------------------------
# 6. NCC of an image vs its negative = −1.0 (perfect anti-correlation;
#     b = constant − a so NCC = −1 per the header docstring).
# ---------------------------------------------------------------------------
def test_normalised_cross_correlation_negation_is_minus_one() -> None:
    a = make_patch(seed=11, n=24)
    b = (255.0 - a).astype(np.float64)  # b = c − a affine, slope negative
    val = gnc.normalised_cross_correlation(a, b)
    assert val == pytest.approx(-1.0, rel=1e-12)


# ---------------------------------------------------------------------------
# 7. Mismatched live image (uncorrelated noise vs template) ⇒ NoFix or
#     low peak correlation.
# ---------------------------------------------------------------------------
def test_uncorrelated_live_image_returns_low_peak_or_no_fix() -> None:
    template_patch = make_patch(seed=100, n=32)
    live_patch = make_patch(seed=999, n=32)

    t = gnc.ReferenceTemplate()
    t.image = template_patch
    t.world_position_m = np.array([0.0, 0.0])
    t.pixels_per_meter = 1.0

    spec = gnc.SceneMatcherSpec()
    spec.correlation_threshold = 0.9  # high bar
    spec.search_window_pixels = 0     # exact-overlap test only
    spec.enable_multiscale = False
    spec.multiscale_levels = 1
    spec.min_template_size_pixels = 8

    query = gnc.SceneMatcherQuery()
    query.live_image = live_patch
    query.expected_position_m = np.array([0.0, 0.0])
    query.expected_pixels_per_meter = 1.0

    r = gnc.match_scene(spec, [t], query)
    # Uncorrelated noise patches should fall well below the 0.9 bar.
    assert r.peak_correlation < 0.9
    assert r.verdict == gnc.SceneMatchVerdict.NoFix


# ---------------------------------------------------------------------------
# 8. validate_scene_matcher_spec rejects out-of-range threshold.
# ---------------------------------------------------------------------------
def test_validate_rejects_threshold_above_one() -> None:
    spec = gnc.SceneMatcherSpec()
    spec.correlation_threshold = 1.5
    with pytest.raises(gnc.SceneMatcherError):
        gnc.validate_scene_matcher_spec(spec)


# ---------------------------------------------------------------------------
# 9. slide_template — exact overlap at offset (0, 0) returns the
#     maximum NCC value (1.0) for a self-match.
# ---------------------------------------------------------------------------
def test_slide_template_self_match_best_offset_is_zero() -> None:
    patch = make_patch(seed=5, n=32)
    # Embed the template at the centre of a larger live image.
    live = np.zeros((48, 48), dtype=np.float64)
    live[8:40, 8:40] = patch

    r = gnc.slide_template(live, patch, search_window_pixels=4)
    assert r.best_offset_x == 0
    assert r.best_offset_y == 0
    assert r.best_ncc == pytest.approx(1.0, rel=1e-12)
