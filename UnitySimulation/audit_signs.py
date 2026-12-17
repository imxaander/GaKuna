"""Counterfactual audit of raw first moves. Never sends device commands."""
import csv
import json
from pathlib import Path

folder = Path(__file__).resolve().parent / "Artifacts"
rows = json.loads((folder / "v2-report.json").read_bytes())["test"]["rows"]
with (folder / "sign-audit.csv").open("w", newline="") as output:
    writer = csv.writer(output)
    writer.writerow(["policy", "case_index", "mutual_pairs", "conflicting_starts", "successful_conflicting_starts", "all_five_exit", "node22_next"])
    for policy, case in sorted({(r["policy"], r["case"]) for r in rows}):
        group = [r for r in rows if r["policy"] == policy and r["case"] == case]
        moves = {r["start"]: (r["points"] + [None, None])[1] for r in group}
        assert len(moves) == 5
        pairs = [a + " <-> " + b for a, b in moves.items() if b in moves and a < b and moves[b] == a]
        conflicts = [r for r in group if any(a in moves and moves[a] != b
                     for a, b in zip(r["points"], r["points"][1:]))]
        writer.writerow([policy, case, "; ".join(pairs), " ".join(r["start"] for r in conflicts),
                         " ".join(r["start"] for r in conflicts if r["reaches_exit"]),
                         all(r["reaches_exit"] for r in group), moves["node_22"]])
