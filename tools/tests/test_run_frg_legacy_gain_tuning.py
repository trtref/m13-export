from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


TOOLS = Path(__file__).resolve().parents[1]
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import run_frg_legacy_gain_tuning as subject


class LegacyGainTuningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.legacy = subject.chain.discover_legacy_root(subject.ROOT)

    def test_patch_uses_exact_old_three_gain_application(self) -> None:
        original = (self.legacy / "PILOT.CPP").read_text(encoding="utf-8")
        patched, record = subject.patch_pilot_old_gain_channel(original)

        self.assertEqual(record["stage"], 6)
        self.assertEqual(record["channel"], 2)
        self.assertEqual(record["gain_order"], list(subject.OLD_GAIN_NAMES))
        self.assertEqual(patched.count("K_w_pitch = gains[0] / q;"), 1)
        self.assertEqual(patched.count("K_i_integ_acc = gains[1] / q;"), 1)
        self.assertEqual(patched.count("K_p_integ_acc = gains[2] / q;"), 1)
        self.assertEqual(patched.count("K_w_yaw = K_w_pitch;"), original.count("K_w_yaw = K_w_pitch;") + 1)

    def test_old_contract_values_are_present_in_provenance_sources(self) -> None:
        manifest = subject.provenance_manifest()
        action_source = Path(manifest["gain_application"]["path"]).read_text(encoding="utf-8")
        bounds_source = Path(manifest["action_dimension_and_bounds"]["path"]).read_text(
            encoding="utf-8"
        )
        stage_source = Path(manifest["stage_channel_selection"]["path"]).read_text(
            encoding="utf-8"
        )
        initial_source = Path(manifest["initial_action"]["path"]).read_text(encoding="utf-8")

        self.assertIn("K_w_pitch = RL_action[idx++]/q;", action_source)
        self.assertIn("K_i_integ_acc = RL_action[idx++]/q;", action_source)
        self.assertIn("K_p_integ_acc = RL_action[idx++]/q;", action_source)
        self.assertIn("SimSet.ActionDim = 3;", bounds_source)
        self.assertIn("SimSet.ActionLimit = [1e-5,10];", bounds_source)
        self.assertIn("sim.Stage = 6;", stage_source)
        self.assertIn("sim.PrintFlg =1;  sim.Channel = 2;", stage_source)
        self.assertIn("sim.ActionVec = [3.5, 3.5 , 3.5];", initial_source)

    def test_patch_calibrates_existing_old_aiming_parameter_only_in_choice5(self) -> None:
        original = (self.legacy / "M273N.CPP").read_text(encoding="utf-8")
        patched, record = subject.patch_old_aiming_correction(original)

        self.assertEqual(record["parameters"], ["Aiming_Angle", "Teta_launch"])
        self.assertEqual(record["minimum_deg"], -1.0)
        self.assertEqual(record["maximum_deg"], 1.0)
        self.assertEqual(
            patched.count("Aiming_Angle += legacy_aiming_offset_deg * d2r;"),
            1,
        )
        choice5 = patched.index("else if(nchoice==5)")
        correction = patched.index("Aiming_Angle += legacy_aiming_offset_deg * d2r;")
        self.assertGreater(correction, choice5)
        self.assertEqual(
            patched.count("Teta_launch += legacy_launch_elevation_offset_deg * d2r;"),
            1,
        )
        self.assertEqual(patched.count("Xtrgt += legacy_aimpoint_bias_m[0];"), 1)
        self.assertEqual(patched.count("Ytrgt += legacy_aimpoint_bias_m[1];"), 1)
        self.assertEqual(patched.count("Ztrgt += legacy_aimpoint_bias_m[2];"), 1)

    def test_impact_patch_interpolates_measurement_without_changing_physics(self) -> None:
        original = (self.legacy / "SUBSYS.CPP").read_text(encoding="utf-8")
        patched, record = subject.patch_old_impact_measurement(original)

        self.assertTrue(record["measurement_only"])
        self.assertFalse(record["physics_or_control_modified"])
        self.assertEqual(patched.count("legacy_interpolated_impact_valid = true;"), 1)
        self.assertEqual(patched.count("legacy_previous_rmf_m[0] = rmf[0];"), 1)

    def test_clamp_uses_old_declared_action_limits(self) -> None:
        self.assertEqual(subject.clamp_old_gain(-1.0), subject.OLD_GAIN_MINIMUM)
        self.assertEqual(subject.clamp_old_gain(11.0), subject.OLD_GAIN_MAXIMUM)
        self.assertEqual(subject.clamp_old_gain(3.5), 3.5)

    def test_safe_result_rejects_nonfinite_time_and_large_error(self) -> None:
        self.assertEqual(
            subject.is_safe_result({"terminal_error_m": math.inf, "time": 400.0}, 400.0),
            (False, "nonfinite_result"),
        )
        self.assertEqual(
            subject.is_safe_result({"terminal_error_m": 10_001.0, "time": 400.0}, 400.0),
            (False, "terminal_error_above_10km_guard"),
        )
        self.assertEqual(
            subject.is_safe_result({"terminal_error_m": 20.0, "time": 400.0}, 400.0),
            (True, "accepted"),
        )

    def test_candidate_key_is_stable(self) -> None:
        self.assertEqual(
            subject.candidate_key((0.10000000000001, 2.0, 3.0)),
            (0.1, 2.0, 3.0),
        )

    def test_solve_linear_3x3_handles_axis_sign_and_coupling(self) -> None:
        solution = subject.solve_linear_3x3(
            [[2.0, 1.0, 0.0], [0.0, -1.0, 0.0], [0.0, 0.0, 4.0]],
            (5.0, -2.0, 8.0),
        )
        self.assertEqual(solution, (1.5, 2.0, 2.0))

    def test_damped_aimpoint_solver_uses_controllable_subspace(self) -> None:
        solution = subject.solve_damped_least_squares_3x3(
            [[2.0, 0.0, 0.0], [0.0, 0.0, 0.0], [0.0, 0.0, 4.0]],
            (10.0, 7.0, -8.0),
        )

        self.assertAlmostEqual(solution[0], -5.0, places=7)
        self.assertAlmostEqual(solution[1], 0.0, places=7)
        self.assertAlmostEqual(solution[2], 2.0, places=7)

    def test_joint_calibration_improves_coupled_coordinate_minimum(self) -> None:
        initial = {
            "aiming_offset_deg": 0.0,
            "launch_elevation_offset_deg": 0.0,
            "aimpoint_bias_m": [6.25, -6.25, 0.0],
            "terminal_error_m": 720.25,
            "safe": True,
        }

        def fake_evaluate(*args, **kwargs):
            aiming = kwargs["aiming_offset_deg"]
            bias = kwargs["aimpoint_bias_m"]
            error = (
                ((aiming + 0.00085) / 0.0001) ** 2
                + ((bias[0] - 8.05) / 0.1) ** 2
                + ((bias[1] + 8.05) / 0.1) ** 2
            )
            return {
                "aiming_offset_deg": aiming,
                "launch_elevation_offset_deg": kwargs[
                    "launch_elevation_offset_deg"
                ],
                "aimpoint_bias_m": list(bias),
                "terminal_error_m": error,
                "safe": True,
            }

        with patch.object(subject, "evaluate_candidate", side_effect=fake_evaluate):
            evaluations, best = subject.search_old_joint_calibration(
                Path("binary"),
                Path("work"),
                5,
                1,
                (1.0, 1.0, 1.0),
                400.0,
                10,
                initial,
            )

        self.assertTrue(evaluations)
        self.assertLess(best["terminal_error_m"], initial["terminal_error_m"])
        self.assertAlmostEqual(best["aiming_offset_deg"], -0.00085)
        self.assertAlmostEqual(best["aimpoint_bias_m"][0], 8.05)
        self.assertAlmostEqual(best["aimpoint_bias_m"][1], -8.05)
        self.assertEqual(best["aimpoint_bias_m"][2], 0.0)


if __name__ == "__main__":
    unittest.main()
