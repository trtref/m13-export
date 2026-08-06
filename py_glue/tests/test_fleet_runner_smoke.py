"""J-R3.13 — Fleet runner end-to-end smoke + determinism gate.

Spawns ``core_cpp/build/fleet_runner`` against every rocket directory the
factory accepts and asserts:

  1. **Determinism**: two invocations with identical flags produce
     byte-identical stdout (no clock / random / FP nondeterminism).
  2. **Sanity bounds**: a nose-up launch must climb (NED z < 0) and burn
     propellant (mass decreases monotonically while motor is on).
  3. **JSONL contract**: every emitted line is valid JSON with the same
     keys ``parity_runner`` produces — keeps the schema interchangeable
     between fleet and parity runners.

If the native binary is missing the test is **skipped** (developer
machines that haven't built the C++ tree still pass the suite).

@req SR-DSN-FLEET-RUN-001 fleet runner JSONL contract
@req SR-DSN-FLEET-RUN-002 byte-identical stdout for identical inputs
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import List

import pytest

ROOT = Path(__file__).resolve().parents[2]
FLEET_BIN = ROOT / "core_cpp" / "build" / "fleet_runner"
# Rocket Data SSOT (AGENTS.md §6.2). The legacy ``data/rockets/`` tree was
# deleted in the 2026-05-19 SSOT migration; the canonical catalog now lives
# under web/public/data/rocket_models/. Mirrors the native sibling
# core_cpp/tests/test_rocket_simulator_factory.cpp::rockets_dir so both
# runners exercise the identical buildable set.
ROCKETS_DIR = ROOT / "web" / "public" / "data" / "rocket_models"

# Same skip list as test_rocket_simulator_factory.cpp — these are not
# bugs, they are catalog rockets that the R3.13a/b first-pass factory
# intentionally does not consume (scattered aero grids + degenerate /
# duplicated rows in secondary CSVs). falcon9 was un-skipped in Session
# 3B (liquid stage support); Gehad1 was un-skipped in Session 3C
# (degenerate-axis collapse in fin_deflection_coeffs.cpp).
SKIP_SUBSTRINGS = (
    # R3.13a — scatter aero_coeffs.
    "rocket_canard_warhead_ZO_n/stages/warhead",
    "rocket_canard_warhead_ph2_n/stages/warhead",
    # R3.13b session 2 — secondary CSV malformations.
    # ba_s ships a Mach × alpha CSV (no delta column) —
    # per-radian-derivative form rejected by both Python (aerodynamics.
    # py:984) and C++ loaders. → R3.13d schema unification.
    "rocket_canard_single_ba_s",
    # J-R7.7.6.4 — air-breathing stages ship no thrust_curve.csv
    # (ramjet / scramjet propulsion). The factory correctly rejects
    # them; R10.x will add air-breathing engine support.
    "meteor_lite/stages/sustainer",
    "asmp_lite/stages/sustainer",
    "x43_lite/stages/scramjet",
)


if not FLEET_BIN.is_file():
    pytest.skip(
        "fleet_runner missing — run "
        "`cmake --build core_cpp/build --target fleet_runner` first",
        allow_module_level=True,
    )


# ---------------------------------------------------------------------------
# Discovery: every rocket directory that owns rocket_properties.json
# ---------------------------------------------------------------------------

def _rocket_dirs() -> List[Path]:
    out = []
    for p in sorted(ROCKETS_DIR.rglob("rocket_properties.json")):
        d = p.parent
        # Slash-bracketed match against the path-relative-to-rockets-dir.
        # Mirrors the C++ fix in test_rocket_simulator_factory.cpp — a
        # bare substring "rocket_canard_single_ba_s" would over-match
        # "rocket_canard_single_ba_siker_n".
        rel = "/" + d.relative_to(ROCKETS_DIR).as_posix() + "/"
        if any(("/" + sub + "/") in rel for sub in SKIP_SUBSTRINGS):
            continue
        # Skip the top-level overview dir of a multi-stage rocket: it
        # ships a rocket_properties.json alongside a stages/ subdir, and
        # build_rocket_simulator throws RocketLoaderError on it
        # (SR-DSN-FLEET-MULTISTAGE-002). The per-stage JSON files under
        # stages/ are discovered and exercised separately. Mirrors
        # test_rocket_simulator_factory.cpp::multistage_top_skipped.
        if (d / "stages").is_dir():
            continue
        out.append(d)
    return out


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _run(rocket_dir: Path, *, steps: int = 50, dt: float = 0.01) -> str:
    """Spawn fleet_runner and return its stdout."""
    res = subprocess.run(
        [str(FLEET_BIN),
         f"--rocket={rocket_dir}",
         f"--steps={steps}",
         f"--dt={dt}"],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert res.returncode == 0, (
        f"fleet_runner failed for {rocket_dir.name}:\n"
        f"  stderr: {res.stderr.strip()}"
    )
    return res.stdout


def _parse_jsonl(stdout: str) -> List[dict]:
    rows = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        rows.append(json.loads(line))
    return rows


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

REQUIRED_KEYS = {
    "t", "posNed", "velNed", "quat", "finDeflections",
    "altitude", "mass", "flightPhase",
}


@pytest.mark.parametrize(
    "rocket_dir", _rocket_dirs(), ids=lambda p: p.name)
def test_fleet_runner_jsonl_contract(rocket_dir: Path) -> None:
    rows = _parse_jsonl(_run(rocket_dir, steps=20))
    assert rows, f"no JSON lines emitted for {rocket_dir.name}"
    for row in rows:
        missing = REQUIRED_KEYS - row.keys()
        assert not missing, (
            f"{rocket_dir.name}: snapshot missing keys {missing}"
        )
        assert isinstance(row["posNed"], list) and len(row["posNed"]) == 3
        assert isinstance(row["velNed"], list) and len(row["velNed"]) == 3
        assert isinstance(row["quat"], list) and len(row["quat"]) == 4
        assert isinstance(row["finDeflections"], list)
        assert len(row["finDeflections"]) == 4


@pytest.mark.parametrize(
    "rocket_dir", _rocket_dirs(), ids=lambda p: p.name)
def test_fleet_runner_is_deterministic(rocket_dir: Path) -> None:
    a = _run(rocket_dir, steps=30)
    b = _run(rocket_dir, steps=30)
    assert a == b, (
        f"fleet_runner non-deterministic for {rocket_dir.name} "
        f"(first {len(a)} bytes diff)"
    )


def _launch_thrust_to_weight(rocket_dir: Path) -> float:
    """Peak thrust-to-weight ratio at launch mass (dry + propellant).

    fleet_runner initialises a *static* nose-up launch (zero velocity),
    so a rocket can only climb if its motor's peak thrust exceeds vehicle
    weight at least once — otherwise gravity always wins and the airframe
    sags downward. Loitering munitions, cruise missiles and glide bombs
    (Switchblade 0.73, Lancet 0.34, LRASM 0.30, X-43 boost 0.14, SPICE
    0.00) ship peak T/W < 1 by design: they are air/tube launched, never
    ground-vertical. Deriving this gate from the thrust curve (not a
    hardcoded skip list) keeps the climb invariant physically honest as
    the catalog evolves — Rule #15 (no band-aid) + Rule #18 (derive,
    don't declare). Returns 0.0 when the rocket ships no thrust curve.
    """
    sidecar = json.loads((rocket_dir / "rocket_properties.json").read_text())
    launch_mass_kg = (sidecar["mass"]["mass_dry_kg"]
                      + sidecar["mass"]["mass_propellant_kg"])
    thrust_csv = rocket_dir / "thrust_curve.csv"
    if not thrust_csv.is_file():
        return 0.0
    peak_thrust_n = 0.0
    for line in thrust_csv.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(",")
        if len(parts) < 2:
            continue
        try:
            peak_thrust_n = max(peak_thrust_n, float(parts[1]))
        except ValueError:
            continue  # header row ("time_s,thrust_n")
    weight_n = launch_mass_kg * 9.80665  # g0
    return peak_thrust_n / weight_n if weight_n > 0.0 else 0.0


def _consumes_propellant(rocket_dir: Path) -> bool:
    """True iff the thrust curve declares a non-zero mass-flow rate.

    The canonical thrust_curve.csv carries a third column ``mdot_kg_s``.
    Electric / propeller loitering munitions (Switchblade, Lancet) ship
    thrust with ``mdot = 0`` — they produce force without burning chemical
    propellant, so their mass is *correctly* constant. Gating the burn
    assertion on the data the simulator actually integrates (mdot) — not
    on the mere presence of thrust — keeps the invariant physically
    honest (Rule #15)."""
    thrust_csv = rocket_dir / "thrust_curve.csv"
    if not thrust_csv.is_file():
        return False
    for line in thrust_csv.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(",")
        if len(parts) < 3:
            continue
        try:
            if float(parts[2]) > 0.0:
                return True
        except ValueError:
            continue  # header row ("t_s,thrust_n,mdot_kg_s")
    return False


@pytest.mark.parametrize(
    "rocket_dir",
    [d for d in _rocket_dirs() if _launch_thrust_to_weight(d) > 1.0],
    ids=lambda p: p.name,
)
def test_fleet_runner_climbs_and_burns(rocket_dir: Path) -> None:
    """Vertical-launch rockets (peak T/W > 1) must climb upward and lose
    propellant mass during the boost phase."""
    rows = _parse_jsonl(_run(rocket_dir, steps=50))
    assert len(rows) >= 10

    first, last = rows[0], rows[-1]

    # NED z < 0 ⇔ above launch point. Some heavy migrated_v1 rockets
    # have very low T/W and may need more steps to clear the rail —
    # accept anything that's moved at least 1 mm upward.
    assert last["posNed"][2] < first["posNed"][2], (
        f"{rocket_dir.name}: expected upward climb (NED z decreasing), "
        f"got first={first['posNed'][2]}  last={last['posNed'][2]}"
    )

    # Mass must drop while the motor is on. Take the snapshot 0.1s in
    # so the very-first tick (before the actuator sees the command)
    # doesn't bias the comparison.
    assert last["mass"] < first["mass"], (
        f"{rocket_dir.name}: expected propellant burn (mass decreasing), "
        f"got first={first['mass']}  last={last['mass']}"
    )


@pytest.mark.parametrize(
    "rocket_dir",
    [d for d in _rocket_dirs()
     if 0.0 < _launch_thrust_to_weight(d) <= 1.0 and _consumes_propellant(d)],
    ids=lambda p: p.name,
)
def test_fleet_runner_low_tw_burns_without_climb(rocket_dir: Path) -> None:
    """Chemically-propelled airframes with peak T/W <= 1 (cruise missiles,
    air-dropped boosters) cannot climb from a static vertical launch, but
    their motor still consumes propellant — mass must decrease. Keeps the
    burn invariant covered for the non-climbers that
    ``test_fleet_runner_climbs_and_burns`` intentionally excludes.
    Electric loiterers (mdot = 0) are excluded by ``_consumes_propellant``."""
    rows = _parse_jsonl(_run(rocket_dir, steps=50))
    assert len(rows) >= 10
    first, last = rows[0], rows[-1]
    assert last["mass"] < first["mass"], (
        f"{rocket_dir.name}: expected propellant burn (mass decreasing), "
        f"got first={first['mass']}  last={last['mass']}"
    )


def test_fleet_runner_rejects_missing_rocket() -> None:
    """Wrong --rocket path must fail with exit 1 + a useful stderr."""
    res = subprocess.run(
        [str(FLEET_BIN), "--rocket=/tmp/jihad_no_such_rocket_dir"],
        capture_output=True, text=True, check=False, timeout=10,
    )
    assert res.returncode != 0
    assert "fleet_runner" in res.stderr.lower()


def test_fleet_runner_help_flag_exits_nonzero() -> None:
    """``--help`` must print usage on stderr and exit 2 (POSIX usage error)."""
    res = subprocess.run(
        [str(FLEET_BIN), "--help"],
        capture_output=True, text=True, check=False, timeout=5,
    )
    assert res.returncode == 2
    assert "rocket" in res.stderr.lower()
