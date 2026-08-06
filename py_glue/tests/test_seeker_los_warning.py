"""J-R7.46 — Zarchan Ch.4 honest-disclosure: the default homing loop feeds
proportional navigation an IDEAL (noise-free, truth) line-of-sight rate.

Zarchan, *Tactical and Strategic Missile Guidance*, Ch.4 (Noise Analysis),
opens with the premise that the seeker LOS-rate measurement — the signal PN
consumes — is corrupted by noise. The closed-loop runner CAN model that
(``RunRequest.seeker_los_noise`` → ``SeekerLosModel``) but the default is the
bit-exact ideal geometric rate (Rule #20 keeps the default deterministic).
Left silent, the operator reads an optimistic miss. ``collect_seeker_los_warnings``
makes the idealization visible WITHOUT flipping the default.

Disclosures:
  1. PN-family + target + no seeker noise → ``info`` (optimistic, idealized).
  2. ZEM/geometry law + target + seeker noise configured → ``warn`` (the law
     silently ignores the noise — reachability trap).
  3. PN-family + target + white noise but β=0 EXPLICIT (Zarchan Ch.7
     finite-difference corner) → ``error`` (sandbox red banner, strict 422;
     an OMITTED β smart-defaults to 0.8 and is silent — J-R7.CH7.2,
     collect_seeker_los_filter_warnings).

Covers the collector unit logic + the live FastAPI wire (Rule #14 — no mock
for the schema seam) + determinism (Rule #20).

@req SR-SIM-SEEKER-LOS-001 SR-DSN-SANDBOX-WARN-004 Rule #16 Rule #34
"""
from __future__ import annotations

from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from m13_py.server._warnings import (
    collect_guidance_time_constant_warnings,
    collect_seeker_acquisition_reach_warnings,
    collect_seeker_los_filter_warnings,
    collect_seeker_los_sample_rate_warnings,
    collect_seeker_los_warnings,
    collect_target_maneuver_estimator_warnings,
    collect_target_maneuver_truth_warnings,
)
from m13_py.server.app import create_app
from m13_py.server.gnc_factories import (
    LOS_RATE_CONSUMING_GUIDANCE_BACKENDS,
    TARGET_SEEKING_GUIDANCE_BACKENDS,
)


_IDEAL_RULE = "rule-16-seeker-los-ideal"
_NOEFFECT_RULE = "rule-16-seeker-los-no-effect"
_UNFILTERED_RULE = "rule-34-seeker-los-noise-unfiltered"
_TRUTH_ACCEL_RULE = "rule-16-apn-truth-target-accel"  # J-R7.CH7.9
_GUIDANCE_TC_RULE = "rule-16-guidance-time-constant"  # J-R7.CH7.10

# A maneuvering target (non-zero acceleration) — required to exercise the APN
# truth-target-accel disclosure (a non-maneuvering target makes a_T,perp ≈ 0 so
# truth-vs-estimate is moot — Rule #36, no fabricated concern).
_TARGET_POSE_MANEUVER: Dict[str, Any] = {
    "position_ned": [500.0, 200.0, -50.0],
    "velocity_ned": [0.0, 30.0, 0.0],
    "acceleration_ned": [0.0, 30.0, 0.0],  # ~3 g lateral maneuver
    "moving": True,
}

# A non-zero seeker LOS-noise payload (mrad on the wire; Zarchan Ch.7 β).
_SEEKER_LOS_NOISE: Dict[str, Any] = {
    "angle_noise_sigma_mrad": 1.0,
    "angle_bias_sigma_mrad": 0.2,
    "filter_beta": 0.8,
}

_TARGET_POSE: Dict[str, Any] = {
    "position_ned": [500.0, 200.0, -50.0],
    "velocity_ned": [0.0, 30.0, 0.0],
    "moving": True,
}


