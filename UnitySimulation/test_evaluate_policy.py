"""Offline checks for the Python mirror of the Unity inference inputs."""
import unittest
from unittest.mock import Mock

import numpy as np

from evaluate_policy import EDGES, IDS, inputs, rollout


class PolicyChecks(unittest.TestCase):
    def test_training_and_test_inputs_are_distinct(self):
        from generate_inputs import PROJECT, training_cases
        import json
        episodes = json.loads((PROJECT / "Assets/Resources/TrainingV2.json").read_bytes())["cases"]
        tests = json.loads((PROJECT / "Artifacts/v2-test.json").read_bytes())
        def signature(case):
            return inputs(case["snapshot"], "node_11")["obs_0"].tobytes()
        observed = {signature(c) for c in episodes}
        observed.update(signature(c["second"]) for c in episodes if "second" in c)
        self.assertEqual([c["snapshot"] for c in episodes], [c["snapshot"] for c in training_cases()])
        self.assertEqual(len({signature(c) for c in tests}), 40)
        self.assertTrue(observed.isdisjoint(map(signature, tests)))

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

    def test_history_and_dead_end(self):
        trail = ["node_22", "floor2_mid_stairs"]
        self.snapshot["segments"]["floor1_mid_stairs|floor2_mid_stairs"] = "blocked"
        feed = inputs(self.snapshot, trail[-1], trail)
        values = feed["obs_0"][0]
        self.assertEqual(len(values), 101)
        self.assertEqual(values[75:88].tolist(), [p in trail for p in IDS])
        self.assertEqual(values[88:].tolist(), [p == "node_22" for p in IDS])
        self.assertEqual(feed["action_masks"][0].tolist(), [0] * 13 + [1])
        self.assertEqual(inputs(self.snapshot, trail[-1])["action_masks"].sum(), 2)

    def test_second_frame_on_third_decision(self):
        model = Mock()
        choices = ["floor2_left_stairs", "floor1_left_stairs", "STOP"]
        model.run.side_effect = [[np.array([(IDS + ["STOP"]).index(c)])] for c in choices]
        changed = dict(self.snapshot, nodes={})
        case = dict(snapshot=self.snapshot, truth_blocked_edges=[], second=dict(snapshot=changed))
        self.assertEqual(rollout(model, case, "node_21", enhanced=True)[1], "stop")
        self.assertEqual([call.args[1]["obs_0"][0, 13] for call in model.run.call_args_list],
                         [1, 1, 0])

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
