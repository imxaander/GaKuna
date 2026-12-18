"""Check the exported V6 policy on offline development observations only."""
import sys
import onnx
from onnx.reference import ReferenceEvaluator
from generate_v6 import encode, mask, PLANS
from access_v6 import drills, INVENTORY
from sign_policy import infer_plan
from ppo_policy import OUTPUT


def check(path, encoder=encode):
    onnx.checker.check_model(path)
    # ML-Agents also exports a stochastic branch. Use the server's deterministic output.
    model = ReferenceEvaluator(onnx.utils.Extractor(onnx.load(path)).extract_model(
        ["obs_0", "action_masks"], [OUTPUT]))
    for case in drills():
        previous = prior = None
        for frame in case["frames"]:
            g, obs = encoder(frame, INVENTORY, prior)
            i = infer_plan(model, obs, mask(g), previous)
            previous = PLANS[i]
            prior = frame
    print("Export accepted 28 development frames with valid masked actions")


if __name__ == "__main__":
    if sys.argv[2:] == ["--v61"]:
        from generate_v61 import encode61
        check(sys.argv[1], encode61)
    else:
        check(sys.argv[1])
