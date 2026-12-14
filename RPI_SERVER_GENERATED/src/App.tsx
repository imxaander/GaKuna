import { useEffect, useMemo, useState } from "react";

type Status = "normal" | "warning" | "critical" | "offline" | "stale" | "unknown" | "simulated";
type IconName =
  | "alert"
  | "building"
  | "camera"
  | "check"
  | "chevron"
  | "clock"
  | "cloud"
  | "cube"
  | "expand"
  | "eye"
  | "grid"
  | "heat"
  | "humidity"
  | "info"
  | "menu"
  | "minus"
  | "moon"
  | "node"
  | "orbit"
  | "pan"
  | "plus"
  | "route"
  | "search"
  | "settings"
  | "signal"
  | "sliders"
  | "sun"
  | "thermometer"
  | "wifi"
  | "x";

const icons: Record<IconName, React.ReactNode> = {
  alert: <path d="M12 3 2.5 20h19L12 3Zm0 6v5m0 3.5v.1" />,
  building: <path d="M4 21V8l8-5 8 5v13M9 21v-5h6v5M8 10h.01M12 10h.01M16 10h.01M8 13h.01M16 13h.01" />,
  camera: <path d="M14.5 6 13 4h-2L9.5 6H4a2 2 0 0 0-2 2v10h20V8a2 2 0 0 0-2-2h-5.5ZM12 16a4 4 0 1 0 0-8 4 4 0 0 0 0 8Z" />,
  check: <path d="m5 12 4 4L19 6" />,
  chevron: <path d="m9 18 6-6-6-6" />,
  clock: <path d="M12 7v5l3 2M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0Z" />,
  cloud: <path d="M7 18h11a4 4 0 0 0 .5-8A7 7 0 0 0 5 9a4.5 4.5 0 0 0 2 9Z" />,
  cube: <path d="m12 2 9 5-9 5-9-5 9-5Zm9 5v10l-9 5-9-5V7m9 5v10" />,
  expand: <path d="M8 3H3v5m13-5h5v5m0 8v5h-5M8 21H3v-5" />,
  eye: <path d="M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6S2 12 2 12Zm10 2.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5Z" />,
  grid: <path d="M4 4h6v6H4V4Zm10 0h6v6h-6V4ZM4 14h6v6H4v-6Zm10 0h6v6h-6v-6Z" />,
  heat: <path d="M8 3c3 3-2 5 1 8s5 0 4-3c4 3 5 7 3 10a6 6 0 0 1-11-3c0-3 1-5 3-7" />,
  humidity: <path d="M12 2S5 10 5 15a7 7 0 0 0 14 0c0-5-7-13-7-13Zm-3 14a3 3 0 0 0 3 3" />,
  info: <path d="M12 11v6m0-10v.1M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0Z" />,
  menu: <path d="M4 7h16M4 12h16M4 17h16" />,
  minus: <path d="M5 12h14" />,
  moon: <path d="M20.5 15.5A8.5 8.5 0 0 1 8.5 3.5 9 9 0 1 0 20.5 15.5Z" />,
  node: <path d="M12 5a3 3 0 1 0 0-3 3 3 0 0 0 0 3ZM5 22a3 3 0 1 0 0-6 3 3 0 0 0 0 6Zm14 0a3 3 0 1 0 0-6 3 3 0 0 0 0 6ZM10 5 6 16m8-11 4 11M8 19h8" />,
  orbit: <path d="M4 12a8 3 0 1 0 16 0 8 3 0 1 0-16 0Zm8-8a3 8 0 1 0 0 16" />,
  pan: <path d="M8 11V7a1.5 1.5 0 0 1 3 0v4-6a1.5 1.5 0 0 1 3 0v6-4a1.5 1.5 0 0 1 3 0v5-2a1.5 1.5 0 0 1 3 0v5c0 4-3 7-7 7h-1c-2 0-3-1-4-2l-4-5a1.7 1.7 0 0 1 2.5-2.3L8 14" />,
  plus: <path d="M12 5v14M5 12h14" />,
  route: <path d="M5 19c0-5 3-5 3-8s-2-3-2-5m0 0 2 2M6 6 4 8m12 10 3 3m0-3-3 3M19 18c0-6-7-4-7-9 0-2 2-3 4-3" />,
  search: <path d="m21 21-4.3-4.3M19 11a8 8 0 1 1-16 0 8 8 0 0 1 16 0Z" />,
  settings: <path d="M12 15.5a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7Zm7-3.5 2-1-2-4-2 .5-1.5-1L15 4h-6l-.5 2.5-1.5 1L5 7l-2 4 2 1v2l-2 1 2 4 2-.5 1.5 1L9 22h6l.5-2.5 1.5-1 2 .5 2-4-2-1v-2Z" />,
  signal: <path d="M4 18h2v3H4v-3Zm5-4h2v7H9v-7Zm5-4h2v11h-2V10Zm5-7h2v18h-2V3Z" />,
  sliders: <path d="M4 7h10m4 0h2M4 17h2m4 0h10M14 4v6M6 14v6" />,
  sun: <path d="M12 3V1m0 22v-2M3 12H1m22 0h-2M4.2 4.2 2.8 2.8m18.4 18.4-1.4-1.4m0-15.6 1.4-1.4M2.8 21.2l1.4-1.4M17 12a5 5 0 1 1-10 0 5 5 0 0 1 10 0Z" />,
  thermometer: <path d="M14 14.8V5a2 2 0 0 0-4 0v9.8a4 4 0 1 0 4 0ZM12 8v9" />,
  wifi: <path d="M3 9a14 14 0 0 1 18 0m-15 4a9 9 0 0 1 12 0m-9 4a4 4 0 0 1 6 0m-3 3v.1" />,
  x: <path d="m6 6 12 12M18 6 6 18" />,
};

