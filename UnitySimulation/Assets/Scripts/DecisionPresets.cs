using System;
using System.Collections.Generic;
using System.Linq;
using Newtonsoft.Json.Linq;
using Unity.InferenceEngine;
using UnityEngine;

namespace GaKuna.Simulation
{
    // Only the snapshot, features and allowed actions are shared. Unity runs
    // both decisions and traces the resulting sign instructions independently.
    public sealed class DecisionPresets : IDisposable
    {
        public readonly JObject Data;
        public readonly JArray Cases;
        public readonly int PairedCount;
        public readonly string[] Nodes;
        private readonly string[][] options;
        private readonly Worker worker;

        public DecisionPresets()
        {
            Data = JObject.Parse(Resources.Load<TextAsset>("DecisionCases").text);
            Cases = new JArray((JArray)Data["cases"]);
            PairedCount = Cases.Count;
            foreach (var demo in Data["demos"]) Cases.Add(demo.DeepClone());
            Nodes = Data["nodes"].ToObject<string[]>();
            options = Data["options"].ToObject<string[][]>();
            worker = new Worker(ModelLoader.Load(Resources.Load<ModelAsset>("DecisionV61")), BackendType.CPU);
        }

        public JObject Run(int index, int frame)
        {
            var input = Cases[index]["frames"][frame];
            string[] prior = frame == 0 ? null : Run(index, 0)["proposal"].ToObject<string[]>();
            var features = input["features"].Values<float>().ToList();
            for (int i = 0; i < Nodes.Length; i++)
                foreach (var action in options[i])
                    features.Add(prior != null && prior[i] == action ? 1f : 0f);
            var mask = input["mask"].Values<bool>().Select(v => v ? 1f : 0f).ToArray();
            using var obs = new Tensor<float>(new TensorShape(1,295), features.ToArray());
            using var allowed = new Tensor<float>(new TensorShape(1,16), mask);
            worker.SetInput("obs_0", obs);
            worker.SetInput("action_masks", allowed);
            worker.Schedule();
            using var output = ((Tensor<int>)worker.PeekOutput()).ReadbackAndClone();
            var actions = new string[Nodes.Length];
            int offset = 0;
            for (int i = 0; i < Nodes.Length; i++)
            {
                int choice = output[i];
                actions[i] = options[i][choice];
                if (mask[offset+choice] == 0) throw new InvalidOperationException("Masked action");
                offset += options[i].Length;
            }

            var paths = new JObject();
            var states = new JArray();
            foreach (var start in Nodes)
            {
                var path = new List<string> { start };
                string state = "exit";
                while (path.Last() != "floor1_exit")
                {
                    string node = path.Last();
                    string action = actions[Array.IndexOf(Nodes, node)];
                    if (action == "STOP") { state = path.Count == 1 ? "stop" : "dead_end"; break; }
                    foreach (string next in Data["legs"][node][action].Values<string>())
                    {
                        string last = path.Last();
                        string key = string.CompareOrdinal(last,next) < 0 ? last+"|"+next : next+"|"+last;
                        if (path.Contains(next)) state = "cycle";
                        else if ((string)input["snapshot"]["segments"][key] == "blocked") state = "blocked";
                        path.Add(next);
                        if (state != "exit") break;
                    }
                    if (state != "exit") break;
                }
                paths[start] = JArray.FromObject(path);
                states.Add(state);
            }
            return new JObject { ["proposal"] = JArray.FromObject(actions), ["states"] = states,
                ["proposal_paths"] = paths };
        }

        // Same face convention as buildingSignState and drawBuildingNodeSign.
        public string[] SignFaces(int index, int frame, JObject plan)
        {
            var uncertain = new HashSet<string>(Cases[index]["frames"][frame]["provisional"].Values<string>());
            var faces = new string[Nodes.Length];
            for (int i = 0; i < Nodes.Length; i++)
            {
                string action = (string)plan["proposal"][i];
                if (action == "DOWN" || action == "STOP")
                {
                    faces[i] = action == "DOWN" ? "CROSS" : "STOP";
                    continue;
                }
                bool provisional = (string)plan["states"][i] != "exit";
                string last = Nodes[i];
                foreach (string next in plan["proposal_paths"][last].Values<string>().Skip(1))
                {
                    provisional |= uncertain.Contains(string.CompareOrdinal(last,next) < 0 ? last+"|"+next : next+"|"+last);
                    last = next;
                }
                faces[i] = (provisional ? "AMBER_" : "GREEN_") + action;
            }
            return faces;
        }

        public void Dispose() => worker.Dispose();
    }
}
