"""Compare raw coordinated proposals with no plan substitution."""
import hashlib
import json
import sys
from collections import Counter
from evaluate_v3 import folder, policy, calculate_routes, propose, review, optimize, ROUTES
from sign_plans import PLANS, features


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def evaluate(seed):
    test = folder/'v3b-test.json'
    if digest(test) != 'c3cd74b4c2a8d2de355aad181ab9cace9548f4a0832054ab9ced2df2d6248da4':
        raise ValueError('Unexpected comparison bank')
    bank = folder.parent/'Builds/sign-v4.json'
    seen = {tuple(f['obs']) for pair in json.loads(bank.read_bytes()) for f in pair}
    old = folder/'V3B-41209.onnx'
    new = folder/f'V4-{seed}.onnx'
    baseline = policy(old)
    models = {'v3b': (baseline, False), 'v3b_masked': (baseline, True),
              'v4_masked': (policy(new), True)}
    totals = {name: Counter() for name in [*models, 'reference']}
    rows = []
    for i, case in enumerate(json.loads(test.read_bytes())):
        result = calculate_routes(case['snapshot'])
        if tuple(features(result)) in seen:
            raise ValueError(f'Training overlap at case {i}')
        best = optimize(result)
        plans = {k: propose(m, result, masked=mask) for k, (m, mask) in models.items()}
        plans['reference'] = best
        for name, index in plans.items():
            row = review(result, index, best)
            hidden = sum(bool(set(path).intersection(case['truth_blocked_edges']))
                         for state, path in ROUTES[index] if state == 'exit')
            stats = totals[name]
            stats.update(row['states'])
            stats['accepted_plans'] += int(row['accepted'])
            stats['exact_plans'] += int(index == best)
            stats['hidden_block_paths'] += hidden
            stats['all_exit'] += int(row['states'].count('exit') == 5)
            rows.append(dict(case=i, model=name, actions=PLANS[index], states=row['states'],
                             accepted=row['accepted'], excess_cost=row['excess_cost'], hidden=hidden))
    report = dict(seed=seed, hashes={p.name: digest(p) for p in (old,new,test,bank)},
                  totals=totals, rows=rows)
    (folder/f'v4-{seed}-comparison.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(totals, indent=2))


if __name__ == '__main__':
    evaluate(int(sys.argv[1]))
