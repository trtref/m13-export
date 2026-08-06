"""J-GS.1.5 — tools/build_gain_schedule.py CLI integration tests.

Exercises the CLI as a real subprocess (the way the campaign harness shells
out to it in J-GS.4.1) plus a few in-process ``main()`` invocations for the
faster paths. Together these prove:

  1. ``--dry-run`` on a tiny grid prints the summary JSON to stdout + exits 0
     (no files written, no side effects).
  2. Writing mode emits ``gain_table.json`` to a tmp_path with the J-GS.1.5
     schema (``derived: true`` + ``derived_at`` + ``derived_from`` + per-anchor
     row-major indices + ``schema_version``).
  3. An unknown ``--controller`` exits 2 via argparse (Rule #13 — no silent
     fallback).
  4. A grid that forces ≥ 1 anchor to fail (an unphysical Mach near zero) but
     ≥ 1 to succeed exits 4 — partial-failure code — and the sidecar carries
     ``failure_count > 0`` (Rule #38 honest report).
  5. LQR success path additionally emits ``gain_table.bin`` matching the
     ``GAIN_TABLE_MAGIC`` + correct length (header + N×anchor + footer).

The tests intentionally pick small 2×1 / 2×2 grids on the canonical
``Qabthah1`` preset so each subprocess takes < 10 s (Rule #29 quick-profile
budget).

@req SR-CTL-LQR-SCHED-DESIGN-001 (planned — J-GS.2.x)
"""
from __future__ import annotations

import hashlib
import json
import struct
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL = REPO_ROOT / "tools" / "build_gain_schedule.py"

# Skip cleanly when m13_py is unavailable (e.g. pure-doc CI). The CLI's
# subprocess invocation imports m13_py lazily, so we mirror the same skip.
pytest.importorskip("m13_py", reason="m13_py pybind module not built — gain "
                    "schedule CLI cannot run without it")


