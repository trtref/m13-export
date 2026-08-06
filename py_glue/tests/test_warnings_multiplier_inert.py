"""J-R7.D1-NOISE-MULT — Rule #16 + Rule #41: ``collect_multiplier_inert_warnings``
fires when the Page 3.1 "Quick stress sweep" sliders set a non-identity
multiplier the picked Page 3.2 navigation backend will IGNORE at runtime.

Founded by the user's D1 "Schrödinger backend" audit (2026-06-05): the same
4 sliders silently do different things depending on which backend is picked
on another page. The collector closes the converse direction of
``collect_ekf_tuning_warnings`` (which fires when ekf_q_diag/ekf_r_diag are
set on a non-Kalman backend) — here we fire when the per-sensor multipliers
are set on a backend that doesn't read them.

The collector is the AUTHORITATIVE side of the (slider × backend → inert)
decision; the frontend `useNoiseMultiplierInert()` composable MIRRORS the
same matrix so each surface tells the same story (Rule #14 tooling parity,
Rule #23 single source). Drift between the two is the F36-on-UX-state class
of bug Rule #41 (RULE41-EXT) was widened to cover.

Covers:
  * Unit logic — the 4×6 matrix (4 sliders × 6 nav backends) + the
    defensive guards (None / empty / identity-only / non-finite).
  * Severity contract — `warn`, NEVER `error` (strict_physics_check must
    NOT escalate a tuning no-op into a flight blocker — Rule #34 sandbox).
  * Determinism — same inputs ⇒ same output (Rule #20).

The wire-level fixture (`test_run_endpoint_multiplier_inert.py`) covers the
live FastAPI seam (Rule #14 — no schema mock for the cross-language wire).

@req SR-DSN-SANDBOX-WARN-004 Rule #13 Rule #16 Rule #34 Rule #41
"""
from __future__ import annotations

from typing import Any, Dict, List

import math
import pytest

from m13_py.server._warnings import (
    collect_multiplier_inert_warnings,
    _NOISY_BACKEND_KEYS,
    _EKF_BACKEND_KEYS,
)


_RULE_NOISY = "rule-16-multiplier-inert-noisy"
_RULE_EKF = "rule-16-multiplier-inert-ekf"
_RULE_TRUTH = "rule-16-multiplier-inert-truth"

# The exhaustive backend roster — exercised against every slider class so a
# future backend addition cannot silently skip the inert check.
_EKF_FAMILY = ("ekf15", "ekf22", "ukf15", "ckf15")
_ALL_BACKENDS = ("truth", "noisy") + _EKF_FAMILY
_EKF_FAMILY_NO_MAG = ("ukf15", "ckf15")


# =============================================================================
# Unit — the collector in isolation
# =============================================================================
class TestDefensiveGuards:
    """The "do nothing" cases — pre-fix these would have silently fired."""

    @pytest.mark.parametrize("backend", _ALL_BACKENDS)
    def test_none_multipliers_silent(self, backend: str) -> None:
        # The operator never touched the sliders — nothing to warn.
        assert collect_multiplier_inert_warnings(
            navigation_backend=backend, multipliers=None,
        ) == []

    @pytest.mark.parametrize("backend", _ALL_BACKENDS)
    def test_empty_multipliers_silent(self, backend: str) -> None:
        assert collect_multiplier_inert_warnings(
            navigation_backend=backend, multipliers={},
        ) == []

    @pytest.mark.parametrize("backend", _ALL_BACKENDS)
    def test_all_identity_silent(self, backend: str) -> None:
        # Every slider at 1.0 = nominal — warning would be noise.
        mults = {k: 1.0 for k in _NOISY_BACKEND_KEYS | _EKF_BACKEND_KEYS}
        assert collect_multiplier_inert_warnings(
            navigation_backend=backend, multipliers=mults,
        ) == []

    def test_none_backend_silent(self) -> None:
        # No nav backend picked yet — no recommendation to make.
        assert collect_multiplier_inert_warnings(
            navigation_backend=None, multipliers={"baro": 5.0},
        ) == []

    def test_unknown_backend_silent(self) -> None:
        # factor-graph / mht / chain are catalogued but not runnable as
        # primary nav (gnc_factories rejects them with 422 — we don't
        # double-warn). The collector returns [] for any unknown backend.
        assert collect_multiplier_inert_warnings(
            navigation_backend="factor-graph", multipliers={"baro": 5.0},
        ) == []

    def test_non_finite_multiplier_silent(self) -> None:
        # The schema validator rejects non-finite — defensive ignore here
        # (Rule #13: the collector never silently inverts the meaning of
        # a corrupt value; the schema layer is the right rejection site).
        assert collect_multiplier_inert_warnings(
            navigation_backend="ekf15", multipliers={"mag": math.nan},
        ) == []

    def test_close_to_identity_within_tol_silent(self) -> None:
        # 1 + 1e-10 ≈ 1.0 — the operator didn't really move the slider.
        assert collect_multiplier_inert_warnings(
            navigation_backend="ekf15", multipliers={"mag": 1.0 + 1e-10},
        ) == []


