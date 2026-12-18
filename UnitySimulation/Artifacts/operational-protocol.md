# GaKuna PPO evaluation protocol

The evaluation bank contains 200 synthetic cases on the two-floor schematic.
Each method starts separately at Nodes 11, 12, 21, 22 and 23. The two layouts
use the same scenarios and simulated ground truth. The full layout has five
surface channels. The installed layout retains only the surface channel at
Node 23. Both layouts include air readings except during specified faults.

| Condition | Cases | Starts per layout | Reachable | Disconnected |
|---|---:|---:|---:|---:|
| Normal standby | 20 | 100 | Excluded | Excluded |
| Fire | 40 | 200 | 200 | 0 |
| Earthquake-related debris | 40 | 200 | 172 | 28 |
| Heat and debris | 40 | 200 | 163 | 37 |
| Changing hazards | 30 | 150 | 139 | 11 |
| Degraded observations | 30 | 150 | 127 | 23 |

## Primary measure

The operating target is at least 90% completion on reachable starts in the
four emergency categories. Each layout has 750 emergency starts, 674 reachable
and 76 disconnected. At least 607 exits are required per layout. Both layouts
are reported separately, with the installed layout central to interpretation.
These are eligibility counts, not measured model results.

An exit requires a valid trajectory to the modeled exit without traversing an
impassable link or cycling under unchanged conditions. A STOP on a reachable
start counts as incomplete. Correct initial STOP on a disconnected start is
reported separately. Immediate OFF for normal operation is an activation rule
outside the policy. It does not earn completion credit. Report blocked attempts
and incorrect directions even if the completion target is met.

The 30 degraded cases constitute a separate challenge with five examples each
of stale air data, missing air data, Node 23 thermal loss, unreported open links,
hidden closures and multiple unknown links. Retain the older 40-scenario
archive as a separate robustness check. Neither challenge replaces the
primary comparison. Different banks are unsuitable for measuring model gains
unless both policies are compared on the same cases.

## Scenario construction

Synthetic air temperatures vary by up to 1 degree Celsius around 27, 31 and
30 for morning, midday and afternoon. Surface readings vary by up to 2 degrees
around 29. The three elevated air bands are 33–37, 38–44 and 45–49 degrees
Celsius. The corresponding surface bands are 36–49, 50–69 and 70–85.
These are simulation inputs only. The existing heat cost increases with the
normalized score until saturation. An independent closure flag identifies an
impassable fire segment. Debris blocks one or two links. No seismic sensor
measurements or structural assessments enter the simulation.

The dynamic cases comprise ten heat changes, ten new debris events and ten
combined changes. The new observation becomes available after the first
completed graph edge. An already traversed edge is scored at its earlier
state. The policy sees only the current observation. Any subsequent movement
uses the new state. A retreat across the first edge is permitted after a change.
Timestamps encode observation freshness, not actual walking time.

## Reproduction

The frozen file is operational-test.json. Its SHA-256 is
`086582b44972f640da9ce9d2ff83ec89007ddccc8a8dc0f1985c4d94a4196959`.
The seed is 6182731. The scenario index is operational-cases.csv.
From UnitySimulation, run `python scenario_bank.py` and
`python -m unittest test_scenario_bank` in the ML-Agents environment.
The loader checks the graph, inventory and file hash. The bank stays outside
Unity training resources. Before training, use check_split with the candidate
encoder to reject duplicate observations. Reserve the bank for final scoring.

The actions adapter bypasses inference for standby. For evaluation, submit
one record per profile, case and start, with points and outcome to summarize.
Include the attempted destination of a blocked move. Score each method and
seed separately. The development comparison uses fixed signs, shortest path,
hazard-aware routing and GaKuna PPO without reference substitution.

## Boundaries

No policy score is reported here. The standby rule is implemented in the
offline evaluation adapter. The existing powered, disarmed ESP32 firmware
still displays STOP. Operational status requires separate device testing.
The middle ground-floor landing is 6.969 schematic units from Nodes 11 and
12, beyond the current six-unit radius. Any imputed temperature must remain
distinguishable from a measured value. The evaluation protocol provides no
authorization for physical output.
