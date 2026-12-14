using System;
using System.Collections.Generic;
using System.Linq;
using Newtonsoft.Json.Linq;
using UnityEngine;

namespace GaKuna.Simulation
{
    public sealed class BuildingGraph
    {
        public sealed class Point
        {
            public readonly double X, Y;
            public readonly int Floor;
            public Point(double x, double y, int floor) => (X, Y, Floor) = (x, y, floor);
        }
        public sealed class Edge
        {
            public readonly string Id;
            public readonly int First, Second;
            public readonly double Length;
            public Edge(string id, int first, int second, double length) =>
                (Id, First, Second, Length) = (id, first, second, length);
            public int Other(int point) => point == First ? Second : First;
        }
        public sealed class Route
        {
            public readonly int Uncertain;
            public readonly long Cost;
            public readonly int[] Points;
            public Route(int uncertain, long cost, int[] points) =>
                (Uncertain, Cost, Points) = (uncertain, cost, points);
        }

        public readonly string[] Ids;
        public readonly Point[] Points;
        public readonly int[] Sensors;
        public readonly int Exit;
        public readonly Edge[] Edges;
        public readonly List<Edge>[] Adjacent;
        private readonly JObject heights;

        public BuildingGraph(JObject graph)
        {
            var points = (JObject)graph["points"];
            heights = (JObject)graph["floor_heights"];
            Ids = points.Properties().Select(p => p.Name).OrderBy(id => id, StringComparer.Ordinal).ToArray();
            Points = Ids.Select(id => new Point((double)points[id]["x"], (double)points[id]["y"],
                (int)points[id]["floor"])).ToArray();
            Sensors = Enumerable.Range(0, Ids.Length).Where(i => (bool?)points[Ids[i]]["sensor"] == true).ToArray();
            Exit = Array.IndexOf(Ids, (string)graph["exit"]);
            Adjacent = Ids.Select(_ => new List<Edge>()).ToArray();
            Edges = graph["edges"].Select(pair =>
            {
                int a = Array.IndexOf(Ids, (string)pair[0]), b = Array.IndexOf(Ids, (string)pair[1]);
                if (a > b) (a, b) = (b, a);
                var first = Points[a];
                var second = Points[b];
                double dx = first.X - second.X, dy = first.Y - second.Y;
                double dz = Height(first.Floor) - Height(second.Floor);
                return new Edge(Ids[a] + "|" + Ids[b], a, b, Math.Sqrt(dx * dx + dy * dy + dz * dz));
            }).OrderBy(edge => edge.Id, StringComparer.Ordinal).ToArray();
            foreach (var edge in Edges)
            {
                Adjacent[edge.First].Add(edge);
                Adjacent[edge.Second].Add(edge);
            }
        }

        private double Height(int floor) => (double)heights[floor.ToString()];

        public Vector3 Position(int index)
        {
            var point = Points[index];
            return new Vector3((float)point.X, (float)Height(point.Floor), (float)point.Y);
        }

        public static double? Reading(JObject snapshot, string node, string source)
        {
            var reading = snapshot["nodes"]?[node]?[source];
            if (reading == null || reading.Type == JTokenType.Null) return null;
            double age = (double)snapshot["timestamp"] - (double)reading["timestamp"];
            return age >= 0 && age <= 5 ? (double)reading["value"] : null;
        }

        public Route[] Calculate(JObject snapshot)
        {
            var sensorHeat = Sensors.Select(i =>
            {
                double? air = Reading(snapshot, Ids[i], "air");
                double? thermal = Reading(snapshot, Ids[i], "thermal");
                double? a = air.HasValue ? Math.Clamp((air.Value - 25) / 20, 0, 1) : null;
                double? t = thermal.HasValue ? Math.Clamp((thermal.Value - 30) / 50, 0, 1) : null;
                return (Score: a.HasValue && t.HasValue ? 0.6 * a + 0.4 * t : a ?? t,
                    Partial: !a.HasValue || !t.HasValue);
            }).ToArray();
            var heat = Points.Select(point =>
            {
                double sum = 0, weight = 0;
                bool partial = false;
                for (int i = 0; i < Sensors.Length; i++)
                {
                    var sensor = Points[Sensors[i]];
                    if (point.Floor != sensor.Floor) continue;
                    double dx = point.X - sensor.X, dy = point.Y - sensor.Y;
                    double distance = Math.Sqrt(dx * dx + dy * dy);
                    if (distance > 6) continue;
                    var reading = sensorHeat[i];
                    partial |= reading.Partial;
                    if (!reading.Score.HasValue) continue;
                    double w = 1 / Math.Pow(Math.Max(distance, 0.25), 2);
                    sum += reading.Score.Value * w;
                    weight += w;
                }
                return (Score: weight > 0 ? (double?)(sum / weight) : null, Partial: partial);
            }).ToArray();

            var best = new Route[Ids.Length];
            var settled = new bool[Ids.Length];
            best[Exit] = new Route(0, 0, new[] { Exit });
            while (true)
            {
                int current = -1;
                for (int i = 0; i < Ids.Length; i++)
                    if (!settled[i] && best[i] != null && (current < 0 || Compare(best[i], best[current]) < 0))
                        current = i;
                if (current < 0) return best;
                settled[current] = true;
                foreach (var edge in Adjacent[current])
                {
                    int next = edge.Other(current);
                    string state = (string)snapshot["segments"]?[edge.Id] ?? "unknown";
                    if (settled[next] || state == "blocked") continue;
                    var a = heat[current];
                    var b = heat[next];
                    bool known = a.Score.HasValue && b.Score.HasValue;
                    double edgeHeat = known ? (a.Score.Value + b.Score.Value) / 2 : 0;
                    int uncertain = state == "unknown" || !known || a.Partial || b.Partial ? 1 : 0;
                    long cost = (long)Math.Floor(edge.Length * (1 + 3 * edgeHeat) * 1_000_000 + 0.5);
                    var path = new int[best[current].Points.Length + 1];
                    path[0] = next;
                    best[current].Points.CopyTo(path, 1);
                    var candidate = new Route(best[current].Uncertain + uncertain, best[current].Cost + cost, path);
                    if (best[next] == null || Compare(candidate, best[next]) < 0) best[next] = candidate;
                }
            }
        }

        private static int Compare(Route a, Route b)
        {
            int order = a.Uncertain.CompareTo(b.Uncertain);
            if (order != 0) return order;
            order = a.Cost.CompareTo(b.Cost);
            if (order != 0) return order;
            for (int i = 0; i < Math.Min(a.Points.Length, b.Points.Length); i++)
            {
                order = a.Points[i].CompareTo(b.Points[i]);
                if (order != 0) return order;
            }
            return a.Points.Length.CompareTo(b.Points.Length);
        }
    }
}
