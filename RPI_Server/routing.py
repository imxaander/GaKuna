"""Deterministic, display-only routing for the research prototype."""

import heapq
import json
import math
from pathlib import Path


ALGORITHM_VERSION = "hazard-route-v1"
GRAPH_PATH = Path(__file__).parent / "static" / "building_graph.json"
with GRAPH_PATH.open(encoding="utf-8") as graph_file:
    GRAPH = json.load(graph_file)

POINTS = GRAPH["points"]
SENSOR_IDS = frozenset(point_id for point_id, point in POINTS.items() if point.get("sensor"))
EDGE_IDS = frozenset("|".join(sorted(edge)) for edge in GRAPH["edges"])
MAX_AGE_SECONDS = 5
HEATMAP_COLUMNS = 24
HEATMAP_ROWS = 12
HEATMAP_WIDTH = 12
HEATMAP_DEPTH = 6.1


def _number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    return value


def _reading(reading, now, name):
    if reading is None:
        return None
    if not isinstance(reading, dict) or set(reading) != {"value", "timestamp"}:
        raise ValueError(f"{name} must contain value and timestamp")
    value = _number(reading["value"], f"{name}.value")
    timestamp = _number(reading["timestamp"], f"{name}.timestamp")
    if 0 <= now - timestamp <= MAX_AGE_SECONDS:
        return value
    return None


def _clamp(value):
    return max(0.0, min(1.0, value))


def _point_heat(point, nodes, radius=6):
    weighted_sum = total_weight = 0.0
    contributors = []
    partial = False
    for node_id in sorted(SENSOR_IDS):
        node = POINTS[node_id]
        if node["floor"] != point["floor"]:
            continue
        distance = math.hypot(point["x"] - node["x"], point["y"] - node["y"])
        if distance > radius:
            continue
        if nodes[node_id]["score"] is None:
            partial = True
            continue
        weight = 1 / max(distance, 0.25) ** 2
        weighted_sum += nodes[node_id]["score"] * weight
        total_weight += weight
        contributors.append(node_id)
        partial = partial or nodes[node_id]["partial"]
    return {
        "score": weighted_sum / total_weight if total_weight else None,
        "partial": partial,
        "contributors": contributors,
    }


def edge_length(first, second):
    first_point, second_point = POINTS[first], POINTS[second]
    heights = GRAPH["floor_heights"]
    dz = heights[str(first_point["floor"])] - heights[str(second_point["floor"])]
    return math.hypot(first_point["x"] - second_point["x"],
                      first_point["y"] - second_point["y"], dz)


