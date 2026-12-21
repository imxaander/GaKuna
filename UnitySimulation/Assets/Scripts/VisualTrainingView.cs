using System.Linq;
using Newtonsoft.Json.Linq;
using Unity.InferenceEngine;
using Unity.MLAgents;
using Unity.MLAgents.Policies;
using UnityEngine;
using UnityEngine.Rendering;

namespace GaKuna.Simulation
{
    [RequireComponent(typeof(RoutingAgent))]
    public sealed class VisualTrainingView : MonoBehaviour
    {
        private static readonly Color Clear = new Color32(78, 207, 169, 255);
        private static readonly Color Unknown = new Color32(255, 194, 89, 255);
        private static readonly Color Blocked = new Color32(251, 104, 103, 255);
        private static readonly Color HiddenBlock = new Color32(244, 110, 210, 255);
        private static readonly Color Traversed = new Color32(102, 178, 255, 255);
        private static readonly Vector3 Focus = new(6, 1.35f, 3);
        private RoutingAgent agent;
        private Camera view;
        private Material lineMaterial;
        private Material propMaterial;
        private GameObject groundFloor, upperFloor;
        private GameObject[] flights;
        private Renderer traveler;
        private LineRenderer[] edges;
        private LineRenderer trail;
        private Renderer[] obstacles, hotspots, sensors;
        private BehaviorParameters behavior;
        private ModelAsset smokeModel;
        private MaterialPropertyBlock tint;
        private bool autoplay, decisionPending;
        private int requestEpisode, requestDecisions, preset, startIndex, policyMode;
        private float nextDecisionAt;
        private static readonly string[] Modes = { "PPO smoke", "Heuristic", "Manual" };
        private bool showTruth;
        private bool orbiting;
        private float yaw = 215, pitch = 31, zoom = 7.5f;
        private int drawnEpisode = -1, drawnDecisions = -1;
        private bool drawnTruth;
        private int floorFilter, drawnFloor = -1;
        private Vector2 panelScroll;
        private GUIStyle wrapped;
        private DecisionPresets decisions;
        private JObject decision, initial, observation;
        private int caseIndex, phase, focusNode;
        private float PanelWidth => Mathf.Clamp(Screen.width * 0.32f, 245, 380);

