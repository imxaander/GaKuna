"""Read-only Unity policy adapter for simulated graph snapshots."""
import hashlib
from pathlib import Path
from threading import Lock
from time import perf_counter

import numpy as np
import onnx
from onnx.reference import ReferenceEvaluator
from routing import EDGE_IDS, GRAPH, MAX_AGE_SECONDS, SENSOR_IDS, edge_length

IDS = sorted(GRAPH["points"])
EDGES = sorted(EDGE_IDS)
OUTPUT = "deterministic_discrete_actions"


def inputs(snapshot, current, trail=None):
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
    if trail is not None:
        if not trail or trail[-1] != current:
            raise ValueError("Expected trail ending at current point")
        values.extend(point in trail for point in IDS)
        values.extend(len(trail) > 1 and point == trail[-2] for point in IDS)
        available.difference_update(trail)
    # ML-Agents supplies one for an enabled action. STOP is always enabled.
    mask = [point in available for point in IDS] + [True]
    return {"obs_0": np.array([values], np.float32), "action_masks": np.array([mask], np.float32)}


def rollout(model, case, start, enhanced=False, guard_only=False):
    path = [start]
    while True:
        frame = case["second"] if len(path) >= 3 and "second" in case else case
        feed = inputs(frame["snapshot"], path[-1], path if enhanced else None)
        if guard_only:
            for point in path:
                feed["action_masks"][0, IDS.index(point)] = 0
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


MODEL = Path(__file__).resolve().parents[1] / "UnitySimulation/Artifacts/GaKunaGraphRouting-100k.onnx"
SHA = "b939d0df8362ef3e7552492b0674b8bbef5f713733a5348a6797a4e94c43ee2e"
_lock = Lock()
_policy = None
V2_MODEL = MODEL.with_name("V2-41209.onnx")
V2_SHA = "95c7af98805e08622901bfb1c783592e3742800a0708d60d735e91128e5ccb91"
_enhanced_policy = None
_sign_policy = None
V3_MODEL = MODEL.with_name("V3B-41209.onnx")
V3_SHA = "3affbb6e188b5b3dc3faffe2468b80829aa1220230c0367341a392098bc3e73e"
V5_MODEL = MODEL.with_name("V5-41209.onnx")
V5_SHA = "d70910b40f4a04a9441cc83e62d099490b15b737cd1079bf23bfaa2156e047a0"
_v5_policy = None
V61_MODEL = MODEL.with_name("V61-41209.onnx")
V61_SHA = "553c29d28d9f873f166e6a2b1c0875e34a0368518ae2830d5a3a6bb14e331811"
_v61_policy = None


def load_policy(path, expected_hash):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_hash:
        raise RuntimeError("Unexpected checkpoint")
    model = onnx.load_model_from_string(raw)
    return ReferenceEvaluator(onnx.utils.Extractor(model).extract_model(
        ["obs_0", "action_masks"], [OUTPUT]))


def metrics(points, edges):
    length = heat = coverage = 0.
    uncertain = 0
    for a, b in zip(points, points[1:]):
        edge = edges["|".join(sorted((a, b)))]
        distance = edge_length(a, b)
        length += distance
        uncertain += int(edge["uncertain"])
        if edge["heat"] is not None:
            coverage += distance
            heat += distance * edge["heat"]
    return dict(points=points, length=length, heat=heat if coverage else None,
                coverage=coverage, uncertain=uncertain)


def compare_v5(snapshot, result, inventory, profile):
    from sign_v5 import prepare, predict
    from sign_policy import review
    from travel import estimate
    global _v5_policy
    if _v5_policy is None:
        _v5_policy = load_policy(V5_MODEL, V5_SHA)
    prepared = prepare(snapshot, result, inventory)
    before = perf_counter()
    index = predict(_v5_policy, prepared)
    duration = (perf_counter() - before) * 1000
    plan = review(prepared, index)
    # The V5 map always shows the raw proposal. The reference has its own view.
    plan.pop("selected")
    plan.update(seed=41209, sha256=V5_SHA, previous=None, inference_ms=duration,
                provisional=prepared["provisional"], ambient_nodes=prepared["ambient_nodes"],
                exact=plan["proposal"] == plan["reference"])
    for name in ("proposal", "reference"):
        plan[name + "_travel"] = {
            node: estimate(path, result["edges"], profile)
            for node, path in plan[name + "_paths"].items()
        }
    return plan


