import unittest
from collections import Counter
from unittest.mock import Mock

from scenario_bank import (COUNTS, GRAPH, INVENTORY, LINKS, NODES, actions, generate,
                           check_split, load, observation, reachable, score, summarize)
from generate_inputs import calculate_routes


class BankTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = load()

    def test_reproduction_and_coverage(self):
        self.assertEqual(generate()["cases"],self.cases)
        self.assertEqual(Counter(c["category"] for c in self.cases),COUNTS)
        self.assertEqual(len({c["id"] for c in self.cases}),200)
        debris = [c["truth"]["debris"] for c in self.cases if c["category"]=="earthquake"]
        self.assertEqual(Counter(map(len,debris)),{1:20,2:20})
        self.assertEqual({e for row in debris for e in row},set(LINKS))
        self.assertEqual(Counter(c["truth"]["fault"] for c in self.cases if c["truth"]["fault"]).most_common()[0][1],5)

    def test_layout_pairing_and_ground_truth_separation(self):
        for case in self.cases:
            for step in range(len(case["frames"])):
                full = observation(case,"full",step)
                actual = observation(case,"installed",step)
                self.assertEqual(set(full),{"source","nodes","segments","timestamp"})
                self.assertEqual(full["source"],"simulated")
                for n in NODES:
                    if n != "node_23":
                        full["nodes"][n].pop("thermal",None)
                self.assertEqual(full,actual)
                result = calculate_routes(actual)
                self.assertEqual(len(result["routes"]),5)
                if case["category"] != "degraded":
                    self.assertNotIn("unknown", actual["segments"].values())
                    for sensors in actual["nodes"].values():
                        for reading in sensors.values():
                            self.assertEqual(actual["timestamp"],reading["timestamp"])
            if case["category"]=="dynamic":
                self.assertEqual(case["after_moves"],1)
                self.assertEqual(set(case["frames"][0]["segments"].values()),{"clear"})
                self.assertTrue(case["truth"]["heat"] or case["truth"]["closed"])
                self.assertEqual(observation(case,"full",1),observation(case,"full",9))

    def test_off_bypasses_inference(self):
        model = Mock()
        for c in self.cases:
            if not c["active"]:
                self.assertEqual(actions(c,model,"full"),dict.fromkeys(NODES,"OFF"))
                self.assertEqual(score(c,NODES[0],[NODES[0]],"STOP"),"false_activation")
        model.assert_not_called()

    def test_split_guard(self):
        with self.assertRaises(ValueError):
            check_split([[1,2]],lambda snapshot, profile: [1,2])

    def test_hidden_block_and_dynamic_event(self):
        c = next(c for c in self.cases if c["truth"]["fault"]=="hidden_closure")
        self.assertEqual(c["frames"][0]["segments"][c["truth"]["debris"][0]],"unknown")
        path = ["node_11","floor1_hall_mid",GRAPH["exit"]]
        trial = dict(active=True,after_moves=1,truth={"closed":["floor1_hall_mid|node_11"]})
        self.assertEqual(score(trial,"node_11",path,"exit"),"exit")
        trial["truth"]["closed"] = ["floor1_exit|floor1_hall_mid"]
        self.assertFalse(reachable(trial,"node_11"))
        self.assertEqual(score(trial,"node_11",path,"exit"),"blocked")
        self.assertEqual(score(trial,"node_11",path[:1],"STOP"),"correct_stop")
        self.assertEqual(score(trial,"node_11",path[:2],"STOP"),"incomplete")

    def test_stops_cannot_inflate_completion(self):
        rows = [dict(profile=p,case=c["id"],start=n,points=[n],
                     outcome="STOP" if c["active"] else "OFF")
                for p in INVENTORY for c in self.cases for n in NODES]
        self.assertEqual(len(rows),2000)
        for profile in summarize(rows).values():
            self.assertEqual(profile["normal"]["off"],100)
            self.assertEqual(profile["operational"]["reachable"],674)
            self.assertEqual(profile["degraded"]["reachable"],127)
            self.assertFalse(profile["operational"]["target_met"])
            self.assertEqual(profile["operational"]["completion"],0)
        for invalid in (rows[:-1],rows+[rows[0]]):
            with self.assertRaises(ValueError):
                summarize(invalid)


if __name__ == "__main__":
    unittest.main()
