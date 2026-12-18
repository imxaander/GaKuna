"""Simulation-only centralized model, using the same branch order as SignAgent."""
import numpy as np
from sign_plans import NODES, OPTIONS, PLANS, features, optimize, verify
from ppo_policy import OUTPUT


def leg_mask(result):
    """Only inspect the leg to the next sign or exit. STOP is always legal."""
    from sign_plans import LEGS
    allowed = []
    for node, choices in zip(NODES, OPTIONS):
        for choice in choices:
            path = [node] + LEGS[node].get(choice, [])
            edges = [result["edges"]["|".join(sorted(pair))] for pair in zip(path, path[1:])]
            allowed.append(all(e["state"] == "clear" and not e["uncertain"] for e in edges))
    return allowed


def propose(model, result, previous=None, *, masked=False):
    return infer_plan(model, features(result), leg_mask(result) if masked else [True]*16, previous)


def infer_plan(model, observations, allowed, previous=None):
    history = [float(previous is not None and previous[i] == choice)
               for i, choices in enumerate(OPTIONS) for choice in choices]
    feed = {"obs_0": np.array([observations + history], np.float32),
            "action_masks": np.array([allowed], np.float32)}
    indices = model.run([OUTPUT], feed)[0].reshape(-1).tolist()
    if len(indices) != 5 or any(not 0 <= n < len(o) for n, o in zip(indices, OPTIONS)):
        raise ValueError("Invalid sign proposal")
    offset = 0
    for choices, index in zip(OPTIONS, indices):
        if not allowed[offset + index]:
            raise ValueError("The model selected a masked sign action")
        offset += len(choices)
    return PLANS.index(tuple(o[n] for n, o in zip(indices, OPTIONS)))


def review(result, proposed, best=None):
    if best is None:
        best = optimize(result)
    states, cost = verify(result, proposed)
    reference, minimum = verify(result, best)
    accepted = states == reference
    from sign_plans import ROUTES
    def paths(index):
        result_paths = {}
        for node, (_, edges) in zip(NODES, ROUTES[index]):
            points = [node]
            for edge in edges:
                a, b = edge.split("|")
                points.append(b if points[-1] == a else a)
            result_paths[node] = points
        return result_paths

    return dict(nodes=NODES, proposal_paths=paths(proposed), reference_paths=paths(best),
                proposal=PLANS[proposed], states=states, accepted=accepted,
                reference=PLANS[best], reference_states=reference,
                selected=PLANS[proposed if accepted else best],
                excess_cost=(cost - minimum) / 1e6 if accepted else None)
