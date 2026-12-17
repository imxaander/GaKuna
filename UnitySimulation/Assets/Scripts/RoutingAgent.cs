using System;
using System.Collections.Generic;
using System.Linq;
using Newtonsoft.Json.Linq;
using Unity.MLAgents;
using Unity.MLAgents.Actuators;
using Unity.MLAgents.Sensors;
using UnityEngine;

namespace GaKuna.Simulation
{
    public sealed class RoutingAgent : Agent
    {
        public const string BehaviorName = "GaKunaGraphRouting";
        public bool Enhanced;
        private JObject secondFrame;
        private BuildingGraph graph;
        private JArray cases;
        private JArray demoCases;
        private JObject snapshot;
        private JObject truthHeat;
        private HashSet<string> blocked;
        private readonly HashSet<int> visited = new();
        private bool reachable;
        private int current;
        private int demoScenario = -1;
        private int demoStart;
        private int manualNext = -1;
        private bool demoDecisionRequested;
        private HashSet<string> fireNodes;
        public BuildingGraph Graph => graph;
        public JObject Snapshot => snapshot;
        public int Current => current;
        public int Scenario { get; private set; }
        public string ScenarioName { get; private set; }
        public bool DemoActive => demoScenario >= 0;
        public int DemoScenarioCount => demoCases.Count;
        public string DemoName(int scenario) => (string)demoCases[scenario]["name"];
        public int EpisodeNumber { get; private set; }
        public int Start { get; private set; }
        public int Decisions { get; private set; }
        public string LastChoice { get; private set; } = "";
        public float LastReward { get; private set; }
        public string PreviousOutcome { get; private set; } = "Waiting for first episode";
        public IReadOnlyList<int> Trail => trail;
        private readonly List<int> trail = new();
        public bool IsTrueBlock(string edgeId) => blocked?.Contains(edgeId) == true;
        public bool IsTrueHotspot(string pointId) => fireNodes?.Contains(pointId) == true;
        public bool CanChoose(BuildingGraph.Edge edge) => (string)snapshot["segments"]?[edge.Id] != "blocked";

        public override void Initialize()
        {
            graph = new BuildingGraph(JObject.Parse(Resources.Load<TextAsset>("BuildingGraph").text));
            cases = (JArray)JObject.Parse(Resources.Load<TextAsset>(Enhanced ? "TrainingV2" : "TrainingEpisodes").text)["cases"];
            demoCases = JArray.Parse(Resources.Load<TextAsset>("DemoEpisodes").text);
        }

        public void SelectDemo(int scenario, int start)
        {
            if (Academy.Instance.IsCommunicatorOn) return;
            demoScenario = scenario;
            demoStart = start;
            MaxStep = 0; // A paused demo can wait indefinitely for the next manual step.
            // Before the first Academy step, its initial reset will load this preset.
            if (snapshot != null) EndEpisode();
        }

        public void QueueManualChoice(int choice)
        {
            if (!DemoActive || Academy.Instance.IsCommunicatorOn) return;
            manualNext = choice;
            RequestDemoDecision();
        }

        public void RequestDemoDecision()
        {
            if (!DemoActive || Academy.Instance.IsCommunicatorOn) return;
            demoDecisionRequested = true;
            RequestDecision();
        }

        public override void OnEpisodeBegin()
        {
            Scenario = DemoActive ? demoScenario : UnityEngine.Random.Range(0, cases.Count);
            var episode = DemoActive ? demoCases[Scenario] : cases[Scenario];
            ScenarioName = (string)episode["name"] ?? $"Training scenario {Scenario + 1:D3}";
            snapshot = (JObject)episode["snapshot"];
            secondFrame = (JObject)episode["second"];
            truthHeat = (JObject)episode["truth_heat"];
            blocked = new HashSet<string>(episode["truth_blocked_edges"].Values<string>());
            fireNodes = new HashSet<string>(episode["truth_fire_nodes"].Values<string>());
            current = graph.Sensors[DemoActive ? demoStart : UnityEngine.Random.Range(0, graph.Sensors.Length)];
            Start = current;
            EpisodeNumber++;
            Decisions = 0;
            LastChoice = "Waiting for decision";
            LastReward = 0;
            manualNext = -1;
            demoDecisionRequested = false;
            reachable = episode["truth_reachable_starts"].Values<string>().Contains(graph.Ids[current]);
            visited.Clear();
            visited.Add(current);
            trail.Clear();
            trail.Add(current);
            MoveMarker();
        }