# =============================================================================
# J-R7.CH7.SEEKER-REACH — the seeker FOV/range/SNR/lock is a POST-RUN audit and
# does NOT gate the live guidance (F12 runtime-reach gap). The collector makes
# that disconnect VISIBLE (Rule #16/#36). MOCK_DEBT::seeker-acquisition-not-
# gating-guidance tracks the deeper fix (wire acquisition into the tick).
# =============================================================================
class TestSeekerAcquisitionGating:
    """J-R7.CH8.1 — the seeker FOV + detection-range now GATE the LIVE homing
    loop: a target outside the gates → no measured LOS → PN coasts → a real
    miss. The collector now emits an info disclosure of live-gated (FOV/range)
    vs audit-only (SNR/spectral/gimbal) scope. Closes
    MOCK_DEBT::seeker-acquisition-not-gating-guidance (now closed)."""

    def _body(self, **seeker):
        import math
        return {
            "preset": "Qabthah1", "dt": 0.01, "launch_pitch_deg": 40.0,
            "navigation_backend": "ekf15", "allocation_backend": "fins",
            "success_radius_m": 10.0, "control_backend": "three-loop",
            "guidance_backend": "pn", "guidance_params": {"pn_gain": 4.0},
            "target_pose": {"position_ned": [1500.0, 0.0, -450.0],
                            "velocity_ned": [0.0, 0.0, 0.0], "moving": False},
            "seeker_override": {
                "kind": "IR", "min_range_m": 1.0,
                "snr_threshold_db": 6.0, "snr_saturation_db": 40.0,
                "reference_range_m": 1000.0, "nominal_snr_db": 30.0,
                "range_snr_exponent": 2.0,
                "fov_half_angle_rad": math.radians(seeker["fov_deg"]),
                "max_range_m": seeker["max_range_m"]},
        }

    def test_collector_emits_audit_scope_info(self) -> None:
        ws = collect_seeker_acquisition_reach_warnings(
            seeker_report_present=True, locked_ticks=0, measurements_total=457,
            primary_fail_reason="OutOfRange", hit=False)
        assert len(ws) == 1
        assert ws[0].rule == "rule-16-seeker-report-audit-scope"
        assert ws[0].severity == "info"
        # J-R7.CH8.1–.5 — ALL seven seeker dimensions now live-gate the
        # intercept; nothing remains dormant / post-run-audit-only.
        assert ws[0].details["live_gated"] == [
            "fov", "range", "snr", "lock", "spectral", "gimbal", "smoke"]
        assert ws[0].details["dormant"] == []

    def test_no_seeker_report_silent(self) -> None:
        assert collect_seeker_acquisition_reach_warnings(
            seeker_report_present=False, locked_ticks=None,
            measurements_total=None, primary_fail_reason=None, hit=None) == []

    def test_wire_blind_seeker_now_MISSES(self, client) -> None:
        # THE FIX (Rule #14 wire-level, no mock): an impossible seeker
        # (FOV 0.1° / range 50 m) vs a 1500 m target NO LONGER intercepts — the
        # FOV/range gate makes PN coast → ballistic → a real miss. (Pre-J-R7.CH8.1
        # this hit at 3.53 m, bit-identical to the no-seeker baseline.)
        import math
        r = client.post("/api/runs", json=self._body(fov_deg=0.1, max_range_m=50.0))
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["seeker"]["locked_ticks"] == 0  # never acquired
        assert d["miss"]["hit"] is False          # ← the gate caused a miss
        assert d["miss"]["min_range_m"] > 10.0

    def test_wire_good_seeker_still_hits(self, client) -> None:
        # A seeker that CAN see the target still intercepts (the gate only blocks
        # the blind case — no false negative).
        r = client.post("/api/runs",
                        json=self._body(fov_deg=40.0, max_range_m=5000.0))
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["miss"]["hit"] is True
        assert d["miss"]["min_range_m"] < 10.0

    def test_wire_no_seeker_baseline_unchanged(self, client) -> None:
        # No seeker_override ⇒ legacy pure-guidance intercept, unaffected.
        body = self._body(fov_deg=40.0, max_range_m=5000.0)
        del body["seeker_override"]
        r = client.post("/api/runs", json=body)
        assert r.status_code == 200, r.text
        assert r.json()["miss"]["hit"] is True

    # ── J-R7.CH8.2 — the SNR gate (= the lock gate) isolated from FOV/range ──
    def _snr_body(self, **snr):
        """Wide FOV + huge max_range so ONLY the range-dependent SNR gate can
        govern the outcome — isolates J-R7.CH8.2 from the J-R7.CH8.1 FOV/range
        gate."""
        import math
        return {
            "preset": "Qabthah1", "dt": 0.01, "launch_pitch_deg": 40.0,
            "navigation_backend": "ekf15", "allocation_backend": "fins",
            "success_radius_m": 10.0, "control_backend": "three-loop",
            "guidance_backend": "pn", "guidance_params": {"pn_gain": 4.0},
            "target_pose": {"position_ned": [1500.0, 0.0, -450.0],
                            "velocity_ned": [0.0, 0.0, 0.0], "moving": False},
            "seeker_override": {
                "kind": "RFActive", "min_range_m": 1.0,
                "fov_half_angle_rad": math.radians(60.0),  # wide → FOV never gates
                "max_range_m": 50_000.0,                   # huge → range never gates
                "nominal_snr_db": snr["nominal_snr_db"],
                "reference_range_m": snr["reference_range_m"],
                "range_snr_exponent": snr["range_snr_exponent"],
                "snr_threshold_db": snr["snr_threshold_db"],
                "snr_saturation_db": snr["snr_saturation_db"]},
        }

    def test_wire_snr_limited_seeker_misses(self, client) -> None:
        # An extremely weak seeker (Skolnik R^-6, lock range ~3 m) is INSIDE FOV
        # and max_range for the whole flight, but its SNR at the ~1.5 km target
        # is far below threshold → it NEVER locks → PN coasts → a real miss.
        # This proves the SNR dimension alone gates the live intercept.
        r = client.post("/api/runs", json=self._snr_body(
            nominal_snr_db=-30.0, reference_range_m=100.0,
            range_snr_exponent=6.0, snr_threshold_db=60.0,
            snr_saturation_db=80.0))
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["miss"]["hit"] is False          # ← SNR gate caused the miss
        assert d["miss"]["min_range_m"] > 10.0

    def test_wire_strong_snr_seeker_hits(self, client) -> None:
        # Same wide FOV + range, but a strong seeker (SNR ≫ threshold at 1.5 km)
        # locks from launch → intercept. No SNR false negative.
        r = client.post("/api/runs", json=self._snr_body(
            nominal_snr_db=40.0, reference_range_m=2000.0,
            range_snr_exponent=2.0, snr_threshold_db=5.0,
            snr_saturation_db=20.0))
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["miss"]["hit"] is True
        assert d["miss"]["min_range_m"] < 10.0

    # ── J-R7.CH8.3 — the SPECTRAL gate (kind + environment) isolated ────────
    def _spectral_body(self, **sov):
        """A wide-FOV, strong-SNR, in-range seeker so ONLY the spectral /
        environment dimension (kind + illuminator + countermeasure + daylight)
        can govern the outcome — isolates J-R7.CH8.3."""
        import math
        base = {
            "kind": "RFActive", "min_range_m": 1.0, "max_range_m": 50_000.0,
            "fov_half_angle_rad": math.radians(60.0),
            "nominal_snr_db": 40.0, "reference_range_m": 2000.0,
            "range_snr_exponent": 2.0, "snr_threshold_db": 5.0,
            "snr_saturation_db": 20.0,
        }
        base.update(sov)
        return {
            "preset": "Qabthah1", "dt": 0.01, "launch_pitch_deg": 40.0,
            "navigation_backend": "ekf15", "allocation_backend": "fins",
            "success_radius_m": 10.0, "control_backend": "three-loop",
            "guidance_backend": "pn", "guidance_params": {"pn_gain": 4.0},
            "target_pose": {"position_ned": [1500.0, 0.0, -450.0],
                            "velocity_ned": [0.0, 0.0, 0.0], "moving": False},
            "seeker_override": base,
        }

    def test_wire_jammed_rf_seeker_misses(self, client) -> None:
        # An RF seeker under jamming is spectrally blind → never locks (even
        # though FOV/range/SNR are all satisfied) → coast → miss.
        r = client.post("/api/runs", json=self._spectral_body(
            kind="RFActive", countermeasure=True))
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["miss"]["hit"] is False     # ← spectral (jam) gate caused miss
        assert d["miss"]["min_range_m"] > 10.0

    def test_wire_unjammed_rf_seeker_hits(self, client) -> None:
        # The SAME seeker without jamming hits (jamming alone caused the miss).
        r = client.post("/api/runs", json=self._spectral_body(
            kind="RFActive", countermeasure=False))
        assert r.status_code == 200, r.text
        assert r.json()["miss"]["hit"] is True

    def test_wire_semiactive_no_illuminator_misses(self, client) -> None:
        # A semi-active radar without its illuminator cannot home → miss.
        r = client.post("/api/runs", json=self._spectral_body(
            kind="RFSemiActive", illuminator_on=False))
        assert r.status_code == 200, r.text
        assert r.json()["miss"]["hit"] is False

    def test_wire_optical_night_misses(self, client) -> None:
        # An optical seeker at night (sun well below the daylight horizon) is
        # blind → miss.
        import math
        r = client.post("/api/runs", json=self._spectral_body(
            kind="Optical", sun_zenith_rad=2.5,
            daylight_zenith_max_rad=math.pi / 2))
        assert r.status_code == 200, r.text
        assert r.json()["miss"]["hit"] is False

    def test_wire_ir_immune_to_spectral_hits(self, client) -> None:
        # Passive IR is immune to jam / illuminator / daylight — still hits.
        r = client.post("/api/runs", json=self._spectral_body(
            kind="IR", countermeasure=True, illuminator_on=False))
        assert r.status_code == 200, r.text
        assert r.json()["miss"]["hit"] is True

    # ── J-R7.CH8.4 — the GIMBAL envelope gate isolated ──────────────────────
    def test_wire_gimballed_narrow_misses(self, client) -> None:
        # A gimballed seeker with a near-zero travel envelope cannot follow the
        # off-boresight LOS → never locks → miss. (Wide FOV/range/SNR + IR so
        # ONLY the gimbal envelope gates.)
        body = self._spectral_body(kind="IR")
        body["seeker_override"]["is_gimballed"] = True
        body["seeker_override"]["gimbal_az_limit_rad"] = 0.001  # ~0.06°
        body["seeker_override"]["gimbal_el_limit_rad"] = 0.001
        r = client.post("/api/runs", json=body)
        assert r.status_code == 200, r.text
        assert r.json()["miss"]["hit"] is False     # ← gimbal envelope → miss

    def test_wire_gimballed_wide_hits(self, client) -> None:
        # A wide gimbal envelope tracks the target → intercept (no false neg).
        body = self._spectral_body(kind="IR")
        body["seeker_override"]["is_gimballed"] = True
        body["seeker_override"]["gimbal_az_limit_rad"] = 1.5  # ~86°
        body["seeker_override"]["gimbal_el_limit_rad"] = 1.5
        r = client.post("/api/runs", json=body)
        assert r.status_code == 200, r.text
        assert r.json()["miss"]["hit"] is True

    # ── J-R7.CH8.5 — the SMOKE obscuration gate isolated ────────────────────
    def test_wire_smoke_blocks_misses(self, client) -> None:
        # A dense, persistent, pre-deployed smoke screen enveloping the
        # engagement collapses the LOS transmittance → no lock → miss. (IR +
        # wide FOV/SNR so ONLY smoke gates.)
        body = self._spectral_body(kind="IR")
        body["seeker_override"]["smoke_screens"] = [{
            "kind": "WhitePhosphorus",
            "deploy_position_ned": [750.0, 0.0, -225.0],  # engagement midpoint
            "deploy_time_s": -100.0,                      # pre-deployed
            "initial_density_kg_m3": 10.0,
            "expansion_rate_m_s": 100.0,
            "max_radius_m": 5000.0,                       # envelops engagement
            "density_decay_tau_s": 100000.0,              # persistent
        }]
        body["seeker_override"]["low_transmittance_threshold"] = 0.05
        r = client.post("/api/runs", json=body)
        assert r.status_code == 200, r.text
        assert r.json()["miss"]["hit"] is False     # ← smoke obscuration → miss

    def test_wire_no_smoke_baseline_hits(self, client) -> None:
        # The same seeker with NO smoke intercepts (smoke alone caused the miss).
        body = self._spectral_body(kind="IR")
        r = client.post("/api/runs", json=body)
        assert r.status_code == 200, r.text
        assert r.json()["miss"]["hit"] is True


