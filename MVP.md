# GaKuna laptop MVP | Supervised demonstration

Use this release for monitoring, research simulation, baseline collection and supervised device checks. Leave required campus signs and emergency procedures in place. Do not rely on this prototype for evacuation instructions.

## Start on Windows

Extract to a new writable folder. Run these commands from the folder containing this file using 64-bit Python 3.10. An existing installation with the listed dependencies can skip environment setup.

```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r RPI_Server/requirements-mvp.txt
.\.venv\Scripts\python.exe -m unittest discover -s RPI_Server/tests
.\.venv\Scripts\python.exe RPI_Server/GAKUNA_SERVER_V3.py
```

Open http://127.0.0.1:8080 on the laptop. For read-only access from this laptop, open the laptop IP URL printed at startup. Other devices are blocked. Restart after an IP change. Controls require localhost. Other local users on the same laptop can still issue requests. Use a controlled laptop account. The ESP32 connections use the laptop's network address on TCP 5001 and 8081. The device protocols lack authenticated identities. Restrict access to the supervised test network before connecting devices. Keep hardware off during software checks. Do not start two servers against the same ports or database.

The package contains no real database, field records or firmware. A fresh extraction creates a new registry. To retain existing registration and power settings, stop the old server, back up the existing database and set GAKUNA_DATABASE_PATH to its absolute path before launch. Baseline CSVs are written in baseline_sessions beside the database. No rollback of firmware is needed. To revert, stop the new server and return to the previous installation and backup.

## Simulation bench demonstration

Use isolated prototype boards and the localhost dashboard with the main system on and live hardware control off. In **Simulation**, choose a validation case or edit the five rows. To test a camera, enable simulated cameras and choose its coverage and detection. Camera mode replaces manual passage states. Uncovered passages are unknown.

Check the **Hazard-aware graph** preview, then select **Send to hardware** and confirm. Ready boards arm at STOP before displaying the snapshot. Unlit sends OFF. DOWN uses CROSS with stair audio. The Board column shows device feedback. Verify light and sound at each board. Editing, resetting or rerunning changes only the preview. Send again to replace the snapshot and restart the 60-second timer.

Select **Stop hardware test** to disarm. Leaving Simulation, disconnecting the controlling socket or reaching the timeout also ends the test. Check disarm before live testing. Live routing remains off. PPO comparisons and replay are preview only.

## Operator check

1. Confirm the hardware switch starts off. Review Settings for five fresh nodes, five current air readings and a current Node 23 thermal report. Investigate missing inputs before starting the experiment. The other four nodes use ambient readings only.
2. With hardware off, open the Simulation tab. For the installed baseline, choose New clear case, then Edit all inputs and Apply installed sensors. This keeps all 14 simulated passages clear. Compare five starts and export JSON. Expect provisional ambient routes only. The strict reference withholds all directions with the installed profile. The V3 pilot repeated one fixed plan on its 40-case evaluation. Never present a substituted plan as a successful PPO prediction.
3. Leave simulation and replay before supervised testing. Use one controlling browser tab. Enable hardware only with observers at the signs. Check protocol 3 and fresh telemetry. Firmware 1.5.0-test starts disarmed with LEDs and audio OFF. Legacy boards report disarmed STOP. Enabling hardware requests armed STOP before directions. Confirm each armed count and each reported sign. Without verified passage information Auto requests STOP. Live Auto ignores simulation outputs, synthetic markers and provisional ambient routes.
4. For each node, check a manual command against the physical sign and audible prompt. Record the request, firmware report, observed response and any difference. Return to Auto and confirm the expected STOP. Do not interpret the shared red indicator as a verified stair cue.
5. In a controlled test, interrupt one connection. Verify the device watchdog response in person, confirm the other four remain connected and confirm the returning node stays disarmed. Check the device before switching hardware off and on. This affects all five nodes. An acknowledgment is not proof of light or sound.
6. Stop hardware explicitly before leaving. Closing the tab does not stop the server. Verify the physical outputs, switch the main system off and on and check that hardware remains disabled. End recording and download the CSV before stopping the server.

## Supervised passage reports

During a supervised hardware test, open Settings → Hardware control →
Supervised passage reports at localhost or 127.0.0.1 on the server laptop.
Choose a single passage, select the observation and confirm the prompt.
Reports may affect automatic guidance on the next control cycle. A manual
sign override retains priority. Simulation and replay do not supply reports.

An operator clearance lasts 30 seconds from submission. This trial setting
has no field calibration. Expired reports leave the passage unknown until
reviewed or withdrawn. Suspected and blocked reports persist until replaced,
withdrawn or the session ends. Withdrawing a report restores camera evidence
where available. A current mapped fire or blockage cancels a conflicting
clearance. An unmapped hazard suspends clearance across the graph.
Disabling hardware or the system clears all reports. Closing the tab leaves
the server running. Live thermal checks and device acknowledgments still apply.

## Supervised V5 hardware mode

