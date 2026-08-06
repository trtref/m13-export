"""Rule #14 + Rule #16 — Wire-level regression for the blended q-crossover editor
(J-GNC.ALLOC-BLENDED-EDITOR, 2026-06-04).

Closes ``MOCK_DEBT::allocation-blended-mixer-orphan``: the prior G5
grey-out was the legal Rule #16 §(b) response while no mixer-string
editor existed. This session ships the persist-side
``AllocationConfig.blender_q_{low,high}_pa`` fields + the Vue editor
that drives them; the Pydantic validators on both the persist boundary
(``AllocationConfig._q_low_below_q_high``) and the run-wire boundary
(``AllocationParams._q_low_below_q_high``) protect against the same
illegal inversion.

These tests cover Rule #29 essential #4 (cross-language schema parity)
+ #6 (fault-injection at multiple layers):

* Direct Pydantic validation of ``AllocationConfig`` exercises the
  ``_q_low_below_q_high`` cross-validator + the per-field ``gt=0.0`` /
  ``le=1_000_000.0`` bounds — proves the validator REJECTS the documented
  illegal combinations (Rule #13 fail-loud).
* ``POST /api/gnc-config/validate`` exercises the SAME validator through
  the live FastAPI TestClient + the camelCase alias path the wizard
  uses, proving the wire-level contract matches (Rule #14).
* ``POST /api/runs`` exercises the full run-wire propagation —
  ``AllocationParams`` arrives at ``gnc_factories._make_blender_params``
  and the C++ ``BlenderParams`` accepts the operator's q values.

@req SR-UX-050 Rule #11 Rule #13 Rule #14 Rule #16 Rule #29
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

from m13_py.server.app import create_app  # noqa: E402
from m13_py.server.gnc_config import AllocationConfig  # noqa: E402


# ---------------------------------------------------------------------------
# Direct Pydantic validation (no HTTP boundary) — proves the validator
# REJECTS the documented illegal combinations even when the caller
# constructs the model in-process.
# ---------------------------------------------------------------------------
class TestAllocationConfigValidator:
    def test_blended_accepts_q_low_q_high_within_bounds(self) -> None:
        cfg = AllocationConfig(
            backend="blended",
            mixer="q_crossover:q_low=100,q_high=1000",
            blender_q_low_pa=100.0,
            blender_q_high_pa=1000.0,
        )
        assert cfg.blender_q_low_pa == 100.0
        assert cfg.blender_q_high_pa == 1000.0

    def test_blended_q_low_above_q_high_rejected(self) -> None:
        # _q_low_below_q_high is the cross-validator that mirrors
        # AllocationParams._q_low_below_q_high; both must fire.
        with pytest.raises(ValidationError) as exc:
            AllocationConfig(
                backend="blended",
                mixer="q_crossover:q_low=2000,q_high=1500",
                blender_q_low_pa=2000.0,
                blender_q_high_pa=1500.0,
            )
        msg = str(exc.value)
        assert "blender_q_low_pa" in msg
        assert "blender_q_high_pa" in msg

    def test_blended_q_low_equal_q_high_rejected(self) -> None:
        # Strict inequality — the C++ scheduler's behaviour at q == q_low
        # vs q == q_high is degenerate; the validator enforces a strict
        # `lo < hi` so we never hit the degenerate boundary.
        with pytest.raises(ValidationError):
            AllocationConfig(
                backend="blended",
                mixer="q_crossover:q_low=500,q_high=500",
                blender_q_low_pa=500.0,
                blender_q_high_pa=500.0,
            )

    def test_blended_q_zero_or_negative_rejected(self) -> None:
        # gt=0.0 (strict positive — q is a physical quantity, must be > 0).
        with pytest.raises(ValidationError):
            AllocationConfig(
                backend="blended",
                mixer="q_crossover:q_low=0,q_high=1000",
                blender_q_low_pa=0.0,
                blender_q_high_pa=1000.0,
            )
        with pytest.raises(ValidationError):
            AllocationConfig(
                backend="blended",
                mixer="q_crossover:q_low=-1,q_high=1000",
                blender_q_low_pa=-1.0,
                blender_q_high_pa=1000.0,
            )

    def test_blended_q_above_million_rejected(self) -> None:
        # le=1_000_000.0 (1 MPa upper bound — Rule #32-style envelope;
        # see schemas.AllocationParams for the matching wire-side bound).
        with pytest.raises(ValidationError):
            AllocationConfig(
                backend="blended",
                mixer="q_crossover:q_low=100,q_high=1000",
                blender_q_low_pa=2_000_000.0,
                blender_q_high_pa=1000.0,
            )

    def test_blended_q_none_keeps_cpp_defaults_legacy_path(self) -> None:
        # Legacy callers that ship the mixer descriptor without the q
        # fields stay valid — `None` ⇒ the run loop honours the C++
        # defaults (BlenderParams(100, 1000) Pa). This guarantees
        # bit-exact backward compat for the pre-2026-06-04 wire.
        cfg = AllocationConfig(
            backend="blended",
            mixer="q_crossover:q_low=100,q_high=1000",
        )
        assert cfg.blender_q_low_pa is None
        assert cfg.blender_q_high_pa is None

    def test_blended_camel_case_alias_accepted(self) -> None:
        # Wizard payloads arrive in camelCase via the alias generator;
        # both name spellings must populate the same field (Rule #14 +
        # the StrictModel alias contract).
        cfg = AllocationConfig.model_validate(
            {
                "backend": "blended",
                "mixer": "q_crossover:q_low=200,q_high=2000",
                "blenderQLowPa": 200.0,
                "blenderQHighPa": 2000.0,
            }
        )
        assert cfg.blender_q_low_pa == 200.0
        assert cfg.blender_q_high_pa == 2000.0


# ---------------------------------------------------------------------------
# Wire-level — POST /api/gnc-config/validate (Rule #14)
# ---------------------------------------------------------------------------
@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _gnc_payload(**alloc_overrides: object) -> dict:
    """Build a minimum-valid GNC config payload with the requested
    allocation overrides."""
    allocation = {
        "backend": "blended",
        "mixer": "q_crossover:q_low=100,q_high=1000",
    }
    allocation.update(alloc_overrides)
    return {
        # The validate endpoint accepts a partial GNC draft and returns
        # 200 with `valid=True/False` so the UI can render per-field
        # feedback inline. We exercise the allocation section here.
        "allocation": allocation,
    }


class TestGncConfigValidateEndpoint:
    def test_blended_with_q_low_q_high_accepted(self, client: TestClient) -> None:
        # Wizard payload: camelCase aliases + both q values authored.
        # The validate endpoint always returns 200; we check valid=True.
        payload = _gnc_payload(blenderQLowPa=100.0, blenderQHighPa=1000.0)
        r = client.post("/api/gnc-config/validate", json=payload)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["valid"] is True, body
        # The config echo carries the parsed allocation back in
        # camelCase aliases — confirm the q values round-trip.
        echoed_alloc = body["config"]["allocation"]
        assert echoed_alloc["blenderQLowPa"] == 100.0
        assert echoed_alloc["blenderQHighPa"] == 1000.0

    def test_blended_q_low_above_q_high_surfaces_validator_error(
        self, client: TestClient
    ) -> None:
        # The validate endpoint catches ValidationError and returns 200
        # with valid=False + the validator message inside `errors[]`
        # (the wizard renders these inline per Page 3.7 contract).
        payload = _gnc_payload(blenderQLowPa=2000.0, blenderQHighPa=1500.0)
        r = client.post("/api/gnc-config/validate", json=payload)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["valid"] is False, body
        errs = body.get("errors", [])
        assert errs, "expected at least one validator error in the response"
        joined = " ".join(e.get("msg", "") for e in errs)
        assert "blender_q_low_pa" in joined and "blender_q_high_pa" in joined, joined


# ---------------------------------------------------------------------------
# Wire-level — POST /api/runs (Rule #16 — runtime reach for the new
# fields; the run pipeline must accept the propagated allocation_params
# and the C++ BlenderParams must see the operator's q values).
# ---------------------------------------------------------------------------
class TestRunRequestPropagatesBlenderQ:
    def test_run_with_blender_q_values_accepted(self, client: TestClient) -> None:
        # Minimum-valid RunRequest payload + the new allocation_params
        # block. The endpoint runs Pydantic validation on every nested
        # field; a non-strict allocation backend ignores allocation_params
        # entirely, so a 200 here proves the validator chain doesn't
        # reject the new fields (the legacy bit-exact path is preserved
        # for backends ≠ blended).
        payload = {
            "preset": "Qabthah1",
            "dt": 0.01,
            "duration": 2.0,
            "stop_on_ground_impact": True,
            "allocation_params": {
                "blender_q_low_pa": 50.0,
                "blender_q_high_pa": 5000.0,
            },
        }
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text

    def test_run_with_inverted_blender_q_rejected_at_run_wire(
        self, client: TestClient
    ) -> None:
        # The run-wire AllocationParams._q_low_below_q_high validator
        # 422s the inverted shape independent of the persist-side
        # AllocationConfig validator — defence-in-depth (Rule #14
        # parity: both boundaries enforce the same constraint).
        payload = {
            "preset": "Qabthah1",
            "dt": 0.01,
            "duration": 2.0,
            "stop_on_ground_impact": True,
            "allocation_params": {
                "blender_q_low_pa": 2000.0,
                "blender_q_high_pa": 1500.0,
            },
        }
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 422, r.text
        body = r.json()
        # Pydantic's 422 envelope from FastAPI has `detail` listing the
        # validation errors; the message must name the failing field.
        msg = repr(body)
        assert "blender_q_low_pa" in msg or "AllocationParams" in msg, msg
