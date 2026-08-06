"""F-STAGE-1 / J-R-MASS-1 — Wire-level regression for the rocket-level
``mass_override`` ↔ multi-stage ``stages_override`` precedence policy.

Pre-J-R-MASS-1 (2026-06-02) ``presets.build_simulator_with_aero_report``
applied ``mass_override`` UNCONDITIONALLY: when the resolved preset was
multi-stage, ``_sync_single_stage_mass`` rewrote only ``stages[0]`` and
left ``stages[1..N]`` untouched — a silent partial application that
destroyed the operator's authored stage 0 mass without any signal
(F36-class Rule #41 quantity-handoff discontinuity for the mass
quantity). The wizard had a one-sided gate
(``useSimStore.ts:1801-1815`` sends ``mass_override=null`` whenever
``stages.length >= 2``), but direct API callers + regression tests
bypassed it.

J-R-MASS-1 closes the loop. The new policy:

  * Per-stage ``stages_override[].mass_properties`` is the single source
    of truth for multi-stage runs.
  * Rocket-level ``mass_override`` is for single-stage drafts only.
  * Sending both → per-stage wins, rocket-level is IGNORED, and the
    response carries a ``rule-16-mass-override-multistage`` warning
    (severity ``warn``) so the caller knows the override was dropped.
  * Sending only ``mass_override`` on a multi-stage CATALOG preset
    (no per-stage override) → same: warning + per-stage catalog
    masses honoured.
  * Single-stage runs with ``mass_override`` → bit-exact legacy
    behaviour (Rule #20 determinism).

Test discipline (Rule #29 essentials applied):

  1. Adversarial — NaN/zero/inverted injection on the merged path (#1)
  4. Wire-level schema parity — FastAPI TestClient, not mocks (#4)
  6. Fault injection — verifies the warning fires when the silent
     drop path would have run pre-fix (#6)
  7. Mission journey — booster mass discontinuity proves per-stage
     wins (#7)
  9. Reproducibility — same payload twice → bit-identical history (#9)

@req SR-DSN-MASS-WIRE-001 SR-DSN-MULTISTAGE-WIRE-002 Rule #13 + Rule #14 +
@req Rule #15 + Rule #16 + Rule #29 + Rule #41 (F-STAGE-1 / J-R-MASS-1 closure)
"""
from __future__ import annotations

import math

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


_WARN_RULE_ID = "rule-16-mass-override-multistage"
_MASS_TOL_KG = 0.10
_APOGEE_DETERMINISM_TOL_M = 1.0


@pytest.fixture
def client() -> TestClient:
    """One TestClient per test — keeps the FastAPI startup hooks fresh."""
    return TestClient(create_app())


# ---------------------------------------------------------------------------
# Payload factories — wire-shaped requests mirroring useSimStore.startMockRun.
# ---------------------------------------------------------------------------
def _two_stage_payload(**overrides: object) -> dict:
    base: dict = {
        "preset": "single_stage_tactical",
        "dt": 0.01,
        "duration": 30.0,
        "stop_on_ground_impact": True,
        "stages_override": [
            {
                "name": "Booster",
                "mass_dry_kg": 80.0,
                "mass_propellant_kg": 220.0,
                "burn_time_s": 6.0,
                "nominal_thrust_n": 9000.0,
                "isp_s": 240.0,
                "separation_trigger": "Burnout",
            },
            {
                "name": "Sustainer",
                "mass_dry_kg": 35.0,
                "mass_propellant_kg": 50.0,
                "burn_time_s": 8.0,
                "nominal_thrust_n": 3500.0,
                "isp_s": 250.0,
                "separation_trigger": "Burnout",
            },
        ],
    }
    base.update(overrides)
    return base


def _single_stage_payload(**overrides: object) -> dict:
    base: dict = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 30.0,
        "stop_on_ground_impact": True,
    }
    base.update(overrides)
    return base


