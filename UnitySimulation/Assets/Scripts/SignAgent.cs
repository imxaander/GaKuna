using Newtonsoft.Json.Linq;
using Unity.MLAgents;
using Unity.MLAgents.Actuators;
using Unity.MLAgents.Sensors;
using UnityEngine;

namespace GaKuna.Simulation
{
    public sealed class SignAgent : Agent
    {
        public bool TimingAware;
        public const int V6Size = 295;
        private int previousPlan;
        private JArray bank;
        private JToken episode;
        private int frame;
        private readonly int[] previous = new int[5];

        public override void Initialize()
        {
            var args = System.Environment.GetCommandLineArgs();
            int path = System.Array.IndexOf(args, "--sign-bank");
            if (path >= 0)
            {
                bank = JArray.Parse(System.IO.File.ReadAllText(args[path + 1]));
                if (TimingAware)
                    foreach (var pair in bank)
                        foreach (var step in pair)
                            if (((JArray)step["obs"]).Count + 16 != V6Size || step["v6"] == null)
                                throw new System.ArgumentException("Expected a V6 training bank");
                return;
            }
            if (TimingAware) throw new System.ArgumentException("V6 needs --sign-bank");
            var resource = System.Array.IndexOf(System.Environment.GetCommandLineArgs(), "--balanced") >= 0 ? "SignBalanced" : "SignTraining";
            bank = JArray.Parse(Resources.Load<TextAsset>(resource).text);
        }

        public override void WriteDiscreteActionMask(IDiscreteActionMask mask)
        {
            var allowed = episode[frame]["mask"];
            if (allowed == null) return;
            int offset = 0;
            for (int i = 0; i < 5; i++)
                for (int j = 0; j < (i == 3 ? 4 : 3); j++)
                    mask.SetActionEnabled(i, j, (bool)allowed[offset++]);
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
            int index = 0, changed = 0, priorActions = 0, offset = 0;
            for (int i = 0; i < 5; i++)
            {
                int choice = actions.DiscreteActions[i];
                priorActions |= 1 << (offset + previous[i]);
                offset += i == 3 ? 4 : 3;
                index = index * (i == 3 ? 4 : 3) + choice;
                if (frame > 0 && choice != previous[i]) changed++;
                previous[i] = choice;
            }
            var step = episode[frame];
            float reward = (float)step["scores"][index];
            if (!TimingAware) reward -= 0.01f * changed;
            else if (frame > 0)
            {
                // One bit per previous branch action. A detour must work from
                // the position reached after movement, even between signs.
                int affected = (int)step["affected"][previousPlan] & priorActions;
                int exits = (int)step["continuations"][index];
                for (int bits = affected; bits != 0; bits &= bits - 1)
                    reward += (exits & (bits & -bits)) != 0 ? 0.16f : -0.16f;
                if (affected == 0) reward -= 0.003f * changed;
            }
            previousPlan = index;
            AddReward(reward);
            // EndEpisode requests a terminal observation before resetting.
            if (frame == 1) EndEpisode();
            else frame = 1;
        }
    }
}