Settings → Hardware control defaults to deterministic live routing. While
disarmed, select **Verified PPO V5** for an observed device test. The separate
hardware switch and confirmation enable the entire fleet. Disabling hardware
resets the selection. A missing or mismatched checkpoint prevents V5 arming.

The control cycle uses only the server's live snapshot. It excludes unavailable,
blocked and manually controlled signs. History comes from the five acknowledged
signs when available. The V5 proposal must match the strict reference's exit
and STOP outcomes and minimum cost. An inference failure or rejected proposal
uses that reference. Without a current verified plan the automatic request is
STOP. Each upstream direction waits for the downstream signs to acknowledge
their intended commands. The existing firmware plays the mapped prompt on
SET. V5 sends no additional PLAY command.

With camera coverage paused and thermal coverage incomplete, **all five
automatic signs may stay at STOP**. The simulation fallback does not fill
these gaps. A manual override remains separate from the automatic plan.

Download the V5 test log in Settings. The local database retains up to 10,000
cycles. The proposal, reference and selected plan precede device checks.
The boards section records requested and reported commands, overrides,
sequence numbers and acknowledgment latency. Repeated samples of the same
sequence are one request. Sequences reset on rearming. Inference time excludes
reference verification and network delay. Acknowledgment timing ends at the
firmware report and does not measure light or sound onset. A busy database
can cause a skipped log entry, reported in the server log.

## Open release checks

The laptop run still needs confirmation with the five installed boards, including concurrent campus Wi-Fi, actual watchdog timing, LED and audio behavior, and measured response delays. The hardware switch is fleet-wide. No operational deployment or real-hazard recognition is claimed. Camera recognition work remains paused. Do not set marker or camera-region configuration variables for this demonstration.

## Simulation tab and capture

### Build a custom simulation

1. With hardware control off, open **Simulation**. The first custom case assumes all 14 passages are clear and all five nodes have synthetic readings of 25 °C air and 30 °C surface. **New clear case** restores these values, clears camera reports and pinned history, and keeps your algorithm and start.
2. Select **PPO V6.1** and **Node 22**. Use the four passage selectors beside the map to block the middle stairs. Choose **Right side** and press **Add heat**. The shortcut sets 45 °C air and 80 °C surface at Nodes 12 and 23 where those inputs are enabled. **Reset heat** restores only the selected location.
3. Check the five labels above the map. Left and right refer to the sign face. Amber marks tentative guidance, including estimated temperatures between sensors. A red cross at Node 22 represents the middle stair command. STOP withholds a direction. In graph mode, unlit signs indicate an unconfirmed direction.
4. **Edit all inputs** opens precise temperatures, camera coverage, all 14 passages, and comparison tools. Camera mode replaces manual passage inputs. To recover from missing observations, restore the missing values or start a new clear case. These simulations do not operate the physical signs.

### Compare with the installed layout

For the final research checkpoint, load a scenario in **Simulation**, choose
**Edit all inputs** and **Apply installed sensors** for the Node 23 layout, and select **PPO V6.1**.
The map displays the original joint proposal from seed 41209. The comparison
table shows the reference plan separately. The reference maximizes exits
before minimizing heat-adjusted cost. Agreement on exit counts alone does
not establish agreement on directions. DOWN is a simulated middle stair
instruction without a dedicated physical arrow at Node 22.

Select **Pin starting conditions** before editing a passage or temperature.
Each edit then compares the updated frame with that same starting frame.
The server recomputes the first five actions from the pinned snapshot.
Temperature slopes require two fresh samples at most ten seconds apart.
Selecting a preset, applying the inventory, leaving simulation, or pressing
**Clear baseline** resets the comparison. A pinned frame is local to the tab.
These displays evaluate sign decisions, not movement already made by a traveler.

V6.1 time estimates scale schematic lengths to the approximate 14-second
Node 11 route. Exposure uses the current estimated heat times link duration.
The graph and legacy models retain their own travel profiles. JSON includes
the pinned input when used, prior actions, estimated edges and the V6.1 hash.
The laptop package needs RPI_Server/sign_v61.py and
UnitySimulation/Artifacts/V61-41209.onnx alongside existing model files.
V6.1 is restricted to simulation. Hardware choices remain unchanged.

For a V5 comparison, select **Simulation**, load a scenario, then choose **PPO V5**.
Validation presets restore the graph when loaded. The table compares the five
proposed actions with the deterministic sign reference and the independent
graph preview. Select **V5 deterministic reference** to inspect its paths on
the same map. Switching views keeps the inputs unchanged. V5 displays its raw
proposal even on disagreement. No reference action replaces a V5 prediction.

**Apply installed sensors** removes synthetic thermal readings at unequipped
nodes while keeping air temperatures and passages. The scenario becomes custom.
With the current inventory, only Node 23 has thermal coverage. DHT22 fallback
paths are provisional. A missing expected sensor remains uncertain. Reloading
a preset restores its synthetic readings. These actions never control hardware.

