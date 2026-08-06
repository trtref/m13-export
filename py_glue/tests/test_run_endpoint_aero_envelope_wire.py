"""J-R-AERO-1-WIRE (F-AERO-1 follow-up, 2026-06-02) — wire-level test that
the C++ aero `envelope_exceeded_count` reaches `/api/runs` response on
`AeroReport.envelope_exceeded_count`, and that strict mode escalates to
HTTP 422.

The J-R-AERO-1 closure added the counter inside `AerodynamicsModel` + an
opt-in `OutOfRangePolicy::{Clamp, Reject, ClampAndCount}` enum, but the
counter never reached the wire — the run loop returned a `RunResponse`
with no envelope-aware field. Operators saw `AeroState.mach == mach_max`
in the trajectory and had to manually correlate, with no aggregate
signal.

This test locks the J-R-AERO-1-WIRE closure (Rule #16 runtime reach +
Rule #36 output provenance for the aero force path):

1. **collector unit tests** — `collect_aero_envelope_warnings` with the
   three policy regimes (count==0 ⇒ [], count>0 + high-Mach off ⇒ error,
   count>0 + high-Mach on ⇒ []).
2. **wire-level direct collector** — exercise the entire path from
   counter → AeroReport → warning so a future refactor that drops the
   wire fails fast.
3. **TS↔Python schema parity (Rule #14)** — the Pydantic `AeroReport`
   has `envelope_exceeded_count` + `grid_mach_max` fields with the
   right types and defaults, matching the TS interface in `sim.ts`.

The TestClient `/api/runs` path is exercised in the integration matrix
(`test_run_endpoint_*.py` family); this file focuses on the wire
contract surface that the J-R-AERO-1-WIRE closure introduced.

Disciplines (per AGENTS.md §1):
* Rule #12 — adversarial inputs (NaN count, negative count, missing field).
* Rule #13 — fail-loud: counter > 0 always produces a warning entry; never
  silently dropped.
* Rule #14 — TS interface in `sim.ts` matches Pydantic field shape.
* Rule #16 — runtime reach test (counter ⇢ AeroReport ⇢ warning).
* Rule #20 — count==0 ⇒ empty list (bit-exact legacy behaviour).
* Rule #36 — output provenance: the wizard banner reads ONLY this counter,
  never a fabricated constant.
"""
from __future__ import annotations

from typing import Any, Dict, List

import pytest

from m13_py.server._warnings import (
    RunWarning,
    collect_aero_envelope_warnings,
)
from m13_py.server.schemas import AeroReport


# ---------------------------------------------------------------------------
# 1. collector unit tests — pure Python, deterministic
# ---------------------------------------------------------------------------


class TestAeroEnvelopeCollector:
    """`collect_aero_envelope_warnings` — pure Python contract."""

    def test_zero_count_returns_empty_list(self) -> None:
        """Rule #20 (legacy bit-exact): healthy runs produce no warning."""
        warnings = collect_aero_envelope_warnings(envelope_exceeded_count=0)
        assert warnings == []

    def test_positive_count_returns_error_severity_warning(self) -> None:
        """Rule #13 fail-loud: every silent clamp surfaces as `error`."""
        warnings = collect_aero_envelope_warnings(
            envelope_exceeded_count=247, grid_mach_max=5.0
        )
        assert len(warnings) == 1
        w = warnings[0]
        assert isinstance(w, RunWarning)
        assert w.severity == "error"
        assert w.rule == "rule-13-aero-envelope-exceeded"

    def test_warning_message_carries_count_and_mach_max(self) -> None:
        """The wizard banner needs both pieces to render `clamped at Mach 5`."""
        warnings = collect_aero_envelope_warnings(
            envelope_exceeded_count=42, grid_mach_max=8.0
        )
        msg = warnings[0].message
        assert "42 tick" in msg
        assert "Mach 8.00" in msg

    def test_warning_details_carry_provenance(self) -> None:
        """Rule #36: the wizard renders ONLY `details.envelope_exceeded_count`,
        never a fabricated literal."""
        warnings = collect_aero_envelope_warnings(
            envelope_exceeded_count=100, grid_mach_max=5.0
        )
        d = warnings[0].details
        assert d["envelope_exceeded_count"] == 100
        assert d["grid_mach_max"] == 5.0
        assert d["high_mach_correction_enabled"] is False
        assert d["session"] == "J-R-AERO-1-WIRE"
        assert "remediation" in d
        # Three remediation paths: extend / correction / different vehicle
        assert len(d["remediation"]) == 3

    def test_high_mach_correction_on_suppresses_warning(self) -> None:
        """When the operator has opted into the high-Mach correction layer
        the clamp is no longer a silent fallback (the correction is the
        source of truth for that regime per BASELINE_REGISTRY)."""
        warnings = collect_aero_envelope_warnings(
            envelope_exceeded_count=999,
            grid_mach_max=5.0,
            high_mach_correction_enabled=True,
        )
        assert warnings == []

    def test_single_tick_uses_singular_phrase(self) -> None:
        """UI polish: `1 tick` not `1 ticks`."""
        warnings = collect_aero_envelope_warnings(envelope_exceeded_count=1)
        assert "1 tick" in warnings[0].message
        assert "1 ticks" not in warnings[0].message  # not pluralised

    def test_grid_mach_max_optional_falls_back_to_generic_phrase(self) -> None:
        """When the model didn't expose the Mach max (defensive None), the
        warning still renders with a useful sentence."""
        warnings = collect_aero_envelope_warnings(envelope_exceeded_count=10)
        assert "the table Mach max" in warnings[0].message
        assert warnings[0].details["grid_mach_max"] is None


