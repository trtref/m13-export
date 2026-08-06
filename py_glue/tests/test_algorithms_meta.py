"""Phase R3.0.2 — Tests for ``/api/gnc/backends/{kind}``.

Verifies:

* Every advertised backend has the required (value, label, availability,
  phases) fields with correctly-typed values.
* The vaporware tokens removed in J-R3.0.1 (``lyapunov``, ``kappa``)
  cannot reappear via this endpoint.
* The four critical guidance backends ship as ``available``.
* ``unavailable`` is **never** surfaced — entries are either removed or
  promoted, never shipped as grey-out placeholders (per VAPORWARE_AUDIT
  policy §7).
* All four kinds are covered (guidance, control, navigation, allocation).
* Unknown kinds 404 (FastAPI's path-Literal validation surfaces 422; the
  helper module's KeyError fallback is exercised separately).

@req SR-UX-100  Every backend entry surfaces an explicit availability
@req SR-GNC-007 Backends advertised in the UI must be backed by C++ classes
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

from m13_py.server.algorithms_meta import (  # noqa: E402
    all_kinds,
    get_catalog,
)
from m13_py.server.app import create_app  # noqa: E402


VALID_AVAILABILITY = {
    "available",
    "beta",
    "experimental",
    "deprecated",
    "unavailable",
}

# Tokens removed in J-R3.0.1; their reappearance is a regression.
FORBIDDEN_GUIDANCE_TOKENS = {"lyapunov", "kappa"}


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


# ---------------------------------------------------------------------------
# Endpoint shape + invariants
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["guidance", "control", "navigation", "allocation"])
def test_each_kind_returns_a_non_empty_list(client: TestClient, kind: str) -> None:
    r = client.get(f"/api/gnc/backends/{kind}")
    assert r.status_code == 200, r.text
    data = r.json()
    assert isinstance(data, list) and len(data) > 0, f"{kind} catalog must not be empty"


@pytest.mark.parametrize("kind", ["guidance", "control", "navigation", "allocation"])
def test_every_entry_has_required_fields(client: TestClient, kind: str) -> None:
    r = client.get(f"/api/gnc/backends/{kind}")
    assert r.status_code == 200
    for entry in r.json():
        assert "value" in entry, f"missing 'value' in {entry}"
        assert "label" in entry, f"missing 'label' in {entry}"
        assert "availability" in entry, f"missing 'availability' in {entry}"
        assert "phases" in entry, f"missing 'phases' in {entry}"
        assert isinstance(entry["value"], str) and entry["value"]
        assert isinstance(entry["label"], str) and entry["label"]
        assert entry["availability"] in VALID_AVAILABILITY, (
            f"{entry['value']} has invalid availability '{entry['availability']}'"
        )
        assert isinstance(entry["phases"], list)
        for p in entry["phases"]:
            assert isinstance(p, str)


# ---------------------------------------------------------------------------
# Vaporware policy
# ---------------------------------------------------------------------------


def test_no_lyapunov_or_kappa_in_guidance(client: TestClient) -> None:
    """The two backends removed in J-R3.0.1 must not reappear here."""
    r = client.get("/api/gnc/backends/guidance")
    assert r.status_code == 200
    values = {e["value"] for e in r.json()}
    for token in FORBIDDEN_GUIDANCE_TOKENS:
        assert token not in values, (
            f"{token!r} reappeared in guidance catalog. Per "
            f".windsurfrules Rule #1 (Backend-First) and the R3.0 "
            f"vaporware cleanup, this backend has no C++ class — "
            f"don't ship it."
        )


def test_validated_guidance_backends_are_present(client: TestClient) -> None:
    """The wizard MUST be able to offer the validated backends."""
    r = client.get("/api/gnc/backends/guidance")
    values = {e["value"] for e in r.json()}
    for required in {"passthrough", "pn", "apn", "lambert"}:
        assert required in values, f"guidance backend {required!r} missing"


def test_guidance_exposes_applicable_actuators_from_gated_ssot(
    client: TestClient,
) -> None:
    """Rule #18 (actuator dimension) / J-R7.GUID-ACTUATOR-UI.

    The endpoint surfaces ``applicable_actuators`` so the Stage 3.3 picker can
    show the guidance↔allocator requirement BEFORE the run (the symmetry gap with
    the spin grey-out). It must come from the SAME gated dict the run-time warning
    uses (``_warnings._GUIDANCE_REQUIRED_ACTUATOR``, kept ↔ MDB.yaml by
    ``check_actuator_applicability.py``) — no third copy (Rule #23/#14). This
    asserts the endpoint exactly mirrors that dict (bang-bang restricted to
    rcs/blended; the agnostic laws empty).
    """
    from m13_py.server._warnings import _GUIDANCE_REQUIRED_ACTUATOR

    r = client.get("/api/gnc/backends/guidance")
    assert r.status_code == 200
    by_id = {e["value"]: e for e in r.json()}

    # Every guidance entry carries the field (empty ⇒ actuator-agnostic).
    for entry in by_id.values():
        assert "applicable_actuators" in entry, entry
        assert isinstance(entry["applicable_actuators"], list)

    # Restricted laws mirror the gated SSOT exactly.
    for law, required in _GUIDANCE_REQUIRED_ACTUATOR.items():
        assert law in by_id, f"gated law {law!r} missing from catalog"
        assert by_id[law]["applicable_actuators"] == sorted(required), (
            f"{law}: endpoint {by_id[law]['applicable_actuators']} != "
            f"gated SSOT {sorted(required)}"
        )

    # bang-bang is the founding restricted law (Wertz §18.6 RCS).
    assert by_id["bang-bang"]["applicable_actuators"] == ["blended", "rcs"]
    # Continuous laws are actuator-agnostic (any allocator realizes them).
    for agnostic in ("pn", "apn", "pure-pursuit", "passthrough"):
        assert by_id[agnostic]["applicable_actuators"] == []


def test_guidance_exposes_design_phases_from_law_applicable_phases(
    client: TestClient,
) -> None:
    """J-APE design-regime SSOT parity (Rule #14 / Rule #23).

    The endpoint surfaces ``design_phases`` — the {boost,midcourse,terminal}
    phases each guidance law was DESIGNED for — so the Stage 3.3 per-segment
    misapplied-guidance advisory consumes the EXACT same SSOT + vocabulary as
    the run-time warning (``_warnings.collect_misapplied_guidance_warnings``).
    It must mirror ``gnc_factories.LAW_APPLICABLE_PHASES`` exactly — no second
    copy. This is DISTINCT from the wizard-bucket ``phases`` field
    ({boost,coast,terminal}); mixing the two mis-flagged valid programs.
    """
    from m13_py.server.gnc_factories import LAW_APPLICABLE_PHASES

    r = client.get("/api/gnc/backends/guidance")
    assert r.status_code == 200
    by_id = {e["value"]: e for e in r.json()}

    _LAW_PHASE_VOCAB = {"boost", "midcourse", "terminal"}

    # Every guidance entry carries the field (empty ⇒ no design-regime declared).
    for entry in by_id.values():
        assert "design_phases" in entry, entry
        assert isinstance(entry["design_phases"], list)
        for p in entry["design_phases"]:
            assert isinstance(p, str)
            assert p in _LAW_PHASE_VOCAB, (
                f"{entry['value']}: design_phases carries non-law-phase {p!r} — "
                f"the wizard-bucket vocabulary ('coast') must never leak here."
            )

    # Every catalog entry mirrors the design-regime SSOT exactly. A law absent
    # from LAW_APPLICABLE_PHASES (e.g. the `lambert` planning alias) ⇒ empty.
    for law, entry in by_id.items():
        expected = sorted(LAW_APPLICABLE_PHASES.get(law, ()))
        assert entry["design_phases"] == expected, (
            f"{law}: endpoint design_phases={entry['design_phases']} != "
            f"LAW_APPLICABLE_PHASES {expected}"
        )

    # lambert is a design-time planner (absent from the design registry) ⇒ empty
    # ⇒ the advisory never pre-judges it.
    assert by_id["lambert"]["design_phases"] == []
    # pn is a terminal/midcourse homing law (Zarchan) — sanity anchor.
    assert by_id["pn"]["design_phases"] == sorted(LAW_APPLICABLE_PHASES["pn"])


def test_guidance_exposes_executable_output_contracts(
    client: TestClient,
) -> None:
    """The primary MDB endpoint must carry the same command contract used by
    the run validator, so Stage 3 cannot offer a handoff that /api/runs rejects.

    This is deliberately exhaustive over every guidance law: adding a future
    law with missing metadata must fail here instead of re-opening the
    crossfade fail-open gap.
    """
    from m13_py.server.guidance_reference_contracts import contracts

    r = client.get("/api/gnc/backends/guidance")
    assert r.status_code == 200, r.text
    by_id = {entry["value"]: entry for entry in r.json()}
    executable = contracts()

    assert set(by_id) == set(executable)
    for law_id, contract in executable.items():
        entry = by_id[law_id]
        assert entry["guidance_possible_output_domains"] == list(
            contract.possible_output_domains
        )
        assert entry["guidance_output_composition"] == (
            contract.possible_output_composition
        )
        assert entry["guidance_default_output_domains"] == list(
            contract.default_output_domains
        )
        assert entry["guidance_default_output_composition"] == (
            contract.default_output_composition
        )
        assert entry["guidance_default_reference_output_domains"] == list(
            contract.default_reference_output_domains
        )
        assert entry["guidance_reference_epoch"] == contract.reference_epoch
        assert entry["guidance_preactivation_policy"] == (
            contract.preactivation_policy
        )
        assert entry["guidance_reset_policy"] == contract.reset_policy
        assert entry["guidance_required_inputs"] == list(contract.required_inputs)
        assert entry["normative_quantities"] == list(
            contract.normative_quantities
        )

    # Founding regression: both are alternatives, therefore never crossfade-
    # compatible under the run validator's identical single/compound rule.
    assert by_id["boost-alt-hold"][
        "guidance_default_output_composition"
    ] == "alternatives"
    assert by_id["pn-biased"][
        "guidance_default_output_composition"
    ] == "alternatives"


def test_primary_and_rich_guidance_endpoints_have_contract_parity(
    client: TestClient,
) -> None:
    """The MDB-first endpoint consumed by Stage 3 and the rich registry
    fallback must expose bit-for-bit identical guidance contract metadata.
    """
    primary_response = client.get("/api/gnc/backends/guidance")
    rich_response = client.get("/api/algorithms/list?kind=guidance")
    assert primary_response.status_code == 200, primary_response.text
    assert rich_response.status_code == 200, rich_response.text

    primary = {entry["value"]: entry for entry in primary_response.json()}
    rich = {entry["id"]: entry for entry in rich_response.json()}
    assert set(primary) == set(rich)

    contract_fields = (
        "guidance_possible_output_domains",
        "guidance_output_composition",
        "guidance_default_output_domains",
        "guidance_default_output_composition",
        "guidance_reference_output_domains",
        "guidance_default_reference_output_domains",
        "guidance_reference_role",
        "guidance_reference_epoch",
        "guidance_preactivation_policy",
        "guidance_reset_policy",
        "guidance_required_inputs",
        "normative_quantities",
    )
    for law_id in primary:
        for field in contract_fields:
            assert primary[law_id][field] == rich[law_id][field], (
                f"{law_id}.{field}: MDB primary={primary[law_id][field]!r} "
                f"!= rich registry={rich[law_id][field]!r}"
            )


def test_primary_control_endpoint_exposes_executable_input_contracts(
    client: TestClient,
) -> None:
    """The UI's MDB-first path must not drop controller command metadata."""
    from m13_py.server.guidance_reference_contracts import control_contracts

    response = client.get("/api/gnc/backends/control")
    assert response.status_code == 200, response.text
    by_id = {entry["value"]: entry for entry in response.json()}
    executable = control_contracts()
    assert set(by_id) == set(executable)

    for control_id, contract in executable.items():
        entry = by_id[control_id]
        assert entry["control_guidance_input_domains"] == list(
            contract.possible_input_domains
        )
        assert entry["control_guidance_input_priority"] == list(
            contract.input_priority
        )
        assert entry["control_default_guidance_input_domains"] == list(
            contract.default_input_domains
        )
        assert entry["control_guidance_compound_input_domains"] == list(
            contract.possible_compound_input_domains
        )
        assert entry[
            "control_default_guidance_compound_input_domains"
        ] == list(contract.default_compound_input_domains)

    assert by_id["dynamic-inversion"][
        "control_default_guidance_input_domains"
    ] == ["angular_acceleration_body"]


def test_run_contract_rejects_boost_alt_hold_to_pn_biased_crossfade() -> None:
    """Founding UI/runtime parity regression: both laws expose alternatives,
    so the authoritative RunRequest validator must reject their crossfade.
    """
    from pydantic import ValidationError

    from m13_py.server.schemas import RunRequest

    with pytest.raises(ValidationError, match="crossfade is incompatible"):
        RunRequest(
            guidance_program=[
                {
                    "law_id": "boost-alt-hold",
                    "guard": "time_since_start",
                    "guard_value": 15.0,
                },
                {
                    "law_id": "pn-biased",
                    "guard": "immediate",
                    "handoff_type": "crossfade",
                    "handoff_duration_s": 0.5,
                },
            ]
        )


def test_run_contract_accepts_identical_single_domain_crossfade() -> None:
    """The parity guard must not over-disable a genuinely compatible pair."""
    from m13_py.server.schemas import RunRequest

    request = RunRequest(
        guidance_program=[
            {
                "law_id": "ballistic",
                "guard": "time_since_start",
                "guard_value": 15.0,
            },
            {
                "law_id": "pitch-program",
                "guard": "immediate",
                "handoff_type": "crossfade",
                "handoff_duration_s": 0.5,
            },
        ]
    )
    assert request.guidance_program[1].handoff_type == "crossfade"


def test_non_guidance_kinds_have_empty_design_phases(client: TestClient) -> None:
    """The design-regime advisory is guidance-only — control/nav/allocation
    rows carry an empty ``design_phases`` (they have no phase concept)."""
    for kind in ("control", "navigation", "allocation"):
        r = client.get(f"/api/gnc/backends/{kind}")
        assert r.status_code == 200
        for entry in r.json():
            assert entry.get("design_phases", []) == [], (
                f"{kind}/{entry['value']} should have no design-regime phases"
            )


def test_guidance_exposes_runtime_backend_for_planning_aliases(
    client: TestClient,
) -> None:
    """Rule #16 transparency / J-R7.GUID-PLAN-ALIAS.

    A design-time PLANNING ALIAS (today only ``lambert``) runs as a DIFFERENT
    runtime law (``passthrough`` — the Lambert transfer is solved offline in
    Stage 2.6, so the runtime ballistic coast applies no active steering). The
    endpoint surfaces ``runtime_backend`` so the Stage 3.3 picker can show the
    remap INLINE, not only in the tooltip. It must mirror the gated SSOT
    ``gnc_factories._GUIDANCE_PLANNING_TO_RUNTIME`` exactly — no second copy
    (Rule #23). Non-alias laws carry ``runtime_backend == null`` (run as self).
    """
    from m13_py.server.gnc_factories import _GUIDANCE_PLANNING_TO_RUNTIME

    r = client.get("/api/gnc/backends/guidance")
    assert r.status_code == 200
    by_id = {e["value"]: e for e in r.json()}

    # Every guidance entry carries the field (null ⇒ runs as itself).
    for entry in by_id.values():
        assert "runtime_backend" in entry, entry

    # Planning aliases mirror the gated SSOT exactly.
    for alias, runtime in _GUIDANCE_PLANNING_TO_RUNTIME.items():
        assert alias in by_id, f"planning alias {alias!r} missing from catalog"
        assert by_id[alias]["runtime_backend"] == runtime, (
            f"{alias}: endpoint runtime_backend={by_id[alias]['runtime_backend']!r} "
            f"!= gated SSOT {runtime!r}"
        )

    # lambert is the founding alias (Stage 2.6 offline transfer → passthrough).
    assert by_id["lambert"]["runtime_backend"] == "passthrough"
    # Laws that run as themselves carry null (no inline "runs as X" marker).
    for self_run in ("pn", "apn", "pitch-program", "passthrough", "bang-bang"):
        assert by_id[self_run]["runtime_backend"] is None


def test_non_guidance_kinds_have_null_runtime_backend(client: TestClient) -> None:
    """The planning-alias remap is guidance-only — control/nav/allocation rows
    carry ``runtime_backend == null`` (they always run as themselves)."""
    for kind in ("control", "navigation", "allocation"):
        r = client.get(f"/api/gnc/backends/{kind}")
        assert r.status_code == 200
        for entry in r.json():
            assert entry.get("runtime_backend") is None, (
                f"{kind}/{entry['value']} must run as itself"
            )


def test_non_guidance_kinds_have_empty_applicable_actuators(
    client: TestClient,
) -> None:
    """The actuator requirement is guidance-only — control/nav/allocation rows
    carry an empty list (the run-time map is guidance-keyed)."""
    for kind in ("control", "navigation", "allocation"):
        r = client.get(f"/api/gnc/backends/{kind}")
        assert r.status_code == 200
        for entry in r.json():
            assert entry.get("applicable_actuators", []) == [], (
                f"{kind}/{entry['value']} should be actuator-agnostic"
            )


def test_no_unavailable_surfaced_to_ui(client: TestClient) -> None:
    """``unavailable`` entries must NOT reach the wizard.

    Policy (VAPORWARE_AUDIT.md §7): if a backend has no C++ class,
    delete the entry — don't ship a grey-out placeholder. The UI
    grey-out is reserved for ``deprecated`` (kept for migration only).
    """
    for kind in ("guidance", "control", "navigation", "allocation"):
        r = client.get(f"/api/gnc/backends/{kind}")
        for entry in r.json():
            assert entry["availability"] != "unavailable", (
                f"{kind}/{entry['value']} is 'unavailable' — remove "
                f"the entry instead of shipping it as grey-out."
            )


# ---------------------------------------------------------------------------
# Helper module behaviour
# ---------------------------------------------------------------------------


def test_get_catalog_rejects_unknown_kind() -> None:
    with pytest.raises(KeyError):
        get_catalog("not-a-real-kind")


def test_all_kinds_matches_path_literal() -> None:
    assert set(all_kinds()) == {"guidance", "control", "navigation", "allocation"}


def test_endpoint_unknown_kind_is_422() -> None:
    """FastAPI's path-Literal validation rejects unknown kinds with 422."""
    client = TestClient(create_app())
    r = client.get("/api/gnc/backends/notakind")
    # FastAPI returns 422 for path validation failures by default.
    assert r.status_code == 422


# ---------------------------------------------------------------------------
# Static-catalog ↔ Pydantic Literal parity
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# GAP-1 (Rule #16 runtime-reach) — navigation `runnable` flag parity
# ---------------------------------------------------------------------------


def test_navigation_runnable_flag_matches_run_pipeline(client: TestClient) -> None:
    """The picker must only let the operator pick a nav backend the run
    pipeline can actually build. ``BackendEntry.runnable`` is derived from
    ``gnc_factories.RUNNABLE_NAVIGATION_BACKENDS`` (the same set
    ``build_navigation_backend`` accepts). The native chain is runnable;
    mht/factor-graph remain visible but disabled with an explicit reason.
    """
    from m13_py.server.gnc_factories import RUNNABLE_NAVIGATION_BACKENDS

    r = client.get("/api/gnc/backends/navigation")
    assert r.status_code == 200, r.text
    entries = {e["value"]: e for e in r.json()}

    for value, entry in entries.items():
        expected = value in RUNNABLE_NAVIGATION_BACKENDS
        assert entry["runnable"] is expected, (
            f"navigation/{value}: runnable={entry['runnable']} but "
            f"expected {expected} (RUNNABLE_NAVIGATION_BACKENDS)"
        )
        if expected:
            assert entry["reason"] is None
        else:
            # Non-runnable picks MUST carry an honest reason for the grey-out.
            assert entry["reason"], f"navigation/{value} greyed with no reason"

    # The known non-runnable nav backends are catalogued (available) yet
    # not selectable as the primary estimator — the exact GAP-1 scenario.
    # Note: "chain" was promoted to runnable in F-CPP-4 (EstimatorChainNavigation).
    for nid in ("mht", "factor-graph"):
        assert nid in entries, f"{nid} missing from navigation catalog"
        assert entries[nid]["runnable"] is False

    assert entries["chain"]["runnable"] is True


def test_navigation_registry_exposes_sim_flight_and_chain_child_roles(
    client: TestClient,
) -> None:
    from m13_py.server.gnc_config import CHAIN_CHILD_BACKENDS
    from m13_py.server.gnc_factories import (
        FLIGHT_RUNNABLE_NAVIGATION_BACKENDS,
        RUNNABLE_NAVIGATION_BACKENDS,
    )

    response = client.get("/api/gnc/backends/navigation")
    assert response.status_code == 200, response.text
    entries = {entry["value"]: entry for entry in response.json()}
    for backend, entry in entries.items():
        assert entry["flight_runnable"] is (
            backend in FLIGHT_RUNNABLE_NAVIGATION_BACKENDS
        )
        assert entry["chain_child"] is (backend in CHAIN_CHILD_BACKENDS)

    assert entries["chain"]["runnable"] is True
    assert entries["chain"]["flight_runnable"] is False
    assert set(CHAIN_CHILD_BACKENDS) <= RUNNABLE_NAVIGATION_BACKENDS


def test_non_runnable_nav_backends_raise_in_factory() -> None:
    """The run pipeline rejects every non-runnable nav id — this is the 422
    path app.py wraps. Pins the contract the picker now guards against."""
    from m13_py.server.gnc_factories import (
        NAV_NON_RUNNABLE_REASON,
        RUNNABLE_NAVIGATION_BACKENDS,
        build_navigation_backend,
    )

    for nid in NAV_NON_RUNNABLE_REASON:
        assert nid not in RUNNABLE_NAVIGATION_BACKENDS
        with pytest.raises(ValueError):
            build_navigation_backend(nid)

    # Sanity: every runnable id still builds (no over-greying regression).
    for rid in RUNNABLE_NAVIGATION_BACKENDS:
        assert build_navigation_backend(rid) is not None


def test_control_runnable_flag_matches_run_pipeline(client: TestClient) -> None:
    """Design-time controls remain visible but cannot masquerade as runnable."""
    from m13_py.server.gnc_factories import (
        CONTROL_NON_RUNNABLE_REASON,
        RUNNABLE_CONTROL_BACKENDS,
    )

    response = client.get("/api/gnc/backends/control")
    assert response.status_code == 200, response.text
    entries = {entry["value"]: entry for entry in response.json()}

    for value, entry in entries.items():
        expected = value in RUNNABLE_CONTROL_BACKENDS
        assert entry["runnable"] is expected, value
        if expected:
            assert entry["reason"] is None
        else:
            assert entry["reason"] == CONTROL_NON_RUNNABLE_REASON[value]

    assert entries["adaptive"]["runnable"] is False
    assert "SISO design-time tool" in entries["adaptive"]["reason"]


def test_guidance_and_allocation_default_runnable(client: TestClient) -> None:
    """Kinds with no documented runtime exclusions remain fully runnable."""
    for kind in ("guidance", "allocation"):
        r = client.get(f"/api/gnc/backends/{kind}")
        for entry in r.json():
            assert entry["runnable"] is True, f"{kind}/{entry['value']}"
            assert entry["reason"] is None


def test_guidance_catalog_matches_GuidanceBackend_literal() -> None:
    """Every backend in the catalog MUST be in ``GuidanceBackend`` and
    vice-versa — the UI dropdown and the schema cannot drift apart."""
    from typing import get_args

    from m13_py.server.gnc_config import GuidanceBackend

    catalog_values = {e.value for e in get_catalog("guidance")}
    schema_values = set(get_args(GuidanceBackend))
    assert catalog_values == schema_values, (
        f"guidance catalog ↔ GuidanceBackend Literal drift: "
        f"only-in-catalog={catalog_values - schema_values}, "
        f"only-in-schema={schema_values - catalog_values}"
    )
