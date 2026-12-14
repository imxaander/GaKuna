"""Measure offline routing and Flask endpoint latency on archived snapshots."""

import argparse
import hashlib
import json
import os
import platform
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path
from statistics import median
from time import perf_counter_ns

from routing import GRAPH, calculate_routes


def measure(operation, snapshots, warmup_rounds, rounds):
    for _ in range(warmup_rounds):
        for snapshot in snapshots:
            operation(snapshot)
    samples = []
    for _ in range(rounds):
        for snapshot in snapshots:
            started = perf_counter_ns()
            operation(snapshot)
            samples.append((perf_counter_ns() - started) / 1_000_000)
    samples.sort()
    p95_index = (95 * len(samples) + 99) // 100 - 1
    return {"samples": len(samples), "median_ms": median(samples), "p95_ms": samples[p95_index]}


def benchmark(archive, warmup_rounds, rounds):
    archive_bytes = archive.read_bytes()
    reference = json.loads(archive_bytes)
    snapshots = [run["snapshot"] for run in reference["runs"]]
    if (reference.get("suite") != "held-out-v1" or reference["graph"] != GRAPH
            or not snapshots or any(snapshot.get("source") != "simulated" for snapshot in snapshots)):
        raise ValueError("Expected a held-out-v1 simulation archive matching the current graph")

    with tempfile.TemporaryDirectory(prefix="gakuna-latency-") as work:
        # Set the database before application import so the normal database stays untouched.
        os.environ["GAKUNA_DATABASE_PATH"] = str(Path(work) / "latency.db")
        with redirect_stdout(sys.stderr):
            from GAKUNA_SERVER_V3 import app

        client = app.test_client()

        def endpoint(snapshot):
            response = client.post("/api/prototype/simulated-routes", json=snapshot)
            if response.status_code != 200:
                raise RuntimeError(f"Simulation endpoint returned HTTP {response.status_code}")
            return response

        for run in reference["runs"]:
            snapshot = run["snapshot"]
            if calculate_routes(snapshot) != run["routing_result"] or endpoint(snapshot).get_json() != run["routing_result"]:
                raise ValueError(f"Routing result changed for {run['id']}")

        timings = {
            "routing_function": measure(calculate_routes, snapshots, warmup_rounds, rounds),
            "flask_test_client": measure(endpoint, snapshots, warmup_rounds, rounds),
        }

    return {
        "format": "gakuna-simulation-latency-v1",
        "archive_sha256": hashlib.sha256(archive_bytes).hexdigest(),
        "graph_version": reference["graph_version"],
        "policy_versions": reference["policy_versions"],
        "cases": [run["id"] for run in reference["runs"]],
        "machine": {
            "os": platform.platform(),
            "processor": platform.processor(),
            "logical_cpus": os.cpu_count(),
            "python": platform.python_version(),
        },
        "warmup_rounds": warmup_rounds,
        "measurement_rounds": rounds,
        "timings": timings,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--warmup-rounds", type=int, default=20)
    parser.add_argument("--rounds", type=int, default=200)
    args = parser.parse_args()
    if args.warmup_rounds < 0 or args.rounds < 1:
        parser.error("Expected nonnegative warmup rounds and at least one timed round")
    print(json.dumps(benchmark(args.archive, args.warmup_rounds, args.rounds), indent=2))
