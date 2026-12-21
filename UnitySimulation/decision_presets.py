"""Export dashboard observations for Unity. No predictions are embedded."""
import copy
import hashlib
import json
import onnx
from generate_inputs import PROJECT, EDGE_IDS
from generate_v5 import INVENTORY
from ppo_policy import V61_MODEL, V61_SHA, OUTPUT
from sign_plans import NODES, LEGS, OPTIONS
from sign_v61 import encode61
from sign_v5 import mask

ROOT = PROJECT / "Assets/Resources"
MID = "floor1_mid_stairs|floor2_mid_stairs"
EXIT = "floor1_exit|floor1_hall_mid"


def unity_frame(snapshot, previous=None):
    inventory = {n: INVENTORY[n] or "thermal" in snapshot["nodes"][n] for n in NODES}
    graph, features = encode61(snapshot, inventory, previous)
    return dict(snapshot=snapshot, features=features, mask=mask(graph),
                provisional=sorted(k for k, e in graph["edges"].items() if e["provisional"]))


def decision_cases():
    first = dict(timestamp=1780000000, source="simulated", segments=dict.fromkeys(sorted(EDGE_IDS), "clear"),
                 nodes={n: {"air":dict(timestamp=1780000000, value=29)} for n in NODES})
    first["nodes"]["node_23"]["thermal"] = dict(timestamp=1780000000, value=30)
    for i,(name,note,hot,closure) in enumerate([
        ("Heat on the left", "Nodes 11 and 21 rise to 45 C. All passages remain open.", ("node_11","node_21"), None),
        ("Middle stairs blocked", "Debris closes the middle stairs. Both side stairs remain open.", (), MID),
        ("Blockage and heat", "The middle stairs stay closed. Nodes 12 and 23 rise to 45 C. Node 23 surface reaches 80 C.", ("node_12","node_23"), MID),
        ("Exit cut off", "The final hall link to the only exit is blocked.", (), EXIT)
    ],1):
        end = copy.deepcopy(first)
        end["timestamp"] += 5
        for n,data in end["nodes"].items():
            for channel,reading in data.items():
                reading["timestamp"] += 5
                if n in hot:
                    reading["value"] = 45 if channel == "air" else 80
        if closure:
            end["segments"][closure] = "blocked"
        frames = [unity_frame(first), unity_frame(end, first)]
        yield dict(id=f"D{i}",name=name,note=note,frames=frames)


def single_demos():
    for i, demo in enumerate(json.loads((ROOT/"DemoEpisodes.json").read_bytes()), 1):
        snapshot = demo["snapshot"]
        yield dict(id=str(i), name=demo["name"], frames=[unity_frame(snapshot)])


def resources():
    raw = V61_MODEL.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=V61_SHA:
        raise ValueError("Unexpected checkpoint")
    model = onnx.utils.Extractor(onnx.load_model_from_string(raw)).extract_model(
        ["obs_0","action_masks"],[OUTPUT])
    onnx.checker.check_model(model)
    return model.SerializeToString(), json.dumps(dict(sha256=V61_SHA,nodes=NODES,options=OPTIONS,
        legs=LEGS,cases=list(decision_cases()),demos=list(single_demos())),separators=(",",":"),allow_nan=False).encode()


if __name__ == "__main__":
    model, inputs = resources()
    (ROOT/"DecisionV61.onnx").write_bytes(model)
    (ROOT/"DecisionCases.json").write_bytes(inputs)