# =============================================================================
# Unit — the collector logic in isolation
# =============================================================================
class TestCollectorLogic:
    def _rules(self, ws: List[Any]) -> List[str]:
        return [w.rule for w in ws]

    # ── PN-family (consumes the measured LOS rate) ──────────────────────────
    def test_pn_with_target_no_noise_emits_info(self) -> None:
        ws = collect_seeker_los_warnings(
            guidance_backend="pn",
            target_present=True,
            seeker_los_noise_present=False,
        )
        assert len(ws) == 1
        assert ws[0].rule == _IDEAL_RULE
        assert ws[0].severity == "info"
        assert ws[0].details["reason"] == "ideal_los_rate"

    def test_apn_with_target_no_noise_emits_info(self) -> None:
        ws = collect_seeker_los_warnings(
            guidance_backend="apn",
            target_present=True,
            seeker_los_noise_present=False,
        )
        assert self._rules(ws) == [_IDEAL_RULE]

    def test_pn_biased_with_target_no_noise_emits_info(self) -> None:
        ws = collect_seeker_los_warnings(
            guidance_backend="pn-biased",
            target_present=True,
            seeker_los_noise_present=False,
        )
        assert self._rules(ws) == [_IDEAL_RULE]

    def test_pn_biased_with_target_and_noise_silent(self) -> None:
        ws = collect_seeker_los_warnings(
            guidance_backend="pn-biased",
            target_present=True,
            seeker_los_noise_present=True,
        )
        assert ws == []

    def test_pn_with_target_and_noise_silent(self) -> None:
        # Realistic homing loop active → no disclosure.
        ws = collect_seeker_los_warnings(
            guidance_backend="pn",
            target_present=True,
            seeker_los_noise_present=True,
        )
        assert ws == []

    def test_pn_without_target_silent(self) -> None:
        # Idle law (Standby) — collect_guidance_target_warnings owns it.
        ws = collect_seeker_los_warnings(
            guidance_backend="pn",
            target_present=False,
            seeker_los_noise_present=False,
        )
        assert ws == []

    # ── ZEM / geometry laws (ignore the LOS rate) ───────────────────────────
    def test_optimal_pn_with_noise_emits_no_effect_warn(self) -> None:
        ws = collect_seeker_los_warnings(
            guidance_backend="optimal-pn",
            target_present=True,
            seeker_los_noise_present=True,
        )
        assert len(ws) == 1
        assert ws[0].rule == _NOEFFECT_RULE
        assert ws[0].severity == "warn"
        assert ws[0].details["reason"] == "seeker_los_noise_ignored_by_law"

    @pytest.mark.parametrize(
        "backend",
        ["pure-pursuit", "clos", "igc", "bang-bang",
         "sliding-mode-guidance", "impact-angle", "lead-collision"],
    )
    def test_other_zem_laws_with_noise_warn(self, backend: str) -> None:
        ws = collect_seeker_los_warnings(
            guidance_backend=backend,
            target_present=True,
            seeker_los_noise_present=True,
        )
        assert self._rules(ws) == [_NOEFFECT_RULE]

    def test_zem_law_without_noise_silent(self) -> None:
        # ZEM law always uses perfect geometry; nothing the operator set is
        # being ignored, so the LOS-specific collector stays silent.
        ws = collect_seeker_los_warnings(
            guidance_backend="optimal-pn",
            target_present=True,
            seeker_los_noise_present=False,
        )
        assert ws == []

    # ── Out of scope ────────────────────────────────────────────────────────
    def test_none_backend_silent(self) -> None:
        assert collect_seeker_los_warnings(
            guidance_backend=None,
            target_present=True,
            seeker_los_noise_present=True,
        ) == []

    def test_non_target_seeking_backend_silent(self) -> None:
        # ballistic is velocity-aligned; no homing loop, no seeker.
        assert collect_seeker_los_warnings(
            guidance_backend="ballistic",
            target_present=True,
            seeker_los_noise_present=True,
        ) == []

    def test_case_insensitive(self) -> None:
        ws = collect_seeker_los_warnings(
            guidance_backend="PN",
            target_present=True,
            seeker_los_noise_present=False,
        )
        assert self._rules(ws) == [_IDEAL_RULE]

    def test_determinism(self) -> None:
        # Rule #20 — same input → identical output across calls.
        a = collect_seeker_los_warnings(
            guidance_backend="pn", target_present=True,
            seeker_los_noise_present=False,
        )
        b = collect_seeker_los_warnings(
            guidance_backend="pn", target_present=True,
            seeker_los_noise_present=False,
        )
        assert [w.model_dump() for w in a] == [w.model_dump() for w in b]

    def test_taxonomy_single_source(self) -> None:
        # Rule #23/#24 — the LOS-rate consumer set is a subset of the
        # target-seeking set and contains exactly the PN family.
        assert LOS_RATE_CONSUMING_GUIDANCE_BACKENDS <= TARGET_SEEKING_GUIDANCE_BACKENDS
        assert LOS_RATE_CONSUMING_GUIDANCE_BACKENDS == frozenset(
            {"pn", "apn", "pn-biased"}
        )


