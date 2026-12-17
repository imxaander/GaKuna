"""Offline interpolation sensitivity. No change to live settings."""
from pathlib import Path
from unittest.mock import patch
import sys
import json
import csv
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'RPI_Server'))
import routing
from sign_plans import optimize, verify, PLANS
from generate_v3b import observed

folder = Path(__file__).resolve().parent/'Artifacts'
original = routing._point_heat
with (folder/'thermal-radius.csv').open('w', newline='') as f:
    writer = csv.writer(f)
    writer.writerow(['case','radius','landing_score','partial','contributors','reference_exits','node22'])
    cases = json.loads((folder/'v3-test.json').read_bytes())
    baseline = json.loads((folder.parent.parent/'simulation-evaluation.json').read_bytes())['runs'][0]
    for index, case in enumerate([baseline]+cases, -1):
        for radius in [6,7]:
            with patch.object(routing,'_point_heat',lambda p,n: original(p,n,radius)):
                result = routing.calculate_routes(case['snapshot'])
            landing = result['point_heat']['floor1_mid_stairs']
            best = optimize(result)
            writer.writerow([index,radius,landing['score'],landing['partial'],' '.join(landing['contributors']),
                             verify(result,best)[0].count('exit'),PLANS[best][3]])

# Synthetic information ablation. Truth is available only in offline fixtures.
with (folder/'observation-sensitivity.csv').open('w', newline='') as f:
    writer = csv.writer(f)
    writer.writerow(['case','fresh_readings','known_segments','reference_exits'])
    for index, case in enumerate(cases):
        full = observed(case)
        for fresh, known in [(False,False),(True,False),(False,True),(True,True)]:
            snapshot = dict(case['snapshot'])
            if fresh:
                snapshot['nodes'] = full['nodes']
            if known:
                snapshot['segments'] = full['segments']
            result = routing.calculate_routes(snapshot)
            writer.writerow([index,fresh,known,verify(result,optimize(result))[0].count('exit')])
