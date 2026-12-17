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


IDS = sorted(GRAPH["points"])
EDGES = sorted(EDGE_IDS)
OUTPUT = "deterministic_discrete_actions"


def inputs(snapshot, current):
    # Match RoutingAgent.CollectObservations and WriteDiscreteActionMask.
    values = [point == current for point in IDS]
    for node in sorted(SENSOR_IDS):
        for key, offset, scale in (("air", 25, 20), ("thermal", 30, 50)):
            reading = snapshot["nodes"].get(node, {}).get(key)
            fresh = reading is not None and 0 <= snapshot["timestamp"] - reading["timestamp"] <= MAX_AGE_SECONDS
            value = (reading["value"] - offset) / scale if fresh else 0
            values.extend((fresh, min(1, max(0, value))))
    available = set()
    for edge in EDGES:
        state = snapshot["segments"].get(edge)
        values.extend((state == "clear", state == "blocked", state not in ("clear", "blocked")))
        pair = edge.split("|")
        if current in pair and state != "blocked":
            available.update(set(pair) - {current})
    # ML-Agents supplies one for an enabled action. STOP is always enabled.
    mask = [point in available for point in IDS] + [True]
    return {"obs_0": np.array([values], np.float32), "action_masks": np.array([mask], np.float32)}


def rollout(model, case, start):
    path = [start]
    while True:
        feed = inputs(case["snapshot"], path[-1])
        action = int(model.run([OUTPUT], feed)[0].item())
        if not 0 <= action <= len(IDS) or not feed["action_masks"][0, action]:
            raise ValueError(f"Invalid policy action {action} from {path[-1]}")
        if action == len(IDS):
            return path, "stop"
        point = IDS[action]
        edge = "|".join(sorted((path[-1], point)))
        path.append(point)
        if edge in case["truth_blocked_edges"]:
            return path, "blocked"
        if point in path[:-1]:
            return path, "loop"
        if point == GRAPH["exit"]:
            return path, "exit"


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
