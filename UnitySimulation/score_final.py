"""Frozen simulation evaluation. Model input never includes truth or future frames."""
import csv
import json
from collections import Counter
from evaluate_v6 import ART, NODES, PLANS, decide, digest, policy
from sign_plans import LEGS, EXIT
from scenario_bank import FROZEN, INVENTORY, load, observation, reachable, score, summarize


def follow(case, start, plans):
    points = [start]
    if not plans:
        return points, "OFF"
    change = case["after_moves"] or 0
    while points[-1] != EXIT:
        node = points[-1]
        index = plans[0] if len(points) == 1 else plans[-1]
        action = PLANS[index][NODES.index(node)]
        if action == "STOP":
            return points, "STOP"
        for destination in LEGS[node][action]:
            edge = "|".join(sorted((points[-1], destination)))
            step = len(points)-1
            points.append(destination)
            if step >= change and edge in case["truth"]["closed"]:
                return points, "blocked"
            if destination in points[change:-1]:
                return points, "cycle"
    return points, "exit"


def evaluate(version, seed):
    path = ART / f"{version}-{seed}.onnx"
    model = policy(path)
    rows = []
    by_category = {profile: {} for profile in INVENTORY}
    for case in load():
        for profile in INVENTORY:
            plans = []
            old = history = None
            if case["active"]:
                for t in range(len(case["frames"])):
                    frame = observation(case, profile, t)
                    _, index = decide(version, model, frame, old, history, profile == "installed")
                    plans.append(index)
                    old, history = frame, PLANS[index]
            for start in NODES:
                points, outcome = follow(case, start, plans)
                possible = case["active"] and reachable(case, start)
                result = score(case, start, points, outcome)
                category = case["category"]
                counts = by_category[profile].setdefault(category, Counter())
                counts[result] += 1
                counts["reachable"] += int(possible)
                rows.append(dict(profile=profile, case=case["id"], category=category, start=start,
                                 reachable=int(possible), points=points, outcome=outcome, result=result,
                                 initial=" ".join(PLANS[plans[0]]) if plans else "OFF",
                                 revised=" ".join(PLANS[plans[1]]) if len(plans)>1 else ""))
    summary = summarize(rows)
    base = ART / f"final-{version}-{seed}"
    with base.with_suffix(".csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow(dict(row, points=" ".join(row["points"])))
    base.with_suffix(".json").write_text(json.dumps(dict(model=digest(path), bank=FROZEN,
        summary=summary, categories=by_category), indent=2) + "\n")
    print(version, seed, summary["installed"]["operational"], summary["full"]["operational"])


if __name__ == "__main__":
    # The deployed baseline and all final seeds, irrespective of development rank.
    evaluate("V5", 41209)
    for seed in (41209, 41210, 41211):
        evaluate("V61", seed)
