"""Diagnostic replays of known dashboard cases, separate from the comparison bank."""
import csv
import json
import zipfile
from evaluate_v4 import folder, policy, calculate_routes, propose, review
from generate_inputs import demo_cases


def audit():
    archive = folder.parents[1]/'GaKuna - Deterministic Validation v4 evidence.zip'
    with zipfile.ZipFile(archive) as z:
        cases = [json.loads(z.read(f'case-{i:02d}.json'))['graph'] for i in range(1,17)]
    inventory = json.loads((folder.parents[1]/'RPI_Server/sensor_inventory.json').read_bytes())
    snapshot = next(demo_cases())['snapshot']
    for node, readings in snapshot['nodes'].items():
        if not inventory[node]:
            del readings['thermal']
    diagnostics = [(str(i), graph, None) for i, graph in enumerate(cases, 1)]
    diagnostics.append(('installed-clear', calculate_routes(snapshot), None))
    diagnostics.extend([('clear-to-hot', cases[1], cases[0]), ('hot-to-clear', cases[0], cases[1]),
                        ('clear-to-two-closures', cases[6], cases[0])])
    with (folder/'v4-diagnostics.csv').open('w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['seed','case','previous','proposal','reference','states',
                         'matched_outcomes','exact_plan','excess_cost'])
        for seed in range(41209,41212):
            model = policy(folder/f'V4-{seed}.onnx')
            for name, graph, prior in diagnostics:
                history = None
                if prior:
                    history = review(prior, propose(model, prior, masked=True))['proposal']
                row = review(graph, propose(model, graph, history, masked=True))
                writer.writerow([seed,name,' '.join(history or []),' '.join(row['proposal']),
                                 ' '.join(row['reference']),' '.join(row['states']),row['accepted'],
                                 row['proposal'] == row['reference'],row['excess_cost']])


if __name__ == '__main__':
    audit()
