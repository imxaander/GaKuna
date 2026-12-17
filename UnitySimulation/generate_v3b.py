"""Second pilot. Include fully observed variants, preserving the original rewards."""
import copy
import json
from generate_v3 import PROJECT, calculate_routes, training_cases, frame
from sign_plans import features


def observed(case):
    snapshot = copy.deepcopy(case['snapshot'])
    for node in snapshot['nodes'].values():
        for reading in node.values():
            reading['timestamp'] = snapshot['timestamp']
    for edge in snapshot['segments']:
        snapshot['segments'][edge] = 'blocked' if edge in case['truth_blocked_edges'] else 'clear'
    return snapshot


if __name__ == '__main__':
    assets = PROJECT/'Assets/Resources'
    bank = json.loads((assets/'TrainingV2.json').read_bytes())['cases']
    episodes = json.loads((assets/'SignTraining.json').read_bytes())
    for case in bank:
        first = frame(observed(case))
        second = frame(observed(dict(case,snapshot=case['second']['snapshot']))) if 'second' in case else first
        episodes.append([first,second])
    (assets/'SignBalanced.json').write_text(json.dumps(episodes))
    seen = {tuple(f['obs']) for pair in episodes for f in pair}
    for file in ['v2-test.json','v3-test.json']:
        for c in json.loads((PROJECT/'Artifacts'/file).read_bytes()):
            seen.add(tuple(features(calculate_routes(c['snapshot']))))
    tests = []
    for case in training_cases(961272, 500):
        if len(tests) % 2:
            case['snapshot'] = observed(case)
        key = tuple(features(calculate_routes(case['snapshot'])))
        if key in seen:
            continue
        seen.add(key)
        tests.append(case)
        if len(tests) == 40:
            break
    assert len(tests) == 40
    (PROJECT/'Artifacts/v3b-test.json').write_text(json.dumps(tests))
