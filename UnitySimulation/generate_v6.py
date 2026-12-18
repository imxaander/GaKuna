"""GaKuna PPO V6 development bank. No controller, hardware or evaluation labels."""
import copy
import json
import random

from generate_v5 import INVENTORY, PROJECT
from sign_v61 import SECONDS, SECONDS_PER_UNIT, encode
from sign_plans import LEGS, NODES, OPTIONS, PLANS, ROUTES, optimize, verify
from sign_v5 import mask
from sign_v61 import candidate
from scenario_bank import LINKS, check_split

BANK = PROJECT / "Builds/sign-v6.json"
FULL = dict.fromkeys(NODES, True)
BITS = {(n, a): 1 << i for i, (n, a) in enumerate(
    (n, a) for n, choices in zip(NODES, OPTIONS) for a in choices)}


def path_reward(g, path):
    elapsed = exposure = 0.
    for key in path:
        e = g["edges"][key]
        elapsed += SECONDS[key]
        exposure += SECONDS[key] * (min(1., e["heat"] + e["rise"] * min(elapsed, 10.)) + e["penalty"])
    return 1. - .22 * min(1., exposure / 45) - .06 * min(1., elapsed / 90)


def scores(g):
    target = optimize(g)
    expected, _ = verify(g, target)
    cache = {}
    values = []
    for i, routes in enumerate(ROUTES):
        states, _ = verify(g, i)
        total = 0.
        for j, (state, (_, path)) in enumerate(zip(states, routes)):
            if state == "exit":
                key = tuple(path)
                if key not in cache:
                    cache[key] = path_reward(g, path)
                total += cache[key]
            elif state == "stop":
                total += .35 if expected[j] == "stop" else -.8
            else:
                total -= 1.5 if state in ("blocked", "unverified") else 1.2
            if PLANS[i][j] == PLANS[target][j]:
                total += .06
        values.append(round(total / len(NODES), 6))
    return values


def continued(plan, start, action):
    """Finish the committed leg then follow updated signs. Exclude the first edge."""
    leg = LEGS[start].get(action)
    if not leg:
        return None
    points = list(leg)
    while points[-1] in NODES:
        n = points[-1]
        next_leg = LEGS[n].get(plan[NODES.index(n)])
        if not next_leg or any(p in points for p in next_leg):
            return None
        points.extend(next_leg)
    return frozenset("|".join(sorted(pair)) for pair in zip(points, points[1:]))


CONTINUATIONS = [[(bit, continued(plan, n, a)) for (n, a), bit in BITS.items()] for plan in PLANS]


def transitions(before, after):
    unavailable = {k for k in LINKS if after["edges"][k]["uncertain"]}
    changed = {k for k in unavailable if not before["edges"][k]["uncertain"]}
    affected = [sum(BITS[n, a] for n, a, (state, path) in zip(NODES, plan, routes)
                    if state == "exit" and changed.intersection(path[1:]))
                for plan, routes in zip(PLANS, ROUTES)]
    success = [sum(bit for bit, path in options if path is not None and unavailable.isdisjoint(path))
               for options in CONTINUATIONS]
    return affected, success


def episode(first, second, inventory):
    before, x = encode(first, inventory)
    after, y = encode(second, inventory, first)
    pair = [dict(v6=True, obs=obs, mask=mask(g), scores=scores(g)) for g, obs in ((before, x), (after, y))]
    pair[1]["affected"], pair[1]["continuations"] = transitions(before, after)
    return pair


def samples(count=640, seed=630451):
    rng = random.Random(seed)
    for i in range(count):
        inventory = FULL if i % 4 == 0 else INVENTORY
        now = 1790000000 + 20 * i
        base = rng.choice([27, 31, 30])
        nodes = {}
        for n in NODES:
            nodes[n] = dict(air=dict(value=round(base + rng.uniform(-1, 1), 4), timestamp=now))
            if inventory[n]:
                nodes[n]["thermal"] = dict(value=round(29 + rng.uniform(-2, 2), 4), timestamp=now)
        first = dict(timestamp=now, source="simulated", nodes=nodes, segments=dict.fromkeys(LINKS, "clear"))
        kind = rng.choice(["heat", "closure", "combined", "uncertain", "reopen", "stable"])
        edge = rng.choice(LINKS)
        if kind == "reopen":
            first["segments"][edge] = "blocked"
        if rng.random() < .35:
            first["segments"][rng.choice(LINKS)] = "blocked"
        hot = rng.choice(NODES)
        if kind in ("heat", "combined"):
            nodes[hot]["air"]["value"] = rng.uniform(32, 38)
        second = copy.deepcopy(first)
        second["timestamp"] += rng.choice([2, 5, 10])
        for readings in second["nodes"].values():
            for data in readings.values():
                data["timestamp"] = second["timestamp"]
        if kind in ("heat", "combined"):
            readings = second["nodes"][hot]
            readings["air"]["value"] += rng.uniform(1, 11)
            if "thermal" in readings:
                readings["thermal"]["value"] = rng.uniform(40, 85)
        if kind in ("closure", "combined"):
            for k in rng.sample(LINKS, rng.choice([1, 1, 2])):
                second["segments"][k] = "blocked"
        if kind == "uncertain":
            second["segments"][edge] = rng.choice(["unknown", "suspected", "expired"])
            if rng.random() < .5:
                second["nodes"][rng.choice(NODES)]["air"]["timestamp"] -= 6
        if kind == "reopen":
            second["segments"][edge] = "clear"
        yield first, second, inventory


if __name__ == "__main__":
    pairs = [episode(*sample) for sample in samples()]
    check_split((step["obs"] for pair in pairs for step in pair),
                lambda s, profile, old: encode(s, FULL if profile == "full" else INVENTORY, old)[1],
                temporal=True)
    BANK.parent.mkdir(exist_ok=True)
    BANK.write_text(json.dumps(pairs, separators=(",", ":"), allow_nan=False))
    print(len(pairs), "V6 pairs, split checked")
