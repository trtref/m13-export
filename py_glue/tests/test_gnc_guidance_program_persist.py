"""Regression guards for the 4 single-vulnerability fixes (this session).

F-BE-1  GuidanceConfig persist-wire migrated to the `program` model (the new
        GNC Live Lab UI authors a `program` of {law, guard} segments; pre-fix
        the persist-wire ONLY accepted the legacy dense `per_phase` map and
        FORBADE `program` via extra="forbid", so EVERY fresh draft 422'd on
        POST /api/gnc-config/validate → isReady jammed → Stage 3.7 release gate
        stuck + compile-to-sim 422 on Sign). Rule #14 / #1 / #16.

F-BE-2  GUIDANCE_PHASE_COMPAT was missing `ballistic` / `glide` / `cruise`
        (all valid GuidanceBackend enum values), and the legacy validator
        subscripted it raw → KeyError → an unhandled HTTP 500 on the
        "always 200" /validate endpoint. The subscript is now `.get(...)`
        (fail-loud ValueError, never KeyError → 500). Rule #13 / #84.

F-SEM-1 NavigationChainConfig.policy + wcet_budget_us were audience("operator")
        but the C++ EstimatorChainNavigation ctor + gnc_factories._chain()
        consume ONLY `stages` — they are cosmetic knobs. Retagged design_time
        (honest semantic audience). Rule #83 / #16.

(F-CPP-4 — the C++ registry "chain" → EstimatorChainNavigation fix — is guarded
 by core_cpp/tests/test_algorithm_registry.cpp::ChainNavBuildsRealEstimatorChain.)

Also covers the F-BE-1-family persist-wire parity drift the anti-drift gate
test_guidance_persist_wire_covers_every_run_wire_knob surfaced: the 3
cruise/glide accel-path gains (k_alt / k_vz / k_gamma) now mirror the run-wire.

@req Rule #14 Rule #13 Rule #83 Rule #59
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

os.environ.setdefault("JIHAD_HW_MOCK_OPT_IN", "1")

from m13_py.server.app import create_app  # noqa: E402
from m13_py.server.enums.gnc_generated import GUIDANCE_BACKENDS  # noqa: E402
from m13_py.server.gnc_compile import _guidance_phase_laws  # noqa: E402
from m13_py.server.gnc_config import (  # noqa: E402
    GUIDANCE_PHASE_COMPAT,
    GuidanceConfig,
    GuidanceProgramSegment,
    NavigationChainConfig,
    default_gnc_config,
)


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


# ── F-BE-1 — GuidanceConfig accepts the `program` model ──────────────────────


def test_fbe1_default_program_model_accepted() -> None:
    """The exact shape the frontend defaultGuidanceSpec() seeds (program,
    no per_phase) must validate — pre-fix it 422'd on every fresh draft."""
    cfg = GuidanceConfig.model_validate(
        {
            "program": [
                {"lawId": "pitch-program", "guard": "burnout"},
                {"lawId": "passthrough", "guard": "flight_phase_reached",
                 "guardValue": 11},
                {"lawId": "apn", "guard": "manual"},
            ],
            "pnGain": 4.0,
        }
    )
    assert cfg.program is not None and len(cfg.program) == 3
    assert cfg.per_phase is None
    assert cfg.program[-1].guard == "manual"


def test_fbe1_single_segment_program_accepted() -> None:
    cfg = GuidanceConfig.model_validate(
        {"program": [{"lawId": "apn", "guard": "manual"}], "pnGain": 4.0}
    )
    assert cfg.program is not None and len(cfg.program) == 1


def test_fbe1_program_with_new_laws_accepted() -> None:
    """ballistic / glide / cruise are valid program laws (run-wire parity)."""
    cfg = GuidanceConfig.model_validate(
        {
            "program": [
                {"lawId": "ballistic", "guard": "burnout"},
                {"lawId": "glide", "guard": "flight_phase_reached",
                 "guardValue": 11},
                {"lawId": "cruise", "guard": "manual"},
            ],
            "pnGain": 4.0,
        }
    )
    assert [s.law_id for s in cfg.program] == ["ballistic", "glide", "cruise"]


