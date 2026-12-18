"""Reproduce the four-method comparison for Objectives 3 and 4."""
import csv
import json
import heapq
from collections import Counter, defaultdict
from statistics import mean
from score_final import ART, PLANS, NODES, LEGS, load, observation, follow, score, reachable
from sign_plans import ROUTES
from generate_v6 import SECONDS, INVENTORY, FULL, candidate
from simulation_evaluation import STATIC_ROUTES, calculate_routes


def shortest_routes(frame):
    # Dijkstra on distance alone. The normal graph router prioritizes certainty.
    todo = [(0., ("floor1_exit",))]
    paths = {}
    while todo:
        cost, path = heapq.heappop(todo)
        n = path[0]
        if n in paths:
            continue
        paths[n] = list(path)
        for key, dt in SECONDS.items():
            a,b = key.split("|")
            if n in (a,b) and frame["segments"].get(key) != "blocked":
                heapq.heappush(todo, (cost+dt, (b if n==a else a,)+path))
    return {n:paths.get(n,[]) for n in NODES}


def to_plan(paths):
    actions = []
    for n in NODES:
        route = paths[n]
        if not route:
            actions.append("STOP")
            continue
        action = next(a for a, leg in LEGS[n].items() if route[1:1+len(leg)] == leg)
        actions.append(action)
    return PLANS.index(tuple(actions))


def minimum(case, start):
    todo = [(0.,start,False)]
    seen = set()
    while todo:
        cost,n,moved = heapq.heappop(todo)
        if n == "floor1_exit":
            return cost
        if (n,moved) in seen:
            continue
        seen.add((n,moved))
        for key,dt in SECONDS.items():
            if (moved or not case["after_moves"]) and key in case["truth"]["closed"]:
                continue
            a,b = key.split("|")
            if n in (a,b):
                heapq.heappush(todo,(cost+dt,b if n==a else a,True))


def run():
    with (ART / "final-V61-41209.csv").open() as f:
        saved = {(r["profile"], r["case"], r["start"]):r for r in csv.DictReader(f)}
    rows = []
    summaries = {}
    for profile in ("installed", "full"):
        totals = defaultdict(Counter)
        for c in load():
            if c["category"] in ("normal", "degraded"):
                continue
            frames = [observation(c, profile, t) for t in range(len(c["frames"]))]
            edges = [candidate(s, INVENTORY if profile == "installed" else FULL)["edges"] for s in frames]
            record = saved[profile, c["id"], NODES[0]]
            plans = {
                "Fixed": [to_plan(STATIC_ROUTES)] * len(frames),
                "Shortest": [to_plan(shortest_routes(s)) for s in frames],
                "Hazard-aware": [to_plan({n:r["points"] for n,r in calculate_routes(s)["routes"].items()}) for s in frames],
                "PPO": [PLANS.index(tuple(record[k].split())) for k in ("initial","revised") if record[k]]}
            for method, seq in plans.items():
                t = totals[method]
                for i in seq:
                    t["frames"] += 1
                    t["conflicts"] += sum(state in ("cycle","dead_end") for state,_ in ROUTES[i])
                for j, n in enumerate(NODES):
                    points, outcome = follow(c,n,seq)
                    result = score(c,n,points,outcome)
                    if method == "PPO":
                        r = saved[profile,c["id"],n]
                        assert r["points"] == " ".join(points) and r["result"] == result
                    valid = reachable(c,n)
                    t[result] += 1
                    t["reachable"] += valid
                    t["closure_starts"] += bool(c["truth"]["closed"])
                    t["dynamic_exits"] += c["category"] == "dynamic" and result == "exit"
                    if len(frames)>1 and valid:
                        state, path = ROUTES[seq[0]][j]
                        if state == "exit" and set(path[1:]).intersection(c["truth"]["closed"]):
                            t["affected"] += 1
                            t["rerouted"] += result == "exit"
                    duration = exposure = 0.
                    for step, pair in enumerate(zip(points,points[1:])):
                        key = "|".join(sorted(pair))
                        duration += SECONDS[key]
                        exposure += SECONDS[key] * edges[min(step,len(edges)-1)][key]["heat"]
                    rows.append(dict(profile=profile, case=c["id"], start=n, method=method, result=result,
                                     category=c["category"], reachable=int(valid), points=" ".join(points),
                                     minimum_seconds=minimum(c,n), seconds=duration if result=="exit" else None,
                                     heat_seconds=exposure if result=="exit" else None))
        summaries[profile] = totals
    groups = defaultdict(list)
    for r in rows:
        groups[r["profile"],r["case"],r["start"]].append(r)
    for group in groups.values():
        assert len(group) == 4
        for r in group:
            r["matched"] = int(all(row["result"] == "exit" for row in group))
            r["efficiency"] = 100 * r["minimum_seconds"] / r["seconds"] if r["matched"] else None
    for profile, totals in summaries.items():
        for method,t in totals.items():
            matched = [r for r in rows if r["matched"] and r["profile"]==profile and r["method"]==method]
            assert all(r["efficiency"] <= 100.00001 for r in matched)
            t["matched"] = len(matched)
            for k in ("seconds", "heat_seconds", "efficiency"):
                t[k] = mean(r[k] for r in matched)
    with (ART/"objectives-34.csv").open("w",newline="") as f:
        writer = csv.DictWriter(f,fieldnames=rows[0],lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    (ART/"objectives-34.json").write_text(json.dumps(summaries,indent=2)+"\n")
    print(summaries["installed"])


if __name__ == "__main__":
    run()
