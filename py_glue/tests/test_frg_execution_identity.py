"""J-FRG-CLOSED-LOOP-BACKEND-PARITY (Phase 3) — execution-identity unit tests.

PLANS/FUSED_RESERVE_GNC/00_FUSED_RESERVE_GNC_PLAN.md §2.3(11)/§4.4/§11.3.
Covers Rule #73/#89 (run-result identity from execution, not request echo),
Rule #13 (fail-closed when the reserve authority never executed), and the
single shared closed-loop predicate (REST↔WS parity).
"""

import pytest
from fastapi import HTTPException

from m13_py.server.frg_execution import (
    FUSED_RESERVE_MODE,
    build_frg_execution,
    frg_config_hash,
    requires_closed_loop,
)


class _Sample:
    """Duck-typed C++ GncTraceSample (only the two fields the helper reads)."""

    def __init__(self, guidance_fired: bool = True, direct: bool = False) -> None:
        self.guidance_fired = guidance_fired
        self.guidance_has_fin_cmd_direct = direct


class _Runner:
    def __init__(self, samples) -> None:
        self.trace = list(samples)


class _Enum:
    """Duck-typed pybind enum with a ``.name`` attribute."""

    def __init__(self, name: str) -> None:
        self.name = name


class _Contract:
    def __init__(self, domain: str = "DirectFin", composition: str = "Single") -> None:
        self.output_domain = _Enum(domain)
        self.output_composition = _Enum(composition)


class _Guidance:
    """Duck-typed C++ FusedGnc instance (name property + execution_contract)."""

    def __init__(
        self,
        name: str = "fused-reserve",
        domain: str = "DirectFin",
        composition: str = "Single",
    ) -> None:
        self._name = name
        self._contract = _Contract(domain, composition)

    @property
    def name(self) -> str:
        return self._name

    def execution_contract(self) -> _Contract:
        return self._contract


class _RefPkg:
    def __init__(self, artifact_sha256: str) -> None:
        self.artifact_sha256 = artifact_sha256

    def model_dump(self, mode: str = "json", by_alias: bool = True):
        return {"artifactSha256": self.artifact_sha256}


class _Req:
    def __init__(
        self,
        gnc_mode="fused_reserve",
        preset="rocket_canard_warhead_raj",
        frg_params=None,
        launch_latitude_deg=15.333333,
        guidance_reference_package=None,
    ) -> None:
        self.gnc_mode = gnc_mode
        self.preset = preset
        self.frg_params = frg_params
        self.launch_latitude_deg = launch_latitude_deg
        self.guidance_reference_package = guidance_reference_package


# --------------------------------------------------------------------------
# requires_closed_loop — the single mode-only guarantee.
# --------------------------------------------------------------------------
def test_requires_closed_loop_true_for_fused_reserve():
    assert requires_closed_loop(_Req(gnc_mode=FUSED_RESERVE_MODE)) is True


def test_requires_closed_loop_false_for_separated():
    assert requires_closed_loop(_Req(gnc_mode="separated")) is False


def test_requires_closed_loop_false_for_none():
    assert requires_closed_loop(_Req(gnc_mode=None)) is False


# --------------------------------------------------------------------------
# build_frg_execution — None on non-reserve runs (Rule #36).
# --------------------------------------------------------------------------
def test_build_returns_none_for_separated_run():
    assert build_frg_execution(_Req(gnc_mode="separated"), _Runner([_Sample()])) is None


# --------------------------------------------------------------------------
# Execution-derived identity from the trace (Rule #73/#89).
# --------------------------------------------------------------------------
def test_build_reserve_direct_fin_identity():
    runner = _Runner([_Sample(True, False), _Sample(True, True), _Sample(True, True)])
    out = build_frg_execution(_Req(), runner, _Guidance())
    assert out is not None
    assert out.requested_mode == FUSED_RESERVE_MODE
    assert out.executed_mode == FUSED_RESERVE_MODE
    assert out.topology == "FusedDirectFin"
    assert out.authority_owner == "fused_gnc_core"
    assert out.has_fin_cmd_direct is True
    assert out.direct_fin_sample_count == 2
    assert out.gnc_sample_count == 3
    assert out.verified_from_trace is True
    assert len(out.frg_config_hash) == 64
    # C++ instance read-back (§4.4) corroborates the trace-derived mode.
    assert out.core_name == "fused-reserve"
    assert out.core_output_domain == "DirectFin"
    assert out.core_output_composition == "Single"
    assert out.core_contract_verified is True


