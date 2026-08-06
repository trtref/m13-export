"""Tests for the server-to-browser high-Mach policy generator."""

from __future__ import annotations

from pathlib import Path

import pytest

from tools import generate_high_mach_policy as generator


def _policy(tmp_path: Path, value: str) -> Path:
    path = tmp_path / "high_mach_policy.py"
    path.write_text(
        "from typing import Final\n"
        f"{generator.CONSTANT_NAME}: Final[bool] = {value}\n",
        encoding="utf-8",
    )
    return path


def test_reads_literal_true(tmp_path: Path) -> None:
    assert generator.read_server_default(_policy(tmp_path, "True")) is True


def test_reads_literal_false(tmp_path: Path) -> None:
    assert generator.read_server_default(_policy(tmp_path, "False")) is False


def test_rejects_non_boolean_default(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="literal boolean"):
        generator.read_server_default(_policy(tmp_path, '"true"'))


def test_render_preserves_explicit_values_before_defaulting() -> None:
    rendered = generator.render_typescript(True)
    assert "DEFAULT_ENABLE_HIGH_MACH_CORRECTIONS = true" in rendered
    assert "return value ?? DEFAULT_ENABLE_HIGH_MACH_CORRECTIONS" in rendered


def test_committed_browser_mirror_is_current() -> None:
    assert generator.TS_POLICY.read_text(encoding="utf-8") == (
        generator.expected_typescript()
    )