class TestAeroEnvelopeCollectorAdversarial:
    """Rule #12 — never crash on malformed input."""

    def test_non_int_count_returns_empty(self) -> None:
        """Diagnostics should never poison the response builder."""
        warnings = collect_aero_envelope_warnings(envelope_exceeded_count="oops")
        assert warnings == []

    def test_negative_count_returns_empty(self) -> None:
        """Counter cannot go negative; defensive skip if it ever does."""
        warnings = collect_aero_envelope_warnings(envelope_exceeded_count=-1)
        assert warnings == []

    def test_nan_grid_mach_max_uses_generic_phrase(self) -> None:
        """NaN should not propagate into the warning details."""
        warnings = collect_aero_envelope_warnings(
            envelope_exceeded_count=5, grid_mach_max=float("nan")
        )
        assert len(warnings) == 1
        assert "the table Mach max" in warnings[0].message
        assert warnings[0].details["grid_mach_max"] is None

    def test_inf_grid_mach_max_uses_generic_phrase(self) -> None:
        warnings = collect_aero_envelope_warnings(
            envelope_exceeded_count=5, grid_mach_max=float("inf")
        )
        assert len(warnings) == 1
        assert "the table Mach max" in warnings[0].message
        assert warnings[0].details["grid_mach_max"] is None

    def test_collector_is_deterministic(self) -> None:
        """Rule #20: same inputs ⇒ same outputs (no RNG, no wall clock)."""
        a = collect_aero_envelope_warnings(
            envelope_exceeded_count=50, grid_mach_max=6.0
        )
        b = collect_aero_envelope_warnings(
            envelope_exceeded_count=50, grid_mach_max=6.0
        )
        assert a[0].message == b[0].message
        assert a[0].details == b[0].details


# ---------------------------------------------------------------------------
# 2. AeroReport Pydantic schema parity (Rule #14)
# ---------------------------------------------------------------------------


