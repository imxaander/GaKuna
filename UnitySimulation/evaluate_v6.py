"""Matched development comparisons. No held-out operational scoring or substitution."""
import csv
import hashlib
import json
import statistics
import sys
import time
from collections import Counter

from access_v6 import drills, walk, reachable
from evaluate_v2 import policy
from evaluate_v5 import FROZEN
from generate_v5 import graph, TEST, PROJECT, INVENTORY
from generate_v6 import BANK, FULL, SECONDS, encode
from sign_plans import verify, ROUTES, NODES, PLANS, optimize
from sign_policy import infer_plan
from sign_v5 import mask, predict

ART = PROJECT / "Artifacts"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def decide(version, model, frame, old, history, installed):
    if version == "V5":
        g = graph(frame, installed)
        index = predict(model, g, history)
    elif version in ("V6", "V61"):
        encoder = encode
        if version == "V61":
            from generate_v61 import encode61
            encoder = encode61
        g, vector = encoder(frame, INVENTORY if installed else FULL, old)
        index = infer_plan(model, vector, mask(g), history)
    else:
        raise ValueError(version)
    return g, index


def dynamic(models):
    rows = []
    for case in drills():
        first, second = case["frames"]
        closed = case["truth"]["closed"][0]
        for version, model in models.items():
            _, initial = decide(version, model, first, None, None, True)
            t = time.perf_counter()
            _, revised = decide(version, model, second, first, PLANS[initial], True)
            ms = round((time.perf_counter() - t) * 1000, 4)
            for i, start in enumerate(NODES):
                path, outcome, unsigned = walk(case, start, initial, revised)
                possible = reachable(case, start)
                state, old = ROUTES[initial][i]
                affected = possible and state == "exit" and closed in old[1:]
                rows.append(dict(version=version, closure=closed, node=start, outcome=outcome,
                                 reachable=int(possible), affected=int(affected),
                                 rerouted=int(affected and outcome == "exit"), unsigned=int(unsigned),
                                 initial=" ".join(PLANS[initial]), revised=" ".join(PLANS[revised]),
                                 trajectory=" ".join(path), update_ms=ms))
    return rows


def static_pairs(models):
    totals = {}
    for case in json.loads(TEST.read_bytes()):
        installed = case["ambient"]
        layout = "installed" if installed else "full"
        stats = totals.setdefault(layout, {k: Counter() for k in models})
        histories = dict.fromkeys(models)
        prior_targets = {}
        previous = None
        for frame in case["frames"]:
            outputs = {}
            for version, model in models.items():
                g, plan = decide(version, model, frame, previous, histories[version], installed)
                target = optimize(g)
                if (previous is not None and case["kind"] in ("left_heat", "right_heat")
                        and prior_targets[version] != target):
                    stats[version]["heat_changes"] += 1
                    stats[version]["plan_changes"] += int(histories[version] != PLANS[plan])
                    stats[version]["exact_heat_pairs"] += int(
                        histories[version] == PLANS[prior_targets[version]] and plan == target)
                prior_targets[version] = target
                histories[version] = PLANS[plan]
                states, _ = verify(g, plan)
                stats[version].update(states)
                stats[version]["reference_exits"] += verify(g, target)[0].count("exit")
                outputs[version] = (states, plan)
            # For a common edge field use the same current-frame encoder, without history.
            common, _ = encode(frame, INVENTORY if installed else FULL)
            for i in range(len(NODES)):
                if any(states[i] != "exit" for states, _ in outputs.values()):
                    continue
                paths = {v: ROUTES[p][i][1] for v, (_, p) in outputs.items()}
                if any(common["edges"][k]["heat"] is None for path in paths.values() for k in path):
                    continue
                for v, path in paths.items():
                    stats[v]["matched"] += 1
                    stats[v]["seconds"] += sum(SECONDS[k] for k in path)
                    stats[v]["heat_seconds"] += sum(SECONDS[k] * common["edges"][k]["heat"] for k in path)
            previous = frame
    return totals


def evaluate(seed, version="V6"):
    if digest(TEST) != FROZEN:
        raise ValueError("Development pairs changed")
    files = {v: ART / f"{v}-{seed}.onnx" for v in ("V5", version)}
    bank = BANK if version == "V6" else BANK.with_name("sign-v61.json")
    models = {v: policy(path) for v, path in files.items()}
    summary = dict(seed=seed, hashes={p.name: digest(p) for p in [*files.values(), TEST, bank]},
                   pairs=static_pairs(models), dynamic={})
    baseline = json.loads((ART / f"v5-{seed}-comparison.json").read_bytes())
    if baseline["hashes"][files["V5"].name] != summary["hashes"][files["V5"].name]:
        raise ValueError("V5 checkpoint changed")
    for layout, group in (("installed", "ambient"), ("full", "full")):
        original = baseline["totals"][group + "/V5"]
        for key in ("exit", "stop", "heat_changes", "exact_heat_pairs"):
            if summary["pairs"][layout]["V5"][key] != original.get(key, 0):
                raise ValueError(f"V5 replay differs on {layout} {key}")
    rows = dynamic(models)
    for v in models:
        subset = [r for r in rows if r["version"] == v]
        stats = Counter(r["outcome"] for r in subset)
        for k in ("reachable", "affected", "rerouted", "unsigned"):
            stats[k] = sum(r[k] for r in subset)
        stats["median_update_ms"] = statistics.median({r["closure"]: r["update_ms"] for r in subset}.values())
        summary["dynamic"][v] = stats
    with (ART / f"{version.lower()}-{seed}-dynamic.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    (ART / f"{version.lower()}-{seed}-comparison.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(seed, summary["dynamic"])


if __name__ == "__main__":
    for seed in sys.argv[1:]:
        if seed != "--v61":
            evaluate(int(seed), "V61" if "--v61" in sys.argv else "V6")
