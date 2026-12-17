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


def evaluate(config_path, manifest_path):
    recognizer = load_recognizer(config_path)
    base, items = reference_config(config_path)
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
        detections = recognizer.detect(frame)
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
            "false_positive_rate": fp / (fp + tn) if fp + tn else None,
        }
    return {"frames": len(results), "class_presence": metrics,
            "exact_set_accuracy": sum(r["expected"] == r["predicted"] for r in results) / len(results),
            "median_detection_ms": median(r["detection_ms"] for r in results), "results": results}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("references", type=Path)
    parser.add_argument("photos", type=Path)
    args = parser.parse_args()
    print(json.dumps(evaluate(args.references, args.photos), indent=2, allow_nan=False))