function Icon({ name, size = 18 }: { name: IconName; size?: number }) {
  return <svg aria-hidden="true" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">{icons[name]}</svg>;
}

const statusLabels: Record<Status, string> = {
  normal: "Online",
  warning: "Warning",
  critical: "Critical",
  offline: "Offline",
  stale: "Stale data",
  unknown: "Unknown",
  simulated: "Simulation",
};

function StatusBadge({ status, label }: { status: Status; label?: string }) {
  const icon: IconName = status === "normal" ? "check" : status === "offline" ? "x" : status === "stale" ? "clock" : status === "unknown" ? "info" : status === "simulated" ? "cube" : "alert";
  return <span className={`status-badge status-${status}`}><Icon name={icon} size={13} />{label || statusLabels[status]}</span>;
}

type NodeData = {
  id: string; name: string; floor: number; location: string; status: Status; updated: string;
  air: string; humidity: string; thermal: string; firmware: string; camera: string; x: number; y: number;
};

const nodes: NodeData[] = [
  { id: "N-01", name: "North Hall", floor: 2, location: "Floor 2 · North corridor", status: "critical", updated: "12 sec ago", air: "32.4°C", humidity: "41%", thermal: "68.2°C max", firmware: "v0.8.4", camera: "ESP-CAM-01", x: 28, y: 28 },
  { id: "N-02", name: "Lab East", floor: 2, location: "Floor 2 · Research lab", status: "warning", updated: "18 sec ago", air: "29.1°C", humidity: "46%", thermal: "42.7°C max", firmware: "v0.8.4", camera: "ESP-CAM-02", x: 65, y: 44 },
  { id: "N-03", name: "West Exit", floor: 1, location: "Floor 1 · West exit", status: "normal", updated: "8 sec ago", air: "23.2°C", humidity: "48%", thermal: "25.1°C max", firmware: "v0.8.3", camera: "ESP-CAM-03", x: 22, y: 65 },
  { id: "N-04", name: "Main Lobby", floor: 1, location: "Floor 1 · Main lobby", status: "stale", updated: "7 min ago", air: "24.0°C", humidity: "51%", thermal: "Unavailable", firmware: "v0.8.3", camera: "ESP-CAM-04", x: 51, y: 68 },
  { id: "N-05", name: "Storage", floor: 1, location: "Floor 1 · South storage", status: "offline", updated: "23 min ago", air: "Unavailable", humidity: "Unavailable", thermal: "Unavailable", firmware: "v0.8.1", camera: "Unassigned", x: 73, y: 76 },
];

