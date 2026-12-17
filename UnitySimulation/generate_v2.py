"""Generate training frames and a separate fixed, static comparison set."""
import copy
import json
from generate_inputs import PROJECT, calculate_routes, training_cases


def spread(case):
    # One synthetic update after two moves. No physical time or fire model.
    snapshot = copy.deepcopy(case["snapshot"])
    hot = case["truth_fire_nodes"][0]
    neighbor = {"node_11": "node_12", "node_12": "node_11", "node_21": "node_22",
                "node_22": "node_23", "node_23": "node_22"}[hot]
    for key, value in (("air", 45), ("thermal", 80)):
        snapshot["nodes"][neighbor][key]["value"] = value
    truth = copy.deepcopy(snapshot)
    for readings in truth["nodes"].values():
        for reading in readings.values():
            reading["timestamp"] = truth["timestamp"]
    return {"snapshot": snapshot, "truth_heat": {
        k: v["heat"] for k, v in calculate_routes(truth)["edges"].items()}}


if __name__ == "__main__":
    bank = list(training_cases())
    for case in bank:
        if case["truth_fire_nodes"]:
            case["second"] = spread(case)
    (PROJECT / "Assets/Resources/TrainingV2.json").write_text(json.dumps({"cases": bank}))
    seen = set()
    def signature(case):
        snapshot = case["snapshot"]
        return (tuple(snapshot["segments"].values()), tuple(
            (v["value"], snapshot["timestamp"] - v["timestamp"])
            for node in snapshot["nodes"].values() for v in node.values()))

    seen.update(map(signature, bank))
    test = []
    for case in training_cases(921731, 200):
        key = signature(case)
        if key in seen:
            continue
        seen.add(key)
        test.append(case)
        if len(test) == 40:
            break
    assert len(test) == 40
    (PROJECT / "Artifacts/v2-test.json").write_text(json.dumps(test))
