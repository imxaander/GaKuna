"""Offline checks for the Python mirror of the Unity inference inputs."""
import unittest
from unittest.mock import Mock

import numpy as np

from evaluate_policy import EDGES, IDS, inputs, rollout


class PolicyChecks(unittest.TestCase):
    def setUp(self):
        self.snapshot = {
            "timestamp": 100,
            "nodes": {"node_11": {"air": {"timestamp": 95, "value": 35},
                                  "thermal": {"timestamp": 94, "value": 80}}},
            "segments": {"node_21|node_22": "blocked"},
        }

    def test_observation_and_mask_order(self):
        feed = inputs(self.snapshot, "node_21")
        obs = feed["obs_0"][0]
        self.assertEqual(len(obs), 75)
        self.assertEqual(obs[:len(IDS)].sum(), 1)
        self.assertEqual(obs[IDS.index("node_21")], 1)
        self.assertEqual(list(obs[len(IDS):len(IDS)+4]), [1, .5, 0, 0])
        offset = len(IDS) + 20 + EDGES.index("node_21|node_22") * 3
        self.assertEqual(list(obs[offset:offset+3]), [0, 1, 0])
        mask = feed["action_masks"][0]
        self.assertEqual(len(mask), 14)
        self.assertEqual(mask.sum(), 2)
        self.assertEqual(mask[IDS.index("floor2_left_stairs")], 1)
        self.assertEqual(mask[-1], 1)

    def test_stops_on_hidden_block_loop_or_stop(self):
        model = Mock()
        case = {"snapshot": self.snapshot, "truth_blocked_edges": []}
        for choices, blocked, outcome in [
                (["floor2_left_stairs"], ["floor2_left_stairs|node_21"], "blocked"),
                (["floor2_left_stairs", "node_21"], [], "loop"),
                (["STOP"], [], "stop")]:
            case["truth_blocked_edges"] = blocked
            model.run.side_effect = [[np.array([(IDS + ["STOP"]).index(c)])] for c in choices]
            self.assertEqual(rollout(model, case, "node_21")[1], outcome)


if __name__ == "__main__":
    unittest.main()
