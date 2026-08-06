"""J-R7.21.21-F3 — Launcher config auto-sizing (Rule #16 / #36).

Closes Finding #2 of the Page 2.3 (Launch platform) Rule #31 deep inspection.
Pre-fix the picked launcher archetype reached the sim but always at the C++
CANONICAL defaults (a 1 m tube for a 5 m rocket, the 9.5 m default rail for a
0.3 m rocket), regardless of the rocket's actual dimensions — divergent from
the 3D preview, which already auto-scales (render-only, ``launcherScale.ts``).
``presets._resolve_launcher_config`` now sizes the launcher's DIMENSIONAL
fields to ``preset.L_ref`` + ``preset.body_diameter_m``, schema-clamped so the
C++ constructor validator never 422s a well-formed rocket; an explicit
``launcher_config`` (the future J-R7.21.16 form) still wins per-field.

Maps to the Rule #29 essential set:
* essential #4 (wire-level / reach) — all 8 dimensional archetypes attach via
  the full ``build_simulator`` path for a real preset.
* essential #1 (adversarial)        — non-finite/≤0 dims fall back to {} (#12).
* Rule #14 drift guard              — every mapped field exists in the C++
                                      ``param_schema`` (single source).

@req SR-LAUNCH-IFACE-001 Rule #16 Rule #36
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402

import m13_py  # noqa: E402
from m13_py.server import presets  # noqa: E402

# The 8 dimensional archetypes (free_body + aircraft_pylon have no
# rocket-driven config dimensions — pylon is carrier-velocity/ejector only).
_DIM_ARCHETYPES = sorted(presets._LAUNCHER_DIM_MAP.keys())

# Representative rocket sizes spanning the fleet: tiny tactical (Stinger
# class), medium tactical, large strategic — (length_m, diameter_m).
_ROCKETS = {
    "tiny": (1.5, 0.07),
    "medium": (5.0, 0.5),
    "huge": (20.0, 3.0),
}


def _props(arch: str) -> dict:
    return m13_py.launchers.get_schema(arch).get("properties", {})


# ---------------------------------------------------------------------------
# Rule #14 drift guard — every mapped field exists in the C++ param_schema
# ---------------------------------------------------------------------------

def test_dim_map_fields_exist_in_param_schema() -> None:
    for arch, entries in presets._LAUNCHER_DIM_MAP.items():
        props = _props(arch)
        for field_name, source, _factor in entries:
            assert source in ("length", "diameter"), f"{arch}: bad source {source!r}"
            assert field_name in props, (
                f"{arch}: _LAUNCHER_DIM_MAP field {field_name!r} not in the C++ "
                f"param_schema (Rule #14 cross-language drift)"
            )


def test_dependent_dim_fields_exist_in_param_schema() -> None:
    for arch, (dep_field, anchor_field, _f) in presets._LAUNCHER_DEPENDENT_DIM.items():
        props = _props(arch)
        assert dep_field in props, f"{arch}: dependent {dep_field!r} not in schema"
        assert anchor_field in props, f"{arch}: anchor {anchor_field!r} not in schema"


def test_eight_dimensional_archetypes_mapped() -> None:
    # free_body + aircraft_pylon are intentionally absent (no rocket dims).
    assert "free_body" not in presets._LAUNCHER_DIM_MAP
    assert "aircraft_pylon" not in presets._LAUNCHER_DIM_MAP
    assert len(_DIM_ARCHETYPES) == 8


# ---------------------------------------------------------------------------
# The key test — all dimensional archetypes attach for every rocket size,
# 0 rejections (the C++ ctor validator runs on attach; a clamp miss raises).
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("arch", _DIM_ARCHETYPES)
def test_derived_config_attaches_for_all_rocket_sizes(arch: str) -> None:
    for label, (length, diam) in _ROCKETS.items():
        cfg = presets._derive_launcher_config_for_rocket(arch, length, diam)
        assert cfg, f"{arch}/{label}: expected a non-empty derived config"
        sim = presets.build_simulator(
            "aim9_lite", dt=0.01, duration=0.1,
            stop_on_ground_impact=False, launcher_type=None,
        )
        # The C++ launcher constructor validator runs inside attach_launcher;
        # a value outside [min,max] (or rail_effective > rail_length) would
        # JIHAD_ASSERT → ValueError. No raise == every clamped value is valid.
        sim.attach_launcher(arch, cfg)
        assert sim.has_launcher() is True, f"{arch}/{label}: launcher not attached"


@pytest.mark.parametrize("arch", _DIM_ARCHETYPES)
def test_full_build_path_attaches_autosized_launcher(arch: str) -> None:
    """essential #4 — the resolver is wired into build_simulator's attach call,
    so the operator's archetype pick reaches the sim auto-sized to the rocket."""
    sim = presets.build_simulator(
        "aim9_lite", dt=0.01, duration=0.1,
        stop_on_ground_impact=False, launcher_type=arch,
    )
    assert sim.has_launcher() is True


