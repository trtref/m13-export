"""J-CPG Phase 1 — Launcher × controller parity gate (Gate 1).

Cross-layer parity contract: the launcher archetype an operator authors
on Page 2.3 must REACH the C++ Simulator and modulate the trajectory.
This is gap #4 of the seven-systemic-gap audit: `attach_launcher` lives
at a single call site (`presets.py:7187`); a refactor that breaks that
line would silently collapse all 9 non-`free_body` archetypes onto the
`free_body` baseline. `test_r33_controller_fleet_matrix.py` only asserts
each controller flies SOME non-degenerate trajectory — it never asserts
the launcher payload modulates it.

Empirical baselines per archetype live in
`docs/system/LAUNCHER_PARITY_ENVELOPES.yaml` (measured 2026-06-22 on
the live `/api/runs` path, deterministic per Rule #20).

**Re-scoped 2026-06-22 per user directive ("بدون الالتراكود لكي يعمل
بدقة"):** single-agent, single-controller (`three-loop`), single-run.
Statistical-envelope Monte-Carlo across {6 controllers} × {30 runs}
held for an opt-in J-CPG Phase 1B. The re-scoped gate catches
structural regression (the most-frequent failure mode for this seam:
attach_launcher disconnection). Subtle controller-specific drift is
Phase 1B. See PLANS/LAUNCHER_AND_SYSTEM_GAPS/06_CI_PARITY_GATES.md
§Capabilities & execution model for the honest re-scope provenance.

@req SR-LAUNCH-PARITY-001
@req Rule #16 Rule #36 Rule #38 Rule #59 Rule #85
"""
from __future__ import annotations

import base64
import math
import os
import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest
import yaml

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    base64.b64encode(bytes(range(32))).decode("ascii"),
)
os.environ.setdefault(
    "JIHAD_USERS",
    "engineer:engineer:engineer|approver|viewer,"
    "fd:fd:flight_director|approver|engineer|viewer",
)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import auth, create_app  # noqa: E402

_ENV_PATH = ROOT / "docs" / "system" / "LAUNCHER_PARITY_ENVELOPES.yaml"
ENV: Dict[str, Any] = yaml.safe_load(_ENV_PATH.read_text(encoding="utf-8"))

BENIGN = ENV["benign_reference"]
ARCHETYPES: Dict[str, Dict[str, Any]] = ENV["archetypes"]
NON_VACUITY = ENV["non_vacuity"]

ARCHETYPE_IDS: List[str] = list(ARCHETYPES.keys())


# ---------------------------------------------------------------------------
# Run cache — every archetype is flown EXACTLY once at module scope; the
# per-archetype tests read the cached summary. Same pattern as Phase 3.
# ---------------------------------------------------------------------------

class _Summary:
    __slots__ = ("reliable", "reason", "apogee_m", "final_alt_m", "status")

    def __init__(self, body: Dict[str, Any], status: int):
        self.status = status
        self.reliable = bool(body.get("reliable")) if status == 200 else False
        self.reason = body.get("unreliable_reason") if status == 200 else "http"
        hist = body.get("history") or [] if status == 200 else []
        alts = [s["altitude"] for s in hist] if hist else [float("nan")]
        self.apogee_m = max(alts) if hist else 0.0
        self.final_alt_m = hist[-1]["altitude"] if hist else 0.0


def _request(archetype: str) -> Dict[str, Any]:
    req = dict(BENIGN["request"])
    req["launch_mode"] = {"mode": "ground", "launcher_type": archetype}
    return req


@pytest.fixture(scope="module")
def runs() -> Dict[str, _Summary]:
    auth._USERS["engineer"] = auth._hash("engineer")  # noqa: SLF001
    auth._ROLES["engineer"] = ["engineer", "approver", "viewer"]
    client = TestClient(create_app())
    r = client.post(
        "/api/auth/login",
        json={"username": "engineer", "password": "engineer"},
    )
    body = r.json()
    if "token" not in body:
        pytest.fail(f"login failed: {r.status_code} {body!r}")
    headers = {"Authorization": f"Bearer {body['token']}"}

    cache: Dict[str, _Summary] = {}
    for arch in ARCHETYPE_IDS:
        resp = client.post(
            "/api/runs", json=_request(arch), headers=headers,
        )
        payload = resp.json() if resp.status_code == 200 else {}
        cache[arch] = _Summary(payload, resp.status_code)
    return cache


