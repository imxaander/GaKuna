# Printed-marker and sign preview setup

The V3 dashboard uses printed test images for research. A match cannot establish
real fire conditions or safe passage. The route preview never sends commands.
The hardware worker independently uses the same live estimates when enabled.
Keep hardware off during calibration. Use a trusted isolated network for the
unauthenticated prototype.

## Main system switch

The header switch starts on for a new installation and remembers its last
setting in the Pi database. Off cancels overrides, darkens the sign LEDs,
stops playback and pauses the thermal and camera pipelines. The ESP32-CAM
waits for a state byte from the Pi before initializing the camera. While
paused it sends an empty keepalive instead of a JPEG. Node connections,
temperature and humidity telemetry remain available. Board power indicators
can remain lit. This software switch cannot remove power or reach offline boards.

On resumes cameras and monitoring only. A main switch change or server restart
resets hardware control to off. Check all devices before explicitly enabling control.

Update both the ESP32 node and ESP32-CAM sketches alongside the V3 server.
Older firmware cannot honor the main switch. Check each node's off
acknowledgment, physical LEDs and speaker during supervised bench testing.

## Hardware control

1. Configure the node ID and Pi address for each board before flashing the
   protocol 3 sketch. Check the speaker and numbered MP3 files on the bench.
   Earlier firmware can report readings but cannot receive test commands.
2. Under **Settings → Hardware control**, enable physical outputs only for
   a supervised bench test. This switch covers all five mapped nodes. The
   server starts with it off and does not persist it. Closing the browser
   does not switch it off.
3. Each node ready at the time of enabling enters Auto after a fresh disarmed report and an arm
   acknowledgment. Unknown routes, missing mappings and reported local
   blockages request STOP. Without calibrated coverage expect STOP.
4. Select Left, Right, Stop or Off to override that node. A manual choice
   takes precedence even when conditions change. Audio buttons play once.
   **Return to Auto** recomputes the live decision immediately.
5. Disable hardware control before leaving the bench. Firmware 1.5.0-test
   requests dark LEDs and silent audio on explicit standby. Legacy boards
   request STOP and can play the stop message. Confirm both outputs in person.

The board reports sign and audio sequence numbers. Acknowledgment means the
firmware handled the request. It cannot confirm LED output or audible sound.
During active guidance, disconnect or five seconds without heartbeats
requests STOP. The server retains the previous manual selection while
hardware control stays on. The board remains at STOP during the outage.
After reconnecting, check the node, select it and confirm Resume to re-arm it.
The server waits for an armed STOP report before sending the saved sign once.
Audio is never replayed. Switching hardware or the main system off clears
all overrides. For nodes without a saved sign, cycle hardware off and on
after checking the fleet. Simulation and replay cannot
send commands. Do not run simulation in another tab during physical testing.

## Add reference pictures

On the Pi, put original JPG, JPEG or PNG images in the matching folders
under `RPI_Server/marker_images/`. Use one clear, detailed print design per
file. Print those same designs for the camera demonstration.

| Folder | Printed target |
| --- | --- |
| FIRE | Fire illustration |
| BLOCKAGE | Obstacle illustration |
| CLEAR | Explicit clear marker for controlled experiments |

Restart the V3 server after adding pictures. A configured
`GAKUNA_MARKERS_CONFIG` takes precedence over these folders. Keep hardware
control off during recognition tests. Use the camera view to check each
target separately, together and with no print in frame. A missing reference,
stale result or unrecognized scene cannot count as CLEAR.

The first overlay row uses dark contours only. Shadows may trigger a possible
blockage. Distance assumes a 10 cm width and unverified calibration. The two
print rows show recent ORB results, which expire after five seconds. A print
match is independent of the contour estimate. Adding files alone does not
configure any corridor coverage or establish real-world fire detection.

The offline evaluator accepts the same directory instead of a JSON file.

```sh
python RPI_Server/evaluate_markers.py RPI_Server/marker_images photos.json > marker-results.json
```

## Collect the inputs

