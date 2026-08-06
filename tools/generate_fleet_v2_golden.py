#!/usr/bin/env python3
"""R3.13 — Fleet v2 Golden Reference Generator (trajectory closure).

Generates deterministic 101-column flight logs for the 10 fleet v2 reference
rockets in ``web/public/data/rocket_models/<rocket_id>/rocket_properties.yaml``
(UniversalSpec v2 schema, the SSOT after the 2026-05-19 Session-4 migration
that retired the legacy fleet/rockets trees). Each rocket gets a
representative trajectory at a sensible launch pitch, written to
``data/golden/fleet_v2/<rocket_id>__pitch_<NN>.csv`` with SHA-256 manifest.

**Honesty notice** — Aero coefficients and thrust profiles are *not*
provided in the fleet v2 YAMLs (export-controlled per
``provenance.aero_data_provided=false`` declaration). This generator
therefore uses:

  * **Synthetic thrust profile** — constant thrust derived from
    ``isp_vacuum_s × mass_propellant_kg × g0 / burn_time_s`` per stage
  * **Synthetic aerodynamics** — re-uses ``presets._synthetic_aero``
    (generic Mach × alpha grid)

Acceptance criteria are correspondingly relaxed from the original
``±15% CEP parity`` (impossible without classified data) to:

  * Sim completes without crash
  * Apogee within ``[0.3×, 3×]`` of YAML-declared
    ``envelope.apogee_typical_km``
  * Burn time consistent with declared ``envelope.burn_time_s``
  * Trajectory deterministic (same seed → bit-identical CSV)

Strict CEP parity is documented in YAML ``envelope.cep_m`` +
``envelope.reference_source`` for future closure once aero data is
supplied per-customer.

Usage::

    python3 tools/generate_fleet_v2_golden.py             # generate all 10
    python3 tools/generate_fleet_v2_golden.py --check     # verify SHA-256
    python3 tools/generate_fleet_v2_golden.py --rocket aim9_lite
    python3 tools/generate_fleet_v2_golden.py --list      # show discovery

@req SR-DSN-FLEET-001 SR-DSN-FLEET-002 SR-DSN-FLEET-003 SR-DSN-FLEET-004 SR-PROP-VAL-002
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "py_glue"))

import numpy as np  # noqa: E402
import yaml  # noqa: E402

import m13_py  # noqa: E402
from m13_py.server import presets as _presets  # noqa: E402
from m13_py.server import schema_loader as _schema_loader  # noqa: E402

D2R = math.pi / 180.0
G0 = 9.80665  # standard gravity (m/s²)

SSOT_ROCKETS_DIR = ROOT / "web" / "public" / "data" / "rocket_models"
GOLDEN_DIR = ROOT / "data" / "golden" / "fleet_v2"
MANIFEST_VERSION = "1.0.0"
MANIFEST_NAME = "manifest.json"

# Fleet v2 reference roster — original 10 ``*_lite`` rockets promoted to the
# SSOT in Session 1 of the rocket-data migration plus the 3 air-breathing
# additions from R10.6.1 (`asmp_lite` + `x43_lite`) and the migrated
# `meteor_lite` (hybrid → ramjet) consumed by the J-R10.6.3 trajectory
# bridge. Order matches the historical golden manifest insertion order so
# byte-stable diff comparisons remain meaningful for the legacy entries.
FLEET_V2_ROSTER: Tuple[str, ...] = (
    # falcon9_s1_lite REMOVED J-R7.7.5.23 (launch_vehicle out of scope).
    "agm88_lite",
    "aim9_lite",
    "bm21_lite",
    "dart_lite",
    "iskander_lite",
    "meteor_lite",
    "patriot_lite",
    "sm6_lite",
    "tow_lite",
    # ─── J-R10.6.3 air-breathing additions (Meteor migrated, ASMP + X-43 new)
    "asmp_lite",
    "x43_lite",
)

# Per-rocket launch pitch — chosen to match each rocket's typical engagement
# profile (flat ATGM, near-vertical SAM, lofted SRBM, etc.).
LAUNCH_PITCHES_DEG: Dict[str, float] = {
    "aim9_lite":      85.0,   # air-to-air, near-horizontal but enough loft
    "patriot_lite":   85.0,   # vertical-ish SAM
    "sm6_lite":       80.0,   # lofted ship-launched
    "tow_lite":       45.0,   # flat ATGM
    "iskander_lite":  60.0,   # quasi-ballistic
    "bm21_lite":      45.0,   # artillery
    "agm88_lite":     75.0,   # air-launched, slightly down-angle from carrier
    # NB: J-R10.6.3 — air-launched ramjet rockets use a moderate climb
    # pitch (15-25°) representative of their nominal engagement loft.
    # The IC velocity vector is rotated to match this pitch (see
    # ``run_scenario`` air-launch branch) so AoA ≈ 0 at release; this
    # keeps the synthetic aero (no high-α extrapolation) happy.  The
    # Meteor / ASMP nominal engagement profiles climb to 18-25 km cruise
    # altitude on their booster + early-sustainer phase before levelling
    # off; 20° matches that profile reasonably.
    "meteor_lite":    20.0,   # air-launched ramjet (lofted BVR engagement)
    # falcon9_s1_lite REMOVED J-R7.7.5.23.
    "dart_lite":      78.0,   # catalog mission: Minotaur IV Lite loft + terminal glider
    # ─── J-R10.6.3 air-breathing entries
    "asmp_lite":      15.0,   # air-launched stand-off cruise (mild climb to cruise alt)
    "x43_lite":        0.0,   # Pegasus-released hypersonic test article (level scramjet)
}

# Per-rocket override for post-boost IC — used when the modelled trajectory
# begins **after** the carrier / first-stage release at a flight condition
# *different* from the YAML's ``launch.altitude_m`` + ``carrier_speed_mps``.
# X-43A is the canonical case: the YAML records the B-52 release altitude
# (12 km) but the J-R10.6.3 trajectory bridge models only the 10 s scramjet
# phase, which begins after a Pegasus boost at Mach 7 / 30 km altitude
# (AIAA-2005-3370 §3).  Other rockets read their air-launch IC from the
# YAML directly via ``launch.mode == "air"``.
AIR_LAUNCH_ICS_OVERRIDE: Dict[str, Tuple[float, float]] = {
    # rocket_id: (mach_horizontal, altitude_m)
    "x43_lite": (7.0, 30000.0),
}


# ---------------------------------------------------------------------------
# YAML v2 → simulator-ready POD
# ---------------------------------------------------------------------------

@dataclass
class FleetEntry:
    """Resolved fleet rocket — ready to wire into a Simulator."""
    rocket_id: str
    yaml_path: Path
    display_name: str
    family: str

    # Mass + geometry (from `mass:` + `geometry:` blocks)
    mass_dry_kg: float
    mass_propellant_kg: float
    diameter_m: float
    length_m: float
    ref_area_m2: float
    cg_dry_x_m: float
    cg_full_x_m: float
    inertia_dry: Tuple[float, float, float]
    inertia_full: Tuple[float, float, float]

    # Propulsion (synthetic, derived from stages[0])
    burn_time_s: float
    peak_thrust_n: float
    thrust_times_s: List[float]
    thrust_n: List[float]
    is_glide_only: bool  # mass_propellant == 0 (HGV)

    # Reference (from envelope.* — open literature)
    apogee_typical_km: Optional[float]
    range_typical_km: Optional[float]
    reference_burn_time_s: Optional[float]
    reference_cep_m: Optional[float]
    reference_source: Optional[str]

    # Air-launch IC (J-R10.6.3) — populated when ``launch.mode == "air"``
    # in the YAML, or via ``AIR_LAUNCH_ICS_OVERRIDE`` for special cases.
    # ``None`` means ground launch (initial state at origin, zero velocity).
    air_launch_alt_m: Optional[float] = None
    air_launch_speed_mps: Optional[float] = None


# ---------------------------------------------------------------------------
# J-R10.6.3 — Airbreathing thrust profile bridge
#
# Detects when ``stages[1]`` carries a ``ramjet`` or ``scramjet`` block (the
# 2-stage SSOT layout used by ``meteor_lite``, ``asmp_lite``, ``x43_lite``)
# and replaces the synthetic ``F = m_p · Isp · g₀ / t_burn`` thrust profile
# with one derived from the R10.1 ``RamjetEngine`` / R10.2
# ``ScramjetEngine`` C++ models.
#
# Scope statement (mirrors PROPULSION_VALIDATION.md §1):
#
#   * The airbreathing thrust is evaluated at the YAML-declared **design
#     point** (Mach + altitude held constant for the burn).  Per-timestep
#     Mach-dependent thrust would require either a callback hook in
#     ``PropulsionModel`` (currently a fixed time-thrust lookup) or an
#     iterative two-pass trajectory build; both are deferred.  Holding the
#     condition constant is a defensible approximation for cruise vehicles
#     (Meteor + ASMP cruise at near-design Mach for the dominant burn
#     duration; X-43A's 10 s scramjet test was approximately constant
#     post-boost).
#
#   * The booster phase (stages[0] solid, when present) keeps the synthetic
#     constant-thrust + 10% tail-off shape so that boost-phase trajectory
#     remains stable across the synthetic / airbreathing branch switch.
# ---------------------------------------------------------------------------

# @req SR-PROP-VAL-002
def _build_airbreathing_thrust_profile(
    raw: Dict,
) -> Optional[Tuple[List[float], List[float], float, float, str]]:
    """Compose a (booster-then-airbreathing) thrust profile from a v2 YAML.

    Returns
    -------
    (times, thrusts, peak_thrust_N, total_burn_time_s, engine_kind) — or
    ``None`` if the rocket has no airbreathing sustainer in ``stages[1]``.

    The booster phase shares the synthetic ``F = m_p · Isp · g₀ / t_burn``
    derivation already used elsewhere in this generator.  The sustainer
    phase calls into the R10.1 / R10.2 C++ engine models via
    ``simulate_ramjet_burn`` / ``simulate_scramjet_burn`` to obtain
    ``avg_thrust_N`` at the YAML-declared design point.

    Sustainer endurance is **clamped** to the YAML's
    ``envelope.burn_time_s`` (open-literature reference burn duration)
    when that value is shorter than the C++ summary's natural
    fuel-exhaustion time.  Without this clamp, the engine model would
    happily report a 500 s burn for Meteor (the model has no notion of
    drag-balanced cruise), which together with the synthetic aero used
    by this generator (``provenance.aero_data_provided=false`` in every
    fleet YAML) would integrate into runaway range.  The clamp keeps the
    delivered impulse anchored to reality until classified aero data and
    a Mach-aware throttling controller close the gap (deferred to a
    future J-R10.6.4 / R3.13c stretch session).
    """
    # Local import — keeps ``--list`` / ``--check`` cheap when the M13
    # extension module isn't on PYTHONPATH yet.
    from m13_py.server.propulsion_factory import (  # type: ignore
        build_ramjet_spec,
        build_scramjet_spec,
        simulate_ramjet_burn,
        simulate_scramjet_burn,
    )

    stages = raw.get("stages", []) or []
    if len(stages) < 2:
        return None

    # Locate the airbreathing sustainer block.
    sustainer = stages[1]
    engine_kind: Optional[str] = None
    for kind in ("ramjet", "scramjet"):
        if kind in sustainer:
            engine_kind = kind
            break
    if engine_kind is None:
        return None

    block = sustainer[engine_kind]
    # Common fields (with safe defaults for robustness against partial YAMLs).
    eng_mass_prop = float(block.get("mass_propellant_kg", 0.0))
    if eng_mass_prop <= 0.0:
        # Fall back to the sustainer stage-level mass declaration.
        eng_mass_prop = float(
            sustainer.get("mass", {}).get("mass_propellant_kg", 0.0)
        )
    if eng_mass_prop <= 0.0:
        return None  # cannot run the engine with zero fuel — give up cleanly

    design_mach = float(block.get("design_mach", 3.0))
    capture = float(block.get("capture_area_m2", 0.02))
    nozzle_exit = float(block.get("nozzle_exit_area_m2", 0.02))
    fuel_lhv = float(block.get("fuel_heating_value_mj_per_kg", 43.0)) * 1.0e6
    eta_c = float(block.get("combustor_efficiency_eta_c", 0.92))
    # Default design altitude based on engine kind (not declared in YAML).
    default_alt = 30000.0 if engine_kind == "scramjet" else 15000.0
    design_alt = float(block.get("design_altitude_m", default_alt))
    # ``throat_area_m2`` is rarely declared in the lite YAMLs; use a
    # geometric heuristic that satisfies the CD-nozzle invariant
    # (throat ≤ exit, otherwise ``VariableNozzle`` rejects the spec).
    # Default to 80% of capture, but always cap at 50% of nozzle exit so
    # a CD nozzle (`exit > throat`) is geometrically valid.
    throat_default = min(capture * 0.8, nozzle_exit * 0.5)
    throat_area = float(block.get("throat_area_m2", throat_default))

    # ── Sustainer thrust + endurance from C++ physics ──────────────────────
    if engine_kind == "ramjet":
        spec = build_ramjet_spec(
            design_mach=design_mach,
            design_altitude_m=design_alt,
            fuel_mass_total_kg=eng_mass_prop,
            capture_area_m2=capture,
            throat_area_m2=throat_area,
            exit_area_m2=nozzle_exit,
            fuel_heating_value_J_per_kg=fuel_lhv,
            combustor_efficiency=eta_c,
        )
        # Long enough max_duration so the burn terminates on OutOfFuel for
        # the trajectory bookkeeping (consistent with J-R10.6.2 cases).
        _, _, _, summary = simulate_ramjet_burn(
            spec,
            mach=design_mach,
            altitude_m=design_alt,
            throttle=0.7,
            dt=0.1,
            max_duration_s=600.0,
        )
        sustainer_avg_thrust = float(summary.avg_thrust_N)
        sustainer_burn = float(summary.burn_time_s)
    else:  # scramjet
        spec = build_scramjet_spec(
            design_mach=design_mach,
            design_altitude_m=design_alt,
            fuel_mass_total_kg=eng_mass_prop,
            capture_area_m2=capture,
            throat_area_m2=throat_area,
            exit_area_m2=nozzle_exit,
            combustor_fuel_heating_value_J_per_kg=fuel_lhv,
            combustor_baseline_efficiency=eta_c,
        )
        summary = simulate_scramjet_burn(
            spec,
            mach=design_mach,
            altitude_m=design_alt,
            throttle=0.7,
            dt=0.1,
            max_duration_s=120.0,
        )
        sustainer_avg_thrust = float(summary.avg_thrust_N)
        sustainer_burn = float(summary.burn_time_s)

    if sustainer_avg_thrust <= 0.0 or sustainer_burn <= 0.0:
        # Engine model produced no usable burn (Unstart / Flameout etc.) —
        # fall back to synthetic profile in caller.
        return None

    # Clamp sustainer endurance to the YAML's open-literature burn time
    # whenever shorter than the model's natural fuel-exhaustion duration.
    # See docstring for rationale (synthetic aero ⇒ no drag-balance cruise).
    envelope = raw.get("envelope", {}) or {}
    ref_burn = float(envelope.get("burn_time_s", 0.0) or 0.0)
    if ref_burn > 0.0 and ref_burn < sustainer_burn:
        sustainer_burn = ref_burn

    # ── Booster phase (synthetic, identical shape to the legacy generator) ──
    booster = stages[0]
    times: List[float] = [0.0]
    thrusts: List[float] = []
    booster_peak = 0.0
    if "solid" in booster:
        burn_b = float(booster["solid"].get("burn_time_s", 0.0))
        isp_b = float(booster["solid"].get("isp_vacuum_s", 0.0))
        m_p_b = float(booster.get("mass", {}).get("mass_propellant_kg", 0.0))
        if burn_b > 0.0 and isp_b > 0.0 and m_p_b > 0.0:
            booster_peak = (m_p_b * isp_b * G0) / burn_b
            ramp_start = 0.9 * burn_b
            # constant-thrust + 10% tail-off + brief zero-pad
            times = [0.0, ramp_start, burn_b, burn_b + 0.05]
            thrusts = [booster_peak, booster_peak, 0.0, 0.0]
            t_cursor = burn_b + 0.05
        else:
            # Booster declared but malformed — skip it cleanly.
            t_cursor = 0.0
    else:
        # No booster; sustainer ignites immediately.
        t_cursor = 0.0

    # ── Sustainer phase (flat-top from C++ summary) ────────────────────────
    # Insert a 1 ms ignition gap so ``times`` stays strictly increasing
    # (PropulsionModel rejects duplicate timestamps).
    if not times:
        times = [0.0]
        thrusts = [0.0]
        t_cursor = 0.0
    sustainer_ignite = t_cursor + 1.0e-3
    sustainer_end = sustainer_ignite + sustainer_burn
    # Profile shape during sustainer: rise-to-flat (1 ms ramp) → flat-top
    # → instantaneous cut to zero → 50 ms zero pad for burnout detection.
    times.extend([sustainer_ignite, sustainer_end, sustainer_end + 0.05])
    thrusts.extend([sustainer_avg_thrust, sustainer_avg_thrust, 0.0])

    peak_thrust = max(booster_peak, sustainer_avg_thrust)
    total_burn = sustainer_end  # boost-to-burnout horizon
    return times, thrusts, peak_thrust, total_burn, engine_kind


def _build_sequential_solid_thrust_profile(
    raw: dict,
) -> Optional[Tuple[List[float], List[float], float, float]]:
    """Build one deterministic profile for a serial all-solid boost stack.

    The legacy golden simulator owns one propulsion object, so it cannot
    jettison stage dry mass.  It can still preserve the catalog's actual
    motor order, per-stage propellant, burn duration, specific impulse, and
    declared staging/ignition gaps instead of silently treating the complete
    stack propellant as stage one's motor. Catalog data contributes no
    separation or ignition clock: this physical-only baseline starts each
    subsequent motor at the preceding curve endpoint. Signed GNC command
    timing is exercised by the run pipeline, not invented by this generator.
    An explicit coast payload is ignored here because it contributes no thrust.
    """
    powered = [
        stage for stage in raw.get("stages", [])
        if stage.get("propellant") != "coast"
    ]
    if len(powered) < 2 or any(stage.get("propellant") != "solid" for stage in powered):
        return None

    times: List[float] = []
    thrusts: List[float] = []
    cursor_s = 0.0
    peak_thrust_n = 0.0
    for index, stage in enumerate(powered):
        solid = stage.get("solid", {})
        mass = stage.get("mass", {})
        burn_s = float(solid.get("burn_time_s", 0.0))
        propellant_kg = float(mass.get("mass_propellant_kg", 0.0))
        isp_s = float(solid.get("isp_vacuum_s", 0.0))
        if burn_s <= 0.0 or propellant_kg <= 0.0 or isp_s <= 0.0:
            return None

        if index > 0:
            times.append(cursor_s + 1.0e-3)
            thrusts.append((propellant_kg / burn_s) * isp_s * G0)
            cursor_s += 1.0e-3

        stage_thrust_n = (propellant_kg / burn_s) * isp_s * G0
        peak_thrust_n = max(peak_thrust_n, stage_thrust_n)
        if index == 0:
            times.append(cursor_s)
            thrusts.append(stage_thrust_n)

        ramp_start_s = cursor_s + 0.9 * burn_s
        burnout_s = cursor_s + burn_s
        times.extend([ramp_start_s, burnout_s])
        thrusts.extend([stage_thrust_n, 0.0])
        cursor_s = burnout_s
        if index < len(powered) - 1:
            times.append(cursor_s)
            thrusts.append(0.0)

    times.append(cursor_s + 0.05)
    thrusts.append(0.0)
    return times, thrusts, peak_thrust_n, cursor_s


def _load_fleet_yaml(path: Path) -> FleetEntry:
    """Parse one fleet v2 YAML into a ``FleetEntry``.

    Raises ``ValueError`` if the schema is invalid.
    """
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    # The v2.1 physical schema intentionally does not own the four derived
    # campaign/cache blocks; each has a dedicated parity/validation gate. Feed
    # only the physical catalog document to the strict schema so adding a
    # verified mission/GNC recommendation cannot make golden regeneration
    # impossible (Rule #23 ownership separation).
    physical = {
        key: value for key, value in raw.items()
        if key not in {
            "mission_envelope", "recommended_gnc",
            "recommended_mission", "stability",
        }
    }
    _schema_loader.validate_universal_spec_dict(physical, source=str(path))

    meta = raw["meta"]
    geom = raw["geometry"]
    mass = raw.get("mass", {})
    stage0 = raw["stages"][0]
    envelope = raw.get("envelope", {})

    diameter = float(geom["diameter_m"])
    length = float(geom["length_m"])
    ref_area = math.pi * (diameter / 2.0) ** 2

    mass_dry = float(mass.get("mass_dry_kg") or stage0["mass"]["mass_dry_kg"])
    mass_prop = float(mass.get("mass_propellant_kg") or stage0["mass"]["mass_propellant_kg"])
    cg_dry = mass.get("cg_dry_body_m", [length / 2.0, 0.0, 0.0])
    cg_full = mass.get("cg_propellant_body_m", cg_dry)
    inertia_dry_d = mass.get("inertia_dry", {"Ixx": 1.0, "Iyy": 10.0, "Izz": 10.0})
    inertia_full_d = mass.get("inertia_full", inertia_dry_d)

    inertia_dry = (
        float(inertia_dry_d["Ixx"]),
        float(inertia_dry_d["Iyy"]),
        float(inertia_dry_d["Izz"]),
    )
    inertia_full = (
        float(inertia_full_d["Ixx"]),
        float(inertia_full_d["Iyy"]),
        float(inertia_full_d["Izz"]),
    )

    # Synthetic thrust profile — derive constant thrust from isp + burn time
    # using the rocket equation: F = m_dot × Isp × g0,
    # m_dot = m_propellant / t_burn → F = (m_p / t_b) × Isp × g0
    #
    # Fallback chain for burn_time (since some stage definitions omit it):
    #   1. stages[0].<propellant>.burn_time_s          (preferred, per-stage)
    #   2. mass_propellant / mass_flow_nominal_kgs     (liquid only)
    #   3. envelope.burn_time_s                         (open-literature fallback)
    burn_time = 0.0
    isp = 0.0
    if "solid" in stage0:
        burn_time = float(stage0["solid"].get("burn_time_s", 0.0))
        isp = float(stage0["solid"].get("isp_vacuum_s", 0.0))
    elif "liquid" in stage0:
        liquid = stage0["liquid"]
        burn_time = float(liquid.get("burn_time_s", 0.0))
        isp = float(liquid.get("isp_vacuum_s", 280.0))
        # Liquid stages frequently declare mass_flow but not burn_time;
        # m_p / m_dot gives the equivalent burn duration.
        if burn_time <= 0.0:
            mdot = float(liquid.get("mass_flow_nominal_kgs", 0.0))
            if mdot > 0.0 and mass_prop > 0.0:
                burn_time = mass_prop / mdot
    elif "hybrid" in stage0:
        hybrid = stage0["hybrid"]
        burn_time = float(hybrid.get("burn_time_s", 0.0))
        isp = float(hybrid.get("isp_vacuum_s", 250.0))
        if burn_time <= 0.0:
            mdot = float(hybrid.get("mass_flow_nominal_kgs", 0.0))
            if mdot > 0.0 and mass_prop > 0.0:
                burn_time = mass_prop / mdot

    # Final fallback — envelope.burn_time_s reference (open literature)
    if burn_time <= 0.0 and envelope.get("burn_time_s", 0.0) > 0.0:
        burn_time = float(envelope["burn_time_s"])

    if isp <= 0.0:
        isp = 250.0  # generic solid average if not declared

    is_glide = (mass_prop <= 0.0) or (burn_time <= 0.0)

    # ── J-R10.6.3 — air-breathing override ──────────────────────────────────
    # If ``stages[1]`` declares a ramjet/scramjet sustainer, replace the
    # synthetic profile with a (booster + airbreathing) composite derived
    # from the R10.1 / R10.2 C++ engine models.  See
    # ``_build_airbreathing_thrust_profile`` for scope statement + caveats.
    airbreathing = _build_airbreathing_thrust_profile(raw)
    sequential_solid = _build_sequential_solid_thrust_profile(raw)
    if airbreathing is not None:
        thrust_times, thrust_n, peak_thrust, ab_total_burn, _engine_kind = airbreathing
        burn_time = ab_total_burn
        is_glide = False
    elif sequential_solid is not None:
        thrust_times, thrust_n, peak_thrust, burn_time = sequential_solid
        is_glide = False
    elif is_glide:
        # Glide vehicle (HGV) — no thrust profile, just placeholder samples
        thrust_times = [0.0, 1.0]
        thrust_n = [0.0, 0.0]
        peak_thrust = 0.0
        burn_time = 0.001  # avoid div-by-zero downstream; glide is mass=const anyway
    else:
        # Constant-thrust profile + brief tail-off (last 10% of burn linearly
        # ramps to zero) so flight_phase burnout detection fires cleanly.
        peak_thrust = (mass_prop * isp * G0) / burn_time
        ramp_start = 0.9 * burn_time
        thrust_times = [0.0, ramp_start, burn_time, burn_time + 0.05]
        thrust_n = [peak_thrust, peak_thrust, 0.0, 0.0]

    # Air-launch IC — read ``launch.mode == "air"`` from the YAML, with
    # rocket-specific override taking precedence (see
    # ``AIR_LAUNCH_ICS_OVERRIDE`` for X-43A's post-Pegasus phase).
    rocket_id_str = str(meta["id"])
    air_alt_m: Optional[float] = None
    air_speed_mps: Optional[float] = None
    override = AIR_LAUNCH_ICS_OVERRIDE.get(rocket_id_str)
    if override is not None:
        mach_h, alt_h = override
        # Convert override Mach → m/s at altitude using ISA-1976 speed-of-sound.
        T_alt = 288.15 - 0.0065 * alt_h if alt_h < 11000.0 else 216.65
        air_speed_mps = mach_h * math.sqrt(1.4 * 287.0 * T_alt)
        air_alt_m = alt_h
    else:
        launch = raw.get("launch", {}) or {}
        if str(launch.get("mode", "ground")) == "air":
            alt_yaml = launch.get("altitude_m")
            speed_yaml = launch.get("carrier_speed_mps")
            if alt_yaml is not None and speed_yaml is not None:
                air_alt_m = float(alt_yaml)
                air_speed_mps = float(speed_yaml)

    return FleetEntry(
        rocket_id=rocket_id_str,
        yaml_path=path,
        display_name=str(meta.get("display_name", meta["id"])),
        family=str(meta.get("family", "unknown")),
        mass_dry_kg=mass_dry,
        mass_propellant_kg=mass_prop,
        diameter_m=diameter,
        length_m=length,
        ref_area_m2=ref_area,
        cg_dry_x_m=float(cg_dry[0]),
        cg_full_x_m=float(cg_full[0]),
        inertia_dry=inertia_dry,
        inertia_full=inertia_full,
        burn_time_s=burn_time,
        peak_thrust_n=peak_thrust,
        thrust_times_s=thrust_times,
        thrust_n=thrust_n,
        is_glide_only=is_glide,
        apogee_typical_km=envelope.get("apogee_typical_km"),
        range_typical_km=envelope.get("range_typical_km"),
        reference_burn_time_s=envelope.get("burn_time_s"),
        reference_cep_m=envelope.get("cep_m"),
        reference_source=envelope.get("reference_source"),
        air_launch_alt_m=air_alt_m,
        air_launch_speed_mps=air_speed_mps,
    )


def discover_fleet(base_dir: Path = SSOT_ROCKETS_DIR) -> List[FleetEntry]:
    """Discover and parse every fleet v2 rocket from the SSOT tree.

    Post-Session-4 (2026-05-19): the canonical layout is
    ``web/public/data/rocket_models/<rocket_id>/rocket_properties.yaml``
    for the 10 ``*_lite`` roster IDs enumerated in ``FLEET_V2_ROSTER``.
    Iteration order matches the historical legacy ``sorted(*_lite.yaml)``
    discovery so the manifest output stays byte-stable.
    """
    if not base_dir.is_dir():
        raise FileNotFoundError(f"SSOT rockets directory not found: {base_dir}")

    entries: List[FleetEntry] = []
    for rocket_id in FLEET_V2_ROSTER:
        yaml_path = base_dir / rocket_id / "rocket_properties.yaml"
        if not yaml_path.is_file():
            raise FileNotFoundError(
                f"Fleet v2 SSOT spec missing for {rocket_id!r} at {yaml_path}"
            )
        try:
            entries.append(_load_fleet_yaml(yaml_path))
        except Exception as e:
            raise RuntimeError(f"Failed to parse {yaml_path}: {e}") from e
    return entries


# ---------------------------------------------------------------------------
# Simulator wiring (mirrors generate_fleet_golden.py + presets._synthetic_aero)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ScenarioSpec:
    """Frozen description of one fleet v2 golden run."""
    scenario_id: str
    rocket_id: str
    rocket_yaml_path: str
    launch_pitch_deg: float
    launch_heading_deg: float
    duration_s: float
    dt: float
    history_min_dt: float
    initial_tw: float


def _build_scenario(entry: FleetEntry) -> ScenarioSpec:
    pitch = LAUNCH_PITCHES_DEG.get(entry.rocket_id, 85.0)
    m_total = entry.mass_dry_kg + entry.mass_propellant_kg
    initial_tw = entry.peak_thrust_n / max(m_total * G0, 1e-3) if not entry.is_glide_only else 0.0

    # Duration: 50× burn time for ballistic, 240s for glide. Capped at 900s.
    base = 240.0 if entry.is_glide_only else (entry.burn_time_s * 50.0)
    duration = min(max(base, 180.0), 900.0)

    return ScenarioSpec(
        scenario_id=f"{entry.rocket_id}__pitch_{int(round(pitch))}",
        rocket_id=entry.rocket_id,
        rocket_yaml_path=str(entry.yaml_path.relative_to(ROOT)),
        launch_pitch_deg=pitch,
        launch_heading_deg=0.0,
        duration_s=float(duration),
        dt=0.01,
        history_min_dt=0.50,
        initial_tw=float(initial_tw),
    )


def _build_simulator(spec: ScenarioSpec, entry: FleetEntry) -> "m13_py.sim.Simulator":
    """Wire a Simulator from FleetEntry + synthetic aero/atmosphere."""
    cfg = m13_py.sim.SimConfig()
    cfg.dt = spec.dt
    cfg.duration = spec.duration_s
    cfg.history_min_dt = spec.history_min_dt
    cfg.stop_on_ground_impact = True
    cfg.log_history = True

    mass = m13_py.mass_properties.MassPropertiesModel(
        stages=[
            dict(
                mass_dry=entry.mass_dry_kg,
                mass_propellant=entry.mass_propellant_kg,
                Ixx_full=entry.inertia_full[0],
                Iyy_full=entry.inertia_full[1],
                Izz_full=entry.inertia_full[2],
                Ixx_empty=entry.inertia_dry[0],
                Iyy_empty=entry.inertia_dry[1],
                Izz_empty=entry.inertia_dry[2],
                xcg_full=entry.cg_full_x_m,
                xcg_empty=entry.cg_dry_x_m,
                burn_time=max(entry.burn_time_s, 0.001),
            )
        ],
    )
    dynamics = m13_py.eom.RocketDynamics(
        mass_dry=entry.mass_dry_kg,
        mass_propellant=entry.mass_propellant_kg,
        gravity_model=m13_py.eom.GravityModel.Constant,
        use_inertia_derivative=True,
        inertia_derivative_max_norm=0.0,
        inertia_derivative_dt=1e-3,
        mass_properties_model=mass,
    )
    propulsion = m13_py.propulsion.PropulsionModel(
        time_data=list(entry.thrust_times_s),
        thrust_data=list(entry.thrust_n),
        propellant_mass=max(entry.mass_propellant_kg, 1e-3),  # avoid div-by-zero
    )

    # Synthetic aero — same Mach×alpha grid as presets._synthetic_aero, but
    # built directly from FleetEntry geometry (avoids RocketPreset adapter).
    fake_preset = _presets.RocketPreset(
        name=entry.rocket_id,
        description=entry.display_name,
        mass_dry=entry.mass_dry_kg,
        mass_propellant=entry.mass_propellant_kg,
        burn_time_s=entry.burn_time_s,
        thrust_times_s=list(entry.thrust_times_s),
        thrust_profile_n=list(entry.thrust_n),
        S_ref=entry.ref_area_m2,
        L_ref=entry.diameter_m,
        D_body=entry.diameter_m,
    )
    # J-HMA-AUTO (root-cause fix) — generate the fleet-v2 baselines with the
    # modified-Newtonian high-Mach correction ON, matching the server's new
    # default (RunRequest.enable_high_mach_corrections defaults True). The
    # cross-over is auto-keyed to the synthetic table's own Mach ceiling, so a
    # fleet vehicle flown past its table no longer edge-clamps into a non-
    # physical drag blowup. Below the ceiling the blend is a no-op, so only the
    # genuinely hypersonic scenarios move; the rest stay bit-exact.
    aero = _presets._synthetic_aero(
        fake_preset, apply_high_mach_correction=True
    )  # noqa: SLF001

    actuator = m13_py.actuator.ActuatorModel(
        tau_servo=0.025,
        delta_max=15.0 * D2R,
        delta_min=-15.0 * D2R,
        rate_max=300.0 * D2R,
        n_actuators=4,
    )
    flight_phase = m13_py.flight_phase.FlightPhaseManager(
        burnout_time=max(entry.burn_time_s, 0.001),
        launch_hold_s=0.0,
        burnout_phase_hold_s=0.0,
        stage_burnout_times=[max(entry.burn_time_s, 0.001)],
        auto_arm=True,
    )

    return m13_py.sim.Simulator(
        config=cfg,
        dynamics=dynamics,
        atmosphere=_presets._standard_atmosphere(),  # noqa: SLF001
        propulsion=propulsion,
        aerodynamics=aero,
        actuator=actuator,
        flight_phase=flight_phase,
    )


def _quat_from_pitch(pitch_deg: float, heading_deg: float) -> np.ndarray:
    return m13_py.math.euler_to_quaternion(0.0, pitch_deg * D2R, heading_deg * D2R)


# ---------------------------------------------------------------------------
# Run + manifest
# ---------------------------------------------------------------------------

@dataclass
class RunResult:
    spec: ScenarioSpec
    entry: FleetEntry
    csv_path: Path
    sha256: str
    row_count: int
    final_t_s: float
    achieved_apogee_m: float
    achieved_range_m: float
    final_altitude_m: float


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def run_scenario(entry: FleetEntry, output_dir: Path) -> RunResult:
    """Generate one fleet-v2 golden trajectory."""
    output_dir.mkdir(parents=True, exist_ok=True)
    spec = _build_scenario(entry)
    csv_path = output_dir / f"{spec.scenario_id}.csv"

    sim = _build_simulator(spec, entry)
    quat = _quat_from_pitch(spec.launch_pitch_deg, spec.launch_heading_deg)

    # Initial conditions:
    #   * glide vehicles: horizontal-launch at apogee_typical altitude,
    #   * air-launched rockets (J-R10.6.3): YAML ``launch.mode == "air"`` →
    #     altitude_m + carrier_speed_mps as IC, with per-rocket override
    #     allowed (X-43A's post-Pegasus condition),
    #   * everything else: ground launch at origin, zero velocity.
    if entry.is_glide_only:
        # Approximate Mach 5 horizontal at apogee_typical_km altitude
        v_horizontal = 5.0 * 295.0  # m/s ≈ Mach 5 at high altitude
        alt_m = (entry.apogee_typical_km or 30.0) * 1000.0
        initial_vel = np.array([v_horizontal, 0.0, 0.0])
        initial_pos = np.array([0.0, 0.0, -alt_m])  # NED: down = -altitude
        sim.initialize(initial_pos, initial_vel, quat, np.zeros(3))
    elif entry.air_launch_alt_m is not None and entry.air_launch_speed_mps is not None:
        # Rotate the carrier-speed vector into the launch pitch so the
        # body axis aligns with velocity (zero AoA at release).  NED frame:
        # +x = north, +z = down — a positive pitch above horizontal
        # implies a *negative* z velocity component (upward).
        speed = float(entry.air_launch_speed_mps)
        pitch_rad = spec.launch_pitch_deg * D2R
        initial_vel = np.array([
            speed * math.cos(pitch_rad),
            0.0,
            -speed * math.sin(pitch_rad),
        ])
        initial_pos = np.array([0.0, 0.0, -float(entry.air_launch_alt_m)])
        sim.initialize(initial_pos, initial_vel, quat, np.zeros(3))
    else:
        sim.initialize(np.zeros(3), np.zeros(3), quat, np.zeros(3))

    sim.run()  # zero fin commands — fleet golden = ballistic baseline

    history = sim.history
    if not history:
        raise RuntimeError(f"{spec.scenario_id}: empty history")

    achieved_apogee = max(s.altitude for s in history)
    final = history[-1]
    achieved_range = math.hypot(
        final.pos_ned[0] - history[0].pos_ned[0],
        final.pos_ned[1] - history[0].pos_ned[1],
    )

    writer = m13_py.io.FlightLogWriter(str(csv_path))
    try:
        for snap in history:
            writer.append_row(m13_py.io.from_sim_snapshot(snap))
    finally:
        writer.close()

    return RunResult(
        spec=spec,
        entry=entry,
        csv_path=csv_path,
        sha256=_sha256(csv_path),
        row_count=writer.row_count,
        final_t_s=float(final.t),
        achieved_apogee_m=float(achieved_apogee),
        achieved_range_m=float(achieved_range),
        final_altitude_m=float(final.altitude),
    )


def _build_manifest(results: List[RunResult]) -> Dict:
    column_names = list(m13_py.io.flight_log_column_names())
    return {
        "schema": "jihad.golden.fleet_v2",
        "schema_version": MANIFEST_VERSION,
        "column_count": int(m13_py.io.kFlightLogColumnCount),
        "column_names": column_names,
        "rocket_count": len({r.spec.rocket_id for r in results}),
        "scenario_count": len(results),
        "scenarios": [
            {
                "scenario_id": r.spec.scenario_id,
                "rocket_id": r.spec.rocket_id,
                "display_name": r.entry.display_name,
                "family": r.entry.family,
                "rocket_yaml_path": r.spec.rocket_yaml_path,
                "is_glide_only": r.entry.is_glide_only,
                "launch_pitch_deg": r.spec.launch_pitch_deg,
                "launch_heading_deg": r.spec.launch_heading_deg,
                "duration_s": r.spec.duration_s,
                "dt": r.spec.dt,
                "history_min_dt": r.spec.history_min_dt,
                "initial_tw": round(r.spec.initial_tw, 6),
                "csv_filename": r.csv_path.name,
                "sha256": r.sha256,
                "row_count": r.row_count,
                "final_t_s": round(r.final_t_s, 6),
                "achieved_apogee_m": round(r.achieved_apogee_m, 3),
                "achieved_range_m": round(r.achieved_range_m, 3),
                "final_altitude_m": round(r.final_altitude_m, 3),
                "reference_apogee_km": r.entry.apogee_typical_km,
                "reference_range_km": r.entry.range_typical_km,
                "reference_burn_time_s": r.entry.reference_burn_time_s,
                "reference_cep_m": r.entry.reference_cep_m,
                "reference_source": r.entry.reference_source,
            }
            for r in results
        ],
    }


def write_manifest(manifest: Dict, output_dir: Path) -> Path:
    path = output_dir / MANIFEST_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    return path


def load_manifest(output_dir: Path) -> Dict:
    path = output_dir / MANIFEST_NAME
    if not path.exists():
        raise FileNotFoundError(f"Manifest not found: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(description="R3.13 fleet v2 golden generator")
    ap.add_argument("--check", action="store_true",
                    help="verify SHA-256 against existing manifest")
    ap.add_argument("--rocket", type=str, default=None,
                    help="generate one rocket only (e.g. aim9_lite)")
    ap.add_argument("--list", action="store_true",
                    help="list discovered fleet entries and exit")
    ap.add_argument("--out", type=Path, default=GOLDEN_DIR,
                    help=f"output directory (default: {GOLDEN_DIR.relative_to(ROOT)})")
    args = ap.parse_args()

    fleet = discover_fleet()
    if args.rocket:
        fleet = [e for e in fleet if e.rocket_id == args.rocket]
        if not fleet:
            print(f"ERROR: rocket '{args.rocket}' not found in fleet", file=sys.stderr)
            return 2

    if args.list:
        print(f"{'rocket_id':<22} {'family':<32} pitch  glide?")
        for e in fleet:
            pitch = LAUNCH_PITCHES_DEG.get(e.rocket_id, 85.0)
            print(f"{e.rocket_id:<22} {e.family:<32} {pitch:5.1f}  {e.is_glide_only}")
        return 0

    if args.check:
        existing = load_manifest(args.out)
        existing_by_id = {s["scenario_id"]: s for s in existing["scenarios"]}
        drift = 0
        for entry in fleet:
            spec_id = f"{entry.rocket_id}__pitch_{int(round(LAUNCH_PITCHES_DEG.get(entry.rocket_id, 85.0)))}"
            if spec_id not in existing_by_id:
                print(f"MISSING {spec_id}")
                drift += 1
                continue
            csv_path = args.out / existing_by_id[spec_id]["csv_filename"]
            if not csv_path.exists():
                print(f"MISSING_CSV {spec_id}")
                drift += 1
                continue
            current = _sha256(csv_path)
            expected = existing_by_id[spec_id]["sha256"]
            if current == expected:
                print(f"OK      {spec_id}")
            else:
                print(f"DRIFT   {spec_id}: {expected[:12]} → {current[:12]}")
                drift += 1
        return 0 if drift == 0 else 1

    # Default: generate
    print(f"Generating {len(fleet)} fleet v2 golden trajectories → {args.out.relative_to(ROOT)}/")
    results = []
    for entry in fleet:
        try:
            result = run_scenario(entry, args.out)
            results.append(result)
            tag = "(glide)" if entry.is_glide_only else f"(T/W={result.spec.initial_tw:.2f})"
            print(f"  {entry.rocket_id:<22} {tag:<14} apogee={result.achieved_apogee_m/1000:>6.1f}km  "
                  f"range={result.achieved_range_m/1000:>6.1f}km  rows={result.row_count}")
        except Exception as e:
            print(f"  {entry.rocket_id:<22} FAILED: {e}", file=sys.stderr)
            raise

    manifest = _build_manifest(results)
    manifest_path = write_manifest(manifest, args.out)
    print(f"\nManifest written → {manifest_path.relative_to(ROOT)}")
    print(f"Total: {len(results)} scenarios, {sum(r.row_count for r in results):,} rows")
    return 0


if __name__ == "__main__":
    sys.exit(main())