const navItems: { id: string; label: string; icon: IconName }[] = [
  { id: "emergency", label: "Emergency Mode", icon: "alert" },
  { id: "nodes", label: "Node Information", icon: "node" },
  { id: "esp", label: "ESP32 Cameras", icon: "camera" },
  { id: "thermal", label: "Thermal Cameras", icon: "heat" },
  { id: "settings", label: "Settings & Configuration", icon: "settings" },
];

function PanelHeading({ eyebrow, title, action }: { eyebrow?: string; title: string; action?: React.ReactNode }) {
  return <div className="panel-heading"><div>{eyebrow && <div className="eyebrow">{eyebrow}</div>}<h2>{title}</h2></div>{action}</div>;
}

function ControlBar({ view2d, setView2d }: { view2d: boolean; setView2d: (v: boolean) => void }) {
  return <div className="control-bar" aria-label="Building view controls">
    <button aria-label="Zoom in" title="Zoom in"><Icon name="plus" /></button>
    <button aria-label="Zoom out" title="Zoom out"><Icon name="minus" /></button>
    <span />
    <button aria-label="Orbit view" title="Orbit view" disabled={view2d}><Icon name="orbit" /></button>
    <button aria-label="Pan view" title="Pan view"><Icon name="pan" /></button>
    <button className={view2d ? "active" : ""} onClick={() => setView2d(!view2d)} aria-pressed={view2d}>{view2d ? "3D" : "2D"}</button>
    <button aria-label="Fit view" title="Fit view"><Icon name="expand" /></button>
  </div>;
}

function BuildingModel({ selected, onSelect, immersive, onToggleImmersive }: { selected: string; onSelect: (id: string) => void; immersive: boolean; onToggleImmersive: () => void }) {
  const [floor, setFloor] = useState<1 | 2 | "all">("all");
  const [heatmap, setHeatmap] = useState(true);
  const [blockage, setBlockage] = useState(true);
  const [view2d, setView2d] = useState(false);
  const visible = nodes.filter((n) => floor === "all" || n.floor === floor);
  return <section className="panel building-panel">
    <PanelHeading eyebrow="LIVE MODEL · MOCK DATA" title="Building overview" action={<div className="monitoring-actions"><StatusBadge status="simulated" label="Prototype estimate" /><button className="fullscreen-button" onClick={onToggleImmersive} aria-label={immersive ? "Exit full screen monitoring" : "Enter full screen monitoring"}><Icon name={immersive ? "x" : "expand"} size={15} />{immersive ? "Exit full screen" : "Full screen"}</button></div>} />
    <div className="model-toolbar">
      <div className="segmented" aria-label="Select building floor">
        {(["all", 1, 2] as const).map((item) => <button key={item} className={floor === item ? "active" : ""} onClick={() => setFloor(item)}>{item === "all" ? "All floors" : `Floor ${item}`}</button>)}
      </div>
      <div className="overlay-toggles">
        <label><input type="checkbox" checked={heatmap} onChange={(e) => setHeatmap(e.target.checked)} /><span className="toggle" /><Icon name="heat" size={15} /> Estimated heatmap</label>
        <label><input type="checkbox" checked={blockage} onChange={(e) => setBlockage(e.target.checked)} /><span className="toggle" /><Icon name="route" size={15} /> Blockages</label>
      </div>
    </div>
    <div className={`building-canvas ${view2d ? "flat" : ""}`}>
      <div className="canvas-grid" />
      <div className="compass">N<br /><span>↑</span></div>
      <div className="floor-label floor-label-2">FLOOR 02</div>
      <div className="floor-label floor-label-1">FLOOR 01</div>
      <div className="floor floor-two">
        <div className="room room-a" /><div className="room room-b" /><div className="room room-c" />
        {heatmap && <><i className="heat-zone hz-critical" /><i className="heat-zone hz-warning" /></>}
      </div>
      <div className="floor floor-one">
        <div className="room room-d" /><div className="room room-e" /><div className="room room-f" />
        {blockage && <div className="blockage"><Icon name="x" size={14} /><span>Blocked estimate</span></div>}
      </div>
      <svg className="route-line" viewBox="0 0 100 100" preserveAspectRatio="none" aria-label="Prototype route">
        <path d="M28 29 L39 38 L50 56" className="route-ok" />
        <path d="M50 56 L63 65" className="route-unknown" />
        <path d="M63 65 L78 78" className="route-unavailable" />
      </svg>
      {visible.map((node) => <button key={node.id} className={`model-node marker-${node.status} ${selected === node.id ? "selected" : ""}`} style={{ left: `${node.x}%`, top: `${node.y}%` }} onClick={() => onSelect(node.id)} aria-label={`Select ${node.id}, ${node.name}, ${statusLabels[node.status]}`}>
        <span className="marker-core">{node.id.slice(-2)}</span><span className="marker-label"><strong>{node.id}</strong>{node.name}</span>
      </button>)}
      <ControlBar view2d={view2d} setView2d={setView2d} />
      <div className="model-legend">
        <span><i className="dot normal" />Normal</span><span><i className="dot warning" />Warning</span><span><i className="dot critical" />Critical</span><span><i className="dot stale" />Stale</span><span><i className="dot unknown" />Unknown / incomplete</span>
      </div>
    </div>
    <div className="prototype-note"><Icon name="info" size={16} /><span><strong>Research prototype only.</strong> Heat zones and route segments are estimates—not validated evacuation guidance or confirmed fire locations.</span></div>
  </section>;
}

