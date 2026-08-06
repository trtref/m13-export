#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-GNC-GAIN-SCHEDULING-MASTER Session 6 Slice A — artifact identity pin.

Rule #67 (Artifact Provenance) + Rule #13 (Fail-Loud) closure: the run
carries an *identity pin* ``(gain_schedule_artifact_id,
gain_schedule_jpid_sha256)`` that MUST match the on-disk manifest before
the factory installs the schedule. This closes three failure modes the
pre-Session-6 wire could not distinguish from a normal install:

* silent regenerate between request authoring and run start,
* out-of-transaction JSON edit that leaves the manifest stale,
* torn-write / bit-flip that decodes fine but hashes differently.

The tests below cover the six adversarial cases enumerated in the plan
§10.1 acceptance gate, plus the pin-less back-compat path (existing
runs without a pin field behave bit-identically with the pre-Session-6
factory — the additive schema is invisible when omitted).

@req Rule #13 Rule #16 Rule #46 Rule #59 Rule #67
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from m13_py.server.gnc_factories import build_autopilot_backend
from m13_py.server import gain_schedule_loader as _gsl
from m13_py.server import gain_artifact as _ga
from m13_py.server.schemas import RunRequest


# The only rocket in the fleet that ships a signed gain-schedule bundle
# (verified via a full walk of `web/public/data/rocket_models/*` during
# S6 recon). Every other rocket has either no `gain_table.json` or a
# `gain_table.json` without the paired `.bin` + `_artifact.json` triad.
_PIN_ROCKET = "Qabthah1"


@pytest.fixture(scope="module")
def _real_pin() -> tuple[str, str]:
    """Return the ground-truth ``(artifact_id, jpid_sha256)`` for the
    only pinned rocket in the fleet, read from the manifest on disk.

    The pin is intentionally not hardcoded in the test source so that a
    legitimate regen (which rotates both fields atomically) does not
    require touching the test — only the pin-mismatch tests below need
    the values to differ from the manifest.
    """
    rocket_dir = _gsl.rocket_directory(_PIN_ROCKET)
    assert rocket_dir is not None, f"{_PIN_ROCKET} catalog dir missing"
    manifest = _ga.verify_bundle_integrity(rocket_dir)
    return manifest.artifact_id, manifest.jpid_sha256


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


def test_matching_pin_installs_schedule(_real_pin: tuple[str, str]) -> None:
    """A pin that agrees with the manifest → the schedule installs and
    ``scheduling_active`` flips true, exactly like the pin-less path."""
    controller = build_autopilot_backend(
        "pid-cascade",
        preset=_PIN_ROCKET,
        gain_schedule_enabled=True,
        gain_schedule_pin=_real_pin,
    )
    assert controller.scheduling_active, (
        "matching pin must install the schedule — got scheduling_active=False"
    )


def test_pin_less_run_unchanged_back_compat() -> None:
    """Omitting the pin preserves the pre-Session-6 wire: the schedule
    still installs on the pinned rocket (Rule #16 reach unaffected)."""
    controller = build_autopilot_backend(
        "pid-cascade",
        preset=_PIN_ROCKET,
        gain_schedule_enabled=True,
        gain_schedule_pin=None,
    )
    assert controller.scheduling_active, (
        "pin-less back-compat wire must still install the on-disk schedule"
    )


# ---------------------------------------------------------------------------
# Adversarial rejections (each raises ValueError → 422 at endpoint boundary)
# ---------------------------------------------------------------------------


def test_mismatched_artifact_id_rejected(_real_pin: tuple[str, str]) -> None:
    """Pinned artifact_id ≠ manifest artifact_id → fail-loud (Rule #13)."""
    wrong_aid = "jpid-" + "0" * 32
    _, real_sha = _real_pin
    with pytest.raises(ValueError, match=r"artifact_id mismatch"):
        build_autopilot_backend(
            "pid-cascade",
            preset=_PIN_ROCKET,
            gain_schedule_enabled=True,
            gain_schedule_pin=(wrong_aid, real_sha),
        )


def test_mismatched_jpid_sha256_rejected(_real_pin: tuple[str, str]) -> None:
    """Pinned jpid_sha256 ≠ on-disk binary hash → fail-loud (Rule #67)."""
    real_aid, _ = _real_pin
    wrong_sha = "0" * 64
    with pytest.raises(ValueError, match=r"jpid_sha256 mismatch"):
        build_autopilot_backend(
            "pid-cascade",
            preset=_PIN_ROCKET,
            gain_schedule_enabled=True,
            gain_schedule_pin=(real_aid, wrong_sha),
        )


