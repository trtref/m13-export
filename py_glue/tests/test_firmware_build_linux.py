"""J-R8.0.1 — aarch64-linux toolchain regression tests.

Covers the independent Linux development profile in ``tools/firmware_build.py`` +
``embedded/cmake/aarch64-linux.cmake`` + ``docs/system/LINUX_RT_BUDGET.md`` +
``tools/check_linux_rt.py``. The full cross-compile (actually running
``aarch64-linux-gnu-gcc`` on a sysroot) is deferred to J-R8.0.3 + J-R8.5.1
when the ``jihad_core_linux`` library lands; this session only proves the
*registration* + *dispatch* are correct.

What's covered (10 tests; brief required ≥ 8):
  1. ``linux-aarch64`` is registered in ``_TARGETS``.
  2. ``_toolchain_for(linux-aarch64)`` returns ``aarch64-linux.cmake``.
  3. ``_toolchain_for(pixhawk-6x)`` returns ``arm-none-eabi.cmake``.
  4. ``embedded/cmake/aarch64-linux.cmake`` exists on disk.
  5. The cmake toolchain sets ``CMAKE_SYSTEM_NAME Linux`` /
     ``CMAKE_SYSTEM_PROCESSOR aarch64`` / ``JIHAD_PROFILE=1`` (linux).
  6. ``--check-toolchain --target linux-aarch64`` reports the right
     compiler name + exits 2 when missing, 0 when present (mocked).
  7. ``--check-toolchain`` without ``--target`` probes arm-none-eabi.
  8. ``list_targets()`` excludes ``linux-aarch64`` from production boards.
  9. ``docs/system/LINUX_RT_BUDGET.md`` exists + carries the required
     kernel-requirement section heading.
 10. ``tools/check_linux_rt.py`` runs without error on the current host
     and reports a recognised status token.

@req SR-LINUX-RT-001 (parent will register; this session captures intent)
@req SR-DEP-001      Firmware Build Reproducibility (extended to linux profile)
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tools import firmware_build  # noqa: E402


# ---------------------------------------------------------------------------
# Tool registration (no toolchain needed)
# ---------------------------------------------------------------------------


def test_linux_aarch64_registered() -> None:
    """The new target must appear in ``_TARGETS`` even though the
    production target selection does not surface it (handled by
    :func:`list_targets`)."""
    assert "linux-aarch64" in firmware_build._TARGETS
    entry = firmware_build._TARGETS["linux-aarch64"]
    assert entry.id == "linux-aarch64"
    assert entry.profile == "linux"


def test_toolchain_for_linux_aarch64() -> None:
    info = firmware_build._TARGETS["linux-aarch64"]
    path = firmware_build._toolchain_for(info)
    assert path.name == "aarch64-linux.cmake"
    assert path.parent.name == "cmake"
    assert path.exists(), f"toolchain file missing at {path}"


def test_toolchain_for_real_mcu_boards() -> None:
    """Every Stage-8 MCU board routes to arm-none-eabi.cmake."""
    for board in ("pixhawk-6x", "micoair-h743"):
        info = firmware_build._TARGETS[board]
        assert info.profile == "mcu", (
            f"{board} regressed off the mcu profile"
        )
        assert firmware_build._toolchain_for(info).name == "arm-none-eabi.cmake"


def test_list_targets_excludes_linux_target() -> None:
    """``list_targets()`` is the wizard-facing accessor. Adding
    ``linux-aarch64`` to ``_TARGETS`` must NOT leak into the operator UI
    until J-R8.2 wires it explicitly."""
    visible_ids = {t.id for t in firmware_build.list_targets()}
    assert "linux-aarch64" not in visible_ids
    assert {"pixhawk-6x", "micoair-h743"}.issubset(visible_ids)


def test_compiler_for_linux_profile() -> None:
    info = firmware_build._TARGETS["linux-aarch64"]
    assert firmware_build._compiler_for(info) == "aarch64-linux-gnu-gcc"


def test_compiler_for_mcu_profile() -> None:
    info = firmware_build._TARGETS["pixhawk-6x"]
    assert firmware_build._compiler_for(info) == "arm-none-eabi-gcc"


# ---------------------------------------------------------------------------
# Toolchain file content
# ---------------------------------------------------------------------------


def test_aarch64_toolchain_file_content() -> None:
    """Pin the three contractual lines downstream cmake config depends
    on: SYSTEM_NAME, SYSTEM_PROCESSOR, and the JIHAD_PROFILE numeric
    enum (1 = linux, see file header)."""
    path = (
        Path(__file__).resolve().parents[2]
        / "embedded" / "cmake" / "aarch64-linux.cmake"
    )
    assert path.exists(), f"toolchain file missing at {path}"
    text = path.read_text(encoding="utf-8")
    assert "set(CMAKE_SYSTEM_NAME      Linux)" in text
    assert "set(CMAKE_SYSTEM_PROCESSOR aarch64)" in text
    assert "JIHAD_PROFILE=1" in text, (
        "linux profile must be enum value 1 "
        "(0=mcu, 1=linux, 2=accelerated) per file header"
    )
    assert "set(JIHAD_PROFILE       linux" in text, (
        "string-form profile cache var missing"
    )
    # FP determinism flags must mirror the MCU toolchain (AGENTS.md §2).
    for flag in ("-ffp-contract=off", "-fno-fast-math",
                 "-fno-associative-math", "-frounding-math"):
        assert flag in text, f"missing FP determinism flag: {flag}"


def test_arm_none_eabi_toolchain_fp_flags() -> None:
    """The MCU (arm-none-eabi) firmware toolchain MUST carry all 4 AGENTS.md
    §2 determinism flags so the firmware axis is bit-identical to the x86
    ground-truth / aarch64 / WASM / pybind axes (R2 4-axis parity).

    J-FIX-AUDIT-2026-06-29 (Finding #16): pre-fix this toolchain shipped only
    2 of 4 (`-ffp-contract=off -fno-fast-math`) while aarch64-linux.cmake
    carried all 4 — the `test_aarch64_toolchain_file_content` comment claimed
    the MCU toolchain "mirrors" but nothing pinned it. This test closes that
    asymmetry; `tools/check_determinism.py` Pattern 5 is the wider gate."""
    path = (
        Path(__file__).resolve().parents[2]
        / "embedded" / "cmake" / "arm-none-eabi.cmake"
    )
    assert path.exists(), f"toolchain file missing at {path}"
    text = path.read_text(encoding="utf-8")
    for flag in ("-ffp-contract=off", "-fno-fast-math",
                 "-fno-associative-math", "-frounding-math"):
        assert flag in text, f"MCU toolchain missing FP determinism flag: {flag}"


def test_aarch64_toolchain_does_not_invoke_arm_binaries() -> None:
    """Sanity: the linux toolchain must not accidentally invoke
    arm-none-eabi binaries (would be a copy-paste regression from
    the sibling file). Comments mentioning the sibling are fine —
    we strip those + look for live invocations only."""
    path = (
        Path(__file__).resolve().parents[2]
        / "embedded" / "cmake" / "aarch64-linux.cmake"
    )
    text = path.read_text(encoding="utf-8")
    # Strip comment lines (anything after the first '#' on a line).
    code_only = "\n".join(
        line.split("#", 1)[0] for line in text.splitlines()
    )
    assert "arm-none-eabi" not in code_only, (
        "linux toolchain invokes arm-none-eabi binary in live code"
    )
    assert "cortex-m" not in code_only.lower(), (
        "linux toolchain pulls cortex-m flags"
    )
    assert "mfpu" not in code_only, "linux toolchain uses MCU FPU flags"


# ---------------------------------------------------------------------------
# CLI --check-toolchain (mocked subprocess for portable assertions)
# ---------------------------------------------------------------------------


def test_check_toolchain_linux_aarch64_missing(monkeypatch, capsys) -> None:
    """On a host without ``aarch64-linux-gnu-gcc`` the CLI must exit 2
    + report the right compiler name in its JSON payload."""
    monkeypatch.setattr(
        firmware_build.shutil, "which",
        lambda name: None if "aarch64" in name else "/usr/bin/" + name,
    )
    rc = firmware_build.main(["--target", "linux-aarch64", "--check-toolchain"])
    captured = capsys.readouterr().out
    payload = json.loads(captured)
    assert rc == 2
    assert payload["available"] is False
    assert payload["compiler"] == "aarch64-linux-gnu-gcc"
    assert payload["profile"] == "linux"
    assert payload["version"] is None


def test_check_toolchain_linux_aarch64_present(monkeypatch, capsys) -> None:
    """When ``aarch64-linux-gnu-gcc`` is on PATH (mocked) the CLI
    must exit 0 + carry the compiler version string."""
    monkeypatch.setattr(
        firmware_build.shutil, "which",
        lambda name: "/usr/bin/" + name,
    )

    def fake_run(cmd, **kwargs):
        assert cmd[0] == "aarch64-linux-gnu-gcc"
        return subprocess.CompletedProcess(
            args=cmd, returncode=0,
            stdout="aarch64-linux-gnu-gcc (Debian 12.2) 12.2.0\n",
            stderr="",
        )
    monkeypatch.setattr(firmware_build.subprocess, "run", fake_run)

    rc = firmware_build.main(["--target", "linux-aarch64", "--check-toolchain"])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert payload["available"] is True
    assert payload["compiler"] == "aarch64-linux-gnu-gcc"
    assert "aarch64-linux-gnu-gcc" in payload["version"]


def test_check_toolchain_without_target_uses_arm_default(capsys) -> None:
    """Without a target the generic probe reports arm-none-eabi-gcc."""
    rc = firmware_build.main(["--check-toolchain"])
    payload = json.loads(capsys.readouterr().out)
    assert rc in (0, 2)
    assert payload["compiler"] == "arm-none-eabi-gcc"
    assert payload["profile"] == "mcu"


def test_run_build_missing_toolchain_for_linux_target(monkeypatch) -> None:
    """A missing Linux toolchain reports the aarch64 compiler explicitly."""
    monkeypatch.setattr(firmware_build.shutil, "which", lambda _: None)
    with pytest.raises(firmware_build.ToolchainMissingError, match="aarch64-linux-gnu-gcc"):
        firmware_build.run_build("linux-aarch64")


# ---------------------------------------------------------------------------
# Companion artefacts
# ---------------------------------------------------------------------------


def test_linux_rt_budget_doc_present_and_complete() -> None:
    """The companion doc must exist + carry the section headings that
    the J-R8.0.2 tooling indexes against."""
    path = (
        Path(__file__).resolve().parents[2]
        / "docs" / "system" / "LINUX_RT_BUDGET.md"
    )
    assert path.exists(), f"LINUX_RT_BUDGET.md missing at {path}"
    text = path.read_text(encoding="utf-8")
    # Headings the J-R8.0.2 checker will index.
    assert "## 1. Kernel Requirements" in text
    assert "## 2. Per-Algorithm Tick Budgets" in text
    assert "## 4. Cyclictest Targets" in text
    # Specific names the SR will hang off.
    assert "PREEMPT_RT" in text
    assert "cyclictest" in text


def test_check_linux_rt_runs_clean_on_current_host() -> None:
    """``tools/check_linux_rt.py`` must run + return one of the
    documented status tokens. We don't assert the specific token
    because it depends on the CI runner's kernel."""
    repo = Path(__file__).resolve().parents[2]
    script = repo / "tools" / "check_linux_rt.py"
    proc = subprocess.run(
        [sys.executable, str(script), "--report", "--json"],
        check=False, capture_output=True, text=True, timeout=10,
    )
    # Exit code 0 (PASS / WARN / SKIP) is fine for this stub; 1 = FAIL
    # (non-preemptible kernel) would also be a valid runtime answer
    # but should not crash CI — we just assert the tool didn't blow up
    # with an unexpected return code.
    assert proc.returncode in (0, 1), (
        f"check_linux_rt.py crashed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    # JSON output must be parseable + carry the schema marker.
    payload = json.loads(proc.stdout)
    assert payload["schema_version"] == 1
    assert payload["status"] in {"PASS", "WARN", "FAIL", "SKIP"}, payload


# ---------------------------------------------------------------------------
# Internal helper: profile→toolchain table is exhaustive
# ---------------------------------------------------------------------------


def test_profile_toolchain_table_covers_all_profiles_in_use() -> None:
    """Every profile that appears in ``_TARGETS`` must have an entry
    in ``_PROFILE_TOOLCHAIN``; otherwise ``_toolchain_for`` would
    raise at use-time which is harder to debug than a static gate."""
    profiles_in_use = {t.profile for t in firmware_build._TARGETS.values()}
    profiles_known = set(firmware_build._PROFILE_TOOLCHAIN)
    missing = profiles_in_use - profiles_known
    assert not missing, (
        f"profiles in use but missing from _PROFILE_TOOLCHAIN: {missing}"
    )
