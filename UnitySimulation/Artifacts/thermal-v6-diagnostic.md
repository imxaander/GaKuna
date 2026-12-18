# GaKuna thermal preprocessing experiment

The deterministic joint sign planner evaluated 40 archived synthetic snapshots with five starts each. The archive labelled 188 starts reachable and 12 unreachable. The planner maximized the number of exit paths before minimizing cost. A completed path reached the exit without traversing a ground-truth blockage. Route availability was the number of completed paths from reachable starts divided by 188. These figures describe the reference planner under different input rules. They do not measure trained PPO performance, physical evacuation success or fire safety.

| Input rules | All five configured for thermal imaging | Thermal imaging at Node 23 only |
|---|---:|---:|
| Original preprocessing | 36 (19.1%) | 51 (27.1%) |
| Local sensor validity, radius 6 | 49 (26.1%) | 58 (30.9%) |
| Local sensor validity, radius 7.5 | 68 (36.2%) | 82 (43.6%) |
| Passage-only diagnostic ceiling | 103 (54.8%) | 103 (54.8%) |

The Node 23 profile removed thermal channels at the other four nodes. Both profiles preserved archived timestamps. Requiring five working thermal sensors increased the number of missing or stale required observations. The difference between columns cannot establish that fewer sensors improve real-world guidance.

Direct observations required a current DHT22 reading and a current MLX90640 reading where installed. Other points used same-floor weights proportional to 1 / max(0.25, distance)², normalized to sum to one. The 7.5 schematic-unit radius included the first-floor middle stair landing. An estimated endpoint added 0.25 to the cost multiplier, plus 0.25 times the ambient-only weight fraction at any endpoint. Edge cost equalled length × (1 + 3 × mean endpoint heat + mean endpoint penalty). These are experimental coefficients. Estimated values remained provisional.

For paired samples up to ten seconds apart, the thermal feature added 0.25 times the positive air temperature change per second capped at 1 °C/s, with the resulting score capped at one. The archive contained independent snapshots. The trend contribution was tested separately and had no effect on this comparison.

Under the installed profile at radius 7.5, 82 starts had an exit path and 21 further starts had a clear path with insufficient thermal data. For the remaining 85, even the path with the fewest unknown segments required one (56 starts), two (23) or three (6) additional confirmations. These counts used ground truth only after planning. No selected path crossed a labelled blockage. The passage-only diagnostic ignored thermal restrictions solely to quantify this limit.

A 90% target requires at least 170 of these 188 starts. Additional PPO training alone cannot reach that target under the recorded clear-passage constraints. The independent operational evaluation bank remained unused.

Running `python evaluate_thermal_v6.py` from UnitySimulation regenerates `thermal-v6-diagnostic.csv`. Case numbers follow archive order starting at one. Empty minimum counts denote unreachable starts. Each profile and method shares the same cases.