# ---------------------------------------------------------------------------
# Gate 1a — per-archetype apogee band check (the core regression gate)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("archetype", ARCHETYPE_IDS)
def test_archetype_apogee_in_envelope(
    runs: Dict[str, _Summary], archetype: str,
) -> None:
    """Each archetype's apogee on the benign reference must fall inside
    its YAML-locked band. Catches the structural regression: if
    `attach_launcher` disconnects, every non-free_body archetype's
    apogee collapses to the free_body baseline (2367.66 m) — the three
    exit-velocity archetypes (tube/soft_tube/canister_vls) immediately
    fall outside their bands and FAIL this test."""
    spec = ARCHETYPES[archetype]
    s = runs[archetype]

    assert s.status == 200, (
        f"{archetype}: /api/runs HTTP {s.status} — request rejected, "
        f"benign reference should be universally accepted."
    )
    assert s.reliable, (
        f"{archetype}: benign reference aborted unreliable "
        f"(reason={s.reason!r}). A healthy archetype either flies the "
        f"benign ref reliably or sits at apogee 0 (on_ground baseline)."
    )

    baseline = float(spec["measured_apogee_m"])
    band = float(spec["band_m"])
    lo = baseline - band
    hi = baseline + band

    if not math.isfinite(s.apogee_m):
        pytest.fail(
            f"{archetype}: apogee non-finite ({s.apogee_m}) — guard trip "
            f"or numerical divergence; baseline {baseline:.2f} ± {band} m."
        )

    assert lo <= s.apogee_m <= hi, (
        f"{archetype}: apogee {s.apogee_m:.2f} m outside locked band "
        f"[{lo:.2f}, {hi:.2f}] (baseline {baseline:.2f} ± {band} m). "
        f"Either the archetype's physics regressed, or the empirical "
        f"baseline drifted and needs an honest YAML update with provenance."
    )


# ---------------------------------------------------------------------------
# Gate 1b — kind-consistency (flying archetypes must lift off; on_ground
# archetypes must NOT — locked baseline so future lift-off ratchets gate)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("archetype", ARCHETYPE_IDS)
def test_archetype_kind_matches_observed_liftoff(
    runs: Dict[str, _Summary], archetype: str,
) -> None:
    """`kind: flying` archetypes must reach an apogee above the
    ground-altitude threshold; `kind: on_ground` archetypes must NOT
    (locked baseline — future lift-off ratchets the gate and forces an
    explicit envelope update + upstream-finding follow-on plan)."""
    spec = ARCHETYPES[archetype]
    s = runs[archetype]
    kind = spec["kind"]
    ground_threshold = float(BENIGN["ground_altitude_max_m"])

    if kind == "flying":
        assert s.apogee_m > ground_threshold, (
            f"{archetype}: declared 'flying' but apogee "
            f"{s.apogee_m:.2f} m ≤ ground threshold {ground_threshold} m — "
            f"archetype regressed to on_ground state. Either physics broke "
            f"or YAML kind drifted."
        )
    elif kind == "on_ground":
        # Lock baseline: must remain ≤ ground threshold. A future fix
        # that gets the archetype flying will FAIL this assertion → forces
        # the envelope rewrite (the "ratchet up on improvement" pattern).
        assert s.apogee_m <= ground_threshold, (
            f"{archetype}: declared 'on_ground' baseline but apogee "
            f"{s.apogee_m:.2f} m > ground threshold {ground_threshold} m — "
            f"a future fix lifted off this archetype; this is an IMPROVEMENT "
            f"that requires explicit envelope update + upstream-finding "
            f"resolution (see LAUNCHER_PARITY_ENVELOPES.yaml §upstream_findings)."
        )
    else:
        pytest.fail(f"{archetype}: unknown kind {kind!r}")