# =============================================================================
# Unit — the §8-filter collector (Zarchan Ch.4/§8 — noise without the filter)
# =============================================================================
class TestFilterCollectorLogic:
    def _rules(self, ws: List[Any]) -> List[str]:
        return [w.rule for w in ws]

    def test_pn_noise_explicit_beta_zero_errors(self) -> None:
        # EXPLICIT β = 0 (Zarchan Ch.7 finite-difference corner) + white noise
        # ⇒ error-severity advisory (deliberate raw seeker; strict 422).
        ws = collect_seeker_los_filter_warnings(
            guidance_backend="pn",
            target_present=True,
            angle_noise_sigma_mrad=1.0,
            filter_beta=0.0,
        )
        assert len(ws) == 1
        assert ws[0].rule == _UNFILTERED_RULE
        assert ws[0].severity == "error"
        assert ws[0].details["reason"] == "seeker_los_noise_smoothing_disabled"

    def test_pn_noise_omitted_beta_smart_default_silent(self) -> None:
        # β OMITTED (None) ⇒ the resolver smart-defaults to 0.8 under noise ⇒
        # smoothed ⇒ no warning (the accidental footgun is FIXED, not warned).
        assert collect_seeker_los_filter_warnings(
            guidance_backend="pn",
            target_present=True,
            angle_noise_sigma_mrad=1.0,
            filter_beta=None,
        ) == []

    def test_pn_noise_with_beta_silent(self) -> None:
        # β > 0 ⇒ the two-state fading-memory filter smooths the rate.
        assert collect_seeker_los_filter_warnings(
            guidance_backend="pn",
            target_present=True,
            angle_noise_sigma_mrad=1.0,
            filter_beta=0.8,
        ) == []

    def test_pn_noise_with_deprecated_cutoff_silent(self) -> None:
        # The deprecated cutoff alias is bridged to β > 0 ⇒ also smoothed.
        assert collect_seeker_los_filter_warnings(
            guidance_backend="pn",
            target_present=True,
            angle_noise_sigma_mrad=1.0,
            filter_beta=0.0,
            filter_cutoff_hz=10.0,
        ) == []

    def test_bias_only_without_smoothing_silent(self) -> None:
        # No white noise (σ=0) — a constant boresight bias has no LOS rate.
        assert collect_seeker_los_filter_warnings(
            guidance_backend="pn",
            target_present=True,
            angle_noise_sigma_mrad=0.0,
            filter_beta=0.0,
        ) == []

    def test_nan_sigma_does_not_warn(self) -> None:
        # NaN-safe: `not (NaN > 0)` is True ⇒ no warning, no acceptance of NaN.
        assert collect_seeker_los_filter_warnings(
            guidance_backend="pn",
            target_present=True,
            angle_noise_sigma_mrad=float("nan"),
            filter_beta=0.0,
        ) == []

    def test_zem_law_unsmoothed_noise_defers_to_other_collector(self) -> None:
        # The law ignores the LOS rate entirely (collect_seeker_los_warnings
        # already warns) ⇒ the filter advisory would be moot ⇒ stays silent.
        assert collect_seeker_los_filter_warnings(
            guidance_backend="optimal-pn",
            target_present=True,
            angle_noise_sigma_mrad=1.0,
            filter_beta=0.0,
        ) == []

    def test_none_backend_and_no_target_silent(self) -> None:
        assert collect_seeker_los_filter_warnings(
            guidance_backend=None, target_present=True,
            angle_noise_sigma_mrad=1.0, filter_beta=0.0,
        ) == []
        assert collect_seeker_los_filter_warnings(
            guidance_backend="pn", target_present=False,
            angle_noise_sigma_mrad=1.0, filter_beta=0.0,
        ) == []

    def test_case_insensitive(self) -> None:
        ws = collect_seeker_los_filter_warnings(
            guidance_backend="PN", target_present=True,
            angle_noise_sigma_mrad=2.0, filter_beta=0.0,
        )
        assert self._rules(ws) == [_UNFILTERED_RULE]

    def test_determinism(self) -> None:
        kw = dict(guidance_backend="pn", target_present=True,
                  angle_noise_sigma_mrad=1.0, filter_beta=0.0)
        a = collect_seeker_los_filter_warnings(**kw)
        b = collect_seeker_los_filter_warnings(**kw)
        assert [w.model_dump() for w in a] == [w.model_dump() for w in b]