        private void Start()
        {
            if (SystemInfo.graphicsDeviceType == GraphicsDeviceType.Null)
            {
                enabled = false;
                return;
            }
            agent = GetComponent<RoutingAgent>();
            behavior = GetComponent<BehaviorParameters>();
            view = Camera.main;
            groundFloor = GameObject.Find("Floor 1");
            upperFloor = GameObject.Find("Floor 2");
            flights = new[] { "Left stair flight", "Middle stair flight", "Right stair flight" }
                .Select(GameObject.Find).ToArray();
            lineMaterial = new Material(Shader.Find("Sprites/Default"));
            propMaterial = new Material(Shader.Find("Standard"));
            tint = new MaterialPropertyBlock();
            edges = agent.Graph.Edges.Select(edge =>
            {
                var line = Line(edge.Id, 0.09f);
                line.positionCount = 2;
                line.SetPosition(0, Point(edge.First, 0.18f));
                line.SetPosition(1, Point(edge.Second, 0.18f));
                return line;
            }).ToArray();
            trail = Line("Agent’s traversed route", 0.15f);
            obstacles = agent.Graph.Edges.Select(edge =>
            {
                Vector3 first = Point(edge.First, 0.27f), last = Point(edge.Second, 0.27f);
                var marker = Prop("Obstacle: " + edge.Id, PrimitiveType.Cube, (first + last) / 2,
                    new Vector3(0.54f, 0.44f, 0.24f));
                Vector3 direction = Vector3.ProjectOnPlane(last - first, Vector3.up);
                if (direction.sqrMagnitude > 0.001f) marker.transform.rotation = Quaternion.LookRotation(direction);
                return marker;
            }).ToArray();
            sensors = agent.Graph.Sensors.Select(index => Prop("Temperature: " + agent.Graph.Ids[index],
                PrimitiveType.Cylinder, Point(index, 0.08f), new Vector3(0.57f, 0.045f, 0.57f))).ToArray();
            hotspots = agent.Graph.Sensors.Select(index => Prop("Synthetic hotspot: " + agent.Graph.Ids[index],
                PrimitiveType.Sphere, Point(index, 0.49f), new Vector3(0.32f, 0.69f, 0.32f))).ToArray();
            traveler = GetComponent<Renderer>();
            if (traveler != null) traveler.material.color = Traversed;
            if (!Academy.Instance.IsCommunicatorOn)
            {
                Destroy(GetComponent<DecisionRequester>());
                smokeModel = Resources.Load<ModelAsset>("GaKunaGraphRoutingDemo");
                showTruth = true;
                SetMode(smokeModel != null ? 0 : 1);
                agent.SelectDemo(preset, startIndex);
                SelectDecision(0, 1);
#if UNITY_STANDALONE_WIN && !UNITY_EDITOR
                if (System.Environment.GetCommandLineArgs().Contains("--capture-sign-demo"))
                    StartCoroutine(CaptureSigns());
#endif
            }
        }

#if UNITY_STANDALONE_WIN && !UNITY_EDITOR
        private System.Collections.IEnumerator CaptureSigns()
        {
            Application.runInBackground = true;
            yield return new WaitForSecondsRealtime(1);
            string folder = System.IO.Path.Combine(Application.persistentDataPath, "SignDemo");
            System.IO.Directory.CreateDirectory(folder);
            Debug.Log("Sign captures: " + folder);
            for (int i = 0; i < decisions.Cases.Count; i++)
            {
                var entry = decisions.Cases[i];
                for (int j = 0; j < ((JArray)entry["frames"]).Count; j++)
                {
                    SelectDecision(i, j);
                    yield return null;
                    yield return new WaitForEndOfFrame();
                    Texture2D image = ScreenCapture.CaptureScreenshotAsTexture();
                    System.IO.File.WriteAllBytes(System.IO.Path.Combine(folder, $"{entry["id"]}-{j}.png"), image.EncodeToPNG());
                    Destroy(image);
                }
            }
            Application.Quit();
        }
#endif

        private Renderer Prop(string label, PrimitiveType shape, Vector3 position, Vector3 scale)
        {
            var prop = GameObject.CreatePrimitive(shape);
            prop.name = label;
            prop.transform.SetParent(transform.parent, false);
            prop.transform.position = position;
            prop.transform.localScale = scale;
            Destroy(prop.GetComponent<Collider>());
            var renderer = prop.GetComponent<Renderer>();
            renderer.sharedMaterial = propMaterial;
            return renderer;
        }

        private void Paint(Renderer renderer, Color color)
        {
            tint.SetColor("_Color", color);
            renderer.SetPropertyBlock(tint);
        }

        private void SetMode(int mode)
        {
            policyMode = mode;
            if (mode == 0)
            {
                behavior.Model = smokeModel;
                behavior.BehaviorType = BehaviorType.InferenceOnly;
            }
            else behavior.BehaviorType = BehaviorType.HeuristicOnly;
            autoplay = false;
        }

        private void RequestStep(int option = -1)
        {
            if (decisionPending) return;
            decisionPending = true;
            requestEpisode = agent.EpisodeNumber;
            requestDecisions = agent.Decisions;
            nextDecisionAt = Time.unscaledTime + 0.6f;
            if (option < 0) agent.RequestDemoDecision();
            else agent.QueueManualChoice(option);
        }

        private LineRenderer Line(string label, float width)
        {
            var lineObject = new GameObject(label);
            lineObject.transform.SetParent(transform, false);
            var line = lineObject.AddComponent<LineRenderer>();
            line.sharedMaterial = lineMaterial;
            line.useWorldSpace = true;
            line.positionCount = 0;
            line.widthMultiplier = width;
            line.shadowCastingMode = ShadowCastingMode.Off;
            line.receiveShadows = false;
            return line;
        }

        private Vector3 Point(int index, float lift) => agent.Graph.Position(index) + Vector3.up * lift;
        private bool FloorVisible(int floor) => floorFilter == 0 || floor == floorFilter;

