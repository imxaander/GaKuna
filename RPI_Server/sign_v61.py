"""Experimental thermal features. No live input, command output or policy weights."""
import math

from routing import GRAPH, calculate_routes
from routing import EDGE_IDS, MAX_AGE_SECONDS, POINTS, edge_length
from sign_plans import NODES, OPTIONS, features
from sign_v5 import PATHS

RADIUS = 7.5
TREND_WINDOW = 10.0
TREND_GAIN = 0.25
ESTIMATE_PENALTY = 0.25
AMBIENT_PENALTY = 0.25


def _reading(snapshot, node, channel):
    data = snapshot["nodes"].get(node, {}).get(channel)
    if not data:
        return None, None
    age = snapshot["timestamp"] - data["timestamp"]
    return (data["value"] if 0 <= age <= MAX_AGE_SECONDS else None), age


def _rise(now, old, node):
    """Positive air temperature slope in degrees C/s, using sample timestamps."""
    if old is None:
        return None
    a, age = _reading(now,node,"air")
    b, prior_age = _reading(old,node,"air")
    if a is None or b is None:
        return None
    dt = (now["timestamp"] - age) - (old["timestamp"] - prior_age)
    return max(0., (a-b)/dt) if 0 < dt <= TREND_WINDOW else None


def _distance(a,b):
    return math.hypot(a["x"]-b["x"], a["y"]-b["y"])


def thermal_field(snapshot, inventory, previous=None, radius=RADIUS):
    """Compute same-floor IDW estimates without rewriting actual sensor readings."""
    if snapshot.get("source") != "simulated" or (previous and previous.get("source") != "simulated"):
        raise ValueError("Thermal experiment requires synthetic snapshots")
    if set(inventory) != set(NODES) or any(type(v) is not bool for v in inventory.values()):
        raise ValueError("Expected an explicit thermal inventory for every node")
    if not math.isfinite(radius) or radius <= 0:
        raise ValueError("Invalid simulation radius")
    if previous is not None:
        calculate_routes(previous)
        if previous["timestamp"] >= snapshot["timestamp"]:
            raise ValueError("History must precede the current observation")
    raw = calculate_routes(snapshot)
    nodes = {}
    for n in NODES:
        air,age = _reading(snapshot,n,"air")
        surface,thermal_age = _reading(snapshot,n,"thermal") if inventory[n] else (None,None)
        slope = _rise(snapshot,previous,n)
        if air is None or (inventory[n] and surface is None):
            state = "stale" if any(a is not None and a > MAX_AGE_SECONDS for a in (age,thermal_age)) else "missing"
            score = None
        else:
            state = "dual" if inventory[n] else "ambient"
            # Preserve the existing normalization when both channels are present.
            base = raw["nodes"][n]["score"] if inventory[n] else min(1.,max(0.,(air-25)/20))
            score = min(1.,base + TREND_GAIN*min(1.,slope or 0.))
        nodes[n] = dict(air=air,surface=surface,age=age,thermal_age=thermal_age,
                        rise=slope,state=state,score=score)

    points = {}
    for k,p in POINTS.items():
        # A failed sign sensor cannot be treated as an intentional DHT22-only node.
        candidates = [(n,_distance(p,POINTS[n])) for n in NODES if p["floor"]==POINTS[n]["floor"]]
        usable = [(n,d) for n,d in candidates if d <= radius and nodes[n]["score"] is not None]
        if k in nodes:
            usable = [(n,d) for n,d in usable if k==n]
        if not usable:
            points[k] = dict(state="unknown",score=None,air=None,nearest=None,weights={},penalty=None)
            continue
        weights = {n:1/max(.25,d)**2 for n,d in usable}
        total = sum(weights.values())
        weights = {n:w/total for n,w in weights.items()}
        ambient = sum(w for n,w in weights.items() if nodes[n]["state"]=="ambient")
        points[k] = dict(state=nodes[k]["state"] if k in nodes else "estimated",
                         air=sum(w*nodes[n]["air"] for n,w in weights.items()),
                         score=sum(w*nodes[n]["score"] for n,w in weights.items()),
                         weights=weights,nearest=min(d for _,d in usable),
                         penalty=(0 if k in nodes else ESTIMATE_PENALTY)+AMBIENT_PENALTY*ambient)
    return nodes, points


def routing_frame(snapshot):
    """Five observation states, with only explicit clear eligible for movement."""
    if snapshot.get("source") != "simulated":
        raise ValueError("Simulation only")
    segments = snapshot["segments"]
    if not isinstance(segments, dict) or set(segments) - EDGE_IDS:
        raise ValueError("Invalid passage map")
    return dict(snapshot, segments={k: "unknown" if v in ("suspected", "expired") else v
                                    for k, v in segments.items()})


