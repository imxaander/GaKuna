import unittest
from access_v6 import drills, passages, walk, LINKS, NODES, INVENTORY, PLANS
from thermal_v6 import candidate, observations


class PassageTests(unittest.TestCase):
    def test_normal_requires_explicit_confirmation(self):
        self.assertEqual(set(passages({}).values()), {"unknown"})
        self.assertEqual(set(passages({}, confirmed_normal=True).values()), {"clear"})
        with self.assertRaises(ValueError):
            passages({}, confirmed_normal="yes")

    def test_features_and_mask(self):
        snapshot = next(drills())["frames"][0]
        k = LINKS[0]
        encodings = set()
        for state in ("clear", "unknown", "suspected", "expired", "blocked"):
            snapshot["segments"][k] = state
            result = candidate(snapshot, INVENTORY)
            encodings.add(tuple(observations(result)))
            self.assertEqual(result["edges"][k]["uncertain"], state != "clear")
        self.assertEqual(len(encodings), 5)

    def test_unsigned_approach(self):
        cases = list(drills())
        self.assertEqual([c["truth"]["closed"][0] for c in cases], LINKS)
        plan = PLANS.index(("LEFT", "RIGHT", "RIGHT", "LEFT", "LEFT"))
        stop = PLANS.index(("STOP",)*len(NODES))
        case = cases[LINKS.index("floor1_exit|floor1_hall_mid")]
        self.assertEqual(walk(case, "node_11", plan, stop)[1:], ("blocked", True))
        self.assertEqual(walk(case, "node_22", plan, stop)[1:], ("incomplete", False))
        self.assertEqual(walk(case, "node_22", stop, plan)[1:], ("correct_stop", False))

    def test_new_decision_only_at_sign(self):
        case = list(drills())[LINKS.index("floor1_right_stairs|floor2_right_stairs")]
        plan = PLANS.index(("LEFT", "RIGHT", "RIGHT", "LEFT", "LEFT"))
        revised = PLANS.index(("LEFT", "RIGHT", "RIGHT", "RIGHT", "RIGHT"))
        path, result, _ = walk(case, "node_22", plan, revised)
        self.assertEqual(path[:3], ["node_22", "node_23", "node_22"])
        self.assertEqual(result, "exit")
