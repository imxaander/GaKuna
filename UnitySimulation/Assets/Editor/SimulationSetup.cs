using System;
using System.IO;
using System.Linq;
using GaKuna.Simulation;
using Newtonsoft.Json.Linq;
using Unity.MLAgents;
using Unity.MLAgents.Actuators;
using Unity.MLAgents.Policies;
using UnityEditor;
using UnityEditor.Build.Reporting;
using UnityEditor.SceneManagement;
using UnityEngine;

public static class SimulationSetup
{
    private const string ScenePath = "Assets/Scenes/GraphTraining.unity";
    private const string V2Scene = "Assets/Scenes/GraphTrainingV2.unity";

    [MenuItem("GaKuna/Build PPO V2 training player")]
    public static void BuildV2()
    {
        if (!File.Exists("Assets/Resources/TrainingV2.json"))
            throw new FileNotFoundException("Run generate_v2.py before building.");
        CreateScene(V2Scene, false);
        var report = BuildPipeline.BuildPlayer(new BuildPlayerOptions
        {
            scenes = new[] { V2Scene },
            locationPathName = "Builds/V2/GaKunaV2.exe",
            target = BuildTarget.StandaloneWindows64
        });
        if (report.summary.result != BuildResult.Succeeded)
            throw new InvalidOperationException(report.summary.result.ToString());
    }
    private const string VisualScenePath = "Assets/Scenes/VisualTraining.unity";

    [MenuItem("GaKuna/Build Windows training player")]
    public static void BuildTrainingPlayer()
    {
        if (!File.Exists(ScenePath)) CreateTrainingScene();
        Directory.CreateDirectory("Builds");
        var build = BuildPipeline.BuildPlayer(new BuildPlayerOptions
        {
            scenes = new[] { ScenePath },
            locationPathName = "Builds/GaKunaTraining.exe",
            target = BuildTarget.StandaloneWindows64
        });
        if (build.summary.result != BuildResult.Succeeded)
            throw new InvalidOperationException($"Training player build ended with {build.summary.result}");
    }

    [MenuItem("GaKuna/Create visual training scene")]
    public static void CreateVisualTrainingScene() => CreateScene(VisualScenePath, true);

    [MenuItem("GaKuna/Verify route fixtures and create training scene")]
    public static void CreateTrainingScene() => CreateScene(ScenePath, false);

    private static void CreateScene(string scenePath, bool visual)
    {
        var graph = new BuildingGraph(JObject.Parse(Resources.Load<TextAsset>("BuildingGraph").text));
        var fixtures = JArray.Parse(Resources.Load<TextAsset>("RouteFixtures").text);
        int checks = 0;
        foreach (var fixture in fixtures)
        {
            var routes = graph.Calculate((JObject)fixture["snapshot"]);
            foreach (int index in graph.Sensors)
            {
                var expected = fixture["routes"][graph.Ids[index]];
                var actual = routes[index];
                string status = actual == null ? "no_route" : actual.Uncertain == 0 ? "prototype" : "provisional";
                if ((string)expected["status"] != status ||
                    (int?)expected["uncertain_edges"] != actual?.Uncertain ||
                    (long?)expected["cost_millionths"] != actual?.Cost ||
                    !expected["points"].Values<string>().SequenceEqual(
                        actual?.Points.Select(i => graph.Ids[i]) ?? Enumerable.Empty<string>()))
                    throw new InvalidOperationException($"Fixture mismatch: {fixture["id"]}/{graph.Ids[index]}");
                checks++;
            }
        }
        Debug.Log($"GaKuna route parity: {checks} start-node routes passed.");

        if (File.Exists(scenePath))
        {
            Debug.Log($"Existing scene preserved: {scenePath}");
            return;
        }

        var scene = EditorSceneManager.NewScene(NewSceneSetup.DefaultGameObjects, NewSceneMode.Single);
        var camera = Camera.main;
        camera.transform.position = new Vector3(13, 11, -10);
        camera.transform.LookAt(new Vector3(6, 1, 3));
        camera.orthographic = true;
        camera.orthographicSize = 8;
        if (visual)
        {
            TrainingBuilding.Create();
            camera.clearFlags = CameraClearFlags.SolidColor;
            camera.backgroundColor = new Color32(15, 22, 34, 255);
        }
        else
        {
            foreach (var edge in graph.Edges)
            {
                Vector3 a = graph.Position(edge.First), b = graph.Position(edge.Second);
                var segment = GameObject.CreatePrimitive(PrimitiveType.Cube);
                segment.name = edge.Id;
                segment.transform.SetPositionAndRotation((a + b) / 2, Quaternion.LookRotation(b - a));
                segment.transform.localScale = new Vector3(0.12f, 0.08f, Vector3.Distance(a, b));
            }
            foreach (int point in Enumerable.Range(0, graph.Ids.Length))
            {
                var marker = GameObject.CreatePrimitive(PrimitiveType.Cube);
                marker.name = graph.Ids[point];
                marker.transform.position = graph.Position(point);
                marker.transform.localScale = Vector3.one * (graph.Sensors.Contains(point) || point == graph.Exit ? 0.32f : 0.19f);
            }
        }
        var traveler = GameObject.CreatePrimitive(PrimitiveType.Sphere);
        traveler.name = "Simulation Routing Agent";
        traveler.transform.localScale = Vector3.one * 0.36f;
        var behavior = traveler.AddComponent<BehaviorParameters>();
        bool enhanced = scenePath == V2Scene;
        behavior.BehaviorName = enhanced ? "GaKunaRoutingV2" : RoutingAgent.BehaviorName;
        behavior.BrainParameters.VectorObservationSize = graph.Ids.Length + graph.Sensors.Length * 4 + graph.Edges.Length * 3;
        behavior.BrainParameters.ActionSpec = ActionSpec.MakeDiscrete(graph.Ids.Length + 1);
        var agent = traveler.AddComponent<RoutingAgent>();
        agent.Enhanced = enhanced;
        if (enhanced) behavior.BrainParameters.VectorObservationSize += 2 * graph.Ids.Length;
        if (visual)
            traveler.AddComponent<VisualTrainingView>();
        var decisions = traveler.AddComponent<DecisionRequester>();
        decisions.DecisionPeriod = enhanced ? 1 : 5;
        decisions.TakeActionsBetweenDecisions = false;
        agent.MaxStep = (graph.Ids.Length + 1) * decisions.DecisionPeriod;
        Directory.CreateDirectory("Assets/Scenes");
        if (!EditorSceneManager.SaveScene(scene, scenePath))
            throw new IOException($"Could not save {scenePath}");
        if (!visual && !enhanced)
            EditorBuildSettings.scenes = new[] { new EditorBuildSettingsScene(scenePath, true) };
        AssetDatabase.SaveAssets();
        Debug.Log($"GaKuna simulation training scene saved: {scenePath}");
    }
}
