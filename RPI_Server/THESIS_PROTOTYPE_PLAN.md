# Dynamic evacuation prototype plan

This is a research prototype, not validated evacuation guidance. Do not describe
the deterministic controller below as trained PPO. Only the supervised live
controller can send automatic directions. Hardware control defaults to off.

## Implementation batches

1. **Routing core:** versioned graph, timestamped hazard snapshots, deterministic
   all-node routing, and focused regression tests. Started as a standalone
   module. It now feeds both simulated and live dashboard estimates.
2. **Dashboard integration:** the embedded production dashboard now consumes
   the shared graph and offers display-only simulated inputs and route
   visualization. The separate dashboard template remains divergent and is
   not the production server's template; reconciling it is still pending.
3. **Live data and heatmap:** the production dashboard has opt-in live
   temperature routing and a normalized estimated heatmap for live or
   simulated readings. Air and thermal timestamps are independent. Segment
   accessibility is unknown in live mode until camera coverage is mapped.
   Physical sensor and Pi performance validation remain outstanding.
4. **Camera recognition:** an opt-in ORB printed-image matcher runs in a
   separate worker and reports fresh matches without changing device commands.
   The display-only synthetic camera pipeline maps observations to segments,
   fuses overlapping cameras and visualizes approximate blockage/FIRE-image
   markers on the 3D schematic. The live endpoint now accepts calibrated
   printed detections using the same fusion rules. Real reference pictures,
   measured coverage and recognition evaluation remain. See [setup](CALIBRATION.md).
5. **Supervised device testing:** a system-wide switch gates live automatic
   routing and manual overrides. The main switch pauses imaging and outputs
   independently of hardware permission. Protocol 3 implements a per-connection
   handshake, command acknowledgments and a heartbeat watchdog. Physical
   output checks and measured watchdog timing remain outstanding.
6. **Thesis evaluation:** simulation timeline recording, SQLite storage, JSON
   export, and replay are implemented. The offline simulation benchmark compares
   deterministic routing with two baselines. Held-out deterministic experiments,
   Unity route fixtures and offline latency measurements are available.
   Hardware timings and real-photo accuracy measurements remain outstanding.

Do not treat later batches as implemented until their acceptance tests and
hardware checks have been completed.

## Continuation handoff

- **Next without camera pictures:** incorporate the held-out trade-offs and
  software latency measurements below into the thesis. Measure browser and
  transport latency separately if needed for the study. The project owner
  confirmed dashboard recording and replay.
  An offline check using the Flask recording endpoints and a temporary SQLite
  database verified that completed and interrupted recordings survive a fresh
  app process. Both retained their ordered frames, snapshots, results and graph
  metadata in the replay payload and JSON download. The interrupted recording
  stayed incomplete. The initial offline comparison results are below.
- **When reference pictures are available:** collect labeled photos across
  distances, angles, lighting and occlusion; evaluate the matcher, calibrate
  each camera's segment coverage, then verify the live display against known scenes.
  Synthetic observations are not evidence of live recognition performance.
- **Hardware:** flash the updated node sketch only after configuring each
  device; bench-test the supervised gate, timeout, reconnection, sign direction
  and audio with physical observation. The node firmware was compiled but its
  watchdog and physical outputs have not been verified by this work.
- **Unity parity:** a separate project in `UnitySimulation/` consumes the graph
  below, 55 archived route expectations, and a separate seeded synthetic PPO
  training bank. All 55 route expectations passed against the compiled C#
  router, both independently and in Unity batch mode. Unity generated the
  GraphTraining scene after license activation and a lower-memory retry.
  A standalone Windows player completed a 4,096-step PPO smoke run and
  exported an ONNX checkpoint. The existing Unity project is retained.
  The full run and held-out comparison are documented below. The six PPO
  loops warrant further study before considering any change to the baseline.

