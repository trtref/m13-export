"""Unit tests for the J-AUH Phase 4 `signature_hex` backdoor-removal gate.

@req AGENTS.md §1 Rule #59 (every CI gate has >= 5 tests:
     negative + positive + comment-allowed + edge + live-repo smoke)
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_GATE = ROOT / "tools" / "check_no_signature_hex.py"

_spec = importlib.util.spec_from_file_location("check_no_signature_hex", _GATE)
assert _spec and _spec.loader
mod = importlib.util.module_from_spec(_spec)
sys.modules["check_no_signature_hex"] = mod
_spec.loader.exec_module(mod)


def _mk(root: Path, rel: str, body: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


def test_negative_py_field_declaration_is_violation(tmp_path: Path) -> None:
    _mk(
        tmp_path,
        "py_glue/m13_py/server/calibration_flash.py",
        "class R:\n    signature_hex: str = Field(None)\n",
    )
    v = mod._violations(tmp_path)
    assert any(rel.endswith("calibration_flash.py") for rel, _, _ in v)


def test_negative_py_attribute_access_is_violation(tmp_path: Path) -> None:
    _mk(
        tmp_path,
        "py_glue/m13_py/server/calibration_flash.py",
        "def f(req):\n    if req.signature_hex:\n        return 1\n",
    )
    assert mod._violations(tmp_path)


def test_negative_ts_field_is_violation(tmp_path: Path) -> None:
    _mk(
        tmp_path,
        "web/src/api/calibration.ts",
        "export interface R {\n  signatureHex?: string\n}\n",
    )
    assert mod._violations(tmp_path)


def test_positive_clean_files_pass(tmp_path: Path) -> None:
    _mk(
        tmp_path,
        "py_glue/m13_py/server/calibration_flash.py",
        "def f(req):\n    return req.gyro_bias_rad_s\n",
    )
    _mk(
        tmp_path,
        "web/src/api/calibration.ts",
        "export interface R {\n  boardId?: string\n}\n",
    )
    assert mod._violations(tmp_path) == []


def test_comment_only_reference_is_allowed(tmp_path: Path) -> None:
    """The Phase 4 explanatory comments must not trip the gate."""
    _mk(
        tmp_path,
        "py_glue/m13_py/server/calibration_flash.py",
        "    # signatureHex REMOVED (J-AUH Phase 4) — server is sole signer\n",
    )
    _mk(
        tmp_path,
        "web/src/api/calibration.ts",
        "  // signatureHex removed — backend 422s via extra=forbid\n",
    )
    assert mod._violations(tmp_path) == []


def test_inline_trailing_comment_strips_only_comment(tmp_path: Path) -> None:
    # Code before `#` is clean; the token only appears after the marker.
    _mk(
        tmp_path,
        "py_glue/m13_py/server/calibration_flash.py",
        "    x = 1  # not signature_hex anymore\n",
    )
    assert mod._violations(tmp_path) == []
    # But code BEFORE the comment marker is scanned.
    _mk(
        tmp_path,
        "py_glue/m13_py/server/calibration_flash.py",
        "    sig = req.signature_hex  # legacy\n",
    )
    assert mod._violations(tmp_path)


def test_missing_target_files_do_not_crash(tmp_path: Path) -> None:
    # Fresh tmp dir with no scan targets — gate is a clean no-op.
    assert mod._violations(tmp_path) == []
    assert mod.main(["--root", str(tmp_path)]) == 0


def test_live_repo_is_clean() -> None:
    """Smoke: the real repo passes the gate post-Phase-4."""
    assert mod.main(["--root", str(ROOT)]) == 0