def test_fbe1_lifecycle_contract_round_trips_through_review_schema() -> None:
    """The review/sign schema accepts every lifecycle field authored by UI.

    This is the exact failure mode that previously let /api/runs execute the
    program while /api/gnc-config/validate rejected the same saved draft.
    """
    segment = GuidanceProgramSegment.model_validate(
        {
            "lawId": "pn-biased",
            "guard": "manual",
            "referenceEpoch": "segment_entry",
            "preactivationPolicy": "none",
            "resetPolicy": "segment_entry",
            "guardDwellS": 0.25,
            "handoffType": "crossfade",
            "handoffDurationS": 3.0,
            "handoffSlewRateMps3": 50.0,
            "forcePhaseOverride": False,
        }
    )
    assert segment.model_dump(by_alias=True) == {
        "lawId": "pn-biased",
        "guard": "manual",
        "guardValue": None,
        "referenceEpoch": "segment_entry",
        "preactivationPolicy": "none",
        "resetPolicy": "segment_entry",
        "guardDwellS": 0.25,
        "handoffType": "crossfade",
        "handoffDurationS": 3.0,
        "handoffSlewRateMps3": 50.0,
        "forcePhaseOverride": False,
    }


@pytest.mark.parametrize(
    "patch",
    [
        {"referenceEpoch": "launch"},
        {"preactivationPolicy": "full_state_evolution"},
        {"resetPolicy": "mission_start"},
        {"handoffType": "crossfade", "handoffDurationS": 0.0},
        {"handoffType": "immediate", "handoffDurationS": 1.0},
    ],
)
def test_fbe1_lifecycle_semantics_match_run_wire(patch: dict) -> None:
    payload = {
        "lawId": "pn-biased",
        "guard": "manual",
        "referenceEpoch": "segment_entry",
        "preactivationPolicy": "none",
        "resetPolicy": "segment_entry",
    }
    payload.update(patch)
    with pytest.raises(ValidationError):
        GuidanceProgramSegment.model_validate(payload)


def test_fbe1_neither_program_nor_per_phase_rejected() -> None:
    with pytest.raises(ValidationError):
        GuidanceConfig.model_validate({"pnGain": 4.0})


def test_fbe1_both_program_and_per_phase_rejected() -> None:
    with pytest.raises(ValidationError):
        GuidanceConfig.model_validate(
            {
                "program": [{"lawId": "apn", "guard": "manual"}],
                "perPhase": {"boost": "passthrough", "coast": "lambert",
                             "terminal": "apn"},
                "pnGain": 4.0,
            }
        )


def test_fbe1_non_terminal_last_guard_rejected() -> None:
    """Mirror the run-wire RunRequest._check_guidance_program (Rule #14): the
    last segment must run to end-of-flight (immediate / manual)."""
    with pytest.raises(ValidationError):
        GuidanceConfig.model_validate(
            {"program": [{"lawId": "apn", "guard": "burnout"}], "pnGain": 4.0}
        )


def test_persist_rejects_negative_time_guard_threshold() -> None:
    with pytest.raises(ValidationError, match="non-negative"):
        GuidanceConfig.model_validate(
            {
                "program": [
                    {
                        "lawId": "ballistic",
                        "guard": "time_since_start",
                        "guardValue": -1.0,
                    },
                    {"lawId": "pn", "guard": "manual"},
                ],
                "pnGain": 4.0,
            }
        )


@pytest.mark.parametrize("guard", ["immediate", "manual"])
def test_fbe1_terminal_guard_before_final_segment_rejected(guard: str) -> None:
    with pytest.raises(ValidationError, match="before the final segment"):
        GuidanceConfig.model_validate(
            {
                "program": [
                    {"lawId": "pitch-program", "guard": guard},
                    {"lawId": "apn", "guard": "manual"},
                ],
                "pnGain": 4.0,
            }
        )


def test_fbe1_over_cap_program_rejected() -> None:
    seg = {"lawId": "apn", "guard": "time_since_start", "guardValue": 1.0}
    over = [dict(seg) for _ in range(17)]
    over[-1] = {"lawId": "apn", "guard": "manual"}
    with pytest.raises(ValidationError):
        GuidanceConfig.model_validate({"program": over, "pnGain": 4.0})


# ── F-BE-2 — phase-compat covers every enum value, no KeyError → 500 ─────────


def test_fbe2_phase_compat_covers_every_enum_value() -> None:
    """Anti-regression for the ROOT CAUSE: every GuidanceBackend enum value
    must have a GUIDANCE_PHASE_COMPAT entry, otherwise the legacy per_phase
    validator KeyErrors → HTTP 500. Catches any FUTURE enum addition that
    forgets the compat entry."""
    missing = [b for b in GUIDANCE_BACKENDS if b not in GUIDANCE_PHASE_COMPAT]
    assert not missing, (
        f"GuidanceBackend values missing from GUIDANCE_PHASE_COMPAT: {missing} "
        f"— the legacy per_phase validator subscripts it and will KeyError → 500"
    )


