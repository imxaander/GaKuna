"""Evaluation-only GaKuna scenarios. Never load this bank into a training player."""
import copy
import csv
import hashlib
import json
import random
from collections import Counter

from generate_inputs import PROJECT, EDGE_IDS, GRAPH, SENSOR_IDS

ART = PROJECT / "Artifacts"
BANK = ART / "operational-test.json"
INDEX = ART / "operational-cases.csv"
SEED = 6182731
COUNTS = {"normal": 20, "fire": 40, "earthquake": 40, "combined": 40,
          "dynamic": 30, "degraded": 30}
NODES = sorted(SENSOR_IDS)
LINKS = sorted(EDGE_IDS)
PERIODS = (("morning", 27), ("midday", 31), ("afternoon", 30))
LEVELS = {"elevated": (33, 37, 36, 49), "high": (38, 44, 50, 69),
          "extreme": (45, 49, 70, 85)}
INVENTORY = {"full": NODES, "installed": ["node_23"]}
FROZEN = "086582b44972f640da9ce9d2ff83ec89007ddccc8a8dc0f1985c4d94a4196959"


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(encoded(value)).hexdigest()


def generate():
    rng = random.Random(SEED)
    cases = []
    # Cycle through every link, including the exit, before repeating locations.
    links = LINKS.copy()
    rng.shuffle(links)
    for category, count in COUNTS.items():
        periods = [PERIODS[(len(cases) + j) % 3] for j in range(count)]
        rng.shuffle(periods)
        severity = [list(LEVELS)[j % 3] for j in range(count)]
        rng.shuffle(severity)
        for i in range(count):
            number = len(cases) + 1
            period, baseline = periods[i]
            now = 1750000000 + number * 20
            nodes = {}
            for n in NODES:
                nodes[n] = {
                    "air": {"timestamp": now, "value": round(baseline + rng.uniform(-1, 1), 3)},
                    "thermal": {"timestamp": now, "value": round(29 + rng.uniform(-2, 2), 3)}}
            first = dict(source="simulated", timestamp=now, nodes=nodes,
                         segments=dict.fromkeys(LINKS, "clear"))
            frames = [first]
            if category == "dynamic":
                changed = copy.deepcopy(first)
                changed["timestamp"] += 1
                for readings in changed["nodes"].values():
                    for value in readings.values():
                        value["timestamp"] += 1
                frames.append(changed)
            final = frames[-1]
            heat = {}
            debris = []
            fire_closures = []
            fault = None
            if (category in ("fire", "combined") or
                    category == "dynamic" and i % 3 != 1 or
                    category == "degraded" and i % 2 == 0):
                node = NODES[i % 5]
                level = severity[i]
                lo, hi, low_surface, high_surface = LEVELS[level]
                final["nodes"][node]["air"]["value"] = round(rng.uniform(lo, hi), 3)
                final["nodes"][node]["thermal"]["value"] = round(rng.uniform(low_surface, high_surface), 3)
                heat[node] = level
                # Closure is an independent scenario label, never a temperature threshold.
                if i % 4 == 3:
                    fire_closures = [rng.choice([k for k in LINKS if node in k.split("|")])]
            if (category in ("earthquake", "combined") or
                    category == "dynamic" and i % 3 != 0 or category == "degraded"):
                key = links[i % len(links)]
                debris = [key if key not in fire_closures else rng.choice([e for e in links if e != key])]
                if i % 2:
                    debris.append(rng.choice([k for k in LINKS if k not in debris + fire_closures]))
            closed = sorted(set(debris + fire_closures))
            for key in closed:
                final["segments"][key] = "blocked"
            if category == "degraded":
                fault = ["stale_air", "missing_air", "thermal_loss_23", "unknown_open",
                         "hidden_closure", "multiple_unknown"][i % 6]
                node = NODES[i % 5]
                if fault == "stale_air":
                    final["nodes"][node]["air"]["timestamp"] -= 6
                elif fault == "missing_air":
                    del final["nodes"][node]["air"]
                elif fault == "thermal_loss_23":
                    del final["nodes"]["node_23"]["thermal"]
                else:
                    if fault == "unknown_open":
                        affected = [rng.choice([k for k in LINKS if k not in closed])]
                    elif fault == "hidden_closure":
                        affected = [debris[0]]
                    else:
                        affected = rng.sample(LINKS, 3)
                    for edge in affected:
                        final["segments"][edge] = "unknown"
            cases.append(dict(id=f"G{number:03}", category=category, period=period,
                              active=category != "normal", frames=frames,
                              after_moves=1 if category == "dynamic" else None,
                              truth=dict(heat=heat, debris=debris, fire_closures=fire_closures,
                                         closed=closed, fault=fault)))
    return dict(seed=SEED, graph_sha256=digest(GRAPH), profiles=INVENTORY, cases=cases)


def observation(case, profile, moves=0):
    """Only the current observation is returned, without ground truth or future events."""
    if moves < 0:
        raise ValueError("Negative movement count")
    changed = case["after_moves"] is not None and moves >= case["after_moves"]
    frame = copy.deepcopy(case["frames"][int(changed)])
    for n, readings in frame["nodes"].items():
        if n not in INVENTORY[profile]:
            readings.pop("thermal", None)
    return frame


