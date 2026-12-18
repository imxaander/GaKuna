# GaKuna PPO V6.1 final simulation results

## Findings

The GaKuna PPO V6.1 pipeline completed 670 of 674 reachable emergency starts (99.41%) in the installed sensor simulation. The V5 baseline completed 620 (91.99%). The absolute difference was 7.42 percentage points. The 90% criterion required 607 completions. The 200-case evaluation bank was frozen before training. Seeds 41209, 41210 and 41211 were evaluated separately. Seed 41209 was designated for the primary comparison before final scoring because it matched the installed V5 checkpoint seed.

| Installed profile, primary seed | Cases | Total starts | Reachable | V6.1 exits | Completion |
|---|---:|---:|---:|---:|---:|
| Fire | 40 | 200 | 200 | 200 | 100% |
| Earthquake-related debris | 40 | 200 | 172 | 172 | 100% |
| Combined heat and debris | 40 | 200 | 163 | 163 | 100% |
| Changing conditions | 30 | 150 | 139 | 135 | 97.12% |
| Primary emergency total | 150 | 750 | 674 | 670 | 99.41% |
| Separate degraded-observation challenge | 30 | 150 | 127 | 96 | 75.59% |

The remaining 20 cases used normal standby. All 100 starts remained OFF through an activation rule external to PPO. The normal and degraded cases were excluded from the primary rate under the frozen protocol. Both sensor layouts and all three V6.1 seeds yielded the same aggregate primary and degraded completion counts. Repeated runs shared cases, and each case shared observations among five starts. They do not constitute independent replications of the building conditions.

## Failure analysis

The primary V6.1 run attempted a blocked edge on 9 of 750 emergency starts (1.20%), compared with 14 of 750 (1.87%) for V5. Of the nine V6.1 attempts, three had another reachable route and six involved disconnection. One other reachable start stopped after movement. Among 76 disconnected starts, 65 stopped immediately and five stopped after movement in addition to the six blocked attempts. The 31 uncompleted reachable starts in the degraded challenge received an initial STOP.

| Reachable failure | Start | Observed outcome |
|---|---|---|
| G145 | 22 | Blocked middle stair crossing |
| G154 | 22 | Blocked passage from the middle landing toward the hall |
| G164 | 23 | Stopped at Node 22 after movement |
| G167 | 22 | Blocked passage from the middle landing toward the hall |

The simulator updated plans after one movement and applied new directions at the next signed point. An evacuee already on an unsigned leg continued along the original instruction. The middle staircase appeared in 242 of 670 completed emergency trajectories for the installed profile and seed 41209. Node 22 lacks a dedicated arrow for the simulated DOWN action. The physical prototype uses a shared indicator and an audio cue where configured. An estimated thermal field also contributes to simulated route eligibility. These differences preclude interpreting completion as a physical guidance or human evacuation success rate. No device outputs were tested in this experiment.

## Training and development comparison

The final tuning round retained Unity ML-Agents PPO and the five sign branches. Each run used 800 paired episodes and a 20,000-step limit. ML-Agents recorded the final checkpoint at step 20,002. Fourteen constant duration inputs were replaced with eleven relative path-cost features and three heat contrasts. Timing remained in the path calculations. For each clear path, the cost summed the estimated duration of each edge multiplied by projected heat plus 0.05 times the uncertainty penalty plus 0.03. The model received per-direction relative costs based on simple continuations. The training target prioritized valid joint plans, then exit count, then the sum of path costs and a penalty of 1.6 for each additional edge before the next sign or exit. PPO received action agreement and joint-match rewards, with deductions for invalid paths, lost exits and excess cost. The second decision retained the V6 detour reward. The deterministic target was used for training. The final scorer used raw masked model outputs without substituting the target plan.

Across the separate 14 development closures, each V6.1 seed completed 63 of 65 reachable starts and 6 of 8 required detours. Five blocked attempts occurred among 70 starts. In the 436 matched installed-layout exits for seed 41209, mean modeled exposure declined from 6.125 to 5.637 normalized heat-seconds and mean estimated travel time declined from 28.15 to 26.92 seconds compared with V5. The timing scale used the approximate 14-second Node 11 observation. The exposure index has no physiological calibration. The V6.1 pipeline changed thermal coverage, observations and training rewards relative to V5. The difference cannot be attributed solely to PPO training.

## Evidence and reproducibility

The training curves are in v61-training-curve.csv. The v61 seed comparison files contain development results and checkpoint hashes. The final CSV files contain 2,000 rows each, covering both layouts, 200 cases and five starts. The final JSON files record model and bank hashes, aggregate counts and per-category outcomes. The archive is now scored. Subsequent tuning against these results would require a new independent evaluation bank for confirmatory claims.

The V6.1 ONNX checkpoints require the encode61 feature order despite sharing the V6 tensor dimensions. The dashboard and physical control pipeline retained V5. From UnitySimulation, the archived checkpoints can be replayed with `python score_final.py`. The development comparison uses `python generate_v61.py` and `python evaluate_v6.py --v61 41209 41210 41211`. The original bank and model files should remain fixed for reproduction.