# =============================================================================
# Wire-level — through the live FastAPI TestClient (Rule #14, no schema mock)
# =============================================================================
@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _payload(**overrides: Any) -> Dict[str, Any]:
    base: Dict[str, Any] = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 1.0,
        "stop_on_ground_impact": True,
        "guidance_backend": "pn",
        "target_pose": dict(_TARGET_POSE),
    }
    base.update(overrides)
    return base


def _rules(response_json: Dict[str, Any]) -> List[str]:
    return [w["rule"] for w in response_json.get("warnings", [])]


class TestSampleRateCollector:
    """J-R7.CH7.4 — collect_seeker_los_sample_rate_warnings (Zarchan Ch.7
    Ts/H decoupling). Unit logic in isolation."""

    _DEGENERATE = "rule-13-seeker-sample-rate-degenerate"
    _SNAPPED = "rule-13-seeker-sample-rate-snapped"

    def _rules(self, ws: List[Any]) -> List[str]:
        return [w.rule for w in ws]

    def test_default_rate_clean_multiple_silent(self) -> None:
        # Omitted rate ⇒ 10 Hz ⇒ Ts = 0.1 s ⇒ Ts/H = 10 at dt = 0.01: silent.
        assert collect_seeker_los_sample_rate_warnings(
            guidance_backend="pn", target_present=True,
            seeker_los_noise_present=True, sample_rate_hz=None, dt_s=0.01,
        ) == []

    def test_rate_equals_dt_warns_degenerate(self) -> None:
        ws = collect_seeker_los_sample_rate_warnings(
            guidance_backend="pn", target_present=True,
            seeker_los_noise_present=True, sample_rate_hz=100.0, dt_s=0.01,
        )
        assert len(ws) == 1
        assert ws[0].rule == self._DEGENERATE
        assert ws[0].severity == "warn"  # never escalates to 422
        assert ws[0].details["ts_over_h"] == 1

    def test_rate_snapped_emits_info(self) -> None:
        ws = collect_seeker_los_sample_rate_warnings(
            guidance_backend="apn", target_present=True,
            seeker_los_noise_present=True, sample_rate_hz=13.0, dt_s=0.01,
        )
        assert len(ws) == 1
        assert ws[0].rule == self._SNAPPED
        assert ws[0].severity == "info"

    def test_clean_explicit_multiple_silent(self) -> None:
        # 20 Hz ⇒ Ts = 0.05 s = 5·dt: a clean integer multiple, nothing to say.
        assert collect_seeker_los_sample_rate_warnings(
            guidance_backend="pn", target_present=True,
            seeker_los_noise_present=True, sample_rate_hz=20.0, dt_s=0.01,
        ) == []

    def test_zem_law_silent(self) -> None:
        # ZEM/geometry laws ignore the LOS rate ⇒ the sample rate is moot.
        assert collect_seeker_los_sample_rate_warnings(
            guidance_backend="optimal-pn", target_present=True,
            seeker_los_noise_present=True, sample_rate_hz=100.0, dt_s=0.01,
        ) == []

    def test_pn_biased_has_no_pn_side_time_constant_warning(self) -> None:
        assert collect_guidance_time_constant_warnings(
            guidance_backend="pn-biased",
            target_present=True,
            seeker_los_noise_present=False,
            los_rate_filter_cutoff_hz=5.0,
            cutoff_was_default=True,
        ) == []

    def test_no_noise_silent(self) -> None:
        assert collect_seeker_los_sample_rate_warnings(
            guidance_backend="pn", target_present=True,
            seeker_los_noise_present=False, sample_rate_hz=100.0, dt_s=0.01,
        ) == []

    def test_determinism(self) -> None:
        kw = dict(guidance_backend="pn", target_present=True,
                  seeker_los_noise_present=True, sample_rate_hz=100.0, dt_s=0.01)
        a = collect_seeker_los_sample_rate_warnings(**kw)
        b = collect_seeker_los_sample_rate_warnings(**kw)
        assert [w.model_dump() for w in a] == [w.model_dump() for w in b]


class TestTargetManeuverEstimatorCollector:
    """J-R7.CH7.5 — collect_target_maneuver_estimator_warnings (Zarchan Ch.7
    Listing 7.4). Unit logic in isolation."""

    _UNCONSUMED = "rule-16-target-maneuver-estimator-unconsumed"

    def _rules(self, ws: List[Any]) -> List[str]:
        return [w.rule for w in ws]

    def test_apn_consumes_estimator_silent(self) -> None:
        assert collect_target_maneuver_estimator_warnings(
            guidance_backend="apn", target_present=True,
            seeker_los_noise_present=True, estimate_target_maneuver=True,
        ) == []

    def test_pn_does_not_consume_warns(self) -> None:
        ws = collect_target_maneuver_estimator_warnings(
            guidance_backend="pn", target_present=True,
            seeker_los_noise_present=True, estimate_target_maneuver=True,
        )
        assert len(ws) == 1
        assert ws[0].rule == self._UNCONSUMED
        assert ws[0].severity == "warn"  # non-blocking
        assert ws[0].details["reason"] == "target_maneuver_estimate_ignored_by_law"

    def test_estimator_off_silent(self) -> None:
        assert collect_target_maneuver_estimator_warnings(
            guidance_backend="pn", target_present=True,
            seeker_los_noise_present=True, estimate_target_maneuver=False,
        ) == []

    def test_no_seeker_noise_silent(self) -> None:
        assert collect_target_maneuver_estimator_warnings(
            guidance_backend="pn", target_present=True,
            seeker_los_noise_present=False, estimate_target_maneuver=True,
        ) == []

    def test_case_insensitive(self) -> None:
        assert collect_target_maneuver_estimator_warnings(
            guidance_backend="APN", target_present=True,
            seeker_los_noise_present=True, estimate_target_maneuver=True,
        ) == []

    def test_determinism(self) -> None:
        kw = dict(guidance_backend="pn", target_present=True,
                  seeker_los_noise_present=True, estimate_target_maneuver=True)
        a = collect_target_maneuver_estimator_warnings(**kw)
        b = collect_target_maneuver_estimator_warnings(**kw)
        assert [w.model_dump() for w in a] == [w.model_dump() for w in b]


