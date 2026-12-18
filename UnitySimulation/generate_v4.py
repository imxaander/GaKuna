"""Build the masked PPO bank from training snapshots only."""
import json
from generate_v3b import PROJECT, calculate_routes, observed
from sign_policy import leg_mask
from sign_plans import PLANS, features, optimize, rewards


def frame(snapshot):
    result = calculate_routes(snapshot)
    target = PLANS[optimize(result)]
    # Credit individual actions even when another sign breaks the joint path.
    # Reference actions are used for reward only, never observed or masked in.
    scores = [round(0.5 * reward + 0.1 * sum(a == b for a, b in zip(plan, target)), 6)
              for plan, reward in zip(PLANS, rewards(result))]
    return dict(obs=features(result), scores=scores, mask=leg_mask(result))


def generate():
    cases = json.loads((PROJECT/'Assets/Resources/TrainingV2.json').read_bytes())['cases']
    episodes = []
    for complete in (False, True):
        for case in cases:
            def build(snapshot):
                return frame(observed(dict(case, snapshot=snapshot)) if complete else snapshot)
            first = build(case['snapshot'])
            second = build(case['second']['snapshot']) if 'second' in case else first
            episodes.append([first, second])
    bank = PROJECT/'Builds/sign-v4.json'
    bank.parent.mkdir(exist_ok=True)
    bank.write_text(json.dumps(episodes))
    print(len(episodes), 'episodes')


if __name__ == '__main__':
    generate()