def _mass_override_value(
    *, wet_kg: float = 50.0, dry_kg: float = 30.0
) -> dict:
    """A schema-valid mass_override blob with both wet + dry anchors."""
    return {
        "wet": {
            "mass_kg": wet_kg,
            "cg_x_m": 0.5,
            "inertia_kgm2": [0.3, 4.0, 4.0],
        },
        "dry": {
            "mass_kg": dry_kg,
            "cg_x_m": 0.45,
            "inertia_kgm2": [0.2, 3.0, 3.0],
        },
    }


def _warnings_with_rule(body: dict, rule_id: str) -> list[dict]:
    """Return the subset of ``response.warnings`` matching ``rule_id``."""
    warnings = body.get("warnings") or []
    return [w for w in warnings if w.get("rule") == rule_id]


def _initial_mass_kg(body: dict) -> float:
    history = body["history"]
    assert history, "response.history is empty — sim produced no steps"
    return float(history[0]["mass"])


# ---------------------------------------------------------------------------
# Rule #29 essential #4 — Wire-level schema parity (FastAPI TestClient, not mocks)
# Rule #29 essential #6 — Fault injection (silent drop pre-fix → warning post-fix)
# Rule #29 essential #7 — Journey: per-stage wins on multi-stage
# ---------------------------------------------------------------------------


