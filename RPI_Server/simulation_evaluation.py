"""Offline comparison of routing policies on fixed synthetic snapshots."""

import argparse
import json
import sys

from routing import ALGORITHM_VERSION, EDGE_IDS, GRAPH, MAX_AGE_SECONDS, SENSOR_IDS, calculate_routes, edge_length


EXIT = "floor1_exit"
HALL = "floor1_hall_mid"
LEFT_STAIRS = "floor1_left_stairs|floor2_left_stairs"
EXIT_APPROACH = "floor1_exit|floor1_hall_mid"
STATIC_ROUTES = {
    "node_11": ["node_11", HALL, EXIT],
    "node_12": ["node_12", HALL, EXIT],
    "node_21": ["node_21", "floor2_left_stairs", "floor1_left_stairs", "node_11", HALL, EXIT],
    "node_22": ["node_22", "floor2_mid_stairs", "floor1_mid_stairs", HALL, EXIT],
    "node_23": ["node_23", "floor2_right_stairs", "floor1_right_stairs", "node_12", HALL, EXIT],
}


REGRESSION_CASES = (
    ("clear", {}, {}, {}, ()),
    ("hot_left", {"node_11": (45, 80), "node_21": (45, 80)}, {}, {}, ()),
    ("reported_stair_block", {}, {LEFT_STAIRS: "blocked"}, {}, (LEFT_STAIRS,)),
    ("unobserved_stair_block", {}, {LEFT_STAIRS: "unknown"}, {}, (LEFT_STAIRS,)),
    ("stale_thermal", {}, {}, {"node_22": MAX_AGE_SECONDS + 1}, ()),
    ("exit_blocked", {}, {EXIT_APPROACH: "blocked"}, {}, (EXIT_APPROACH,)),
)
MID_STAIRS = "floor1_mid_stairs|floor2_mid_stairs"
RIGHT_STAIRS = "floor1_right_stairs|floor2_right_stairs"
RIGHT_UPPER_APPROACH = "floor2_right_stairs|node_23"
HELD_OUT_CASES = (
    ("middle_and_right_stairs_blocked", {}, {MID_STAIRS: "blocked", RIGHT_STAIRS: "blocked"},
     {}, (MID_STAIRS, RIGHT_STAIRS)),
    ("right_upper_approach_unobserved", {}, {RIGHT_UPPER_APPROACH: "unknown"},
     {}, (RIGHT_UPPER_APPROACH,)),
    ("mixed_heat_right_with_stale_thermal", {"node_12": (40, 64), "node_23": (34, 75)},
     {}, {"node_23": MAX_AGE_SECONDS + 2}, ()),
    ("false_block_report_middle", {}, {MID_STAIRS: "blocked"}, {}, ()),
    ("right_stairs_blocked_left_warm_middle_unknown", {"node_11": (35, 60), "node_21": (39, 65)},
     {RIGHT_STAIRS: "blocked", MID_STAIRS: "unknown"}, {}, (RIGHT_STAIRS,)),
)


def scenarios(suite="regression"):
    """Return fixed cases with separate observations and synthetic blockage truth."""
    cases, start_time = {
        "regression": (REGRESSION_CASES, 1_700_000_000),
        "held-out": (HELD_OUT_CASES, 1_700_001_000),
    }[suite]
    for index, (name, temperatures, observed, thermal_age, blocked) in enumerate(cases):
        timestamp = start_time + index * 10
        nodes = {}
        for node in sorted(SENSOR_IDS):
            air, thermal = temperatures.get(node, (25, 30))
            nodes[node] = {
                "air": {"value": air, "timestamp": timestamp},
                "thermal": {"value": thermal, "timestamp": timestamp - thermal_age.get(node, 0)},
            }
        yield {
            "id": name,
            "snapshot": {
                "source": "simulated", "timestamp": timestamp, "nodes": nodes,
                "segments": {edge: observed.get(edge, "clear") for edge in sorted(EDGE_IDS)},
            },
            "truth_blocked_edges": list(blocked),
        }