def actions(case, decide, profile, moves=0):
    """OFF is an external activation gate, never a PPO action or an emergency STOP."""
    if not case["active"]:
        return dict.fromkeys(NODES, "OFF")
    return decide(observation(case, profile, moves))


def check_split(training_observations, encode, *, temporal=False):
    """Call with the candidate's encoder before training. Return no test labels."""
    training = {tuple(row) for row in training_observations}
    for case in load():
        for profile in INVENTORY:
            for step in range(len(case["frames"])):
                args = (observation(case, profile, step), profile)
                if temporal:
                    args += (observation(case, profile, step-1) if step else None,)
                if tuple(encode(*args)) in training:
                    raise ValueError("An evaluation observation appears in training")


def reachable(case, start):
    # Only closures are added. For dynamic cases one movement precedes the event.
    closed = case["truth"]["closed"]
    def neighbors(node, blocked):
        for edge in LINKS:
            u, v = edge.split("|")
            if edge not in blocked and node in (u,v):
                yield u if node == v else v
    seen = set()
    todo = list(neighbors(start, ())) if case["after_moves"] else [start]
    while todo:
        n = todo.pop()
        if n == GRAPH["exit"]:
            return True
        if n not in seen:
            seen.add(n)
            todo.extend(neighbors(n, closed))
    return False


def score(case, start, points, outcome):
    """Score an actual trajectory, including the attempted destination on a blocked move."""
    if start not in NODES or not points or points[0] != start:
        raise ValueError("Invalid starting position")
    if not case["active"]:
        return "off" if points == [start] and outcome == "OFF" else "false_activation"
    for step, (a,b) in enumerate(zip(points, points[1:])):
        edge = "|".join(sorted((a,b)))
        if edge not in EDGE_IDS or a == GRAPH["exit"]:
            raise ValueError("Invalid movement")
        if step >= (case["after_moves"] or 0) and edge in case["truth"]["closed"]:
            return "blocked"
    # Retreat across the first edge is possible after a new closure. Repeating
    # a point within an unchanged environment still counts as a cycle.
    tail = points[case["after_moves"] or 0:]
    if len(set(tail)) != len(tail):
        return "cycle"
    if outcome == "exit" and points[-1] == GRAPH["exit"]:
        return "exit"
    if outcome == "STOP" and len(points) == 1:
        return "withheld" if reachable(case,start) else "correct_stop"
    return "incomplete"


def load():
    data = BANK.read_bytes()
    if hashlib.sha256(data).hexdigest() != FROZEN:
        raise ValueError("Frozen test bank changed")
    bank = json.loads(data)
    if bank["graph_sha256"] != digest(GRAPH) or bank["profiles"] != INVENTORY:
        raise ValueError("Graph or inventory mismatch")
    return bank["cases"]


def summarize(records):
    """One method and one seed at a time. Reject dropped, duplicate or extra trials."""
    cases = load()
    expected = {(p,c["id"],n):c for p in INVENTORY for c in cases for n in NODES}
    counts = {p:{k:Counter() for k in ("normal","operational","degraded")} for p in INVENTORY}
    for record in records:
        profile, ident, node = record["profile"], record["case"], record["start"]
        case = expected.pop((profile,ident,node),None)
        if case is None:
            raise ValueError("Unknown or duplicate trial")
        kind = case["category"]
        group = counts[profile][kind if kind in ("normal","degraded") else "operational"]
        outcome = score(case,node,record["points"],record["outcome"])
        group[outcome] += 1
        if case["active"] and reachable(case,node):
            group["reachable"] += 1
    if expected:
        raise ValueError(f"Missing {len(expected)} trial(s)")
    for groups in counts.values():
        for name in ("operational","degraded"):
            totals = groups[name]
            totals["completion"] = totals["exit"]/totals["reachable"]
            if name == "operational":
                totals["target_met"] = 10*totals["exit"] >= 9*totals["reachable"]
    return counts


def write():
    bank = generate()
    checksum = digest(bank)
    print(checksum)
    if checksum != FROZEN:
        raise ValueError("Generator output differs from frozen protocol")
    if not BANK.exists():
        with BANK.open("xb") as f:
            f.write(encoded(bank))
    cases = load()
    totals = Counter()
    with INDEX.open("w",newline="") as f:
        writer = csv.writer(f,lineterminator="\n")
        writer.writerow(["Case","Category","Period","Active","Change after moves","Heat at final frame",
                         "Fire closures","Debris","Fault","Reachable emergency starts","Disconnected starts"])
        for c in cases:
            t = c["truth"]
            r = sum(reachable(c,n) for n in NODES) if c["active"] else None
            totals[c["category"]] += r or 0
            writer.writerow([c["id"], c["category"], c["period"], c["active"], c["after_moves"],
                             " ".join(n+" "+l for n,l in t["heat"].items()), ", ".join(t["fire_closures"]),
                             ", ".join(t["debris"]), t["fault"],r,5-r if r is not None else None])
    print(totals)


if __name__ == "__main__":
    write()
