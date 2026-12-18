"""Simulation-only V5 paired episodes. No Unity or device connection."""
import copy
import json
import random
from generate_inputs import PROJECT, calculate_routes, demo_cases
from sign_v5 import prepare, observations, mask, predict
from sign_plans import NODES, OPTIONS, PLANS, ROUTES, features, optimize, verify

INVENTORY = json.loads((PROJECT.parent/'RPI_Server/sensor_inventory.json').read_bytes())
TEST = PROJECT/'Artifacts/v5-pairs.json'
BANK = PROJECT/'Builds/sign-v5.json'
STAIRS = [f'floor1_{s}_stairs|floor2_{s}_stairs' for s in ('left','mid','right')]


def graph(snapshot, ambient):
    return prepare(snapshot, calculate_routes(snapshot), INVENTORY, ambient)


def frame(result):
    best = optimize(result)
    scores = []
    for i, plan in enumerate(PLANS):
        states, _ = verify(result, i)
        matches = sum(a == b for a,b in zip(plan, PLANS[best]))
        invalid = sum(s not in ('exit','stop') for s in states)
        scores.append(round(.2*matches - .3*invalid + .3*(i == best), 4))
    return dict(obs=observations(result), mask=mask(result), scores=scores)


def pairs(seed, count):
    rng = random.Random(seed)
    for i in range(count):
        ambient = bool(i % 2)
        kind = ('left_heat','right_heat','closure','uncertainty','mixed')[i//2 % 5]
        first = next(demo_cases())['snapshot']
        for n,d in first['nodes'].items():
            d['air']['value'] = round(rng.uniform(25,31),4)
            d['thermal']['value'] = round(rng.uniform(29,35),4)
            if ambient and not INVENTORY[n]:
                del d['thermal']
        second = copy.deepcopy(first)
        if kind in ('left_heat','right_heat','mixed'):
            side = kind if kind != 'mixed' else rng.choice(['left_heat','right_heat'])
            for n in (['node_11','node_21'] if side=='left_heat' else ['node_12','node_23']):
                d = second['nodes'][n]
                d['air']['value'] = round(rng.uniform(40,47),4)
                if 'thermal' in d:
                    d['thermal']['value'] = round(rng.uniform(67,85),4)
        if kind in ('closure','uncertainty','mixed'):
            edges = sorted(second['segments'])
            for edge in rng.sample(edges,rng.randint(1,3)):
                second['segments'][edge] = 'unknown' if kind=='uncertainty' else 'blocked'
            if kind == 'closure':
                second['segments'][rng.choice(STAIRS)] = 'blocked'
            if kind == 'uncertainty':
                second['nodes'][rng.choice(NODES)]['air']['timestamp'] -= 6
        frames = [first,second]
        if rng.random() < .5:
            frames.reverse()
        for idx,snapshot in enumerate(frames):
            snapshot['timestamp'] += idx
            for d in snapshot['nodes'].values():
                for reading in d.values():
                    reading['timestamp'] += idx
        yield dict(kind=kind, ambient=ambient, frames=frames)


def generate():
    test = list(pairs(785031,100))
    frozen = json.dumps(test,separators=(',',':')).encode()
    if TEST.exists() and TEST.read_bytes() != frozen:
        raise ValueError('Existing evaluation bank differs')
    if not TEST.exists():
        TEST.write_bytes(frozen)
    held = {tuple(observations(graph(s,c['ambient']))) for c in test for s in c['frames']}
    episodes = [[frame(graph(s,c['ambient'])) for s in c['frames']] for c in pairs(563921,480)]
    if any(tuple(f['obs']) in held for pair in episodes for f in pair):
        raise ValueError('Test overlap')
    BANK.parent.mkdir(exist_ok=True)
    BANK.write_text(json.dumps(episodes,separators=(',',':')))
    print(len(episodes), 'training pairs,',len(held),'distinct reserved observations')


if __name__ == '__main__':
    generate()