class TestTargetManeuverTruthCollector:
    """J-R7.CH7.9 — collect_target_maneuver_truth_warnings (Zarchan Ch.7): APN
    augments with the TRUTH target accel when the three-state estimator is off.
    The CONVERSE of the estimator-unconsumed collector above. Unit logic."""

    _MANEUVER = [0.0, 30.0, 0.0]  # ~3 g lateral
    _STATIC = [0.0, 0.0, 0.0]

    def _rules(self, ws: List[Any]) -> List[str]:
        return [w.rule for w in ws]

    def test_apn_maneuvering_no_estimator_emits_info(self) -> None:
        ws = collect_target_maneuver_truth_warnings(
            guidance_backend="apn", target_present=True,
            estimate_target_maneuver=False,
            target_acceleration_ned=self._MANEUVER,
        )
        assert len(ws) == 1
        assert ws[0].rule == _TRUTH_ACCEL_RULE
        assert ws[0].severity == "info"  # ideal analysis is valid; never 422
        assert ws[0].details["reason"] == "ideal_target_maneuver"
        assert ws[0].details["target_maneuver_g"] > 0.0

    def test_apn_with_estimator_silent(self) -> None:
        # Estimator active ⇒ APN augments with the ESTIMATE ⇒ realistic ⇒ silent.
        assert collect_target_maneuver_truth_warnings(
            guidance_backend="apn", target_present=True,
            estimate_target_maneuver=True,
            target_acceleration_ned=self._MANEUVER,
        ) == []

    def test_apn_non_maneuvering_silent(self) -> None:
        # a_T ≈ 0 ⇒ augmentation term ≈ 0 ⇒ truth-vs-estimate moot (Rule #36).
        assert collect_target_maneuver_truth_warnings(
            guidance_backend="apn", target_present=True,
            estimate_target_maneuver=False,
            target_acceleration_ned=self._STATIC,
        ) == []

    def test_pn_does_not_consume_silent(self) -> None:
        # Plain PN has no a_T augmentation term ⇒ no truth-accel cheat.
        assert collect_target_maneuver_truth_warnings(
            guidance_backend="pn", target_present=True,
            estimate_target_maneuver=False,
            target_acceleration_ned=self._MANEUVER,
        ) == []

    def test_zem_law_silent(self) -> None:
        assert collect_target_maneuver_truth_warnings(
            guidance_backend="optimal-pn", target_present=True,
            estimate_target_maneuver=False,
            target_acceleration_ned=self._MANEUVER,
        ) == []

    def test_no_target_or_none_backend_silent(self) -> None:
        assert collect_target_maneuver_truth_warnings(
            guidance_backend="apn", target_present=False,
            estimate_target_maneuver=False,
            target_acceleration_ned=self._MANEUVER,
        ) == []
        assert collect_target_maneuver_truth_warnings(
            guidance_backend=None, target_present=True,
            estimate_target_maneuver=False,
            target_acceleration_ned=self._MANEUVER,
        ) == []

    def test_missing_accel_silent(self) -> None:
        assert collect_target_maneuver_truth_warnings(
            guidance_backend="apn", target_present=True,
            estimate_target_maneuver=False,
            target_acceleration_ned=None,
        ) == []

    def test_nan_accel_does_not_warn(self) -> None:
        # NaN-safe: `not (NaN > 0)` is True ⇒ no warning, no NaN acceptance.
        assert collect_target_maneuver_truth_warnings(
            guidance_backend="apn", target_present=True,
            estimate_target_maneuver=False,
            target_acceleration_ned=[float("nan"), 0.0, 0.0],
        ) == []

    def test_case_insensitive(self) -> None:
        ws = collect_target_maneuver_truth_warnings(
            guidance_backend="APN", target_present=True,
            estimate_target_maneuver=False,
            target_acceleration_ned=self._MANEUVER,
        )
        assert self._rules(ws) == [_TRUTH_ACCEL_RULE]

    def test_determinism(self) -> None:
        kw = dict(guidance_backend="apn", target_present=True,
                  estimate_target_maneuver=False,
                  target_acceleration_ned=self._MANEUVER)
        a = collect_target_maneuver_truth_warnings(**kw)
        b = collect_target_maneuver_truth_warnings(**kw)
        assert [w.model_dump() for w in a] == [w.model_dump() for w in b]


