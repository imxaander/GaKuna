"""Compare the Unity editor inference export with the real dashboard policy."""
import json
import unittest
from decision_presets import ROOT, PROJECT, V61_SHA, INVENTORY, resources
from ppo_policy import compare_v61


class DecisionDemoTests(unittest.TestCase):
    def check_faces(self, actual, plan):
        expected = []
        for node, action, state in zip(plan["nodes"], plan["proposal"], plan["states"]):
            path = plan["proposal_paths"][node]
            edges = [plan["edges"]["|".join(sorted(pair))] for pair in zip(path, path[1:])]
            tentative = state != "exit" or any(e["uncertain"] or e["provisional"] for e in edges)
            if action in ("LEFT", "RIGHT"):
                expected.append(("AMBER_" if tentative else "GREEN_") + action)
            else:
                expected.append({"DOWN": "CROSS", "STOP": "STOP"}[action])
        self.assertEqual(actual, expected)

    def test_checkpoint_and_input_export(self):
        model, data = resources()
        self.assertEqual((ROOT/"DecisionV61.onnx").read_bytes(), model)
        self.assertEqual(json.loads((ROOT/"DecisionCases.json").read_bytes()), json.loads(data))

    def test_all_actions_outcomes_and_traces(self):
        unity = json.loads((PROJECT/"Artifacts/decision-unity.json").read_bytes())
        bundle = json.loads((ROOT/"DecisionCases.json").read_bytes())
        self.assertEqual(unity["source_checkpoint"], V61_SHA)
        self.assertEqual(bundle["sha256"], V61_SHA)
        self.assertEqual(len(bundle["cases"]), 4)
        self.assertEqual(set(unity["decisions"]), {"D1","D2","D3","D4"})
        for case in bundle["cases"]:
            prior = None
            for step, data in enumerate(case["frames"]):
                with self.subTest(case=case["id"], frame=step):
                    snapshot = data["snapshot"]
                    self.assertEqual([n for n,d in snapshot["nodes"].items() if "thermal" in d], ["node_23"])
                    observed = compare_v61(snapshot, INVENTORY, prior)
                    self.check_faces(unity["faces"][case["id"]][step], observed)
                    result = unity["decisions"][case["id"]][step]
                    self.assertEqual(result["proposal"], list(observed["proposal"]))
                    self.assertEqual(result["states"], observed["states"])
                    self.assertEqual(result["proposal_paths"], observed["proposal_paths"])
                    if step:
                        self.assertEqual(snapshot["timestamp"] - prior["timestamp"], 5)
                        self.assertEqual(list(observed["previous"]), unity["decisions"][case["id"]][0]["proposal"])
                    prior = snapshot

    def test_six_dashboard_demos(self):
        unity = json.loads((PROJECT/"Artifacts/decision-unity.json").read_bytes())
        original = json.loads((ROOT/"DemoEpisodes.json").read_bytes())
        bundle = json.loads((ROOT/"DecisionCases.json").read_bytes())
        self.assertEqual(len(original), 6)
        self.assertEqual(len(bundle["demos"]), len(original))
        self.assertEqual(len(unity["demos"]), len(original))
        for i, case in enumerate(original, 1):
            with self.subTest(demo=i):
                exported = bundle["demos"][i-1]
                self.assertEqual(exported["name"], case["name"])
                self.assertEqual(exported["frames"][0]["snapshot"], case["snapshot"])
                plan = compare_v61(case["snapshot"], INVENTORY)
                self.check_faces(unity["faces"][str(i)][0], plan)
                actual = unity["demos"][str(i)]
                self.assertEqual(bundle["nodes"], list(plan["nodes"]))
                self.assertEqual(actual["proposal"], list(plan["proposal"]))
                self.assertEqual(actual["states"], plan["states"])
                self.assertEqual(actual["proposal_paths"], plan["proposal_paths"])
