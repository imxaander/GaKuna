import unittest
from generate_v5 import (INVENTORY, PLANS, OPTIONS, demo_cases, graph, mask,
                         observations, optimize, pairs, verify)


class V5Tests(unittest.TestCase):
    def setUp(self):
        self.snapshot = next(demo_cases())['snapshot']
        for node, readings in self.snapshot['nodes'].items():
            if not INVENTORY[node]:
                del readings['thermal']

    def test_ambient_requires_simulation_and_preserves_strict_flags(self):
        strict = graph(self.snapshot, False)
        provisional = graph(self.snapshot, True)
        self.assertTrue(provisional['provisional'])
        self.assertEqual(verify(strict,optimize(strict))[0], ['stop']*5)
        self.assertEqual(verify(provisional,optimize(provisional))[0], ['exit']*5)
        self.assertTrue(provisional['nodes']['node_11']['partial'])
        self.snapshot['source'] = 'live'
        with self.assertRaises(ValueError):
            graph(self.snapshot,True)

    def test_missing_or_stale_sensor_remains_uncertain(self):
        right = 'floor2_right_stairs|node_23'
        self.snapshot['nodes']['node_23']['thermal']['timestamp'] -= 6
        self.assertTrue(graph(self.snapshot,True)['edges'][right]['uncertain'])
        del self.snapshot['nodes']['node_23']['thermal']
        self.assertTrue(graph(self.snapshot,True)['edges'][right]['uncertain'])
        self.snapshot['nodes']['node_11']['air']['timestamp'] -= 6
        self.assertTrue(graph(self.snapshot,True)['edges']['floor1_hall_mid|node_11']['uncertain'])

    def test_exit_closure_removes_all_directions(self):
        self.snapshot['segments']['floor1_exit|floor1_hall_mid'] = 'blocked'
        self.assertEqual(mask(graph(self.snapshot, True)),
                         [a=='STOP' for choices in OPTIONS for a in choices])

    def test_observation_shape_and_reference_coverage(self):
        for pair in pairs(101,30):
            for s in pair['frames']:
                g = graph(s,pair['ambient'])
                self.assertEqual(len(observations(g)),84)
                flags = iter(mask(g))
                target = PLANS[optimize(g)]
                for choices, action in zip(OPTIONS,target):
                    allowed = [a for a in choices if next(flags)]
                    self.assertIn(action, allowed)
                    self.assertIn('STOP', allowed)


if __name__ == '__main__':
    unittest.main()
