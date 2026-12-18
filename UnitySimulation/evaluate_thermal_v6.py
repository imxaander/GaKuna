"""Paired diagnostic of route availability. No trained policy or hardware."""
import copy
import csv
import hashlib
import json
from collections import Counter

from generate_v5 import INVENTORY, PROJECT, graph
from sign_plans import NODES, ROUTES, optimize, verify
from thermal_v6 import candidate

ROOT = PROJECT / "Artifacts"


def outcomes(result):
    plan = optimize(result)
    states, _ = verify(result, plan)
    return [path if state == "exit" else None
            for state, (_, path) in zip(states, ROUTES[plan])]


def unknown_counts(case):
    """Post-hoc labels only. Count gaps on the least uncertain true exit path."""
    segments = case["snapshot"]["segments"]
    blocked = set(case["truth_blocked_edges"])
    for i, node in enumerate(NODES):
        if node not in case["truth_reachable_starts"]:
            yield None
            continue
        paths = (routes[i] for routes in ROUTES)
        yield min(sum(segments.get(k, "unknown") == "unknown" for k in path)
                  for state, path in paths if state == "exit" and not blocked.intersection(path)
                  and all(segments.get(k) != "blocked" for k in path))


def evaluate():
    data = (ROOT / "v2-test.json").read_bytes()
    if hashlib.sha256(data).hexdigest() != "f97744190c92367a3d0a4fc0f832acc4c18f1ebdd3a0320967ecda2b7b97dd2c":
        raise ValueError("Archive changed")
    rows = []
    for installed in (False, True):
        inventory = INVENTORY if installed else dict.fromkeys(NODES, True)
        for case_id, case in enumerate(json.loads(data), 1):
            snapshot = copy.deepcopy(case["snapshot"])
            for node, dual in inventory.items():
                if not dual:
                    snapshot["nodes"].get(node, {}).pop("thermal", None)
            current = candidate(snapshot, inventory)
            # Diagnostic upper bound only. Never submitted to a controller.
            access = {"edges": {k: dict(e, uncertain=e["state"] != "clear")
                                for k, e in current["edges"].items()}}
            methods = {"original": graph(snapshot, installed),
                       "local_6": candidate(snapshot, inventory, radius=6),
                       "local_7_5": current, "access_only_bound": access}
            for method, result in methods.items():
                for node, path, gaps in zip(NODES, outcomes(result), unknown_counts(case)):
                    reachable = node in case["truth_reachable_starts"]
                    blocked = bool(set(path or ()) & set(case["truth_blocked_edges"]))
                    rows.append(dict(profile="installed" if installed else "dual",
                                     case=case_id, node=node, method=method, min_unknown=gaps,
                                     reachable=int(reachable), blocked=int(blocked),
                                     completed=int(reachable and path is not None and not blocked),
                                     path=";".join(path or ())))
    return rows


if __name__ == "__main__":
    rows = evaluate()
    with (ROOT / "thermal-v6-diagnostic.csv").open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    totals = {}
    for row in rows:
        totals.setdefault((row["profile"], row["method"]), Counter()).update(
            {key: row[key] for key in ("reachable", "completed", "blocked")})
    for key, value in totals.items():
        print(*key, dict(value))
    print("Minimum unknown segments", Counter(r["min_unknown"] for r in rows
          if r["reachable"] and r["profile"] == "installed" and r["method"] == "local_7_5"))