# ---------------------------------------------------------------------------
# Scaling tracks the rocket (proves the dimension reaches the field, not the
# C++ default) + clamps to the schema bounds.
# ---------------------------------------------------------------------------

def test_tube_length_and_bore_track_rocket() -> None:
    small = presets._derive_launcher_config_for_rocket("tube", 4.0, 0.4)
    big = presets._derive_launcher_config_for_rocket("tube", 8.0, 0.4)
    assert small["tube_length_m"] == pytest.approx(4.2, rel=1e-6)   # 4.0 × 1.05
    assert big["tube_length_m"] == pytest.approx(8.4, rel=1e-6)     # 8.0 × 1.05
    assert small["tube_inner_diameter_m"] == pytest.approx(0.432, rel=1e-6)  # 0.4 × 1.08
    # The whole point: NOT stuck at the C++ default 1.0 m tube.
    assert small["tube_length_m"] != pytest.approx(1.0)


def test_clamps_to_schema_min_and_max() -> None:
    # Huge rocket → clamp to tube max (25 m length, 2.5 m bore).
    huge = presets._derive_launcher_config_for_rocket("tube", 40.0, 4.0)
    assert huge["tube_length_m"] == pytest.approx(25.0)
    assert huge["tube_inner_diameter_m"] == pytest.approx(2.5)
    # Tiny rocket → clamp to tube min (0.3 m length, 0.04 m bore).
    tiny = presets._derive_launcher_config_for_rocket("tube", 0.1, 0.02)
    assert tiny["tube_length_m"] == pytest.approx(0.3)
    assert tiny["tube_inner_diameter_m"] == pytest.approx(0.04)


def test_rail_effective_never_exceeds_rail_length() -> None:
    for length, diam in _ROCKETS.values():
        cfg = presets._derive_launcher_config_for_rocket("rail", length, diam)
        assert 0.0 < cfg["rail_effective_length_m"] <= cfg["rail_length_m"]
    # The pathological short rail that would 422 with the 4.85 m C++ default.
    short = presets._derive_launcher_config_for_rocket("rail", 0.2, 0.05)
    assert 0.0 < short["rail_effective_length_m"] <= short["rail_length_m"]


# ---------------------------------------------------------------------------
# Merge order — explicit config wins per-field (the J-R7.21.16 form path).
# ---------------------------------------------------------------------------

def test_explicit_config_wins_per_field() -> None:
    resolved = presets._resolve_launcher_config("tube", {"tube_length_m": 7.0}, 5.0, 0.5)
    assert resolved["tube_length_m"] == 7.0                       # explicit wins
    assert resolved["tube_inner_diameter_m"] == pytest.approx(0.54)  # derived fills


def test_explicit_none_does_not_override_derived() -> None:
    resolved = presets._resolve_launcher_config("tube", {"tube_length_m": None}, 5.0, 0.5)
    assert resolved["tube_length_m"] == pytest.approx(5.25)       # derived, None ignored


def test_resolve_with_no_explicit_equals_derived() -> None:
    derived = presets._derive_launcher_config_for_rocket("tube", 5.0, 0.5)
    assert presets._resolve_launcher_config("tube", None, 5.0, 0.5) == derived
    assert presets._resolve_launcher_config("tube", {}, 5.0, 0.5) == derived


# ---------------------------------------------------------------------------
# Archetypes without rocket-driven dims + adversarial geometry (Rule #12).
# ---------------------------------------------------------------------------

def test_free_body_and_pylon_have_no_derived_dims() -> None:
    assert presets._derive_launcher_config_for_rocket("free_body", 5.0, 0.5) == {}
    assert presets._derive_launcher_config_for_rocket("aircraft_pylon", 5.0, 0.5) == {}


def test_nonfinite_or_nonpositive_dims_return_empty() -> None:
    assert presets._derive_launcher_config_for_rocket("tube", float("nan"), 0.5) == {}
    assert presets._derive_launcher_config_for_rocket("tube", 5.0, float("inf")) == {}
    assert presets._derive_launcher_config_for_rocket("tube", 0.0, 0.5) == {}
    assert presets._derive_launcher_config_for_rocket("tube", 5.0, -1.0) == {}
