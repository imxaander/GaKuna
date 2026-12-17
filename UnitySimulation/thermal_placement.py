"""Offline sensor-availability audit. No device access and no minted thermal observations."""
import csv
import json
import sys
from itertools import combinations
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'RPI_Server'))
from routing import calculate_routes
from sign_plans import NODES, optimize, verify, ambient_comparison


def omit_thermal(snapshot, installed):
    nodes = {n: {k: v for k, v in readings.items() if k != 'thermal' or n in installed}
             for n, readings in snapshot['nodes'].items()}
    return dict(snapshot, nodes=nodes)


if __name__ == '__main__':
    base = json.loads((ROOT/'simulation-evaluation.json').read_bytes())['runs'][0]['snapshot']
    inventory = json.loads((ROOT/'RPI_Server/sensor_inventory.json').read_bytes())
    with (ROOT/'UnitySimulation/Artifacts/thermal-placement.csv').open('w', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['thermal_count','equipped','inventory_compatible','air_only','provisional_starts',
                         'strict_supported_starts','withheld'])
        for count in range(6):
            for installed in combinations(NODES, count):
                state = omit_thermal(base, installed)
                result = calculate_routes(state)
                strict = verify(result, optimize(result))[0]
                compatible = all(value is None or (node in installed) == value for node, value in inventory.items())
                writer.writerow([count, ' '.join(installed), compatible,
                                 sum(x['source']=='air_only' for x in result['nodes'].values()),
                                 sum(x['status']=='provisional' for x in result['routes'].values()),
                                 strict.count('exit'), strict.count('stop')])
    installed = [n for n in NODES if inventory[n]]
    folder = ROOT/'UnitySimulation/Artifacts'
    with (folder/'node23-fallback.csv').open('w', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['suite','case','strict_starts','provisional_starts','ambient_nodes'])
        for suite in ('baseline','v3','v3b'):
            cases = [dict(snapshot=base)] if suite == 'baseline' else json.loads((folder/f'{suite}-test.json').read_bytes())
            for i, case in enumerate(cases):
                result = calculate_routes(omit_thermal(case['snapshot'], installed))
                strict = verify(result, optimize(result))[0].count('exit')
                alt = ambient_comparison(result, inventory)
                writer.writerow([suite,i,strict,alt['candidate_starts'] if alt else strict,
                                 ' '.join(alt['ambient_nodes']) if alt else ''])