def test_fbe2_per_phase_with_new_laws_no_keyerror() -> None:
    """ballistic@boost / glide@coast / cruise@terminal must validate, not 500."""
    cfg = GuidanceConfig.model_validate(
        {
            "perPhase": {"boost": "ballistic", "coast": "glide",
                         "terminal": "cruise"},
            "pnGain": 4.0,
        }
    )
    assert cfg.per_phase == {"boost": "ballistic", "coast": "glide",
                             "terminal": "cruise"}


def test_fbe2_unknown_backend_is_valueerror_not_keyerror() -> None:
    """A backend that bypasses the GuidanceBackend Literal (e.g. forged JSON)
    must fail loud as a ValidationError verdict, never an unhandled KeyError.
    Constructed via model_construct to skip the Literal check + reach the
    cross-validator's .get() guard directly."""
    forged = GuidanceConfig.model_construct(
        program=None,
        per_phase={"boost": "passthrough", "coast": "not-a-real-law",
                   "terminal": "apn"},
        pn_gain=4.0,
    )
    # Re-running the cross-validator must raise ValueError (the .get() path),
    # NOT KeyError (which would surface as HTTP 500).
    with pytest.raises(ValueError) as exc:
        forged._program_or_per_phase()
    assert not isinstance(exc.value, KeyError)


# ── F-SEM-1 — chain knob audience taxonomy ──────────────────────────────────


@pytest.mark.parametrize("field_name", ["policy", "wcet_budget_us"])
def test_fsem1_cosmetic_chain_knobs_are_design_time(field_name: str) -> None:
    """policy + wcet_budget_us have NO C++ execution consumer (the chain ctor +
    _chain() read only `stages`), so they must NOT be audience('operator')."""
    extra = NavigationChainConfig.model_fields[field_name].json_schema_extra
    assert extra.get("audience") == "design_time", (
        f"{field_name} has no execution consumer; tagging it 'operator' is a "
        f"false promise (Rule #83 semantic-vs-structural reach)"
    )


def test_fsem1_stages_stays_operator() -> None:
    """`stages` DOES reach a real consumer (gnc_factories._chain → C++
    EstimatorChainNavigation), so it stays operator."""
    extra = NavigationChainConfig.model_fields["stages"].json_schema_extra
    assert extra.get("audience") == "operator"


# ── persist-wire parity (F-BE-1 family) ─────────────────────────────────────


@pytest.mark.parametrize(
    "field_name,alias",
    [
        ("k_alt_accel_mps2_per_m", "kAltAccelMps2PerM"),
        ("k_vz_accel_mps2_per_mps", "kVzAccelMps2PerMps"),
        ("k_gamma_accel", "kGammaAccel"),
    ],
)
def test_persist_wire_cruise_gains_present(field_name: str, alias: str) -> None:
    """The 3 cruise/glide accel-path gains must exist on the persist-wire so
    authoring them on Page 3.3 does not 422 the validate/sign path."""
    assert field_name in GuidanceConfig.model_fields
    assert GuidanceConfig.model_fields[field_name].alias == alias


# ── end-to-end: the program-model draft passes /api/gnc-config/validate ──────


