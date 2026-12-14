# GaKuna UI Translation Guide

Use this document as the design and behavior prompt when translating the GaKuna interface into another application architecture. Preserve the product meaning, interaction model, safety language, and visual hierarchy. Adapt component syntax, routing, state management, and data access to the target codebase rather than copying React implementation details verbatim.

## Product Context

GaKuna is a Raspberry Pi-based building monitoring and evacuation research prototype for desktop and laptop operators. Its primary purpose is to help an operator:

1. Identify affected monitoring nodes quickly.
2. Verify sensor readings and data freshness.
3. Inspect ESP32 and thermal camera feeds.
4. Review estimated heatmap, blockage, and prototype route information.
5. Distinguish current, stale, offline, unknown, incomplete, and simulated data.

Emergency Mode is a monitoring workspace. It does not activate emergencies, control physical devices, or automatically control evacuation signs.

## Current Source of Truth

- `src/App.tsx`: application state, screen composition, mock data, reusable UI components, and interactions.
- `src/index.css`: visual tokens, light and dark themes, responsive behavior, fullscreen monitoring layout, and component styling.
- `src/main.tsx`: application entry point.

When porting, use the existing implementation as behavioral reference and this guide as the design contract.

## Visual Direction

The interface should feel like a calm, modern control-room product rather than a neon science-fiction dashboard.

- Use Rethink Sans or a similar geometric humanist sans-serif.
- Prefer charcoal, graphite, muted slate-blue, and restrained semantic colors.
- Avoid excessive glow, bloom, saturated cyan, animated decoration, or noisy backgrounds.
- Use rounded cards and controls with approximately 8–14 px corner radii.
- Use subtle 1 px borders and soft shadows to separate surfaces.
- Keep information density high but maintain clear grouping and generous internal spacing.
- Use icons together with text for important statuses. Never communicate status by color alone.
- Keep camera imagery and thermal feeds visually distinct from ordinary UI surfaces.

## Theme Tokens

Map these semantic roles to the target design-token system. Exact values may be adjusted for accessibility or platform conventions.

### Dark theme

```text
page background: #0c0e12
primary surface: #14171c
secondary surface: #181c22
raised/control surface: #20252c
border: #2b3038
soft divider: #22272e
primary text: #f1f3f5
secondary text: #9ba3ad
subtle text: #6f7883
accent/slate blue: #91a9c4
normal: #79b89f
warning: #d8aa67
critical: #dc7377
simulation: #a99bc4
```

### Light theme

```text
page background: #f3f5f7
primary surface: #ffffff
secondary surface: #f8f9fa
raised/control surface: #e9edf1
border: #d9dee4
soft divider: #e8ebef
primary text: #1d232b
secondary text: #3f4954
subtle text: #59646f
accent/slate blue: #58728f
normal: #347c62
warning: #9a681e
critical: #b8474d
simulation: #725e98
```

All inherited text in light mode must explicitly resolve to the light theme's dark foreground. Do not allow text to inherit the dark theme's light foreground.

## Application Shell

The standard desktop shell contains:

1. A 64 px top bar with the `GaKuna` wordmark only.
2. System connection status, data freshness, current time, and theme toggle on the right.
3. A horizontal five-item primary navigation bar.
4. The active screen content.
5. A compact footer clarifying that this is a local research prototype without automatic emergency activation or verified physical outputs.

Primary navigation:

- Emergency Mode
- Node Information
- ESP32 Cameras
- Thermal Cameras
- Settings & Configuration

On small screens, replace the horizontal navigation with a menu button and a compact active-screen title.

## Reusable Components

Translate these conceptual components into the target architecture:

### StatusBadge

Inputs:

- semantic status: normal, warning, critical, offline, stale, unknown, or simulated
- optional custom label

Requirements:

- Icon and text must always be present.
- Use a rounded pill shape.
- Maintain readable contrast in both themes.
- Unknown should use a dashed treatment where supported.

### AlertItem

