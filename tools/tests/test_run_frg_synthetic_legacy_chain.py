from __future__ import annotations

import math
import sys
import tempfile
import unittest
from pathlib import Path


TOOLS = Path(__file__).resolve().parents[1]
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import run_frg_synthetic_legacy_chain as subject


class SyntheticLegacyChainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.legacy = subject.discover_legacy_root(subject.ROOT)

    def test_trans2_patch_replaces_all_unsafe_string_reads(self) -> None:
        original = (self.legacy / "TRANS2.CPP").read_text(encoding="utf-8")
        patched, record = subject.patch_trans2(original)

        self.assertEqual(record["unsafe_reads_replaced"], 10)
        self.assertEqual(patched.count('"%31s",table_label'), 10)
        self.assertNotIn('"%s",s', patched)
        self.assertEqual(patched.count("char table_label[32] = {};"), 1)

    def test_aero_patch_bounds_both_seven_layer_readers(self) -> None:
        original = (self.legacy / "AERO.CPP").read_text(encoding="utf-8")
        patched, record = subject.patch_aero(original)

        self.assertEqual(record["readers_patched"], 2)
        self.assertEqual(patched.count("constexpr int storage_nz = 7;"), 2)
        self.assertEqual(patched.count("if (k < storage_nz) f_xyz[i][j][k] = temp1;"), 2)
        self.assertEqual(patched.count("*nz = nk < storage_nz ? nk : storage_nz;"), 2)

    def test_subm_patch_converts_three_legacy_path_builders(self) -> None:
        original = (self.legacy / "SUBM.CPP").read_text(encoding="utf-8")
        patched, record = subject.patch_subm(original)

        self.assertEqual(record["paths_patched"], 3)
        self.assertNotIn('sprintf(filepath,"%s\\\\%s",folderpath,filename);', patched)
        self.assertEqual(patched.count('sprintf(filepath,"%s/%s",folderpath,filename);'), 3)

    def test_numeric_table_validation_rejects_short_and_nonfinite_tables(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "table.dat"
            path.write_text("1 2 3\n4 5 6\n", encoding="utf-8")
            self.assertEqual(subject.parse_numeric_table(path, 2)["row_count"], 2)
            with self.assertRaisesRegex(subject.SyntheticChainError, "requires 3 rows"):
                subject.parse_numeric_table(path, 3)
            path.write_text("1 2 nan\n", encoding="utf-8")
            with self.assertRaisesRegex(subject.SyntheticChainError, "non-finite"):
                subject.parse_numeric_table(path, 1)

    def test_phase_result_parser_requires_one_finite_record(self) -> None:
        line = (
            "LEGACY_PHASE_RESULT choice=5 launch=5 target=1 tuning=0 "
            "time_s=411.44 range_m=565000.0 target_azimuth_deg=67.29 "
            "launch_elevation_deg=67.52 aiming_deg=0.20 teta0_deg=65.22 "
            "rmf=(1.0,2.0,3.0) rtf=(4.0,5.0,6.0)"
        )
        parsed = subject.parse_phase_result(line)

        self.assertEqual(parsed["choice"], 5)
        self.assertTrue(math.isclose(parsed["time"], 411.44))
        self.assertTrue(math.isclose(parsed["terminal_error_m"], math.sqrt(27.0)))
        with self.assertRaisesRegex(subject.SyntheticChainError, "expected one"):
            subject.parse_phase_result("")

    def test_last_iteration_parser_accepts_legacy_iter_spelling(self) -> None:
        parsed = subject.parse_last_iteration(
            "iter = 100 and Teta_launch = 67.5 xerr = -138.90 zerr = -1.02"
        )

        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed["iteration"], 100)
        self.assertFalse(parsed["within_100_m_horizontal_criterion"])

    def test_runtime_io_parser_preserves_success_and_failure_provenance(self) -> None:
        parsed = subject.parse_runtime_io(
            "\n".join(
                (
                    "FRG_SYNTHETIC_IO_OPEN path=target3.dat mode=rt",
                    "unrelated sanitizer diagnostic",
                    "FRG_SYNTHETIC_IO_OPEN path=folder/table.dat mode=wt",
                    "FRG_SYNTHETIC_IO_FAIL path=missing.dat mode=rt",
                )
            )
        )

        self.assertEqual(
            parsed["opened"],
            [
                {"path": "target3.dat", "mode": "rt"},
                {"path": "folder/table.dat", "mode": "wt"},
            ],
        )
        self.assertEqual(
            parsed["failed"],
            [{"path": "missing.dat", "mode": "rt"}],
        )

    def test_runtime_path_rejects_absolute_and_parent_escape(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary)
            with self.assertRaisesRegex(subject.SyntheticChainError, "escaped"):
                subject._runtime_path(work, "/tmp/input.dat")
            with self.assertRaisesRegex(subject.SyntheticChainError, "escaped"):
                subject._runtime_path(work, "../input.dat")

    def test_tuning_comparison_marks_unchanged_physics_disconnected(self) -> None:
        nominal = {"choice": 5, "tuning": 0, "range": 10.0, "time": 2.0}
        requested = {"choice": 5, "tuning": 1, "range": 10.0, "time": 2.0}

        comparison = subject.tuning_effect(nominal, requested)

        self.assertFalse(comparison["input_effective"])
        self.assertEqual(comparison["assessment"], "blocked_disconnected_tuning_channel")

    def test_quarantine_removes_case_insensitive_generated_answers_only(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            work = root / "work"
            quarantine = root / "quarantine"
            nested = work / "BL5T1"
            nested.mkdir(parents=True)
            (work / "TETAC.DAT").write_text("old\n", encoding="utf-8")
            (nested / "guidance.dat").write_text("old\n", encoding="utf-8")
            (work / "target3.dat").write_text("input\n", encoding="utf-8")

            records = subject.quarantine_generated_answers(work, quarantine)

            self.assertEqual(
                [record["path"] for record in records],
                ["BL5T1/guidance.dat", "TETAC.DAT"],
            )
            self.assertFalse((work / "TETAC.DAT").exists())
            self.assertFalse((nested / "guidance.dat").exists())
            self.assertTrue((work / "target3.dat").is_file())
            self.assertTrue((quarantine / "TETAC.DAT").is_file())


if __name__ == "__main__":
    unittest.main()
