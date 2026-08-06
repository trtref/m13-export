#!/usr/bin/env python3
"""Phase 11 J-11.4.7 — Catalog-driven presets registry tests.

Locks in the migration from hardcoded synthetic presets to the
``data/rocket_models/`` catalog:

1. ``list_presets`` returns ≥ 14 entries (the real fleet) plus aliases.
2. Every catalog rocket id resolves through ``get_preset`` and carries
   non-zero physical attributes loaded straight from YAML.
3. ``single_stage_tactical`` + ``boost_glide`` aliases preserve their
   names while routing to the configured fleet rockets.
4. ``build_simulator`` accepts both an alias and a real rocket id and
   produces a Simulator that runs at least one snapshot.
5. Unknown preset name raises ``KeyError`` with helpful detail.

@req SR-DATA-001
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import m13_py  # noqa: E402,F401  — bootstraps the binding before server import
from m13_py.server import presets as presets_mod  # noqa: E402


# ---------------------------------------------------------------------------
# Module-scoped fixture: ensure we always exercise the live fleet catalog,
# never a stale cache from a sibling test that swapped the rocket tree.
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _flush_cache() -> None:
    presets_mod._invalidate_cache()
    yield
    presets_mod._invalidate_cache()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_list_presets_includes_full_fleet_plus_aliases() -> None:
    """Catalog ≥ 14 rockets + 2 documented aliases (single_stage_tactical,
    boost_glide). The exact count can grow as new rockets land — assert
    only the lower bound + the known names."""
    presets = presets_mod.list_presets()
    names = {p["name"] for p in presets}

    # Spot-checks: well-known rockets that have lived in the catalog
    # since the J-11.2 fleet golden generation.
    for known in ("Qabthah1", "rocket_canard_warhead_ZO_n"):
        assert known in names, f"missing canonical rocket id: {known}"

    for alias in ("single_stage_tactical", "boost_glide"):
        assert alias in names, f"alias '{alias}' must resolve for backward compat"

    # 14 fleet rockets + 2 aliases = 16 minimum.
    assert len(presets) >= 16, f"expected ≥16 presets, got {len(presets)}"


def test_get_preset_qabthah1_carries_yaml_physics() -> None:
    """Physical attributes for ``Qabthah1`` come straight from
    ``rocket_properties.yaml`` (no synthetic fallback)."""
    p = presets_mod.get_preset("Qabthah1")

    # YAML values pinned in web/public/data/rocket_models/Qabthah1/ (the
    # SSOT after Session 2 — migrated with bit-identical numerics from the
    # legacy 6DOF source).
    assert p.mass_dry == pytest.approx(11.11, abs=1e-3)
    assert p.mass_propellant == pytest.approx(1.63, abs=1e-3)
    assert p.D_body == pytest.approx(0.13, abs=1e-6)
    assert p.L_ref == pytest.approx(1.094, abs=1e-3)

    # Inertia tensor is non-degenerate (Iyy ≈ Izz ≫ Ixx for slender bodies).
    assert p.inertia_dry[1] > p.inertia_dry[0]
    assert p.inertia_full[1] >= p.inertia_dry[1]

    # CG is mass-weighted between dry + propellant; xcg_full must lie
    # between xcg_dry (forward) and the propellant CG (≈ 0.597 m).
    assert p.xcg_dry == pytest.approx(0.5684, abs=1e-3)
    assert 0.5684 < p.xcg_full < 0.6
    # Burn time + thrust profile populated.
    assert p.burn_time_s > 0.0
    assert len(p.thrust_times_s) >= 2
    assert len(p.thrust_profile_n) == len(p.thrust_times_s)
    assert max(p.thrust_profile_n) > 0.0


def test_get_preset_does_not_materialise_unrelated_fleet_entries() -> None:
    """The single-run hot path must not build the all-vehicle registry."""
    assert presets_mod._registry.cache_info().currsize == 0

    preset = presets_mod.get_preset("Qabthah1")

    assert preset.name == "Qabthah1"
    assert presets_mod._registry.cache_info().currsize == 0
    assert presets_mod._preset_for_name.cache_info().currsize == 1


def test_name_listing_does_not_materialise_physics_registry() -> None:
    names = presets_mod.list_preset_names()

    assert "Qabthah1" in names
    assert "single_stage_tactical" in names
    assert presets_mod._registry.cache_info().currsize == 0


def test_aliases_carry_their_legacy_names_but_real_physics() -> None:
    """Alias presets keep the legacy ``name`` field so callers asserting
    on ``preset.name == 'single_stage_tactical'`` keep passing — but
    every numeric attribute matches the alias target verbatim."""
    alias = presets_mod.get_preset("single_stage_tactical")
    target = presets_mod.get_preset("Qabthah1")

    assert alias.name == "single_stage_tactical"
    assert "alias of Qabthah1" in alias.description
    assert alias.mass_dry == target.mass_dry
    assert alias.mass_propellant == target.mass_propellant
    assert alias.burn_time_s == target.burn_time_s
    assert alias.inertia_dry == target.inertia_dry
    assert alias.inertia_full == target.inertia_full
    assert alias.thrust_profile_n == target.thrust_profile_n


def test_build_simulator_works_for_alias_and_real_id() -> None:
    """The simulator must initialise + run for both an alias name and a
    canonical fleet id — proves the mass/inertia wiring downstream of
    the new `_mass_properties()` adapter is consistent."""
    for name in ("single_stage_tactical", "Qabthah1"):
        sim = presets_mod.build_simulator(name, dt=0.01, duration=1.0)
        sim.initialize(
            np.zeros(3),                # pos_ned
            np.zeros(3),                # vel_ned
            np.array([1.0, 0.0, 0.0, 0.0]),  # quat (identity)
            np.zeros(3),                # omega_body
        )
        # One step is enough to confirm the dynamics integrator runs.
        keep_going = sim.step([0.0, 0.0, 0.0, 0.0])
        assert keep_going is True, f"sim failed after first step for '{name}'"
        snap = sim.snapshot
        assert snap.mass > 0.0
        assert snap.t > 0.0


def test_unknown_preset_raises_keyerror_with_detail() -> None:
    with pytest.raises(KeyError) as exc:
        presets_mod.get_preset("does-not-exist")
    detail = str(exc.value)
    assert "does-not-exist" in detail
    # The error should hint at what *is* available.
    assert "have:" in detail


def test_registry_cache_is_idempotent() -> None:
    """Hammering ``_registry`` twice without invalidation returns the
    same dict instance — proves the LRU cache is wired and the catalog
    isn't re-read on every call (otherwise FastAPI's hot path would do
    a 14-rocket disk walk per request)."""
    a = presets_mod._registry()
    b = presets_mod._registry()
    assert a is b
    presets_mod._invalidate_cache()
    c = presets_mod._registry()
    assert c is not a   # distinct dict after cache flush
    assert set(c.keys()) == set(a.keys())   # same content