Displays severity icon, alert title, associated node/location, and elapsed time. Selecting it updates the selected node in Emergency Mode.

### NodeCard / NodeRow

Displays node identity, connection status, air temperature, humidity, thermal surface reading, and last update. Expanding it shows firmware, camera assignment, network address, and clearly separated supervised test controls.

### CameraFeed

Supports standard, thermal, stale, and offline presentations. Offline feeds must say that the feed is unavailable. Retained frames must not appear current.

### ModelControlBar

Includes zoom in, zoom out, orbit, pan, 2D/3D toggle, and fit-view controls. Controls must have accessible names and keyboard focus.

### PanelHeading

Supports an optional eyebrow label, title, and trailing action/status area.

## Screen Specifications

### 1. Emergency Mode

Desktop uses an approximately 50/50 layout.

Left:

- Interactive two-floor isometric building schematic.
- Five selectable, labeled nodes.
- Floor selection for all floors, Floor 1, and Floor 2.
- Zoom, orbit, pan, fit-view, and 2D fallback controls.
- Estimated heatmap and blockage overlay toggles.
- Visible legend for normal, warning, critical, stale, unknown, and incomplete states.
- Prototype route segments that distinguish clear estimate, unknown/no coverage, and unavailable segments.

Right:

- Priority alerts.
- Selected node identity, status, location, and last update.
- Air temperature, humidity, and thermal surface readings.
- Assigned camera preview.
- Prototype route status.
- Supervised simulation workspace.

Interaction:

- Selecting a node on the building updates the node details.
- Selecting a node through the node selector or alert updates the building selection.
- Missing or stale values must never look safe or current.
- Thermal surface temperature must remain distinct from ambient air temperature.

Mandatory language:

- Heatmaps and routes are prototype estimates.
- Routes are not validated evacuation guidance.
- Heat zones are not confirmed fire locations.
- Simulation controls alter the interface only.
- No route-to-sign control is connected.

#### Immersive monitoring mode

Emergency Mode includes an in-page fullscreen control.

- Do not invoke the browser Fullscreen API.
- Hide the app header, navigation, mobile title, and footer.
- Fill the viewport without browser permission prompts.
- At 1920×1080, keep the building model and all right-side monitoring panels visible without page scrolling.
- Maintain the balanced two-column layout.
- Keep an `Exit full screen` control visible.
- Escape exits immersive mode.
- At narrower widths, allow a vertically scrollable single-column fallback.

### 2. Node Information

- Search nodes by ID, name, or location.
- Use a properly aligned table-like list on desktop.
- Columns: Node, Status, Air, Humidity, Thermal Surface, Last Update, Expand.
- The icon and node name belong to one identity cell; do not allow them to shift subsequent columns.
- Use cards or stacked rows on smaller screens.
- Expansion content must remain visually distinct from the monitoring row.
- Label supervised test controls and clarify that they do not control evacuation hardware.

### 3. ESP32 Cameras

- Responsive camera card grid.
- Each card includes camera ID, assigned node, feed/snapshot, connection status, timestamp, and recognition result.
- Show explicit stale and offline states.
- Printed-image recognition results must be labeled as experimental test-image matches.
- A printed fire-image match is not real fire detection or a verified emergency event.

### 4. Thermal Cameras

- Responsive thermal card grid.
- Each card includes linked node, thermal feed, temperature scale, current surface temperature, frame maximum, status, and timestamp.
- Keep thermal surface measurements distinct from ambient air temperature.
- Show explicit stale and offline states.

### 5. Settings & Configuration

Group settings into:

- Device registration and local discovery.
- Camera assignments.
- Display-only monitoring thresholds.
- Consequential device changes.

Requirements:

- Include device information in this screen rather than adding a separate Devices tab.
- Validate threshold relationships.
- Show clear save feedback.
- Ask for confirmation before device removal.
- Clarify that display thresholds do not trigger alarms or automatic emergency activation.
- Clarify that discovery and configuration do not verify or control physical outputs.