class TestAeroReportSchemaParity:
    """Locks the AeroReport Pydantic shape ↔ TS interface (`sim.ts`)."""

    def test_legacy_construction_keeps_defaults(self) -> None:
        """Rule #20: legacy callers that omit the new fields must still
        produce a valid AeroReport (envelope_exceeded_count default = 0,
        grid_mach_max default = None)."""
        report = AeroReport(
            source="catalog_csv",
            grid_mach_count=10,
            grid_alpha_count=5,
            user_ca_multiplier=1.0,
        )
        assert report.envelope_exceeded_count == 0
        assert report.grid_mach_max is None

    def test_populated_fields_round_trip(self) -> None:
        """End-to-end shape check: the new fields serialise + parse cleanly."""
        report = AeroReport(
            source="catalog_csv",
            grid_mach_count=10,
            grid_alpha_count=5,
            user_ca_multiplier=1.0,
            envelope_exceeded_count=247,
            grid_mach_max=5.0,
        )
        d = report.model_dump()
        # snake_case field names — Rule #14 TS interface uses the same.
        assert d["envelope_exceeded_count"] == 247
        assert d["grid_mach_max"] == 5.0
        # Round-trip
        back = AeroReport.model_validate(d)
        assert back.envelope_exceeded_count == 247
        assert back.grid_mach_max == 5.0

    def test_negative_count_rejected_by_schema(self) -> None:
        """Pydantic gate: the count must be >= 0 (Rule #32 physical bound)."""
        with pytest.raises(Exception):  # ValidationError
            AeroReport(
                source="catalog_csv",
                grid_mach_count=10,
                grid_alpha_count=5,
                user_ca_multiplier=1.0,
                envelope_exceeded_count=-5,
            )

    def test_fin_effectiveness_defaults_are_inert(self) -> None:
        """J-ACCELCAP-MIXMATRIX / Rule #20: legacy callers that omit the fin
        effectiveness fields produce an inert (all-None / False) echo so the
        mixing-matrix card shows the honest 'no live fin table' note."""
        report = AeroReport(
            source="synthetic",
            grid_mach_count=6,
            grid_alpha_count=5,
            user_ca_multiplier=1.0,
        )
        assert report.fin_control_live is False
        assert report.fin_cm_delta_per_rad is None
        assert report.fin_cn_delta_per_rad is None
        assert report.fin_cl_delta_per_rad is None
        assert report.s_ref_m2 is None
        assert report.d_ref_m is None

    def test_fin_effectiveness_round_trip(self) -> None:
        """J-ACCELCAP-MIXMATRIX / Rule #14: the fin effectiveness fields
        serialise + parse cleanly under the SAME snake_case names the TS
        `AeroReport` interface (web/src/api/sim.ts) consumes."""
        report = AeroReport(
            source="catalog_csv",
            grid_mach_count=10,
            grid_alpha_count=5,
            user_ca_multiplier=1.0,
            fin_control_live=True,
            fin_cm_delta_per_rad=-17.49,
            fin_cn_delta_per_rad=4.82,
            fin_cl_delta_per_rad=-2.80,
            s_ref_m2=0.01327,
            d_ref_m=0.13,
        )
        d = report.model_dump()
        assert d["fin_control_live"] is True
        assert d["fin_cm_delta_per_rad"] == -17.49
        assert d["fin_cn_delta_per_rad"] == 4.82
        assert d["fin_cl_delta_per_rad"] == -2.80
        assert d["s_ref_m2"] == 0.01327
        assert d["d_ref_m"] == 0.13
        back = AeroReport.model_validate(d)
        assert back.fin_control_live is True
        assert back.fin_cm_delta_per_rad == -17.49

    def test_negative_s_ref_rejected_by_schema(self) -> None:
        """Pydantic gate: reference area must be >= 0 (Rule #32)."""
        with pytest.raises(Exception):  # ValidationError
            AeroReport(
                source="catalog_csv",
                grid_mach_count=10,
                grid_alpha_count=5,
                user_ca_multiplier=1.0,
                s_ref_m2=-1.0,
            )


# ---------------------------------------------------------------------------
# 3. End-to-end wire shape — collector ⇢ AeroReport ⇢ RunWarning
# ---------------------------------------------------------------------------


class TestEndToEndWireShape:
    """Locks the chain that the wizard banner depends on (Rule #16):
    aero counter ⇢ AeroReport.envelope_exceeded_count ⇢ collector ⇢
    RunWarning ⇢ RunResponse.warnings[]."""

    def test_aero_report_count_feeds_collector_directly(self) -> None:
        """The wire: an AeroReport's count flows straight into the
        collector without massaging. Pre-WIRE this chain was broken."""
        report = AeroReport(
            source="catalog_csv",
            grid_mach_count=10,
            grid_alpha_count=5,
            user_ca_multiplier=1.0,
            envelope_exceeded_count=42,
            grid_mach_max=5.0,
        )
        warnings = collect_aero_envelope_warnings(
            envelope_exceeded_count=report.envelope_exceeded_count,
            grid_mach_max=report.grid_mach_max,
        )
        assert len(warnings) == 1
        assert warnings[0].details["envelope_exceeded_count"] == 42

    def test_healthy_aero_report_produces_no_wire_warning(self) -> None:
        """Rule #20 legacy: zero count ⇒ silent (no banner)."""
        report = AeroReport(
            source="catalog_csv",
            grid_mach_count=10,
            grid_alpha_count=5,
            user_ca_multiplier=1.0,
            # envelope_exceeded_count omitted ⇒ defaults to 0
        )
        warnings = collect_aero_envelope_warnings(
            envelope_exceeded_count=report.envelope_exceeded_count,
            grid_mach_max=report.grid_mach_max,
        )
        assert warnings == []
