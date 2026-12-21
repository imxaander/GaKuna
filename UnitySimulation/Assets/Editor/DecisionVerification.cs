using System.IO;
using GaKuna.Simulation;
using Newtonsoft.Json.Linq;
using UnityEditor;
using UnityEngine;

public static class DecisionVerification
{
    [MenuItem("GaKuna/Build Windows signage demo")]
    public static void BuildDemo()
    {
        var result = BuildPipeline.BuildPlayer(
            new[] { "Assets/Scenes/VisualTraining.unity" },
            "Builds/SignDemo/GaKunaSigns.exe", BuildTarget.StandaloneWindows64, BuildOptions.None);
        if (result.summary.result != UnityEditor.Build.Reporting.BuildResult.Succeeded)
            throw new System.InvalidOperationException(result.summary.result.ToString());
    }

    [MenuItem("GaKuna/Verify V6.1 decision presets")]
    public static void Verify()
    {
        using var engine = new DecisionPresets();
        var results = new JObject();
        for (int i=0; i<engine.PairedCount; i++)
            results[(string)engine.Cases[i]["id"]] = new JArray(engine.Run(i,0),engine.Run(i,1));
        var demos = new JObject();
        for (int i=engine.PairedCount; i<engine.Cases.Count; i++)
            demos[(string)engine.Cases[i]["id"]] = engine.Run(i,0);
        var faces = new JObject();
        for (int i = 0; i < engine.Cases.Count; i++)
        {
            string id = (string)engine.Cases[i]["id"];
            var frames = new JArray();
            for (int j = 0; j < ((JArray)engine.Cases[i]["frames"]).Count; j++)
            {
                var plan = (JObject)(i < engine.PairedCount ? results[id][j] : demos[id]);
                frames.Add(JArray.FromObject(engine.SignFaces(i, j, plan)));
            }
            faces[id] = frames;
        }
        var report = new JObject { ["source_checkpoint"] = engine.Data["sha256"], ["faces"] = faces,
            ["unity"] = Application.unityVersion, ["decisions"] = results, ["demos"] = demos };
        File.WriteAllText("Artifacts/decision-unity.json", report.ToString());
        Debug.Log("V6.1 decision presets evaluated");
    }
}
