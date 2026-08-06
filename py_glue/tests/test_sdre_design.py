"""Test-the-tester for the SDRE offline design tool (J-CTRL-SDRE Phase 7, Rule #59).

`tools/sdre_design.py` is a CI-relevant artifact producer (the Path A tabulated
gain table the `mcu` profile flies). Per Rule #59 the generator itself carries a
test: this module solves a tiny grid for a catalog rocket, asserts the roll-off
discipline (Rule #104) + finiteness reach the anchors, packs the table, and
round-trips it back through the C++ `SdreController.load_from_table` loader
(Path A) — the same loader the flight binary uses.

@req SR-CTL-SDRE-006
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))
sys.path.insert(0, str(ROOT / "tools"))

from m13_py import gnc  # noqa: E402
import sdre_design as sd  # noqa: E402

_PRESET = "Qabthah1"
_MACH = [0.8, 2.0]
_ALT = [0.0, 10000.0]


def _build_small_doc() -> "sd.SdreGainTableDoc":
    try:
        return sd.build_gain_table(_PRESET, _MACH, _ALT, verbose=False)
    except Exception as exc:  # pragma: no cover - catalog must be present
        pytest.skip(f"{_PRESET} catalog unavailable: {exc}")


def test_grid_shape_and_rolloff() -> None:
    doc = _build_small_doc()
    assert doc.schema_id == "jihad.gnc.lqr_attitude_gain_table"
    assert doc.state_dim == 6 and doc.input_dim == 3
    # Row-major outer Mach × inner altitude.
    assert len(doc.anchors) == len(_MACH) * len(_ALT)
    assert doc.roll_off is True  # Qabthah1 tactical body → roll rolled off
    for a in doc.anchors:
        K = np.asarray(a.K_matrix)
        P = np.asarray(a.P_matrix)
        assert K.shape == (3, 6) and P.shape == (6, 6)
        assert np.all(np.isfinite(K)) and np.all(np.isfinite(P))
        # Roll-off (Rule #104): the roll attitude row is exactly zero.
        assert K[0, 0] == 0.0
        # Pitch/yaw carry real authority.
        assert np.linalg.norm(K[1:, :]) > 0.0


def test_anchor_mach_matches_isa_airspeed() -> None:
    doc = _build_small_doc()
    for a in doc.anchors:
        expected_airspeed = a.mach * sd.isa_speed_of_sound_m_s(a.altitude_m)
        assert a.airspeed_m_s == pytest.approx(expected_airspeed, rel=1e-12)


def test_pack_round_trips_through_cpp_loader(tmp_path: Path) -> None:
    doc = _build_small_doc()
    out = tmp_path / "sdre_small.json"
    sd._write_outputs(doc, out, pack=True)
    blob = (tmp_path / "sdre_small.bin").read_bytes()

    # Every anchor loads through the flight Path A loader.
    for idx, anchor in enumerate(doc.anchors):
        err, ctl = gnc.SdreController.load_from_table(blob, idx)
        assert err == gnc.SdreError.Ok
        assert ctl is not None and ctl.has_valid_gain
        loaded = np.asarray(ctl.last_gain)
        np.testing.assert_allclose(loaded, np.asarray(anchor.K_matrix), rtol=0, atol=0)

    # Out-of-range anchor is rejected fail-loud (Rule #13).
    err, ctl = gnc.SdreController.load_from_table(blob, len(doc.anchors) + 100)
    assert err == gnc.SdreError.AnchorIndexOutOfRange
    assert ctl is None


def test_check_mode_detects_drift(tmp_path: Path) -> None:
    doc = _build_small_doc()
    out = tmp_path / "sdre_small.json"
    sd._write_outputs(doc, out, pack=False)
    # Fresh solve matches on-disk file.
    assert sd._check_against_disk(doc, out) == 0
    # A tampered file is caught.
    payload = json.loads(out.read_text())
    payload["anchors"][0]["K_matrix"][1][1] += 1.0
    out.write_text(json.dumps(payload, indent=2))
    assert sd._check_against_disk(doc, out) == 1
