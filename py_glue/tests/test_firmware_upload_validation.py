"""J-BUA Phase 1 — board-aware upload method validation.

Table-driven coverage of ``validate_upload_method`` across the three
supported boards × the four upload methods, plus the exception's structured
detail body and the ``FirmwareUploader.upload`` pre-fork refusal.

Run from the ``py_glue`` directory: ``cd py_glue && pytest tests/``.
"""
from __future__ import annotations

import pytest

from m13_py.server.firmware_upload import (
    FirmwareUploader,
    ToolNotFoundError,
    UnsupportedUploadMethodError,
    validate_upload_method,
)

# board_id, method, expect_raises
_MATRIX = [
    # badr3-h753 is jtag-only → SWD only.
    ("badr3-h753", "swd", False),
    ("badr3-h753", "dfu", True),
    ("badr3-h753", "can", True),
    ("badr3-h753", "px4", True),
    # pixhawk-6x (px4-bootloader) → px4 / dfu / swd ok, no CAN bootloader.
    ("pixhawk-6x", "px4", False),
    ("pixhawk-6x", "dfu", False),
    ("pixhawk-6x", "swd", False),
    ("pixhawk-6x", "can", True),
    # micoair-h743 (px4-bootloader) → same support envelope as pixhawk.
    ("micoair-h743", "swd", False),
    ("micoair-h743", "px4", False),
    ("micoair-h743", "can", True),
]


@pytest.mark.parametrize("board_id,method,expect_raises", _MATRIX)
def test_validate_upload_method_matrix(board_id, method, expect_raises):
    if expect_raises:
        with pytest.raises(UnsupportedUploadMethodError) as ei:
            validate_upload_method(board_id, method)
        assert ei.value.board_id == board_id
        assert ei.value.requested_method == method
        # The preferred method is always supported for that board.
        assert ei.value.preferred_method not in ei.value.unsupported_for_board
    else:
        validate_upload_method(board_id, method)  # must not raise


def test_unknown_board_is_not_validated():
    # No board context → the caller's method choice stands (no raise).
    validate_upload_method("some-future-board", "dfu")
    validate_upload_method(None, "dfu")
    validate_upload_method("", "dfu")


def test_badr3_dfu_refusal_detail_body():
    with pytest.raises(UnsupportedUploadMethodError) as ei:
        validate_upload_method("badr3-h753", "dfu")
    detail = ei.value.as_detail()
    assert detail["error"] == "unsupported_upload_method"
    assert detail["board_id"] == "badr3-h753"
    assert detail["requested_method"] == "dfu"
    assert detail["preferred_method"] == "swd"
    assert "dfu" in detail["unsupported_for_board"]


def test_upload_refuses_before_subprocess_fork(monkeypatch):
    # Even in dry-run, the refusal must fire before any flash dispatch.
    monkeypatch.setenv("JIHAD_UPLOAD_DRY_RUN", "1")
    uploader = FirmwareUploader()
    with pytest.raises(UnsupportedUploadMethodError):
        uploader.upload("dfu", b"\x00\x01\x02\x03", target="badr3-h753",
                        board_id="badr3-h753")


def test_upload_supported_method_passes_validation(monkeypatch):
    # badr3 + swd is supported → validation must NOT refuse. The flash may
    # still fail if st-flash/openocd is absent on this host
    # (ToolNotFoundError), which itself proves validation let the method
    # through to dispatch.
    monkeypatch.setenv("JIHAD_UPLOAD_DRY_RUN", "1")
    uploader = FirmwareUploader()
    try:
        uploader.upload("swd", b"\x00\x01\x02\x03", target="badr3-h753",
                        board_id="badr3-h753")
    except UnsupportedUploadMethodError:
        pytest.fail("supported method 'swd' must not be refused on badr3-h753")
    except ToolNotFoundError:
        pass  # tool not installed on this host — validation already passed