        private void LateUpdate()
        {
            float viewport = Mathf.Max(0.3f, 1 - PanelWidth / Screen.width);
            view.rect = new Rect(0, 0, viewport, 1);
            view.orthographicSize = zoom;
            var orbit = Quaternion.Euler(pitch, yaw, 0);
            view.transform.SetPositionAndRotation(Focus - orbit * Vector3.forward * 20, orbit);
            if (decision != null)
            {
                return;
            }
            if (agent.Snapshot == null) return;
            if (decisionPending && (agent.EpisodeNumber != requestEpisode || agent.Decisions != requestDecisions))
            {
                decisionPending = false;
                if (agent.EpisodeNumber != requestEpisode) autoplay = false;
            }
            if (agent.DemoActive && autoplay && Time.unscaledTime >= nextDecisionAt) RequestStep();
            if (drawnEpisode == agent.EpisodeNumber && drawnDecisions == agent.Decisions &&
                drawnTruth == showTruth && drawnFloor == floorFilter)
                return;

            groundFloor.SetActive(FloorVisible(1));
            upperFloor.SetActive(FloorVisible(2));
            foreach (var flight in flights) flight.SetActive(floorFilter == 0);
            if (traveler != null) traveler.enabled = FloorVisible(agent.Graph.Points[agent.Current].Floor);
            for (int i = 0; i < edges.Length; i++)
            {
                var edge = agent.Graph.Edges[i];
                edges[i].enabled = FloorVisible(agent.Graph.Points[edge.First].Floor) &&
                    FloorVisible(agent.Graph.Points[edge.Second].Floor);
                string observation = (string)agent.Snapshot["segments"][edge.Id];
                bool hidden = showTruth && observation != "blocked" && agent.IsTrueBlock(edge.Id);
                Color color = hidden ? HiddenBlock : observation == "blocked" ? Blocked
                    : observation == "clear" ? Clear : Unknown;
                edges[i].startColor = edges[i].endColor = color;
                obstacles[i].enabled = edges[i].enabled && (hidden || observation == "blocked");
                Paint(obstacles[i], color);
            }
            for (int i = 0; i < sensors.Length; i++)
            {
                int index = agent.Graph.Sensors[i];
                string id = agent.Graph.Ids[index];
                bool visible = FloorVisible(agent.Graph.Points[index].Floor);
                double? air = BuildingGraph.Reading(agent.Snapshot, id, "air");
                double? thermal = BuildingGraph.Reading(agent.Snapshot, id, "thermal");
                float heat = Mathf.Max((float)((air.GetValueOrDefault(25) - 25) / 20),
                    (float)((thermal.GetValueOrDefault(30) - 30) / 50));
                sensors[i].enabled = visible;
                Paint(sensors[i], air.HasValue || thermal.HasValue ? Color.Lerp(Clear, Blocked, heat) : Color.gray);
                hotspots[i].enabled = visible && showTruth && agent.IsTrueHotspot(id);
                Paint(hotspots[i], new Color32(255, 133, 37, 255));
            }
            trail.positionCount = agent.Trail.Count;
            trail.enabled = floorFilter == 0;
            trail.startColor = trail.endColor = Traversed;
            trail.SetPositions(agent.Trail.Select(index => Point(index, 0.27f)).ToArray());
            (drawnEpisode, drawnDecisions, drawnTruth, drawnFloor) =
                (agent.EpisodeNumber, agent.Decisions, showTruth, floorFilter);
        }

        private void SelectDecision(int scenario, int step)
        {
            decisions ??= new DecisionPresets();
            if (decision == null || scenario != caseIndex)
                focusNode = System.Array.IndexOf(decisions.Nodes.ToArray(), "node_22");
            autoplay = false;
            caseIndex = scenario;
            phase = step;
            floorFilter = 0;
            var entry = decisions.Cases[scenario];
            observation = (JObject)entry["frames"][step]["snapshot"];
            initial = decisions.Run(scenario, 0);
            decision = step == 0 ? initial : decisions.Run(scenario, 1);
            signFaces = decisions.SignFaces(scenario, step, decision);
            DrawDecision();
            for (int i = 0; i < decisions.Nodes.Length; i++)
                signPoints[i] = System.Array.IndexOf(agent.Graph.Ids, decisions.Nodes[i]);
        }

