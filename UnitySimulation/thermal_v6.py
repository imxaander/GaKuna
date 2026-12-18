"""Experimental thermal features. No live input, command output or policy weights."""
import math

from generate_inputs import GRAPH, calculate_routes
from routing import EDGE_IDS, MAX_AGE_SECONDS, POINTS, edge_length
from sign_plans import NODES, features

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