Each V5 dashboard calculation starts independently without previous actions.
The paired training evaluation also tests a second decision with history.
The JSON export includes V5 seed 41209, the model hash, proposal and reference
paths, modeled travel estimates, inference duration and provisional status.
The laptop package requires RPI_Server/sign_v5.py and
UnitySimulation/Artifacts/V5-41209.onnx for V5 inference.

For the v4 review, open Simulation with hardware off. In Scenario, scroll past the six Unity presets to Validation. Selecting Case 01 through Case 16 restores its synthetic inputs, pictured start and Hazard-aware graph. Rear view restores the printed angle. To compare PPO, select the policy after loading the case. Cases 12 through 16 inject reports without using a camera. Amber dashed paths are tentative and must not be followed as evacuation instructions.

With hardware off, select Simulation. Choose a scenario, algorithm and start. Rear view restores both floors and faces the signs. Save PNG includes the selected model, preset, outcomes and fallback status. Custom inputs are identified as custom. Export comparison JSON for exact inputs and policy paths.

V1 and V2 show separate rollouts from each start. Selecting a node isolates its trace while the signs show the five independent start decisions. Dashed traces are uncertain or incomplete. STOP can follow several attempted moves. V3B raw displays the five proposed actions even on a rejected plan. V3B with verification displays the reference plan when substituted. The graph view shows deterministic routing. No model selection changes a physical sign.

Recordings retain the graph results. Finish recording or exit replay before switching tabs. Leaving Simulation disables its overlay. For offline capture tests, set GAKUNA_CAPTURE_DIR to an empty output folder before running RPI_Server/tests/browser_dashboard.py with the packaged checkpoints and browser test dependencies.

## Manual reports in simulation

Enable Simulated hazard routing and select Report on map. Show both floors to see stair links. Click a numbered marker to focus its segment in the list, or open Simulated segment states directly. Change the condition and wait for the calculation to finish before the next observation.

Assumed clear and Unknown set the passage state. Blocked and Elevated temperature both exclude the segment from routing. Elevated temperature is a manual scenario assumption, independent of sensor readings and the heatmap. PPO receives the same closure. Camera simulation ignores manual reports.

Start a recording before edits to retain the initial frame. Each calculated frame contains the latest report per edited segment with Unix time in seconds, routes and sign previews. Rapid edits can share a frame. A null preview means an uncertain or unmapped direction. STOP indicates no route. Download the recording for analysis. These controls send no device commands.

## Read-only fleet check

With the dashboard running, system power on and hardware control off, open a second PowerShell window in the release folder and run:

    .\.venv\Scripts\python.exe RPI_Server/preflight.py

Exit code 0 means all five nodes reported protocol 3, system on, disarmed OFF (legacy STOP), telemetry and air temperature at most five seconds old, and Node 23 had a current routing thermal report. The check reads local APIs only. It cannot confirm physical output, audio, calibration, sustained connectivity or watchdog timing.

## Unity scenarios

Open Simulation and select a scenario. The six choices match the numbered shortcuts in the VisualTraining scene. Both read UnitySimulation/Assets/Resources/DemoEpisodes.json. Each app runs independently. For PPO V6.1, choose Six demos in Unity and select the matching dashboard preset with PPO V6.1 and the same starting node.

All five nodes have synthetic thermal readings in these scenarios. Case 4 hides the obstacle from the router. Case 5 keeps the six-second thermal delay until you edit that reading. Restore installed sensor defaults returns to four ambient-only nodes, Node 23 thermal and unknown segments. No device settings change.

## Single-traveler timing and exposure

Enable the simulated overlay, select a Unity scenario and click Compare five starts. Export comparison JSON to retain the individual paths and travel_profile used. The rollout duration in milliseconds measures software computation only.

The default illustrative profile assigns one meter per schematic unit, 1 m/s on halls and 0.5 m/s between floors. These are test inputs. The default vertical stair link is a placeholder for a walked stair distance. For field-based estimates, replace every lengths_m entry in RPI_Server/travel_profile.json with the corresponding measured walking distance in meters including stair flights and landings. Set hall_mps and stairs_mps from documented distance and duration trials, then set basis to field_inputs. Keep the source measurements with the experiment. The next comparison reads the file again.

Each completed route sums distance divided by speed per link. Unknown passage makes the estimate conditional. Stops, loops and blocked attempts receive no exit time. Exposure in score-seconds sums the normalized edge heat times link duration only when all links have complete heat inputs. The heat_time_fraction measures coverage by time. A zero exposure with full coverage differs from a missing value. This fixed-snapshot proxy excludes crowd effects, reaction delays and changes during traversal. It measures neither physiological injury nor whole-building evacuation.

From the source repository run python UnitySimulation/evaluate_travel.py to regenerate UnitySimulation/Artifacts/v2-travel.csv and its profile. Archive any previous run first. The batch uses synthetic ground truth heat and obstructions. The dashboard uses observed simulated inputs. Identify matched successful starts with full coverage before comparing exposure. Scoring does not modify PPO training or physical output.