        private string[] DecisionPath() =>
            decision["proposal_paths"][decisions.Nodes[focusNode]].ToObject<string[]>();

        private void DrawDecision()
        {
            groundFloor.SetActive(true);
            upperFloor.SetActive(true);
            foreach (var flight in flights) flight.SetActive(true);
            if (traveler != null) traveler.enabled = false;
            for (int i = 0; i < edges.Length; i++)
            {
                var key = agent.Graph.Edges[i].Id;
                string state = (string)observation["segments"][key];
                bool closed = state == "blocked";
                edges[i].enabled = true;
                edges[i].startColor = edges[i].endColor = closed ? Blocked : state == "clear" ? Clear : Unknown;
                obstacles[i].enabled = closed;
                Paint(obstacles[i], Blocked);
            }
            for (int i = 0; i < sensors.Length; i++)
            {
                bool hot = (double)observation["nodes"][decisions.Nodes[i]]["air"]["value"] > 40;
                sensors[i].enabled = true;
                Paint(sensors[i], hot ? Blocked : Clear);
                hotspots[i].enabled = hot;
                Paint(hotspots[i], Unknown);
            }
            UpdateTrace();
        }

        private void UpdateTrace()
        {
            var path = DecisionPath();
            trail.enabled = path.Length > 1;
            trail.positionCount = path.Length;
            trail.startColor = trail.endColor = Traversed;
            trail.SetPositions(path.Select(id => Point(System.Array.IndexOf(agent.Graph.Ids,id),.32f)).ToArray());
        }

        private readonly int[] signPoints = new int[5];
        private readonly Rect[] signRects = new Rect[5];
        private GUIStyle signText;
        private string[] signFaces;

        private static void Fill(Rect box, Color color)
        {
            GUI.DrawTexture(box, Texture2D.whiteTexture, ScaleMode.StretchToFill, true, 0, color, 0, 0);
        }

        private static void Stroke(Vector2 from, Vector2 to, float width, Color color)
        {
            Vector2 delta = to - from;
            var matrix = GUI.matrix;
            GUIUtility.RotateAroundPivot(Mathf.Atan2(delta.y, delta.x) * Mathf.Rad2Deg, from);
            Fill(new Rect(from.x, from.y - width / 2, delta.magnitude, width), color);
            GUI.matrix = matrix;
        }

        // Sign arrows use the sign face as their reference. Only trail chevrons
        // follow the projected map heading when the camera turns.
        private static void Arrow(Vector2 center, Vector2 forward, float size, Color color)
        {
            Vector2 tip = center + forward * size;
            Vector2 side = new Vector2(-forward.y, forward.x);
            float width = Mathf.Max(2, size * .35f);
            Stroke(center - forward * size, tip, width, color);
            Stroke(tip - (forward + side) * size * .72f, tip, width, color);
            Stroke(tip - (forward - side) * size * .72f, tip, width, color);
        }

        private Vector2 Project(Vector3 world)
        {
            Vector3 screen = view.WorldToScreenPoint(world);
            return new Vector2(screen.x, Screen.height - screen.y);
        }

