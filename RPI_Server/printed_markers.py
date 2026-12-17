"""Experimental recognition of known printed test images, not real hazards."""

import json
import math
from pathlib import Path

import cv2
import numpy as np


MARKER_CLASSES = frozenset({"FIRE", "BLOCKAGE", "CLEAR"})


def reference_config(config_path):
    """Accept the existing manifest or a folder of class subdirectories."""
    config_path = Path(config_path)
    if config_path.is_dir():
        items = []
        for label in sorted(MARKER_CLASSES):
            for path in sorted((config_path / label).glob("*")):
                if path.is_file() and not path.name.startswith(".") and path.suffix.lower() in (".jpg", ".jpeg", ".png"):
                    name = path.relative_to(config_path).as_posix()
                    items.append({"id": name, "class": label, "path": name})
        return config_path, items
    with config_path.open(encoding="utf-8") as file:
        config = json.load(file)
    if not isinstance(config, dict) or set(config) != {"references"} or not isinstance(config["references"], list):
        raise ValueError("Marker configuration must contain a references list")
    return config_path.parent, config["references"]


def load_recognizer(config_path):
    """Load explicitly configured local reference images."""
    base, items = reference_config(config_path)
    references = {}
    for reference in items:
        if not isinstance(reference, dict) or set(reference) != {"id", "class", "path"}:
            raise ValueError("Each marker reference needs id, class and path")
        name, marker_class, path = reference["id"], reference["class"], reference["path"]
        if not isinstance(name, str) or not name or name in references:
            raise ValueError("Marker reference IDs must be unique nonempty strings")
        if not isinstance(path, str) or not path:
            raise ValueError(f"{name}: path must be a nonempty string")
        image_path = base / path
        image_bytes = image_path.read_bytes()
        if not image_bytes:
            raise ValueError(f"{name}: reference image is empty")
        image = cv2.imdecode(np.frombuffer(image_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError(f"{name}: unable to decode reference image")
        references[name] = {"class": marker_class, "image": image}
    return PrintedMarkerRecognizer(references)


class PrintedMarkerRecognizer:
    """Match configured reference images against a camera frame using ORB."""

    def __init__(self, references):
        if not isinstance(references, dict) or not references:
            raise ValueError("At least one named reference is required")
        if any(not isinstance(name, str) or not name for name in references):
            raise ValueError("Reference names must be nonempty strings")
        self.orb = cv2.ORB_create(nfeatures=1600, fastThreshold=7)
        self.matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
        self.references = []
        for name, reference in sorted(references.items()):
            if not isinstance(reference, dict) or set(reference) != {"class", "image"}:
                raise ValueError(f"{name}: expected class and image")
            marker_class = reference["class"]
            if not isinstance(marker_class, str) or marker_class not in MARKER_CLASSES:
                raise ValueError(f"{name}: invalid marker class")
            image = self._gray(reference["image"], name)
            keypoints, descriptors = self.orb.detectAndCompute(image, None)
            if descriptors is None or len(keypoints) < 12:
                raise ValueError(f"{name}: reference has too few visual features")
            self.references.append((name, marker_class, image.shape, keypoints, descriptors))
        self.classes = frozenset(item[1] for item in self.references)

    @staticmethod
    def _gray(image, name):
        if not isinstance(image, np.ndarray) or image.dtype != np.uint8 or image.size == 0:
            raise ValueError(f"{name}: expected a nonempty uint8 image")
        if image.ndim == 2:
            return image
        if image.ndim == 3 and image.shape[2] == 3:
            return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        raise ValueError(f"{name}: expected a grayscale or BGR image")

    def detect(self, frame):
        """Return matched image polygons in normalized frame coordinates.

        Match scores describe geometric consistency, not calibrated confidence.
        No match means unknown, not clear.
        """
        gray = self._gray(frame, "frame")
        height, width = gray.shape
        scene_points, scene_descriptors = self.orb.detectAndCompute(gray, None)
        if scene_descriptors is None:
            return []

        detections = []
        for name, marker_class, shape, reference_points, descriptors in self.references:
            pairs = self.matcher.knnMatch(scene_descriptors, descriptors, k=2)
            matches = [pair[0] for pair in pairs if len(pair) == 2 and pair[0].distance < 0.75 * pair[1].distance]
            for _ in range(3):
                if len(matches) < 10:
                    break
                source = np.float32([reference_points[match.trainIdx].pt for match in matches])
                target = np.float32([scene_points[match.queryIdx].pt for match in matches])
                transform, mask = cv2.findHomography(source, target, cv2.RANSAC, 4.0)
                if transform is None or mask is None:
                    break
                inliers = mask.ravel().astype(bool)
                count = int(inliers.sum())
                ratio = count / len(matches)
                if count < 10 or ratio < 0.25:
                    break
                ref_height, ref_width = shape
                inlier_source = source[inliers]
                if (np.ptp(inlier_source[:, 0]) < ref_width * 0.1 or
                        np.ptp(inlier_source[:, 1]) < ref_height * 0.1):
                    break
                corners = np.float32([[[0, 0], [ref_width - 1, 0],
                                       [ref_width - 1, ref_height - 1], [0, ref_height - 1]]])
                polygon = cv2.perspectiveTransform(corners, transform)[0]
                if not np.isfinite(polygon).all():
                    break
                if not cv2.isContourConvex(polygon.astype(np.float32)):
                    break
                area = abs(cv2.contourArea(polygon))
                if (area < width * height * 0.005 or area > width * height * 1.05 or
                        np.any(polygon[:, 0] < -width * 0.05) or
                        np.any(polygon[:, 0] > width * 1.05) or
                        np.any(polygon[:, 1] < -height * 0.05) or
                        np.any(polygon[:, 1] > height * 1.05)):
                    break
                normalized = [
                    [float(np.clip(x / width, 0, 1)), float(np.clip(y / height, 0, 1))]
                    for x, y in polygon
                ]
                detections.append({
                    "reference": name,
                    "class": marker_class,
                    "polygon": normalized,
                    "inliers": count,
                    "inlier_ratio": ratio,
                })
                matches = [match for match, is_inlier in zip(matches, inliers) if not is_inlier]
        return detections


def map_markers(detections, regions, edge_ids):
    """Associate image markers with explicitly calibrated camera regions."""
    if not isinstance(regions, list):
        raise ValueError("Camera regions must be a list")
    if not isinstance(detections, list):
        raise ValueError("Camera detections must be a list")
    mapped = []
    unmapped = []
    states = {}
    calibrated = []
    for region in regions:
        if not isinstance(region, dict) or set(region) != {"segment", "polygon"}:
            raise ValueError("Each region must contain segment and polygon")
        segment = region["segment"]
        if not isinstance(segment, str) or segment not in edge_ids:
            raise ValueError(f"Unknown segment: {segment}")
        try:
            polygon = np.asarray(region["polygon"], dtype=np.float32)
        except (TypeError, ValueError) as error:
            raise ValueError(f"Invalid region for segment: {segment}") from error
        if (polygon.ndim != 2 or polygon.shape[1] != 2 or len(polygon) < 3 or
                not np.isfinite(polygon).all() or np.any(polygon < 0) or np.any(polygon > 1) or
                abs(cv2.contourArea(polygon)) < 1e-6 or not cv2.isContourConvex(polygon)):
            raise ValueError(f"Invalid region for segment: {segment}")
        states[segment] = "unknown"
        calibrated.append((segment, polygon))
    for detection in detections:
        if (not isinstance(detection, dict) or not isinstance(detection.get("class"), str)
                or detection["class"] not in MARKER_CLASSES or "polygon" not in detection):
            raise ValueError("Invalid detection class")
        try:
            marker_polygon = np.asarray(detection["polygon"], dtype=np.float32)
        except (TypeError, ValueError) as error:
            raise ValueError("Invalid detection polygon") from error
        if (marker_polygon.shape != (4, 2) or not np.isfinite(marker_polygon).all() or
                np.any(marker_polygon < 0) or np.any(marker_polygon > 1) or
                abs(cv2.contourArea(marker_polygon)) < 1e-6 or
                not cv2.isContourConvex(marker_polygon)):
            raise ValueError("Invalid detection polygon")
        matching = {
            segment for segment, polygon in calibrated
            if all(cv2.pointPolygonTest(polygon, (float(point[0]), float(point[1])), False) >= 0
                   for point in marker_polygon)
        }
        if len(matching) == 1:
            mapped.append({**detection, "segment": matching.pop()})
        else:
            unmapped.append(detection)
    for marker in mapped:
        segment = marker["segment"]
        if marker["class"] == "BLOCKAGE":
            states[segment] = "blocked"
        elif marker["class"] == "CLEAR" and states[segment] == "unknown":
            states[segment] = "clear"
    # FIRE does not block a segment, but it overrides a CLEAR assertion.
    for marker in mapped:
        if marker["class"] == "FIRE" and states[marker["segment"]] == "clear":
            states[marker["segment"]] = "unknown"
    return {"segments": states, "markers": mapped, "unmapped": unmapped}


def load_camera_regions(path, camera_ids, edge_ids):
    """Validate explicit normalized image regions before starting listeners."""
    with Path(path).open(encoding="utf-8") as file:
        regions = json.load(file)
    if not isinstance(regions, dict) or set(regions).difference(camera_ids):
        raise ValueError("Expected a mapping of registered camera IDs to regions")
    for polygons in regions.values():
        map_markers([], polygons, edge_ids)
    return {key: value for key, value in regions.items() if value}


def map_camera_observations(cameras, edge_ids, timestamp, max_age):
    """Fuse calibrated observations without assuming coverage."""
    if not isinstance(cameras, list):
        raise ValueError("Camera observations must be a list")
    if (isinstance(timestamp, bool) or not isinstance(timestamp, (int, float))
            or not math.isfinite(timestamp)):
        raise ValueError("Snapshot timestamp must be finite")
    states = {}
    markers = []
    unmapped = []
    seen = set()
    for camera in cameras:
        if not isinstance(camera, dict) or set(camera) != {"id", "timestamp", "regions", "detections"}:
            raise ValueError("Each camera needs id, timestamp, regions and detections")
        camera_id, observed = camera["id"], camera["timestamp"]
        if not isinstance(camera_id, str) or not camera_id or camera_id in seen:
            raise ValueError("Camera IDs must be unique nonempty strings")
        seen.add(camera_id)
        if observed is not None and (isinstance(observed, bool) or
                not isinstance(observed, (int, float)) or not math.isfinite(observed)):
            raise ValueError(f"{camera_id}: timestamp must be finite or null")
        result = map_markers(camera["detections"], camera["regions"], edge_ids)
        fresh = observed is not None and 0 <= timestamp - observed <= max_age
        if not fresh:
            result = map_markers([], camera["regions"], edge_ids)
        elif any(item["class"] in ("BLOCKAGE", "FIRE") for item in result["unmapped"]):
            result["segments"] = {
                segment: "unknown" if state == "clear" else state
                for segment, state in result["segments"].items()
            }
        for segment, state in result["segments"].items():
            states.setdefault(segment, []).append(state)
        markers.extend({**marker, "camera_id": camera_id} for marker in result["markers"])
        unmapped.extend({**marker, "camera_id": camera_id} for marker in result["unmapped"])
    return {
        "segments": {
            segment: "blocked" if "blocked" in observations else
                     "clear" if all(state == "clear" for state in observations) else "unknown"
            for segment, observations in states.items()
        },
        "markers": markers,
        "unmapped": unmapped,
    }