def compare_v61(snapshot, inventory, previous=None):
    """Two-frame simulation only. Recompute history from the pinned observation."""
    from sign_policy import infer_plan, review
    from sign_plans import PLANS, NODES
    from sign_v5 import mask
    from sign_v61 import encode61, SECONDS
    global _v61_policy
    if _v61_policy is None:
        _v61_policy = load_policy(V61_MODEL, V61_SHA)
    def layout(frame):
        return {n: inventory[n] or "thermal" in frame["nodes"].get(n, {}) for n in NODES}
    history = None
    if previous is not None:
        prior, x = encode61(previous, layout(previous))
        history = PLANS[infer_plan(_v61_policy, x, mask(prior))]
    before = perf_counter()
    prepared, vector = encode61(snapshot, layout(snapshot), previous)
    index = infer_plan(_v61_policy, vector, mask(prepared), history)
    elapsed = (perf_counter() - before) * 1000
    plan = review(prepared, index)
    plan.pop("selected")
    ambient = [n for n in NODES if prepared["nodes"][n]["state"] == "ambient"]
    plan.update(seed=41209, sha256=V61_SHA, previous=history, inference_ms=elapsed,
                provisional=True, ambient_nodes=ambient, exact=plan["proposal"] == plan["reference"],
                baseline=previous, edges=prepared["edges"], sensors=prepared["nodes"],
                time_basis="14 seconds from Node 11 to exit, scaled by schematic length")
    # Match the manuscript's exposure metric, excluding forecast penalties.
    observed = encode61(snapshot, layout(snapshot))[0] if previous else prepared
    for name, states in (("proposal","states"), ("reference","reference_states")):
        travel = {}
        for node, state in zip(NODES, plan[states]):
            path = plan[name+"_paths"][node]
            keys = ["|".join(sorted(pair)) for pair in zip(path, path[1:])]
            travel[node] = dict(
                travel_s=sum(SECONDS[k] for k in keys) if state == "exit" else None,
                exposure_score_s=sum(SECONDS[k]*observed["edges"][k]["heat"] for k in keys)
                if state == "exit" else None)
        plan[name+"_travel"] = travel
    return plan


def compare(snapshot, result, inventory=None, previous=None):
    global _policy, _enhanced_policy, _sign_policy
    if snapshot["source"] != "simulated":
        raise ValueError("Simulation only")
    if not _lock.acquire(blocking=False):
        raise RuntimeError("Comparison busy")
    try:
        if _policy is None:
            _policy = load_policy(MODEL, SHA)
        if _enhanced_policy is None and V2_MODEL.is_file():
            _enhanced_policy = load_policy(V2_MODEL, V2_SHA)
        rows = {}
        case = {"snapshot": snapshot, "truth_blocked_edges": []}
        for start, route in result["routes"].items():
            rows[start] = dict(
                graph=dict(outcome=route["status"], **metrics(route["points"], result["edges"])))
            for key, model in (("ppo", _policy), ("v2", _enhanced_policy)):
                if model is None:
                    continue
                before = perf_counter()
                path, outcome = rollout(model, case, start, enhanced=key == "v2")
                elapsed = (perf_counter() - before) * 1000
                rows[start][key] = dict(outcome=outcome, rollout_ms=elapsed,
                                        **metrics(path, result["edges"]))
        from travel import estimate, load_profile
        profile = load_profile()
        for pair in rows.values():
            for row in pair.values():
                row.update(estimate(row["points"], result["edges"], profile))
        coordinated = None
        if V3_MODEL.is_file():
            from sign_policy import propose, review
            if _sign_policy is None:
                _sign_policy = load_policy(V3_MODEL, V3_SHA)
            coordinated = review(result, propose(_sign_policy, result))
        v5 = compare_v5(snapshot, result, inventory, profile) if inventory is not None and V5_MODEL.is_file() else None
        v61 = None
        if inventory is not None and V61_MODEL.is_file():
            current = {k:snapshot[k] for k in ("source","timestamp","nodes","segments")}
            try:
                v61 = compare_v61(current, inventory, previous)
            except Exception:
                import logging
                logging.getLogger(__name__).exception("V6.1 simulation unavailable")
        return dict(travel_profile=profile, model_sha256=SHA, graph_version=result["graph_version"], v5=v5,
                    v61=v61,
                    coordinated=coordinated, v3_sha256=V3_SHA if coordinated else None,
                    v2_sha256=V2_SHA if _enhanced_policy is not None else None,
                    algorithm=result["algorithm_version"], rows=rows)
    finally:
        _lock.release()
