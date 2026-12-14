# GaKuna Unity routing simulation

This separate Unity project uses the Python prototype's graph and deterministic
route fixtures. All inputs, rewards, movement and sign decisions are simulated.

## Route checks and scene

1. From the repository root, run `python UnitySimulation/generate_inputs.py`
   to regenerate the bundled graph, 11 route fixtures, and 240 training scenarios.
2. Open `UnitySimulation/` in Unity 6000.3.7f1. Choose **GaKuna → Verify route
   fixtures and create training scene**. This checks status, point sequence,
   uncertain-edge count and integer cost for all 55 fixture routes before
   writing `Assets/Scenes/GraphTraining.unity`.
3. Press Play with the scene open to see the deterministic heuristic move the
   agent between graph points. The scene uses schematic positions.

## PPO training

With the matching ML-Agents Python trainer available, run from
`UnitySimulation/`, then press Play in the editor when the trainer waits for
the environment:

```powershell
mlagents-learn ppo.yaml --run-id gakuna-graph-v1 --seed 41209
```

For a standalone run, choose **GaKuna → Build Windows training player** and
pass `--env Builds/GaKunaTraining.exe --no-graphics` to the trainer command.

The agent observes one current-point indicator per graph point, normalized air
and thermal values with presence flags for each sensor, and clear, blocked
or unknown indicators for each edge. The action branch contains the graph
point indices and a final STOP action. Nonadjacent and reported blocked
connections are masked. Training only samples the separate seeded synthetic
bank. The evaluation archives are used for route fixtures, never as episodes.

The reward uses synthetic truth to penalize blocked choices, repeated points,
distance and heat. Reaching the exit earns a positive terminal reward. STOP
earns a positive reward when the synthetic truth has no route from the start,
and a penalty otherwise. Truth is absent from the observation vector.

An exported PPO model still needs evaluation on frozen scenarios against all
three Python policies. The scene has no physical control or camera integration.

The first standalone smoke run used seed 41209, CPU training and time scale
30, with `max_steps` and `checkpoint_interval` set to 4096 and
`summary_freq` set to 1024 in a temporary config. It completed 4,096 steps
and exported an ONNX checkpoint. Mean training reward was −0.855 at the
final summary. This run checked the training pipeline; policy quality remains
unevaluated.