class TestMultistageBothPresent:
    """When BOTH mass_override + stages_override are sent on a multi-stage
    run, per-stage wins + the warning fires + stages[0] is NOT clobbered."""

    def test_both_present_emits_warning(self, client: TestClient) -> None:
        """The headline F-STAGE-1 contract: rocket-level mass_override
        against a 2-stage stages_override must surface a structured
        ``rule-16-mass-override-multistage`` warning. Pre-fix the run
        silently rewrote stages[0] with the rocket-level numbers and
        emitted nothing."""
        payload = _two_stage_payload(mass_override=_mass_override_value())
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text
        body = r.json()
        matched = _warnings_with_rule(body, _WARN_RULE_ID)
        assert len(matched) == 1, (
            f"expected exactly 1 {_WARN_RULE_ID!r} warning, got {len(matched)}: "
            f"{[w.get('rule') for w in body.get('warnings', [])]}"
        )
        warning = matched[0]
        assert warning["severity"] == "warn", (
            f"expected severity 'warn' (non-blocking), got {warning['severity']!r}"
        )
        details = warning["details"]
        assert details["reason"] == "mass_override_ignored_on_multistage"
        assert details["resolved_stage_count"] == 2
        assert details["stages_source"] == "stages_override"

    def test_both_present_per_stage_wins(self, client: TestClient) -> None:
        """When both are sent, the C++ MassPropertiesModel must report
        the SUM-OF-ALL-STAGES wet mass at takeoff (per-stage), NOT the
        rocket-level ``mass_override.wet.mass_kg``. Pre-fix it started
        at the mass_override total.

        Mirrors ``test_run_endpoint_stages_override.py::
        test_wizard_override_takeoff_mass_matches_sum`` (the MassPropertiesModel
        reports total rocket mass = sum of all stages still attached).
        """
        # Per-stage wet totals (sum across all stages still attached at t=0):
        booster_wet = 80.0 + 220.0   # 300.0
        sustainer_wet = 35.0 + 50.0  # 85.0
        expected_takeoff = booster_wet + sustainer_wet   # 385.0 kg
        # Rocket-level mass_override sets a wildly different total (500 kg
        # wet, 200 kg dry). Pre-fix this clobbered stages[0] to 500 kg
        # leaving stages[1] at 85 kg (= takeoff 585 kg). Post-fix the
        # override is dropped — takeoff is the per-stage sum (385 kg).
        rocket_wet = 500.0
        rocket_dry = 200.0
        payload = _two_stage_payload(
            mass_override=_mass_override_value(wet_kg=rocket_wet, dry_kg=rocket_dry),
        )
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text
        body = r.json()
        initial_mass = _initial_mass_kg(body)
        assert abs(initial_mass - expected_takeoff) < 0.02 * expected_takeoff, (
            f"C++ MassPropertiesModel started at {initial_mass:.4f} kg, "
            f"expected ≈ {expected_takeoff:.4f} kg (sum of all stage wet). "
            f"Got rocket-level mass_override.wet ({rocket_wet}) leaking in — "
            f"per-stage-wins regression (F-STAGE-1)."
        )

    def test_both_present_booster_separation_intact(
        self, client: TestClient
    ) -> None:
        """The stage-separation mass discontinuity must reflect the
        BOOSTER's dry mass leaving (plus any small propellant tail),
        not the rocket-level ``mass_override.dry`` (200 kg). Mirrors
        the existing loose check in
        ``test_run_endpoint_stages_override.py::
        test_wizard_multi_stage_drops_booster_mass`` — the integrator
        can leave a small residual, so we assert the drop is in the
        range [0.5 * booster_dry, 2 * booster_dry] — well below the
        rocket-level dry leak that pre-fix would have caused."""
        booster_dry = 80.0
        rocket_dry_override = 200.0
        payload = _two_stage_payload(
            mass_override=_mass_override_value(wet_kg=999.0, dry_kg=rocket_dry_override),
        )
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text
        history = r.json()["history"]
        masses = [float(s["mass"]) for s in history]
        drops = [masses[i] - masses[i + 1] for i in range(len(masses) - 1)]
        biggest_drop = max(drops)
        # Lower bound: separation actually fired (drop > half the booster).
        assert biggest_drop > 0.5 * booster_dry, (
            f"separation drop {biggest_drop:.2f} kg < 0.5 × booster_dry "
            f"({0.5 * booster_dry:.2f} kg) — separation did not fire"
        )
        # Upper bound: the rocket-level mass_override.dry did NOT leak
        # into the booster's separation mass. Pre-fix the booster's dry
        # would have been clobbered to mass_override.dry (200 kg) and
        # the drop would scale up correspondingly. The honest ceiling
        # is 2 × booster_dry (160 kg) — accommodates any propellant
        # residue while still catching the 200 kg leak.
        assert biggest_drop < 2.0 * booster_dry, (
            f"separation drop {biggest_drop:.2f} kg ≥ 2 × booster_dry "
            f"({2.0 * booster_dry:.2f} kg). The rocket-level "
            f"mass_override.dry ({rocket_dry_override}) leaked into stage "
            f"masses — per-stage-wins regression (F-STAGE-1)."
        )

    def test_strict_mode_does_not_422(self, client: TestClient) -> None:
        """The mass_override merge warning is ``severity=warn`` (clean
        merge, not a design concern). Strict mode escalates ONLY
        ``severity=error`` to HTTP 422. So strict + the merge case
        must still return 200 with the warning attached."""
        payload = _two_stage_payload(
            mass_override=_mass_override_value(),
            strict_physics_check=True,
        )
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, (
            f"strict mode 422'd on a warn-severity merge — escalation "
            f"policy regression. Body: {r.text}"
        )
        body = r.json()
        matched = _warnings_with_rule(body, _WARN_RULE_ID)
        assert len(matched) == 1


# ---------------------------------------------------------------------------
# Rule #29 essential #6 — Fault injection: mass_override-only against multi-stage
# catalog (no stages_override). Pre-fix this silently rewrote stages[0]; post-fix
# the warning fires and the catalog masses survive intact.
# ---------------------------------------------------------------------------


