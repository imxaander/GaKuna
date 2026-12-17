"""Frozen comparison of coordinated signs, individual V2 first moves and exhaustive plans."""
from pathlib import Path
import json
import sys
import csv
import hashlib
from collections import Counter
from evaluate_v2 import policy, HERE, rollout, calculate_routes
from sign_plans import NODES, PLANS, LEGS, ROUTES, optimize, verify
from sign_policy import propose, review

folder = HERE / "Artifacts"


def independent(model, snapshot):
    actions = []
    for n in NODES:
        path, _ = rollout(model, dict(snapshot=snapshot, truth_blocked_edges=[]), n, enhanced=True)
        actions.append(next((a for a, leg in LEGS[n].items() if path[1:2] == leg[:1]), 'STOP'))
    return PLANS.index(tuple(actions))


def evaluate(balanced=False):
    tag = 'v3b' if balanced else 'v3'
    source = folder / f'{tag}-test.json'
    digest = ('c3cd74b4c2a8d2de355aad181ab9cace9548f4a0832054ab9ced2df2d6248da4' if balanced else
              '179cc4fab353b84e09ebb27ef94952348f2f1036c7ca8de17e71e5d396c873e1')
    if hashlib.sha256(source.read_bytes()).hexdigest() != digest:
        raise ValueError('Test bank changed')
    models = {str(s): policy(folder / f'V3-{s}.onnx') for s in range(41209,41212)}
    if balanced:
        models.update({f'B{s}': policy(folder / f'V3B-{s}.onnx') for s in range(41209,41212)})
    v2 = policy(folder / 'V2-41209.onnx')
    totals = {}
    with (folder / f'{tag}-signs.csv').open('w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['case','policy','accepted',*NODES,*['status_'+n for n in NODES],'hidden_block_paths'])
        for i, case in enumerate(json.loads(source.read_bytes())):
            snapshot = case['snapshot']
            result = calculate_routes(snapshot)
            best = optimize(result)
            plans = {'reference': best, 'v2_first': independent(v2, snapshot)}
            for seed, model in models.items():
                plan = propose(model, result)
                plans[seed] = plan
                plans[seed+'_checked'] = plan if review(result, plan, best)['accepted'] else best
            for name, plan in plans.items():
                row = review(result, plan, best)
                hidden = sum(bool(set(path).intersection(case['truth_blocked_edges']))
                             for state, path in ROUTES[plan] if state == 'exit')
                stats = totals.setdefault(name, Counter())
                stats.update(row['states'])
                stats['accepted_plans'] += int(row['accepted'])
                stats['all_exit'] += int(row['states'].count('exit') == 5)
                stats['hidden_block_paths'] += hidden
                writer.writerow([i,name,row['accepted'],*PLANS[plan],*row['states'],hidden])
    (folder/f'{tag}-totals.json').write_text(json.dumps(totals, indent=2))
    print(totals)


if __name__ == '__main__':
    evaluate('--balanced' in sys.argv)
