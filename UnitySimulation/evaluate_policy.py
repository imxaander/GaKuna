"""Evaluate deterministic ONNX actions against the frozen GaKuna snapshots."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
import onnx
from onnx.reference import ReferenceEvaluator

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "RPI_Server"))
from routing import EDGE_IDS, GRAPH, MAX_AGE_SECONDS, SENSOR_IDS
from simulation_evaluation import score_route


from ppo_policy import IDS, EDGES, OUTPUT, inputs, rollout


def evaluate(model_path, archive):
    suite = json.loads(archive.read_text(encoding="utf-8"))
    unity = ROOT / "UnitySimulation/Assets/Resources/BuildingGraph.json"
    if json.loads(unity.read_text(encoding="utf-8")) != GRAPH:
        raise ValueError("Unity and server graphs differ")
    if suite.get("suite") != "held-out-v1" or suite["graph"] != GRAPH:
        raise ValueError("Expected held-out-v1 for the current graph")
    model = onnx.load(model_path)
    # Exclude the stochastic Multinomial branch entirely.
    policy = ReferenceEvaluator(onnx.utils.Extractor(model).extract_model(
        ["obs_0", "action_masks"], [OUTPUT]))
    rows = []
    totals = {}
    for case in suite["runs"]:
        for start in sorted(SENSOR_IDS):
            path, outcome = rollout(policy, case, start)
            score = score_route(path, case["routing_result"]["edges"], case["truth_blocked_edges"])
            rows.append({"case": case["id"], "start": start, "outcome": outcome, **score})
            scores = {key: values[start] for key, values in case["comparisons"].items()}
            for key, item in {**scores, "ppo": score}.items():
                counts = totals.setdefault(key, {"exits": 0, "loops": 0, "blocked": 0, "stops": 0})
                counts["exits"] += int(item["reaches_exit"])
                counts["loops"] += int(item["has_loop"])
                counts["blocked"] += int(bool(item["blocked_edges_chosen"]))
                counts["stops"] += int(outcome == "stop" if key == "ppo" else not item["points"])
    return {"suite": suite["suite"], "graph_version": GRAPH["version"],
            "model_sha256": hashlib.sha256(model_path.read_bytes()).hexdigest(),
            "archive_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
            "policy_output": OUTPUT, "starts": len(rows), "totals": totals, "ppo": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    report = evaluate(args.model, ROOT / "simulation-evaluation-held-out.json")
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(report["starts"], report["totals"])
