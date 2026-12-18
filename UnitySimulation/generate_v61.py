"""Final offline PPO tuning round. Shares the SignV6 player, with a distinct encoder."""
import json
import math
import random
from generate_v6 import (INVENTORY, FULL, NODES, LINKS, PROJECT, SECONDS, PLANS, LEGS,
                         ROUTES, samples, encode, transitions, check_split)
from sign_v61 import encode61, risks
from sign_v5 import mask

BANK = PROJECT / "Builds/sign-v61.json"


def training_scores(g):
    costs = risks(g)
    outcomes = []
    for i, routes in enumerate(ROUTES):
        exits = bad = 0
        cost = 0.
        for j, (state, path) in enumerate(routes):
            if state == "exit" and tuple(path) in costs:
                exits += 1
                # Each extra edge before the next sign can become inaccessible
                # after the first move without a new instruction reaching the person.
                cost += costs[tuple(path)] + 1.6 * (len(LEGS[NODES[j]][PLANS[i][j]]) - 1)
            elif state != "stop":
                bad += 1
        outcomes.append((bad, -exits, cost))
    best = min(range(len(PLANS)), key=lambda j: outcomes[j])
    _, neg_max, minimum = outcomes[best]
    table = []
    for i, (bad, neg_count, cost) in enumerate(outcomes):
        matches = sum(a == b for a, b in zip(PLANS[i], PLANS[best]))
        regret = math.tanh(max(0., cost - minimum) / 6) if neg_count == neg_max else 0.
        table.append(round(.18 * matches + .28 * (i == best) - .45 * bad -
                           .2 * (neg_count - neg_max) - .32 * regret, 6))
    return table


def episodes():
    rng = random.Random(817431)
    for i, (first, second, inventory) in enumerate(samples(800, seed=710926)):
        # Balanced lateral hot spots plus the original closure, reopening and fault cases.
        if i % 5 in (0, 1):
            affected = ("node_11", "node_21") if i % 5 == 0 else ("node_12", "node_23")
            for n in affected:
                d = second["nodes"][n]
                d["air"]["value"] = rng.uniform(39, 48)
                if "thermal" in d:
                    d["thermal"]["value"] = rng.uniform(58, 84)
            if rng.random() < .5:
                for n in affected:
                    for key, data in first["nodes"][n].items():
                        new = second["nodes"][n][key]
                        data["value"], new["value"] = new["value"], data["value"]
        a, x = encode61(first, inventory)
        b, y = encode61(second, inventory, first)
        pair = [dict(v6=True, obs=obs, mask=mask(g), scores=training_scores(g)) for g, obs in ((a, x), (b, y))]
        pair[1]["affected"], pair[1]["continuations"] = transitions(a, b)
        yield pair


if __name__ == "__main__":
    pairs = list(episodes())
    check_split((step["obs"] for pair in pairs for step in pair),
                lambda s, profile, old: encode61(s, FULL if profile == "full" else INVENTORY, old)[1],
                temporal=True)
    BANK.parent.mkdir(exist_ok=True)
    BANK.write_text(json.dumps(pairs, separators=(",", ":"), allow_nan=False))
    print(len(pairs), "V6.1 pairs, split checked")