        public override void CollectObservations(VectorSensor sensor)
        {
            for (int i = 0; i < graph.Ids.Length; i++)
                sensor.AddObservation(i == current);
            foreach (int node in graph.Sensors)
            {
                ObserveReading(sensor, node, "air", 25, 20);
                ObserveReading(sensor, node, "thermal", 30, 50);
            }
            foreach (var edge in graph.Edges)
            {
                string state = (string)snapshot["segments"]?[edge.Id];
                sensor.AddObservation(state == "clear");
                sensor.AddObservation(state == "blocked");
                sensor.AddObservation(state != "clear" && state != "blocked");
            }
            if (Enhanced)
            {
                for (int i = 0; i < graph.Ids.Length; i++) sensor.AddObservation(visited.Contains(i));
                for (int i = 0; i < graph.Ids.Length; i++)
                    sensor.AddObservation(trail.Count > 1 && trail[trail.Count - 2] == i);
            }
        }

        private void ObserveReading(VectorSensor sensor, int node, string source, double offset, double scale)
        {
            double? value = BuildingGraph.Reading(snapshot, graph.Ids[node], source);
            sensor.AddObservation(value.HasValue);
            sensor.AddObservation(value.HasValue ? (float)Math.Clamp((value.Value - offset) / scale, 0, 1) : 0);
        }

        public override void WriteDiscreteActionMask(IDiscreteActionMask mask)
        {
            for (int candidate = 0; candidate < graph.Ids.Length; candidate++)
            {
                bool available = graph.Adjacent[current].Any(edge => edge.Other(current) == candidate && CanChoose(edge));
                mask.SetActionEnabled(0, candidate, available && (!Enhanced || !visited.Contains(candidate)));
            }
        }

        public override void OnActionReceived(ActionBuffers actions)
        {
            if (DemoActive && !demoDecisionRequested) return;
            demoDecisionRequested = false;
            int next = actions.DiscreteActions[0];
            Decisions++;
            if (next == graph.Ids.Length)
            {
                LastChoice = "STOP";
                AddReward(reachable ? -1f : 1f);
                Finish(reachable ? "Stopped with a route available" : "Stopped with no available route");
                return;
            }
            var edge = graph.Adjacent[current].Find(segment => segment.Other(current) == next);
            LastChoice = $"{graph.Ids[current]} → {graph.Ids[next]}";
            float previousReward = GetCumulativeReward();
            if (edge == null || blocked.Contains(edge.Id) || !visited.Add(next))
            {
                AddReward(-1f);
                Finish(edge == null ? "Invalid next hop" : blocked.Contains(edge.Id) ? "Blocked segment" : "Loop");
                return;
            }
            AddReward(-(float)(edge.Length * (0.01 + 0.03 * ((double?)truthHeat[edge.Id] ?? 0))));
            if (Enhanced && (string)snapshot["segments"][edge.Id] != "clear") AddReward(-0.05f);
            current = next;
            trail.Add(current);
            if (Enhanced && Decisions == 2 && secondFrame != null)
            {
                snapshot = (JObject)secondFrame["snapshot"];
                truthHeat = (JObject)secondFrame["truth_heat"];
            }
            MoveMarker();
            if (current == graph.Exit)
            {
                AddReward(1f);
                Finish("Reached exit");
            }
            else LastReward = GetCumulativeReward() - previousReward;
        }

        private void Finish(string outcome)
        {
            PreviousOutcome = $"Episode {EpisodeNumber}: {outcome} | {LastChoice} | return {GetCumulativeReward():+0.00;-0.00;0.00}";
            EndEpisode();
        }

        private void MoveMarker() => transform.position = graph.Position(current) + Vector3.up * 0.35f;

        public override void Heuristic(in ActionBuffers actionsOut)
        {
            var actions = actionsOut.DiscreteActions;
            if (manualNext >= 0)
            {
                actions[0] = manualNext;
                manualNext = -1;
                return;
            }
            var route = graph.Calculate(snapshot)[current];
            actions[0] = route != null && route.Points.Length > 1 ? route.Points[1] : graph.Ids.Length;
        }
    }
}
