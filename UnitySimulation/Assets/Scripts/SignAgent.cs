using Newtonsoft.Json.Linq;
using Unity.MLAgents;
using Unity.MLAgents.Actuators;
using Unity.MLAgents.Sensors;
using UnityEngine;

namespace GaKuna.Simulation
{
    public sealed class SignAgent : Agent
    {
        private JArray bank;
        private JToken episode;
        private int frame;
        private readonly int[] previous = new int[5];

        public override void Initialize()
        {
            var resource = System.Array.IndexOf(System.Environment.GetCommandLineArgs(), "--balanced") >= 0 ? "SignBalanced" : "SignTraining";
            bank = JArray.Parse(Resources.Load<TextAsset>(resource).text);
        }

        public override void OnEpisodeBegin()
        {
            episode = bank[Random.Range(0, bank.Count)];
            frame = 0;
        }

        public override void CollectObservations(VectorSensor sensor)
        {
            foreach (var value in episode[frame]["obs"]) sensor.AddObservation((float)value);
            for (int i = 0; i < 5; i++)
                for (int j = 0; j < (i == 3 ? 4 : 3); j++)
                    sensor.AddObservation(frame > 0 && previous[i] == j);
        }

        public override void OnActionReceived(ActionBuffers actions)
        {
            int index = 0, changed = 0;
            for (int i = 0; i < 5; i++)
            {
                int choice = actions.DiscreteActions[i];
                index = index * (i == 3 ? 4 : 3) + choice;
                if (frame > 0 && choice != previous[i]) changed++;
                previous[i] = choice;
            }
            AddReward((float)episode[frame]["scores"][index] - 0.01f * changed);
            // EndEpisode requests a terminal observation before resetting.
            if (frame == 1) EndEpisode();
            else frame = 1;
        }
    }
}