class TestGuidanceTimeConstantCollector:
    """J-R7.CH7.10 — collect_guidance_time_constant_warnings (Zarchan Ch.7
    naming/concept): the PN-side LOS-rate filter acts as the GUIDANCE response
    time constant on a clean (no-noise) signal, not noise smoothing. Unit logic."""

    def _rules(self, ws: List[Any]) -> List[str]:
        return [w.rule for w in ws]

    def test_pn_no_noise_default_cutoff_emits_info(self) -> None:
        ws = collect_guidance_time_constant_warnings(
            guidance_backend="pn", target_present=True,
            seeker_los_noise_present=False,
            los_rate_filter_cutoff_hz=5.0, cutoff_was_default=True,
        )
        assert len(ws) == 1
        assert ws[0].rule == _GUIDANCE_TC_RULE
        assert ws[0].severity == "info"  # realistic lag, never 422
        assert ws[0].details["role"] == "guidance_response_time_constant"
        assert ws[0].details["cutoff_was_default"] is True
        # τ = 1/(2π·5) ≈ 31.8 ms.
        assert 30.0 < ws[0].details["guidance_time_constant_ms"] < 34.0

    def test_apn_no_noise_emits_info(self) -> None:
        ws = collect_guidance_time_constant_warnings(
            guidance_backend="apn", target_present=True,
            seeker_los_noise_present=False,
            los_rate_filter_cutoff_hz=5.0, cutoff_was_default=True,
        )
        assert self._rules(ws) == [_GUIDANCE_TC_RULE]

    def test_explicit_cutoff_still_discloses_but_marks_not_default(self) -> None:
        # The concept muddle (filter-on-clean-signal = pure lag) applies whether
        # the cutoff is the default or operator-chosen; details flag which.
        ws = collect_guidance_time_constant_warnings(
            guidance_backend="pn", target_present=True,
            seeker_los_noise_present=False,
            los_rate_filter_cutoff_hz=3.0, cutoff_was_default=False,
        )
        assert self._rules(ws) == [_GUIDANCE_TC_RULE]
        assert ws[0].details["cutoff_was_default"] is False

    def test_with_seeker_noise_silent(self) -> None:
        # The β filter (SeekerLosModel) owns the noise role upstream; the PN-side
        # cutoff is BYPASSED (guidance.cpp branch A) ⇒ nothing to disclose here.
        assert collect_guidance_time_constant_warnings(
            guidance_backend="pn", target_present=True,
            seeker_los_noise_present=True,
            los_rate_filter_cutoff_hz=5.0, cutoff_was_default=True,
        ) == []

    def test_zero_cutoff_silent(self) -> None:
        # Explicit zero-lag escape hatch ⇒ no PN-side filter ⇒ nothing to say.
        assert collect_guidance_time_constant_warnings(
            guidance_backend="pn", target_present=True,
            seeker_los_noise_present=False,
            los_rate_filter_cutoff_hz=0.0, cutoff_was_default=False,
        ) == []

    def test_nan_cutoff_silent(self) -> None:
        # NaN-safe: `not (NaN > 0)` is True ⇒ no warning, no NaN acceptance.
        assert collect_guidance_time_constant_warnings(
            guidance_backend="pn", target_present=True,
            seeker_los_noise_present=False,
            los_rate_filter_cutoff_hz=float("nan"), cutoff_was_default=True,
        ) == []

    def test_zem_law_silent(self) -> None:
        # optimal-pn computes its command from ZEM, not the PN-side filtered
        # LOS rate ⇒ the cutoff is moot.
        assert collect_guidance_time_constant_warnings(
            guidance_backend="optimal-pn", target_present=True,
            seeker_los_noise_present=False,
            los_rate_filter_cutoff_hz=5.0, cutoff_was_default=True,
        ) == []

    def test_no_target_or_none_backend_silent(self) -> None:
        assert collect_guidance_time_constant_warnings(
            guidance_backend="pn", target_present=False,
            seeker_los_noise_present=False,
            los_rate_filter_cutoff_hz=5.0, cutoff_was_default=True,
        ) == []
        assert collect_guidance_time_constant_warnings(
            guidance_backend=None, target_present=True,
            seeker_los_noise_present=False,
            los_rate_filter_cutoff_hz=5.0, cutoff_was_default=True,
        ) == []

    def test_case_insensitive(self) -> None:
        ws = collect_guidance_time_constant_warnings(
            guidance_backend="APN", target_present=True,
            seeker_los_noise_present=False,
            los_rate_filter_cutoff_hz=5.0, cutoff_was_default=True,
        )
        assert self._rules(ws) == [_GUIDANCE_TC_RULE]

    def test_determinism(self) -> None:
        kw = dict(guidance_backend="pn", target_present=True,
                  seeker_los_noise_present=False,
                  los_rate_filter_cutoff_hz=5.0, cutoff_was_default=True)
        a = collect_guidance_time_constant_warnings(**kw)
        b = collect_guidance_time_constant_warnings(**kw)
        assert [w.model_dump() for w in a] == [w.model_dump() for w in b]