The running dashboard is the embedded template in `GAKUNA_SERVER_V3.py`, not
the separate dashboard template. Run server regressions with
`python -m unittest discover -s RPI_Server/tests -q`. The dashboard and device
controls are unauthenticated. Use a trusted isolated test network. Simulation
and replay remain display-only. Keep hardware disabled during calibration.

## Confirmed scope

- The schematic has five nodes, a central ground-floor exit, and left, middle,
  and right stairs connecting the two floors. The older Unity graph omits
  the middle connection and treats ground-floor nodes as exits; it needs
  reconciliation with this confirmed layout.
- The first milestone is a shared graph, hazard-aware routing, simulated inputs
  and dashboard visualization. Physical sign control and camera recognition
  follow separately.
- Live readings and simulated temperatures are both needed. DHT air temperature
  and MLX90640 surface temperatures must remain separate measurements; combine
  their calibrated hazard scores, not the temperatures themselves.
- The floor plan is not to scale. Demonstration thresholds and weights are not
  site-validated and must be recorded with each experiment.
- Seismic and structural damage must be marked simulated or unavailable unless
  corresponding measurements are actually implemented and validated. The
  current ESP node sends a placeholder seismic value.

## Printed-image recognition

Initial classes are **FIRE**, **BLOCKAGE**, and **CLEAR**, with **UNKNOWN** for
missing, stale, or unrecognized frames. The planned inputs are fixed, large
printed illustrations, including a cartoon fire and a pile of rocks or fallen
cabinet. Multiple images may be visible in one frame.

The experimental OpenCV ORB matcher supports multiple references and up to
three instances of each reference per frame. Its geometric inlier ratio is
not a calibrated probability. It runs only when a local reference config is
explicitly enabled, and matches are labeled as test images. No match or stale
input means unknown. Evaluate it using actual photos at varied distances,
angles, lighting, and partial occlusion before relying on its output. If it
cannot reliably distinguish and locate the images, consider a lightweight
object detector trained on representative labeled images. A FIRE picture
detection is not real fire detection.

Calibrate each fixed camera's field of view and associate observable regions
with specific graph segments. The mapping helper requires a detected polygon
to fit wholly within one unambiguous convex region; overlapping or missing
coverage stays unknown. BLOCKAGE takes precedence over CLEAR; FIRE is a
marker only and overrides a CLEAR assertion to unknown. The synthetic routing
endpoint uses this helper on explicit camera observations: any fresh BLOCKAGE
wins, and CLEAR requires fresh CLEAR from every simulated camera covering the
segment. Stale, missing, future-dated, unconfigured or ambiguous inputs remain
unknown. An unmapped FIRE or BLOCKAGE prevents clear results for that camera.
Synthetic marker positions are approximate segment midpoints, or stair
endpoints on each visible floor, not object coordinates. Configured live
printed detections use the same display convention. A camera image does not by itself
establish an object's world coordinates or prove an unseen segment is clear.

## Simulation scenario recording

Enable the simulated route, open **Scenario recording and replay**, name and
start a recording, change the simulated inputs, and stop it. Refresh the list
if needed, select a recording, then replay or export its JSON. Recorded input
for each frame is available during replay; exit replay to restore the previous
simulation. The initial state and successful calculations after the 250 ms
debounce are stored, not every intermediate edit. A recording has at most
1,000 frames and a six-hour duration. Interrupted or failed recordings remain
incomplete, with persisted frames available for replay and export.

The server stores timelines in the normal SQLite database
(`RPI_Server/gakuna_nodes.db` by default, overridable with
`GAKUNA_DATABASE_PATH` or the legacy `GAKUNA_NODE_DB_PATH`). JSON exports
contain the graph, inputs, calculated results and version metadata. Replay
displays those archived results without recalculation and requires the current
graph to match. Neither recording nor replay captures live telemetry or sends
device commands. These traces are simulated prototype results, not evidence of
validated safety or measured human outcomes.

## Proposed deterministic routing: reference specification v1