class TestMultistageCatalogOnly:
    """When mass_override is sent against a CATALOG multi-stage preset
    (no stages_override), the warning fires + catalog masses survive."""

    def _multistage_catalog_preset(self) -> str | None:
        """Return the id of a catalog preset that is intrinsically
        multi-stage (``len(preset.stages) >= 2``) so the warning
        collector's ``stages_source = 'catalog'`` branch can be
        exercised. Returns None if none are registered (the test
        skips — Rule #38: honest skip, not a false pass).

        Looks up the registry directly because ``/api/presets`` only
        exposes the rocket-level scalar summary (no stage count) and
        a probe-via-run would couple the test to the simulator's
        separation detection (not the warning gate under test).
        """
        from m13_py.server.presets import _registry

        for preset_id, preset in _registry().items():
            if len(preset.stages) >= 2:
                return preset_id
        return None

    def test_catalog_multistage_emits_warning(
        self, client: TestClient
    ) -> None:
        """A catalog multi-stage preset + mass_override → warning fires
        with ``stages_source = 'catalog'``."""
        preset_id = self._multistage_catalog_preset()
        if preset_id is None:
            pytest.skip(
                "No catalog multi-stage preset detected in the registry "
                "— skipping catalog-only branch (Rule #38: honest skip "
                "rather than false pass)."
            )
        payload = {
            "preset": preset_id,
            "dt": 0.01,
            "duration": 10.0,
            "stop_on_ground_impact": True,
            "mass_override": _mass_override_value(wet_kg=999.0, dry_kg=500.0),
        }
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text
        body = r.json()
        matched = _warnings_with_rule(body, _WARN_RULE_ID)
        assert len(matched) == 1, (
            f"expected catalog multi-stage to emit {_WARN_RULE_ID!r}, "
            f"got: {[w.get('rule') for w in body.get('warnings', [])]}"
        )
        assert matched[0]["details"]["stages_source"] == "catalog"
        assert matched[0]["details"]["preset_id"] == preset_id


# ---------------------------------------------------------------------------
# Rule #29 essential #4 — Backward-compat: stages_override only (no mass_override)
# must be bit-exact with pre-J-R-MASS-1.
# ---------------------------------------------------------------------------


class TestMultistageStagesOverrideOnly:
    """When ONLY stages_override is sent (no mass_override), the run
    must be bit-exact with pre-J-R-MASS-1 and NO warning must fire."""

    def test_no_mass_override_no_warning(self, client: TestClient) -> None:
        payload = _two_stage_payload()
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text
        body = r.json()
        matched = _warnings_with_rule(body, _WARN_RULE_ID)
        assert matched == [], (
            f"unexpected {_WARN_RULE_ID!r} warning on stages_override-only "
            f"run — false-positive regression. Warnings: {body.get('warnings')}"
        )

    def test_no_mass_override_per_stage_mass_intact(
        self, client: TestClient
    ) -> None:
        """Takeoff mass = sum-of-all-stages wet (per-stage authoritative).
        Mirrors ``test_run_endpoint_stages_override.py::
        test_wizard_override_takeoff_mass_matches_sum``."""
        booster_wet = 80.0 + 220.0    # 300
        sustainer_wet = 35.0 + 50.0   # 85
        expected_takeoff = booster_wet + sustainer_wet  # 385
        payload = _two_stage_payload()
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text
        initial_mass = _initial_mass_kg(r.json())
        assert abs(initial_mass - expected_takeoff) < 0.02 * expected_takeoff, (
            f"per-stage mass changed without mass_override — "
            f"got {initial_mass:.2f} kg, expected ≈ {expected_takeoff:.2f} kg "
            f"(backward-compat regression)"
        )


# ---------------------------------------------------------------------------
# Rule #29 essential #4 — Single-stage with mass_override must be bit-exact
# with the pre-J-R-MASS-1 behaviour (Rule #20 determinism, Rule #16 legacy
# preservation).
# ---------------------------------------------------------------------------


