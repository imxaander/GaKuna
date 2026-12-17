"""Display-only sign and sound mapping. No access to physical devices."""
import json
from pathlib import Path

from routing import EDGE_IDS, SENSOR_IDS


def load_sign_map(path):
    mapping = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(mapping, dict) or set(mapping).difference(SENSOR_IDS):
        raise ValueError("Expected a mapping of known sensor nodes to next hops")
    for node, destinations in mapping.items():
        if not isinstance(destinations, dict):
            raise ValueError(f"{node}: expected a next-hop map")
        for destination, entry in destinations.items():
            if "|".join(sorted((node, destination))) not in EDGE_IDS:
                raise ValueError(f"{node}: {destination} is not adjacent")
            if not isinstance(entry, dict) or set(entry) != {"arrow", "track"}:
                raise ValueError(f"{node}: each destination needs arrow and track")
            arrow, track = entry["arrow"], entry["track"]
            if (node, destination, arrow) == ("node_22", "floor2_mid_stairs", "CROSS"):
                if type(track) is not int or track != 4:
                    raise ValueError("The middle stair preview requires track 4 (Go down)")
                continue
            if arrow not in ("LEFT", "RIGHT") or type(track) is not int:
                raise ValueError(f"{node}: invalid arrow or sound track")
            if track not in (4, 5, 6, 1 if arrow == "LEFT" else 2):
                raise ValueError(f"{node}: invalid or conflicting directional track")
    return mapping