def test_pin_without_manifest_rejected(_real_pin: tuple[str, str]) -> None:
    """A rocket without a `gain_table_artifact.json` cannot honour any
    pin. The integrity check must fail loud (Rule #13) — the alternative
    (silent bypass) would defeat the whole purpose of the pin."""
    # aim9_lite ships gain_table.json but no manifest triad — verified
    # during S6 recon walk.
    with pytest.raises(ValueError, match=r"integrity check failed"):
        build_autopilot_backend(
            "pid-cascade",
            preset="aim9_lite",
            gain_schedule_enabled=True,
            gain_schedule_pin=_real_pin,
        )


def test_pin_on_unknown_preset_rejected(_real_pin: tuple[str, str]) -> None:
    """An unknown preset with a pin cannot resolve to a catalog dir; the
    seam fails with a typed message instead of a bare FileNotFoundError."""
    with pytest.raises(ValueError, match=r"no catalog directory resolves"):
        build_autopilot_backend(
            "pid-cascade",
            preset="nonexistent_rocket_xyz_S6",
            gain_schedule_enabled=True,
            gain_schedule_pin=_real_pin,
        )


def test_tampered_binary_detected_by_pin(
    tmp_path: Path, _real_pin: tuple[str, str]
) -> None:
    """Bit-flip in the binary body while the manifest still names the
    original artifact_id → ``verify_bundle_integrity`` catches the drift
    and the pin surfaces it as a typed ValueError (torn-write / F0.7
    scenario from Session 5)."""
    real_dir = _gsl.rocket_directory(_PIN_ROCKET)
    assert real_dir is not None
    fake_dir = tmp_path / _PIN_ROCKET
    fake_dir.mkdir()
    for name in ("gain_table.json", "gain_table.bin", "gain_table_artifact.json"):
        src = real_dir / name
        assert src.exists(), f"fixture rocket missing {name}"
        (fake_dir / name).write_bytes(src.read_bytes())
    # Corrupt one byte in the binary payload — decode may still succeed
    # (depending on where the byte falls) but the SHA will diverge.
    bin_path = fake_dir / "gain_table.bin"
    body = bytearray(bin_path.read_bytes())
    # Flip a byte deep in the payload to avoid clobbering the magic header
    # (the loader would reject with a *different* error class then, which
    # would test the loader, not the pin path).
    idx = max(64, len(body) - 8)
    body[idx] ^= 0xFF
    bin_path.write_bytes(bytes(body))

    monkey_root = tmp_path
    original_root = _gsl._CATALOG_ROOT
    try:
        _gsl._CATALOG_ROOT = monkey_root  # type: ignore[assignment]
        with pytest.raises(ValueError, match=r"integrity check failed"):
            build_autopilot_backend(
                "pid-cascade",
                preset=_PIN_ROCKET,
                gain_schedule_enabled=True,
                gain_schedule_pin=_real_pin,
            )
    finally:
        _gsl._CATALOG_ROOT = original_root  # type: ignore[assignment]


# ---------------------------------------------------------------------------
# Schema-layer round-trip (RunRequest.resolve_gain_schedule_pin)
# ---------------------------------------------------------------------------


def test_run_request_resolver_returns_pin_when_both_set(
    _real_pin: tuple[str, str],
) -> None:
    real_aid, real_sha = _real_pin
    req = RunRequest(
        preset=_PIN_ROCKET,
        gain_schedule_enabled=True,
        gain_schedule_artifact_id=real_aid,
        gain_schedule_jpid_sha256=real_sha,
    )
    assert req.resolve_gain_schedule_pin() == (real_aid, real_sha)


def test_run_request_resolver_returns_none_when_neither_set() -> None:
    req = RunRequest(preset=_PIN_ROCKET, gain_schedule_enabled=True)
    assert req.resolve_gain_schedule_pin() is None


def test_run_request_rejects_half_set_pin(_real_pin: tuple[str, str]) -> None:
    real_aid, _ = _real_pin
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        RunRequest(
            preset=_PIN_ROCKET,
            gain_schedule_enabled=True,
            gain_schedule_artifact_id=real_aid,
            # jpid_sha256 intentionally omitted
        )