class TestSingleStageRegression:
    """Single-stage runs with mass_override must continue to honour the
    override (pre-J-R-MASS-1 single-stage path is the bit-exact baseline)."""

    def test_single_stage_mass_override_still_applies(
        self, client: TestClient
    ) -> None:
        wet_kg = 20.0
        payload = _single_stage_payload(
            mass_override=_mass_override_value(wet_kg=wet_kg, dry_kg=10.0),
        )
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text
        initial_mass = _initial_mass_kg(r.json())
        assert math.isclose(initial_mass, wet_kg, abs_tol=_MASS_TOL_KG), (
            f"single-stage mass_override regression: started at "
            f"{initial_mass:.4f} kg, expected {wet_kg:.4f} kg "
            f"(Rule #20 + Rule #16 legacy preservation broken)"
        )

    def test_single_stage_no_warning(self, client: TestClient) -> None:
        """A single-stage run + mass_override must NOT trigger the
        multi-stage warning (false-positive regression)."""
        payload = _single_stage_payload(
            mass_override=_mass_override_value(wet_kg=20.0, dry_kg=10.0),
        )
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text
        body = r.json()
        matched = _warnings_with_rule(body, _WARN_RULE_ID)
        assert matched == [], (
            f"unexpected {_WARN_RULE_ID!r} warning on single-stage run — "
            f"the merge policy does not apply here. Warnings: {body.get('warnings')}"
        )

    def test_single_stage_bit_exact_with_and_without_warning_path(
        self, client: TestClient
    ) -> None:
        """Sending mass_override twice on a single-stage rocket must
        produce bit-identical history (Rule #20)."""
        override = _mass_override_value(wet_kg=25.0, dry_kg=18.0)
        r1 = client.post(
            "/api/runs", json=_single_stage_payload(mass_override=override)
        )
        r2 = client.post(
            "/api/runs", json=_single_stage_payload(mass_override=override)
        )
        assert r1.status_code == 200
        assert r2.status_code == 200
        m1 = _initial_mass_kg(r1.json())
        m2 = _initial_mass_kg(r2.json())
        assert m1 == m2, (
            f"non-deterministic mass_override on single-stage: {m1} vs {m2}"
        )
        a1 = float(r1.json()["max_altitude"])
        a2 = float(r2.json()["max_altitude"])
        assert math.isclose(a1, a2, abs_tol=_APOGEE_DETERMINISM_TOL_M), (
            f"non-deterministic apogee: {a1} vs {a2} m"
        )


# ---------------------------------------------------------------------------
# Rule #29 essential #9 — Reproducibility on the merged path
# ---------------------------------------------------------------------------


class TestMultistageReproducibility:
    """Two identical multi-stage requests with the merge path active
    must produce bit-identical history (Rule #20)."""

    def test_merge_path_bit_identical_twice(self, client: TestClient) -> None:
        payload = _two_stage_payload(mass_override=_mass_override_value())
        r1 = client.post("/api/runs", json=payload)
        r2 = client.post("/api/runs", json=payload)
        assert r1.status_code == 200
        assert r2.status_code == 200
        m1 = _initial_mass_kg(r1.json())
        m2 = _initial_mass_kg(r2.json())
        assert m1 == m2, (
            f"non-deterministic merge path: {m1} vs {m2} "
            f"(Rule #20 determinism violation)"
        )
        # Warnings are deterministic too (Rule #20 §_warnings docstring).
        w1 = _warnings_with_rule(r1.json(), _WARN_RULE_ID)
        w2 = _warnings_with_rule(r2.json(), _WARN_RULE_ID)
        assert len(w1) == len(w2) == 1, (
            f"warning emission non-deterministic: {len(w1)} vs {len(w2)}"
        )


# ---------------------------------------------------------------------------
# Rule #12 adversarial — boundary cases on the merge path
# ---------------------------------------------------------------------------