        private void DrawSignBoards(float right)
        {
            signText ??= new GUIStyle(GUI.skin.label) {
                alignment = TextAnchor.MiddleCenter, fontStyle = FontStyle.Bold,
                padding = new RectOffset(), normal = { textColor = Color.white }
            };
            float scale = Mathf.Clamp(Mathf.Min(right / 730f, Screen.height / 610f), .75f, 1.25f);
            float w = 104 * scale, h = 50 * scale;
            for (int j = 1; j < trail.positionCount; j++)
            {
                var a = Project(trail.GetPosition(j-1));
                var b = Project(trail.GetPosition(j));
                if (Vector2.Distance(a,b) > 34 * scale)
                    Arrow((a+b)/2, (b-a).normalized, 8 * scale, Color.white);
            }
            for (int i = 0; i < signPoints.Length; i++)
            {
                var anchor = Project(Point(signPoints[i], .16f));
                var rect = new Rect(Mathf.Clamp(anchor.x-w/2, 2, right-w-2),
                    Mathf.Clamp(anchor.y-h-21*scale, 2, Screen.height-h-2), w, h);
                // Stack overlapping labels while keeping their leader attached.
                for (int j = 0; j < i; j++)
                    if (rect.Overlaps(signRects[j]))
                    {
                        rect.y = signRects[j].yMax + 4;
                        j = -1;
                    }
                if (rect.yMax > Screen.height)
                {
                    rect.y = Screen.height-h-2;
                    for (int j = 0; j < i; j++)
                        if (rect.Overlaps(signRects[j]))
                        {
                            rect.y = signRects[j].yMin-h-4;
                            j = -1;
                        }
                }
                signRects[i] = rect;
                string action = (string)decision["proposal"][i];
                string face = signFaces[i];
                bool cross = face == "CROSS";
                bool hold = cross || face == "STOP";
                Color ink = hold ? Blocked : face.StartsWith("AMBER_") ? Unknown : Clear;
                Stroke(anchor, rect.center, 2, i == focusNode ? Traversed : ink);
                Fill(rect, i == focusNode ? Traversed : ink);
                Fill(new Rect(rect.x+2, rect.y+2, w-4, h-4), new Color32(9,24,36,255));
                signText.fontSize = Mathf.RoundToInt(12*scale);
                GUI.Label(new Rect(rect.x, rect.y+2, w, h*.39f),
                    decisions.Nodes[i].Substring(5) + "   " + action, signText);

                // Keep all three lamps visible. DOWN is the middle-stair cross,
                // whereas STOP withholds a direction entirely.
                for (int k = -1; k <= 1; k++)
                {
                    var center = rect.center + new Vector2(k*32, 9)*scale;
                    bool active = k == 0 ? hold : action == (k < 0 ? "LEFT" : "RIGHT");
                    Color bg = !active ? new Color32(28,39,51,255)
                        : hold ? new Color32(166,41,54,255)
                        : ink == Unknown ? new Color32(138,97,11,255) : new Color32(23,103,70,255);
                    var cell = new Rect(center.x-15*scale,center.y-11*scale,30*scale,22*scale);
                    Fill(cell, bg);
                    Color fg = active ? Color.white : new Color32(130,144,160,255);
                    if (k != 0) Arrow(center, k * Vector2.right, 10*scale, fg);
                    else if (cross)
                    {
                        var slash = new Vector2(6,6)*scale;
                        Stroke(center-slash, center+slash, 3*scale, fg);
                        slash.x = -slash.x;
                        Stroke(center-slash, center+slash, 3*scale, fg);
                    }
                    else
                    {
                        signText.fontSize = Mathf.RoundToInt(9*scale);
                        signText.normal.textColor = fg;
                        GUI.Label(cell,"STOP",signText);
                        signText.normal.textColor = Color.white;
                    }
                }
            }
        }

