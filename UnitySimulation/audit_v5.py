"""Known validation replays and installed-profile checks, outside the frozen bank."""
import csv
import json
import zipfile
from evaluate_v5 import folder, graph, policy, predict, review
from generate_v5 import INVENTORY


def cases():
    archive = folder.parents[1]/'GaKuna - Deterministic Validation v4 evidence.zip'
    with zipfile.ZipFile(archive) as z:
        records = [json.loads(z.read(f'case-{i:02d}.json')) for i in range(1,17)]
    for i,record in enumerate(records,1):
        yield str(i),dict(record['graph'],provisional=False),None
    installed = []
    for record in records[:2]:
        s = record['snapshot']
        for n,data in s['nodes'].items():
            if not INVENTORY[n]:
                data.pop('thermal',None)
        installed.append(graph(s,True))
    yield 'installed-clear-strict',graph(records[0]['snapshot'],False),None
    yield 'installed-clear',installed[0],None
    yield 'installed-to-hot',installed[1],installed[0]
    yield 'installed-to-clear',installed[0],installed[1]


def audit():
    with (folder/'v5-diagnostics.csv').open('w',newline='') as f:
        w = csv.writer(f)
        w.writerow(['seed','case','provisional','actions','reference','states','matched','exact'])
        for seed in range(41209,41212):
            model = policy(folder/f'V5-{seed}.onnx')
            for case, g, prior in cases():
                history = review(prior,predict(model,prior))['proposal'] if prior else None
                r = review(g,predict(model,g,history))
                w.writerow([seed,case,g['provisional'],' '.join(r['proposal']),' '.join(r['reference']),
                           ' '.join(r['states']),r['accepted'],r['proposal']==r['reference']])


if __name__ == '__main__':
    audit()