def candidate(snapshot, inventory, previous=None, radius=RADIUS):
    """Only for simulation scoring. Usable estimated edges remain provisional."""
    frame = routing_frame(snapshot)
    nodes, points = thermal_field(frame, inventory, routing_frame(previous) if previous is not None else None, radius)
    edges = {}
    for u,v in GRAPH["edges"]:
        key = "|".join(sorted((u,v)))
        state = frame["segments"].get(key,"unknown")
        a,b = points[u],points[v]
        known = None not in (a["score"],b["score"])
        heat = (a["score"]+b["score"])/2 if known else None
        penalty = (a["penalty"]+b["penalty"])/2 if known else None
        cost = edge_length(u,v)*(1+3*(heat or 0)+(penalty or 0))
        edges[key] = dict(state=state, passage=snapshot["segments"].get(key,"unknown"),
                          uncertain=state!="clear" or not known,
                          heat=heat, heat_complete=known and penalty==0,
                          provisional=not known or penalty!=0,
                          penalty=penalty, cost_millionths=math.floor(cost*1e6+.5))
    return dict(source="simulated",provisional=True,nodes=nodes,points=points,edges=edges)


def observations(result):
    """Candidate V6 input, before appending the Unity agent's action history."""
    if result["source"] != "simulated":
        raise ValueError("Simulation only")
    x = features(result)
    for key in sorted(EDGE_IDS):
        x.extend(float(result["edges"][key]["passage"] == s) for s in ("suspected", "expired"))
    for n in NODES:
        r = result["nodes"][n]
        x.extend([0. if r["air"] is None else r["air"]/50,
                  0. if r["surface"] is None else r["surface"]/100,
                  float(r["air"] is not None),float(r["surface"] is not None)])
        for age in (r["age"],r["thermal_age"]):
            x.append(-1. if age is None else max(0.,min(2.,age/MAX_AGE_SECONDS)))
        x.extend([float(r["rise"] is not None),min(1.,r["rise"] or 0.)])
        x.extend(float(r["state"]==s) for s in ("dual","ambient","stale","missing"))
    for k in sorted(POINTS):
        p = result["points"][k]
        x.extend([0. if p["air"] is None else p["air"]/50,
                  -1. if p["nearest"] is None else p["nearest"]/RADIUS,
                  float(p["state"]=="estimated"),float(p["state"]=="unknown"),
                  p["penalty"] or 0.])
    return x


LINKS = sorted(EDGE_IDS)
SECONDS_PER_UNIT = 14 / (edge_length("node_11", "floor1_hall_mid") +
                         edge_length("floor1_hall_mid", "floor1_exit"))
SECONDS = {k: edge_length(*k.split("|")) * SECONDS_PER_UNIT for k in LINKS}
ACTIONS = [(n, a) for n, choices in zip(NODES, OPTIONS) for a in choices if a != "STOP"]
PATH_SET = {p for key in ACTIONS for p in PATHS[key]}


def encode(snapshot, inventory, previous=None):
    g = candidate(snapshot, inventory, previous)
    x = observations(g)
    for key in LINKS:
        e = g["edges"][key]
        changed = previous is not None and previous["segments"].get(key, "unknown") != e["passage"]
        slopes = [sum(w * (g["nodes"][n]["rise"] or 0) for n, w in g["points"][p]["weights"].items())
                  for p in key.split("|")]
        e["rise"] = sum(slopes) / 40  # mean slope normalized by the 20 C air range
        projected = min(1., (e["heat"] or 0.) + e["rise"] * SECONDS[key])
        x.extend([SECONDS[key] / 14, projected, float(changed)])
    if len(x) != 279:
        raise ValueError("Unity V6 expects 279 features plus 16 previous actions")
    return g, x


def risks(g):
    # Integrate present and projected heat along a simple path, with a small
    # travel penalty. Never treat unknown evidence as zero heat.
    costs = {}
    for path in PATH_SET:
        elapsed = exposure = 0.
        for key in path:
            e = g["edges"][key]
            if e["uncertain"]:
                break
            dt = SECONDS[key]
            elapsed += dt
            heat = min(1., e["heat"] + min(10., elapsed) * e["rise"])
            exposure += dt * (heat + .05 * e["penalty"])
        else:
            costs[path] = exposure + .03 * elapsed
    return costs


def encode61(frame, inventory, old=None):
    g, x = encode(frame, inventory, old)
    costs = risks(g)
    # Features summarize individual paths only. There is no joint plan lookup at inference.
    best = {key: min((costs[p] for p in PATHS[key] if p in costs), default=math.inf)
            for key in ACTIONS}
    values = []
    for key in ACTIONS:
        low = min(v for k, v in best.items() if k[0] == key[0])
        values.append(-1. if not math.isfinite(best[key]) else 1. - 2 * math.tanh((best[key] - low) / 3))
    scores = [g["nodes"][n]["score"] or 0 for n in NODES]
    values.extend([scores[0]-scores[1], scores[2]-scores[4], scores[3]-(scores[2]+scores[4])/2])
    # Replace the 14 constant edge times, retaining forecasts and change flags.
    # Downweight repeated graph indicators relative to action-specific signals.
    x = [v * .25 for v in x]
    x[-42::3] = [2 * v for v in values]
    return g, x
