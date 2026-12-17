"""Simulation-only centralized model, using the same branch order as SignAgent."""
import numpy as np
from sign_plans import NODES, OPTIONS, PLANS, features, optimize, verify
from ppo_policy import OUTPUT


def propose(model, result, previous=None):
    history = [float(previous is not None and previous[i] == choice)
               for i, choices in enumerate(OPTIONS) for choice in choices]
    feed = {"obs_0": np.array([features(result) + history], np.float32),
            "action_masks": np.ones((1, 16), np.float32)}
    indices = model.run([OUTPUT], feed)[0].reshape(-1).tolist()
    if len(indices) != 5 or any(not 0 <= n < len(o) for n, o in zip(indices, OPTIONS)):
        raise ValueError("Invalid sign proposal")
    return PLANS.index(tuple(o[n] for n, o in zip(indices, OPTIONS)))


def review(result, proposed, best=None):
    if best is None:
        best = optimize(result)
    states, cost = verify(result, proposed)
    reference, minimum = verify(result, best)
    accepted = states == reference
    return dict(nodes=NODES, proposal=PLANS[proposed], states=states, accepted=accepted,
                reference=PLANS[best], reference_states=reference,
                selected=PLANS[proposed if accepted else best],
                excess_cost=(cost - minimum) / 1e6 if accepted else None)
