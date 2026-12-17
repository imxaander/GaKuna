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

## Watch the training scenarios

Open `Assets/Scenes/VisualTraining.unity`, or generate it from **GaKuna →
Create visual training scene**. The cutaway uses the dashboard's two floors,
hallway, rooms, left/middle/right stairs, and central ground-floor exit. Drag
to orbit, scroll to zoom, or isolate a floor from the sidebar. The view shows
observed segment states, temperature indicators, obstacle props, the blue
traveled path, and the current and previous episode decisions and rewards.
**Show synthetic truth props** reveals unobserved obstacles and staged fire
locations to the viewer only. Locations are schematic.

Press Play without a trainer to open the demo paused on the included PPO
smoke checkpoint. Choose a preset and start node, then use **Step** or
**Auto play**. Select **Heuristic** for the deterministic router or
**Manual** for buttons representing each available next hop and STOP.
**Restart scenario** restores the selected preset from its original start.
The six demo presets are separate from the random training bank.

To watch live PPO, start the trainer from the project folder, wait for it to
listen, and press Play with **VisualTraining** open. The demo controls yield
to the trainer while connected:

```powershell
mlagents-learn ppo.yaml --run-id gakuna-visual-v1 --seed 41209 --width 1280 --height 800 --time-scale 1
```

Use the Game view at a large aspect or maximize it. The faster standalone
workflow below builds the original graph-only scene.

See the [Unity test checklist](TEST_CHECKLIST.md) for routing parity,
visualization, demo actions, inference, and training checks.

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

The scene has no physical control or camera integration.

The first standalone smoke run used seed 41209, CPU training and time scale
30, with `max_steps` and `checkpoint_interval` set to 4096 and
`summary_freq` set to 1024 in a temporary config. It completed 4,096 steps
and exported an ONNX checkpoint. Mean training reward was −0.855 at the
final summary. Its [offline evaluation](Artifacts/smoke-evaluation.json)
reached the exit for 10 of 25 held-out starts and stopped on the other 15.

## Reproduce the policy comparison

From this directory, in the ML-Agents environment with NumPy and ONNX 1.15,
use a fresh run ID when repeating training.

```sh
mlagents-learn ppo.yaml --env Builds/GaKunaTraining.exe --no-graphics --run-id gakuna-graph-full-41209 --seed 41209 --time-scale 30 --base-port 5075
python test_evaluate_policy.py
python evaluate_policy.py results/gakuna-graph-full-41209/GaKunaGraphRouting.onnx Artifacts/ppo-held-out.json
```

The evaluator reads the frozen [held-out archive](../simulation-evaluation-held-out.json).
It checks the graph, reproduces the C# observation ordering and action mask,
and runs the deterministic ONNX output using the reference evaluator.
Each scenario starts independently at each of five nodes. A blocked transition,
repeated point, STOP action or exit ends the rollout. Ground truth affects
scoring and termination only. Each report includes SHA-256 hashes for the
archive and checkpoint, outcomes, path lengths and heat coverage.

The comparison measures a single seed on five fixed synthetic scenarios.
It does not establish policy reliability on new buildings, real hazards or
physical devices. The interactive demo retains its original smoke model.
