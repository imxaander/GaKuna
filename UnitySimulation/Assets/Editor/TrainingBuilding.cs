using System.IO;
using UnityEditor;
using UnityEngine;

internal static class TrainingBuilding
{
    private const string MaterialFolder = "Assets/VisualTrainingMaterials";

    public static void Create()
    {
        Directory.CreateDirectory(MaterialFolder);
        AssetDatabase.Refresh();
        var floorMaterial = Material("Floor", new Color32(55, 72, 92, 255));
        var corridor = Material("Hallway", new Color32(112, 132, 151, 255));
        var wall = Material("Cutaway wall", new Color32(94, 109, 126, 255));
        var room = Material("Room", new Color32(78, 102, 118, 255));
        var stair = Material("Stairs", new Color32(207, 155, 86, 255));
        var exit = Material("Exit", new Color32(39, 185, 135, 255));
        var root = new GameObject("Two-floor dashboard schematic").transform;
        for (int level = 1; level <= 2; level++)
        {
            float height = level == 1 ? 0 : 2.65f;
            var floor = new GameObject($"Floor {level}").transform;
            floor.SetParent(root);
            floor.localPosition = Vector3.up * height;
            Box(floor, "Floor slab", 6, -0.11f, 3.05f, 12, 0.20f, 6.1f, floorMaterial);
            Box(floor, "Main hallway", 6, 0.012f, 4.88f, 11.8f, 0.024f, 2.14f, corridor);
            Room(floor, "Left room", 1.25f, 4.95f, room, wall);
            Room(floor, "Right room", 7.05f, 10.75f, room, wall);
            Box(floor, "Rear cutaway wall", 6, 0.28f, 0.06f, 12, 0.55f, 0.12f, wall);
            Box(floor, "Left cutaway wall", 0.06f, 0.28f, 3.05f, 0.12f, 0.55f, 6.1f, wall);
            Box(floor, "Right cutaway wall", 11.94f, 0.28f, 3.05f, 0.12f, 0.55f, 6.1f, wall);
            foreach (float x in new[] { 0.62f, 6f, 11.38f })
            {
                float z = x == 6 ? 0.82f : 1.75f;
                Box(floor, "Stair landing", x, 0.025f, z, 0.82f, 0.05f, 1.05f, stair);
            }
            if (level == 1)
                Box(floor, "Central exit landing", 6, 0.01f, 6.40f, 1.15f, 0.20f, 0.82f, exit);
        }

        foreach (float x in new[] { 0.62f, 6f, 11.38f })
        {
            float z = x == 6 ? 0.82f : 1.75f;
            var flight = new GameObject(x == 6 ? "Middle stair flight" : x < 6 ? "Left stair flight" : "Right stair flight").transform;
            flight.SetParent(root);
            for (int step = 0; step < 12; step++)
                Box(flight, "Tread", x, (step + 1) * (2.65f / 12), z + (5.5f - step) * 0.18f,
                    0.76f, 0.08f, 0.19f, stair);
        }
    }

    private static void Room(Transform floor, string label, float left, float right, Material room, Material wall)
    {
        float center = (left + right) / 2, width = right - left;
        Box(floor, label, center, 0.015f, 1.74f, width, 0.03f, 2.92f, room);
        Box(floor, label + " left wall", left, 0.31f, 1.74f, 0.08f, 0.62f, 2.92f, wall);
        Box(floor, label + " right wall", right, 0.31f, 1.74f, 0.08f, 0.62f, 2.92f, wall);
        Box(floor, label + " hallway wall", center - width * 0.24f, 0.31f, 3.2f, width * 0.52f, 0.62f, 0.08f, wall);
    }

    private static void Box(Transform parent, string name, float x, float y, float z,
        float width, float height, float depth, Material material)
    {
        var box = GameObject.CreatePrimitive(PrimitiveType.Cube);
        box.name = name;
        box.transform.SetParent(parent, false);
        box.transform.localPosition = new Vector3(x, y, z);
        box.transform.localScale = new Vector3(width, height, depth);
        box.GetComponent<Renderer>().sharedMaterial = material;
        Object.DestroyImmediate(box.GetComponent<Collider>());
    }

    private static Material Material(string name, Color color)
    {
        string path = $"{MaterialFolder}/{name}.mat";
        var material = AssetDatabase.LoadAssetAtPath<Material>(path);
        if (material != null) return material;
        material = new Material(Shader.Find("Standard")) { color = color };
        AssetDatabase.CreateAsset(material, path);
        return material;
    }
}