def test_end_to_end_validate_accepts_program_guidance(client: TestClient) -> None:
    """The decisive F-BE-1 regression: a full GNC draft whose guidance is the
    program model must validate (valid=True), not 422 → isReady jam."""
    payload = default_gnc_config().model_dump(by_alias=True)
    # Swap the (legacy per_phase) default guidance for the frontend's
    # defaultGuidanceSpec() program shape.
    payload["guidance"] = {
        "program": [
            {"lawId": "pitch-program", "guard": "burnout"},
            {"lawId": "passthrough", "guard": "flight_phase_reached",
             "guardValue": 11},
            {"lawId": "apn", "guard": "manual"},
        ],
        "pnGain": 4.0,
    }
    r = client.post("/api/gnc-config/validate", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    # No guidance-scoped error may appear in the verdict.
    guidance_errors = [
        e for e in body.get("errors", [])
        if e.get("loc") and str(e["loc"][0]).startswith("guidance")
    ]
    assert not guidance_errors, f"guidance rejected: {guidance_errors}"
    assert body["valid"] is True, body


def test_end_to_end_validate_no_500_on_new_per_phase_laws(
    client: TestClient,
) -> None:
    """F-BE-2 regression: a legacy per_phase using ballistic/glide/cruise must
    return a 200 verdict, never a 500 (KeyError) — the endpoint's contract is
    'always 200, verdict in the body'."""
    payload = default_gnc_config().model_dump(by_alias=True)
    payload["guidance"] = {
        "perPhase": {"boost": "ballistic", "coast": "glide",
                     "terminal": "cruise"},
        "pnGain": 4.0,
    }
    r = client.post("/api/gnc-config/validate", json=payload)
    assert r.status_code == 200, r.text


# ── F-BE-1 (compile path) — _build_plan handles BOTH guidance models ─────────
#
# The persist-wire migration (F-BE-1) made GuidanceConfig.per_phase Optional so
# the program model could land. gnc_compile._build_plan still subscripted
# `g.per_phase["boost"]` directly, so a program-model draft hitting
# compile-to-sim (the Stage 3.7 Sign path) raised TypeError → HTTP 500. The
# _guidance_phase_laws projection closes that path and pins the shared
# program→3-bucket reduction contract (Rule #14).


def _seg(law: str, guard: str = "immediate", val: "float | None" = None):
    return GuidanceProgramSegment(law_id=law, guard=guard, guard_value=val)


def test_phase_laws_legacy_per_phase_unchanged() -> None:
    """Legacy dense per_phase still projects verbatim (no behavioural drift)."""
    assert _guidance_phase_laws(default_gnc_config().guidance) == (
        "pitch-program",
        "lambert",
        "apn",
    )


def test_phase_laws_three_segment_program_matches_per_phase() -> None:
    """A 3-segment program reduces to the same triple as the equivalent
    per_phase map — first→boost, middle→coast, last→terminal."""
    cfg = GuidanceConfig(
        program=[
            _seg("pitch-program", "altitude_above", 1000.0),
            _seg("lambert", "time_since_start", 5.0),
            _seg("apn", "immediate"),
        ],
        pn_gain=4.0,
    )
    assert _guidance_phase_laws(cfg) == ("pitch-program", "lambert", "apn")


def test_phase_laws_single_segment_is_terminal_only() -> None:
    cfg = GuidanceConfig(program=[_seg("apn", "immediate")], pn_gain=4.0)
    assert _guidance_phase_laws(cfg) == ("passthrough", "passthrough", "apn")


def test_phase_laws_two_segment_skips_coast() -> None:
    cfg = GuidanceConfig(
        program=[_seg("pitch-program", "time_since_start", 3.0), _seg("pn")],
        pn_gain=4.0,
    )
    assert _guidance_phase_laws(cfg) == ("pitch-program", "passthrough", "pn")


def test_phase_laws_four_segment_coast_is_second_segment() -> None:
    """Matches draftProgramToRec: coast = segs[1] for ≥3 segments (NOT the
    second-to-last), terminal = segs[-1]."""
    cfg = GuidanceConfig(
        program=[
            _seg("pitch-program", "altitude_above", 500.0),
            _seg("lambert", "time_since_start", 4.0),
            _seg("glide", "altitude_below", 8000.0),
            _seg("apn", "immediate"),
        ],
        pn_gain=4.0,
    )
    assert _guidance_phase_laws(cfg) == ("pitch-program", "lambert", "apn")


def test_end_to_end_compile_to_sim_accepts_program_guidance(
    client: TestClient,
) -> None:
    """The decisive F-BE-1 compile-path regression: a ready GNC config whose
    guidance is the program model must compile to a run plan (not 500). Pre-fix
    _build_plan subscripted g.per_phase["boost"] on a None per_phase → TypeError
    → HTTP 500 on the Stage 3.7 Sign operation."""
    payload = default_gnc_config().model_dump(by_alias=True)
    payload["guidance"] = {
        "program": [
            {"lawId": "pitch-program", "guard": "burnout"},
            {"lawId": "lambert", "guard": "flight_phase_reached",
             "guardValue": 11},
            {"lawId": "apn", "guard": "manual"},
        ],
        "pnGain": 4.0,
    }
    r = client.post("/api/gnc-config/compile-to-sim", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    # The compiled summary must reflect the projected terminal law.
    assert body.get("guidanceTerminal") == "apn" or "apn" in r.text, body


# ── F-BE-3 — two guidance-phase registries are intentional layers, not a fork ─
#
# GUIDANCE_PHASE_COMPAT (gnc_config) = HARD persist validator on wizard buckets
# {boost,coast,terminal}; keys == the GuidanceBackend Literal exactly.
# LAW_APPLICABLE_PHASES (gnc_factories) = SOFT run-wire advisory on design
# phases {boost,midcourse,terminal}; keys == GuidanceBackend MINUS the
# planning-only `lambert` (remaps to passthrough) PLUS the legacy flat run-wire
# alias `gravity-turn` (a pitch-program GravityTurn sub-mode accepted by
# RunRequest.guidance_backend — see test_run_endpoint_launcher_guidance_compat).
# These parity tests pin BOTH registries to the canonical GuidanceBackend so a
# new law forgotten in either, or a stray key in either, trips CI (Rule #23 /
# #84 / #102). J-GNC-STRUCT.1 (2026-06-29).

from m13_py.server.gnc_factories import LAW_APPLICABLE_PHASES  # noqa: E402

# Documented, intentional asymmetries between the two registries + the canon.
_LAMBERT_PLANNING_ALIAS = "lambert"        # in COMPAT + Literal; absent from advisory
_GRAVITY_TURN_LEGACY_ALIAS = "gravity-turn"  # in advisory; NOT a typed GuidanceBackend


def test_fbe3_compat_covers_exactly_guidance_backends() -> None:
    """The persist validator must cover EVERY typed GuidanceBackend and nothing
    else — a new enum value forgotten here would 422/500 on placement; a stray
    key would advertise a non-existent law."""
    assert set(GUIDANCE_PHASE_COMPAT) == set(GUIDANCE_BACKENDS), (
        f"GUIDANCE_PHASE_COMPAT drifted from the GuidanceBackend Literal: "
        f"extra={set(GUIDANCE_PHASE_COMPAT) - set(GUIDANCE_BACKENDS)} "
        f"missing={set(GUIDANCE_BACKENDS) - set(GUIDANCE_PHASE_COMPAT)}"
    )


def test_fbe3_law_applicable_covers_backends_minus_lambert_plus_gravity_turn() -> None:
    """The run-wire advisory must cover every steerable GuidanceBackend (so a
    misapplied law warns) EXCEPT the planning-only `lambert`, PLUS the legacy
    `gravity-turn` flat alias. Any other drift means a law that can be flown but
    is silently un-advised, or a stray advisory key."""
    expected = (set(GUIDANCE_BACKENDS) - {_LAMBERT_PLANNING_ALIAS}) | {
        _GRAVITY_TURN_LEGACY_ALIAS
    }
    assert set(LAW_APPLICABLE_PHASES) == expected, (
        f"LAW_APPLICABLE_PHASES drifted: "
        f"extra={set(LAW_APPLICABLE_PHASES) - expected} "
        f"missing={expected - set(LAW_APPLICABLE_PHASES)}"
    )


def test_fbe3_no_stray_keys_in_either_registry() -> None:
    """Every key in EITHER registry is a typed GuidanceBackend or one of the two
    documented aliases — catches a typo'd id added to one registry."""
    allowed = set(GUIDANCE_BACKENDS) | {
        _LAMBERT_PLANNING_ALIAS,
        _GRAVITY_TURN_LEGACY_ALIAS,
    }
    stray_compat = set(GUIDANCE_PHASE_COMPAT) - allowed
    stray_law = set(LAW_APPLICABLE_PHASES) - allowed
    assert not stray_compat, f"stray GUIDANCE_PHASE_COMPAT keys: {stray_compat}"
    assert not stray_law, f"stray LAW_APPLICABLE_PHASES keys: {stray_law}"


def test_fbe3_gravity_turn_is_legitimate_not_orphan() -> None:
    """F-BE-9 resolution (Rule #38 — verified, NOT a bug): `gravity-turn` is a
    legitimate legacy run-wire guidance alias (pitch-program GravityTurn mode),
    accepted by RunRequest.guidance_backend and advised by LAW_APPLICABLE_PHASES.
    It is intentionally NOT a typed GuidanceBackend (you can't place it in a
    per_phase/program bucket) and is intentionally ABSENT from the persist
    validator. This test pins that contract so a future cleanup doesn't wrongly
    delete it (which would break test_run_endpoint_launcher_guidance_compat)."""
    assert _GRAVITY_TURN_LEGACY_ALIAS in LAW_APPLICABLE_PHASES
    assert _GRAVITY_TURN_LEGACY_ALIAS not in GUIDANCE_PHASE_COMPAT
    assert _GRAVITY_TURN_LEGACY_ALIAS not in set(GUIDANCE_BACKENDS)
    # boost-phase guidance (free vertical-launch gravity turn).
    assert LAW_APPLICABLE_PHASES[_GRAVITY_TURN_LEGACY_ALIAS] == frozenset({"boost"})
