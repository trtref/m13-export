from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path


TOOLS = Path(__file__).resolve().parents[1]
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import run_frg_legacy_user_journey as subject


class LegacyUserJourneyTests(unittest.TestCase):
    def test_fresh_input_authoring_removes_prior_solution_rows(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary)
            subject.write_indexed_table(
                work / "LAUN.DAT", {index: float(index * 100) for index in range(1, 36)}
            )
            subject.write_indexed_table(
                work / "CHAR.DAT", {index: float(index) for index in range(1, 14)}
            )
            subject.write_indexed_table(
                work / "ERROR.DAT", {index: float(index) for index in range(1, 25)}
            )

            record = subject.author_fresh_inputs(work)
            laun = subject.read_indexed_table(work / "LAUN.DAT", 35)
            char = subject.read_indexed_table(work / "CHAR.DAT", 13)
            error = subject.read_indexed_table(work / "ERROR.DAT", 24)

            self.assertEqual(laun[9], 0.0)
            self.assertEqual(laun[10], 65.0)
            self.assertEqual(laun[11], 55.0)
            self.assertEqual(laun[17], 1050.0)
            self.assertEqual(record["discarded_laun_solution"]["11"], 1100.0)
            self.assertEqual(set(char.values()), {0.0})
            self.assertEqual(set(error.values()), {0.0})

    def test_indexed_table_rejects_missing_rows_and_nonfinite_values(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "table.dat"
            path.write_text("1 0\n3 2\n", encoding="utf-8")
            with self.assertRaisesRegex(subject.LegacyJourneyError, "expected indexed rows"):
                subject.read_indexed_table(path, 3)
            path.write_text("1 nan\n", encoding="utf-8")
            with self.assertRaisesRegex(subject.LegacyJourneyError, "non-finite"):
                subject.read_indexed_table(path, 1)

    def test_aim1_budget_patch_changes_only_the_loop_bound(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary)
            source = subject.chain.discover_legacy_root(subject.ROOT) / "M273N.CPP"
            (work / "M273N.CPP").write_bytes(source.read_bytes())

            record = subject.apply_aim1_iteration_budget(work, 150)
            patched = (work / "M273N.CPP").read_text(encoding="utf-8")

            self.assertTrue(record["applied"])
            self.assertIn("&& tl_cnt<150 && Teta_launch<90.*d2r)", patched)
            self.assertNotIn("&& tl_cnt<100 && Teta_launch<90.*d2r)", patched)
            self.assertEqual(patched.count("if(tl_cnt>=150 || Teta_launch>90.*d2r)"), 1)

    def test_far_pitch_gain_patch_changes_only_the_choice3_update(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary)
            source = subject.chain.discover_legacy_root(subject.ROOT) / "M273N.CPP"
            (work / "M273N.CPP").write_bytes(source.read_bytes())

            record = subject.apply_launcher_far_pitch_gain(work, 16.5)
            patched = (work / "M273N.CPP").read_text(encoding="utf-8")

            self.assertTrue(record["applied"])
            self.assertIn(
                "Teta_launch += (16.5 / Range ) * (rtf[0] - rmf[0]) * d2r;",
                patched,
            )
            self.assertNotIn(
                "Teta_launch += (15. / Range ) * (rtf[0] - rmf[0]) * d2r;",
                patched,
            )
            self.assertEqual(
                patched.count(
                    "Aiming_Angle -= (20. / Range) * (rtf[2] - rmf[2]) * d2r;"
                ),
                1,
            )

    def test_base_pitch_stage1_gain_changes_only_teta0_short_range_update(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary)
            source = subject.chain.discover_legacy_root(subject.ROOT) / "M273N.CPP"
            (work / "M273N.CPP").write_bytes(source.read_bytes())

            record = subject.apply_base_pitch_stage1_gain(work, 7.7)
            patched = (work / "M273N.CPP").read_text(encoding="utf-8")

            self.assertTrue(record["applied"])
            self.assertIn(
                "if(Range<MaxR_stg1)  Teta0 +=(7.7000000000000002 / Range)"
                "*(rtf[0] - rmf[0]); //$$",
                patched,
            )
            self.assertNotIn(
                "if(Range<MaxR_stg1)  Teta0 +=(7 / Range)"
                "*(rtf[0] - rmf[0]); //$$",
                patched,
            )
            self.assertEqual(
                patched.count("else\t     Teta0 +=(RR / Range)*(rtf[0] - rmf[0]);"),
                1,
            )

    def test_missing_outputs_are_reported_without_accepting_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary)
            (work / "tetac.dat").write_text("0 1\n", encoding="utf-8")

            present, missing = subject.collect_artifacts_if_present(
                work, ("tetac.dat", "psic.dat", "zm.dat")
            )

            self.assertEqual(set(present), {"tetac.dat"})
            self.assertEqual(missing, ["psic.dat", "zm.dat"])


if __name__ == "__main__":
    unittest.main()
