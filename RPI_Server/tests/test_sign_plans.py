import sys
import json
import unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'RPI_Server'))
from routing import calculate_routes, EDGE_IDS
from sign_plans import NODES, LEGS, PLANS, ROUTES, optimize, verify, ambient_comparison


class Coordination(unittest.TestCase):
    def setUp(self):
        self.snapshot = json.loads((ROOT/'simulation-evaluation.json').read_bytes())['runs'][0]['snapshot']

    def test_all_combinations_and_directions(self):
        self.assertEqual(len(set(PLANS)), 324)
        mapping = json.loads((ROOT/'RPI_Server/sign_directions.json').read_bytes())
        for node, options in LEGS.items():
            for label, leg in options.items():
                self.assertEqual(mapping[node][leg[0]]['arrow'], 'CROSS' if label == 'DOWN' else label)
        for routes in ROUTES:
            for _, edges in routes:
                self.assertTrue(set(edges) <= EDGE_IDS)

    def test_coverage_gap_and_reciprocal_signs(self):
        result = calculate_routes(self.snapshot)
        self.assertIsNone(result['point_heat']['floor1_mid_stairs']['score'])
        self.assertEqual(verify(result, optimize(result))[0], ['exit']*5)
        for i, plan in enumerate(PLANS):
            states, _ = verify(result,i)
            if plan[3] == 'DOWN':
                self.assertEqual(states[3], 'unverified')
            if plan[3:] == ('LEFT','RIGHT'):
                self.assertEqual(states[3:], ['cycle','cycle'])

    def test_no_exit_and_missing_passage_data(self):
        for state in ['blocked','unknown']:
            self.snapshot['segments']['floor1_exit|floor1_hall_mid'] = state
            self.assertEqual(PLANS[optimize(calculate_routes(self.snapshot))], ('STOP',)*5)

    def test_missing_readings(self):
        self.snapshot['nodes'] = {}
        self.assertEqual(PLANS[optimize(calculate_routes(self.snapshot))], ('STOP',)*5)

    def test_ambient_experiment_is_separate(self):
        inventory = {n:n == 'node_23' for n in NODES}
        for n in NODES[:-1]:
            del self.snapshot['nodes'][n]['thermal']
        result = calculate_routes(self.snapshot)
        original = json.dumps(result)
        comparison = ambient_comparison(result, inventory)
        self.assertEqual(comparison['candidate_starts'], 5)
        self.assertEqual(json.dumps(result), original)
        self.assertEqual(PLANS[optimize(result)], ('STOP',)*5)
        del self.snapshot['nodes']['node_23']['thermal']
        reduced = ambient_comparison(calculate_routes(self.snapshot), inventory)
        self.assertNotIn('node_23', reduced['ambient_nodes'])
        self.assertLess(reduced['candidate_starts'], 5)
        self.snapshot['segments']['floor1_exit|floor1_hall_mid'] = 'unknown'
        self.assertEqual(ambient_comparison(calculate_routes(self.snapshot), inventory)['candidate_starts'], 0)
        result['source'] = 'live'
        with self.assertRaises(ValueError):
            ambient_comparison(result, inventory)
