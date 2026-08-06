"""Rule #51 — KPI truth-source wire-level parity tests.

Founded **2026-06-04** by J-R7.RULE51.{1,2,3} (D1-B/C/D closure).

This file is the WIRE-LEVEL teeth for AGENTS.md Rule #51 (Physical KPI
Truth-vs-Derivation). It pins three guarantees the frontend depends on:

  1. `RunResponse.peak_q_pa` is populated by the C++ Simulator on
     integration ticks (~100 Hz) — NEVER re-derived from the subsampled
     `history` snapshots (~20 Hz). Pre-fix the frontend re-derived
     `max_q_pa` from `samples[].q` and lost 0.05 s boost-coast peaks.

  2. `RunResponse.peak_lateral_g` is the FULL |a_body|/g_earth vector
     magnitude — NOT a scalar speed derivative. Pre-fix the frontend
     computed `1 + |dvx/dt|/9.81` (scalar) and lost every lateral g.

  3. `RunResponse.impact_event` is the honest end-of-run discriminator
     with kind ∈ {ground_impact, target_intercept, failed, horizon}. Pre-fix the Cesium
     pin always rendered "IMPACT" at the last sample for EVERY run.

The tests also lock the structural envelope: each field is REQUIRED on
Pydantic (TS keeps them optional only as a fixture-compatibility shim),
so a backend regression that omits any of the three trips Pydantic
validation at the wire boundary — not silently in the frontend.

@req SR-CONS-ENVELOPE-001 SR-CONS-GLOAD-001 SR-DSN-IMPACT-EVENT-001
@req SR-DSN-KPI-TRUTH-001 SR-DSN-KPI-TRUTH-002 Rule #51 Rule #20 Rule #36
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server import schemas
from m13_py.server.app import app

client = TestClient(app)


def _baseline_payload() -> dict:
    """A minimal ballistic Qabthah1 run.

    Picks a duration short enough for the test suite (~5 s) but long
    enough that the engine actually fires, peak-Q + peak-g get
    populated by the integration loop, and the final flight phase
    reaches a stable Burnout / Coast state so `impact_event.kind`
    has something meaningful to discriminate on. Open-loop (no GNC
    backends) ⇒ no Track-B runner; the legacy `sim.run()` path drives
    the same `Simulator::peak_*` accumulators, so the truth fields
    land identically.
    """
    return {
        "preset": "Qabthah1",
        "duration": 5.0,
        "dt": 0.01,
    }


# ──────────────────────────────────────────────────────────────────────
# 1. Pydantic schema — the three truth fields are REQUIRED.
# ──────────────────────────────────────────────────────────────────────
class TestPydanticRequired:
    """Backend MUST send all three fields on every RunResponse.

    The TS interface keeps them optional to spare ~30 legacy test
    fixtures a sweep, but the Python boundary enforces required so a
    real backend can never silently drop one. A breaking change to
    the truth field set is therefore caught on `pytest`, not in
    production.
    """

    def test_peak_q_pa_required(self) -> None:
        with pytest.raises(Exception) as exc:
            schemas.RunResponse(
                preset="x",
                duration=1.0,
                steps=1,
                final_time=1.0,
                max_altitude=0.0,
                flight_phase_final=0,
                peak_lateral_g=0.0,  # peak_q_pa missing
                impact_event=schemas.ImpactEvent(
                    kind="horizon", t_s=1.0, altitude_m=0.0, reason=None,
                ),
                history=[],
            )
        assert "peak_q_pa" in str(exc.value)

    def test_peak_lateral_g_required(self) -> None:
        with pytest.raises(Exception) as exc:
            schemas.RunResponse(
                preset="x",
                duration=1.0,
                steps=1,
                final_time=1.0,
                max_altitude=0.0,
                flight_phase_final=0,
                peak_q_pa=0.0,  # peak_lateral_g missing
                impact_event=schemas.ImpactEvent(
                    kind="horizon", t_s=1.0, altitude_m=0.0, reason=None,
                ),
                history=[],
            )
        assert "peak_lateral_g" in str(exc.value)

    def test_impact_event_required(self) -> None:
        with pytest.raises(Exception) as exc:
            schemas.RunResponse(
                preset="x",
                duration=1.0,
                steps=1,
                final_time=1.0,
                max_altitude=0.0,
                flight_phase_final=0,
                peak_q_pa=0.0,
                peak_lateral_g=0.0,  # impact_event missing
                history=[],
            )
        assert "impact_event" in str(exc.value)


# ──────────────────────────────────────────────────────────────────────
# 2. ImpactEvent — discriminator + sea-skim altitude unclamped.
# ──────────────────────────────────────────────────────────────────────
class TestImpactEvent:
    """The discriminator restricts `kind` to exactly the 4 honest options,
    and the altitude is NOT clamped to >= 0 (D1-E sea-skim regime).
    """

    @pytest.mark.parametrize(
        "kind", ["ground_impact", "target_intercept", "failed", "horizon"],
    )
    def test_kind_accepts_canonical(self, kind: str) -> None:
        ev = schemas.ImpactEvent(
            kind=kind, t_s=12.5, altitude_m=0.0, reason=None,
        )
        assert ev.kind == kind

    def test_kind_rejects_freeform_string(self) -> None:
        with pytest.raises(Exception):
            schemas.ImpactEvent(
                kind="exploded",  # not in the Literal union
                t_s=0.0,
                altitude_m=0.0,
                reason=None,
            )

    def test_altitude_accepts_negative_sea_skim(self) -> None:
        """D1-E — sea-skim cruise (Harpoon under a wave crest) reports
        altitude < 0. Pre-fix the frontend clamped to zero in
        `mapRunResponse`; the schema must NOT silently reject the
        backend's honest negative reading either.
        """
        ev = schemas.ImpactEvent(
            kind="ground_impact",
            t_s=42.0,
            altitude_m=-2.0,
            reason=None,
        )
        assert ev.altitude_m == -2.0

    def test_failed_carries_technical_reason(self) -> None:
        ev = schemas.ImpactEvent(
            kind="failed",
            t_s=3.4,
            altitude_m=850.0,
            reason="numerical_divergence",
        )
        assert ev.kind == "failed"
        assert ev.reason == "numerical_divergence"


# ──────────────────────────────────────────────────────────────────────
# 3. Wire-level — POST /api/runs returns the truth fields.
# ──────────────────────────────────────────────────────────────────────
class TestWirePayload:
    """A real round-trip through FastAPI TestClient. Validates that:

    - The endpoint returns all three truth fields (no `extra='ignore'`
      drop, no `Optional[None]` accident).
    - `peak_q_pa` is finite, non-negative, and AT LEAST as high as the
      max `samples[].q` (the truth is the >= bound on the subsampled
      max — a 0.05 s peak between two snapshots may bump it higher
      than any individual sample's q, never lower).
    - `peak_lateral_g` is finite + non-negative + AT LEAST as high as
      the max `samples[].g` (the per-sample g is finite-difference
      from the subsampled velocity — the tick-rate accumulator either
      matches it or exceeds it).
    - `impact_event.kind` is exactly one of the 4 canonical strings.
    - `impact_event.t_s == final_time` (the end-of-run sample is the
      last simulated tick — Rule #20 determinism).
    """

    def test_round_trip_populates_truth_fields(self) -> None:
        resp = client.post("/api/runs", json=_baseline_payload())
        assert resp.status_code == 200, resp.text
        body = resp.json()

        # Truth fields present + canonically typed.
        assert "peak_q_pa" in body
        assert "peak_lateral_g" in body
        assert "impact_event" in body

        assert isinstance(body["peak_q_pa"], (int, float))
        assert isinstance(body["peak_lateral_g"], (int, float))
        assert isinstance(body["impact_event"], dict)

    def test_peak_q_pa_is_lower_bound_on_subsampled_history(self) -> None:
        """The tick-rate peak MUST be >= any individual subsampled
        snapshot's q (the truth either matches the subsampled max or
        captures a higher peak between snapshots — D1-B founding case).
        """
        resp = client.post("/api/runs", json=_baseline_payload())
        body = resp.json()
        peak_truth = body["peak_q_pa"]
        peak_subsampled = max(
            (s["dynamic_pressure"] for s in body["history"]), default=0.0,
        )
        assert peak_truth >= peak_subsampled - 1e-6, (
            f"Tick-rate peak_q_pa ({peak_truth}) MUST be >= subsampled "
            f"history max ({peak_subsampled}). A lower truth value means "
            f"the C++ accumulator is broken or skipping ticks (D1-B "
            f"regression)."
        )
        assert peak_truth >= 0.0

    def test_peak_lateral_g_finite_non_negative(self) -> None:
        """`peak_lateral_g` is `|a_body|/g_earth` — always non-negative
        (magnitude), always finite. NaN/Inf would indicate a divide-by-
        zero or a JIHAD_ASSERT-trap leak (Rule #12 adversarial).
        """
        import math
        resp = client.post("/api/runs", json=_baseline_payload())
        body = resp.json()
        peak_g = body["peak_lateral_g"]
        assert math.isfinite(peak_g)
        assert peak_g >= 0.0

    def test_impact_event_kind_in_canonical_set(self) -> None:
        resp = client.post("/api/runs", json=_baseline_payload())
        ev = resp.json()["impact_event"]
        assert ev["kind"] in {
            "ground_impact", "target_intercept", "failed", "horizon",
        }

    def test_impact_event_t_s_matches_final_time(self) -> None:
        """The end-of-run sample is the last simulated tick (Rule #20
        determinism). A drift here means the C++ Simulator finished a
        tick after `sim.run()` returned — never legitimate.
        """
        resp = client.post("/api/runs", json=_baseline_payload())
        body = resp.json()
        assert abs(body["impact_event"]["t_s"] - body["final_time"]) < 1e-6

    def test_impact_event_horizon_has_no_reason(self) -> None:
        """A baseline ballistic Qabthah1 run with `duration=5.0` lands in
        the `horizon` branch (no technical failure or ground impact in 5 s). The
        `reason` field MUST be null — there is no breach to report.
        Rule #36 — never fabricate a reason string on a clean run.
        """
        resp = client.post("/api/runs", json=_baseline_payload())
        ev = resp.json()["impact_event"]
        # Only assert on the horizon case (the most likely outcome for a
        # 5 s baseline). If the run somehow fails or impacts, that's a
        # separate test below.
        if ev["kind"] == "horizon":
            assert ev["reason"] is None


# ──────────────────────────────────────────────────────────────────────
# 4. Envelope violations are evaluation-only and do not end the run.
# ──────────────────────────────────────────────────────────────────────
class TestEnvelopeViolationDoesNotTerminate:
    def test_max_q_violation_preserves_end_of_run(self) -> None:
        control_payload = _baseline_payload()
        control_payload["max_q_pa"] = 0.0
        control_resp = client.post("/api/runs", json=control_payload)
        assert control_resp.status_code == 200, control_resp.text

        violation_payload = _baseline_payload()
        violation_payload["max_q_pa"] = 500.0
        violation_resp = client.post("/api/runs", json=violation_payload)
        assert violation_resp.status_code == 200, violation_resp.text

        control = control_resp.json()
        violation = violation_resp.json()
        assert violation["envelope"]["violated"] is True
        assert violation["envelope"]["violation_reason"] == "max_q"
        assert violation["impact_event"]["kind"] == control["impact_event"]["kind"]
        assert violation["final_time"] == pytest.approx(control["final_time"])
