"""Paired synthetic V5 comparison. No proposal replacement or device commands."""
import csv
import json
import sys
from collections import Counter, defaultdict
from evaluate_v4 import digest, folder, policy, review, propose
from generate_v5 import TEST, BANK, graph, optimize, features, PLANS
from sign_policy import infer_plan
from sign_v5 import predict, observations, mask

FROZEN = '67509f438ea05171fe178cfa70b7fd8b52692ea325b40754d7186435844dcb8a'


def evaluate(seed):
    if digest(TEST) != FROZEN:
        raise ValueError('Reserved pairs changed')
    seen = {tuple(f['obs']) for pair in json.loads(BANK.read_bytes()) for f in pair}
    old, new = folder/f'V4-{seed}.onnx', folder/f'V5-{seed}.onnx'
    baseline, model = policy(old), policy(new)
    methods = {
        'V4': lambda g,h: propose(baseline,g,h,masked=True),
        'V4_with_V5_mask': lambda g,h: infer_plan(baseline,features(g),mask(g),h),
        'V5': lambda g,h: predict(model,g,h),
    }
    stats = defaultdict(Counter)
    rows = []
    def run(case, kind, group, frames):
        targets = [optimize(g) for g in frames]
        for name, method in methods.items():
            totals = stats[group+'/'+name]
            outputs = []
            history = None
            for step, (g,target) in enumerate(zip(frames,targets)):
                index = method(g,history)
                outputs.append(index)
                history = PLANS[index]
                r = review(g,index,target)
                totals.update(r['states'])
                totals['frames'] += 1
                totals['accepted'] += int(r['accepted'])
                totals['exact'] += int(index == target)
                totals['reference_exits'] += r['reference_states'].count('exit')
                rows.append([group,case,kind,step,name,g['provisional'],' '.join(history),
                             ' '.join(PLANS[target]),' '.join(r['states']),r['accepted'],r['excess_cost']])
            if kind in ('left_heat','right_heat') and targets[0] != targets[1]:
                totals['heat_changes'] += 1
                totals['exact_heat_pairs'] += int(outputs == targets)

    for i,case in enumerate(json.loads(TEST.read_bytes())):
        frames = [graph(s,case['ambient']) for s in case['frames']]
        if any(tuple(observations(g)) in seen for g in frames):
            raise ValueError('Training overlap')
        run(i,case['kind'],'ambient' if case['ambient'] else 'full',frames)
    archive = folder/'v3b-test.json'
    if digest(archive) != 'c3cd74b4c2a8d2de355aad181ab9cace9548f4a0832054ab9ced2df2d6248da4':
        raise ValueError('Archive changed')
    for i,c in enumerate(json.loads(archive.read_bytes())):
        run(i,'legacy','legacy',[graph(c['snapshot'],False)])

    with (folder/f'v5-{seed}-frames.csv').open('w',newline='') as f:
        w = csv.writer(f)
        w.writerow(['group','case','kind','frame','method','provisional','actions','reference',
                    'states','matched_outcomes','excess_cost'])
        w.writerows(rows)
    report = dict(seed=seed, hashes={p.name:digest(p) for p in [TEST,BANK,old,new,archive]}, totals=stats)
    (folder/f'v5-{seed}-comparison.json').write_text(json.dumps(report,indent=2))
    for k,v in stats.items():
        if k.endswith('/V5'):
            print(k,dict(v))


if __name__ == '__main__':
    evaluate(int(sys.argv[1]))
