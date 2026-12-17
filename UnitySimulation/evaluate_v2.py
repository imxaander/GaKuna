"""Matched static test, plus separate regression checks on previously seen cases."""
from collections import Counter
from pathlib import Path
import hashlib
import json
import sys

import onnx
from onnx.reference import ReferenceEvaluator

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "RPI_Server"))
from ppo_policy import MODEL, SHA, OUTPUT, rollout
from routing import SENSOR_IDS, calculate_routes, edge_length
from generate_v2 import spread
from simulation_evaluation import STATIC_ROUTES, shortest_routes, score_route


def policy(path):
    model = onnx.load(path)
    return ReferenceEvaluator(onnx.utils.Extractor(model).extract_model(
        ["obs_0", "action_masks"], [OUTPUT]))


def heat_change_check(cases, models):
    """Compare paths with one synthetic heat update against fixed snapshots."""
    rows = []
    for index, case in enumerate(cases):
        if not case["truth_fire_nodes"]:
            continue
        second = spread(case)
        if second["snapshot"] == case["snapshot"]:
            continue
        for start in sorted(SENSOR_IDS):
            for name, model in models.items():
                options = dict(enhanced=name.isdigit(), guard_only=name == "v1_guard")
                original, original_result = rollout(model, case, start, **options)
                if len(original) < 3 or (len(original) == 3 and original_result != "stop"):
                    continue
                changed, result = rollout(model, dict(case, second=second), start, **options)
                assert changed[:3] == original[:3]
                def exposure(path):
                    total = 0
                    for step, (a, b) in enumerate(zip(path, path[1:])):
                        edge = "|".join(sorted((a, b)))
                        heat = (case if step < 2 else second)["truth_heat"][edge]
                        if heat is None:
                            return None
                        total += edge_length(a, b) * heat
                    return total
                both = original_result == result == "exit"
                covered = both and exposure(changed) is not None and exposure(original) is not None
                rows.append(dict(case=index, start=start, policy=name, changed=original != changed,
                                 original=original, updated=changed, original_result=original_result,
                                 updated_result=result, heat_delta=exposure(changed)-exposure(original)
                                 if covered else None))
    return rows


def evaluate(cases, models):
    rows = []
    totals = {key: Counter() for key in ["graph", "static", "shortest", *models]}
    for index, case in enumerate(cases):
        result = calculate_routes(case["snapshot"])
        shortest = shortest_routes(case["snapshot"])
        for start in sorted(SENSOR_IDS):
            paths = {"graph": result["routes"][start]["points"],
                     "static": STATIC_ROUTES[start], "shortest": shortest[start]}
            for name, model in models.items():
                paths[name], _ = rollout(model, case, start, enhanced=name.isdigit(),
                                         guard_only=name == "v1_guard")
            for name, path in paths.items():
                score = score_route(path, result["edges"], case["truth_blocked_edges"])
                outcome = ("exit" if score["reaches_exit"] else
                           "blocked" if score["blocked_edges_chosen"] else
                           "loop" if score["has_loop"] else "stop")
                reachable = case.get("truth_reachable_starts")
                if outcome == "stop" and reachable is not None:
                    outcome = "premature_stop" if start in reachable else "correct_stop"
                totals[name][outcome] += 1
                rows.append(dict(case=case.get("id", index), start=start, policy=name,
                                 outcome=outcome, **score))
    return dict(totals=totals, rows=rows)


if __name__ == "__main__":
    folder = HERE / "Artifacts"
    frozen = folder / "v2-test.json"
    digest = hashlib.sha256(frozen.read_bytes()).hexdigest()
    if digest != "f97744190c92367a3d0a4fc0f832acc4c18f1ebdd3a0320967ecda2b7b97dd2c":
        raise ValueError("Test inputs changed")
    paths = {"v1": MODEL}
    for seed in (41209, 41210, 41211):
        paths[str(seed)] = folder / f"V2-{seed}.onnx"
    hashes = {k: hashlib.sha256(v.read_bytes()).hexdigest() for k, v in paths.items()}
    if hashes["v1"] != SHA:
        raise ValueError("V1 model changed")
    models = {k: policy(v) for k, v in paths.items()}
    models["v1_guard"] = models["v1"]
    dev = json.loads((HERE.parent / "simulation-evaluation-held-out.json").read_bytes())
    report = dict(models=hashes, test_sha256=digest,
                  heat_change=heat_change_check(json.loads(frozen.read_bytes()), models),
                  test=evaluate(json.loads(frozen.read_bytes()), models),
                  regression=evaluate(dev["runs"], models))
    (folder / "v2-report.json").write_text(json.dumps(report, allow_nan=False))
    for suite in ("test", "regression"):
        print(suite, report[suite]["totals"])
