import copy
import unittest

from generate_inputs import demo_cases
from generate_v5 import INVENTORY
from thermal_v6 import candidate, observations, POINTS, NODES, features


class ThermalTests(unittest.TestCase):
    def setUp(self):
        self.s = next(demo_cases())["snapshot"]
        for n, data in self.s["nodes"].items():
            if not INVENTORY[n]:
                data.pop("thermal", None)
            data["air"]["value"] = 29
        self.s["nodes"]["node_11"]["air"]["value"] = 30
        self.s["nodes"]["node_12"]["air"]["value"] = 32

    def test_middle_landing(self):
        key = "floor1_mid_stairs"
        self.assertIsNone(candidate(self.s, INVENTORY, radius=6)["points"][key]["score"])
        g = candidate(self.s, INVENTORY)
        p = g["points"][key]
        self.assertEqual(p["weights"], {"node_11": .5, "node_12": .5})
        self.assertAlmostEqual(p["air"], 31)
        self.assertEqual(p["penalty"], .5)
        self.assertTrue(g["provisional"])
        self.assertEqual(len(observations(g)), len(features(g)) + 2*len(g["edges"]) + 12*len(NODES) + 5*len(POINTS))

    def test_missing_and_stale(self):
        self.s["nodes"]["node_23"].pop("thermal")
        self.s["nodes"]["node_11"]["air"]["timestamp"] -= 6
        g = candidate(self.s, INVENTORY)
        self.assertEqual(g["nodes"]["node_23"]["state"], "missing")
        self.assertEqual(g["nodes"]["node_11"]["state"], "stale")
        self.assertEqual(g["nodes"]["node_12"]["state"], "ambient")
        self.assertTrue(g["edges"]["node_22|node_23"]["uncertain"])

    def test_rise(self):
        old = copy.deepcopy(self.s)
        self.s["timestamp"] += 10
        for data in self.s["nodes"].values():
            for reading in data.values():
                reading["timestamp"] += 10
        self.s["nodes"]["node_21"]["air"]["value"] = 37
        g = candidate(self.s, INVENTORY, old)
        self.assertAlmostEqual(g["nodes"]["node_21"]["rise"], .8)
        k = "node_21|node_22"
        self.assertGreater(g["edges"][k]["cost_millionths"],
                           candidate(self.s, INVENTORY)["edges"][k]["cost_millionths"])
        with self.assertRaises(ValueError):
            candidate(self.s, INVENTORY, self.s)

    def test_access_and_source(self):
        k = "node_21|node_22"
        self.s["segments"][k] = "unknown"
        self.assertTrue(candidate(self.s, INVENTORY)["edges"][k]["uncertain"])
        with self.assertRaises(ValueError):
            candidate(dict(self.s, source="live"), INVENTORY)