def shortest_routes(snapshot):
    """Reuse the router's geometry and tie-break with uniform heat and certainty."""
    timestamp = snapshot["timestamp"]
    neutral = {
        "source": "simulated", "timestamp": timestamp,
        "nodes": {
            node: {"air": {"value": 25, "timestamp": timestamp},
                   "thermal": {"value": 30, "timestamp": timestamp}}
            for node in sorted(SENSOR_IDS)
        },
        "segments": {
            edge: "blocked" if snapshot["segments"].get(edge) == "blocked" else "clear"
            for edge in sorted(EDGE_IDS)
        },
    }
    return {node: route["points"] for node, route in calculate_routes(neutral)["routes"].items()}


def score_route(points, edges, truth_blocked):
    """Score the planned path and the prefix traversable before its first true block."""
    length = traversable_length = covered_length = heat_proxy = 0.0
    blocked_edges = []
    for first, second in zip(points, points[1:]):
        edge = "|".join(sorted((first, second)))
        distance = edge_length(first, second)
        length += distance
        if edge in truth_blocked:
            blocked_edges.append(edge)
        if not blocked_edges:
            traversable_length += distance
            heat = edges[edge]["heat"]
            if heat is not None:
                covered_length += distance
                heat_proxy += distance * heat
    return {
        "points": points,
        "reaches_exit": bool(points and points[-1] == GRAPH["exit"] and not blocked_edges),
        "has_loop": len(points) != len(set(points)),
        "blocked_edges_chosen": blocked_edges,
        "planned_length": length,
        "traversable_prefix_length": traversable_length,
        "heat_proxy_covered_length": covered_length,
        "heat_proxy": heat_proxy if covered_length else None,
    }


def evaluate(suite="regression"):
    runs = []
    for case in scenarios(suite):
        snapshot = case["snapshot"]
        result = calculate_routes(snapshot)
        policies = {
            "hazard_aware": {node: route["points"] for node, route in result["routes"].items()},
            "static_sign": STATIC_ROUTES,
            "shortest_path": shortest_routes(snapshot),
        }
        runs.append({
            **case,
            "routing_result": result,
            "comparisons": {
                policy: {
                    node: score_route(routes[node], result["edges"], case["truth_blocked_edges"])
                    for node in sorted(SENSOR_IDS)
                }
                for policy, routes in policies.items()
            },
        })
    return {
        "format": "gakuna-simulation-evaluation-v1",
        **({"suite": "held-out-v1"} if suite == "held-out" else {}),
        "label": "Simulation only. Deterministic policies. No validated evacuation guidance.",
        "graph_version": GRAPH["version"],
        "graph": GRAPH,
        "policy_versions": {
            "hazard_aware": ALGORITHM_VERSION,
            "static_sign": "schematic-fixed-sign-v1",
            "shortest_path": "reported-blocks-distance-v1",
        },
        "assumptions": {
            "sampling": "Fixed cases, no RNG. Every snapshot starts independently at every sensor node.",
            "static_sign": "Fixed hypothetical routes via each upstairs node's nearest staircase.",
            "shortest_path": "Exclude reported blocks only; minimize sum of half-up rounded edge lengths in millionths, then point sequence.",
            "routing_parameters": {
                "max_age_seconds": MAX_AGE_SECONDS,
                "air_range_c": [25, 45], "thermal_range_c": [30, 80],
                "air_weight": 0.6, "thermal_weight": 0.4,
                "interpolation_radius": 6, "minimum_interpolation_distance": 0.25,
                "heat_cost_multiplier": 3,
            },
            "length": "Schematic drawing units.",
            "heat_proxy": "Estimated edge heat times length over the prefix before the first true block. Coverage length accompanies the sum.",
        },
        "runs": runs,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=("regression", "held-out"), default="regression")
    args = parser.parse_args()
    json.dump(evaluate(args.suite), sys.stdout, indent=2, allow_nan=False)
    print()
