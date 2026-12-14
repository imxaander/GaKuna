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
        private BuildingGraph graph;
        private JArray cases;
        private JObject snapshot;
        private JObject truthHeat;
        private HashSet<string> blocked;
        private readonly HashSet<int> visited = new();
        private bool reachable;
        private int current;

        public override void Initialize()
        {
            graph = new BuildingGraph(JObject.Parse(Resources.Load<TextAsset>("BuildingGraph").text));
            cases = (JArray)JObject.Parse(Resources.Load<TextAsset>("TrainingEpisodes").text)["cases"];
        }

        public override void OnEpisodeBegin()
        {
            var episode = cases[UnityEngine.Random.Range(0, cases.Count)];
            snapshot = (JObject)episode["snapshot"];
            truthHeat = (JObject)episode["truth_heat"];
            blocked = new HashSet<string>(episode["truth_blocked_edges"].Values<string>());
            current = graph.Sensors[UnityEngine.Random.Range(0, graph.Sensors.Length)];
            reachable = episode["truth_reachable_starts"].Values<string>().Contains(graph.Ids[current]);
            visited.Clear();
            visited.Add(current);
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
                bool available = graph.Adjacent[current].Any(edge => edge.Other(current) == candidate
                    && (string)snapshot["segments"]?[edge.Id] != "blocked");
                mask.SetActionEnabled(0, candidate, available);
            }
        }

        public override void OnActionReceived(ActionBuffers actions)
        {
            int next = actions.DiscreteActions[0];
            if (next == graph.Ids.Length)
            {
                AddReward(reachable ? -1f : 1f);
                EndEpisode();
                return;
            }
            var edge = graph.Adjacent[current].Find(segment => segment.Other(current) == next);
            if (edge == null || blocked.Contains(edge.Id) || !visited.Add(next))
            {
                AddReward(-1f);
                EndEpisode();
                return;
            }
            AddReward(-(float)(edge.Length * (0.01 + 0.03 * ((double?)truthHeat[edge.Id] ?? 0))));
            current = next;
            MoveMarker();
            if (current == graph.Exit)
            {
                AddReward(1f);
                EndEpisode();
            }
        }

        private void MoveMarker() => transform.position = graph.Position(current) + Vector3.up * 0.35f;

        public override void Heuristic(in ActionBuffers actionsOut)
        {
            var route = graph.Calculate(snapshot)[current];
            var actions = actionsOut.DiscreteActions;
            actions[0] = route != null && route.Points.Length > 1 ? route.Points[1] : graph.Ids.Length;
        }
    }
}
