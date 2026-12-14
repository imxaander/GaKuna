import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from routing import EDGE_IDS, SENSOR_IDS
from simulation_evaluation import evaluate


class SimulationEvaluationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = evaluate()
        cls.runs = {run["id"]: run for run in cls.report["runs"]}

    def test_repeatable_and_covers_every_start(self):
        self.assertEqual(self.report, evaluate())
        for run in self.runs.values():
            self.assertEqual(run["snapshot"]["source"], "simulated")
            for routes in run["comparisons"].values():
                self.assertEqual(set(routes), SENSOR_IDS)
                for route in routes.values():
                    self.assertFalse(route["has_loop"])
                    for first, second in zip(route["points"], route["points"][1:]):
                        self.assertIn("|".join(sorted((first, second))), EDGE_IDS)

    def test_distance_baseline_ignores_heat(self):
        clear = self.runs["clear"]["comparisons"]
        hot = self.runs["hot_left"]["comparisons"]
        for policy in ("shortest_path", "static_sign"):
            for node in SENSOR_IDS:
                self.assertEqual(clear[policy][node]["points"], hot[policy][node]["points"])
        distance = hot["shortest_path"]["node_21"]
        adaptive = hot["hazard_aware"]["node_21"]
        self.assertLess(adaptive["heat_proxy"], distance["heat_proxy"])
        self.assertGreater(adaptive["planned_length"], distance["planned_length"])

    def test_reported_block_triggers_detour_but_hidden_block_can_be_chosen(self):
        reported = self.runs["reported_stair_block"]["comparisons"]
        hidden = self.runs["unobserved_stair_block"]["comparisons"]
        for policy in ("shortest_path", "hazard_aware"):
            self.assertTrue(reported[policy]["node_21"]["reaches_exit"])
        static = reported["static_sign"]["node_21"]
        self.assertFalse(static["reaches_exit"])
        self.assertEqual(static["points"], hidden["static_sign"]["node_21"]["points"])
        self.assertEqual(len(static["blocked_edges_chosen"]), 1)
        self.assertLess(static["traversable_prefix_length"], static["planned_length"])
        self.assertFalse(hidden["shortest_path"]["node_21"]["reaches_exit"])
        self.assertTrue(hidden["hazard_aware"]["node_21"]["reaches_exit"])

    def test_shared_exit_block_disconnects_all_adaptive_routes(self):
        routes = self.runs["exit_blocked"]["comparisons"]
        for node in SENSOR_IDS:
            for policy in ("shortest_path", "hazard_aware"):
                self.assertEqual(routes[policy][node]["points"], [])
                self.assertIsNone(routes[policy][node]["heat_proxy"])
            self.assertFalse(routes["static_sign"][node]["reaches_exit"])

    def test_stale_thermal_produces_partial_estimate(self):
        run = self.runs["stale_thermal"]
        self.assertTrue(run["routing_result"]["nodes"]["node_22"]["partial"])

    def test_held_out_suite_is_distinct_and_uses_the_frozen_policies(self):
        held_out = evaluate("held-out")
        self.assertEqual(held_out, evaluate("held-out"))
        self.assertEqual(held_out["suite"], "held-out-v1")
        self.assertEqual(held_out["policy_versions"], self.report["policy_versions"])
        self.assertEqual(held_out["graph"], self.report["graph"])
        self.assertEqual(len(held_out["runs"]), 5)
        self.assertTrue(self.runs.keys().isdisjoint(run["id"] for run in held_out["runs"]))
        for run in held_out["runs"]:
            self.assertLessEqual(set(run["truth_blocked_edges"]), EDGE_IDS)
            for routes in run["comparisons"].values():
                self.assertEqual(set(routes), SENSOR_IDS)

        false_report = next(run for run in held_out["runs"] if run["id"] == "false_block_report_middle")
        routes = false_report["comparisons"]
        self.assertTrue(routes["static_sign"]["node_22"]["reaches_exit"])
        self.assertNotEqual(routes["static_sign"]["node_22"]["points"],
                            routes["shortest_path"]["node_22"]["points"])


if __name__ == "__main__":
    unittest.main()
