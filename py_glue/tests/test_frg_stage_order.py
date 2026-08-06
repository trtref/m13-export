"""J-FRG-INTERNAL-STAGE-ORDER (§0.5b FRG-STAGE-ORDER-001 / G4c) — verifier tests.

Proves the stage-order verifier accepts a trace whose direct-fin carrier is the
inverse-mix allocation of the control stage's virtual command, and fails closed
(the test-the-tester) when the allocation stage is bypassed (carrier is a
control passthrough), reversed, or a stage output is missing.
"""
import pytest

from m13_py.server.frg_stage_order import (
    STAGE_ORDINAL,
    StageOrderViolation,
    forward_mix_x,
    verify_stage_order,
)


def _inverse_mix_x(dp, dy, dr):
    """Mirror gnc/allocation.cpp::inverse_mix (X layout)."""
    return [-dp - dy + dr, -dp + dy + dr, dp + dy + dr, dp - dy + dr]


class _Guidance:
    def __init__(self, virtual, physical, armed=True):
        self.has_fin_cmd_direct = armed
        self.virtual_fin_cmd = list(virtual)
        self.fin_cmd_direct = list(physical)


class _Actual:
    def __init__(self, fins):
        self.fin_deflections = list(fins)


class _Sample:
    def __init__(self, virtual, physical, *, armed=True, nav=True, guid=True):
        self.nav_fired = nav
        self.guidance_fired = guid
        self.guidance = _Guidance(virtual, physical, armed=armed)
        self.actual = _Actual(physical if len(physical) == 4 else [0, 0, 0, 0])


def _valid_sample(dp=0.05, dy=0.03, dr=0.01, ps=1.0, ys=1.0, rs=1.0):
    return _Sample((dp, dy, dr), _inverse_mix_x(ps * dp, ys * dy, rs * dr))


# --------------------------------------------------------------------------
# forward_mix_x is the exact inverse of inverse_mix (X).
# --------------------------------------------------------------------------
def test_forward_mix_is_exact_inverse():
    dp, dy, dr = 0.11, -0.07, 0.02
    f0, f1, f2, f3 = _inverse_mix_x(dp, dy, dr)
    rp, ry, rr = forward_mix_x(f0, f1, f2, f3)
    assert rp == pytest.approx(dp)
    assert ry == pytest.approx(dy)
    assert rr == pytest.approx(dr)


def test_stage_ordinals_are_ordered():
    assert (
        STAGE_ORDINAL["navigation"]
        < STAGE_ORDINAL["guidance"]
        < STAGE_ORDINAL["control"]
        < STAGE_ORDINAL["allocation"]
        < STAGE_ORDINAL["actuator"]
    )


# --------------------------------------------------------------------------
# Valid trace: carrier IS the inverse-mix allocation of the control output.
# --------------------------------------------------------------------------
def test_valid_inverse_mix_trace_passes():
    report = verify_stage_order([_valid_sample(), _valid_sample(0.02, 0.0, 0.0)])
    assert report.allocation_verified is True
    assert report.allocation_witness_ticks >= 1
    assert report.armed_ticks == 2
    assert report.navigation_present is True
    assert report.guidance_present is True
    assert report.control_present is True
    assert report.actuator_present is True


def test_sign_flipped_allocation_still_passes():
    """The recovered magnitudes match regardless of the control sign."""
    report = verify_stage_order([_valid_sample(ps=-1.0, rs=-1.0)])
    assert report.allocation_verified is True


def test_json_dict_trace_also_verified():
    """Verifier works on decoded JSON dicts (the /api/runs response shape)."""
    dp, dy, dr = 0.05, 0.03, 0.01
    physical = _inverse_mix_x(dp, dy, dr)
    sample = {
        "nav_fired": True,
        "guidance_fired": True,
        "guidance": {
            "has_fin_cmd_direct": True,
            "virtual_fin_cmd": [dp, dy, dr],
            "fin_cmd_direct": physical,
        },
        "actual": {"fin_deflections": physical},
    }
    report = verify_stage_order([sample])
    assert report.allocation_verified is True


# --------------------------------------------------------------------------
# Test-the-tester: allocation bypassed / reversed / missing ⇒ fail closed.
# --------------------------------------------------------------------------
def test_allocation_passthrough_fails_closed():
    """Carrier = control passthrough (allocation skipped) ⇒ rejected."""
    passthrough = _Sample((0.05, 0.03, 0.01), [0.05, 0.03, 0.01, 0.0])
    with pytest.raises(StageOrderViolation, match="passthrough|bypassed|reversed"):
        verify_stage_order([passthrough])


def test_missing_control_output_fails_closed():
    bad = _Sample((), _inverse_mix_x(0.05, 0.03, 0.01))
    with pytest.raises(StageOrderViolation, match="control stage output"):
        verify_stage_order([bad])


def test_missing_allocation_output_fails_closed():
    bad = _Sample((0.05, 0.03, 0.01), [])
    with pytest.raises(StageOrderViolation, match="allocation stage output"):
        verify_stage_order([bad])


def test_no_armed_tick_fails_closed():
    unarmed = _Sample((0.0, 0.0, 0.0), [0, 0, 0, 0], armed=False)
    with pytest.raises(StageOrderViolation, match="no armed"):
        verify_stage_order([unarmed])


def test_empty_trace_fails_closed():
    with pytest.raises(StageOrderViolation, match="non-empty"):
        verify_stage_order([])