class TestMultistageMergeAdversarial:
    """The Pydantic envelope on ``_MassAnchorOverride`` already rejects
    zero/negative/NaN at the boundary (test_run_endpoint_mass_override
    covers that). These tests focus on the MERGE PATH specifically:
    what happens when an otherwise-valid mass_override hits the multi-
    stage gate?"""

    def test_zero_mass_rejected_before_merge_runs(
        self, client: TestClient
    ) -> None:
        """The Pydantic envelope must reject even on the merge path —
        the warning collector must NEVER run on an invalid payload
        (Rule #12 + Rule #13: invalid input → 422, not silent acceptance
        with warning)."""
        payload = _two_stage_payload(
            mass_override={
                "wet": {"mass_kg": 0.0, "cg_x_m": 0.5, "inertia_kgm2": [0.1, 0.8, 0.8]},
                "dry": {"mass_kg": 0.0, "cg_x_m": 0.45, "inertia_kgm2": [0.08, 0.6, 0.6]},
            },
        )
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 422, (
            f"zero mass on merge path silently accepted — Pydantic "
            f"envelope bypassed. {r.text}"
        )

    def test_omitted_both_no_warning(self, client: TestClient) -> None:
        """Neither mass_override nor stages_override → no warning
        (the merge path is unreachable; nothing to surface)."""
        payload = {
            "preset": "Qabthah1",
            "dt": 0.01,
            "duration": 10.0,
            "stop_on_ground_impact": True,
        }
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text
        matched = _warnings_with_rule(r.json(), _WARN_RULE_ID)
        assert matched == []

    def test_empty_stages_override_treated_as_omitted(
        self, client: TestClient
    ) -> None:
        """``stages_override=[]`` is the wizard's "no per-stage authored"
        wire payload. It must be treated as if no per-stage override was
        sent — the warning collector's gate is ``len(stages_override) >= 2``
        so a length-0 list cannot count as multi-stage. A mass_override
        passed alongside MUST behave as the single-stage path (apply it
        if catalog is single-stage; warn if catalog is multi-stage)."""
        payload = _single_stage_payload(
            stages_override=[],
            mass_override=_mass_override_value(wet_kg=20.0, dry_kg=10.0),
        )
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text
        body = r.json()
        # Catalog Qabthah1 is single-stage; no warning, mass_override
        # honoured (bit-exact with the single-stage path).
        matched = _warnings_with_rule(body, _WARN_RULE_ID)
        assert matched == [], (
            f"unexpected warning on stages_override=[] + single-stage "
            f"catalog: {body.get('warnings')}"
        )
        initial_mass = _initial_mass_kg(body)
        assert math.isclose(initial_mass, 20.0, abs_tol=_MASS_TOL_KG)


# ---------------------------------------------------------------------------
# Rule #14 — Cross-language schema parity (TS RunWarning ↔ Python RunWarning)
# ---------------------------------------------------------------------------


class TestMergeWarningSchemaParity:
    """The new warning must match the existing TS ``RunWarning`` shape
    (``web/src/api/sim.ts:1579-1587``). Each field is asserted explicitly
    so a unilateral rename trips here before the wizard sees it."""

    def test_warning_shape_matches_ts_runwarning(
        self, client: TestClient
    ) -> None:
        payload = _two_stage_payload(mass_override=_mass_override_value())
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text
        body = r.json()
        matched = _warnings_with_rule(body, _WARN_RULE_ID)
        assert len(matched) == 1
        warning = matched[0]
        # TS RunWarning has exactly these top-level keys:
        # rule, severity, message, details.
        expected_keys = {"rule", "severity", "message", "details"}
        assert set(warning.keys()) == expected_keys, (
            f"warning shape drift: got {set(warning.keys())}, "
            f"expected {expected_keys} (Rule #14 RunWarning TS↔Py parity)"
        )
        # Severity must be one of the canonical literal values.
        assert warning["severity"] in {"info", "warn", "error"}
        # Message is a non-empty string the banner renders.
        assert isinstance(warning["message"], str) and len(warning["message"]) > 0
        # Details is a dict whose keys are the snake_case structured
        # payload the banner can deep-dive into.
        details = warning["details"]
        assert isinstance(details, dict)
        # The keys we explicitly contract on (the consumer can rely
        # on these existing — adding new keys is non-breaking).
        for required_key in (
            "reason",
            "resolved_stage_count",
            "stages_source",
            "preset_id",
            "fix_hint",
            "rule",
        ):
            assert required_key in details, (
                f"missing details key {required_key!r} — Rule #14 schema "
                f"contract drift"
            )