function CameraVisual({ type = "regular", offline = false, label }: { type?: "regular" | "thermal"; offline?: boolean; label?: string }) {
  if (offline) return <div className="camera-visual offline-feed"><Icon name="wifi" size={26} /><strong>Feed unavailable</strong><span>Last frame retained for reference</span></div>;
  if (type === "thermal") return <div className="camera-visual thermal-feed"><div className="thermal-shape one" /><div className="thermal-shape two" /><div className="thermal-crosshair" /><span className="feed-label">{label || "THERMAL · MOCK FEED"}</span></div>;
  return <div className="camera-visual regular-feed"><div className="hallway-lines" /><div className="feed-crosshair" /><span className="feed-label">{label || "MOCK CAMERA FEED"}</span><span className="feed-time">14:32:08</span></div>;
}

function Alerts({ onSelect }: { onSelect: (id: string) => void }) {
  return <section className="panel alert-panel">
    <PanelHeading eyebrow="PRIORITY QUEUE" title="Active alerts" action={<button className="text-button">View all 4 <Icon name="chevron" size={14} /></button>} />
    <div className="alerts">
      <button className="alert-item critical-alert" onClick={() => onSelect("N-01")}><span className="alert-icon"><Icon name="alert" /></span><span><strong>High thermal reading</strong><small>N-01 · North Hall</small></span><time>12s</time></button>
      <button className="alert-item warning-alert" onClick={() => onSelect("N-02")}><span className="alert-icon"><Icon name="thermometer" /></span><span><strong>Air temperature elevated</strong><small>N-02 · Lab East</small></span><time>18s</time></button>
      <button className="alert-item stale-alert" onClick={() => onSelect("N-04")}><span className="alert-icon"><Icon name="clock" /></span><span><strong>Sensor data is stale</strong><small>N-04 · Main Lobby</small></span><time>7m</time></button>
    </div>
  </section>;
}

function SelectedNode({ node, onSelect }: { node: NodeData; onSelect: (id: string) => void }) {
  return <section className="panel node-detail">
    <PanelHeading eyebrow="SELECTED NODE" title={`${node.id} · ${node.name}`} action={<StatusBadge status={node.status} />} />
    <label className="node-picker"><span>Jump to node</span><select value={node.id} onChange={(e) => onSelect(e.target.value)}>{nodes.map((n) => <option key={n.id} value={n.id}>{n.id} — {n.name}</option>)}</select></label>
    <div className="metadata-row"><span><Icon name="building" size={15} />{node.location}</span><span><Icon name="clock" size={15} />Updated {node.updated}</span></div>
    {(node.status === "stale" || node.status === "offline") && <div className="data-warning"><Icon name="alert" size={16} /><span>{node.status === "stale" ? "Readings may no longer reflect current conditions." : "Node is offline. Values are unavailable and not assumed safe."}</span></div>}
    <div className="sensor-grid">
      <div className="sensor"><span><Icon name="thermometer" />Air temperature</span><strong>{node.air}</strong><small>Ambient sensor</small></div>
      <div className="sensor"><span><Icon name="humidity" />Humidity</span><strong>{node.humidity}</strong><small>Relative humidity</small></div>
      <div className="sensor thermal-sensor"><span><Icon name="heat" />Thermal surface</span><strong>{node.thermal}</strong><small>Surface max · separate from air</small></div>
    </div>
    <div className="node-camera">
      <div className="subheading"><span>Assigned camera · {node.camera}</span><StatusBadge status={node.status === "offline" ? "offline" : node.status === "stale" ? "stale" : "normal"} /></div>
      <CameraVisual offline={node.status === "offline"} />
    </div>
  </section>;
}