class TestNoisyBackendMatrix:
    """Noisy backend consumes imu_accel + imu_gyro + gps_pos + gps_vel + mag.
    `baro` alone is INERT — NoisyTruthConfig has no sig_baro_noise field.
    """

    def test_baro_alone_inert(self) -> None:
        ws = collect_multiplier_inert_warnings(
            navigation_backend="noisy", multipliers={"baro": 5.0},
        )
        assert len(ws) == 1
        w = ws[0]
        assert w.rule == _RULE_NOISY
        assert w.severity == "warn"
        assert w.details["inert_sliders"] == ["baro"]
        assert w.details["inert_wire_keys"] == ["baro"]
        assert w.details["consumed_wire_keys"] == []
        assert "ekf15" in w.details["recommended_backends"]
        assert "ekf22" in w.details["recommended_backends"]

    @pytest.mark.parametrize("key", sorted(_NOISY_BACKEND_KEYS))
    def test_consumed_keys_alone_silent(self, key: str) -> None:
        # Every noisy-consumed key tested individually → silent.
        assert collect_multiplier_inert_warnings(
            navigation_backend="noisy", multipliers={key: 5.0},
        ) == []

    def test_imu_full_combo_consumed(self) -> None:
        # imu slider projects to both imu_accel + imu_gyro on the wire —
        # both consumed by noisy → silent.
        assert collect_multiplier_inert_warnings(
            navigation_backend="noisy",
            multipliers={"imu_accel": 3.0, "imu_gyro": 3.0},
        ) == []

    def test_baro_plus_consumed_warns_for_baro_only(self) -> None:
        # Operator moves baro AND imu — only baro reported as inert.
        ws = collect_multiplier_inert_warnings(
            navigation_backend="noisy",
            multipliers={"baro": 5.0, "imu_accel": 3.0, "imu_gyro": 3.0},
        )
        assert len(ws) == 1
        assert ws[0].details["inert_sliders"] == ["baro"]
        # The consumed list confirms imu was actually applied.
        assert "imu_accel" in ws[0].details["consumed_wire_keys"]
        assert "imu_gyro" in ws[0].details["consumed_wire_keys"]


class TestEkfFamilyMatrix:
    """EKF / UKF / CKF wrappers (15-state) consume `imu + gps + baro`;
    EKF15/EKF22 consume `mag` too; UKF15/CKF15 expose no mag fusion.
    """

    @pytest.mark.parametrize("backend", _EKF_FAMILY)
    def test_baro_alone_consumed_silent(self, backend: str) -> None:
        assert collect_multiplier_inert_warnings(
            navigation_backend=backend, multipliers={"baro": 5.0},
        ) == []

    @pytest.mark.parametrize("backend", _EKF_FAMILY_NO_MAG)
    def test_mag_inert_without_fusion_surface(self, backend: str) -> None:
        ws = collect_multiplier_inert_warnings(
            navigation_backend=backend, multipliers={"mag": 5.0},
        )
        assert len(ws) == 1
        w = ws[0]
        assert w.rule == _RULE_EKF
        assert w.severity == "warn"
        assert w.details["inert_wire_keys"] == ["mag"]
        assert w.details["navigation_backend"] == backend
        assert w.details["recommended_backends"] == ["ekf15", "ekf22", "noisy"]

    @pytest.mark.parametrize("backend", _EKF_FAMILY)
    @pytest.mark.parametrize(
        "key", ("imu_accel", "imu_gyro", "gps_pos", "gps_vel", "baro"),
    )
    def test_common_measurement_keys_are_consumed(
        self, backend: str, key: str,
    ) -> None:
        assert collect_multiplier_inert_warnings(
            navigation_backend=backend, multipliers={key: 5.0},
        ) == []

    @pytest.mark.parametrize("key", sorted(_NOISY_BACKEND_KEYS))
    def test_ekf22_consumes_all_wheel(self, key: str) -> None:
        assert collect_multiplier_inert_warnings(
            navigation_backend="ekf22", multipliers={key: 5.0},
        ) == []

    @pytest.mark.parametrize("backend", _EKF_FAMILY)
    def test_imu_gps_mag_combo_aggregates(self, backend: str) -> None:
        ws = collect_multiplier_inert_warnings(
            navigation_backend=backend,
            multipliers={
                "imu_accel": 5.0, "imu_gyro": 5.0,
                "gps_pos": 5.0, "gps_vel": 5.0,
                "mag": 5.0,
            },
        )
        if backend in {"ekf15", "ekf22"}:
            assert ws == []
        else:
            assert len(ws) == 1
            # UKF15/CKF15 expose no magnetometer fusion surface.
            assert ws[0].details["inert_sliders"] == ["mag"]
            assert ws[0].details["inert_wire_keys"] == ["mag"]

    @pytest.mark.parametrize("backend", _EKF_FAMILY)
    def test_baro_plus_inert_combo(self, backend: str) -> None:
        ws = collect_multiplier_inert_warnings(
            navigation_backend=backend,
            multipliers={
                "baro": 5.0,
                "imu_accel": 5.0, "imu_gyro": 5.0,
                "mag": 5.0,
            },
        )
        if backend in {"ekf15", "ekf22"}:
            assert ws == []
        else:
            assert len(ws) == 1
            assert ws[0].details["inert_sliders"] == ["mag"]
            assert ws[0].details["consumed_wire_keys"] == [
                "baro", "imu_accel", "imu_gyro",
            ]


