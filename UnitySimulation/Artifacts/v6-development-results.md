# GaKuna PPO V6 development results

Three Unity ML-Agents PPO runs used the same 640 training pairs with seeds 41209, 41210 and 41211. The configured limit was 20,000 steps. ML-Agents 1.1.0 with PyTorch 2.1.2+cpu recorded the final checkpoint at 20,002 steps for each run. The exported ONNX files passed structural checks and deterministic inference on 28 development frames. Evaluation used raw masked actions without plan substitution. The operational bank was reserved for final scoring.

## Closure after one movement

The 14 closure drills each used five starts. Closing the only exit disconnected five starts. The completion denominator was 65 reachable starts. The blocked-attempt count covered all 70 starts. A detour was required when a closure affected the remaining original route of a reachable start. Different first decisions produced different detour denominators.

| Version and seed | Completed | Detours completed | Blocked attempts | Repeated points | Median local update (ms) |
|---|---:|---:|---:|---:|---:|
| V5 41209 | 59/65 | 4/10 | 6 | 2 | 2.44 |
| V5 41210 | 59/65 | 4/10 | 6 | 2 | 2.60 |
| V5 41211 | 59/65 | 4/10 | 6 | 2 | 2.86 |
| V6 41209 | 57/65 | 0/8 | 9 | 2 | 3.97 |
| V6 41210 | 57/65 | 0/8 | 9 | 2 | 4.22 |
| V6 41211 | 62/65 | 9/12 | 4 | 1 | 5.25 |

Mean completion across seeds was 90.3% for V6 and 90.8% for V5. Repeated seeds shared the same scenarios. The highest V6 result of 95.4% was selected on development data. It cannot establish general effectiveness. Two of its four blocked attempts followed closure of the only exit. The other two occurred after leaving Node 23 toward the right stairs. The remaining reachable failure involved a repeated point on a route from Node 23. Local update time covered preprocessing and inference and excluded network and device latency.

## Paired observations

The 100 existing V5 pairs contained 50 pairs per layout, two frames per pair and five starts per frame. Each frame was scored independently for path availability with previous actions supplied on the second frame. Exit paths increased from 436 to 458 of 500 starts for the installed layout and from 436 to 464 for the full layout across all seeds. The respective reference planners achieved the same counts. Changes in preprocessing and masking contributed to this difference. The counts are distinct from dynamic trajectory completion.

| Installed layout | Mean modeled seconds | Mean normalized heat × seconds | Changed plans on heat pairs with a changed reference |
|---|---:|---:|---:|
| V5 41209 | 28.15 | 6.125 | 19/19 |
| V5 41210 | 28.15 | 6.124 | 19/19 |
| V5 41211 | 27.66 | 6.361 | 12/19 |
| V6 41209 | 23.89 | 6.348 | 0/18 |
| V6 41210 | 23.89 | 6.348 | 0/18 |
| V6 41211 | 26.72 | 6.856 | 18/18 |

Travel time and heat were averaged over 436 starts per seed with an exit from both methods. Heat exposure summed edge duration multiplied by the shared current-frame normalized heat score. Time used the approximate 14-second Node 11 reference. These proxies have no physical exposure calibration. V6 41211 changed plans on all 18 relevant installed heat pairs, but neither it nor the other V6 seeds matched both reference plans on any of those pairs. Exact agreement requires all five signs in both frames. A different plan alone does not demonstrate unsafe guidance.

The V6 checkpoints remained experimental. All three had higher mean heat exposure than their matching V5 runs. The variation across seeds and remaining blocked attempts warrant further study before deployment.

## Reproduction

From UnitySimulation, run `python generate_v6.py` followed by `python evaluate_v6.py 41209 41210 41211` in the ML-Agents environment. The evaluator checks V5 replay counts and writes per-seed hashes, totals and trajectory records. The training curve contains the 512-step reward summaries from the original runs. Reward is an optimization signal and has no direct conversion to completion percentage.
