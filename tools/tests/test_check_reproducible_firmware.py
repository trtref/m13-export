"""Rule #59 tests for the Rule #20 reproducible-firmware gate."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import check_reproducible_firmware as gate  # noqa: E402


def _fake_runner(
    payloads: list[bytes],
    *,
    artifact_role: str = "flight_firmware",
    timing_delta: bool = False,
):
    calls: list[dict] = []

    def run(
        target: str,
        *,
        build_dir: Path,
        flight_sources_cmake: str,
        include_defs: list[str],
        authority_public_keys_b64: dict[str, str],
        source_date_epoch: int,
    ) -> dict:
        index = len(calls)
        payload = payloads[index]
        build_dir.mkdir(parents=True)
        binary = build_dir / "jihad_firmware.bin"
        binary.write_bytes(payload)
        calls.append(
            {
                "target": target,
                "build_dir": build_dir,
                "flight_sources_cmake": flight_sources_cmake,
                "include_defs": include_defs,
                "authority_public_keys_b64": authority_public_keys_b64,
                "source_date_epoch": source_date_epoch,
            }
        )
        return {
            "artifact_role": artifact_role,
            "package_sliced": artifact_role == "flight_firmware",
            "source_date_epoch": source_date_epoch,
            "bin": str(binary),
            "configure_seconds": float(index) if timing_delta else 0.0,
        }

    return run, calls


def test_identical_flight_firmware_passes_in_isolated_trees(
    tmp_path: Path,
) -> None:
    runner, calls = _fake_runner([b"same-flight-bytes", b"same-flight-bytes"])
    result = gate.run_reproducibility_check(
        root=ROOT,
        work_root=tmp_path,
        build_runner=runner,
    )
    assert result["ok"] is True
    assert result["artifact_role"] == "flight_firmware"
    assert result["isolated_builds"] == 2
    assert calls[0]["build_dir"] != calls[1]["build_dir"]
    assert calls[0]["source_date_epoch"] == calls[1]["source_date_epoch"] == 0
    assert calls[0]["flight_sources_cmake"] == calls[1]["flight_sources_cmake"]
    assert calls[0]["include_defs"] == calls[1]["include_defs"]
    assert set(calls[0]["authority_public_keys_b64"]) == {"gnc"}
    assert "JIHAD_INCLUDE_EKF15=0" not in calls[0]["include_defs"]
    assert "JIHAD_INCLUDE_LQR_CONTROLLER=0" not in calls[0]["include_defs"]
    assert "JIHAD_INCLUDE_UKF15=0" in calls[0]["include_defs"]


def test_one_byte_binary_mismatch_is_blocking(tmp_path: Path) -> None:
    runner, _ = _fake_runner([b"firmware-A", b"firmware-B"])
    with pytest.raises(
        gate.ReproducibilityMismatchError,
        match=r"first_difference_offset=9",
    ):
        gate.run_reproducibility_check(
            root=ROOT,
            work_root=tmp_path,
            build_runner=runner,
        )


def test_non_binary_timing_metadata_difference_is_allowed(
    tmp_path: Path,
) -> None:
    runner, _ = _fake_runner(
        [b"stable-binary", b"stable-binary"],
        timing_delta=True,
    )
    result = gate.run_reproducibility_check(
        root=ROOT,
        work_root=tmp_path,
        build_runner=runner,
    )
    assert result["ok"] is True


def test_hardware_preflight_cannot_masquerade_as_flight_evidence(
    tmp_path: Path,
) -> None:
    runner, _ = _fake_runner(
        [b"preflight", b"preflight"],
        artifact_role="hardware_preflight",
    )
    with pytest.raises(
        gate.ReproducibilityGateError,
        match="requires a real flight_firmware image",
    ):
        gate.run_reproducibility_check(
            root=ROOT,
            work_root=tmp_path,
            build_runner=runner,
        )


@pytest.mark.parametrize("raw", [-1, True, "1.5", "-1", "not-a-time", ""])
def test_malformed_or_negative_source_date_epoch_is_rejected(raw) -> None:
    with pytest.raises(ValueError, match="non-negative integer"):
        gate.parse_source_date_epoch(raw)


def test_canonical_flight_fragment_is_stable_and_nonempty() -> None:
    first, first_count = gate.canonical_flight_fragment(ROOT, 0)
    second, second_count = gate.canonical_flight_fragment(ROOT, "0")
    assert first == second
    assert first_count == second_count
    assert first_count > 0
    assert "set(JIHAD_FLIGHT_PACKAGE_SOURCES" in first
    assert "core_cpp/src/gnc/lqr_controller.cpp" in first
    assert "Generated: 1970-01-01T00:00:00Z" in first


def test_canonical_slice_defines_are_derived_from_slim_registry() -> None:
    defines = gate.canonical_include_defines()
    macros = {item.removesuffix("=0") for item in defines}
    assert macros == set(gate.SLICE_SYMBOL_SIGNATURES) - {
        "JIHAD_INCLUDE_EKF15",
        "JIHAD_INCLUDE_LQR_CONTROLLER",
    }


def test_missing_source_date_epoch_contract_is_detected(tmp_path: Path) -> None:
    firmware_dir = tmp_path / "embedded" / "firmware"
    tools_dir = tmp_path / "tools"
    firmware_dir.mkdir(parents=True)
    tools_dir.mkdir()
    (firmware_dir / "CMakeLists.txt").write_text(
        "project(incomplete)\n",
        encoding="utf-8",
    )
    (tools_dir / "firmware_build.py").write_text(
        "def run_build(): pass\n",
        encoding="utf-8",
    )
    issues = gate.audit_source_contract(tmp_path)
    assert any("JIHAD_SOURCE_DATE_EPOCH" in issue for issue in issues)
    assert any("CCACHE_DISABLE" in issue for issue in issues)


def test_live_repository_source_contract_passes() -> None:
    assert gate.audit_source_contract(ROOT) == []


def test_cli_returns_failure_for_reproducibility_mismatch(
    monkeypatch,
    capsys,
) -> None:
    def fail(**_kwargs):
        raise gate.ReproducibilityMismatchError("different bytes")

    monkeypatch.setattr(gate, "run_reproducibility_check", fail)
    assert gate.main(["--check"]) == 1
    assert "Rule #20 FAIL: different bytes" in capsys.readouterr().err