# ---------------------------------------------------------------------------
# Gate 1c — non-vacuity + coverage meta-checks (Rule #59)
# ---------------------------------------------------------------------------

class TestGateIntegrity:
    def test_covers_every_taxonomy_archetype(self) -> None:
        """The YAML must cover every archetype in the 10-archetype
        taxonomy. A new archetype widens the gate deliberately, not
        silently — adding to the taxonomy without authoring its band
        fails here."""
        from m13_py.server.schemas import LaunchModeSpec  # type: ignore

        # Extract the Literal[...] options from the launcher_type annotation.
        # Pydantic-v2-friendly: walk get_args until we find a Literal tuple.
        import typing as _t
        ann = LaunchModeSpec.model_fields["launcher_type"].annotation
        taxonomy_archetypes: set = set()
        for arg in _t.get_args(ann):
            lit_args = _t.get_args(arg)
            if lit_args and all(isinstance(a, str) for a in lit_args):
                taxonomy_archetypes = set(lit_args)
                break

        assert taxonomy_archetypes, (
            "could not extract launcher_type taxonomy from "
            "LaunchModeSpec.model_fields['launcher_type'] — schema drift"
        )
        missing = taxonomy_archetypes - set(ARCHETYPE_IDS)
        assert not missing, (
            f"LAUNCHER_PARITY_ENVELOPES.yaml is missing archetypes "
            f"{sorted(missing)} — taxonomy widened without authoring "
            f"their parity envelopes."
        )

    def test_synthetic_collapse_to_baseline_fails_gate(
        self, runs: Dict[str, _Summary],
    ) -> None:
        """**The non-vacuity proof.** Synthetically replace every
        non-free_body archetype's measured apogee with the free_body
        baseline (simulating `attach_launcher` disconnection) and
        verify that at least the YAML-declared collapse-detector set
        (tube / soft_tube / canister_vls) FAILS its band. This proves
        the gate is not a no-op: a real attach_launcher disconnection
        would be caught."""
        baseline_apogee = float(NON_VACUITY["collapse_target_apogee_m"])
        # Sanity: the declared collapse target matches the freshly-measured
        # free_body apogee within band (otherwise the YAML is stale).
        fb_band = float(ARCHETYPES["free_body"]["band_m"])
        assert abs(runs["free_body"].apogee_m - baseline_apogee) <= fb_band, (
            f"YAML collapse_target_apogee_m {baseline_apogee:.2f} drifted "
            f"from measured free_body apogee {runs['free_body'].apogee_m:.2f}. "
            f"Re-derive baseline."
        )

        must_fail = list(NON_VACUITY["archetypes_that_must_fail_under_collapse"])
        assert must_fail, "collapse-detector set is empty — non-vacuity vacuous"

        for arch in must_fail:
            spec = ARCHETYPES[arch]
            baseline = float(spec["measured_apogee_m"])
            band = float(spec["band_m"])
            lo = baseline - band
            hi = baseline + band
            # Under collapse, this archetype's apogee would be the
            # free_body apogee. Assert that value is OUTSIDE its band.
            assert not (lo <= baseline_apogee <= hi), (
                f"{arch}: non-vacuity FAILED. The YAML band "
                f"[{lo:.2f}, {hi:.2f}] for this archetype WOULD ACCEPT "
                f"a collapse to free_body apogee {baseline_apogee:.2f} m. "
                f"The gate is a no-op for this archetype — either widen "
                f"the collapse set or narrow this archetype's band."
            )

    def test_band_authoring_is_finite_and_positive(self) -> None:
        """Sanity: every per-archetype band must be a finite positive
        number. A zero band would force bit-exact agreement (brittle to
        numerical noise); a negative band is meaningless."""
        for arch, spec in ARCHETYPES.items():
            band = float(spec["band_m"])
            assert math.isfinite(band) and band > 0.0, (
                f"{arch}: band_m {band} is not finite-positive."
            )
            baseline = float(spec["measured_apogee_m"])
            assert math.isfinite(baseline) and baseline >= 0.0, (
                f"{arch}: measured_apogee_m {baseline} is not "
                f"finite-non-negative."
            )
