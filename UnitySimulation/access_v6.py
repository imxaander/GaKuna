"""Development drills only. No physical commands, policy training or held-out cases."""
import copy
import csv
import statistics
import time
from collections import Counter

from generate_v5 import INVENTORY, PROJECT, graph
from scenario_bank import LINKS, NODES, GRAPH, reachable, score
from sign_plans import LEGS, PLANS, ROUTES, optimize
from sign_v5 import predict
from thermal_v6 import candidate, routing_frame
from verified_control import load_model


def passages(reports, *, confirmed_normal=False):
    if type(confirmed_normal) is not bool or set(reports) - set(LINKS):
        raise ValueError("Invalid scenario")
    if any(s not in ("clear", "blocked", "suspected", "unknown", "expired") for s in reports.values()):
        raise ValueError("Invalid observation")
    return dict.fromkeys(LINKS, "clear" if confirmed_normal else "unknown") | reports


def drills():
    for i, edge in enumerate(LINKS):
        now = 1780000000 + i * 10
        nodes = {n: dict(air=dict(timestamp=now, value=27 + (i % 3)*2 + j/10))
                 for j, n in enumerate(NODES)}
        nodes["node_23"]["thermal"] = dict(timestamp=now, value=29.3)
        first = dict(timestamp=now, source="simulated", nodes=nodes,
                     segments=passages({}, confirmed_normal=True))
        second = copy.deepcopy(first)
        second["timestamp"] += 1
        for data in second["nodes"].values():
            for reading in data.values():
                reading["timestamp"] += 1
        second["segments"][edge] = "blocked"
        yield dict(active=True, after_moves=1, frames=[first, second], truth=dict(closed=[edge]))


def walk(case, start, first, second):
    # A new sign can only change a decision at a signed junction.
    points = [start]
    outcome = "STOP"
    unsigned = False
    while points[-1] != GRAPH["exit"]:
        here = points[-1]
        plan = second if len(points) > 1 else first
        action = PLANS[plan][NODES.index(here)]
        if action == "STOP":
            break
        for destination in LEGS[here][action]:
            edge = "|".join(sorted((points[-1], destination)))
            points.append(destination)
            if len(points) > 2 and edge in case["truth"]["closed"]:
                unsigned = points[-2] not in NODES
                return points, score(case, start, points, "blocked"), unsigned
            if destination in points[1:-1]:
                return points, score(case, start, points, "cycle"), unsigned
    else:
        outcome = "exit"
    return points, score(case, start, points, outcome), unsigned


def evaluate():
    model = load_model()
    rows, timing = [], []
    for case in drills():
        before, after = case["frames"]
        for method in ("GaKuna PPO V5", "V6 reference"):
            def decide(frame, previous=None):
                if method == "GaKuna PPO V5":
                    return predict(model, graph(routing_frame(frame), True), previous)
                return optimize(candidate(frame, INVENTORY, before if previous is not None else None))
            initial = decide(before)
            t = time.perf_counter()
            changed = decide(after, PLANS[initial])
            ms = (time.perf_counter() - t)*1000
            closed = case["truth"]["closed"][0]
            timing.append(dict(method=method, closure=closed, response_ms=round(ms, 4)))
            for i, start in enumerate(NODES):
                points, result, unsigned = walk(case, start, initial, changed)
                possible = reachable(case, start)
                state, path = ROUTES[initial][i]
                affected = possible and state == "exit" and closed in path[1:]
                rows.append(dict(method=method, closure=closed, start=start,
                                 initial=" ".join(PLANS[initial]), revised=" ".join(PLANS[changed]),
                                 trajectory=" ".join(points), outcome=result, reachable=int(possible),
                                 reroute_needed=int(affected), rerouted=int(affected and result == "exit"),
                                 unsigned_attempt=int(unsigned),
                                 stop_reachable=int(possible and result in ("withheld", "incomplete"))))
    return rows, timing


if __name__ == "__main__":
    rows, timing = evaluate()
    for name, records in (("trials", rows), ("timing", timing)):
        with (PROJECT / "Artifacts" / f"access-v6-{name}.csv").open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=records[0], lineterminator="\n")
            writer.writeheader()
            writer.writerows(records)
    for method in sorted({r["method"] for r in rows}):
        subset = [r for r in rows if r["method"] == method]
        print(method, Counter(r["outcome"] for r in subset))
        print({k: sum(r[k] for r in subset) for k in
               ("reachable", "reroute_needed", "rerouted", "unsigned_attempt", "stop_reachable")})
        print("Median decision ms", statistics.median(r["response_ms"] for r in timing if r["method"] == method))