function RouteCard() {
  return <section className="panel route-card">
    <PanelHeading eyebrow="PROTOTYPE ESTIMATE" title="Route status" action={<StatusBadge status="unknown" label="Incomplete data" />} />
    <div className="route-steps">
      <div className="complete"><span><Icon name="check" size={14} /></span><strong>North Hall</strong><small>Clear estimate</small></div>
      <i /><div className="unknown-step"><span>?</span><strong>East stairwell</strong><small>Unknown · no node coverage</small></div>
      <i className="dashed" /><div className="unavailable"><span><Icon name="x" size={14} /></span><strong>West exit</strong><small>Unavailable segment</small></div>
    </div>
    <p><Icon name="info" size={15} />Not validated evacuation guidance. No route-to-sign control is connected.</p>
  </section>;
}

function SimulationCard() {
  const [active, setActive] = useState(true);
  return <section className="panel simulation-card">
    <PanelHeading eyebrow="SUPERVISED TESTING ONLY" title="Simulation workspace" action={<StatusBadge status="simulated" label={active ? "Demo active" : "Stopped"} />} />
    <p>Scenario controls alter this interface only. They do not activate alarms or physical devices.</p>
    <div className="simulation-controls"><select aria-label="Simulation scenario"><option>Thermal escalation · Floor 2</option><option>Node outage · Floor 1</option></select><button className="secondary-button" onClick={() => setActive(!active)}>{active ? "Stop demo" : "Start demo"}</button></div>
  </section>;
}

function EmergencyScreen({ immersive, onToggleImmersive }: { immersive: boolean; onToggleImmersive: () => void }) {
  const [selected, setSelected] = useState("N-01");
  const node = nodes.find((n) => n.id === selected) || nodes[0];
  return <div className="emergency-grid">
    <BuildingModel selected={selected} onSelect={setSelected} immersive={immersive} onToggleImmersive={onToggleImmersive} />
    <div className="right-stack"><Alerts onSelect={setSelected} /><SelectedNode node={node} onSelect={setSelected} /><RouteCard /><SimulationCard /></div>
  </div>;
}

function NodeCard({ node }: { node: NodeData }) {
  const [open, setOpen] = useState(false);
  return <article className="panel node-card">
    <button className="node-card-main" onClick={() => setOpen(!open)} aria-expanded={open}>
      <span className="node-identity">
        <span className={`node-avatar status-${node.status}`}><Icon name="node" /></span>
        <span className="node-title"><strong>{node.id} · {node.name}</strong><small>{node.location}</small></span>
      </span>
      <StatusBadge status={node.status} />
      <span className="node-reading"><small>Air</small><strong>{node.air}</strong></span>
      <span className="node-reading"><small>Humidity</small><strong>{node.humidity}</strong></span>
      <span className="node-reading"><small>Thermal surface</small><strong>{node.thermal}</strong></span>
      <span className="node-update"><small>Last update</small><strong>{node.updated}</strong></span>
      <span className={`expand-icon ${open ? "open" : ""}`}><Icon name="chevron" /></span>
    </button>
    {open && <div className="node-expanded">
      <div><span>Firmware</span><strong>{node.firmware}</strong></div><div><span>Assigned camera</span><strong>{node.camera}</strong></div><div><span>Node address</span><strong>192.168.4.{20 + Number(node.id.slice(-1))}</strong></div>
      <div className="test-controls"><span><Icon name="sliders" size={16} /><span><strong>Supervised test controls</strong><small>Does not control evacuation hardware</small></span></span><button className="secondary-button">Open test panel</button></div>
    </div>}
  </article>;
}

