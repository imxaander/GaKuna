using GaKuna.Simulation;
using Unity.MLAgents;
using Unity.MLAgents.Actuators;
using Unity.MLAgents.Policies;
using UnityEditor;
using UnityEditor.Build.Reporting;
using UnityEditor.SceneManagement;
using UnityEngine;

public static class SignTrainingSetup
{
    [MenuItem("GaKuna/Build sign training player")]
    public static void Build()
    {
        BuildPlayer(false);
    }

    [MenuItem("GaKuna/Build V6 sign training player")]
    public static void BuildV6()
    {
        BuildPlayer(true);
    }

    private static void BuildPlayer(bool v6)
    {
        string path = v6 ? "Assets/Scenes/SignTrainingV6.unity" : "Assets/Scenes/SignTraining.unity";
        if (!v6 && !Resources.Load<TextAsset>("SignTraining")) throw new System.IO.FileNotFoundException("Run generate_v3.py");
        if (v6 || !System.IO.File.Exists(path))
        {
            var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
            var go = new GameObject("Central sign policy");
            var policy = go.AddComponent<BehaviorParameters>();
            policy.BehaviorName = v6 ? "SignV6" : "SignV3";
            policy.BrainParameters.VectorObservationSize = v6 ? SignAgent.V6Size : 100;
            policy.BrainParameters.ActionSpec = ActionSpec.MakeDiscrete(3,3,3,4,3);
            go.AddComponent<SignAgent>().TimingAware = v6;
            var request = go.AddComponent<DecisionRequester>();
            request.DecisionPeriod = 1;
            request.TakeActionsBetweenDecisions = false;
            if (!EditorSceneManager.SaveScene(scene, path)) throw new System.IO.IOException(path);
        }
        var report = BuildPipeline.BuildPlayer(new BuildPlayerOptions {
            scenes = new[] { path }, locationPathName = v6 ? "Builds/V6/SignV6.exe" : "Builds/V3/SignV3.exe",
            target = BuildTarget.StandaloneWindows64 });
        if (report.summary.result != BuildResult.Succeeded) throw new System.Exception("Sign player build failed");
    }
}
