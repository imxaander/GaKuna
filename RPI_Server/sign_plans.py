"""Offline five-sign coordination. No hardware imports or command output."""
from itertools import product
from routing import GRAPH, EDGE_IDS, SENSOR_IDS

NODES = sorted(SENSOR_IDS)
OPTIONS = [('LEFT','RIGHT','STOP') if n != 'node_22' else
           ('LEFT','RIGHT','DOWN','STOP') for n in NODES]
PLANS = list(product(*OPTIONS))
# Unsigned landings continue to the next sign. The hall leads to the sole exit.
HALL = 'floor1_hall_mid'
EXIT = GRAPH['exit']
LEGS = {
    'node_11': {'LEFT': [HALL, EXIT], 'RIGHT': ['floor1_left_stairs','floor2_left_stairs','node_21']},
    'node_12': {'RIGHT': [HALL, EXIT], 'LEFT': ['floor1_right_stairs','floor2_right_stairs','node_23']},
    'node_21': {'LEFT': ['node_22'], 'RIGHT': ['floor2_left_stairs','floor1_left_stairs','node_11']},
    'node_22': {'LEFT': ['node_23'], 'RIGHT': ['node_21'], 'DOWN': ['floor2_mid_stairs','floor1_mid_stairs',HALL,EXIT]},
    'node_23': {'RIGHT': ['node_22'], 'LEFT': ['floor2_right_stairs','floor1_right_stairs','node_12']},
}


def trace(plan, start):
    path = [start]
    edges = []
    while path[-1] != EXIT:
        point = path[-1]
        action = plan[point]
        if action == 'STOP':
            return ('stop' if not edges else 'dead_end'), edges
        for dest in LEGS[point][action]:
            edges.append('|'.join(sorted((path[-1], dest))))
            if dest in path:
                return 'cycle', edges
            path.append(dest)
    return 'exit', edges


ROUTES = [[trace(dict(zip(NODES, p)), n) for n in NODES] for p in PLANS]


def features(result):
    values = []
    for key in sorted(EDGE_IDS):
        edge = result['edges'][key]
        values.extend([float(edge['state'] == s) for s in ('clear','blocked','unknown')])
        values.extend([float(edge['uncertain']), float(edge['heat'] is not None), edge['heat'] or 0.])
    return values


def verify(result, index):
    costs = 0
    states = []
    for state, path in ROUTES[index]:
        if state == 'exit':
            edges = [result['edges'][key] for key in path]
            if any(e['state'] == 'blocked' for e in edges):
                state = 'blocked'
            elif any(e['uncertain'] for e in edges):
                state = 'unverified'
            else:
                costs += sum(e['cost_millionths'] for e in edges)
        states.append(state)
    return states, costs


def optimize(result):
    best = None
    for i in range(len(PLANS)):
        states, cost = verify(result, i)
        if set(states) <= {'exit','stop'}:
            key = (-states.count('exit'), cost, i)
            if best is None or key < best:
                best = key
    return best[2]


def rewards(result):
    target = verify(result, optimize(result))[0]
    penalties = {'cycle': -1., 'dead_end': -.8, 'blocked': -1., 'unverified': -.65}
    def value(j, state):
        if state == 'exit':
            return 1.
        if state == 'stop':
            return .4 if target[j] == 'stop' else -.5
        return penalties[state]
    table = []
    for i in range(len(PLANS)):
        states, cost = verify(result, i)
        table.append(round((sum(value(j, s) for j, s in enumerate(states)) - cost / 200000000) / 5, 6))
    return table


def ambient_comparison(result, inventory):
    """Counterfactual plan for simulation only. Never change actual routing flags."""
    if result.get('source') != 'simulated':
        raise ValueError('Ambient comparison requires simulation')
    from routing import POINTS, _point_heat
    nodes = {n: dict(data) for n, data in result['nodes'].items()}
    fallback = []
    for n, data in nodes.items():
        if inventory.get(n) is False and data['source'] == 'air_only':
            fallback.append(n)
            data['partial'] = False
    if not fallback:
        return None
    estimates = {n: _point_heat(p, nodes) for n, p in POINTS.items()}
    edges = {}
    for key, edge in result['edges'].items():
        uncertain = edge['state'] != 'clear' or edge['heat'] is None or any(
            estimates[n]['partial'] or estimates[n]['score'] is None for n in key.split('|'))
        edges[key] = dict(edge, uncertain=uncertain)
    candidate = dict(edges=edges)
    index = optimize(candidate)
    states, _ = verify(candidate, index)
    return dict(ambient_nodes=sorted(fallback), nodes=NODES, candidate=PLANS[index],
                candidate_starts=states.count('exit'), provisional=True)
