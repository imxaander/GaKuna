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
        const string path = "Assets/Scenes/SignTraining.unity";
        if (!Resources.Load<TextAsset>("SignTraining")) throw new System.IO.FileNotFoundException("Run generate_v3.py");
        if (!System.IO.File.Exists(path))
        {
            var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
            var go = new GameObject("Central sign policy");
            var policy = go.AddComponent<BehaviorParameters>();
            policy.BehaviorName = "SignV3";
            policy.BrainParameters.VectorObservationSize = 100;
            policy.BrainParameters.ActionSpec = ActionSpec.MakeDiscrete(3,3,3,4,3);
            go.AddComponent<SignAgent>();
            var request = go.AddComponent<DecisionRequester>();
            request.DecisionPeriod = 1;
            request.TakeActionsBetweenDecisions = false;
            if (!EditorSceneManager.SaveScene(scene, path)) throw new System.IO.IOException(path);
        }
        var report = BuildPipeline.BuildPlayer(new BuildPlayerOptions {
            scenes = new[] { path }, locationPathName = "Builds/V3/SignV3.exe",
            target = BuildTarget.StandaloneWindows64 });
        if (report.summary.result != BuildResult.Succeeded) throw new System.Exception("V3 build failed");
    }
}
