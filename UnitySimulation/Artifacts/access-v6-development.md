# Dynamic passage development drill

The development runner used the installed sensor profile and generated 14 scenarios, one per graph edge. Each scenario established clear passages explicitly and then reported a single blockage after the first movement. Each of five starting nodes was evaluated separately. The 200-case operational bank remained reserved. The deterministic V6 reference used experimental preprocessing. Only the existing GaKuna PPO V5 weights were evaluated.

| Measure | GaKuna PPO V5 | Deterministic V6 reference |
|---|---:|---:|
| Completed trajectories among reachable starts | 59/65 (90.8%) | 57/65 (87.7%) |
| Attempts to traverse a closed edge, all starts | 6/70 | 9/70 |
| Successful detours among affected reachable starts | 4/10 | 0/8 |
| STOP on reachable starts | 0/65 | 0/65 |
| Repeated points after closure | 2/70 | 2/70 |
| Median local decision time, 14 updates | 2.68 ms | 3.50 ms |

Reachability was computed independently from the graph. Closing the only exit disconnected five starts. Completion required arrival at the exit without a blocked attempt or a repeated point after the change. A detour was required when a reachable start had an initial exit route whose remaining edges included the new closure. The two methods had different initial routes and consequently different detour denominators.

The simulator applied updated directions at the next sign. An evacuee already between signs continued along the previous instruction. The simulator recorded the attempted move and terminated the trajectory at a closed edge. No additional warning device or independent human avoidance behavior was assumed. The cycle criterion also counted retracing a landing after a reversal as a repeated point. This distinction matters when interpreting the two repeated-point failures.

Of the six blocked attempts for V5, four occurred on reachable stair routes and two followed closure of the only exit. Three further disconnected starts stopped after moving. The four successful detours began at Node 22 and used an updated instruction at Node 23. These results characterize a narrow synthetic drill with immediate observations. They cannot establish overall effectiveness or physical safety.

The timer covered local preprocessing and the updated sign decision once per scenario. It excluded network delay, device response, observer reaction, and walking time. From UnitySimulation, running `python access_v6.py` regenerates access-v6-trials.csv and access-v6-timing.csv in the ML-Agents environment. Timing varies by run.
