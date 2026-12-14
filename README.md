# GaKuna

## Raspberry Pi server

The server is Python-based and uses SQLite; no separate database service or
Node.js build environment is required. On the Raspberry Pi, create a virtual
environment and install its Python packages:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r RPI_Server/requirements.txt
python RPI_Server/GAKUNA_SERVER_V3.py
```

The server stores node and camera registrations and dashboard thresholds in
`RPI_Server/gakuna_nodes.db`, created automatically on first run. The five map
nodes (`node_11`, `node_12`, `node_21`, `node_22`, and `node_23`) and cameras
`cam_1` through `cam_5` are seeded on first run. Legacy node IDs are accepted
without changing firmware and resolve to these floor-plan positions:

| Firmware ID | Dashboard node | Area | Camera |
| --- | --- | --- | --- |
| `node_1` | `node_11` | Floor 1, left end | `cam_1` |
| `node_2` | `node_12` | Floor 1, right end | `cam_2` |
| `node_3` | `node_21` | Floor 2, left end | `cam_3` |
| `node_4` | `node_22` | Floor 2, middle | `cam_4` |
| `node_5` | `node_23` | Floor 2, right end | `cam_5` |

On startup, old registry rows are merged into these canonical nodes; saved
network settings are retained where possible. Legacy camera-to-node references
are migrated by camera number, while existing camera assignments already using
canonical node IDs are left unchanged. Add additional devices from the
dashboard's **Settings** tab:

- A node ID should match `NODE_ID` in its ESP32 firmware; both the canonical IDs
  and legacy `node_1` through `node_5` are supported.
- A camera ID must match `CAMERA_ID` in its ESP32-CAM firmware. Leave its URL
  blank for the TCP frame stream, or enter an HTTP snapshot URL.

The **Emergency Mode** tab is a monitoring workspace with a side-by-side 3D
model and node details, priority status alerts, and an in-page full-screen
view (press Escape to exit). It does not activate an emergency or send device
commands. Node selection is shared between the model, node list, and alerts.
The dashboard also provides Node Information, ESP32 Cameras, Thermal Cameras,
and Settings & Configuration tabs; device discovery is under Settings.
Supervised device controls remain in Node Information and can operate physical
outputs when armed. The theme toggle changes the display only.

The emergency workspace includes an interactive isometric 3D schematic based on
the supplied floor plans. Drag to orbit, scroll to zoom, and use Shift-drag to
pan; switch between floors, separate them, or enable the upper-floor cutaway
to inspect both levels. Selecting a model node generates a prototype path along
the configured hallway/stair graph to the Floor 1 exit. The stair transition is
drawn as a vertical connector with an UP/DOWN badge. A reported blockage or
stale/offline path-node telemetry marks the path status unknown; the prototype
does not automatically reroute in the normal view and is not approved evacuation
guidance. The **Simulated hazard routing** panel lets you enter demonstration
temperatures and assumed segment states; it recalculates the selected route
and shows simulated blocked segments. Segments default to unknown and blank
readings are unknown. This display-only simulation does not send sign or audio
commands; existing automatic device behavior remains separate. It is not a
trained PPO model. The [prototype plan](RPI_Server/THESIS_PROTOTYPE_PLAN.md)
documents the algorithm and outstanding work. **Live temperature route**
calculates a provisional route from independently aged air and thermal readings;
all live segment accessibility remains unknown until camera coverage is
configured. **Estimated heatmap** shows a normalized interpolated hazard index,
not actual floor temperatures or a fire location. Gray means unknown and
striping indicates incomplete readings. When simulation is enabled, its values
replace live inputs for the route and heatmap. These displays do not control
devices. Select
a model node to view its IP, firmware version, last-seen time, DHT22 readings,
and either its MLX90640 thermal feed or assigned ESP32-CAM feed. The original
2D plans remain available below the model. The 3D room and wall heights are
illustrative because the plans do not specify dimensions. The ESP32 node
firmware sends DHT22 humidity and firmware version along with its other sensor
data; set the node's ID in the sketch to the matching registry ID before
flashing each physical node. Before compiling, copy
`ESP_Node/GAKUNA_ESP_NODE/wifi_secrets.example.h` to `wifi_secrets.h` in the
same folder and add the local Wi-Fi credentials. The real `wifi_secrets.h` is
git-ignored and must not be committed.
For the ESP32-CAM sketch, use the corresponding
`ESP_Cam/GAKUNA_ESP_CAM/wifi_secrets.example.h` in the same way.

To exercise the camera-to-route pipeline without reference images, enable
**Simulated hazard routing**, then **Use simulated camera observations**.
Under **Synthetic camera observations**, assign a simulated camera to a
segment and choose CLEAR, BLOCKAGE, FIRE, unknown, or a stale blockage.
You can also select pairs of test-image classes for one camera.
These are imagined observations and coverage, not camera calibration. The
simulation replaces manual segment assumptions while enabled. BLOCKAGE wins;
otherwise a segment is clear only if every simulated camera covering it
reports fresh CLEAR. FIRE and unknown observations prevent a clear result.
Unmapped hazards conservatively prevent clear results for that camera.
Synthetic blockage and FIRE-image markers appear at approximate segment
positions in the 3D schematic; they do not represent measured locations.
This pipeline is display-only, uses no real camera detections, and sends no
sign or audio commands. Live camera-to-route integration remains pending.

### Recording simulated scenarios

1. Enable **Simulated hazard routing** and wait for its calculation.
2. Open **Scenario recording and replay**, enter a name, and select **Start
   recording**. Change simulated temperatures, segment states, or synthetic
   camera observations, then select **Stop recording**.
3. Select a saved recording to **Replay** it or **Export JSON**. Use **Refresh
   list** if needed, and **Exit replay** to restore the previous simulation.
   Expand **Recorded input for this frame** to inspect the saved inputs.

The initial frame and successful calculations after the 250 ms input debounce
are saved; rapid intermediate edits may be combined. Each recording is limited
to 1,000 frames and six hours. Interrupted or failed recordings remain marked
incomplete; their saved frames can still be replayed or exported. Replay uses
saved results rather than recalculating and requires the current graph to match
the recorded graph. The SQLite database defaults to `RPI_Server/gakuna_nodes.db`;
`GAKUNA_DATABASE_PATH` (or the legacy `GAKUNA_NODE_DB_PATH`) overrides it.
Only simulated inputs and results are recorded. Recording and replay neither
capture live telemetry nor send device commands, and are not validated
evacuation guidance.

Configure ambient and thermal warning/critical temperature pairs under
**Settings** after validating values for the site. These thresholds classify
displayed readings only.

### Supervised node testing

The server starts with test control disabled for every node. The updated ESP32
node sketch must be flashed to each node before it can be enabled; ESP32-CAM
firmware does not need updating for this feature. In the **Node Information** tab, enable
the supervised test separately for each connected node. The server waits for
the node's software acknowledgement before sending sign or audio commands.
The existing temperature/contour-blockage rules resume during an active test;
they are not the prototype route algorithm. Turning off the test or losing
the connection requires explicit re-enabling.

The node starts in STOP and uses a separate task to stop and disarm the test
after five seconds without a heartbeat. It attempts to play the existing STOP
track (0003.mp3). The Pi sends heartbeats once per second while the test is
pending or active, and disarms when node telemetry is stale. Five seconds is
an initial test setting, not a validated timeout. A command shown as sent or
reported by firmware does **not** confirm that an LED or speaker operated.
Power loss, a stalled device, failed outputs and network conditions can defeat
the expected response. Older firmware has no watchdog and may retain an old
display; the new server will not arm it. Test each node, timeout, reconnection
and output on the bench before any supervised study. The dashboard has no
authentication for this feature: restrict access to a trusted test network.

No automatic route-to-sign mapping is enabled. The floor plan does not specify
the physical orientation of each sign, and the node sketch provides only left,
right and STOP LEDs; up/down are audio commands. Nothing here is approved
evacuation guidance.

### Optional printed test-image recognition

Recognition is disabled until references are supplied. Choose distinct FIRE,
BLOCKAGE, and CLEAR illustrations with high-contrast textured borders and
plenty of detail; feature-poor, flat vector art may not match reliably. Use
matte prints and collect camera photos at varied distances, angles, lighting,
and with no print present to measure errors. FIRE means a matched test image,
not detection of an actual fire.

Create a local JSON file alongside the reference images, for example:

```json
{
  "references": [
    {"id": "fire-v1", "class": "FIRE", "path": "fire.png"},
    {"id": "block-v1", "class": "BLOCKAGE", "path": "blockage.png"},
    {"id": "clear-v1", "class": "CLEAR", "path": "clear.png"}
  ]
}
```

Set `GAKUNA_MARKERS_CONFIG` to the JSON file's absolute path before starting
`GAKUNA_SERVER_V3.py`. Paths in the JSON are relative to that file. Missing,
unreadable, or featureless references cause a startup error. The Cameras tab
and selected-node card show matched classes; no match or an old frame is
unknown, not clear. Matches do not currently modify routes or device commands:
camera-to-segment regions and recognition accuracy still need calibration.
The existing separate contour-based camera detector can still control signs.
