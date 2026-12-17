"""Export Unity parity fixtures and seeded, simulation-only training episodes."""

import json
import random
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parent
ROOT = PROJECT.parent
sys.path.insert(0, str(ROOT / "RPI_Server"))

from routing import EDGE_IDS, GRAPH, SENSOR_IDS, calculate_routes

SEED = 41209


def demo_cases():
    left = "floor1_left_stairs|floor2_left_stairs"
    middle = "floor1_mid_stairs|floor2_mid_stairs"
    right = "floor1_right_stairs|floor2_right_stairs"
    exit_approach = "floor1_exit|floor1_hall_mid"
    cases = [
        ("Clear building", {}, (), (), ()),
        ("Warm left hallway", {"node_11": (43, 76), "node_21": (39, 69)}, (), (), ()),
        ("Reported left stair obstacle", {}, (left,), (), ()),
        ("Unobserved right stair obstacle", {}, (right,), (right,), ()),
        ("Middle stair obstacle and hot right hallway", {"node_23": (44, 80)}, (middle,), (), ("node_23",)),
        ("Exit approach blocked", {}, (exit_approach,), (), ()),
    ]
    for index, (name, heat, blocked, hidden, stale) in enumerate(cases):
        timestamp = 1_720_000_000 + index * 10
        nodes = {}
        for node in sorted(SENSOR_IDS):
            air, thermal = heat.get(node, (25, 30))
            nodes[node] = {"air": {"value": air, "timestamp": timestamp},
                           "thermal": {"value": thermal, "timestamp": timestamp}}
        snapshot = {
            "source": "simulated", "timestamp": timestamp, "nodes": nodes,
            "segments": {edge: "blocked" if edge in blocked else "clear" for edge in sorted(EDGE_IDS)},
        }
        truth = calculate_routes(snapshot)
        for edge in hidden:
            snapshot["segments"][edge] = "unknown"
        for node in stale:
            nodes[node]["thermal"]["timestamp"] -= 6
        yield {
            "name": name, "snapshot": snapshot, "truth_blocked_edges": list(blocked),
            "truth_fire_nodes": sorted(heat),
            "truth_heat": {edge: data["heat"] for edge, data in truth["edges"].items()},
            "truth_reachable_starts": [
                node for node in sorted(SENSOR_IDS) if truth["routes"][node]["status"] != "no_route"
            ],
        }


def training_cases(seed=SEED, count=240):
    rng = random.Random(seed)
    edges = sorted(EDGE_IDS)
    sensors = sorted(SENSOR_IDS)
    for index in range(count):
        timestamp = 1_710_000_000 + index * 10
        hot = set(rng.sample(sensors, rng.randrange(3)))
        truth = set(rng.sample(edges, rng.randrange(3)))
        nodes = {}
        for node in sensors:
            air, thermal = (rng.randint(32, 45), rng.randint(45, 80)) if node in hot else (25, 30)
            nodes[node] = {
                "air": {"value": air, "timestamp": timestamp},
                "thermal": {"value": thermal, "timestamp": timestamp},
            }
        snapshot = {
            "source": "simulated", "timestamp": timestamp, "nodes": nodes,
            "segments": {edge: "blocked" if edge in truth else "clear" for edge in edges},
        }
        true_routes = calculate_routes(snapshot)
        observed = {}
        for node, readings in nodes.items():
            observed[node] = {
                source: {**reading, "timestamp": timestamp - (6 if rng.random() < 0.12 else 0)}
                for source, reading in readings.items()
            }
        snapshot["nodes"] = observed
        snapshot["segments"] = {
            edge: "unknown" if rng.random() < 0.18 else state
            for edge, state in snapshot["segments"].items()
        }
        yield {
            "snapshot": snapshot,
            "truth_blocked_edges": sorted(truth),
            "truth_fire_nodes": sorted(hot),
            "truth_heat": {edge: data["heat"] for edge, data in true_routes["edges"].items()},
            "truth_reachable_starts": [
                node for node in sensors if true_routes["routes"][node]["status"] != "no_route"
            ],
        }


def main():
    fixtures = []
    for name in ("simulation-evaluation.json", "simulation-evaluation-held-out.json"):
        archive = json.loads((ROOT / name).read_text(encoding="utf-8-sig"))
        if archive["graph"] != GRAPH:
            raise ValueError(f"{name} uses a different graph")
        fixtures.extend({
            "id": run["id"], "snapshot": run["snapshot"], "routes": run["routing_result"]["routes"],
        } for run in archive["runs"])
    resources = PROJECT / "Assets" / "Resources"
    resources.mkdir(parents=True, exist_ok=True)
    outputs = {
        "BuildingGraph": GRAPH, "RouteFixtures": fixtures,
        "TrainingEpisodes": {"seed": SEED, "cases": list(training_cases())},
        "DemoEpisodes": list(demo_cases()),
    }
    for name, content in outputs.items():
        (resources / f"{name}.json").write_text(
            json.dumps(content, separators=(",", ":"), allow_nan=False) + "\n", encoding="utf-8"
        )


if __name__ == "__main__":
    main()