| Input | What to record |
| --- | --- |
| Printed references | Original image file, unique ID and FIRE, BLOCKAGE or CLEAR label |
| Camera coverage | Camera ID, fixed mounting position, full unannotated frame and visible graph segments |
| Sign orientation | For each node, the adjacent destination indicated by each arrow and its spoken instruction |
| Evaluation set | New photos with expected labels, distance, angle, lighting and occlusion. Include empty scenes and multiple markers |

Use the IDs and edge pairs from [the shared graph](static/building_graph.json).
Camera examples below illustrate the file formats. The dashboard loads
[the supplied sign orientations](sign_directions.json) by default. The exit
direction from nodes 11 and 12 passes through the central hall. Node 22
temporarily maps a red cross with track 4 (“Go down”) to the middle stairs.
The current heat coverage gap there keeps that route provisional. STOP plays track 3.
The preview pairs LEFT with track 1 and RIGHT with track 2.

## Configure the prototype

The marker reference file uses paths relative to its own location.

```json
{"references": [{"id": "rock-print", "class": "BLOCKAGE", "path": "prints/rocks.png"}]}
```

For each fixed camera, outline each covered corridor using an ordered convex
polygon. Divide pixel x by frame width and pixel y by height. The upper left
corner is [0, 0]. Sort the two endpoint IDs alphabetically and join with |.
Multiple cameras may cover the same segment.

```json
{"cam_1": [{"segment": "floor1_hall_mid|node_11", "polygon": [[0.1,0.2],[0.6,0.2],[0.7,0.9],[0.1,0.9]]}]}
```

The sign file maps a node and adjacent next hop to its observed arrow and audio
track. Tracks 1 and 2 mean left and right, 4 and 5 mean down and up, and 6
means the other side. Track 3 is reserved for STOP. Omit unverified entries.

```json
{"node_11": {"floor1_hall_mid": {"arrow": "RIGHT", "track": 2}}}
```

Set these environment variables to local JSON paths before starting V3.

| Variable | Effect when set |
| --- | --- |
| GAKUNA_MARKERS_CONFIG | Load printed reference images and start the ORB worker |
| GAKUNA_CAMERA_REGIONS | Map fresh detections into live routing. Requires references |
| GAKUNA_SIGN_PREVIEW | Replace the bundled sign directions for both preview and supervised Auto. Protocol 3 supports LEFT/1, RIGHT/2 and CROSS/4 |

Enable **Live prototype route** to see coverage counts and approximate marker
positions. Without regions all segments remain unknown. A disabled, failed,
future-dated or stale camera cannot assert clearance. A fresh BLOCKAGE wins.
Every covering camera must report CLEAR before a segment is marked clear.
FIRE is a printed marker and cancels a CLEAR assertion on the same segment.
The model positions markers at segment midpoints or stair endpoints. The
preview withholds directions for provisional routes. The live 3D sign faces
continue to show device reports.

## Measure recognition

Save an independent photo manifest with paths relative to the manifest.
An empty scene uses an empty label list. CLEAR means a visible printed CLEAR
reference. Include the collection conditions as additional fields.

```json
[
  {"path":"photos/frame01.jpg","labels":["BLOCKAGE"],"distance_cm":90,"angle_deg":20,"lighting":"daylight"},
  {"path":"photos/frame02.jpg","labels":[],"lighting":"dim"}
]
```

From the repository root run

```sh
python RPI_Server/evaluate_markers.py references.json photos.json > marker-results.json
```

The report scores per-frame class presence, includes matched polygons and
reports median detection time. Undefined rates are null. This does not measure
instance localization or physical emergency response. Byte-identical repeats
and references are rejected. Keep near-duplicates out of the evaluation set.

## Offline checks

```sh
python -m unittest discover -s RPI_Server/tests
python RPI_Server/tests/browser_dashboard.py
```

The second command additionally needs Playwright and Chrome. It intercepts
requests locally, supplies test detections and skips streaming and Socket.IO.
It never starts the hardware listeners.