        private void DecisionPanel(float panelX)
        {
            var entry = decisions.Cases[caseIndex];
            if (Event.current.type == EventType.Repaint) DrawSignBoards(panelX);
            LabelAt(agent.Graph.Exit, "GROUND EXIT", .45f, panelX);
            GUILayout.BeginArea(new Rect(panelX+8,8,PanelWidth-16,Screen.height-16), GUI.skin.box);
            panelScroll = GUILayout.BeginScrollView(panelScroll);
            wrapped ??= new GUIStyle(GUI.skin.label) { wordWrap = true };
            GUILayout.Label("GAKUNA   /   PPO V6.1   /   41209", GUI.skin.box);
            bool paired = caseIndex < decisions.PairedCount;
            int group = GUILayout.Toolbar(paired ? 0 : 1, new[] { "Decisions", "Six demos" }, GUILayout.Height(30));
            if ((group == 0) != paired)
            {
                SelectDecision(paired ? decisions.PairedCount : 0, paired ? 0 : 1);
                GUIUtility.ExitGUI();
            }
            int first = paired ? 0 : decisions.PairedCount;
            int count = paired ? decisions.PairedCount : decisions.Cases.Count - first;
            int choice = GUILayout.SelectionGrid(caseIndex - first, decisions.Cases.Skip(first).Take(count)
                .Select(c => $"{c["id"]}   {c["name"]}").ToArray(), 1, GUILayout.Height(30 * count));
            if (first + choice != caseIndex) { SelectDecision(first + choice, paired ? 1 : 0); GUIUtility.ExitGUI(); }
            if (paired)
            {
                int step = GUILayout.Toolbar(phase, new[] {"Before", "After  +5 s"}, GUILayout.Height(30));
                if (step != phase) { SelectDecision(caseIndex, step); GUIUtility.ExitGUI(); }
                GUILayout.Label("Installed sensors", GUI.skin.box);
                GUILayout.Label(phase == 0 ? "All links open. Air 29 C, Node 23 surface 30 C." : (string)entry["note"], wrapped);
            }
            else
            {
                GUILayout.Label("Five simulated thermal sensors / no prior frame", wrapped);
                if (choice == 3) GUILayout.Label("Right stair access unknown.", wrapped);
                if (choice == 4) GUILayout.Label("Node 23 surface reading is stale.", wrapped);
            }
            GUILayout.Space(5);
            GUILayout.BeginHorizontal(GUI.skin.box);
            GUILayout.Label("Node",GUILayout.Width(48));
            if (paired) GUILayout.Label("Before",GUILayout.Width(70));
            GUILayout.Label("Displayed");
            GUILayout.Label("Air", GUILayout.Width(46));
            GUILayout.EndHorizontal();
            for (int i=0; i<5; i++)
            {
                var before = (string)initial["proposal"][i];
                var now = (string)decision["proposal"][i];
                var color = GUI.contentColor;
                GUI.contentColor = now == "STOP" ? Blocked : before == now ? Color.white : Clear;
                GUILayout.BeginHorizontal();
                GUILayout.Label(decisions.Nodes[i].Substring(5),GUILayout.Width(48));
                if (paired) GUILayout.Label(before,GUILayout.Width(70));
                GUILayout.Label(now);
                GUILayout.Label($"{observation["nodes"][decisions.Nodes[i]]["air"]["value"]} C", GUILayout.Width(46));
                GUILayout.EndHorizontal();
                GUI.contentColor = color;
            }
            GUILayout.Label("Trace from node");
            int selectedNode = GUILayout.Toolbar(focusNode,new[] {"11","12","21","22","23"});
            if (selectedNode != focusNode) { focusNode = selectedNode; UpdateTrace(); GUIUtility.ExitGUI(); }
            GUILayout.Label(string.Join("  >  ",DecisionPath()).Replace("floor1_","F1 ").Replace("floor2_","F2 ").Replace("_"," "),wrapped);
            GUILayout.Label("Outcome   " + decision["states"][focusNode],wrapped);
            GUILayout.Label("Face the sign to read LEFT / RIGHT. Red X = DOWN to middle stairs. Amber = provisional. Simulation only.",wrapped);
            if (GUILayout.Button("Reset view")) (yaw, pitch, zoom) = (215, 31, 7.5f);
            if (GUILayout.Button("Legacy graph demos (different policy)"))
            {
                decision = null;
                drawnEpisode = -1;
                panelScroll = Vector2.zero;
                GUIUtility.ExitGUI();
            }
            GUILayout.EndScrollView();
            GUILayout.EndArea();
        }

