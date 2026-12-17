"""Local CPU benchmark. No Flask, camera or device connections."""
import json
import math
import platform
import statistics
import time

from ppo_policy import MODEL, SHA, V2_MODEL, V2_SHA, load_policy, rollout
from routing import SENSOR_IDS


def benchmark():
    cases = json.loads(MODEL.with_name("v2-test.json").read_bytes())
    samples = [(case["snapshot"], start) for case in cases for start in sorted(SENSOR_IDS)]
    report = dict(platform=platform.platform(), machine=platform.machine(),
                  python=platform.python_version(), warmup=10, starts=len(samples))
    for label, path, digest in (("v1", MODEL, SHA), ("v2", V2_MODEL, V2_SHA)):
        policy = load_policy(path, digest)
        times = []
        for snapshot, start in samples[:10] + samples:
            case = {"snapshot": snapshot, "truth_blocked_edges": []}
            before = time.perf_counter_ns()
            rollout(policy, case, start, enhanced=label == "v2")
            times.append((time.perf_counter_ns() - before) / 1e6)
        times = times[10:]
        report[label] = dict(sha256=digest, median_rollout_ms=statistics.median(times),
                             p95_rollout_ms=sorted(times)[math.ceil(.95 * len(times))-1])
    return report


if __name__ == "__main__":
    print(json.dumps(benchmark(), indent=2))