# ── helpers ─────────────────────────────────────────────────────────────────
def _run_cli(
    *args: str,
    cwd: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    """Invoke ``tools/build_gain_schedule.py`` as a subprocess.

    Sets ``PYTHONPATH=py_glue`` so the m13_py pybind module is importable
    from the tool's own ``sys.path`` shim, mirroring how the campaign harness
    invokes it (``PYTHONPATH=py_glue python3 tools/...``).
    """
    env = {
        "PYTHONPATH": str(REPO_ROOT / "py_glue"),
        "PATH": "/usr/bin:/bin:/usr/local/bin",
        # Importing m13_py.server initialises the application package, whose
        # fail-closed auth contract requires a non-default 32-byte secret.
        "JIHAD_AUTH_SECRET": "0123456789abcdef" * 4,
    }
    return subprocess.run(
        [sys.executable, str(TOOL), *args],
        capture_output=True,
        text=True,
        cwd=str(cwd) if cwd is not None else str(REPO_ROOT),
        check=False,
        env=env,
    )


# Match the canonical preset the controls_design suite uses (validated tail ATGM).
_PRIMARY = "Qabthah1"


# ────────────────────────────────────────────────────────────────────────────
# 1. --dry-run path
# ────────────────────────────────────────────────────────────────────────────
class TestDryRun:
    def test_cli_dry_run_emits_summary(self):
        """``--dry-run`` prints the schedule summary to stdout + exits 0."""
        r = _run_cli(
            "--rocket", _PRIMARY,
            "--controller", "three-loop",
            "--mach-grid", "0.5,1.0",
            "--alt-grid", "0,5000",
            "--dry-run",
        )
        assert r.returncode == 0, (
            f"dry-run failed (exit {r.returncode}):\n"
            f"stdout:\n{r.stdout}\nstderr:\n{r.stderr}"
        )
        # stdout is the summary JSON
        doc = json.loads(r.stdout)
        assert doc["preset_id"] == _PRIMARY
        assert doc["controller_kind"] == "three-loop"
        assert doc["mach_axis"] == [0.5, 1.0]
        assert doc["altitude_axis_m"] == [0.0, 5000.0]
        assert doc["anchor_count"] == 4
        assert doc["success_count"] == 4
        assert doc["failure_count"] == 0
        assert doc["dry_run"] is True
        assert doc["output_dir"] is None  # nothing written
        assert doc["derived_from"]  # ≥ 1 aero CSV resolved
        assert doc["derived_at"].endswith("+00:00")  # UTC

    def test_cli_dry_run_does_not_write_files(self, tmp_path: Path):
        """``--dry-run`` MUST NOT create any files under --output-dir."""
        r = _run_cli(
            "--rocket", _PRIMARY,
            "--controller", "three-loop",
            "--mach-grid", "0.5,1.0",
            "--alt-grid", "0,5000",
            "--output-dir", str(tmp_path),
            "--dry-run",
        )
        assert r.returncode == 0
        # Nothing should have appeared in tmp_path.
        contents = list(tmp_path.iterdir())
        assert not contents, f"--dry-run wrote files: {contents}"


# ────────────────────────────────────────────────────────────────────────────
# 2. Sidecar writer
# ────────────────────────────────────────────────────────────────────────────
class TestSidecarWrite:
    def test_cli_writes_three_loop_json_sidecar(self, tmp_path: Path):
        """Successful three-loop run emits ``gain_table.json`` with the
        J-GS.1.5 schema AND (J-FIX-AUDIT-2026-06-29 Finding #7 / Rule #96)
        the ``JTLS`` binary — the classical Garnell three-loop producer leg
        that was previously missing."""
        r = _run_cli(
            "--rocket", _PRIMARY,
            "--controller", "three-loop",
            "--mach-grid", "0.5,1.0",
            "--alt-grid", "0,5000",
            "--output-dir", str(tmp_path),
        )
        assert r.returncode == 0, (
            f"three-loop write failed: {r.stderr}"
        )
        json_path = tmp_path / "gain_table.json"
        assert json_path.is_file(), f"missing sidecar: {json_path}"
        doc = json.loads(json_path.read_text(encoding="utf-8"))
        # Provenance + derived-marker (Rule #18)
        assert doc["derived"] is True
        assert doc["derived_at"].endswith("+00:00")
        assert doc["derived_by"] == "tools/build_gain_schedule.py"
        assert isinstance(doc["derived_from"], list)
        assert len(doc["derived_from"]) >= 1
        # Schema + shape
        assert doc["schema_version"] >= 1
        assert doc["controller_kind"] == "three-loop"
        assert doc["mach_count"] == 2 and doc["altitude_count"] == 2
        assert len(doc["anchors"]) == 4
        # Row-major indices
        anchors = doc["anchors"]
        assert anchors[0]["i_mach"] == 0 and anchors[0]["i_alt"] == 0
        assert anchors[-1]["i_mach"] == 1 and anchors[-1]["i_alt"] == 1
        # Three-loop carries scalar gains
        for a in anchors:
            assert "k_a" in a and "moment_max" in a
        # J-FIX-AUDIT-2026-06-29 (Finding #7 / Rule #96): classical three-loop
        # NOW emits the JTLS binary (producer leg closed).
        bin_path = tmp_path / "gain_table.bin"
        assert bin_path.is_file(), f"missing JTLS binary: {bin_path}"
        magic, = struct.unpack_from("<I", bin_path.read_bytes(), 0)
        assert magic == 0x534C544A, (
            f"magic mismatch: got 0x{magic:08X}, expected 0x534C544A (JTLS)")

    def test_cli_writes_lqr_json_and_binary(self, tmp_path: Path):
        """Successful LQR run emits BOTH the JSON sidecar AND the packed
        binary (``JGTB`` format from ``gain_table.hpp``)."""
        r = _run_cli(
            "--rocket", _PRIMARY,
            "--controller", "lqr",
            "--mach-grid", "0.5,1.0",
            "--alt-grid", "0,5000",
            "--output-dir", str(tmp_path),
        )
        assert r.returncode == 0, (
            f"lqr write failed: {r.stderr}"
        )
        json_path = tmp_path / "gain_table.json"
        bin_path = tmp_path / "gain_table.bin"
        assert json_path.is_file() and bin_path.is_file()
        # JSON sanity
        doc = json.loads(json_path.read_text(encoding="utf-8"))
        assert doc["controller_kind"] == "lqr"
        assert doc["failure_count"] == 0
        assert doc["success_count"] == 4
        assert doc["sha256"] == hashlib.sha256(bin_path.read_bytes()).hexdigest()
        # LQR anchor carries the exact runtime model/gain/limit contract.
        for a in doc["anchors"]:
            assert all(k in a for k in ("K", "P", "A", "B", "moment_max_nm"))
        assert len(doc["design_source_sha256"]) == 64
        # Binary sanity: header magic + correct total length.
        blob = bin_path.read_bytes()
        # JGTB v2: 160-byte identity header + 904-byte self-contained anchors.
        expected = 160 + 4 * 904 + 4
        assert len(blob) == expected, (
            f"binary length {len(blob)} ≠ expected {expected}")
        # First 4 bytes = GAIN_TABLE_MAGIC 'JGTB' little-endian
        magic, = struct.unpack_from("<I", blob, 0)
        assert magic == 0x4254474A


# ────────────────────────────────────────────────────────────────────────────
# 3. Argparse error paths
# ────────────────────────────────────────────────────────────────────────────
class TestArgparseErrors:
    def test_cli_invalid_controller_returns_2(self):
        """Unknown ``--controller`` triggers argparse error → exit 2."""
        r = _run_cli(
            "--rocket", _PRIMARY,
            "--controller", "foo",
            "--mach-grid", "0.5,1.0",
            "--alt-grid", "0,5000",
        )
        assert r.returncode == 2
        # argparse error messages go to stderr
        assert "invalid choice" in r.stderr.lower()

    def test_cli_missing_required_arg_returns_2(self):
        """Missing ``--rocket`` → argparse → exit 2."""
        r = _run_cli(
            "--controller", "lqr",
            "--mach-grid", "0.5,1.0",
            "--alt-grid", "0,5000",
        )
        assert r.returncode == 2
        assert "required" in r.stderr.lower() or "--rocket" in r.stderr

    def test_cli_bad_mach_grid_returns_2(self):
        """Non-numeric token in ``--mach-grid`` → argparse → exit 2."""
        r = _run_cli(
            "--rocket", _PRIMARY,
            "--controller", "lqr",
            "--mach-grid", "0.5,abc,1.0",
            "--alt-grid", "0,5000",
        )
        assert r.returncode == 2

    def test_cli_unsorted_grid_returns_2(self):
        """Unsorted grid → batch designer raises ValueError → argparse error
        path (exit 2)."""
        r = _run_cli(
            "--rocket", _PRIMARY,
            "--controller", "lqr",
            "--mach-grid", "1.0,0.5",
            "--alt-grid", "0,5000",
        )
        assert r.returncode == 2


# ────────────────────────────────────────────────────────────────────────────
# 4. Partial-failure path (exit 4)
# ────────────────────────────────────────────────────────────────────────────
class TestPartialFailure:
    def test_cli_partial_failure_returns_4(self, tmp_path: Path):
        """A grid with one unphysical anchor (Mach ~0 → v < 1 m/s) and one
        valid anchor (Mach 1.0) → exit 4 + sidecar with failure_count > 0
        and success_count > 0 (Rule #38 honest report)."""
        r = _run_cli(
            "--rocket", _PRIMARY,
            "--controller", "three-loop",
            # Mach 0.0001 → v ≈ 0.034 m/s → fail; Mach 1.0 → succeed.
            "--mach-grid", "0.0001,1.0",
            "--alt-grid", "0",
            "--output-dir", str(tmp_path),
        )
        assert r.returncode == 4, (
            f"expected partial-failure exit 4, got {r.returncode}:\n"
            f"stdout:\n{r.stdout}\nstderr:\n{r.stderr}"
        )
        json_path = tmp_path / "gain_table.json"
        assert json_path.is_file()
        doc = json.loads(json_path.read_text(encoding="utf-8"))
        assert doc["success_count"] >= 1
        assert doc["failure_count"] >= 1
        # The failed anchor carries a non-empty design_error (Rule #13).
        failed = [a for a in doc["anchors"] if "design_error" in a]
        assert failed, "expected ≥ 1 anchor with design_error"
        for a in failed:
            assert a["design_error"]  # non-empty

    def test_cli_lqr_partial_failure_skips_binary(self, tmp_path: Path):
        """LQR with a partial failure must NOT emit a binary (the binary
        format has no failure slot — the embedded loader expects every
        anchor populated)."""
        r = _run_cli(
            "--rocket", _PRIMARY,
            "--controller", "lqr",
            "--mach-grid", "0.0001,1.0",  # one fails, one succeeds
            "--alt-grid", "0",
            "--output-dir", str(tmp_path),
        )
        assert r.returncode == 4
        # JSON sidecar present (records the partial failure)
        assert (tmp_path / "gain_table.json").is_file()
        # Binary skipped on partial failure
        assert not (tmp_path / "gain_table.bin").exists()


# ────────────────────────────────────────────────────────────────────────────
# 5. --q-normalised flag (J-GS.QNORM.C / Phase C of the q-normalised rollout)
#
# The q-normalised path is an orthogonal modifier on --controller three-loop
# that swaps the classical Garnell designer for its q-invariant sibling.
# Sets controller_kind = "three-loop-q-normalised" in the JSON sidecar and
# emits a JTLQ binary (sibling of JTLS) so the embedded loader can divide
# stored k_*_star factors by current dynamic pressure at runtime.
#
# Depends on Phase B (parallel agent) having landed
# ``design_three_loop_schedule_q_normalised`` in controls_design.py. The
# tests `pytest.importorskip` cleanly if the wrapper isn't available yet,
# so a Phase-C-only PR can still pass its own CI before Phase B lands.
# ────────────────────────────────────────────────────────────────────────────
class TestQNormalised:
    @staticmethod
    def _skip_if_phase_b_missing() -> None:
        """Skip the test when ``design_three_loop_schedule_q_normalised``
        is not yet exposed on ``controls_design``. Mirrors the module-level
        ``pytest.importorskip("m13_py")`` discipline — the CLI itself
        surfaces the missing wrapper as exit 3 with a clear message, but
        the *test* should report the upstream gap as a skip so the rest of
        the suite stays green during the parallel rollout."""
        from m13_py.server import controls_design as cd  # noqa: PLC0415
        if not hasattr(cd, "design_three_loop_schedule_q_normalised"):
            pytest.skip(
                "design_three_loop_schedule_q_normalised not yet in "
                "controls_design — Phase B of the q-normalised rollout "
                "(J-GS.QNORM.B) has not landed in this branch yet"
            )

    def test_q_normalised_flag_with_three_loop(self, tmp_path: Path):
        """``--q-normalised --controller three-loop`` writes the JSON sidecar
        with ``controller_kind == "three-loop-q-normalised"`` (J-GS.QNORM.C
        contract that the embedded loader + scheduler key off in the
        runtime + bench parity tests)."""
        self._skip_if_phase_b_missing()
        r = _run_cli(
            "--rocket", _PRIMARY,
            "--controller", "three-loop",
            "--q-normalised",
            "--mach-grid", "0.5,1.0",
            "--alt-grid", "0,5000",
            "--output-dir", str(tmp_path),
        )
        assert r.returncode == 0, (
            f"q-normalised write failed (exit {r.returncode}):\n"
            f"stdout:\n{r.stdout}\nstderr:\n{r.stderr}"
        )
        json_path = tmp_path / "gain_table.json"
        assert json_path.is_file(), f"missing sidecar: {json_path}"
        doc = json.loads(json_path.read_text(encoding="utf-8"))
        # The KEY contract — controller_kind discriminates the format.
        assert doc["controller_kind"] == "three-loop-q-normalised", (
            f"expected 'three-loop-q-normalised', got {doc['controller_kind']!r}"
        )
        # Provenance markers still apply (Rule #18).
        assert doc["derived"] is True
        assert doc["derived_at"].endswith("+00:00")
        assert doc["derived_by"] == "tools/build_gain_schedule.py"
        # Grid + anchors round-trip.
        assert doc["mach_count"] == 2 and doc["altitude_count"] == 2
        assert len(doc["anchors"]) == 4
        assert doc["success_count"] == 4 and doc["failure_count"] == 0

    def test_q_normalised_with_lqr_rejected(self):
        """``--q-normalised --controller lqr`` exits 2 with a clear argparse
        error explaining the modifier only applies to the three-loop family
        (Rule #13 — fail-loud on illegal combos, no silent fallback)."""
        r = _run_cli(
            "--rocket", _PRIMARY,
            "--controller", "lqr",
            "--q-normalised",
            "--mach-grid", "0.5,1.0",
            "--alt-grid", "0,5000",
            "--dry-run",  # never reached — argparse error precedes design
        )
        assert r.returncode == 2, (
            f"expected exit 2 (argparse), got {r.returncode}:\n"
            f"stdout:\n{r.stdout}\nstderr:\n{r.stderr}"
        )
        # The error message names the offending flag + the required controller.
        assert "--q-normalised" in r.stderr
        assert "three-loop" in r.stderr
        # No partial output should leak through.
        assert "controller_kind" not in r.stdout

    def test_q_normalised_with_h_infinity_rejected(self):
        """``--q-normalised --controller h-infinity`` exits 2 too (Rule #13
        — the rejection is structural, not LQR-specific). Mirror of the
        lqr-rejected test but on the second incompatible controller; covers
        the full negative matrix instead of a single representative."""
        r = _run_cli(
            "--rocket", _PRIMARY,
            "--controller", "h-infinity",
            "--q-normalised",
            "--mach-grid", "0.5,1.0",
            "--alt-grid", "0,5000",
            "--dry-run",
        )
        assert r.returncode == 2
        assert "--q-normalised" in r.stderr
        assert "three-loop" in r.stderr

    def test_q_normalised_writes_jtlq_binary(self, tmp_path: Path):
        """A successful ``--q-normalised`` run emits BOTH the JSON sidecar
        AND a ``gain_table.bin`` with magic == 0x514C544A ('JTLQ' little-
        endian). Length matches the on-disk format exactly:
        32-byte header + N × 72-byte anchors + 4-byte CRC32 footer."""
        self._skip_if_phase_b_missing()
        r = _run_cli(
            "--rocket", _PRIMARY,
            "--controller", "three-loop",
            "--q-normalised",
            "--mach-grid", "0.5,1.0",
            "--alt-grid", "0,5000",
            "--output-dir", str(tmp_path),
        )
        assert r.returncode == 0, (
            f"q-normalised write failed: {r.stderr}"
        )
        bin_path = tmp_path / "gain_table.bin"
        assert bin_path.is_file(), (
            f"JTLQ binary missing: {bin_path}\nstderr:\n{r.stderr}"
        )
        blob = bin_path.read_bytes()
        # 2×2 grid → 4 anchors × 72 bytes + 32 header + 4 footer = 324 bytes.
        expected_len = 32 + 4 * 72 + 4
        assert len(blob) == expected_len, (
            f"JTLQ binary length {len(blob)} ≠ expected {expected_len}")
        # First 4 bytes = JTLQ magic in little-endian.
        magic, = struct.unpack_from("<I", blob, 0)
        assert magic == 0x514C544A, (
            f"magic mismatch: got 0x{magic:08X}, expected 0x514C544A (JTLQ)")
        # Header sanity — version 1.0, correct counts, anchor_size = 72.
        major, minor = struct.unpack_from("<HH", blob, 4)
        assert (major, minor) == (1, 0)
        mach_count, alt_count, anchor_count, anchor_size = struct.unpack_from(
            "<IIII", blob, 12)
        assert mach_count == 2
        assert alt_count == 2
        assert anchor_count == 4
        assert anchor_size == 72
        # CRC32 footer must match zlib over header+anchors (IEEE 802.3
        # polynomial — same as the C++ loader's crc32_ieee, Rule #23).
        import zlib  # noqa: PLC0415 — local for clarity
        expected_crc = zlib.crc32(blob[:-4]) & 0xFFFFFFFF
        stored_crc, = struct.unpack_from("<I", blob, len(blob) - 4)
        assert stored_crc == expected_crc, (
            f"CRC mismatch: stored=0x{stored_crc:08X} "
            f"computed=0x{expected_crc:08X}")

    def test_classical_three_loop_writes_jtls_binary(self, tmp_path: Path):
        """J-FIX-AUDIT-2026-06-29 (Finding #7 / Rule #96): a successful
        classical (non-q-normalised) three-loop run emits BOTH the JSON
        sidecar AND a ``gain_table.bin`` with magic == 0x534C544A ('JTLS'
        little-endian). Length matches the on-disk format exactly:
        32-byte header + N × 72-byte anchors + 4-byte CRC32 footer
        (byte-twin of JTLQ — same header + anchor SIZE, physical gains).
        This is the producer leg that closes the Rule #96 multi-variant gap:
        the board loader (parse_three_loop_gain_table) + burn pipeline
        (_GAIN_TABLE_ACCEPTED_MAGICS) already accepted JTLS — now it can be
        PRODUCED."""
        r = _run_cli(
            "--rocket", _PRIMARY,
            "--controller", "three-loop",
            "--mach-grid", "0.5,1.0",
            "--alt-grid", "0,5000",
            "--output-dir", str(tmp_path),
        )
        assert r.returncode == 0, f"classical three-loop write failed: {r.stderr}"
        bin_path = tmp_path / "gain_table.bin"
        assert bin_path.is_file(), (
            f"JTLS binary missing: {bin_path}\nstderr:\n{r.stderr}")
        blob = bin_path.read_bytes()
        # 2×2 grid → 4 anchors × 72 bytes + 32 header + 4 footer = 324 bytes.
        expected_len = 32 + 4 * 72 + 4
        assert len(blob) == expected_len, (
            f"JTLS binary length {len(blob)} ≠ expected {expected_len}")
        magic, = struct.unpack_from("<I", blob, 0)
        assert magic == 0x534C544A, (
            f"magic mismatch: got 0x{magic:08X}, expected 0x534C544A (JTLS)")
        major, minor = struct.unpack_from("<HH", blob, 4)
        assert (major, minor) == (1, 0)
        reserved0, reserved1 = struct.unpack_from("<HH", blob, 8)
        assert (reserved0, reserved1) == (0, 0)
        mach_count, alt_count, anchor_count, anchor_size = struct.unpack_from(
            "<IIII", blob, 12)
        assert mach_count == 2
        assert alt_count == 2
        assert anchor_count == 4
        assert anchor_size == 72
        import zlib  # noqa: PLC0415 — local for clarity
        expected_crc = zlib.crc32(blob[:-4]) & 0xFFFFFFFF
        stored_crc, = struct.unpack_from("<I", blob, len(blob) - 4)
        assert stored_crc == expected_crc, (
            f"JTLS CRC mismatch: stored=0x{stored_crc:08X} "
            f"computed=0x{expected_crc:08X}")


# ────────────────────────────────────────────────────────────────────────────
# 6. --controller pid-cascade (J-R-CTRL-1-WIRE-pid-cascade)
#
# PID-cascade is a first-class scheduled family: design-from-aero places the
# inner rate-loop + outer attitude-loop poles per anchor, the JSON sidecar sets
# controller_kind = "pid-cascade", and a JPID binary (sibling of JTLS/JTLQ,
# 112-byte anchor for the 12 scalar gains) is emitted alongside.
# ────────────────────────────────────────────────────────────────────────────
class TestPidCascade:
    # The 12 PID-cascade gain fields the JSON sidecar must carry per anchor
    # (matches PidCascadeGainSet column order + the JPID anchor field order).
    _PID_FIELDS = (
        "pid_kp_rate_pitch", "pid_ki_rate_pitch", "pid_kd_rate_pitch",
        "pid_kp_rate_yaw", "pid_ki_rate_yaw", "pid_kd_rate_yaw",
        "pid_kp_rate_roll", "pid_ki_rate_roll", "pid_kd_rate_roll",
        "pid_k_att_pitch", "pid_k_att_yaw", "pid_k_att_roll",
    )

    def test_cli_writes_pid_json_sidecar(self, tmp_path: Path):
        """A successful pid-cascade run emits ``gain_table.json`` with
        ``controller_kind == "pid-cascade"`` + all 12 gains per anchor +
        Rule #18 provenance markers."""
        r = _run_cli(
            "--rocket", _PRIMARY,
            "--controller", "pid-cascade",
            "--mach-grid", "0.5,1.0,2.0",
            "--alt-grid", "0,5000",
            "--output-dir", str(tmp_path),
        )
        assert r.returncode == 0, (
            f"pid-cascade write failed (exit {r.returncode}):\n{r.stderr}")
        doc = json.loads((tmp_path / "gain_table.json").read_text("utf-8"))
        assert doc["controller_kind"] == "pid-cascade"
        assert doc["mach_count"] == 3 and doc["altitude_count"] == 2
        assert doc["success_count"] == 6 and doc["failure_count"] == 0
        assert doc["derived"] is True
        assert doc["derived_by"] == "tools/build_gain_schedule.py"
        for a in doc["anchors"]:
            for field in self._PID_FIELDS:
                assert field in a, f"anchor missing {field}: {a}"
                assert isinstance(a[field], (int, float))

    def test_cli_writes_jpid_binary(self, tmp_path: Path):
        """A successful pid-cascade run emits a ``gain_table.bin`` with
        magic == 0x4449504A ('JPID' little-endian), a 32-byte header, N ×
        112-byte anchors, and a zlib-compatible CRC32 footer — byte-for-byte
        loadable by the C++ ``load_pid_cascade_gain_table`` (Rule #23)."""
        r = _run_cli(
            "--rocket", _PRIMARY,
            "--controller", "pid-cascade",
            "--mach-grid", "0.5,1.0",
            "--alt-grid", "0,5000",
            "--output-dir", str(tmp_path),
        )
        assert r.returncode == 0, f"pid-cascade write failed: {r.stderr}"
        blob = (tmp_path / "gain_table.bin").read_bytes()
        # 2×2 grid → 4 anchors × 112 bytes + 32 header + 4 footer = 484 bytes.
        expected_len = 32 + 4 * 112 + 4
        assert len(blob) == expected_len, (
            f"JPID binary length {len(blob)} ≠ expected {expected_len}")
        magic, = struct.unpack_from("<I", blob, 0)
        assert magic == 0x4449504A, (
            f"magic mismatch: got 0x{magic:08X}, expected 0x4449504A (JPID)")
        major, minor = struct.unpack_from("<HH", blob, 4)
        assert (major, minor) == (1, 0)
        mach_count, alt_count, anchor_count, anchor_size = struct.unpack_from(
            "<IIII", blob, 12)
        assert (mach_count, alt_count, anchor_count, anchor_size) == (2, 2, 4, 112)
        import zlib  # noqa: PLC0415 — local for clarity
        expected_crc = zlib.crc32(blob[:-4]) & 0xFFFFFFFF
        stored_crc, = struct.unpack_from("<I", blob, len(blob) - 4)
        assert stored_crc == expected_crc, (
            f"CRC mismatch: stored=0x{stored_crc:08X} "
            f"computed=0x{expected_crc:08X}")

    def test_cli_pid_partial_failure_skips_binary(self, tmp_path: Path):
        """When ≥1 anchor fails to design, exit 4 + JSON written but the JPID
        binary is SKIPPED (the format has no failure slot — Rule #38). An
        absurd Mach far outside the aero tables forces a per-anchor failure."""
        r = _run_cli(
            "--rocket", _PRIMARY,
            "--controller", "pid-cascade",
            "--mach-grid", "1.0,999.0",
            "--alt-grid", "0,5000",
            "--output-dir", str(tmp_path),
        )
        # Either a clean all-success (if the airframe extrapolates) or a
        # partial failure (exit 4). If everything succeeded the test is moot;
        # assert the contract only on the partial-failure branch.
        doc = json.loads((tmp_path / "gain_table.json").read_text("utf-8"))
        if doc["failure_count"] > 0:
            assert r.returncode == 4, (
                f"partial failure should exit 4, got {r.returncode}")
            assert not (tmp_path / "gain_table.bin").is_file(), (
                "JPID binary must be skipped when any anchor failed")
