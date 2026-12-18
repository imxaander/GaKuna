"""Single-traveler estimates for fixed simulated snapshots only."""
import json
import math
from pathlib import Path

from routing import EDGE_IDS, GRAPH, POINTS


def load_profile(path=Path(__file__).with_name("travel_profile.json")):
    profile = json.loads(Path(path).read_text(encoding="utf8"))
    if not isinstance(profile, dict) or profile.get("basis") not in ("illustrative", "field_inputs"):
        raise ValueError("Specify travel profile basis")
    lengths = profile.get("lengths_m")
    if not isinstance(lengths, dict) or set(lengths) != EDGE_IDS:
        raise ValueError("Provide the walking distance for every link")
    for value in [profile.get("hall_mps"), profile.get("stairs_mps"), *lengths.values()]:
        if type(value) not in (float, int) or not math.isfinite(value) or value <= 0:
            raise ValueError("Travel distances and speeds must be positive finite numbers")
    return profile


def estimate(points, edges, profile):
    """Unknown passage is conditional. Missing heat never counts as zero."""
    empty = dict(travel_s=None, exposure_score_s=None, heat_time_fraction=None,
                 travel_status="incomplete")
    if len(points) < 2 or points[-1] != GRAPH["exit"] or len(set(points)) != len(points):
        return empty
    total = covered = exposure = 0.0
    conditional = False
    for a, b in zip(points, points[1:]):
        key = "|".join(sorted((a, b)))
        edge = edges[key]
        if edge["state"] == "blocked":
            return empty
        conditional |= edge["state"] != "clear"
        stairs = POINTS[a]["floor"] != POINTS[b]["floor"]
        duration = profile["lengths_m"][key] / profile["stairs_mps" if stairs else "hall_mps"]
        total += duration
        if edge["heat"] is not None and edge["heat_complete"]:
            covered += duration
            exposure += duration * edge["heat"]
    return dict(travel_s=total, exposure_score_s=exposure if covered == total else None,
                heat_time_fraction=covered / total,
                travel_status="conditional" if conditional else "modeled")
