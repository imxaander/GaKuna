import json
import sys
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from printed_markers import PrintedMarkerRecognizer, load_recognizer, map_camera_observations, map_markers
from printed_markers import load_camera_regions
from evaluate_markers import evaluate


EDGE = "floor2_left_stairs|node_21"
OTHER_EDGE = "floor2_mid_stairs|node_22"
REGION = {"segment": EDGE, "polygon": [[0, 0], [1, 0], [1, 1], [0, 1]]}


def marker(kind, x=0.1):
    return {
        "class": kind,
        "reference": kind.lower(),
        "polygon": [[x, 0.1], [x + 0.2, 0.1], [x + 0.2, 0.4], [x, 0.4]],
        "inliers": 20,
        "inlier_ratio": 0.8,
    }


class PrintedMarkerTests(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(42)
        self.fire = rng.integers(0, 256, (150, 130), dtype=np.uint8)
        self.blockage = rng.integers(0, 256, (150, 130), dtype=np.uint8)
        self.recognizer = PrintedMarkerRecognizer({
            "fire": {"class": "FIRE", "image": self.fire},
            "blockage": {"class": "BLOCKAGE", "image": self.blockage},
        })

    def test_camera_regions_require_known_camera_and_segment(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "regions.json"
            path.write_text(json.dumps({"cam_1": [REGION], "cam_2": []}))
            self.assertEqual(load_camera_regions(path, ["cam_1", "cam_2"], [EDGE]), {"cam_1": [REGION]})
            with self.assertRaises(ValueError):
                load_camera_regions(path, ["cam_2"], [EDGE])
            with self.assertRaises(ValueError):
                load_camera_regions(path, ["cam_1", "cam_2"], [OTHER_EDGE])

    def test_offline_metrics_and_reference_exclusion(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config, manifest = root / "refs.json", root / "photos.json"
            config.write_text(json.dumps({"references": [
                {"id": "fire", "class": "FIRE", "path": "fire.png"}]}))
            frame = np.full((240, 320), 245, dtype=np.uint8)
            for name, image in [("fire.png", self.fire), ("blank.png", frame)]:
                (root / name).write_bytes(cv2.imencode(".png", image)[1].tobytes())
            frame[40:190, 10:140] = self.fire
            (root / "photo.png").write_bytes(cv2.imencode(".png", frame)[1].tobytes())
            manifest.write_text(json.dumps([{"path": "blank.png", "labels": []},
                                            {"path": "photo.png", "labels": ["FIRE"]}]))
            report = evaluate(config, manifest)
            self.assertEqual(report["exact_set_accuracy"], 1)
            self.assertEqual(report["class_presence"]["FIRE"]["tp"], 1)
            self.assertIsNone(report["class_presence"]["CLEAR"]["recall"])
            manifest.write_text(json.dumps([{"path": "fire.png", "labels": ["FIRE"]}]))
            with self.assertRaisesRegex(ValueError, "reference photo"):
                evaluate(config, manifest)

    def test_detects_two_distinct_images_in_a_frame(self):
        frame = np.full((240, 320), 245, dtype=np.uint8)
        frame[40:190, 10:140] = self.fire
        frame[40:190, 180:310] = self.blockage
        detections = self.recognizer.detect(frame)
        self.assertEqual({item["class"] for item in detections}, {"FIRE", "BLOCKAGE"})
        for item in detections:
            self.assertEqual(len(item["polygon"]), 4)
            self.assertTrue(all(0 <= coordinate <= 1 for point in item["polygon"] for coordinate in point))

    def test_detects_multiple_instances_of_one_reference(self):
        frame = np.full((240, 320), 245, dtype=np.uint8)
        frame[40:190, 10:140] = self.fire
        frame[40:190, 180:310] = self.fire
        detections = self.recognizer.detect(frame)
        self.assertEqual(sum(item["class"] == "FIRE" for item in detections), 2)

    def test_detects_a_perspective_distorted_image(self):
        source = np.float32([[0, 0], [129, 0], [129, 149], [0, 149]])
        destination = np.float32([[56, 28], [207, 45], [216, 201], [39, 190]])
        transform = cv2.getPerspectiveTransform(source, destination)
        frame = cv2.warpPerspective(self.fire, transform, (320, 240), borderValue=245)
        self.assertIn("FIRE", {item["class"] for item in self.recognizer.detect(frame)})

    def test_loads_references_relative_to_config(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            ok, encoded = cv2.imencode(".png", self.fire)
            self.assertTrue(ok)
            (directory / "fire.png").write_bytes(encoded.tobytes())
            config = directory / "markers.json"
            config.write_text(json.dumps({
                "references": [{"id": "test-fire", "class": "FIRE", "path": "fire.png"}]
            }), encoding="utf-8")
            recognizer = load_recognizer(config)
            frame = np.full((240, 320), 245, dtype=np.uint8)
            frame[40:190, 10:140] = self.fire
            self.assertEqual(recognizer.detect(frame)[0]["reference"], "test-fire")

    def test_unrecognized_frame_is_not_clear(self):
        frame = np.full((240, 320), 255, dtype=np.uint8)
        detections = self.recognizer.detect(frame)
        self.assertEqual(detections, [])
        self.assertEqual(map_markers(detections, [REGION], {EDGE})["segments"][EDGE], "unknown")

    def test_hazards_override_clear_without_treating_fire_as_blockage(self):
        edges = {EDGE}
        self.assertEqual(map_markers([marker("CLEAR")], [REGION], edges)["segments"][EDGE], "clear")
        self.assertEqual(map_markers([marker("CLEAR"), marker("FIRE")], [REGION], edges)["segments"][EDGE], "unknown")
        result = map_markers([marker("CLEAR"), marker("FIRE"), marker("BLOCKAGE")], [REGION], edges)
        self.assertEqual(result["segments"][EDGE], "blocked")
        self.assertEqual(len(result["markers"]), 3)

    def test_ambiguous_or_unconfigured_regions_are_not_mapped(self):
        detections = [marker("BLOCKAGE")]
        self.assertEqual(map_markers(detections, [], {EDGE})["unmapped"], detections)
        overlapping = [REGION, {**REGION, "segment": OTHER_EDGE}]
        result = map_markers(detections, overlapping, {EDGE, OTHER_EDGE})
        self.assertEqual(result["segments"], {EDGE: "unknown", OTHER_EDGE: "unknown"})
        self.assertEqual(result["unmapped"], detections)

    def test_rejects_featureless_reference_and_invalid_region(self):
        with self.assertRaises(ValueError):
            PrintedMarkerRecognizer({"blank": {"class": "CLEAR", "image": np.zeros((100, 100), dtype=np.uint8)}})
        with self.assertRaises(ValueError):
            map_markers([], [{"segment": EDGE, "polygon": [[0, 0], [1, 0], [2, 1]]}], {EDGE})

    def test_multiple_cameras_require_all_fresh_clear_and_blockage_wins(self):
        def camera(name, detections, timestamp=100):
            return {"id": name, "timestamp": timestamp, "regions": [REGION], "detections": detections}

        one = camera("one", [marker("CLEAR")])
        two = camera("two", [marker("CLEAR")])
        fuse = lambda cameras: map_camera_observations(cameras, {EDGE}, 100, 5)
        self.assertEqual(fuse([one, two])["segments"][EDGE], "clear")
        for other in (camera("two", []), camera("two", [marker("FIRE")]),
                      camera("two", [marker("BLOCKAGE")], 94),
                      camera("two", [marker("CLEAR")], 101)):
            self.assertEqual(fuse([one, other])["segments"][EDGE], "unknown")
        result = fuse([one, camera("two", [marker("BLOCKAGE")]), camera("three", [])])
        self.assertEqual(result["segments"][EDGE], "blocked")
        self.assertEqual(result["markers"][-1]["camera_id"], "two")

    def test_unmapped_hazards_invalidate_clear_and_are_not_assigned(self):
        partial = {"segment": EDGE, "polygon": [[0, 0], [0.5, 0], [0.5, 1], [0, 1]]}
        camera = {
            "id": "one", "timestamp": 100, "regions": [partial],
            "detections": [marker("CLEAR", 0.1), marker("FIRE", 0.45)],
        }
        result = map_camera_observations([camera], {EDGE}, 100, 5)
        self.assertEqual(result["segments"][EDGE], "unknown")
        self.assertEqual(result["unmapped"][0]["class"], "FIRE")
        camera["regions"] = []
        result = map_camera_observations([camera], {EDGE}, 100, 5)
        self.assertEqual(result["segments"], {})
        self.assertEqual(len(result["unmapped"]), 2)

    def test_camera_observation_validation_rejects_invalid_input(self):
        camera = {"id": "one", "timestamp": 100, "regions": [REGION], "detections": [marker("CLEAR")]}
        with self.assertRaises(ValueError):
            map_camera_observations([camera, camera], {EDGE}, 100, 5)
        with self.assertRaises(ValueError):
            map_camera_observations([{**camera, "timestamp": float("nan")}], {EDGE}, 100, 5)
        with self.assertRaises(ValueError):
            map_camera_observations([{**camera, "detections": [{"class": "FIRE"}]}], {EDGE}, 100, 5)
        with self.assertRaises(ValueError):
            map_camera_observations([{**camera, "regions": [{**REGION, "segment": "not-an-edge"}]}], {EDGE}, 100, 5)


if __name__ == "__main__":
    unittest.main()