The routing core implements this specification in `routing.py` using
`static/building_graph.json`. The production dashboard can request routes from
simulated inputs or server-collected live readings. The supervised hardware
worker uses only the latter, independently of the selected view. Its defaults are
not measured distances, scientifically calibrated fire thresholds, or proof
of safe passage. The 55 archived Unity route checks passed.
Both implementations must use the same graph, snapshot, parameters and rounding
rules, and be checked against shared test fixtures before claiming 1:1 results.

The `calculate_routes` input is a JSON-compatible object with `timestamp`
(Unix seconds), `source` (`live` or `simulated`), `nodes`, and `segments`.
Each `nodes` entry is keyed by node ID and can contain `air` and `thermal`
readings in the form `{"value": 25, "timestamp": 100}`. Missing readings or
nodes are unknown. `segments` maps edge IDs to `clear`, `blocked`, or
`unknown`; omitted segments are unknown. Invalid input raises `ValueError`.
The result includes graph and algorithm versions, source, timestamp, node and
point heat estimates, edge costs and status, and a route for each node. Costs
are integer millionths; `prototype` means the input data were complete, not
that a route has been verified as safe. The pure function and simulation
endpoint do not log or send commands; the separate opt-in recorder persists
simulated snapshots and results.

### Graph

The following is the existing dashboard schematic graph, including the
confirmed middle stairs. Coordinates are arbitrary drawing units. Floor heights
are 0 and 2.65. Edges are bidirectional. Their IDs are the two endpoint IDs in
lexicographic order, joined with `|`. Each edge's length is the Euclidean
distance in `(x, y, height)`.

| Point | Floor | x | y |
| --- | ---: | ---: | ---: |
| node_11 | 1 | 0.5 | 5.1 |
| node_12 | 1 | 11.5 | 5.1 |
| floor1_hall_mid | 1 | 6 | 5.1 |
| floor1_exit | 1 | 6 | 6.72 |
| floor1_left_stairs | 1 | 0.62 | 1.75 |
| floor1_mid_stairs | 1 | 6 | 0.82 |
| floor1_right_stairs | 1 | 11.38 | 1.75 |
| node_21 | 2 | 0.5 | 5.1 |
| node_22 | 2 | 6 | 5.1 |
| node_23 | 2 | 11.5 | 5.1 |
| floor2_left_stairs | 2 | 0.62 | 1.75 |
| floor2_mid_stairs | 2 | 6 | 0.82 |
| floor2_right_stairs | 2 | 11.38 | 1.75 |

Edges: `node_11`--`floor1_hall_mid`, `node_12`--`floor1_hall_mid`,
`floor1_hall_mid`--`floor1_exit`, `node_21`--`node_22`,
`node_22`--`node_23`, `node_21`--`floor2_left_stairs`,
`node_22`--`floor2_mid_stairs`, `node_23`--`floor2_right_stairs`,
`floor2_left_stairs`--`floor1_left_stairs`,
`floor2_mid_stairs`--`floor1_mid_stairs`,
`floor2_right_stairs`--`floor1_right_stairs`,
`floor1_left_stairs`--`node_11`, `floor1_mid_stairs`--`floor1_hall_mid`,
`floor1_right_stairs`--`node_12`.

### Input and heat

Each snapshot contains an evaluation timestamp, source mode, and per-node air
and thermal-maximum values with independent timestamps. A value is usable only
when finite, not from the future, and at most 5 seconds old. Simulated values
must carry timestamps too. Snapshot segment states are `blocked`, `clear`, or
`unknown`; absence means `unknown`. A `clear` report is only evidence about
the configured observable segment, not a guarantee of actual safety.

For each usable reading define:

```
air_score     = clamp((air_c - 25) / (45 - 25), 0, 1)
thermal_score = clamp((thermal_max_c - 30) / (80 - 30), 0, 1)
```

With both readings, node score = `0.6 * air_score + 0.4 * thermal_score`.
With one reading, node score is that source's score, but is marked partial.
With neither, the node score is unknown. These ranges and weights are proposed
demo values only. They must be recorded with results and calibrated for the
actual experiment; the resulting score is not a measured temperature.

