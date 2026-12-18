import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from travel import estimate, load_profile


class TravelTests(unittest.TestCase):
    def setUp(self):
        self.path = ["floor2_mid_stairs", "floor1_mid_stairs", "floor1_hall_mid", "floor1_exit"]
        self.profile = load_profile()
        self.profile.update(hall_mps=2, stairs_mps=1)
        self.edges = {}
        for a, b in zip(self.path, self.path[1:]):
            key = "|".join(sorted((a, b)))
            self.profile["lengths_m"][key] = 4
            self.edges[key] = dict(heat=0.25, heat_complete=True, state="clear")

    def test_two_speeds(self):
        result = estimate(self.path, self.edges, self.profile)
        self.assertEqual(result["travel_s"], 8)
        self.assertEqual(result["exposure_score_s"], 2)

    def test_partial_and_unknown(self):
        edge = next(iter(self.edges.values()))
        edge.update(state="unknown", heat_complete=False)
        result = estimate(self.path, self.edges, self.profile)
        self.assertEqual(result["travel_status"], "conditional")
        self.assertEqual(result["heat_time_fraction"], 0.5)
        self.assertIsNone(result["exposure_score_s"])

    def test_incomplete(self):
        self.assertIsNone(estimate(self.path[:-1], self.edges, self.profile)["travel_s"])
        next(iter(self.edges.values()))["state"] = "blocked"
        self.assertIsNone(estimate(self.path, self.edges, self.profile)["travel_s"])

    def test_bad_profile(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "profile.json"
            for speed in (0, -1, False, float("nan")):
                self.profile["hall_mps"] = speed
                file.write_text(json.dumps(self.profile))
                with self.assertRaises(ValueError):
                    load_profile(file)