function NodesScreen() {
  const [query, setQuery] = useState("");
  const filtered = useMemo(() => nodes.filter((n) => `${n.id} ${n.name} ${n.location}`.toLowerCase().includes(query.toLowerCase())), [query]);
  return <div className="screen">
    <div className="screen-heading"><div><span className="eyebrow">FLEET MONITORING · MOCK DATA</span><h1>Node Information</h1><p>Search, inspect, and verify Raspberry Pi sensor nodes across the research environment.</p></div><div className="summary-chips"><StatusBadge status="normal" label="3 connected" /><StatusBadge status="warning" label="2 require review" /></div></div>
    <div className="list-toolbar"><label className="search-box"><Icon name="search" /><input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search node, location, or ID…" /></label><button className="secondary-button"><Icon name="sliders" size={16} /> Filters</button></div>
    <div className="node-list-header"><span>Node</span><span>Status</span><span>Air</span><span>Humidity</span><span>Thermal surface</span><span>Last update</span><span /></div>
    <div className="node-list">{filtered.map((node) => <NodeCard key={node.id} node={node} />)}</div>
  </div>;
}

const cameraData = [
  { id: "ESP-CAM-01", node: "N-01 · North Hall", status: "normal" as Status, time: "14:32:08 · 12 sec ago", match: "Experimental match: printed fire image · 82%", type: "regular" as const },
  { id: "ESP-CAM-02", node: "N-02 · Lab East", status: "warning" as Status, time: "14:32:02 · 18 sec ago", match: "No test-image match", type: "regular" as const },
  { id: "ESP-CAM-03", node: "N-03 · West Exit", status: "normal" as Status, time: "14:32:12 · 8 sec ago", match: "No test-image match", type: "regular" as const },
  { id: "ESP-CAM-04", node: "N-04 · Main Lobby", status: "stale" as Status, time: "14:25:14 · 7 min ago", match: "Result stale · do not rely on", type: "regular" as const },
  { id: "ESP-CAM-05", node: "Unassigned", status: "offline" as Status, time: "Last seen 23 min ago", match: "Recognition unavailable", type: "regular" as const },
  { id: "ESP-CAM-06", node: "Bench test rig", status: "simulated" as Status, time: "Recorded test frame", match: "Experimental match: printed smoke image · 61%", type: "regular" as const },
];

function CameraCard({ camera }: { camera: typeof cameraData[number] }) {
  return <article className="panel camera-card">
    <CameraVisual offline={camera.status === "offline"} label={camera.status === "simulated" ? "RECORDED TEST IMAGE" : undefined} />
    <div className="camera-card-body"><div className="camera-title"><div><strong>{camera.id}</strong><span>{camera.node}</span></div><StatusBadge status={camera.status} /></div>
      <div className="timestamp"><Icon name="clock" size={14} />{camera.time}</div>
      <div className={`recognition ${camera.match.includes("printed") ? "test-match" : ""}`}><Icon name="eye" size={16} /><span><strong>Recognition result</strong>{camera.match}</span></div>
    </div>
  </article>;
}

function CamerasScreen() {
  return <div className="screen">
    <div className="screen-heading"><div><span className="eyebrow">VISUAL MONITORING · MOCK DATA</span><h1>ESP32 Cameras</h1><p>Live snapshots and experimental image-recognition test results.</p></div><StatusBadge status="warning" label="1 stale · 1 offline" /></div>
    <div className="notice-banner"><Icon name="info" /><span><strong>Experimental test-image matching</strong>Printed-image matches are research test results, not real fire detection or verified emergency events.</span></div>
    <div className="camera-grid">{cameraData.map((camera) => <CameraCard key={camera.id} camera={camera} />)}</div>
  </div>;
}

