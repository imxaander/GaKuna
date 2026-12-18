import unittest

from generate_inputs import demo_cases, calculate_routes
from generate_v4 import frame
from sign_plans import OPTIONS, PLANS, optimize, verify
from sign_policy import leg_mask


class MaskTests(unittest.TestCase):
    def test_branch_order_and_local_scope(self):
        clear, warm, left, unknown, mixed, closed = list(demo_cases())
        def disabled(case):
            mask = leg_mask(calculate_routes(case['snapshot']))
            return {i for i, flag in enumerate(mask) if not flag}
        # The ground-floor middle landing has no heat estimate even when clear.
        self.assertEqual(disabled(clear), {11})
        self.assertEqual(disabled(warm), {11})
        self.assertEqual(disabled(left), {1, 7, 11})
        self.assertEqual(disabled(unknown), {3, 11, 13})
        self.assertEqual(disabled(closed), {0, 4, 11})

    def test_training_inference_parity_and_plan_coverage(self):
        for case in demo_cases():
            result = calculate_routes(case['snapshot'])
            data = frame(case['snapshot'])
            self.assertEqual(len(data['obs']), 84)
            self.assertEqual(len(data['scores']), 324)
            self.assertEqual(data['mask'], leg_mask(result))
            it = iter(data['mask'])
            legal = [{choice for choice in choices if next(it)} for choices in OPTIONS]
            self.assertTrue(all('STOP' in group for group in legal))
            best = optimize(result)
            for i, plan in enumerate(PLANS):
                if all(action in group for action, group in zip(plan, legal)):
                    states, _ = verify(result, i)
                    self.assertFalse({'blocked', 'unverified'}.intersection(states))
                else:
                    self.assertNotEqual(i, best)


if __name__ == '__main__':
    unittest.main()