At any graph point, consider same-floor nodes no more than 6 drawing units
away. Each usable node contributes weight `1 / max(distance, 0.25)^2`.
The point's score is the weighted mean of those node scores; it is unknown if
none contribute. Mark the point partial if any node within range is missing
or has only one source. Draw the same estimated field on that floor, without
interpolation across floors, and visibly distinguish unknown/partial coverage.
The dashboard samples this field at the centers of a 24 by 12 grid over the
12 by 6.1 drawing-unit floor area. The colors represent normalized hazard
scores, not temperatures. The interpolation does not account for walls and
does not establish the location of a fire.

The live endpoint uses server receipt times, not client time. Each valid DHT
sample and thermal maximum has its own timestamp; invalid samples clear that
source, disconnected nodes are excluded, and reconnects require fresh samples.
The ESP scalar thermal maximum is preferred when present; a valid thermal
frame maximum is used only when the scalar field is absent. Live segment
states are all unknown: existing camera/node blockage flags are not mapped to
specific segments. The UI expires results and reports polling failures.

### Route calculation

For each edge, omit it if its snapshot state is `blocked`. Compute the mean of
its two endpoint heat scores when both are available; otherwise its heat is
unknown. An edge is uncertain if its segment state is `unknown`, either
endpoint heat is unknown, or either endpoint heat is partial. For an unknown
heat, use zero *only for calculating the secondary cost*, and retain the
uncertain flag; never label it clear. Define:

```
edge_cost = round_half_up(edge_length * (1 + 3 * edge_heat), 6 decimals)
route_key = (number_of_uncertain_edges, sum_of_edge_costs, point_id_sequence)
```

Choose the lexicographically smallest route key from each start to
`floor1_exit`. Compare point IDs by Unicode code point and compare sequences
element by element. Sum rounded edge costs as integer millionths to avoid
floating-point accumulation differences. For deterministic graph calculations,
compute distances in double precision and apply the stated rounding. This
lexicographic objective always prefers fewer uncertain edges over any heat or
distance benefit; it is a research policy choice, not a safety guarantee.

The core uses a reverse shortest-path search with
nonnegative costs. For shared signage, all nodes should follow one consistent
next-hop tree to the exit; verify that reconstructed paths agree at junctions
and do not loop. Return `no route` if none exists; otherwise flag any route
with uncertain edges as provisional. A later integration should log each input,
edge state and cost, route, decision, and algorithm/parameter version. Do not claim that an
estimated hotspot is the actual location of a fire. The graph omits occupant
congestion, smoke, and fire propagation unless explicitly modeled later.

## Supervised hardware control

Physical actuation is permitted only in an explicitly enabled, supervised
test. The server uses the live deterministic route and
[the supplied directions](sign_directions.json) for Auto. Verify all
ten orientations on the bench. Node 22 points left to node 23 and right to
node 21. The temporary middle-stair mapping pairs the red cross with “Go down”
(track 4). Keep this separate from the no-route STOP instruction (track 3).
The ground-floor middle landing lies outside both downstairs sensors' six-unit
interpolation radius. Routes through it are provisional and cannot activate
that mapping with the current graph. Do not infer coverage from the marker alone.

The updated node firmware has a five-second heartbeat timeout that requests
STOP and attempts to play the existing STOP track. It must be flashed and
bench-tested; neither its software state report nor a successful network send
proves that the hardware changed state. The server clears overrides on disconnect.
While globally enabled, compatible nodes can rejoin Auto after fresh telemetry
and a new arm acknowledgment. This is a demonstration fallback,
not a validated real-emergency instruction. Hardware, timing, power and output
failure behavior remain unverified.

## Evaluation and thesis reporting

### Offline simulation benchmark

Run from the repository root:

```powershell
python RPI_Server/simulation_evaluation.py | Set-Content -Encoding utf8 simulation-evaluation-rerun.json
python -m unittest discover -s RPI_Server/tests -p test_simulation_evaluation.py -q
```