const thermalData = [
  { id: "THERM-01", node: "N-01 · North Hall", status: "critical" as Status, current: "54.8°C", min: "21.0°", max: "68.2°", time: "12 sec ago" },
  { id: "THERM-02", node: "N-02 · Lab East", status: "warning" as Status, current: "38.6°C", min: "20.8°", max: "42.7°", time: "18 sec ago" },
  { id: "THERM-03", node: "N-03 · West Exit", status: "normal" as Status, current: "24.4°C", min: "20.2°", max: "25.1°", time: "8 sec ago" },
  { id: "THERM-04", node: "N-04 · Main Lobby", status: "stale" as Status, current: "Unavailable", min: "—", max: "—", time: "7 min ago" },
  { id: "THERM-05", node: "N-05 · Storage", status: "offline" as Status, current: "Unavailable", min: "—", max: "—", time: "23 min ago" },
];

function ThermalScreen() {
  return <div className="screen">
    <div className="screen-heading"><div><span className="eyebrow">THERMAL SURFACE MONITORING · MOCK DATA</span><h1>Thermal Cameras</h1><p>Surface temperature measurements linked to sensor nodes.</p></div><StatusBadge status="critical" label="1 critical reading" /></div>
    <div className="notice-banner neutral"><Icon name="thermometer" /><span><strong>Surface measurements</strong>Thermal camera readings represent estimated surface temperature and are distinct from ambient air temperature.</span></div>
    <div className="thermal-grid">{thermalData.map((item) => <article className="panel thermal-card" key={item.id}>
      <CameraVisual type="thermal" offline={item.status === "offline" || item.status === "stale"} />
      <div className="thermal-scale"><span>{item.max}</span><i /><span>{item.min}</span></div>
      <div className="camera-card-body"><div className="camera-title"><div><strong>{item.id}</strong><span>{item.node}</span></div><StatusBadge status={item.status} /></div>
        <div className="thermal-readings"><span><small>Current surface</small><strong>{item.current}</strong></span><span><small>Frame maximum</small><strong>{item.max}</strong></span></div>
        <div className="timestamp"><Icon name="clock" size={14} />Updated {item.time}{item.status === "stale" && " · data not current"}</div>
      </div>
    </article>)}</div>
  </div>;
}

