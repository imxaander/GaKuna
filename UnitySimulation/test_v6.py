import unittest
from access_v6 import drills, walk
from generate_v6 import (BITS, INVENTORY, LINKS, NODES, PLANS, SECONDS, encode,
                         episode, samples, scores, transitions)


class TimingTests(unittest.TestCase):
    def test_reference_and_temporal_fields(self):
        self.assertAlmostEqual(SECONDS["floor1_hall_mid|node_11"] + SECONDS["floor1_exit|floor1_hall_mid"], 14)
        first, second = next(drills())["frames"]
        pair = episode(first, second, INVENTORY)
        self.assertEqual(len(pair[0]["obs"]) + 16, 295)
        self.assertEqual(len(pair[0]["mask"]), 16)
        self.assertEqual(len(pair[0]["scores"]), len(PLANS))
        self.assertEqual(sum(pair[0]["obs"][-40::3]), 0)
        self.assertEqual(sum(pair[1]["obs"][-40::3]), 1)
        second["nodes"]["node_11"]["air"]["value"] += 3
        self.assertEqual(pair[0], episode(first, second, INVENTORY)[0])
        g, _ = encode(second, INVENTORY, first)
        self.assertGreater(g["edges"]["floor1_hall_mid|node_11"]["rise"], 0)

    def test_stop_and_exit_reward(self):
        first, second = next(drills())["frames"]
        stop = PLANS.index(("STOP",)*5)
        direct = PLANS.index(("LEFT", "RIGHT", "RIGHT", "LEFT", "LEFT"))
        a, b = (scores(encode(s, INVENTORY)[0]) for s in (first, second))
        self.assertGreater(a[direct], a[stop])
        self.assertGreater(b[stop], b[direct])
        self.assertEqual(b[stop], max(b))

    def test_transition_bits_match_actual_walks(self):
        old = PLANS.index(("LEFT", "RIGHT", "RIGHT", "LEFT", "LEFT"))
        checks = successes = 0
        for case in drills():
            a, b = case["frames"]
            affected, exits = transitions(encode(a, INVENTORY)[0], encode(b, INVENTORY, a)[0])
            for n, action in zip(NODES, PLANS[old]):
                bit = BITS[n, action]
                if affected[old] & bit:
                    for new in range(len(PLANS)):
                        result = walk(case, n, old, new)[1]
                        self.assertEqual(bool(exits[new] & bit), result == "exit")
                        checks += 1
                        successes += result == "exit"
        self.assertGreater(successes, 0)
        self.assertGreater(checks, successes)

    def test_reproducible(self):
        self.assertEqual(list(samples(8)), list(samples(8)))
