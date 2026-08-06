"""RC1a/RC1c — Underground-launch disclosure collector + enforcement tests.

Locks the fix for the "rocket launches 5 m underground, silently" bug: the
schema validator only checks the MSL↔HAE geoid conversion and never compares
the authored launch altitude against the SRTM terrain at its lat/lon, so a site
below its own terrain used to be integrated out of the hole with no warning and
no rejection. ``collect_launch_site_terrain_warnings`` surfaces the burial as an
``error`` warning; ``raise_if_launch_below_terrain`` blocks it in BOTH sandbox
and strict (invalid data, not explorable physics).

Rule #59 (test-the-tester): the guard now has its own tests.

@req SR-DSN-SANDBOX-WARN-004 Rule #13 Rule #36 Rule #74
"""
from __future__ import annotations

import math

import pytest
from fastapi import HTTPException

from m13_py.server._warnings import (
    LAUNCH_BELOW_TERRAIN_RULE,
    LAUNCH_BELOW_TERRAIN_TOLERANCE_M,
    RunWarning,
    collect_launch_site_terrain_warnings,
    raise_if_launch_below_terrain,
)


# --------------------------------------------------------------------------
# collect_launch_site_terrain_warnings
# --------------------------------------------------------------------------
def test_buried_site_emits_single_error_warning():
    # Founding case: pad 2250 m HAE, terrain 2255 m HAE ⇒ 5 m underground.
    out = collect_launch_site_terrain_warnings(
        launch_altitude_hae_m=2250.0,
        terrain_ground_hae_m=2255.0,
    )
    assert len(out) == 1
    w = out[0]
    assert w.rule == LAUNCH_BELOW_TERRAIN_RULE
    assert w.severity == "error"
    assert w.details["below_terrain_m"] == pytest.approx(5.0)
    assert w.details["launch_altitude_hae_m"] == pytest.approx(2250.0)
    assert w.details["terrain_ground_hae_m"] == pytest.approx(2255.0)
    assert "underground" in w.message.lower()


def test_site_above_terrain_is_clean():
    out = collect_launch_site_terrain_warnings(
        launch_altitude_hae_m=2260.0,
        terrain_ground_hae_m=2255.0,
    )
    assert out == []


def test_site_on_terrain_is_clean():
    out = collect_launch_site_terrain_warnings(
        launch_altitude_hae_m=2255.0,
        terrain_ground_hae_m=2255.0,
    )
    assert out == []


def test_sub_tolerance_burial_is_tolerated():
    # 0.5 m below terrain is within the pad-slop tolerance ⇒ no warning.
    out = collect_launch_site_terrain_warnings(
        launch_altitude_hae_m=2254.5,
        terrain_ground_hae_m=2255.0,
    )
    assert out == []


def test_just_beyond_tolerance_warns():
    depth = LAUNCH_BELOW_TERRAIN_TOLERANCE_M + 0.5
    out = collect_launch_site_terrain_warnings(
        launch_altitude_hae_m=0.0,
        terrain_ground_hae_m=depth,
    )
    assert len(out) == 1
    assert out[0].details["below_terrain_m"] == pytest.approx(depth)


def test_terrain_none_skips_check():
    # flat-NED / constant-shell compatibility path has no terrain datum.
    out = collect_launch_site_terrain_warnings(
        launch_altitude_hae_m=-500.0,
        terrain_ground_hae_m=None,
    )
    assert out == []


def test_launch_none_skips_check():
    out = collect_launch_site_terrain_warnings(
        launch_altitude_hae_m=None,
        terrain_ground_hae_m=2255.0,
    )
    assert out == []


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_non_finite_inputs_skip_check(bad):
    assert collect_launch_site_terrain_warnings(
        launch_altitude_hae_m=bad, terrain_ground_hae_m=2255.0,
    ) == []
    assert collect_launch_site_terrain_warnings(
        launch_altitude_hae_m=2250.0, terrain_ground_hae_m=bad,
    ) == []


def test_deterministic_same_inputs_same_output():
    kw = dict(launch_altitude_hae_m=2250.0, terrain_ground_hae_m=2255.0)
    a = collect_launch_site_terrain_warnings(**kw)
    b = collect_launch_site_terrain_warnings(**kw)
    assert a[0].model_dump() == b[0].model_dump()


# --------------------------------------------------------------------------
# raise_if_launch_below_terrain
# --------------------------------------------------------------------------
def test_enforcement_raises_422_on_burial():
    warnings = collect_launch_site_terrain_warnings(
        launch_altitude_hae_m=2250.0, terrain_ground_hae_m=2255.0,
    )
    with pytest.raises(HTTPException) as exc:
        raise_if_launch_below_terrain(warnings)
    assert exc.value.status_code == 422
    assert exc.value.detail["reason"] == "launch_site_below_terrain"
    assert exc.value.detail["warnings"][0]["rule"] == LAUNCH_BELOW_TERRAIN_RULE


def test_enforcement_noop_without_burial():
    # Unrelated warnings must not trip the burial block.
    warnings = [RunWarning(rule="rule-18", severity="error", message="x")]
    assert raise_if_launch_below_terrain(warnings) is None


def test_enforcement_noop_on_empty():
    assert raise_if_launch_below_terrain([]) is None
