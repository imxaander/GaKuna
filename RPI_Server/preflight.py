"""Read-only preflight for the supervised five-node laptop experiment."""
import json
import math
import sys
from http.client import HTTPConnection

EXPECTED = ("node_11", "node_12", "node_21", "node_22", "node_23")


def get(path):
    conn = HTTPConnection("127.0.0.1", 8080, timeout=3)
    try:
        conn.request("GET", "/api/" + path)
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError(f"{path} returned HTTP {response.status}")
        return json.load(response)
    finally:
        conn.close()


def fresh(age):
    return type(age) in (int, float) and 0 <= age <= 5


def check(read=get):
    issues = []
    if read("hardware-control").get("enabled") is not False:
        return ["Hardware control is on or unconfirmed"]
    if read("system-power").get("enabled") is not True:
        return ["System power is off or unconfirmed"]
    rows = read("nodes")
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise ValueError("Invalid node response")
    nodes = {r.get("id"): r for r in rows}
    if len(nodes) != len(rows) or set(nodes) - set(EXPECTED):
        issues.append("Unexpected or duplicate node IDs")
    for name in EXPECTED:
        row = nodes.get(name)
        if not row or row.get("connected") is not True:
            issues.append(f"{name}: missing or disconnected")
            continue
        temp = row.get("temperature")
        checks = {
            "telemetry": fresh(row.get("last_seen_age_seconds")),
            "protocol 3": row.get("control_protocol") == 3,
            "system on": row.get("system_on") is True,
            "disarmed standby": row.get("reported_armed") is False and
                row.get("reported_sign") == ("OFF" if row.get("standby_capable") is True else "STOP"),
            "air temperature": type(temp) in (float, int) and math.isfinite(temp)
                               and fresh(row.get("temperature_age_seconds")),
            "sensor inventory": row.get("thermal_installed") is (name == "node_23"),
        }
        if name == "node_23":
            checks["thermal report"] = fresh(row.get("route_thermal_age_seconds"))
        failed = [key for key, ok in checks.items() if not ok]
        if failed:
            issues.append(name + ": check " + ", ".join(failed))
    if read("hardware-control").get("enabled") is not False:
        issues.append("Hardware state changed or unconfirmed")
    return issues


if __name__ == "__main__":
    try:
        problems = check()
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        sys.exit(f"Preflight unavailable. Check local dashboard on port 8080. {exc}")
    if problems:
        sys.exit("\n".join(problems))
    print("Five current node reports, disarmed standby (legacy STOP), hardware off. Physical outputs unverified.")
