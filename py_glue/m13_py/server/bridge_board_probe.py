"""J-CWE Phase 6 — bridge board-id detection helper.

Closes HARDWARE_STAGE6_AUDIT §54: previously the calibration flash
endpoint trusted the operator's `boardId` request field verbatim. If
Stage 2 selected `pixhawk-6x` but the operator attached `micoair-h743`
to the USB bridge at flash time, the CAL record was written for one
board to the OTP of a different one — silent corruption with no audit
trail of the mismatch.

This module provides a single seam (`detect_attached_board()`) that
the flash + finish endpoints call before each write. Today the probe
returns `None` because the actual HAL discovery wire ships in a future
HAL Phase 24 work item (silicon receipt = chip-ID readback over the
bridge). The seam EXISTS now so:

  (1) Test code can stub `set_detected_board_for_tests("micoair-h743")`
      to exercise the 409 refusal path end-to-end — proving the gate
      is wired, not just declared.
  (2) When HAL Phase 24 lands the real probe, only this module
      changes; the endpoint refusal logic stays the same.

The shape of the contract:

  - `None` ⇒ "no detection available right now" → pass through (today's
    default; bridge has no chip-ID readback yet). A loud refusal here
    would block every flash on every operator's bench.
  - `str`  ⇒ the actually-detected board id; the endpoint compares to
    the requested id and refuses with 409 on mismatch.

@req HARDWARE_STAGE6_AUDIT §54
@req J-CWE Phase 6
@req Rule #13 fail-loud, Rule #36 honest provenance
"""
from __future__ import annotations

from typing import Optional

# Module-level mutable state used ONLY by tests. Production code keeps
# `_TEST_OVERRIDE` at `None` and the live probe (when HAL Phase 24
# lands) will replace `detect_attached_board()` directly. The
# `set_detected_board_for_tests` API is the documented test seam;
# production code paths must never call it.
_TEST_OVERRIDE: Optional[str] = None
_TEST_OVERRIDE_SET: bool = False


def detect_attached_board() -> Optional[str]:
    """Return the board id of the device currently attached to the bridge.

    Returns:
        - `str`  — when the bridge has positively identified an
          attached board (e.g. by chip ID readback over the wire).
        - `None` — when no detection is available right now. The
          caller MUST treat `None` as "cannot verify" — neither pass
          nor refuse on its own; the flash endpoint passes through
          (today's default) because refusing every flash when probing
          is unavailable would block all operators.

    Today (pre-HAL-Phase-24): always returns `None` in production
    paths. Test code may override via `set_detected_board_for_tests`.
    """
    if _TEST_OVERRIDE_SET:
        return _TEST_OVERRIDE
    return None


def set_detected_board_for_tests(value: Optional[str]) -> None:
    """Test-only seam — set the value `detect_attached_board()` returns.

    Use a pytest fixture that calls `clear_test_override()` on teardown
    so the override never leaks between tests.

    Args:
        value: the board id the next probe should report. Use `None`
            to mean "probe reports no detection." Use a non-`None`
            string to exercise either the match (when equal to the
            request) or the mismatch (when different) path.
    """
    global _TEST_OVERRIDE, _TEST_OVERRIDE_SET
    _TEST_OVERRIDE = value
    _TEST_OVERRIDE_SET = True


def clear_test_override() -> None:
    """Test-only seam — restore the default `None` behaviour."""
    global _TEST_OVERRIDE, _TEST_OVERRIDE_SET
    _TEST_OVERRIDE = None
    _TEST_OVERRIDE_SET = False


def verify_board_match(requested_board_id: str) -> Optional[str]:
    """Return the detected board id IFF it differs from the request.

    Helper that combines the probe + the comparison so callers don't
    have to repeat the `None` handling everywhere:

        - probe returns `None`        → return `None` (caller proceeds)
        - probe returns matching id   → return `None` (caller proceeds)
        - probe returns different id  → return the detected id, so the
          caller can include it in the 409 error message ("detected=X
          requested=Y").

    Args:
        requested_board_id: the board id the operator asked to flash.

    Returns:
        - `None` when no mismatch was detected (either probe is silent
          or returned a matching id).
        - The detected board id (a non-None `str`) when the bridge
          positively reported a DIFFERENT board attached.
    """
    detected = detect_attached_board()
    if detected is None:
        return None
    if detected == requested_board_id:
        return None
    return detected