class TestTruthBackendMatrix:
    """Truth backend consumes NOTHING — every moved slider is inert."""

    @pytest.mark.parametrize("key", sorted(_NOISY_BACKEND_KEYS | _EKF_BACKEND_KEYS))
    def test_every_key_inert(self, key: str) -> None:
        ws = collect_multiplier_inert_warnings(
            navigation_backend="truth", multipliers={key: 5.0},
        )
        assert len(ws) == 1
        w = ws[0]
        assert w.rule == _RULE_TRUTH
        assert w.severity == "warn"
        assert key in w.details["inert_wire_keys"]
        # Truth recommends BOTH noisy AND the EKF family (any noise-aware
        # backend would consume at least one slider).
        assert "noisy" in w.details["recommended_backends"]
        assert any(b in w.details["recommended_backends"] for b in _EKF_FAMILY)

    def test_full_combo_aggregates_to_one_warn(self) -> None:
        ws = collect_multiplier_inert_warnings(
            navigation_backend="truth",
            multipliers={k: 5.0 for k in _NOISY_BACKEND_KEYS | _EKF_BACKEND_KEYS},
        )
        assert len(ws) == 1
        # All 4 sliders surface-named.
        assert ws[0].details["inert_sliders"] == ["baro", "gps", "imu", "mag"]
        assert ws[0].details["consumed_wire_keys"] == []


class TestSeverityContract:
    """The R7.34 sandbox contract: this collector NEVER emits `error` —
    a tuning no-op is not a flight blocker. `maybe_raise_on_strict` only
    escalates `severity='error'`, so strict mode must not 422 on these.
    """

    @pytest.mark.parametrize("backend", _ALL_BACKENDS)
    def test_severity_always_warn_or_silent(self, backend: str) -> None:
        # Every combo that fires must be `warn`, never `error`.
        for key in sorted(_NOISY_BACKEND_KEYS | _EKF_BACKEND_KEYS):
            ws = collect_multiplier_inert_warnings(
                navigation_backend=backend, multipliers={key: 5.0},
            )
            for w in ws:
                assert w.severity == "warn", (
                    f"backend={backend} key={key} emitted severity="
                    f"{w.severity!r} — strict_physics_check would 422 on a "
                    "tuning no-op (Rule #34 sandbox violation)"
                )

    def test_message_carries_fix_hint(self) -> None:
        ws = collect_multiplier_inert_warnings(
            navigation_backend="ukf15", multipliers={"mag": 5.0},
        )
        assert len(ws) == 1
        # Operator must see WHICH backend to switch to.
        assert "noisy" in ws[0].message
        # Operator must see the slider name on Page 3.1.
        assert "mag" in ws[0].message
        # Operator must see the alternative (reset the slider).
        assert "1.0" in ws[0].message or "intentional" in ws[0].message


class TestDeterminism:
    """Rule #20: same input ⇒ same output (no wall clock, no RNG)."""

    def test_repeated_call_same_dump(self) -> None:
        kw: Dict[str, Any] = dict(
            navigation_backend="ekf22",
            multipliers={"mag": 5.0, "imu_accel": 3.0, "imu_gyro": 3.0},
        )
        a = collect_multiplier_inert_warnings(**kw)
        b = collect_multiplier_inert_warnings(**kw)
        c = collect_multiplier_inert_warnings(**kw)
        assert [w.model_dump() for w in a] == [w.model_dump() for w in b]
        assert [w.model_dump() for w in b] == [w.model_dump() for w in c]

    def test_inert_list_is_sorted(self) -> None:
        # Insertion order in the dict must not leak — output sorted.
        ws = collect_multiplier_inert_warnings(
            navigation_backend="ckf15",
            multipliers={"mag": 5.0, "imu_gyro": 5.0, "gps_pos": 5.0},
        )
        assert ws[0].details["inert_wire_keys"] == ["mag"]
        # Different insertion order, same output.
        ws2 = collect_multiplier_inert_warnings(
            navigation_backend="ckf15",
            multipliers={"gps_pos": 5.0, "mag": 5.0, "imu_gyro": 5.0},
        )
        assert ws[0].details == ws2[0].details


class TestCaseInsensitiveBackend:
    """The frontend sends lowercase; defensive: uppercase still routed."""

    def test_uppercase_ekf_routed(self) -> None:
        ws = collect_multiplier_inert_warnings(
            navigation_backend="UKF15", multipliers={"mag": 5.0},
        )
        assert len(ws) == 1
        assert ws[0].rule == _RULE_EKF
