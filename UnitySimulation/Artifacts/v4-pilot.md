# Unity ML-Agents PPO V4 pilot

Three 20,000-step runs used 480 two-frame training episodes. Each policy
was evaluated on the same 40 archived V3B scenarios and five starts per
scenario. No test observation matched a training observation. The bank had
already been used for development, so these results are diagnostic.
No reference plan was substituted during evaluation.

| Policy | Matching outcomes / 40 | Exact plans / 40 | Exit / 200 | STOP | Dead end | Blocked | Unverified |
|---|---:|---:|---:|---:|---:|---:|---:|
| V3B 41209 | 4 | 4 | 51 | 120 | 0 | 11 | 18 |
| V3B 41209 with local mask | 16 | 16 | 51 | 149 | 0 | 0 | 0 |
| V4 41209 | 38 | 36 | 118 | 81 | 1 | 0 | 0 |
| V4 41210 | 32 | 32 | 113 | 82 | 5 | 0 | 0 |
| V4 41211 | 36 | 35 | 113 | 85 | 2 | 0 | 0 |
| Exhaustive sign reference | 40 | 40 | 119 | 81 | 0 | 0 | 0 |

Matching outcomes require the same exit or STOP status at every sign.
Exact plans also require identical actions. Exit counts describe connected
model paths. They do not measure physical evacuation. A dead end occurs
when one sign directs a simulated occupant toward another sign displaying STOP.

The three V4 runs averaged 88.3% outcome agreement and 85.8% exact agreement.
These averages describe repeated runs on 40 scenarios. The local mask itself
excluded blocked and uncertain legs. V3B with the same mask gained no exits.
The V4 runs used reference-shaped rewards and adjusted PPO hyperparameters.

## Known-case checks

All three policies retained the clear-building plan after heating Nodes 11
and 21 in Case 02. The exhaustive reference instead redirected Node 21
toward Node 22. Exit agreement therefore conceals a thermal routing error.
The same result occurred when the previous clear-building actions were supplied.

With thermal readings removed at all nodes except Node 23, all three policies
returned five STOP actions in the clear-building simulation. The strict
reference did the same. Its complete-coverage requirement restricts the
installed configuration. This check used synthetic inputs.

The next training comparison should include paired heat changes at constant
accessibility, additional downstream closures, and a separately evaluated
ambient-only observation mode. A fresh evaluation bank should be reserved
before model selection. The current pilot does not establish deployment readiness.
