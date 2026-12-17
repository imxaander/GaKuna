import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import routing


def snapshot():
    return {
        "timestamp": 100,
        "source": "simulated",
        "nodes": {
            node_id: {
                "air": {"value": 25, "timestamp": 100},
                "thermal": {"value": 30, "timestamp": 100},
            }
            for node_id in routing.SENSOR_IDS
        },
        "segments": {edge: "clear" for edge in routing.EDGE_IDS},
    }


class RoutingTests(unittest.TestCase):
    def test_dht_only_retains_air_and_marks_incomplete(self):
        state = snapshot()
        node = state["nodes"]["node_11"]
        del node["thermal"]
        node["air"]["value"] = 35
        result = routing.calculate_routes(state)
        self.assertEqual(result["nodes"]["node_11"]["source"], "air_only")
        self.assertEqual(result["nodes"]["node_11"]["score"], .5)
        self.assertEqual(result["routes"]["node_11"]["status"], "provisional")
        node["thermal"] = {"value": 80, "timestamp": 94}
        self.assertEqual(routing.calculate_routes(state)["nodes"]["node_11"]["source"], "air_only")
        node["air"]["timestamp"] = 94
        result = routing.calculate_routes(state)
        self.assertEqual(result["nodes"]["node_11"]["source"], "unavailable")
        self.assertIsNone(result["nodes"]["node_11"]["score"])

    def test_symmetric_cool_scenario_is_reproducible(self):
        state = snapshot()
        original = copy.deepcopy(state)
        result = routing.calculate_routes(state)
        route = result["routes"]["node_22"]
        self.assertEqual(route, {
            "status": "prototype",
            "points": [
                "node_22", "node_21", "floor2_left_stairs",
                "floor1_left_stairs", "node_11", "floor1_hall_mid", "floor1_exit",
            ],
            "uncertain_edges": 0,
            "cost_millionths": 21974298,
        })
        self.assertEqual(result, routing.calculate_routes(state))
        self.assertEqual(state, original)
        for item in result["routes"].values():
            path = item["points"]
            for other_id in routing.SENSOR_IDS.intersection(path):
                self.assertEqual(path[path.index(other_id):], result["routes"][other_id]["points"])

    def test_heat_and_blockage_change_the_route(self):
        state = snapshot()
        state["nodes"]["node_21"]["air"]["value"] = 45
        state["nodes"]["node_21"]["thermal"]["value"] = 80
        hot_route = routing.calculate_routes(state)["routes"]["node_22"]["points"]
        self.assertEqual(hot_route[1], "node_23")
        state = snapshot()
        state["segments"]["floor2_left_stairs|node_21"] = "blocked"
        blocked_route = routing.calculate_routes(state)["routes"]["node_21"]["points"]
        self.assertEqual(blocked_route[1], "node_22")
        self.assertNotIn("floor2_left_stairs", blocked_route)

    def test_exit_blocked_gives_no_route(self):
        state = snapshot()
        state["segments"]["floor1_exit|floor1_hall_mid"] = "blocked"
        routes = routing.calculate_routes(state)["routes"]
        for route in routes.values():
            self.assertEqual(route["status"], "no_route")
            self.assertEqual(route["points"], [])

    def test_missing_stale_and_future_readings_stay_uncertain(self):
        state = snapshot()
        state["nodes"]["node_21"]["air"]["timestamp"] = 94
        state["nodes"]["node_21"]["thermal"]["timestamp"] = 101
        result = routing.calculate_routes(state)
        self.assertIsNone(result["nodes"]["node_21"]["score"])
        self.assertEqual(result["routes"]["node_21"]["status"], "provisional")
        state["nodes"]["node_21"]["air"]["timestamp"] = 95
        result = routing.calculate_routes(state)
        self.assertTrue(result["nodes"]["node_21"]["partial"])
        self.assertEqual(result["routes"]["node_21"]["status"], "provisional")

    def test_temperature_sources_are_fused_without_cross_floor_interpolation(self):
        state = snapshot()
        state["nodes"]["node_22"]["air"]["value"] = 45
        state["nodes"]["node_22"]["thermal"]["value"] = 55
        result = routing.calculate_routes(state)
        self.assertAlmostEqual(result["nodes"]["node_22"]["score"], 0.8)
        self.assertEqual(result["point_heat"]["node_11"]["score"], 0)
        self.assertNotIn("node_22", result["point_heat"]["node_11"]["contributors"])

    def test_heatmap_marks_missing_floor_and_partial_coverage(self):
        state = snapshot()
        state["nodes"] = {"node_11": state["nodes"]["node_11"]}
        result = routing.calculate_routes(state)
        grid = result["heatmap"]
        self.assertEqual(len(grid["floors"]["1"]), grid["columns"] * grid["rows"])
        self.assertTrue(any(cell["score"] is not None and cell["partial"] for cell in grid["floors"]["1"]))
        self.assertTrue(all(cell["score"] is None for cell in grid["floors"]["2"]))

    def test_unknown_segments_are_avoided_and_never_treated_as_clear(self):
        state = snapshot()
        del state["segments"]["floor2_left_stairs|node_21"]
        route = routing.calculate_routes(state)["routes"]["node_21"]
        self.assertEqual(route["points"][1], "node_22")
        state["segments"] = {}
        self.assertEqual(routing.calculate_routes(state)["routes"]["node_21"]["status"], "provisional")

    def test_invalid_inputs_are_rejected(self):
        state = snapshot()
        state["nodes"]["node_21"]["air"]["value"] = float("nan")
        with self.assertRaises(ValueError):
            routing.calculate_routes(state)
        state = snapshot()
        state["segments"]["not|a-segment"] = "blocked"
        with self.assertRaises(ValueError):
            routing.calculate_routes(state)
        state = snapshot()
        state["segments"]["floor2_left_stairs|node_21"] = "safe"
        with self.assertRaises(ValueError):
            routing.calculate_routes(state)


if __name__ == "__main__":
    unittest.main()
