"""J-ENV-MSIS Phase 8 — e2e acceptance: MSIS vs ISA ballistic apogee delta.

The whole feature's honesty claim in one flight: a high-apogee ballistic lob
flown through a frozen NRLMSISE-00 climatology column must produce a
MEASURABLY different apogee than the same lob through the extended
US-Standard (ISA) reference — and the DIRECTION of the difference must match
the density comparison of the two sealed tables (thinner column → less drag
loss → higher apogee). The direction oracle is computed from the committed
CSVs themselves, so the test explains the physics instead of hardcoding a
sign (Rule #38 honest verdict + Rule #37 input-derived expectation).

Also pinned here:
  * provenance echo — each run names the exact profile it consumed, with the
    solar indices (MSIS) and the sealed SHA-256 (Rule #36/#67/#88);
  * determinism — the same MSIS request twice is bit-exact (Rule #20).

@req SR-ENV-ATM-MSIS-001
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PY_GLUE = REPO_ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

import pytest
from fastapi.testclient import TestClient

from m13_py.server import create_app

_PROFILES_DIR = (
    REPO_ROOT / "web" / "public" / "data" / "atmosphere_profiles"
)
_ISA_ID = "isa_standard"
_MSIS_ID = "midlat_summer_solarmax"


def _ballistic_lob(profile_id: str) -> dict:
    """A steep UNGUIDED lob that climbs deep into the upper atmosphere.

    2000 m/s initial speed on a near-vertical departure reaches a vacuum
    apogee of ~200 km; with drag the achieved apogee is ~115 km but the
    ascent crosses the WHOLE dense part of the column, so the ISA-vs-MSIS
    column difference integrates into a measurable apogee delta.

    Two deliberate choices keep the flight physical rather than a
    controller-divergence failure:

      * ``dt=0.005`` — the coarse default (0.02 s) is too large for the
        fin-servo lag on a Mach-6 near-vertical departure; RK4 needs
        ``dt <= tau/2`` (Rule #20 integration-step guard) or the run fails
        on a non-physical lateral-g spike within one tick.
      * the ballistic passthrough GNC chain (truth nav + passthrough
        guidance/control + ballistic-passthrough allocation) — an unguided
        lob must not run a closed-loop autopilot that saturates trying to
        null attitude error on a spin-stabilised ballistic arc. This is the
        documented no-control archetype (AGENTS.md §6.3), so the apogee
        reflects mass + drag + the atmosphere column ALONE.
    """
    return {
        "preset": "single_stage_tactical",
        "dt": 0.005,
        "duration": 400.0,
        "history_min_dt": 1.0,
        "launch_pitch_deg": 89.0,
        "launch_heading_deg": 0.0,
        "initial_speed_m_s": 2000.0,
        "stop_on_ground_impact": False,
        "navigation_backend": "truth",
        "guidance_backend": "passthrough",
        "control_backend": "passthrough",
        "allocation_backend": "ballistic-passthrough",
        "atmosphere_profile_id": profile_id,
    }


def _column_mass_kg_m2(profile_id: str, alt_cap_m: float = 100_000.0) -> float:
    """Trapezoidal ∫ρ dh of the committed CSV up to `alt_cap_m`.

    The drag-loss proxy: the lob's kinetic-energy bleed is dominated by the
    dense part of the column, so the profile with the LARGER column mass
    costs more apogee. Reading the sealed CSV directly makes the direction
    oracle input-derived, not a hardcoded sign (Rule #37).
    """
    csv_path = _PROFILES_DIR / profile_id / "atmosphere_table.csv"
    lines = csv_path.read_text(encoding="utf-8").splitlines()
    header = [c.strip() for c in lines[0].split(",")]
    i_alt = header.index("altitude_m")
    i_rho = header.index("density_kg_m3")
    pts = []
    for ln in lines[1:]:
        if not ln.strip():
            continue
        cells = [float(c) for c in ln.split(",")]
        if cells[i_alt] <= alt_cap_m:
            pts.append((cells[i_alt], cells[i_rho]))
    pts.sort()
    total = 0.0
    for (h0, r0), (h1, r1) in zip(pts, pts[1:]):
        total += 0.5 * (r0 + r1) * (h1 - h0)
    return total


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


@pytest.fixture(scope="module")
def runs(client: TestClient) -> dict:
    """Fly the same lob through ISA and MSIS once for the whole module."""
    r_isa = client.post("/api/runs", json=_ballistic_lob(_ISA_ID))
    r_msis = client.post("/api/runs", json=_ballistic_lob(_MSIS_ID))
    assert r_isa.status_code == 200, r_isa.text
    assert r_msis.status_code == 200, r_msis.text
    return {"isa": r_isa.json(), "msis": r_msis.json()}


def test_lob_reaches_the_upper_atmosphere(runs: dict) -> None:
    """The fixture must actually exercise the high column — a low hop would
    make the "MSIS vs ISA" claim vacuous (Rule #38).

    Also assert both flights are RELIABLE: a technically failed run reports a
    truncated ``max_altitude`` that would silently satisfy the delta test
    with a meaningless number (Rule #38 honest verdict)."""
    assert runs["isa"]["reliable"] is True, runs["isa"].get("unreliable_reason")
    assert runs["msis"]["reliable"] is True, runs["msis"].get("unreliable_reason")
    assert runs["isa"]["max_altitude"] > 100_000.0
    assert runs["msis"]["max_altitude"] > 100_000.0


def test_msis_vs_isa_apogee_delta_measurable(runs: dict) -> None:
    delta_m = runs["msis"]["max_altitude"] - runs["isa"]["max_altitude"]
    assert math.isfinite(delta_m)
    # Measurable: the two climatologies must NOT integrate identically.
    assert abs(delta_m) > 100.0, (
        f"MSIS vs ISA apogee delta {delta_m:.1f} m is too small — the "
        f"profile id may not be reaching the AtmosphereModel (Rule #99)."
    )


def test_apogee_delta_direction_matches_column_density(runs: dict) -> None:
    """Physical explanation (Rule #38): the denser column costs more apogee.

    The oracle is derived from the sealed CSVs themselves: whichever profile
    carries more integrated column mass below 100 km must yield the LOWER
    apogee. This encodes «upper density thinner → higher apogee» without
    hardcoding which model is thinner.
    """
    delta_apogee_m = runs["msis"]["max_altitude"] - runs["isa"]["max_altitude"]
    delta_column = _column_mass_kg_m2(_MSIS_ID) - _column_mass_kg_m2(_ISA_ID)
    assert delta_column != 0.0
    # Denser MSIS column (delta_column > 0) ⇒ lower MSIS apogee (delta < 0),
    # and vice versa.
    assert (delta_column > 0) == (delta_apogee_m < 0), (
        f"Δcolumn-mass={delta_column:+.3e} kg/m² but "
        f"Δapogee={delta_apogee_m:+.1f} m — the sign disagrees with the "
        f"drag physics."
    )


def test_provenance_echo_names_each_profile(runs: dict) -> None:
    isa_prov = runs["isa"]["atmosphere_provenance"]
    msis_prov = runs["msis"]["atmosphere_provenance"]
    assert isa_prov["profile_id"] == _ISA_ID
    assert msis_prov["profile_id"] == _MSIS_ID
    # MSIS carries the solar/geomagnetic indices; both carry a full seal.
    assert msis_prov["f107"] is not None and msis_prov["ap"] is not None
    assert len(isa_prov["sha256"]) == 64
    assert len(msis_prov["sha256"]) == 64
    assert isa_prov["sha256"] != msis_prov["sha256"]


def test_msis_run_is_deterministic(client: TestClient, runs: dict) -> None:
    """Same request → bit-exact apogee (Rule #20)."""
    again = client.post("/api/runs", json=_ballistic_lob(_MSIS_ID)).json()
    assert again["max_altitude"] == runs["msis"]["max_altitude"]


# ── J-ATM-DENSITY-OFFSET-REACH — the density offset must reach the DEFAULT
#    (legacy ISA, no-profile) run path, not only the profile branch ──────────


def _legacy_isa_lob(offset: float) -> dict:
    """Same ballistic lob but on the DEFAULT ISA path (no atmosphere_profile_id).

    This is the branch that previously DROPPED atmosphere_density_offset_frac:
    presets.py fed the offset into the profile builder but the ``else``
    (no-profile) branch called _standard_atmosphere() without it, so the knob
    was dead for every catalog run that did not pick a profile (Rule #99
    input-influence / Rule #16 runtime-reach). All MSIS e2e tests above set a
    profile id, so they only ever exercised the WORKING branch.
    """
    p = _ballistic_lob(_ISA_ID)
    p.pop("atmosphere_profile_id", None)  # force the default ISA (else) branch
    p["atmosphere_density_offset_frac"] = offset
    return p


@pytest.fixture(scope="module")
def isa_offset_runs(client: TestClient) -> dict:
    out = {}
    for off in (-0.30, 0.0, 0.30):
        r = client.post("/api/runs", json=_legacy_isa_lob(off))
        assert r.status_code == 200, r.text
        out[off] = r.json()
    return out


def test_density_offset_reaches_default_isa_path(isa_offset_runs: dict) -> None:
    """A non-zero offset on the no-profile path MUST move the flight.

    Pre-fix this failed: all three apogees were byte-identical because the
    ISA branch ignored the offset entirely.
    """
    apo = {off: r["max_altitude"] for off, r in isa_offset_runs.items()}
    assert apo[0.30] != apo[0.0], (
        "atmosphere_density_offset_frac=+0.30 produced the SAME apogee as 0.0 "
        "on the default ISA path — the density knob is dead (Rule #99/#16)."
    )
    assert apo[-0.30] != apo[0.0]


def test_density_offset_direction_is_physical(isa_offset_runs: dict) -> None:
    """Denser air (+frac) → more drag → LOWER apogee; thinner (−frac) → higher.

    Direction derived from drag physics, not a hardcoded sign (Rule #37/#38).
    """
    apo = {off: r["max_altitude"] for off, r in isa_offset_runs.items()}
    assert apo[-0.30] > apo[0.0] > apo[0.30], (
        f"apogee must decrease monotonically with density offset "
        f"(−0.30→{apo[-0.30]:.0f}, 0.0→{apo[0.0]:.0f}, +0.30→{apo[0.30]:.0f})"
    )


def test_zero_density_offset_is_bit_exact_default(
    client: TestClient, isa_offset_runs: dict
) -> None:
    """offset=0.0 must equal the run with NO offset field at all (Rule #20)."""
    no_field = _legacy_isa_lob(0.0)
    no_field.pop("atmosphere_density_offset_frac", None)
    baseline = client.post("/api/runs", json=no_field).json()
    assert baseline["max_altitude"] == isa_offset_runs[0.0]["max_altitude"]