class TestWireLevel:
    def test_pn_target_no_noise_ships_ideal_info(self, client: TestClient) -> None:
        r = client.post("/api/runs", json=_payload())
        assert r.status_code == 200, r.text
        assert _IDEAL_RULE in _rules(r.json())

    def test_pn_target_with_noise_no_ideal_warning(self, client: TestClient) -> None:
        r = client.post(
            "/api/runs",
            json=_payload(seeker_los_noise=dict(_SEEKER_LOS_NOISE)),
        )
        assert r.status_code == 200, r.text
        assert _IDEAL_RULE not in _rules(r.json())

    def test_pn_no_target_no_ideal_warning(self, client: TestClient) -> None:
        # Idle PN (no target) — the ideal-LOS advisory must NOT fire here;
        # the guidance-no-target warning covers the idle case instead.
        r = client.post("/api/runs", json=_payload(target_pose=None))
        assert r.status_code == 200, r.text
        assert _IDEAL_RULE not in _rules(r.json())

    def test_optimal_pn_with_noise_ships_no_effect_warn(
        self, client: TestClient
    ) -> None:
        r = client.post(
            "/api/runs",
            json=_payload(
                guidance_backend="optimal-pn",
                seeker_los_noise=dict(_SEEKER_LOS_NOISE),
            ),
        )
        assert r.status_code == 200, r.text
        rules = _rules(r.json())
        assert _NOEFFECT_RULE in rules
        assert _IDEAL_RULE not in rules

    def test_ballistic_never_warns(self, client: TestClient) -> None:
        r = client.post(
            "/api/runs",
            json=_payload(
                guidance_backend="ballistic",
                seeker_los_noise=dict(_SEEKER_LOS_NOISE),
            ),
        )
        assert r.status_code == 200, r.text
        rules = _rules(r.json())
        assert _IDEAL_RULE not in rules
        assert _NOEFFECT_RULE not in rules

    def test_strict_mode_does_not_block_info(self, client: TestClient) -> None:
        # info/warn never escalate to 422 — only severity='error' does.
        r = client.post("/api/runs", json=_payload(strict_physics_check=True))
        assert r.status_code == 200, r.text
        assert _IDEAL_RULE in _rules(r.json())

    def test_pn_noise_explicit_beta_zero_ships_error_warn(
        self, client: TestClient
    ) -> None:
        # EXPLICIT β=0 + noise: sandbox ships the error-severity advisory but
        # the run still proceeds (R7.34 — error escalates only under strict).
        noise = {"angle_noise_sigma_mrad": 1.5, "filter_beta": 0.0}
        r = client.post("/api/runs", json=_payload(seeker_los_noise=noise))
        assert r.status_code == 200, r.text
        body = r.json()
        rules = _rules(body)
        assert _UNFILTERED_RULE in rules
        # The advisory is error-severity (cert pipelines block it).
        sev = {w["rule"]: w["severity"] for w in body.get("warnings", [])}
        assert sev[_UNFILTERED_RULE] == "error"
        # White noise IS configured, so the ideal-LOS advisory must NOT fire.
        assert _IDEAL_RULE not in rules

    def test_pn_noise_explicit_beta_zero_strict_rejects(
        self, client: TestClient
    ) -> None:
        # J-R7.CH7.2 — under strict_physics_check the error-severity advisory
        # escalates to HTTP 422 (a cert pipeline rejects a noisy seeker with
        # smoothing explicitly disabled).
        noise = {"angle_noise_sigma_mrad": 1.5, "filter_beta": 0.0}
        r = client.post(
            "/api/runs",
            json=_payload(seeker_los_noise=noise, strict_physics_check=True),
        )
        assert r.status_code == 422, r.text

    def test_pn_noise_omitted_beta_smart_default_no_warn(
        self, client: TestClient
    ) -> None:
        # The footgun fix: noise authored but β OMITTED ⇒ smart default 0.8 ⇒
        # smoothed ⇒ NO unfiltered advisory, and strict mode accepts it.
        noise = {"angle_noise_sigma_mrad": 1.5}  # no filter_beta
        r = client.post(
            "/api/runs",
            json=_payload(seeker_los_noise=noise, strict_physics_check=True),
        )
        assert r.status_code == 200, r.text
        assert _UNFILTERED_RULE not in _rules(r.json())

    def test_pn_noise_with_beta_no_unfiltered_warn(
        self, client: TestClient
    ) -> None:
        r = client.post(
            "/api/runs",
            json=_payload(seeker_los_noise=dict(_SEEKER_LOS_NOISE)),  # β = 0.8
        )
        assert r.status_code == 200, r.text
        assert _UNFILTERED_RULE not in _rules(r.json())

    # ── J-R7.CH7.9 — APN truth-target-accel disclosure ──────────────────────
    def test_apn_maneuvering_no_estimator_ships_truth_accel_info(
        self, client: TestClient
    ) -> None:
        # APN + maneuvering target + no estimator ⇒ APN compensates with the
        # TRUTH maneuver ⇒ info disclosure (the optimistic-miss caveat).
        r = client.post(
            "/api/runs",
            json=_payload(
                guidance_backend="apn",
                target_pose=dict(_TARGET_POSE_MANEUVER),
            ),
        )
        assert r.status_code == 200, r.text
        assert _TRUTH_ACCEL_RULE in _rules(r.json())

    def test_apn_maneuvering_with_estimator_no_truth_accel(
        self, client: TestClient
    ) -> None:
        # Enable the three-state estimator ⇒ APN augments with the ESTIMATE ⇒
        # the truth-accel disclosure must NOT fire.
        noise = dict(_SEEKER_LOS_NOISE)
        noise["estimate_target_maneuver"] = True
        r = client.post(
            "/api/runs",
            json=_payload(
                guidance_backend="apn",
                target_pose=dict(_TARGET_POSE_MANEUVER),
                seeker_los_noise=noise,
            ),
        )
        assert r.status_code == 200, r.text
        assert _TRUTH_ACCEL_RULE not in _rules(r.json())

    def test_apn_non_maneuvering_no_truth_accel(self, client: TestClient) -> None:
        # Non-maneuvering target (the default _TARGET_POSE has no accel) ⇒ the
        # augmentation term is ~0 ⇒ no truth-accel caveat (Rule #36).
        r = client.post(
            "/api/runs",
            json=_payload(guidance_backend="apn"),  # _TARGET_POSE: no acceleration
        )
        assert r.status_code == 200, r.text
        assert _TRUTH_ACCEL_RULE not in _rules(r.json())

    def test_pn_maneuvering_no_truth_accel(self, client: TestClient) -> None:
        # Plain PN has no a_T augmentation term ⇒ no truth-accel disclosure even
        # against a maneuvering target.
        r = client.post(
            "/api/runs",
            json=_payload(
                guidance_backend="pn",
                target_pose=dict(_TARGET_POSE_MANEUVER),
            ),
        )
        assert r.status_code == 200, r.text
        assert _TRUTH_ACCEL_RULE not in _rules(r.json())

    def test_apn_truth_accel_strict_does_not_block(self, client: TestClient) -> None:
        # info severity never escalates to 422 (ideal analysis is a valid mode).
        r = client.post(
            "/api/runs",
            json=_payload(
                guidance_backend="apn",
                target_pose=dict(_TARGET_POSE_MANEUVER),
                strict_physics_check=True,
            ),
        )
        assert r.status_code == 200, r.text
        assert _TRUTH_ACCEL_RULE in _rules(r.json())

    # ── J-R7.CH7.10 — guidance-time-constant (LOS-filter dual role) ──────────
    def test_pn_no_noise_ships_guidance_time_constant_info(
        self, client: TestClient
    ) -> None:
        # Default PN run (no seeker noise, default 5 Hz cutoff) ⇒ the PN-side
        # filter acts as the guidance time constant on the clean LOS rate.
        r = client.post("/api/runs", json=_payload())
        assert r.status_code == 200, r.text
        assert _GUIDANCE_TC_RULE in _rules(r.json())

    def test_pn_with_noise_no_guidance_time_constant(
        self, client: TestClient
    ) -> None:
        # Seeker noise present ⇒ the β filter owns the noise role upstream; the
        # PN-side cutoff is bypassed ⇒ the dual-role disclosure must NOT fire.
        r = client.post(
            "/api/runs",
            json=_payload(seeker_los_noise=dict(_SEEKER_LOS_NOISE)),
        )
        assert r.status_code == 200, r.text
        assert _GUIDANCE_TC_RULE not in _rules(r.json())

    def test_optimal_pn_no_guidance_time_constant(self, client: TestClient) -> None:
        # ZEM law does not consume the PN-side filtered LOS rate ⇒ cutoff moot.
        r = client.post(
            "/api/runs", json=_payload(guidance_backend="optimal-pn"),
        )
        assert r.status_code == 200, r.text
        assert _GUIDANCE_TC_RULE not in _rules(r.json())

    def test_pn_explicit_zero_cutoff_no_guidance_time_constant(
        self, client: TestClient
    ) -> None:
        # Explicit zero-lag escape hatch ⇒ no PN-side filter ⇒ no disclosure.
        r = client.post(
            "/api/runs",
            json=_payload(guidance_params={"los_rate_filter_cutoff_hz": 0.0}),
        )
        assert r.status_code == 200, r.text
        assert _GUIDANCE_TC_RULE not in _rules(r.json())

    def test_guidance_time_constant_strict_does_not_block(
        self, client: TestClient
    ) -> None:
        # info severity never escalates to 422 (realistic lag is a valid mode).
        r = client.post(
            "/api/runs", json=_payload(strict_physics_check=True),
        )
        assert r.status_code == 200, r.text
        assert _GUIDANCE_TC_RULE in _rules(r.json())
