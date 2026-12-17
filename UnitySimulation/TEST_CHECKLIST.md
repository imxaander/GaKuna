# Unity simulation test checklist

Use Unity 6000.3.7f1 and ML-Agents 4.0.2. Open the UnitySimulation project.
All hazards, actions and rewards in this checklist are simulated.

| ID | Check | Expected result |
| --- | --- | --- |
| U01 | Run `python UnitySimulation/generate_inputs.py` twice from the repository root. | Identical graph, 11 route fixtures, 240 training cases and six demo presets on both runs. |
| U02 | Run **GaKuna → Verify route fixtures and create training scene**. | All 55 start-node routes match Python by status, ordered points, uncertainty count and integer cost. |
| U03 | Run **GaKuna → Create visual training scene**. | Two floors, three stair flights, one ground exit and five sensor positions. Re-running preserves the existing scene. |
| U04 | Rotate, zoom, reset, and switch between both floors and either floor alone. | Labels, edges, obstacle props and traveler respect the floor filter. Reset restores the default camera. |
| U05 | Cycle all demo presets, change the start node, and restart. | The selected scenario and start remain fixed. The trail clears, and the episode waits for an action. |
| U06 | In **PPO smoke**, press **Step**, then try **Auto play**, **Pause**, and **Restart scenario**. | The bundled ONNX supplies the decisions. Step requests one decision, autoplay stops on a terminal episode, and pause holds the state. |
| U07 | Switch to **Heuristic**, then **Manual** on each start. | Heuristic uses the deterministic router. Manual lists adjacent next hops plus STOP, omitting reported blocks. A click requests one decision. |
| U08 | Use **Reported left stair obstacle**, start at Node 21 and walk to the upper landing manually. | The obstacle is visible and the inter-floor connection is unavailable. |
| U09 | Use **Unobserved right stair obstacle**, start at Node 23 and go through the right stairs manually. Toggle synthetic truth. | The segment is observed as unknown and remains selectable. The truth toggle reveals a magenta prop. Attempting to cross incurs the blocked-segment penalty. |
| U10 | Use **Middle stair obstacle and hot right hallway**. | Node 23 shows warm air and missing thermal data. The truth overlay shows the staged fire prop at Node 23 without changing the observed inputs. |
| U11 | Choose STOP on **Exit approach blocked**, then on **Clear building**. | STOP earns +1 when the exit is unreachable in truth and −1 when a route is available. |
| U12 | On the clear preset, reach the exit. Restart and deliberately revisit a point. | Exit earns +1 minus accumulated travel cost. A repeat ends with a loop penalty. The previous outcome and return stay visible. |
| U13 | Connect an external trainer and enter Play Mode in VisualTraining. | The HUD identifies training mode and still updates. Demo controls disappear and the trainer uses the seeded training bank. |
| U14 | Build the graph-only player and run the PPO smoke configuration. | Unity exposes 75 observations and one 14-action branch, runs 4,096 steps and exports an ONNX checkpoint. |
| U15 | Evaluate the fully trained checkpoint on frozen scenarios against the three Python policies. | Record completion, blocked choices, loops, route length and heat proxy separately from smoke results. |

The bundled smoke checkpoint is for checking inference and controls. The six
demo presets do not establish policy quality on held-out cases.

## Verification recorded

- The four generated JSON assets reproduced byte for byte. Training cases
  retained the same observations and scoring inputs after adding viewer-only
  hotspot labels.
- The shared C# router passed all 55 parity checks. The original standalone
  player completed the 4,096-step trainer smoke run.
- The visual demo passed a Unity Play Mode check for paused ONNX inference,
  manual next hops, hidden-obstacle failure, STOP on a blocked exit, and the
  staged hotspot with a stale thermal reading. The checklist retains the
  other manual interactions and the visual-scene trainer run as follow-ups.
