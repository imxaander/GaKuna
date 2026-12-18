import unittest
import copy
from access_v6 import drills, walk
from score_final import follow, score
from generate_v61 import encode61, risks, training_scores, episodes, INVENTORY, PLANS, NODES
from sign_plans import verify


class FinalTests(unittest.TestCase):
    def test_scoring_matches_development_walks(self):
        initial = PLANS.index(("LEFT","RIGHT","RIGHT","LEFT","LEFT"))
        for case in drills():
            for changed in range(0, len(PLANS), 7):
                for n in NODES:
                    points, outcome = follow(case, n, [initial, changed])
                    expected, result, _ = walk(case, n, initial, changed)
                    self.assertEqual(points, expected)
                    self.assertEqual(score(case,n,points,outcome), result)

    def test_static_and_off(self):
        case = next(drills())
        case["after_moves"] = None
        case["truth"]["closed"] = ["floor1_hall_mid|node_11"]
        direct = PLANS.index(("LEFT","RIGHT","RIGHT","LEFT","LEFT"))
        self.assertEqual(follow(case,"node_11",[direct])[1], "blocked")
        self.assertEqual(follow(case,"node_12",[direct])[1], "exit")
        self.assertEqual(follow(case,"node_11",[]), (["node_11"],"OFF"))

    def test_price_and_missing(self):
        a, b = next(drills())["frames"]
        g, obs = encode61(a, INVENTORY)
        self.assertEqual(len(obs), 279)
        self.assertTrue(risks(g))
        closed, x = encode61(b, INVENTORY, a)
        self.assertFalse(risks(closed))
        self.assertEqual(len(x), 279)
        self.assertEqual(max(zip(training_scores(closed), PLANS))[1], ("STOP",)*5)
        with self.assertRaises(ValueError):
            encode61(dict(a, source="live"), INVENTORY)

    def test_heat_increases_path_cost(self):
        a = next(drills())["frames"][0]
        hot = copy.deepcopy(a)
        hot["nodes"]["node_11"]["air"]["value"] = 45
        g, x = encode61(a, INVENTORY)
        h, y = encode61(hot, INVENTORY)
        path = ("floor1_hall_mid|node_11", "floor1_exit|floor1_hall_mid")
        self.assertGreater(risks(h)[path], risks(g)[path])
        self.assertNotEqual(x[-42::3], y[-42::3])

    def test_targets_reach_exit_or_stop(self):
        for case in drills():
            a, b = case["frames"]
            g, _ = encode61(b, INVENTORY, a)
            table = training_scores(g)
            states, _ = verify(g, table.index(max(table)))
            self.assertTrue(set(states) <= {"exit","stop"})
            self.assertEqual(len(states), len(NODES))

    def test_unity_shapes(self):
        a, b = next(episodes())
        self.assertEqual(len(b["affected"]), len(PLANS))
        self.assertEqual(len(b["continuations"]), len(PLANS))
        self.assertEqual(len(a["mask"]), 16)
        self.assertEqual(len(a["obs"]) + len(a["mask"]), 295)
