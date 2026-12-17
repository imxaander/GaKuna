"""Offline frame-level printed marker evaluation on independent labeled photos."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
from time import perf_counter

import cv2
import numpy as np

from printed_markers import MARKER_CLASSES, load_recognizer, reference_config


def detect_b07(frame):
    """Offline only. B07 denotes a staged test target, never a real obstacle."""
    dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
    corners, ids, _ = cv2.aruco.ArucoDetector(dictionary).detectMarkers(frame)
    if ids is None:
        return []
    h, w = frame.shape[:2]
    return [{"class": "BLOCKAGE", "reference": "B07",
             "polygon": (square.reshape(4, 2) / [w, h]).tolist()}
            for square, code in zip(corners, ids.ravel()) if code == 7]


def evaluate(config_path, manifest_path, *, b07=False):
    recognizer = load_recognizer(config_path) if config_path else None
    if not recognizer and not b07:
        raise ValueError("Provide ORB references or enable B07")
    base, items = reference_config(config_path) if config_path else (None, [])
    seen = {sha256((base / item["path"]).read_bytes()).digest() for item in items}
    photos = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(photos, list) or not photos:
        raise ValueError("Expected a nonempty list of labeled photos")
    results = []
    for photo in photos:
        if not isinstance(photo, dict) or not isinstance(photo.get("path"), str):
            raise ValueError("Each photo needs a path")
        labels = photo.get("labels")
        if not isinstance(labels, list) or any(
                not isinstance(label, str) or label not in MARKER_CLASSES for label in labels):
            raise ValueError("Use a list of FIRE, BLOCKAGE or CLEAR labels, or [] for a negative")
        path = manifest_path.parent / photo["path"]
        data = path.read_bytes()
        digest = sha256(data).digest()
        if digest in seen:
            raise ValueError(f"Duplicate or reference photo: {path}")
        seen.add(digest)
        frame = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR) if data else None
        if frame is None:
            raise ValueError(f"Cannot decode {path}")
        start = perf_counter()
        detections = recognizer.detect(frame) if recognizer else []
        if b07:
            detections.extend(detect_b07(frame))
        elapsed = (perf_counter() - start) * 1000
        results.append({"photo": photo, "expected": sorted(set(labels)),
                        "predicted": sorted({item["class"] for item in detections}),
                        "detections": detections, "detection_ms": elapsed})
    metrics = {}
    for label in sorted(MARKER_CLASSES):
        pairs = [(label in row["expected"], label in row["predicted"]) for row in results]
        tp = pairs.count((True, True))
        fp = pairs.count((False, True))
        fn = pairs.count((True, False))
        tn = pairs.count((False, False))
        metrics[label] = {
            "tp": tp, "fp": fp, "fn": fn, "tn": tn,
            "precision": tp / (tp + fp) if tp + fp else None,
            "recall": tp / (tp + fn) if tp + fn else None,
            "f1": 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None,
            "false_positive_rate": fp / (fp + tn) if fp + tn else None,
        }
    return {"frames": len(results), "class_presence": metrics,
            "exact_set_accuracy": sum(r["expected"] == r["predicted"] for r in results) / len(results),
            "median_detection_ms": median(r["detection_ms"] for r in results), "results": results}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("references", type=Path, nargs="?")
    parser.add_argument("--b07", action="store_true", help="Enable the offline BLOCKAGE ID 7 detector")
    parser.add_argument("photos", type=Path)
    args = parser.parse_args()
    print(json.dumps(evaluate(args.references, args.photos, b07=args.b07), indent=2, allow_nan=False))
