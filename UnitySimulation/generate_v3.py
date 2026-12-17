"""Compile observable-state rewards for Unity without shipping test cases to the player."""
import json
from generate_inputs import PROJECT, calculate_routes, training_cases
from sign_plans import features, rewards


def frame(snapshot):
    result = calculate_routes(snapshot)
    return dict(obs=features(result), scores=rewards(result))


if __name__ == '__main__':
    bank = json.loads((PROJECT/'Assets/Resources/TrainingV2.json').read_bytes())['cases']
    episodes = []
    for case in bank:
        first = frame(case['snapshot'])
        second = frame(case['second']['snapshot']) if 'second' in case else first
        episodes.append([first, second])
    (PROJECT/'Assets/Resources/SignTraining.json').write_text(json.dumps(episodes))
    seen = {tuple(f['obs']) for pair in episodes for f in pair}
    for case in json.loads((PROJECT/'Artifacts/v2-test.json').read_bytes()):
        seen.add(tuple(features(calculate_routes(case['snapshot']))))
    tests = []
    for case in training_cases(773317, 500):
        key = tuple(features(calculate_routes(case['snapshot'])))
        if key in seen:
            continue
        tests.append(case)
        seen.add(key)
        if len(tests) == 40:
            break
    assert len(tests) == 40
    (PROJECT/'Artifacts/v3-test.json').write_text(json.dumps(tests))
