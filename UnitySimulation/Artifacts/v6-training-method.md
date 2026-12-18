# GaKuna PPO V6 training design

The Unity ML-Agents behavior SignV6 uses the existing five sign branches (3, 3, 3, 4, 3). It selects one joint plan from 324 possibilities. The V6 player and training bank are separate from the dashboard checkpoint. No physical outputs are connected to the training scene.

## Observations and episodes

The development bank contains 640 two-decision episodes generated with seed 630451. The installed layout accounts for 480 episodes and the full layout for 160. The generator samples heat progression, new closures, combined changes, uncertain reports, reopening and stable conditions. A newly observed change occurs after one simulated graph movement. The sampling intervals of 2, 5 or 10 seconds govern sensor trends. They do not represent measured walking intervals.

The 295 inputs comprise 84 routing features, 28 suspected and expired indicators, 60 sensor features, 65 spatial estimates, 42 timing and change features, and 16 prior action indicators. The first observation has no previous actions. Neither future observations nor reward labels enter the input vector. The overlap check uses the current and previous observations for each held-out frame. It does not score the reserved scenarios.

## Time and exposure

The approximate Node 11 to exit time of 14 seconds sets one uniform scale. Each edge time equals 14 times its schematic length divided by the total schematic length of the Node 11–middle hall–exit route. Unmeasured travel times, including stair times, remain estimates. The graph contains no measured pedestrian speeds, crowd effects or stair delays.

Each edge uses the mean positive DHT22 slope at its two endpoints divided by the 20 °C normalization range. The input projects heat over the edge traversal time. The exposure calculation projects the trend to cumulative arrival time capped at ten seconds. The base thermal score already includes a rise penalty. Projected scores saturate at one. The resulting exposure is a synthetic ranking measure with no physiological interpretation.

## Rewards

For each exit path, T is the sum of edge times. E is the sum of each edge time multiplied by its projected heat plus uncertainty penalty, with both terms inside the multiplier.

    Exit reward = 1 − 0.22 min(1, E / 45) − 0.06 min(1, T / 90)

A STOP receives 0.35 when the reference withholds the route and −0.8 otherwise. A blocked or unverified direction receives −1.5. A cycle or dead end receives −1.2. Matching a reference action adds 0.06. The five sign rewards are averaged.

After the first move, a newly unavailable edge on the remaining original exit path triggers a detour check. The simulator completes the committed leg to the next sign before applying updated directions. Each affected start adds 0.16 for a valid exit or subtracts 0.16 otherwise. This penalty includes cases where no detour exists. With no affected starts, each changed sign costs 0.003. The coefficients are experimental. The existing mask excludes choices lacking any verified continuation. Independent branches can still produce incompatible joint plans.

## Reproduction

Build with the Unity menu item GaKuna → Build V6 sign training player. In the UnitySimulation folder, run `./train_v6.ps1 -Smoke -Seed 61409` with a fresh seed for a 1,024-step integration check. Omitting `-Smoke` selects the 20,000-step configuration. The training script writes a new checkpoint only for a full run. It checks the ONNX structure and deterministic masked output on 28 development frames. This check does not measure evacuation effectiveness.

The shared SignAgent script also supports older players. Legacy training scripts with source timestamp checks require a fresh legacy player build before retraining. The installed V5 dashboard checkpoint remains independent of those builds.