The JSON records the graph, policy and format versions, routing parameters,
synthetic truth, observed snapshots, full hazard-router outputs, and all
per-policy results. Six fixed scenarios cover nominal conditions, heat on
the left side of both floors, a reported stair block, an unobserved stair
block, a stale thermal reading and a blocked shared exit. The fixtures use
fixed timestamps and require no random seed. Each policy starts independently
from each of the five sensor nodes for each snapshot.

- **Static signage** follows hypothetical fixed paths. Ground-floor starts
  head to the central hall and exit. Upstairs starts use their nearest
  staircase and then the central exit. These paths ignore all snapshot updates
  and do not represent installed signs or calibrated orientations.
- **Shortest path** minimizes the sum of schematic 3D edge lengths, rounded
  half up per edge to integer millionths. It excludes reported blocked
  segments, permits unknown segments, ignores heat, and breaks ties by the
  lexicographic point sequence. It uses the shared search with neutral
  temperatures and uniform certainty on available edges.
- **Hazard-aware routing** uses the original snapshot and the versioned
  deterministic policy documented above.

The report gives completion against synthetic blockage truth, repeated-point
loops, selected blocked edges, planned length and traversable prefix length.
The prefix stops at the first true block. The heat proxy sums estimated edge
heat times schematic length over that prefix. Its covered length shows how
much of the prefix contributed, and its value is null when no length had a
heat estimate. Partial estimates can contribute. The proxy is based on the
same estimated field for all three policies and has no physical dose units.

These are simulation fixtures for exercising policy differences. They model no
occupant movement, exposure time, or response latency. The runner operates
offline and has no dashboard, SQLite recording, or device-control dependency.

The [reference simulation run](../simulation-evaluation.json) was reproduced
byte for byte on the same runtime. All 50 server regression tests passed,
including the five benchmark tests. The table counts starts reaching the exit
out of five per case.

| Scenario | Hazard-aware | Static signage | Shortest path |
| --- | ---: | ---: | ---: |
| Clear | 5 | 5 | 5 |
| Hot left | 5 | 5 | 5 |
| Reported stair block | 5 | 4 | 5 |
| Unobserved stair block | 5 | 4 | 3 |
| Stale thermal | 5 | 5 | 5 |
| Blocked exit | 0 | 0 | 0 |

### Held-out simulation suite v1

The three policies and the scoring rules were frozen in commit `d584473`
before defining these five cases. The suite varies blockage locations,
observation errors, and temperature patterns. It includes a false-positive
blockage report and a blocked route reported as unknown. It uses the same five
starts per case and fixed timestamps. The cases are hand-designed and do not
estimate performance across real incidents. Keep these fixtures fixed when
comparing results against this run. If the results inform policy changes, use
a fresh held-out set for the changed policies.

```powershell
python RPI_Server/simulation_evaluation.py --suite held-out |
    Set-Content -Encoding utf8 simulation-evaluation-held-out-rerun.json
```

The [archived run](../simulation-evaluation-held-out.json) records the full
inputs, synthetic truth, policy versions, and results. Starts reaching the
exit out of five per case:

| Scenario | Hazard-aware | Static signage | Shortest path |
| --- | ---: | ---: | ---: |
| Middle and right stairs blocked | 5 | 3 | 5 |
| Right upper approach blocked and unobserved | 5 | 4 | 4 |
| Mixed heat on right with stale thermal reading | 5 | 5 | 5 |
| False blockage report on middle stairs | 5 | 5 | 5 |
| Right stairs blocked, left warm, middle unknown | 5 | 4 | 5 |
| **Total** | **25** | **21** | **24** |

All five failures to reach the exit came from selected blocked routes. Static
signage selected four and shortest path selected one. No policy returned an
empty route or produced a loop. Shortest path selected the blocked right upper
approach for `node_23` when that segment was reported as unknown.

For the 24 starts that both shortest path and hazard-aware routing completed,
23 had identical routes. In the mixed-heat case, hazard-aware routing added
11.00 drawing units for `node_23` and reduced its estimated heat proxy from
9.04 to 2.82. Averaged over all 24 matched starts, the difference was +0.46
drawing units and −0.26 heat-proxy units.