        private void OnGUI()
        {
            if (agent == null || agent.Snapshot == null) return;
            float panelX = Screen.width - PanelWidth;
            // The camera clears only the building viewport. Clear the sidebar on every redraw.
            if (Event.current.type == EventType.Repaint)
                Fill(new Rect(panelX, 0, PanelWidth, Screen.height), new Color32(22, 31, 45, 255));
            HandleOrbit(Event.current, panelX);
            if (decision != null) { DecisionPanel(panelX); return; }
            foreach (int index in agent.Graph.Sensors)
            {
                string node = agent.Graph.Ids[index];
                double? air = BuildingGraph.Reading(agent.Snapshot, node, "air");
                double? thermal = BuildingGraph.Reading(agent.Snapshot, node, "thermal");
                string fire = showTruth && agent.IsTrueHotspot(node) ? "  •  FIRE PROP" : "";
                LabelAt(index, $"{node}  A {Format(air)}  T {Format(thermal)}{fire}", 0.87f, panelX);
            }
            LabelAt(agent.Graph.Exit, "GROUND EXIT", 0.45f, panelX);

            GUILayout.BeginArea(new Rect(panelX + 8, 8, PanelWidth - 16, Screen.height - 16), GUI.skin.box);
            panelScroll = GUILayout.BeginScrollView(panelScroll);
            wrapped ??= new GUIStyle(GUI.skin.label) { wordWrap = true };
            GUILayout.Label("SIMULATION • GRAPH ROUTING", GUI.skin.box);
            string mode = Academy.Instance.IsCommunicatorOn ? "ML-Agents trainer connected"
                : policyMode == 0 ? "PPO smoke checkpoint inference"
                : policyMode == 2 ? "Manual next-hop decisions" : "Deterministic heuristic";
            GUILayout.Label(mode);
            if (agent.DemoActive && GUILayout.Button("PPO V6.1  ·  Decision presets",GUILayout.Height(34)))
            {
                SelectDecision(0,1);
                panelScroll = Vector2.zero;
                GUIUtility.ExitGUI();
            }
            if (agent.DemoActive && GUILayout.Button("Run this demo with PPO V6.1 signs"))
            {
                decisions ??= new DecisionPresets();
                SelectDecision(decisions.PairedCount + preset, 0);
                focusNode = startIndex;
                UpdateTrace();
                panelScroll = Vector2.zero;
                GUIUtility.ExitGUI();
            }
            if (agent.DemoActive) DemoControls();
            GUILayout.Space(7);
            GUILayout.Label($"Episode {agent.EpisodeNumber}  |  {agent.ScenarioName}", wrapped);
            GUILayout.Label($"Start  {agent.Graph.Ids[agent.Start]}");
            GUILayout.Label($"Current  {agent.Graph.Ids[agent.Current]}");
            GUILayout.Label($"Decision {agent.Decisions}: {agent.LastChoice}", wrapped);
            var options = agent.Graph.Adjacent[agent.Current].Where(agent.CanChoose)
                .Select(edge => agent.Graph.Ids[edge.Other(agent.Current)]).Append("STOP");
            GUILayout.Label("Available actions: " + string.Join(", ", options), wrapped);
            GUILayout.Label($"Step reward  {agent.LastReward:+0.00;-0.00;0.00}   |   Return  {agent.GetCumulativeReward():+0.00;-0.00;0.00}");
            GUILayout.Label(agent.PreviousOutcome, wrapped);
            GUILayout.Space(7);
            GUILayout.Label("The agent sees fresh air and thermal readings plus observed segment states.", wrapped);
            GUILayout.Label("Exit earns +1. Blocked choices and loops cost −1. Travel costs distance and estimated heat. STOP is scored against synthetic reachability.", wrapped);
            GUILayout.Space(7);
            Legend("Observed clear", Clear);
            Legend("Observed unknown", Unknown);
            Legend("Reported blocked", Blocked);
            Legend("Agent’s traveled path", Traversed);
            showTruth = GUILayout.Toggle(showTruth, "Show synthetic truth props");
            if (showTruth)
            {
                Legend("Hidden obstacle (viewer only)", HiddenBlock);
                Legend("Staged fire (viewer only)", new Color32(255, 133, 37, 255));
            }
            GUILayout.Space(7);
            GUILayout.Label("Drag to orbit · Scroll to zoom");
            GUILayout.BeginHorizontal();
            if (GUILayout.Button("Both floors")) floorFilter = 0;
            if (GUILayout.Button("Floor 1")) floorFilter = 1;
            if (GUILayout.Button("Floor 2")) floorFilter = 2;
            GUILayout.EndHorizontal();
            if (GUILayout.Button("Reset view")) (yaw, pitch, zoom) = (215, 31, 7.5f);
            GUILayout.EndScrollView();
            GUILayout.EndArea();
        }