function Field({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return <label className="field"><span>{label}</span><input defaultValue={value} />{hint && <small>{hint}</small>}</label>;
}

function SettingsScreen() {
  const [saved, setSaved] = useState(false);
  const [confirm, setConfirm] = useState(false);
  return <div className="screen settings-screen">
    <div className="screen-heading"><div><span className="eyebrow">LOCAL PROTOTYPE CONFIGURATION</span><h1>Settings & Configuration</h1><p>Manage registered devices, camera assignments, and display thresholds.</p></div>{saved && <StatusBadge status="normal" label="Changes saved locally" />}</div>
    <div className="settings-grid">
      <section className="panel settings-section"><PanelHeading eyebrow="DEVICES" title="Registration & discovery" action={<button className="secondary-button"><Icon name="search" size={15} /> Scan network</button>} />
        <p>Device information and local network status. Discovery does not configure physical outputs.</p>
        <div className="device-row"><span className="device-icon"><Icon name="cube" /></span><span><strong>Raspberry Pi Controller</strong><small>192.168.4.1 · GaKuna Hub</small></span><StatusBadge status="normal" /></div>
        <div className="device-row"><span className="device-icon"><Icon name="node" /></span><span><strong>5 registered sensor nodes</strong><small>3 online · 1 stale · 1 offline</small></span><button className="text-button">Manage <Icon name="chevron" size={14} /></button></div>
      </section>
      <section className="panel settings-section"><PanelHeading eyebrow="MAPPING" title="Camera assignments" />
        <p>Link camera records to monitored nodes for operator reference.</p>
        <label className="assignment"><span>ESP-CAM-01</span><select defaultValue="N-01"><option>N-01 · North Hall</option><option>N-02 · Lab East</option></select><StatusBadge status="normal" label="Valid" /></label>
        <label className="assignment"><span>ESP-CAM-05</span><select defaultValue=""><option value="">Unassigned</option><option>N-05 · Storage</option></select><StatusBadge status="warning" label="Assignment needed" /></label>
      </section>
      <section className="panel settings-section thresholds"><PanelHeading eyebrow="DISPLAY ONLY" title="Monitoring thresholds" />
        <p>Thresholds change interface emphasis only. They do not trigger an alarm or automatic emergency activation.</p>
        <div className="field-grid"><Field label="Air temperature warning" value="28" hint="°C · must be below critical" /><Field label="Air temperature critical" value="32" hint="°C" /><Field label="Data stale after" value="120" hint="seconds" /><Field label="Offline after" value="600" hint="seconds" /></div>
        <div className="validation-message"><Icon name="check" size={16} />Thresholds are valid. Warning remains below critical.</div>
      </section>
      <section className="panel settings-section danger-section"><PanelHeading eyebrow="SYSTEM" title="Consequential changes" />
        <p>Removing a device deletes its local assignment and history from this prototype.</p>
        <button className="danger-button" onClick={() => setConfirm(true)}><Icon name="x" size={16} /> Remove offline node N-05</button>
      </section>
    </div>
    <div className="save-bar"><span><Icon name="info" size={16} />Changes apply to this local research interface.</span><button className="primary-button" onClick={() => { setSaved(true); setTimeout(() => setSaved(false), 3000); }}><Icon name="check" size={16} />Save configuration</button></div>
    {confirm && <div className="modal-backdrop" role="presentation"><div className="confirm-dialog" role="alertdialog" aria-modal="true" aria-labelledby="confirm-title"><span className="dialog-icon"><Icon name="alert" /></span><h2 id="confirm-title">Remove N-05 from this prototype?</h2><p>This removes its local registration and camera assignment. No physical device will be controlled.</p><div><button className="secondary-button" onClick={() => setConfirm(false)}>Cancel</button><button className="danger-button" onClick={() => setConfirm(false)}>Confirm removal</button></div></div></div>}
  </div>;
}

function App() {
  const [tab, setTab] = useState("emergency");
  const [mobileNav, setMobileNav] = useState(false);
  const [lightMode, setLightMode] = useState(false);
  const [immersive, setImmersive] = useState(false);
  useEffect(() => {
    const handleEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") setImmersive(false);
    };
    window.addEventListener("keydown", handleEscape);
    return () => window.removeEventListener("keydown", handleEscape);
  }, []);
  const activeItem = navItems.find((item) => item.id === tab) || navItems[0];
  return <div className={`app-shell ${lightMode ? "light" : ""} ${immersive ? "immersive" : ""}`}>
    <header className="topbar">
      <div className="brand"><strong>GaKuna</strong></div>
      <div className="top-actions">
        <div className="top-status"><span><i className="live-dot" />System connected</span><span><Icon name="clock" size={15} />Freshness: 12 sec</span><span className="clock">14:32:20</span></div>
        <button className="theme-toggle" onClick={() => setLightMode(!lightMode)} aria-label={`Switch to ${lightMode ? "dark" : "light"} mode`} title={`Switch to ${lightMode ? "dark" : "light"} mode`}>
          <Icon name={lightMode ? "moon" : "sun"} size={17} />
        </button>
      </div>
      <button className="mobile-menu" onClick={() => setMobileNav(!mobileNav)} aria-label="Toggle navigation"><Icon name="menu" /></button>
    </header>
    <nav className={`main-nav ${mobileNav ? "open" : ""}`} aria-label="Primary navigation">
      {navItems.map((item) => <button key={item.id} className={tab === item.id ? "active" : ""} onClick={() => { setTab(item.id); setMobileNav(false); setImmersive(false); }}><Icon name={item.icon} /><span>{item.label}</span>{item.id === "emergency" && <i>3</i>}</button>)}
    </nav>
    <div className="mobile-section-title"><Icon name={activeItem.icon} /><span>{activeItem.label}</span></div>
    <main>
      {tab === "emergency" && <EmergencyScreen immersive={immersive} onToggleImmersive={() => setImmersive(!immersive)} />}
      {tab === "nodes" && <NodesScreen />}
      {tab === "esp" && <CamerasScreen />}
      {tab === "thermal" && <ThermalScreen />}
      {tab === "settings" && <SettingsScreen />}
    </main>
    <footer><span>GaKuna Research Prototype · Local network</span><span><Icon name="info" size={14} />Monitoring interface only — no automatic emergency activation or verified physical outputs</span></footer>
  </div>;
}

export default App;
