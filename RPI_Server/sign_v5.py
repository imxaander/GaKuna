"""V5 preprocessing shared by Unity training and offline dashboard comparisons."""
import copy
from routing import POINTS, _point_heat
from sign_plans import NODES, OPTIONS, PLANS, ROUTES, features
from sign_policy import infer_plan


def prepare(snapshot, original, inventory, ambient=True):
    if snapshot['source'] != 'simulated':
        raise ValueError('Simulation only')
    result = dict(original, edges=copy.deepcopy(original['edges']), ambient_nodes=[])
    result['provisional'] = False
    if not ambient:
        return result
    nodes = copy.deepcopy(result['nodes'])
    for name, node in nodes.items():
        if inventory.get(name) is False and node['source'] == 'air_only' and 'thermal' not in snapshot['nodes'][name]:
            node['partial'] = False
            result['provisional'] = True
            result['ambient_nodes'].append(name)
    estimates = {n: _point_heat(point, nodes) for n, point in POINTS.items()}
    for key, edge in result['edges'].items():
        edge['uncertain'] = edge['state'] != 'clear' or any(
            estimates[n]['partial'] or estimates[n]['score'] is None for n in key.split('|'))
    return result


# A direction needs at least one simple continuation. Other signs can still
# choose a conflicting direction, so the joint proposal requires verification.
PATHS = {(n, a): set() for n, choices in zip(NODES, OPTIONS) for a in choices}
for plan, routes in zip(PLANS, ROUTES):
    for node, action, (state, edges) in zip(NODES, plan, routes):
        if state == 'exit':
            PATHS[node, action].add(tuple(edges))


def mask(result):
    available = {k for k,e in result['edges'].items() if e['state']=='clear' and not e['uncertain']}
    return [a == 'STOP' or any(available.issuperset(path) for path in PATHS[n,a])
            for n, choices in zip(NODES, OPTIONS) for a in choices]


def observations(result):
    # De-emphasize repetitive state flags and expose lateral heat differences.
    x = features(result)
    for i in range(0,len(x),6):
        x[i:i+5] = [v * .25 for v in x[i:i+5]]
    scores = [result['nodes'][n]['score'] or 0 for n in NODES]
    x[4] = 2 * (scores[0]-scores[1])
    x[10] = 2 * (scores[2]-scores[4])
    x[16] = float(result['provisional'])
    return x


def predict(model, result, previous=None):
    return infer_plan(model, observations(result), mask(result), previous)
