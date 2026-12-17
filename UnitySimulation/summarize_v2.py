"""Generate the thesis comparison tables from the frozen evaluation report."""
import csv
import json
from pathlib import Path
from statistics import mean

folder = Path(__file__).resolve().parent / "Artifacts"
report = json.loads((folder / "v2-report.json").read_bytes())
labels = {"static": "Fixed signs", "shortest": "Shortest path", "graph": "Hazard-aware",
          "v1": "PPO V1", "v1_guard": "V1 with repeat mask only",
          **{str(i): f"PPO V2 seed {i}" for i in range(41209, 41212)}}
rows = report["test"]["rows"]
with (folder / "v2-outcomes.csv").open("w", newline="", encoding="utf-8") as output:
    writer = csv.DictWriter(output, fieldnames=rows[0])
    writer.writeheader()
    for row in rows:
        writer.writerow({k: " > ".join(v) if isinstance(v, list) else v for k, v in row.items()})

lines = ["# GaKuna | PPO comparison", "",
         "The same 40 synthetic conditions each supplied five starts. The exit was reachable "
         "in 188 of the 200 starts. A correct STOP means the simulated exit was unreachable. "
         "A premature STOP includes a policy that entered a dead end while another path "
         "existed from its starting point.", "",
         "| Policy | Exit | Loop | Blocked attempt | Correct STOP | Premature STOP |",
         "|---|---:|---:|---:|---:|---:|"]
for name, label in labels.items():
    counts = report["test"]["totals"][name]
    assert sum(counts.values()) == 200
    lines.append("| " + label + " | " + " | ".join(str(counts.get(k, 0)) for k in
                 ("exit", "loop", "blocked", "correct_stop", "premature_stop")) + " |")

lines.extend(["", "## Matched comparison with V1", "",
              "Gains and losses count changes in exit completion at the same start in the same case. "
              "Mean differences use V2 minus V1. Length uses schematic units and includes only pairs "
              "where both policies reached the exit. The heat proxy integrates reported heat over "
              "distance and includes only fully covered successful pairs.", "",
              "| Seed | Gains | Losses | Both exited | Mean length difference | Heat pairs | Mean heat difference |",
              "|---|---:|---:|---:|---:|---:|---:|"])
def by_start(name):
    return {(r["case"], r["start"]): r for r in rows if r["policy"] == name and r["reaches_exit"]}

base = by_start("v1")
for seed in ("41209", "41210", "41211"):
    current = by_start(seed)
    pairs = base.keys() & current.keys()
    covered = [k for k in pairs if all(r["heat_proxy_covered_length"] == r["planned_length"]
                                      for r in (base[k], current[k]))]
    def delta(keys, key):
        return f"{mean(current[i][key] - base[i][key] for i in keys):.3f}" if keys else "n/a"
    lines.append(f"| {seed} | {len(current.keys()-base.keys())} | {len(base.keys()-current.keys())} | "
                 f"{len(pairs)} | {delta(pairs, 'planned_length')} | {len(covered)} | {delta(covered, 'heat_proxy')} |")

lines.extend(["", "## Regression check", "",
              "These five previously inspected scenarios contributed 25 starts. They are reported "
              "separately because the V1 failures informed V2 development.", "",
              "| Policy | Exit | Loop | Blocked attempt | STOP |", "|---|---:|---:|---:|---:|"])
for name, label in labels.items():
    counts = report["regression"]["totals"][name]
    lines.append("| " + label + " | " + " | ".join(str(counts.get(k, 0)) for k in
                 ("exit", "loop", "blocked", "stop")) + " |")
lines.extend(["", "## Synthetic heat update", "",
              "For cases with a hotspot, one neighboring sensor changes to 45/80 °C after two moves. "
              "Only starts still awaiting a third decision count. A path change includes an early STOP. "
              "Both paths are scored against the same changing heat field. Mean heat difference is "
              "updated minus original, restricted to fully covered paired exits.", "",
              "| Policy | Eligible | Path changed | Original exits | Updated exits | Covered pairs | Mean heat difference |",
              "|---|---:|---:|---:|---:|---:|---:|"])
for name in ("v1", "v1_guard", "41209", "41210", "41211"):
    sample = [r for r in report["heat_change"] if r["policy"] == name]
    changes = sum(r["changed"] for r in sample)
    before = sum(r["original_result"] == "exit" for r in sample)
    after = sum(r["updated_result"] == "exit" for r in sample)
    deltas = [r["heat_delta"] for r in sample if r["heat_delta"] is not None]
    value = f"{mean(deltas):.3f}" if deltas else "n/a"
    lines.append(f"| {labels[name]} | {len(sample)} | {changes} | {before} | {after} | {len(deltas)} | {value} |")
lines.extend(["", "## Interpretation limits", "",
              "The dashboard checkpoint uses seed 41209, chosen before the final evaluation to "
              "match V1. The mask prevents revisits by construction. V1 with the same mask helps "
              "separate that effect from the combined changes to training and observations. "
              "Only V2 has three training seeds. Treat comparisons as descriptive and account "
              "for the five correlated starts per scenario. The primary tests hold each snapshot fixed. "
              "They do not measure evacuation time, dynamic fire response, or physical safety.",
              "", "Two links at the lower middle landing are outside the heat interpolation range. "
              "Both training versions apply only the length penalty on these links when heat is "
              "unavailable. This may favor the middle stairs. Neither version establishes that "
              "unobserved heat is low. Heat comparisons exclude incomplete paths."])
(folder / "v2-results.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
