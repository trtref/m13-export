"""J-R10.6.3 — Airbreathing trajectory parity (bridge gate).

Pins the trajectory bridge introduced in J-R10.6.3:
``tools/generate_fleet_v2_golden.py`` no longer falls back to the
``F = m_p · Isp · g₀ / t_burn`` synthetic thrust for the air-breathing
fleet (``meteor_lite`` / ``asmp_lite`` / ``x43_lite``); instead the
``stages[1].ramjet`` / ``stages[1].scramjet`` block drives the
``simulate_ramjet_burn`` / ``simulate_scramjet_burn`` C++ models to
obtain the sustainer's average thrust + endurance.

What this file validates

  1. The 3 air-breathing rockets appear in ``data/golden/fleet_v2/manifest.json``
     with finalised goldens (CSV + SHA-256).
  2. Their trajectories run to completion (non-empty history, finite
     achieved_apogee / achieved_range / final_t).
  3. Achieved apogee falls inside a loose sanity band (``[0.3×, 5×]`` of
     YAML-declared ``envelope.apogee_typical_km``) — same bound the R3.13
     fleet acceptance uses for synthetic-aero closure.
  4. Achieved range falls inside an even looser sanity band
     (``[0.05×, 25×]`` of YAML-declared ``envelope.range_typical_km``).
     The wider band is the honest reflection of the *synthetic aero*
     limitation: the YAMLs explicitly declare
     ``provenance.aero_data_provided=false``, so wave drag at supersonic
     and hypersonic Mach is under-modelled; we therefore cannot bind
     range to a ±15 % RMS gate.  The strict gate is queued for
     a future J-R10.6.4 stretch session once classified aero arrives.
  5. The bridge **actually fires** — the sustainer phase modifies the
     thrust profile relative to a pure-booster baseline.  This is the
     anti-vaporware check: if the bridge code path were silently bypassed
     (e.g. the helper returned ``None`` for every rocket), the thrust
     profile would collapse to a 1.5-2 s booster only and the range would
     drop by an order of magnitude.  We assert that the booster-only
     impulse fraction is < 50 % of the total — i.e. the sustainer
     contributes the dominant impulse.

@req SR-PROP-VAL-002 — DAL B airbreathing trajectory bridge gate
@req SR-DSN-RAMJET-001
@req SR-DSN-SCRAMJET-001
@req SR-FLEET-AIRBREATHING-001
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Dict, List

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOLS_DIR = _REPO_ROOT / "tools"
_GOLDEN_DIR = _REPO_ROOT / "data" / "golden" / "fleet_v2"
sys.path.insert(0, str(_TOOLS_DIR))

import generate_fleet_v2_golden as gen  # type: ignore  # noqa: E402


# ---------------------------------------------------------------------------
# Air-breathing rockets under test (added to the fleet in R10.6.1 batch 10
# and bridged to the C++ propulsion models in J-R10.6.3).
# ---------------------------------------------------------------------------

AIRBREATHING_ROCKETS = ("meteor_lite", "asmp_lite", "x43_lite")

# Sanity bands per rocket — apogee and range tolerances vs the YAML's
# open-literature reference value.  Loose by design — see module docstring
# for rationale (synthetic aero ⇒ no wave drag ⇒ range not bindable to
# ±15 % until classified aero arrives).
_APOGEE_RATIO_LO = 0.30
_APOGEE_RATIO_HI = 5.00
_RANGE_RATIO_LO = 0.05
_RANGE_RATIO_HI = 25.00


# ---------------------------------------------------------------------------
# Module-level fixture: load the manifest once.
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def manifest() -> Dict:
    path = _GOLDEN_DIR / "manifest.json"
    assert path.exists(), (
        f"Fleet v2 manifest missing at {path}. "
        "Run ``PYTHONPATH=py_glue python3 tools/generate_fleet_v2_golden.py`` first."
    )
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def scenarios_by_id(manifest: Dict) -> Dict[str, Dict]:
    return {s["rocket_id"]: s for s in manifest["scenarios"]}


# ---------------------------------------------------------------------------
# Per-rocket parametrised assertions
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("rocket_id", AIRBREATHING_ROCKETS)
def test_airbreathing_rocket_is_in_manifest(
    scenarios_by_id: Dict[str, Dict], rocket_id: str
) -> None:
    """Every air-breathing rocket has a finalised golden entry."""
    assert rocket_id in scenarios_by_id, (
        f"{rocket_id}: missing from fleet v2 manifest — air-breathing "
        "trajectory bridge (J-R10.6.3) must add it to the goldens"
    )


@pytest.mark.parametrize("rocket_id", AIRBREATHING_ROCKETS)
def test_csv_exists_and_sha_matches(
    scenarios_by_id: Dict[str, Dict], rocket_id: str
) -> None:
    """CSV file is present and its SHA-256 matches the manifest entry."""
    s = scenarios_by_id[rocket_id]
    csv = _GOLDEN_DIR / s["csv_filename"]
    assert csv.exists(), f"{rocket_id}: CSV missing at {csv}"
    import hashlib

    sha = hashlib.sha256(csv.read_bytes()).hexdigest()
    assert sha == s["sha256"], (
        f"{rocket_id}: SHA-256 drift — manifest {s['sha256']!r} vs disk {sha!r}"
    )


@pytest.mark.parametrize("rocket_id", AIRBREATHING_ROCKETS)
def test_trajectory_completes_with_finite_metrics(
    scenarios_by_id: Dict[str, Dict], rocket_id: str
) -> None:
    """Apogee, range, final-time all finite + positive."""
    s = scenarios_by_id[rocket_id]
    for field in ("achieved_apogee_m", "achieved_range_m", "final_t_s"):
        value = s[field]
        assert math.isfinite(value), f"{rocket_id}.{field} non-finite: {value}"
        assert value > 0.0, f"{rocket_id}.{field} non-positive: {value}"


@pytest.mark.parametrize("rocket_id", AIRBREATHING_ROCKETS)
def test_apogee_within_sanity_band(
    scenarios_by_id: Dict[str, Dict], rocket_id: str
) -> None:
    """Achieved apogee within ``[0.3×, 5×]`` of YAML reference."""
    s = scenarios_by_id[rocket_id]
    ref_km = s.get("reference_apogee_km")
    assert ref_km is not None and ref_km > 0.0, (
        f"{rocket_id}: envelope.apogee_typical_km not declared in YAML"
    )
    achieved_km = s["achieved_apogee_m"] / 1000.0
    ratio = achieved_km / ref_km
    assert _APOGEE_RATIO_LO <= ratio <= _APOGEE_RATIO_HI, (
        f"{rocket_id}: achieved apogee {achieved_km:.2f} km vs "
        f"reference {ref_km:.2f} km → ratio {ratio:.3f} not in "
        f"[{_APOGEE_RATIO_LO}, {_APOGEE_RATIO_HI}]"
    )


@pytest.mark.parametrize("rocket_id", AIRBREATHING_ROCKETS)
def test_range_within_sanity_band(
    scenarios_by_id: Dict[str, Dict], rocket_id: str
) -> None:
    """Achieved range within ``[0.05×, 25×]`` of YAML reference.

    Wider band reflects the synthetic aero limitation acknowledged in the
    fleet YAMLs (``provenance.aero_data_provided=false``); see module
    docstring for the tighter ±15 % RMS gate's deferral rationale.
    """
    s = scenarios_by_id[rocket_id]
    ref_km = s.get("reference_range_km")
    assert ref_km is not None and ref_km > 0.0, (
        f"{rocket_id}: envelope.range_typical_km not declared in YAML"
    )
    achieved_km = s["achieved_range_m"] / 1000.0
    ratio = achieved_km / ref_km
    assert _RANGE_RATIO_LO <= ratio <= _RANGE_RATIO_HI, (
        f"{rocket_id}: achieved range {achieved_km:.2f} km vs "
        f"reference {ref_km:.2f} km → ratio {ratio:.3f} not in "
        f"[{_RANGE_RATIO_LO}, {_RANGE_RATIO_HI}]"
    )


# ---------------------------------------------------------------------------
# Anti-vaporware check — the bridge ACTUALLY fires, not silently bypassed.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("rocket_id", AIRBREATHING_ROCKETS)
def test_bridge_actually_fires(rocket_id: str) -> None:
    """``_build_airbreathing_thrust_profile`` returns a non-None composite
    for every air-breathing rocket and the sustainer phase dominates the
    delivered impulse.

    This is the Rule-#5 mission-journey anti-vaporware probe: if the
    bridge code were silently bypassed (helper returned ``None`` for
    every rocket, or the dispatch missed the ramjet/scramjet branch),
    the thrust profile would collapse to a booster-only ~2 s burn and
    this test would fail loudly.  By asserting the sustainer impulse is
    at least 50 % of total impulse we guarantee the air-breathing
    physics is what's driving the trajectory, not the legacy synthetic
    branch.
    """
    import yaml

    yaml_path = (
        _REPO_ROOT
        / "web"
        / "public"
        / "data"
        / "rocket_models"
        / rocket_id
        / "rocket_properties.yaml"
    )
    raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    result = gen._build_airbreathing_thrust_profile(raw)
    assert result is not None, (
        f"{rocket_id}: _build_airbreathing_thrust_profile returned None — "
        "the bridge is not firing; trajectory would fall back to synthetic"
    )
    times, thrusts, peak_thrust, total_burn, engine_kind = result

    # Engine kind matches the YAML stage propellant.
    expected_kind = raw["stages"][1].get("propellant")
    assert engine_kind == expected_kind, (
        f"{rocket_id}: engine_kind={engine_kind!r} but YAML "
        f"stages[1].propellant={expected_kind!r}"
    )
    assert engine_kind in ("ramjet", "scramjet"), (
        f"{rocket_id}: engine_kind {engine_kind!r} is not air-breathing"
    )

    # Profile integrity: monotonically increasing time, finite & non-negative
    # thrust, matching lengths.
    assert len(times) == len(thrusts) > 0
    for i in range(1, len(times)):
        assert times[i] > times[i - 1], (
            f"{rocket_id}: thrust times not strictly increasing at index {i}"
        )
    for t in thrusts:
        assert math.isfinite(t) and t >= 0.0, f"{rocket_id}: bad thrust {t}"

    # Total impulse = ∫ F dt; sustainer-only impulse = ∫ F dt where F is
    # constant at sustainer_avg_thrust over the longest single segment.
    total_impulse = 0.0
    longest_segment_impulse = 0.0
    for i in range(1, len(times)):
        dt = times[i] - times[i - 1]
        avg_F = 0.5 * (thrusts[i] + thrusts[i - 1])
        segment_impulse = avg_F * dt
        total_impulse += segment_impulse
        if dt > 0.5 and segment_impulse > longest_segment_impulse:
            longest_segment_impulse = segment_impulse

    assert total_impulse > 0.0, f"{rocket_id}: zero total impulse"
    sustainer_fraction = longest_segment_impulse / total_impulse
    assert sustainer_fraction >= 0.5, (
        f"{rocket_id}: sustainer impulse fraction {sustainer_fraction:.3f} "
        "< 0.5 — bridge fired but booster dominates; suggests the C++ "
        "engine model produced a tiny avg_thrust (Unstart? Flameout?)"
    )


# ---------------------------------------------------------------------------
# Suite-level invariants
# ---------------------------------------------------------------------------

def test_legacy_rockets_unaffected(scenarios_by_id: Dict[str, Dict]) -> None:
    """The 10 original ``*_lite`` rockets still produce their pre-J-R10.6.3
    trajectories (within numerical noise).  We don't pin per-rocket SHAs
    here — ``test_fleet_v2_golden_parity.py`` already does that — we just
    verify they're all still in the manifest after the bridge change.
    """
    legacy = {
        # falcon9_s1_lite REMOVED J-R7.7.5.23 (launch_vehicle out of scope).
        "agm88_lite",
        "aim9_lite",
        "bm21_lite",
        "dart_lite",
        "iskander_lite",
        "patriot_lite",
        "sm6_lite",
        "tow_lite",
    }
    missing = legacy - set(scenarios_by_id.keys())
    assert not missing, f"Legacy rockets dropped from manifest: {sorted(missing)}"


def test_manifest_total_count(manifest: Dict) -> None:
    """Total rocket count is 10 legacy + 3 air-breathing = 12."""
    assert manifest["rocket_count"] == 12
    assert manifest["scenario_count"] == 12


def test_air_launch_ic_is_active_for_ramjet_rockets() -> None:
    """``meteor_lite`` and ``asmp_lite`` carry ``launch.mode == "air"`` in
    their YAML, so the generator should populate
    ``FleetEntry.air_launch_alt_m`` and ``FleetEntry.air_launch_speed_mps``
    (anti-regression guard against the air-launch IC silently degrading
    to ground launch)."""
    for rocket_id in ("meteor_lite", "asmp_lite", "x43_lite"):
        yaml_path = (
            _REPO_ROOT
            / "web"
            / "public"
            / "data"
            / "rocket_models"
            / rocket_id
            / "rocket_properties.yaml"
        )
        entry = gen._load_fleet_yaml(yaml_path)
        assert entry.air_launch_alt_m is not None, (
            f"{rocket_id}: air_launch_alt_m is None — launch.mode==air "
            "was not picked up by _load_fleet_yaml"
        )
        assert entry.air_launch_speed_mps is not None, (
            f"{rocket_id}: air_launch_speed_mps is None"
        )
        assert entry.air_launch_alt_m > 0.0
        assert entry.air_launch_speed_mps > 0.0


def test_helper_returns_none_for_non_airbreathing_rocket() -> None:
    """``_build_airbreathing_thrust_profile`` returns ``None`` cleanly for
    a legacy single-stage solid (no orphan booster bug)."""
    import yaml

    legacy_yaml = (
        _REPO_ROOT
        / "web"
        / "public"
        / "data"
        / "rocket_models"
        / "aim9_lite"
        / "rocket_properties.yaml"
    )
    raw = yaml.safe_load(legacy_yaml.read_text(encoding="utf-8"))
    assert gen._build_airbreathing_thrust_profile(raw) is None
