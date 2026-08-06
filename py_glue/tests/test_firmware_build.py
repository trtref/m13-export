"""Tests for the real-board firmware build driver."""
from __future__ import annotations

import base64
from pathlib import Path

import pytest

from tools import firmware_build


VALID_KEYS = {
    "gnc": base64.b64encode(bytes(range(1, 33))).decode("ascii"),
    "board_event_binding": base64.b64encode(bytes(range(33, 65))).decode("ascii"),
}
FLIGHT_FRAGMENT = (
    "set(JIHAD_FLIGHT_PACKAGE_SOURCES\n"
    "    ${CMAKE_CURRENT_LIST_DIR}/flight.cpp\n"
    ")\n"
)


def generated_hardware_source(tmp_path: Path) -> Path:
    path = tmp_path / "hardware_configuration.generated.cpp"
    path.write_text("// deterministic test hardware configuration\n", encoding="utf-8")
    return path


def install_fake_build(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    commands: list[list[str]] = []
    monkeypatch.setattr(firmware_build, "toolchain_available", lambda _target=None: True)
    monkeypatch.setattr(
        firmware_build,
        "toolchain_version",
        lambda _target=None: "arm-none-eabi-gcc test",
    )
    monkeypatch.setattr(firmware_build.shutil, "which", lambda _name: None)

    def fake_run(cmd, stage, cwd=None, env=None):
        del cwd, env
        commands.append(list(cmd))
        if stage == "build":
            build_dir = Path(cmd[2])
            (build_dir / "jihad_firmware.elf").write_bytes(b"ELF")
            (build_dir / "jihad_firmware.bin").write_bytes(b"BIN")
        return None

    monkeypatch.setattr(firmware_build, "_run", fake_run)
    return commands


def test_target_list_matches_stage8_real_boards() -> None:
    assert {target.id for target in firmware_build.list_targets()} == {
        "pixhawk-6x",
        "micoair-h743",
        "badr3-h753",
        "mpilot-h753",
    }


@pytest.mark.parametrize("retired", ["stm32-h7", "stm32-h743vi", "custom"])
def test_retired_or_placeholder_target_is_absent(retired: str) -> None:
    assert retired not in firmware_build._TARGETS


def test_unknown_target_rejected() -> None:
    with pytest.raises(ValueError, match="unknown target"):
        firmware_build.run_build("atmega328p")


def test_toolchain_missing_fails_loud(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(firmware_build, "toolchain_available", lambda _target=None: False)
    with pytest.raises(firmware_build.ToolchainMissingError):
        firmware_build.run_build("pixhawk-6x")


@pytest.mark.parametrize(
    "keys",
    [
        {},
        {**VALID_KEYS, "unexpected": VALID_KEYS["gnc"]},
    ],
)
def test_package_build_requires_exact_active_authority_roots(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    keys: dict[str, str],
) -> None:
    monkeypatch.setattr(firmware_build, "toolchain_available", lambda _target=None: True)
    with pytest.raises(firmware_build.FirmwareBuildError) as failure:
        firmware_build.run_build(
            "pixhawk-6x",
            build_dir=tmp_path,
            flight_sources_cmake=FLIGHT_FRAGMENT,
            authority_public_keys_b64=keys,
        )
    assert failure.value.stage == "flight-authority-keys"


def test_hardware_source_must_be_materialized_cpp(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(firmware_build, "toolchain_available", lambda _target=None: True)
    wrong = tmp_path / "configuration.cpp"
    wrong.write_text("// wrong name\n", encoding="utf-8")
    with pytest.raises(firmware_build.FirmwareBuildError) as failure:
        firmware_build.run_build(
            "pixhawk-6x",
            build_dir=tmp_path / "build",
            hardware_config_source=wrong,
        )
    assert failure.value.stage == "hardware-configuration"


def test_package_build_passes_only_new_cmake_contract(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    commands = install_fake_build(monkeypatch)
    hardware = generated_hardware_source(tmp_path)
    result = firmware_build.run_build(
        "pixhawk-6x",
        build_dir=tmp_path / "build",
        flight_sources_cmake=FLIGHT_FRAGMENT,
        include_defs=["JIHAD_INCLUDE_UKF15=0"],
        hardware_config_source=hardware,
        authority_public_keys_b64=VALID_KEYS,
    )

    configure = commands[0]
    assert any(arg.startswith("-DJIHAD_FLIGHT_PACKAGE_SOURCES_FILE=") for arg in configure)
    assert not any("JIHAD_MISSION_SOURCES" in arg for arg in configure)
    assert any(arg.startswith("-DJIHAD_HARDWARE_CONFIG_SOURCE=") for arg in configure)
    assert any(arg.startswith("-DJIHAD_FLIGHT_AUTHORITY_KEYS_HEADER=") for arg in configure)
    assert result["artifact_role"] == "flight_firmware"
    assert result["package_sliced"] is True
    assert result["flight_authority_key_sha256"] is not None
    assert set(result["flight_authority_key_sha256"]) == {
        "gnc",
        "board_event_binding",
    }
    assert result["hardware_config_source_sha256"] is not None


def test_stage6_preflight_mode_remains_distinct_from_flight_release(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    install_fake_build(monkeypatch)
    result = firmware_build.run_build("pixhawk-6x", build_dir=tmp_path)
    assert result["artifact_role"] == "hardware_preflight"
    assert result["package_sliced"] is False
    assert result["flight_authority_key_sha256"] is None


def test_reproducible_environment_is_fixed_and_rejects_bad_epoch() -> None:
    env = firmware_build.reproducible_build_environment(0)
    assert env["SOURCE_DATE_EPOCH"] == "0"
    assert env["LC_ALL"] == "C"
    assert env["TZ"] == "UTC"
    assert env["CCACHE_DISABLE"] == "1"
    with pytest.raises(ValueError):
        firmware_build.reproducible_build_environment(-1)


def test_cli_requires_target_for_build() -> None:
    with pytest.raises(SystemExit):
        firmware_build.main([])