## Responsive Behavior

### Large desktop / 1080p

- Use the balanced Emergency Mode layout.
- Keep dense tables and three-column camera grids where space allows.
- Optimize immersive mode to show all monitoring information at once.

### Laptop / medium width

- Preserve the two-column Emergency Mode layout while readable.
- Camera and thermal grids may reduce to two columns.
- Node table columns must remain aligned and truncate long values gracefully.

### Small screen

- Stack Emergency Mode panels vertically.
- Replace desktop navigation with a menu.
- Use a simplified node selector in the selected-node panel.
- Stack sensor cards into two columns, with thermal spanning the row when needed.
- Camera and thermal grids become one column.
- Route steps become vertical.
- Settings become one column.
- Do not hide safety-critical status, freshness, or exit controls.

## Accessibility

- All interactive elements must be reachable by keyboard.
- Use visible focus rings.
- Buttons must have accessible names.
- Use `aria-pressed` for toggle controls and `aria-expanded` for expandable rows.
- Use a real alert dialog pattern for consequential confirmation.
- Do not rely on animation to explain state.
- Do not rely on color alone.
- Maintain strong contrast in both themes.
- Respect reduced-motion preferences if motion is added later.

## Data and State Contract

The current interface uses representative local mock data. A target implementation may connect real data, but it must preserve these states:

- normal/current
- warning
- critical
- stale
- offline
- unknown/incomplete
- simulated

Recommended node shape:

```ts
type NodeStatus =
  | "normal"
  | "warning"
  | "critical"
  | "offline"
  | "stale"
  | "unknown"
  | "simulated";

type MonitoringNode = {
  id: string;
  name: string;
  floor: number;
  location: string;
  status: NodeStatus;
  updatedAt: string | Date;
  airTemperature: number | null;
  humidity: number | null;
  thermalSurfaceMax: number | null;
  firmware: string | null;
  cameraId: string | null;
  modelPosition: { x: number; y: number };
};
```

Do not convert `null`, stale, or offline readings into safe-looking defaults. Display `Unavailable`, `Unknown`, or the retained timestamp as appropriate.

## Architecture Translation Instructions

When implementing this UI in another architecture:

1. Identify the target system's existing layout, routing, tokens, icon library, form primitives, dialog primitives, and data-fetching conventions.
2. Reuse those established primitives rather than introducing a parallel UI framework.
3. Keep monitoring state separate from supervised simulation state.
4. Keep selected-node state shared between model markers, alerts, and node details.
5. Model status as semantic data, not CSS class names.
6. Derive visual badges and messaging from semantic status.
7. Keep theme values in the target token/theme layer.
8. Keep immersive-mode state at the shell or Emergency Mode layout boundary so it can hide global chrome cleanly.
9. Keep camera feed rendering behind a reusable abstraction so live streams, snapshots, stale frames, and offline placeholders can share a stable card layout.
10. Preserve existing backend and device behavior. Do not invent device control, automatic activation, validated routing, or physical output integrations.

## Acceptance Checklist

- [ ] Five navigation screens are present.
- [ ] Dark and light modes both have readable contrast.
- [ ] Emergency Mode selection is synchronized across model, alerts, and details.
- [ ] Fullscreen monitoring is immersive in-page mode with visible exit and Escape support.
- [ ] All Emergency Mode panels fit together on a 1920×1080 display.
- [ ] Node table headers and values align correctly.
- [ ] Stale, offline, unknown, and incomplete data cannot be mistaken for current safe data.
- [ ] Air temperature and thermal surface temperature are distinct.
- [ ] Experimental camera recognition is not presented as real fire detection.
- [ ] Route and heatmap outputs are labeled as prototype estimates.
- [ ] Simulation controls are clearly separated from monitoring.
- [ ] Consequential settings changes require confirmation.
- [ ] Keyboard focus and accessible labels are present.
- [ ] Responsive layouts preserve important status and freshness information.