def test_build_core_fields_none_when_no_guidance():
    """No instance to read back ⇒ core fields None, contract unverified (no raise)."""
    out = build_frg_execution(_Req(), _Runner([_Sample(True, True)]))
    assert out is not None
    assert out.executed_mode == FUSED_RESERVE_MODE
    assert out.core_name is None
    assert out.core_output_domain is None
    assert out.core_contract_verified is False


def test_build_fails_closed_on_core_contract_mismatch():
    """A fused run whose executed core is NOT fused-reserve DirectFin ⇒ 422."""
    runner = _Runner([_Sample(True, True)])
    wrong_core = _Guidance(name="pn", domain="AccelerationNed", composition="Single")
    with pytest.raises(HTTPException) as excinfo:
        build_frg_execution(_Req(), runner, wrong_core)
    assert excinfo.value.status_code == 422
    assert excinfo.value.detail["error"] == "frg_execution_core_contract_mismatch"
    assert excinfo.value.detail["core_name"] == "pn"
    assert excinfo.value.detail["core_output_domain"] == "AccelerationNed"


# --------------------------------------------------------------------------
# Fail-closed: requested reserve, guidance ran, but the core never owned fins.
# --------------------------------------------------------------------------
def test_build_fails_closed_when_guidance_ran_without_direct_fin():
    runner = _Runner([_Sample(True, False), _Sample(True, False)])
    with pytest.raises(HTTPException) as excinfo:
        build_frg_execution(_Req(), runner)
    assert excinfo.value.status_code == 422
    assert excinfo.value.detail["error"] == "frg_execution_authority_absent"
    assert excinfo.value.detail["guidance_fired_sample_count"] == 2
    assert excinfo.value.detail["direct_fin_sample_count"] == 0


def test_build_inactive_when_guidance_never_fired():
    runner = _Runner([_Sample(False, False), _Sample(False, False)])
    out = build_frg_execution(_Req(), runner)
    assert out.executed_mode == "inactive"
    assert out.authority_owner == "none"
    assert out.has_fin_cmd_direct is False
    assert out.verified_from_trace is True


def test_build_unknown_when_no_runner_trace():
    out = build_frg_execution(_Req(), None)
    assert out.executed_mode == "unknown"
    assert out.topology == "unknown"
    assert out.verified_from_trace is False
    assert out.gnc_sample_count == 0
    assert out.direct_fin_sample_count == 0


# --------------------------------------------------------------------------
# Config-hash identity (Rule #67) — deterministic + input-sensitive.
# --------------------------------------------------------------------------
def test_config_hash_deterministic():
    req = _Req()
    assert frg_config_hash(req) == frg_config_hash(req)


def test_config_hash_changes_with_launch_latitude():
    assert frg_config_hash(_Req(launch_latitude_deg=15.0)) != frg_config_hash(
        _Req(launch_latitude_deg=20.0)
    )


def test_config_hash_changes_with_preset():
    assert frg_config_hash(_Req(preset="rocket_a")) != frg_config_hash(
        _Req(preset="rocket_b")
    )


def test_reference_package_artifact_sha_is_echoed():
    sha = "a" * 64
    out = build_frg_execution(
        _Req(guidance_reference_package=_RefPkg(sha)),
        _Runner([_Sample(True, True)]),
    )
    assert out.reference_package_artifact_sha256 == sha


# --------------------------------------------------------------------------
# REST↔WS parity: identical request + identical trace ⇒ identical block.
# --------------------------------------------------------------------------
def test_rest_ws_parity_identical_block():
    req = _Req(guidance_reference_package=_RefPkg("b" * 64))
    samples = [_Sample(True, True), _Sample(True, False)]
    rest = build_frg_execution(req, _Runner(samples), _Guidance())
    ws = build_frg_execution(req, _Runner(samples), _Guidance())
    assert rest.model_dump() == ws.model_dump()
    assert rest.core_contract_verified is True