        private void DemoControls()
        {
            bool enabledBefore = GUI.enabled;
            GUI.enabled = enabledBefore && !decisionPending;
            GUILayout.Space(7);
            GUILayout.Label($"Scenario {preset + 1}/{agent.DemoScenarioCount} · {agent.DemoName(preset)}", wrapped);
            GUILayout.BeginHorizontal();
            if (GUILayout.Button("Previous")) SelectDemo((preset + agent.DemoScenarioCount - 1) % agent.DemoScenarioCount, startIndex);
            if (GUILayout.Button("Next")) SelectDemo((preset + 1) % agent.DemoScenarioCount, startIndex);
            GUILayout.EndHorizontal();
            int scenario = GUILayout.SelectionGrid(preset,
                Enumerable.Range(1, agent.DemoScenarioCount).Select(i => i.ToString()).ToArray(),
                agent.DemoScenarioCount);
            if (scenario != preset) SelectDemo(scenario, startIndex);
            GUILayout.Label("Start node");
            int start = GUILayout.SelectionGrid(startIndex, agent.Graph.Sensors.Select(i => agent.Graph.Ids[i].Substring(5)).ToArray(), 5);
            if (start != startIndex) SelectDemo(preset, start);
            int mode = GUILayout.SelectionGrid(policyMode, Modes, 3);
            if (mode != policyMode && (mode != 0 || smokeModel != null)) SetMode(mode);
            if (smokeModel == null) GUILayout.Label("PPO checkpoint unavailable", wrapped);
            if (policyMode == 2)
            {
                GUILayout.Label("Choose the next action");
                foreach (var edge in agent.Graph.Adjacent[agent.Current].Where(agent.CanChoose))
                {
                    int next = edge.Other(agent.Current);
                    if (GUILayout.Button(agent.Graph.Ids[next].Replace('_', ' '))) RequestStep(next);
                }
                if (GUILayout.Button("STOP")) RequestStep(agent.Graph.Ids.Length);
            }
            else
            {
                GUILayout.BeginHorizontal();
                if (GUILayout.Button("Step")) { autoplay = false; RequestStep(); }
                if (GUILayout.Button(autoplay ? "Pause" : "Auto play")) autoplay = !autoplay;
                GUILayout.EndHorizontal();
            }
            if (GUILayout.Button("Restart scenario")) SelectDemo(preset, startIndex);
            GUI.enabled = enabledBefore;
        }

        private void SelectDemo(int scenario, int start)
        {
            (preset, startIndex) = (scenario, start);
            autoplay = false;
            agent.SelectDemo(preset, startIndex);
        }

        private static string Format(double? temperature) => temperature.HasValue ? $"{temperature:0}°" : "—";

        private void LabelAt(int index, string label, float lift, float rightEdge)
        {
            if (!FloorVisible(agent.Graph.Points[index].Floor)) return;
            Vector3 screen = view.WorldToScreenPoint(Point(index, lift));
            if (screen.z <= 0 || screen.x < 0 || screen.x >= rightEdge) return;
            var content = new GUIContent(label);
            Vector2 size = GUI.skin.box.CalcSize(content);
            GUI.Box(new Rect(Mathf.Clamp(screen.x - size.x / 2, 0, Mathf.Max(0, rightEdge - size.x)),
                Screen.height - screen.y, size.x, size.y), content);
        }

        private static void Legend(string label, Color color)
        {
            Color previous = GUI.contentColor;
            GUI.contentColor = color;
            GUILayout.Label("● " + label);
            GUI.contentColor = previous;
        }

        private void HandleOrbit(Event input, float panelX)
        {
            if (input.type == EventType.MouseDown && input.button == 0 && input.mousePosition.x < panelX)
                orbiting = true;
            if (input.rawType == EventType.MouseUp) orbiting = false;
            if (input.type == EventType.MouseDrag && orbiting)
            {
                yaw += input.delta.x * 0.4f;
                pitch = Mathf.Clamp(pitch - input.delta.y * 0.28f, 12, 65);
                input.Use();
            }
            if (input.type == EventType.ScrollWheel && input.mousePosition.x < panelX)
            {
                zoom = Mathf.Clamp(zoom + input.delta.y * 0.25f, 3, 14);
                input.Use();
            }
        }

        private void OnDestroy()
        {
            decisions?.Dispose();
            if (lineMaterial != null) Destroy(lineMaterial);
            if (propMaterial != null) Destroy(propMaterial);
            foreach (var prop in (obstacles ?? Enumerable.Empty<Renderer>())
                .Concat(sensors ?? Enumerable.Empty<Renderer>()).Concat(hotspots ?? Enumerable.Empty<Renderer>()))
                if (prop != null) Destroy(prop.gameObject);
        }
    }
}
