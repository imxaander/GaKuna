# V5 coordinated signage pilot

Unity ML-Agents trained three PPO policies for 20,000 steps each. The
dashboard and physical sign controls were unchanged. The results describe
agreement with an exhaustive sign planner in simulation. They do not
establish evacuation safety, physical response time or hazard detection.

## Reserved comparison

The generator reserved 100 two-frame scenarios before training. Fifty used
synthetic thermal and air readings at all nodes. Fifty used the installed
layout with DHT22 air readings at all nodes and thermal data only at Node 23.
The latter results are provisional. Each group included ten pairs each for
left heat, right heat, closures, uncertainty and combined conditions. The
second decision used the policy's actual first proposal. No reference
substitution occurred. All methods used the same observation availability,
including the provisional treatment in the installed-layout group.

| Method | Five exit/STOP outcomes matched | Exact five-sign plans | Exact heat transitions | Cycles | Dead ends |
|---|---:|---:|---:|---:|---:|
| V4 | 533/600 | 273/600 | 0/117 | 43 | 30 |
| V4 with V5 downstream mask | 563/600 | 310/600 | 0/117 | 0 | 0 |
| V5 | 600/600 | 559/600 | 97/117 | 0 | 0 |

The denominator of 600 represents 200 frames repeated across three seeds.
Cycles and dead ends are counts across 3,000 simulated starting positions.
Heat transitions count only the 39 heat-only pairs per seed for which the
reference changed. A match requires exact plans on both frames. The mask
alone eliminated observed cycles and dead ends in this sample. Its feasibility
check does not guarantee consistent choices across signs.

| Seed | Full exact / 100 | Provisional exact / 100 | Exact heat transitions / 39 |
|---|---:|---:|---:|
| 41209 | 97 | 95 | 39 |
| 41210 | 98 | 95 | 38 |
| 41211 | 87 | 87 | 20 |

Agreement on exit or STOP permits different directions and route costs.
V5 matched 93.2% of exact plans and 82.9% of heat transitions. Seed 41211
showed substantially lower thermal responsiveness. The evaluation bank
shares its generator with training. It tests new observations within that
distribution. It cannot establish generalization to other buildings.

## Training and evidence

The 480 training pairs used seed 563921. The reserved pairs used seed
785031. No encoded test frame occurred in training. The evaluator verifies
the reserved file hash. The three comparison JSON files include file hashes
and subgroup counts. The frame CSV files contain the actual and reference
actions, route outcomes and excess cost for matched outcomes.

The 84 observation values include scaled segment flags, heat estimates,
ground- and upper-floor heat differences and a provisional indicator.
Sixteen previous-action indicators complete the Unity input. A direction
requires at least one simple, observed continuation to the exit. STOP
remains available. The reward adds 0.2 per reference action matched and
0.3 for a complete match, subtracts 0.3 per invalid path, and deducts 0.01
per changed sign on the second frame. The reference shapes training.
PPO does not receive the optimal plan during inference.

## Separate regression checks

On the older 40 scenarios, V5 matched outcomes in 120/120 repeated frames
and directions in 111/120. The 16 known validation cases appear separately
in v5-diagnostics.csv. In the installed clear-building simulation, strict
processing retained five STOP states. Provisional processing produced five
connected exit paths for all three seeds. Only two seeds matched the
installed-layout change to left-side heat.

The fallback accepts fresh air-only data only at intentionally unequipped
nodes. Missing or stale expected readings remain uncertain. The middle
landing still lacks a heat estimate. The fallback cannot replace physical
thermal sensing. Further evaluation should vary heat gradually, include
sensor faults and repeat training across more seeds before model selection.
