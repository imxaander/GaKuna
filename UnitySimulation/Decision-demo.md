# GaKuna PPO V6.1 decision demonstration

## Set up the two views

1. In the dashboard, open **Simulation** with hardware control off. Enable the simulated route overlay if needed. Select **D1 · Heat on the left**. The preset loads the installed sensor layout, PPO V6.1 and Node 22.
2. Open **Assets/Scenes/VisualTraining.unity** and press **Play** without a trainer, or launch **Builds/SignDemo/GaKunaSigns.exe** on Windows. The view opens on **Decisions** with D1 at **After +5 s**. Select the same D number in both views.
3. For each case, select **Before** and then **After +5 s**. Compare the PPO row with the displayed signs in Unity. Select the same starting node in both views to compare the route. The blue trail in Unity shows the route from that start. Each view advances independently.

All four paired cases start with active guidance, all passages clear, air at 29 °C at every node and a surface reading of 30 °C at Node 23 only. The five-second interval is simulated. It does not measure the time required to calculate a decision.

## What to show

| Observation | 11 | 12 | 21 | 22 | 23 | Route from Node 22 |
|---|---|---|---|---|---|---|
| Before each case | LEFT | RIGHT | LEFT | DOWN | RIGHT | Middle stairs to the hall and exit |
| D1 · Heat on the left | LEFT | RIGHT | LEFT | LEFT | LEFT | Node 23, right stairs, Node 12, exit |
| D2 · Middle stairs blocked | LEFT | RIGHT | RIGHT | LEFT | LEFT | Node 23, right stairs, Node 12, exit |
| D3 · Blockage and heat | LEFT | RIGHT | RIGHT | RIGHT | RIGHT | Node 21, left stairs, Node 11, exit |
| D4 · Exit cut off | STOP | STOP | STOP | STOP | STOP | Guidance withheld at all starts |

**D1 — Heat alone.** The air temperature at Nodes 11 and 21 rises to 45 °C. All links remain open. Node 22 changes from DOWN to LEFT. Node 23 changes to LEFT to continue the route toward the right staircase.

**D2 — Access alone.** Debris closes the middle stairs at baseline temperatures. Switch the starting point to Node 21. Its direction differs from D1, even though the two cases give Node 22 the same instruction. The five signs coordinate routes from multiple locations.

**D3 — The same obstruction with a hotter alternative.** Compare D2 and D3 directly. Both have a closed middle staircase. D3 adds 45 °C air at Nodes 12 and 23 and an 80 °C surface reading at Node 23. Node 22 changes from LEFT toward Node 23 to RIGHT toward Node 21. This is the clearest demonstration of a changed decision while access stays constant.

**D4 — No connected path.** A blockage between the ground-floor hall and the only exit leaves no accessible route. The action mask excludes directions without a clear continuation. STOP remains available at all five signs.

LEFT and RIGHT refer to a person facing each sign. DOWN represents the middle stair action in simulation. Node 22 lacks a dedicated physical arrow for this action. STOP means that the model withheld a direction.

## Six single-frame demos

Select **Six demos** in Unity. In dashboard Simulation, load the matching Unity preset with PPO V6.1, all five simulated thermal sensors and no previous sign state. Choose the same starting node in both views. The legacy graph demos use a separate policy.

| Demo | 11 | 12 | 21 | 22 | 23 |
|---|---|---|---|---|---|
| 1 | LEFT | RIGHT | LEFT | DOWN | RIGHT |
| 2 | LEFT | RIGHT | LEFT | LEFT | LEFT |
| 3 | LEFT | RIGHT | LEFT | DOWN | RIGHT |
| 4 | LEFT | RIGHT | LEFT | DOWN | RIGHT |
| 5 | LEFT | RIGHT | RIGHT | RIGHT | STOP |
| 6 | STOP | STOP | STOP | STOP | STOP |

The boards show directions relative to the sign. The white arrows follow the route on screen. Amber indicates a provisional route and green indicates a confirmed route. The red X at Node 22 with **DOWN** represents the dashboard lamp state for the middle stairs. Read the command label to distinguish it from **STOP**, which withholds guidance.

## What the comparison establishes

Both views use seed 41209. The dashboard computes features from the raw snapshots. Unity uses the same exported 279 features and 16 action-mask entries per observation and builds the 16 previous-action inputs locally. Unity runs the deterministic branch extracted from the same ONNX checkpoint and traces the selected directions independently. The preset file contains no predicted actions.

The four paired scenarios and six single-frame demos produced 14 frames. Across five nodes per frame, all 70 comparisons matched the dashboard policy for sign command, route outcome and path. The four initial frames repeat one baseline. This demonstrates agreement on these inputs. It does not establish that every possible input matches, that the views have identical graphics, or that physical signs were activated. These demonstration cases are separate from the reserved thesis evaluation.

[Unity inference output](Artifacts/decision-unity.json) · [Shared preset inputs](Assets/Resources/DecisionCases.json) · [Source checkpoint](Artifacts/V61-41209.onnx)

To repeat the check, use **GaKuna → Verify V6.1 decision presets** in Unity. From the UnitySimulation directory in the ML-Agents environment, run `python -m unittest test_decision_presets`. The browser test in `RPI_Server/tests/browser_dashboard.py` also checks the actual map response against the Unity export. Regenerate the Unity input and model assets with `python decision_presets.py` only when rebuilding the demonstration.
