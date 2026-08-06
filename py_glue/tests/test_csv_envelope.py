# SPDX-License-Identifier: Apache-2.0
"""J-R-CSV-ENV (2026-06-03) — Rule #32 + Rule #13 + Rule #14 closure.

End-to-end test suite for the CSV envelope guards added to the Python
catalog loaders (``rockets._load_thrust_curve``,
``presets._load_aero_coeffs_csv``,
``presets._load_fin_deflection_coeffs_csv``).

Three families of guards are validated:

  1. **Imperial-unit rejection** at the header parse stage
     (``_csv_envelope.detect_imperial_units``). The Mars-Climate-Orbiter
     class — a unit-name typo (``lbf`` instead of ``N``) silently
     reinterpreted as the SI value — never reaches downstream code.

  2. **Per-cell isfinite** — NaN / +Inf / -Inf rejected at the row read.

  3. **Per-cell physical envelope** — values outside the documented
     envelope (Mach > 25, time < 0, thrust > 50 MN, ...) rejected at
     the same gate. Catches the live ``Mach=111`` typo in
     a legacy roll-aero catalog table
     (the inaugural bug closed by this session).

  4. **Comment-aware header detection** — multi-line ``#`` comments
     before the data header are tolerated (preserved behaviour for the
     ``*_lite`` catalog rockets) WITHOUT swallowing real data errors
     that the legacy ``except: continue`` masked.

  5. **Catalog sweep** — every committed rocket CSV still loads cleanly
     after the new gates (no false positives from the envelope tightening).
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

# Make the server package importable without a full install.
ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "py_glue"))

from m13_py.server import _csv_envelope  # noqa: E402
from m13_py.server.presets import (  # noqa: E402
    _load_aero_coeffs_csv,
    _load_fin_deflection_coeffs_csv,
)
from m13_py.server.rockets import _load_thrust_curve  # noqa: E402


CATALOG_ROOT = ROOT / "web" / "public" / "data" / "rocket_models"


# ---------------------------------------------------------------------------
# 1. Per-cell envelope validators — basic acceptance + rejection.
# ---------------------------------------------------------------------------


class TestRequireFiniteInRange:
    """Direct unit tests for the central ``require_finite_in_range`` helper."""

    def test_accepts_value_in_range(self):
        out = _csv_envelope.require_finite_in_range(
            "Mach", 2.5, "fake.csv", 1, 0.0, 25.0
        )
        assert out == 2.5

    def test_accepts_value_at_lower_bound(self):
        assert _csv_envelope.require_finite_in_range(
            "Mach", 0.0, "fake.csv", 1, 0.0, 25.0
        ) == 0.0

    def test_accepts_value_at_upper_bound(self):
        assert _csv_envelope.require_finite_in_range(
            "Mach", 25.0, "fake.csv", 1, 0.0, 25.0
        ) == 25.0

    def test_rejects_nan(self):
        with pytest.raises(ValueError, match="non-finite"):
            _csv_envelope.require_finite_in_range(
                "Mach", math.nan, "fake.csv", 1, 0.0, 25.0
            )

    def test_rejects_positive_infinity(self):
        with pytest.raises(ValueError, match="non-finite"):
            _csv_envelope.require_finite_in_range(
                "Mach", math.inf, "fake.csv", 1, 0.0, 25.0
            )

    def test_rejects_negative_infinity(self):
        with pytest.raises(ValueError, match="non-finite"):
            _csv_envelope.require_finite_in_range(
                "Mach", -math.inf, "fake.csv", 1, 0.0, 25.0
            )

    def test_rejects_below_lower_bound(self):
        with pytest.raises(ValueError, match="out of envelope"):
            _csv_envelope.require_finite_in_range(
                "Mach", -0.001, "fake.csv", 1, 0.0, 25.0
            )

    def test_rejects_above_upper_bound(self):
        with pytest.raises(ValueError, match="out of envelope"):
            _csv_envelope.require_finite_in_range(
                "Mach", 25.001, "fake.csv", 1, 0.0, 25.0
            )

    def test_error_message_locates_offence(self):
        """Diagnostic must name the path + line + field + envelope so the
        operator can find + fix the source row without searching."""
        with pytest.raises(ValueError) as exc_info:
            _csv_envelope.require_finite_in_range(
                "Mach", 111.0, "rocket.csv", 311, 0.0, 25.0
            )
        msg = str(exc_info.value)
        assert "rocket.csv" in msg
        assert "311" in msg
        assert "Mach=111" in msg
        assert "[0.0, 25.0]" in msg


# ---------------------------------------------------------------------------
# 2. Imperial-unit rejection — the Mars-Climate-Orbiter gate.
# ---------------------------------------------------------------------------


class TestImperialUnitDetection:
    """``detect_imperial_units`` rejects ``lbf`` / ``psi`` / ``slug`` / ...
    BEFORE any row parsing. SI is the only accepted unit family."""

    def test_accepts_pure_si_header(self):
        # Mainstream SI labels — no rejection.
        _csv_envelope.detect_imperial_units(
            ["Time [s]", "Thrust (N)", "mdot (kg/s)"], "test.csv"
        )

    def test_accepts_canonical_jihad_headers(self):
        # The exact spelling used across the 38-rocket catalog.
        _csv_envelope.detect_imperial_units(
            ["Mach", "alpha_deg", "Cd", "Cn", "Cm"], "test.csv"
        )
        _csv_envelope.detect_imperial_units(
            ["t_s", "thrust_n", "mdot_kg_s"], "test.csv"
        )

    def test_rejects_lbf(self):
        with pytest.raises(ValueError, match="lbf"):
            _csv_envelope.detect_imperial_units(
                ["Time [s]", "Thrust (lbf)", "mdot (kg/s)"], "test.csv"
            )

    def test_rejects_psi(self):
        with pytest.raises(ValueError, match="psi"):
            _csv_envelope.detect_imperial_units(
                ["altitude_m", "pressure_psi"], "test.csv"
            )

    def test_rejects_slug(self):
        with pytest.raises(ValueError, match="slug"):
            _csv_envelope.detect_imperial_units(
                ["time_s", "mass_slug"], "test.csv"
            )

    def test_rejects_fps(self):
        with pytest.raises(ValueError, match="fps"):
            _csv_envelope.detect_imperial_units(
                ["time_s", "velocity_fps"], "test.csv"
            )

    def test_rejects_mph(self):
        with pytest.raises(ValueError, match="mph"):
            _csv_envelope.detect_imperial_units(
                ["time_s", "speed_mph"], "test.csv"
            )

    def test_case_insensitive(self):
        with pytest.raises(ValueError, match="lbf"):
            _csv_envelope.detect_imperial_units(
                ["time_s", "Thrust (LBF)"], "test.csv"
            )
        with pytest.raises(ValueError, match="lbf"):
            _csv_envelope.detect_imperial_units(
                ["time_s", "Thrust (Lbf)"], "test.csv"
            )

    def test_bracketed_lb_pure(self):
        """Bare ``lb`` is ambiguous (could be inside a real SI word) so we
        only match ``(lb)`` / ``[lb]`` — explicit Imperial bracketing."""
        with pytest.raises(ValueError, match=r"\(lb\)"):
            _csv_envelope.detect_imperial_units(
                ["time_s", "mass(lb)"], "test.csv"
            )

    def test_does_not_match_inside_si_words(self):
        # `alpha` contains `lp` but no bare `lbs`. `thrust` contains no
        # tokens. `wallthickness` is not `in`. None of these should fire.
        _csv_envelope.detect_imperial_units(
            ["alpha_deg", "thrust_n", "wallthickness_mm"], "test.csv"
        )


# ---------------------------------------------------------------------------
# 3. Per-quantity wrappers — sample of each.
# ---------------------------------------------------------------------------


class TestPerQuantityWrappers:
    """Spot-check each domain-specific wrapper has the right envelope."""

    def test_mach_envelope(self):
        assert _csv_envelope.require_mach(15.0, "f.csv", 1) == 15.0
        with pytest.raises(ValueError, match=r"\[0\.0, 25\.0\]"):
            _csv_envelope.require_mach(111.0, "f.csv", 311)  # the live bug

    def test_alpha_envelope_post_stall_ok(self):
        # Up to ±180° to allow tumbling / post-stall.
        _csv_envelope.require_alpha_deg(135.0, "f.csv", 1)
        _csv_envelope.require_alpha_deg(-24.0, "f.csv", 1)
        with pytest.raises(ValueError):
            _csv_envelope.require_alpha_deg(200.0, "f.csv", 1)

    def test_thrust_envelope_saturn_v_class(self):
        # Saturn V Stage 1 ≈ 33.4 MN. Envelope ceiling 50 MN.
        _csv_envelope.require_thrust_n(33.4e6, "f.csv", 1)
        with pytest.raises(ValueError, match="out of envelope"):
            _csv_envelope.require_thrust_n(60.0e6, "f.csv", 1)

    def test_mdot_envelope_saturn_v_class(self):
        # Saturn V Stage 1 mdot ≈ 12,800 kg/s.
        _csv_envelope.require_mdot_kg_s(12_800, "f.csv", 1)
        with pytest.raises(ValueError):
            _csv_envelope.require_mdot_kg_s(25_000, "f.csv", 1)

    def test_time_envelope_long_burn(self):
        # Long-burn cruise stages can run for tens of minutes.
        _csv_envelope.require_time_s(1500.0, "f.csv", 1)
        with pytest.raises(ValueError):
            _csv_envelope.require_time_s(-0.001, "f.csv", 1)
        with pytest.raises(ValueError):
            _csv_envelope.require_time_s(7200.0, "f.csv", 1)

    def test_deflection_envelope(self):
        # Up to ±45° actuator hard-stop.
        _csv_envelope.require_deflection_deg("delta_deg", 30.0, "f.csv", 1)
        with pytest.raises(ValueError):
            _csv_envelope.require_deflection_deg("delta_deg", 90.0, "f.csv", 1)


# ---------------------------------------------------------------------------
# 4. _load_thrust_curve — end-to-end through the loader.
# ---------------------------------------------------------------------------


def _write_csv(tmp_path: Path, name: str, lines: list[str]) -> Path:
    p = tmp_path / name
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


class TestLoadThrustCurveGates:
    """End-to-end: every guard fires through the public loader API."""

    def test_accepts_valid_thrust_curve(self, tmp_path):
        p = _write_csv(tmp_path, "tc.csv", [
            "t_s,thrust_n,mdot_kg_s",
            "0.0,1000.0,0.5",
            "1.0,2000.0,1.0",
            "2.0,500.0,0.3",
        ])
        pts, burn_t, peak, imp = _load_thrust_curve(p)
        assert len(pts) == 3
        assert peak == pytest.approx(2000.0)

    def test_tolerates_multi_line_comment_header(self, tmp_path):
        """The `*_lite` catalog rockets carry 3 `#` comment lines before
        the data header. The legacy `except: continue` swallowed both the
        comments and real data errors — the new comment-aware path keeps
        the tolerance + fail-loud on data errors."""
        p = _write_csv(tmp_path, "tc.csv", [
            "# Generated by tools/migrate_fleet_to_rockets.py",
            "# Fleet rocket: example_lite, burn=8.00s, Isp=235s",
            "# Method: F = m_p·Isp·g0 / t_burn",
            "t_s,thrust_n,mdot_kg_s",
            "0.0,1000.0,0.5",
            "1.0,2000.0,1.0",
        ])
        pts, _, peak, _ = _load_thrust_curve(p)
        assert len(pts) == 2

    def test_rejects_imperial_unit_header(self, tmp_path):
        p = _write_csv(tmp_path, "tc.csv", [
            "Time [s],Thrust (lbf),mdot (kg/s)",
            "0.0,1000.0,0.5",
        ])
        with pytest.raises(ValueError, match="Imperial-unit"):
            _load_thrust_curve(p)

    def test_rejects_nan_thrust(self, tmp_path):
        p = _write_csv(tmp_path, "tc.csv", [
            "t_s,thrust_n,mdot_kg_s",
            "0.0,1000.0,0.5",
            "1.0,nan,1.0",
        ])
        with pytest.raises(ValueError, match="non-finite"):
            _load_thrust_curve(p)

    def test_rejects_negative_time(self, tmp_path):
        p = _write_csv(tmp_path, "tc.csv", [
            "t_s,thrust_n,mdot_kg_s",
            "0.0,1000.0,0.5",
            "-1.0,2000.0,1.0",
        ])
        with pytest.raises(ValueError, match="time_s"):
            _load_thrust_curve(p)

    def test_rejects_over_envelope_thrust(self, tmp_path):
        """The Saturn V Stage 1 peak (33.4 MN) is fine; 100 MN is not."""
        p = _write_csv(tmp_path, "tc.csv", [
            "t_s,thrust_n,mdot_kg_s",
            "0.0,100e6,500",
        ])
        with pytest.raises(ValueError, match=r"thrust_N.*out of envelope"):
            _load_thrust_curve(p)

    def test_rejects_non_numeric_row_loud(self, tmp_path):
        """The legacy `except: continue` silently dropped non-numeric rows.
        The new path raises so corrupt source files surface immediately."""
        p = _write_csv(tmp_path, "tc.csv", [
            "t_s,thrust_n,mdot_kg_s",
            "0.0,1000.0,0.5",
            "1.0,xyz,1.0",
        ])
        with pytest.raises(ValueError, match="non-numeric"):
            _load_thrust_curve(p)


# ---------------------------------------------------------------------------
# 5. _load_aero_coeffs_csv — end-to-end.
# ---------------------------------------------------------------------------


class TestLoadAeroCoeffsGates:

    def test_accepts_valid_aero_grid(self, tmp_path):
        p = _write_csv(tmp_path, "aero.csv", [
            "Mach,alpha_deg,Cd,Cn,Cm",
            "0.5,0,0.5,0.0,0.0",
            "0.5,5,0.6,0.5,-0.1",
            "1.0,0,0.7,0.0,0.0",
            "1.0,5,0.8,0.6,-0.2",
        ])
        grid = _load_aero_coeffs_csv(p)
        assert grid is not None

    def test_rejects_mach_111_live_bug(self, tmp_path):
        """The inaugural bug pattern. Mach=111 looks like a real number
        but is the missing-decimal typo for 11.0."""
        p = _write_csv(tmp_path, "aero.csv", [
            "Mach,alpha_deg,Cd,Cn,Cm",
            "0.5,0,0.5,0.0,0.0",
            "111.0,5,0.6,0.5,-0.1",  # ← typo
        ])
        with pytest.raises(ValueError, match=r"Mach=111.*out of envelope"):
            _load_aero_coeffs_csv(p)

    def test_rejects_imperial_header(self, tmp_path):
        p = _write_csv(tmp_path, "aero.csv", [
            "Mach,alpha_deg,Cd (lbf/sqin),Cn,Cm",
            "0.5,0,0.5,0.0,0.0",
        ])
        with pytest.raises(ValueError, match="Imperial-unit"):
            _load_aero_coeffs_csv(p)

    def test_rejects_nan_coefficient(self, tmp_path):
        p = _write_csv(tmp_path, "aero.csv", [
            "Mach,alpha_deg,Cd,Cn,Cm",
            "0.5,0,nan,0.0,0.0",
        ])
        with pytest.raises(ValueError, match="non-finite"):
            _load_aero_coeffs_csv(p)


# ---------------------------------------------------------------------------
# 6. Catalog sweep — no false positives on the 38 real rockets.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("csv_kind,loader,glob_pattern", [
    (
        "thrust",
        lambda p: _load_thrust_curve(p, allow_zero_thrust=True),
        "thrust_curve.csv",
    ),
    (
        "aero",
        _load_aero_coeffs_csv,
        "aero_coeffs.csv",
    ),
    (
        "fin",
        _load_fin_deflection_coeffs_csv,
        "fin_deflection_coeffs.csv",
    ),
])
def test_catalog_csvs_load_after_envelope_gates(csv_kind, loader, glob_pattern):
    """Sanity sweep: the J-R-CSV-ENV gates must NOT reject any committed
    catalog CSV beyond the pre-existing failures (grid-not-rectangular
    issues unrelated to this work). 169/177 CSVs were previously load-
    clean; we expect the same set to load clean after the new envelope
    gates land."""
    pre_existing_failures = {
        # Pre-existing grid integrity issues — tracked separately from
        # this envelope work. See `MOCK_DEBT.yaml::csv-grid-completeness`.
        "rocket_canard_warhead_ZO_n/stages/warhead/aero_coeffs.csv",
        "rocket_canard_warhead_ph2_n/stages/warhead/aero_coeffs.csv",
    }
    new_failures: list[tuple[str, str]] = []
    n_passed = 0
    n_skipped = 0
    for rocket_dir in sorted(CATALOG_ROOT.iterdir()):
        if not rocket_dir.is_dir() or rocket_dir.name.startswith("_"):
            continue
        candidates = list(rocket_dir.glob(glob_pattern))
        candidates += list(rocket_dir.glob(f"stages/*/{glob_pattern}"))
        for csv_path in candidates:
            rel = str(csv_path.relative_to(CATALOG_ROOT))
            try:
                loader(csv_path)
                n_passed += 1
            except FileNotFoundError:
                continue
            except Exception as exc:
                if rel in pre_existing_failures:
                    n_skipped += 1
                else:
                    new_failures.append((rel, str(exc)[:200]))
    assert not new_failures, (
        f"J-R-CSV-ENV introduced {len(new_failures)} false-positive "
        f"rejections in the {csv_kind} catalog sweep:\n"
        + "\n".join(f"  {rel}: {err}" for rel, err in new_failures)
    )
    assert n_passed > 0, f"No {csv_kind} catalog CSVs were loaded — broken test?"
