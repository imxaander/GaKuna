"""Supervised V5 decisions for a single server-owned live snapshot."""
import json
import sqlite3
import time
from contextlib import closing


def load_model():
    # A separate session keeps dashboard inference independent of hardware.
    from ppo_policy import V5_MODEL, V5_SHA, load_policy
    return load_policy(V5_MODEL, V5_SHA)


def decide(model, estimate, unavailable, previous=None):
    from ppo_policy import V5_SHA
    from sign_v5 import predict
    from sign_plans import NODES, PLANS, optimize
    from sign_policy import review
    if (estimate.get("source") != "live" or estimate.get("provisional")
            or not estimate.get("valid_for_seconds", 0) > 0):
        raise ValueError("A current live estimate is required")
    # Never relax thermal completeness for physical output, even if the
    # installed inventory intentionally omits a thermal sensor.
    edges = {}
    for key, edge in estimate["edges"].items():
        closed = bool(unavailable.intersection(key.split("|")))
        uncertain = (edge["uncertain"] or edge["state"] != "clear"
                     or not edge["heat_complete"] or edge["heat"] is None)
        edges[key] = dict(edge, state="blocked" if closed else edge["state"],
                          uncertain=uncertain or closed)
    strict = dict(estimate, edges=edges, provisional=False)
    best = optimize(strict)
    before = time.perf_counter()
    try:
        candidate = predict(model, strict, previous)
    except Exception:
        candidate = None
    elapsed = (time.perf_counter() - before) * 1000
    check = review(strict, best if candidate is None else candidate, best)
    if candidate is None:
        reason = "Inference failed"
    elif not check["accepted"]:
        reason = "Exit or STOP mismatch"
    elif check["excess_cost"] != 0:
        reason = "Higher route cost"
    else:
        reason = None
    paths = check["reference_paths" if reason else "proposal_paths"]
    selected = best if reason else candidate
    routes = {n: {"points": paths[n], "status": "no_route" if a == "STOP" else "prototype"}
              for n, a in zip(NODES, PLANS[selected])}
    audit = dict(timestamp=estimate["timestamp"], sha256=V5_SHA, inference_ms=elapsed,
                 unknown_segments=sorted(k for k,e in estimate["edges"].items() if e["state"] == "unknown"),
                 incomplete_heat=sorted(k for k,e in estimate["edges"].items() if not e["heat_complete"]),
                 blocked_segments=sorted(k for k,e in estimate["edges"].items() if e["state"] == "blocked"),
                 previous=previous, excluded=sorted(unavailable), nodes=NODES,
                 proposal=None if candidate is None else PLANS[candidate],
                 reference=PLANS[best], selected=PLANS[selected], fallback=reason,
                 source="Reference fallback" if reason else "Verified V5",
                 paths=paths)
    return dict(estimate, routes=routes), audit


def record(path, event):
    # No waiting for a busy database on the heartbeat thread.
    with closing(sqlite3.connect(path, timeout=0)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS v5_cycles (id INTEGER PRIMARY KEY, event TEXT NOT NULL)")
        key = db.execute("INSERT INTO v5_cycles(event) VALUES (?)",
                         (json.dumps(event, allow_nan=False),)).lastrowid
        db.execute("DELETE FROM v5_cycles WHERE id <= ?", (key - 10000,))


def history(path):
    with closing(sqlite3.connect(path)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='v5_cycles'").fetchone():
            return []
        return [json.loads(row[0]) for row in db.execute("SELECT event FROM v5_cycles ORDER BY id")]