For the 21 starts that both static signage and hazard-aware routing completed,
hazard-aware routes were 2.27 drawing units longer on average. Four matched
pairs had incomplete heat coverage. Across the remaining 17 pairs, the mean
heat proxy was 1.28 for hazard-aware routing and 1.65 for static signage. The
coverage filter limits that comparison to those 17 starts. These fixed
simulations provide no estimate of occupant travel time, camera recognition
or physical sign response.

### PPO comparison on the same held-out archive

The existing standalone Windows training player ran the 100,000-step PPO
configuration with seed 41209 and time scale 30. ML-Agents exported its last
[checkpoint](../UnitySimulation/Artifacts/GaKunaGraphRouting-100k.onnx)
at step 100,002. The 240 training cases match the current training bank
apart from extra visualization metadata. The dashboard continues to use the
deterministic router. The visual Unity demo retains its smoke checkpoint.

The [offline evaluator](../UnitySimulation/evaluate_policy.py) used deterministic
ONNX actions on all five starts in each of the five frozen cases. It mirrored
Unity's observation order, masking and termination rules. These are Python
inference results. The final checkpoint has not been tested inside Unity.

| Policy | Exits out of 25 | Loops | Blocked choices | Stops |
| --- | ---: | ---: | ---: | ---: |
| Hazard-aware | 25 | 0 | 0 | 0 |
| Shortest path | 24 | 0 | 1 | 0 |
| Static signage | 21 | 0 | 4 | 0 |
| [PPO full run](../UnitySimulation/Artifacts/ppo-held-out.json) | 19 | 6 | 0 | 0 |
| [PPO smoke run](../UnitySimulation/Artifacts/smoke-evaluation.json) | 10 | 0 | 0 | 15 |

All six loops occurred on the upper floor. In both the middle-and-right
stair blockage and false middle blockage cases, each upper-floor start
reached node 22, went to the middle stair landing and returned to node 22.
The other three cases completed from all starts. These results cover one
seed and five synthetic scenarios. They provide no physical safety estimate.

### Offline software latency

The [recorded run](../simulation-latency.json) used Windows 11, a 20-logical-CPU
Intel host, and Python 3.12.10. Each measurement had 100 warmup calls followed
by 1,000 timed calls, cycling through the same five held-out snapshots. The
runner checked both code paths against the archived route results before timing.
The 95th percentile uses the nearest-rank method.

| Measured path | Median | 95th percentile |
| --- | ---: | ---: |
| Routing function, including heatmap calculation | 2.37 ms | 5.73 ms |
| Flask test client, including request handling and response serialization | 5.94 ms | 10.61 ms |

Run from the repository root with the server requirements installed. This
reference run used one OpenBLAS thread after a startup allocation failure.

```powershell
$env:OPENBLAS_NUM_THREADS = '1'
python RPI_Server/simulation_latency.py simulation-evaluation-held-out.json |
    Set-Content -Encoding utf8 simulation-latency-rerun.json
```

These are host-specific software timings. Browser debounce, network
transport, Raspberry Pi performance and physical sign response require
separate measurements. The test client uses a temporary SQLite database and
does not start device listeners.

Train PPO only if time permits; otherwise report the controller honestly as a
deterministic baseline and do not imply the results came from a trained model.
If PPO is later trained, ensure its observations are available on the physical
system. The existing Unity design documents simulated fire coordinates as
observations; those coordinates are not directly measured by the real sensors.

Compare against static signage and a documented shortest-path baseline using
repeatable, held-out scenarios and recorded seeds. Measure route completion,
loops, blocked-path choices, path length, heat-exposure proxy, response latency,
and simulated or measured evacuation time. Evaluate image recognition against
labeled images. Separately evaluate actual sign/audio response and participant
visibility, audibility, and comprehension under the study's approved protocol;
do not report simulated outcomes as measured human outcomes.