def calculate_routes(snapshot):
    """Calculate all node routes from a timestamped snapshot; never control devices.

    Readings use {'value': degrees_c, 'timestamp': unix_seconds}; missing or
    stale readings are unknown. Segment IDs are sorted endpoint IDs joined by |.
    """
    if not isinstance(snapshot, dict):
        raise ValueError("snapshot must be an object")
    if set(snapshot) != {"timestamp", "source", "nodes", "segments"}:
        raise ValueError("snapshot must contain timestamp, source, nodes and segments")
    now = _number(snapshot["timestamp"], "timestamp")
    if snapshot["source"] not in ("live", "simulated"):
        raise ValueError("source must be live or simulated")
    node_data = snapshot["nodes"]
    segments = snapshot["segments"]
    if not isinstance(node_data, dict) or not isinstance(segments, dict):
        raise ValueError("nodes and segments must be objects")
    if set(node_data) - SENSOR_IDS:
        raise ValueError("unknown sensor node")
    if set(segments) - EDGE_IDS:
        raise ValueError("unknown segment")
    if any(state not in ("clear", "blocked", "unknown") for state in segments.values()):
        raise ValueError("invalid segment state")

    nodes = {}
    for node_id in sorted(SENSOR_IDS):
        data = node_data.get(node_id, {})
        if not isinstance(data, dict) or set(data) - {"air", "thermal"}:
            raise ValueError(f"{node_id} must contain only air and thermal readings")
        air = _reading(data.get("air"), now, f"{node_id}.air")
        thermal = _reading(data.get("thermal"), now, f"{node_id}.thermal")
        air_score = _clamp((air - 25) / 20) if air is not None else None
        thermal_score = _clamp((thermal - 30) / 50) if thermal is not None else None
        if air_score is not None and thermal_score is not None:
            score = 0.6 * air_score + 0.4 * thermal_score
        else:
            score = air_score if air_score is not None else thermal_score
        nodes[node_id] = {
            "score": score,
            "source": ("air_and_thermal" if air is not None and thermal is not None else
                       "air_only" if air is not None else
                       "thermal_only" if thermal is not None else "unavailable"),
            "partial": score is not None and (air_score is None or thermal_score is None),
        }

    heat = {point_id: _point_heat(point, nodes) for point_id, point in POINTS.items()}
    heatmap = {
        "columns": HEATMAP_COLUMNS,
        "rows": HEATMAP_ROWS,
        "width": HEATMAP_WIDTH,
        "depth": HEATMAP_DEPTH,
        "floors": {},
    }
    for floor in (1, 2):
        cells = []
        for row in range(HEATMAP_ROWS):
            for column in range(HEATMAP_COLUMNS):
                point = {
                    "floor": floor,
                    "x": (column + 0.5) * HEATMAP_WIDTH / HEATMAP_COLUMNS,
                    "y": (row + 0.5) * HEATMAP_DEPTH / HEATMAP_ROWS,
                }
                estimate = _point_heat(point, nodes)
                cells.append({"score": estimate["score"], "partial": estimate["partial"]})
        heatmap["floors"][str(floor)] = cells
    adjacency = {point_id: [] for point_id in POINTS}
    edge_results = {}
    for first, second in GRAPH["edges"]:
        edge_id = "|".join(sorted((first, second)))
        state = segments.get(edge_id, "unknown")
        length = edge_length(first, second)
        first_heat, second_heat = heat[first], heat[second]
        heat_known = first_heat["score"] is not None and second_heat["score"] is not None
        edge_heat = (first_heat["score"] + second_heat["score"]) / 2 if heat_known else None
        uncertain = state == "unknown" or not heat_known or first_heat["partial"] or second_heat["partial"]
        cost = math.floor(length * (1 + 3 * (edge_heat if edge_heat is not None else 0)) * 1_000_000 + 0.5)
        edge_results[edge_id] = {
            "state": state, "heat": edge_heat, "uncertain": uncertain,
            "heat_complete": heat_known and not first_heat["partial"] and not second_heat["partial"],
            "cost_millionths": cost,
        }
        if state != "blocked":
            adjacency[first].append((second, uncertain, cost))
            adjacency[second].append((first, uncertain, cost))

    exit_id = GRAPH["exit"]
    best = {exit_id: (0, 0, (exit_id,))}
    queue = [(0, 0, (exit_id,), exit_id)]
    while queue:
        unknown_count, cost, path, current = heapq.heappop(queue)
        if best.get(current) != (unknown_count, cost, path):
            continue
        for neighbor, uncertain, edge_cost in adjacency[current]:
            candidate = (unknown_count + int(uncertain), cost + edge_cost, (neighbor,) + path)
            if neighbor not in best or candidate < best[neighbor]:
                best[neighbor] = candidate
                heapq.heappush(queue, (*candidate, neighbor))

    routes = {}
    for node_id in sorted(SENSOR_IDS):
        if node_id not in best:
            routes[node_id] = {"status": "no_route", "points": [], "uncertain_edges": None, "cost_millionths": None}
        else:
            unknown_count, cost, path = best[node_id]
            routes[node_id] = {
                "status": "provisional" if unknown_count else "prototype",
                "points": list(path), "uncertain_edges": unknown_count, "cost_millionths": cost,
            }
    return {
        "algorithm_version": ALGORITHM_VERSION,
        "graph_version": GRAPH["version"],
        "timestamp": now,
        "source": snapshot["source"],
        "nodes": nodes,
        "point_heat": heat,
        "heatmap": heatmap,
        "edges": edge_results,
        "routes": routes,
    }
