# GaKuna | PPO comparison

The same 40 synthetic conditions each supplied five starts. The exit was reachable in 188 of the 200 starts. A correct STOP means the simulated exit was unreachable. A premature STOP includes a policy that entered a dead end while another path existed from its starting point.

| Policy | Exit | Loop | Blocked attempt | Correct STOP | Premature STOP |
|---|---:|---:|---:|---:|---:|
| Fixed signs | 150 | 0 | 50 | 0 | 0 |
| Shortest path | 184 | 0 | 10 | 6 | 0 |
| Hazard-aware | 182 | 0 | 12 | 6 | 0 |
| PPO V1 | 163 | 19 | 7 | 2 | 9 |
| V1 with repeat mask only | 163 | 0 | 7 | 9 | 21 |
| PPO V2 seed 41209 | 172 | 0 | 7 | 9 | 12 |
| PPO V2 seed 41210 | 172 | 0 | 7 | 9 | 12 |
| PPO V2 seed 41211 | 172 | 0 | 7 | 9 | 12 |

## Matched comparison with V1

Gains and losses count changes in exit completion at the same start in the same case. Mean differences use V2 minus V1. Length uses schematic units and includes only pairs where both policies reached the exit. The heat proxy integrates reported heat over distance and includes only fully covered successful pairs.

| Seed | Gains | Losses | Both exited | Mean length difference | Heat pairs | Mean heat difference |
|---|---:|---:|---:|---:|---:|---:|
| 41209 | 9 | 0 | 163 | 0.000 | 71 | 0.000 |
| 41210 | 9 | 0 | 163 | 0.000 | 71 | 0.000 |
| 41211 | 9 | 0 | 163 | 0.000 | 71 | 0.000 |

## Regression check

These five previously inspected scenarios contributed 25 starts. They are reported separately because the V1 failures informed V2 development.

| Policy | Exit | Loop | Blocked attempt | STOP |
|---|---:|---:|---:|---:|
| Fixed signs | 21 | 0 | 4 | 0 |
| Shortest path | 24 | 0 | 1 | 0 |
| Hazard-aware | 25 | 0 | 0 | 0 |
| PPO V1 | 19 | 6 | 0 | 0 |
| V1 with repeat mask only | 19 | 0 | 0 | 6 |
| PPO V2 seed 41209 | 19 | 0 | 0 | 6 |
| PPO V2 seed 41210 | 19 | 0 | 0 | 6 |
| PPO V2 seed 41211 | 19 | 0 | 0 | 6 |

## Synthetic heat update

For cases with a hotspot, one neighboring sensor changes to 45/80 °C after two moves. Only starts still awaiting a third decision count. A path change includes an early STOP. Both paths are scored against the same changing heat field. Mean heat difference is updated minus original, restricted to fully covered paired exits.

| Policy | Eligible | Path changed | Original exits | Updated exits | Covered pairs | Mean heat difference |
|---|---:|---:|---:|---:|---:|---:|
| PPO V1 | 86 | 0 | 73 | 73 | 1 | 0.000 |
| V1 with repeat mask only | 86 | 0 | 73 | 73 | 1 | 0.000 |
| PPO V2 seed 41209 | 93 | 0 | 78 | 78 | 3 | 0.000 |
| PPO V2 seed 41210 | 93 | 0 | 78 | 78 | 3 | 0.000 |
| PPO V2 seed 41211 | 93 | 0 | 78 | 78 | 3 | 0.000 |

## Interpretation limits

The dashboard checkpoint uses seed 41209, chosen before the final evaluation to match V1. The mask prevents revisits by construction. V1 with the same mask helps separate that effect from the combined changes to training and observations. Only V2 has three training seeds. Treat comparisons as descriptive and account for the five correlated starts per scenario. The primary tests hold each snapshot fixed. They do not measure evacuation time, dynamic fire response, or physical safety.

Two links at the lower middle landing are outside the heat interpolation range. Both training versions apply only the length penalty on these links when heat is unavailable. This may favor the middle stairs. Neither version establishes that unobserved heat is low. Heat comparisons exclude incomplete paths.
