"""Score archived static Unity trials without rerunning or changing the policies."""
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "RPI_Server"))
from travel import estimate, load_profile

ART = ROOT / "UnitySimulation" / "Artifacts"


def score():
    profile = load_profile()
    cases = json.loads((ART / "v2-test.json").read_bytes())
    rows = []
    with (ART / "v2-outcomes.csv").open(newline="") as source:
        for row in csv.DictReader(source):
            case = cases[int(row["case"])]
            edges = {key: dict(state="blocked" if key in case["truth_blocked_edges"] else "clear",
                               heat=value, heat_complete=value is not None)
                     for key, value in case["truth_heat"].items()}
            result = estimate(row["points"].split(" > ") if row["outcome"] == "exit" else [],
                              edges, profile)
            if (result["travel_s"] is not None) != (row["outcome"] == "exit"):
                raise ValueError("Archived path and truth disagree")
            rows.append(dict(case=row["case"], start=row["start"], policy=row["policy"],
                             outcome=row["outcome"], basis=profile["basis"], **result))
    with (ART / "v2-travel.csv").open("w", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    (ART / "v2-travel-profile.json").write_text(json.dumps(profile, indent=2) + "\n")
    print(len(rows), "rows using", profile["basis"], "inputs")


if __name__ == "__main__":
    score()
