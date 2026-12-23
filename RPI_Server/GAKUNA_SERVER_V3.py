"""
GaKuna Server
-------------
Hosts a web dashboard AND manages TCP connections to ESP32 nodes.
Integrates OpenCV-based blockage detection from ESP32-CAM.
Run with: python3 server.py
Access dashboard at: http://<pi-ip>:8080
"""

import json
from functools import wraps
import math
import os
import re
import socket
import sqlite3
import struct
import subprocess
import threading
import time
import urllib.request
from contextlib import closing
from urllib.parse import urlparse

import cv2
import numpy as np
from flask import Flask, render_template_string, jsonify, request, Response, has_request_context
from flask_socketio import SocketIO, emit
import scenario_recording
import verified_control
import baseline
from printed_markers import load_camera_regions, load_recognizer, map_camera_observations, reference_config
from sign_preview import load_sign_map
from routing import EDGE_IDS, GRAPH as BUILDING_GRAPH, MAX_AGE_SECONDS, calculate_routes

app = Flask(__name__)
with open(os.path.join(os.path.dirname(__file__), "sensor_inventory.json"), encoding="utf-8") as f:
    THERMAL_INSTALLED = json.load(f)
if (set(THERMAL_INSTALLED) != {n for n, p in BUILDING_GRAPH["points"].items() if p.get("sensor")}
        or any(v is not None and type(v) is not bool for v in THERMAL_INSTALLED.values())):
    raise ValueError("Expected true, false or null for each node in sensor_inventory.json")
MARKER_RECOGNIZER = None
MARKER_LOAD_ERROR = None
MARKER_DIRECTORY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "marker_images")
CAMERA_REGIONS = {}
SIGN_PREVIEW_MAP = load_sign_map(os.environ.get("GAKUNA_SIGN_PREVIEW") or
                                 os.path.join(os.path.dirname(__file__), "sign_directions.json"))
app.config['SECRET_KEY'] = os.urandom(32)
socketio = SocketIO(
    app,
    async_mode='threading',
    manage_session=False,
)


def dashboard_addresses():
    try:
        addresses = socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        return set()
    return {ip for ip in addresses if re.match(r"^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)", ip)}


LAN_ADDRESSES = dashboard_addresses()


def local_dashboard(environ, start_response):
    # Apply the same boundary to Flask and Socket.IO without trusting proxy headers.
    host = environ.get("HTTP_HOST", "").lower()
    origin = environ.get("HTTP_ORIGIN")
    peer = environ.get("REMOTE_ADDR")
    local = peer in ("127.0.0.1", "::1") and re.fullmatch(r"(localhost|127\.0\.0\.1)(:[0-9]+)?", host)
    address = host.split(":")[0]
    lan = (address in LAN_ADDRESSES and host == address + ":8080" and
           peer == address)
    if (not (local or lan) or
            (origin and origin != "http://" + host) or
            (environ.get("HTTP_SEC_FETCH_SITE") == "cross-site" and
             (environ.get("REQUEST_METHOD") != "GET" or environ.get("PATH_INFO") != "/"))):
        start_response("403 Forbidden", [("Content-Type", "text/plain")])
        return [b"Dashboard access denied."]
    if lan and environ.get("REQUEST_METHOD") not in ("GET", "HEAD") and environ.get("PATH_INFO") != "/socket.io/":
        start_response("403 Forbidden", [("Content-Type", "application/json")])
        return [b'{"error":"Laptop IP viewing only. Use localhost for controls."}']
    return dashboard_transport(environ, start_response)


dashboard_transport = app.wsgi_app
app.wsgi_app = local_dashboard

# ─────────────────────────────────────────────
# NODE CONFIGURATION
# ─────────────────────────────────────────────
DEFAULT_NODE_CONFIG = [
    {"id": "node_11", "name": "Node 11 - Floor 1 left end", "ip": "DHCP", "port": 5001},
    {"id": "node_12", "name": "Node 12 - Floor 1 right end", "ip": "DHCP", "port": 5001},
    {"id": "node_21", "name": "Node 21 - Floor 2 left end", "ip": "DHCP", "port": 5001},
    {"id": "node_22", "name": "Node 22 - Floor 2 middle", "ip": "DHCP", "port": 5001},
    {"id": "node_23", "name": "Node 23 - Floor 2 right end", "ip": "DHCP", "port": 5001},
]
DEFAULT_NODE_CONFIG_BY_ID = {node["id"]: node for node in DEFAULT_NODE_CONFIG}
LEGACY_NODE_ID_MAP = {
    "node_1": "node_11",
    "node_2": "node_12",
    "node_3": "node_21",
    "node_4": "node_22",
    "node_5": "node_23",
}
CAMERA_NODE_ASSIGNMENTS = {
    "cam_1": "node_11",
    "cam_2": "node_12",
    "cam_3": "node_21",
    "cam_4": "node_22",
    "cam_5": "node_23",
}


def canonical_node_id(node_id):
    if not isinstance(node_id, str):
        return node_id
    return LEGACY_NODE_ID_MAP.get(node_id, node_id)


def canonical_camera_node_id(camera_id, node_id):
    if isinstance(node_id, str) and node_id in LEGACY_NODE_ID_MAP:
        if isinstance(camera_id, str) and camera_id in CAMERA_NODE_ASSIGNMENTS:
            return CAMERA_NODE_ASSIGNMENTS[camera_id]
        return canonical_node_id(node_id)
    return node_id


def migrate_node_registry(database):
    for old_id, new_id in LEGACY_NODE_ID_MAP.items():
        old_node = database.execute(
            "SELECT ip, port FROM node_registry WHERE id = ?",
            (old_id,),
        ).fetchone()
        if not old_node:
            continue

        canonical = DEFAULT_NODE_CONFIG_BY_ID[new_id]
        existing_node = database.execute(
            "SELECT ip FROM node_registry WHERE id = ?",
            (new_id,),
        ).fetchone()
        if existing_node:
            if existing_node[0] == "DHCP" and old_node[0] != "DHCP":
                database.execute(
                    "UPDATE node_registry SET ip = ?, port = ? WHERE id = ?",
                    (old_node[0], old_node[1], new_id),
                )
            database.execute(
                "UPDATE node_registry SET name = ? WHERE id = ?",
                (canonical["name"], new_id),
            )
            database.execute("DELETE FROM node_registry WHERE id = ?", (old_id,))
        else:
            database.execute(
                "UPDATE node_registry SET id = ?, name = ? WHERE id = ?",
                (new_id, canonical["name"], old_id),
            )
DATABASE_PATH = os.environ.get(
    "GAKUNA_DATABASE_PATH",
    os.environ.get(
        "GAKUNA_NODE_DB_PATH",
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "gakuna_nodes.db"),
    ),
)
scenario_recording.initialize(DATABASE_PATH)


def system_setting(enabled=None):
    with closing(sqlite3.connect(DATABASE_PATH)) as database, database:
        database.execute("CREATE TABLE IF NOT EXISTS system_power (id INTEGER PRIMARY KEY, enabled INTEGER NOT NULL)")
        if enabled is not None:
            database.execute("INSERT OR REPLACE INTO system_power VALUES (1, ?)", (int(enabled),))
        row = database.execute("SELECT enabled FROM system_power WHERE id=1").fetchone()
        return bool(row[0]) if row else True


system_enabled = system_setting()
system_generation = 0


def load_node_configs():
    with closing(sqlite3.connect(DATABASE_PATH)) as database:
        with database:
            database.execute("""
                CREATE TABLE IF NOT EXISTS node_registry (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    ip TEXT NOT NULL,
                    port INTEGER NOT NULL
                )
            """)
            migrate_node_registry(database)
            database.executemany(
                "INSERT OR IGNORE INTO node_registry (id, name, ip, port) VALUES (?, ?, ?, ?)",
                [(node["id"], node["name"], node["ip"], node["port"]) for node in DEFAULT_NODE_CONFIG],
            )
            database.row_factory = sqlite3.Row
            rows = database.execute(
                "SELECT id, name, ip, port FROM node_registry ORDER BY rowid"
            ).fetchall()
    return [dict(row) for row in rows]

NODE_CONFIG = load_node_configs()

FLOOR_MAP_NODES = [
    {"id": "node_11", "label": "11", "area": "Floor 1 · Left end", "floor": 1, "left": 6.7, "top": 55.0, "edge": "left"},
    {"id": "node_12", "label": "12", "area": "Floor 1 · Right end", "floor": 1, "left": 95.0, "top": 55.0, "edge": "right"},
    {"id": "node_21", "label": "21", "area": "Floor 2 · Left end", "floor": 2, "left": 5.9, "top": 60.0, "edge": "left"},
    {"id": "node_22", "label": "22", "area": "Floor 2 · Middle", "floor": 2, "left": 50.0, "top": 66.0},
    {"id": "node_23", "label": "23", "area": "Floor 2 · Right end", "floor": 2, "left": 94.0, "top": 60.0, "edge": "right"},
]

ALERT_THRESHOLD_KEYS = (
    "ambient_warning_c",
    "ambient_critical_c",
    "thermal_warning_c",
    "thermal_critical_c",
)


def load_alert_thresholds():
    with closing(sqlite3.connect(DATABASE_PATH)) as database:
        with database:
            database.execute("""
                CREATE TABLE IF NOT EXISTS dashboard_settings (
                    key TEXT PRIMARY KEY,
                    value REAL
                )
            """)
            database.executemany(
                "INSERT OR IGNORE INTO dashboard_settings (key, value) VALUES (?, NULL)",
                [(key,) for key in ALERT_THRESHOLD_KEYS],
            )
            rows = database.execute(
                "SELECT key, value FROM dashboard_settings"
            ).fetchall()
    return {key: value for key, value in rows}


ALERT_THRESHOLDS = load_alert_thresholds()

# Listen on all interfaces; ESP32s connect to the Pi's router-assigned address.
PI_HOST = '0.0.0.0'
ESP32_SERVER_PORT = 5001
CAMERA_STREAM_PORT = 8081
MAX_NODE_MESSAGE_BYTES = 32 * 1024
NODE_SOCKET_TIMEOUT_SECONDS = 15
CAMERA_STATUS_INTERVAL_SECONDS = 1
VALID_COMMANDS = ("LEFT", "RIGHT", "STOP", "OFF")
hardware_enabled = False
hardware_mode = "graph"
hardware_model = None
hardware_lock = threading.RLock()
# Only the owning local socket can replace a frozen demonstration frame.
demo_session = None
passage_reports = {}
PASSAGE_TTL = 30
SOUND_TRACKS      = {
    1: "Go left",
    2: "Go right",
    3: "Do not proceed here",
    4: "Go down",
    5: "Go up",
    6: "Go to the other side",
}

# ─────────────────────────────────────────────
# CAMERA CONFIGURATION
# Each camera maps to a node it monitors
# ─────────────────────────────────────────────
DEFAULT_CAMERA_CONFIG = [
    {
        "id":         "cam_1",
        "name":       "Camera - Node 11",
        "url":        None,  # Uses the ESP32-CAM TCP stream on CAMERA_STREAM_PORT
        "node_id":    "node_11",
        "enabled":    True,
    },
    {
        "id":         "cam_2",
        "name":       "Camera - Node 12",
        "url":        None,
        "node_id":    "node_12",
        "enabled":    True,
    },
    {
        "id":         "cam_3",
        "name":       "Camera - Node 21",
        "url":        None,
        "node_id":    "node_21",
        "enabled":    True,
    },
    {
        "id":         "cam_4",
        "name":       "Camera - Node 22",
        "url":        None,
        "node_id":    "node_22",
        "enabled":    True,
    },
    {
        "id":         "cam_5",
        "name":       "Camera - Node 23",
        "url":        None,
        "node_id":    "node_23",
        "enabled":    True,
    },
]

def load_camera_configs():
    with closing(sqlite3.connect(DATABASE_PATH)) as database:
        with database:
            database.execute("""
                CREATE TABLE IF NOT EXISTS camera_registry (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    url TEXT,
                    node_id TEXT NOT NULL,
                    enabled INTEGER NOT NULL
                )
            """)
            database.executemany(
                "INSERT OR IGNORE INTO camera_registry (id, name, url, node_id, enabled) VALUES (?, ?, ?, ?, ?)",
                [
                    (
                        camera["id"],
                        camera["name"],
                        camera["url"],
                        camera["node_id"],
                        int(camera["enabled"]),
                    )
                    for camera in DEFAULT_CAMERA_CONFIG
                ],
            )
            for camera_id, node_id in database.execute(
                "SELECT id, node_id FROM camera_registry"
            ).fetchall():
                if node_id in LEGACY_NODE_ID_MAP:
                    database.execute(
                        "UPDATE camera_registry SET node_id = ? WHERE id = ?",
                        (canonical_camera_node_id(camera_id, node_id), camera_id),
                    )
            database.row_factory = sqlite3.Row
            rows = database.execute(
                "SELECT id, name, url, node_id, enabled FROM camera_registry ORDER BY rowid"
            ).fetchall()
    return [
        {**dict(row), "enabled": bool(row["enabled"])}
        for row in rows
    ]

CAMERA_CONFIG = load_camera_configs()

# ─────────────────────────────────────────────
# OPENCV CALIBRATION SETTINGS
# Follow these steps to calibrate:
# 1. Get an object exactly KNOWN_WIDTH cm wide
# 2. Hold it exactly KNOWN_DISTANCE cm from camera
# 3. Run script, note the pixel width of that object
# 4. Set CALIBRATION_PIXEL_WIDTH to that number
# ─────────────────────────────────────────────
KNOWN_DISTANCE          = 30.0   # cm
KNOWN_WIDTH             = 10.0   # cm
CALIBRATION_PIXEL_WIDTH = 120    # pixels — measure and update this

FOCAL_LENGTH = (CALIBRATION_PIXEL_WIDTH * KNOWN_DISTANCE) / KNOWN_WIDTH
print(f"[CAM] Focal length: {FOCAL_LENGTH:.2f}px")

# Blockage detection thresholds
BLOCKAGE_MIN_AREA      = 500    # minimum contour area in pixels
BLOCKAGE_THRESHOLD     = 60     # darkness threshold (0-255), lower = darker
BLOCKAGE_DISTANCE_WARN = 50.0   # cm — closer than this = blocked warning

# ─────────────────────────────────────────────
# CAMERA STATE
# ─────────────────────────────────────────────
class CameraState:
    def __init__(self, config):
        self.id       = config["id"]
        self.name     = config["name"]
        self.url      = config["url"]
        self.ip       = None
        self.node_id  = config["node_id"]
        self.enabled  = config["enabled"]
        self.blocked  = False
        self.debris_count   = 0
        self.closest_debris = None   # cm
        self.last_seen      = None
        self.last_seen_epoch = None
        self.error          = None
        self.raw_frame = None
        self.raw_seen = 0
        self.latest_frame   = None   # JPEG bytes for live view
        self.stream_connections = set()
        self.tcp_frame      = None   # Raw JPEG received from ESP32-CAM
        self.tcp_seen       = 0.0
        self.tcp_sequence   = 0
        self.tcp_processed  = 0
        self.marker_frame = None
        self.marker_frame_epoch = None
        self.marker_sequence = 0
        self.marker_processed = 0
        self.marker_generation = 0
        self.marker_detections = None
        self.marker_last_epoch = None
        self.marker_error = None
        self.lock           = threading.Lock()

    def to_dict(self):
        now = time.time()
        last_seen_age = (
            max(0, now - self.last_seen_epoch)
            if self.last_seen_epoch is not None
            else None
        )
        marker_age = (
            now - self.marker_last_epoch
            if self.marker_last_epoch is not None
            else None
        )
        marker_status = (
            "disabled" if not system_enabled or not self.enabled else
            "error" if MARKER_LOAD_ERROR else
            "disabled" if MARKER_RECOGNIZER is None else
            "error" if self.marker_error else
            "unknown" if marker_age is None or not 0 <= marker_age <= 5 or not self.marker_detections else
            "matched"
        )
        return {
            "id":             self.id,
            "name":           self.name,
            "ip":             self.ip,
            "node_id":        self.node_id,
            "enabled":        self.enabled,
            "blocked":        self.blocked,
            "debris_count":   self.debris_count,
            "closest_debris": self.closest_debris,
            "last_seen":      self.last_seen,
            "last_seen_age_seconds": last_seen_age,
            "stale":          self.enabled and (last_seen_age is None or last_seen_age > 5),
            "error":          self.error,
            "printed_markers": {
                "status": marker_status,
                "age_seconds": marker_age,
                "detections": self.marker_detections if marker_status == "matched" else [],
                "error": (MARKER_LOAD_ERROR or self.marker_error) if marker_status == "error" else None,
            },
        }

cameras = {cfg["id"]: CameraState(cfg) for cfg in CAMERA_CONFIG}
cameras_lock = threading.RLock()

def camera_snapshot():
    with cameras_lock:
        return list(cameras.values())

def get_camera(camera_id):
    if not isinstance(camera_id, str):
        return None
    with cameras_lock:
        return cameras.get(camera_id)

def camera_matches_ip(cam, ip):
    with cam.lock:
        camera_ip = cam.ip
    url_host = urlparse(cam.url).hostname if cam.url else None
    return camera_ip == ip or url_host == ip

# ─────────────────────────────────────────────
# NODE STATE MANAGER
# ─────────────────────────────────────────────
class NodeState:
    def __init__(self, config):
        self.id               = config["id"]
        self.name             = config["name"]
        self.ip               = config["ip"]
        self.port             = config["port"]
        self.temperature      = None
        self.temperature_last_epoch = None
        self.humidity         = None
        self.humidity_last_epoch = None
        self.firmware_version = None
        self.seismic          = None
        self.blocked          = False
        self.thermal          = None    # MLX90640 hotspot (°C)
        self.thermal_min      = None
        self.thermal_max      = None
        self.thermal_img      = None    # rendered thermal JPeg bytes
        self.thermal_last     = None
        self.thermal_frame_last_epoch = None
        self.route_thermal    = None
        self.route_thermal_last_epoch = None
        self.connected        = False
        self.last_seen        = None
        self.last_seen_epoch  = None
        self.conn             = None
        self.lock             = threading.RLock()
        self.test_mode        = "disabled"
        self.test_pending_since = None
        self.control_protocol = None
        self.reported_armed   = None
        self.reported_sign    = None
        self.standby_capable = False
        self.system_on = None
        self.audio_ready = False
        self.reset_commands()

    def reset_commands(self, *, keep_override=False):
        if not keep_override:
            self.override = False
            self.override_command = None
        self.current_sign = "STOP"
        self.sign_seq = self.sound_seq = 0
        self.sign_ack = self.sound_ack = 0
        self.sign_sent_at = self.sign_ack_ms = None
        self.sign_pending_since = None
        self.decision = "Waiting for hardware"
        self.destination = None

    def to_dict(self):
        last_seen_age = (
            max(0, time.time() - self.last_seen_epoch)
            if self.last_seen_epoch is not None
            else None
        )
        return {
            "id":               self.id,
            "name":             self.name,
            "ip":               self.ip,
            "port":             self.port,
            "temperature":      self.temperature,
            "temperature_age_seconds": (
                max(0, time.time() - self.temperature_last_epoch)
                if self.temperature_last_epoch is not None else None
            ),
            "humidity":         self.humidity,
            "firmware_version": self.firmware_version,
            "seismic":          self.seismic,
            "blocked":          self.blocked,
            "thermal":          self.thermal,
            "thermal_installed": THERMAL_INSTALLED.get(self.id),
            "route_thermal_age_seconds": (
                max(0, time.time() - self.route_thermal_last_epoch)
                if self.route_thermal_last_epoch is not None and self.route_thermal is not None else None
            ),
            "thermal_min":      self.thermal_min,
            "thermal_max":      self.thermal_max,
            "thermal_last":     self.thermal_last,
            "thermal_frame_age_seconds": (
                max(0, time.time() - self.thermal_frame_last_epoch)
                if self.thermal_frame_last_epoch is not None else None
            ),
            "has_thermal":      self.thermal_img is not None,
            "current_sign":     self.current_sign,
            "override":         self.override,
            "override_command": self.override_command,
            "test_mode":        self.test_mode,
            "control_protocol": self.control_protocol,
            "reported_armed":   self.reported_armed,
            "reported_sign":    self.reported_sign,
            "standby_capable": self.standby_capable,
            "audio_ready": self.audio_ready,
            "system_on": self.system_on,
            "sign_acknowledged": (self.test_mode == "active" and self.sign_seq > 0 and
                                  self.sign_ack == self.sign_seq and self.reported_sign == self.current_sign),
            "sound_pending": self.sound_seq > self.sound_ack,
            "decision": self.decision,
            "destination": self.destination,
            "connected":        self.connected,
            "last_seen":        self.last_seen,
            "last_seen_epoch":  self.last_seen_epoch,
            "last_seen_age_seconds": last_seen_age,
            "stale":            self.connected and (last_seen_age is None or last_seen_age > 5),
        }

    def ready(self):
        return (system_enabled and self.system_on and hardware_enabled and self.test_mode == "active" and self.reported_armed
                and self.control_protocol == 3 and self.connected and self.conn is not None
                and self.last_seen_epoch is not None and 0 <= time.time() - self.last_seen_epoch <= 5)

    def write_control(self, line):
        try:
            self.conn.sendall((line + "\n").encode("ascii"))
            return True
        except OSError:
            self.connected = False
            self.conn = None
            self.test_mode = "disabled"
            self.reset_commands(keep_override=True)
            return False

    def send_command(self, command, *, automatic=False):
        with self.lock:
            if hardware_mode == "demo" and not automatic:
                return False
            if not self.ready() or (command not in VALID_COMMANDS and
                                    not (automatic and command == "CROSS" and self.audio_ready)):
                return False
            if automatic and self.override:
                return False
            if automatic and self.sign_seq and self.current_sign == command:
                return True
            seq = self.sign_seq + 1
            if not self.write_control(f"SET:{seq}:{command}"):
                return False
            self.sign_seq = seq
            self.sign_sent_at = time.perf_counter()
            self.sign_ack_ms = None
            self.current_sign = command
            if self.sign_pending_since is None:
                self.sign_pending_since = time.monotonic()
            if not automatic:
                self.override = True
                self.override_command = command
                self.decision = "Manual override"
                self.destination = None
            return True

    def send_sound(self, track):
        with self.lock:
            if hardware_mode == "demo" or type(track) is not int or track not in SOUND_TRACKS or not self.ready() or not self.audio_ready:
                return False
            if self.sound_seq != self.sound_ack:
                return False
            seq = self.sound_seq + 1
            if not self.write_control(f"PLAY:{seq}:{track}"):
                return False
            self.sound_seq = seq
            return True

    def set_test_mode(self, enabled, *, keep_override=False, standby=False):
        with self.lock:
            if not enabled:
                was_enabled = self.test_mode != "disabled"
                self.test_mode = "disabled"
                self.reset_commands(keep_override=keep_override)
                request_off = standby and self.standby_capable and self.system_on
                if (was_enabled or request_off) and self.conn:
                    try:
                        self.conn.sendall(b"STANDBY\n" if request_off else b"DISARM_TEST\n")
                        if request_off:
                            self.current_sign = "OFF"
                            self.decision = "Standby requested"
                    except OSError as error:
                        print(f"[{self.name}] Disarm send error: {error}")
                        self.connected = False
                        self.conn = None
                        return "Disarm could not be sent; device state is unconfirmed"
                elif was_enabled or request_off:
                    return "Device is disconnected; device state is unconfirmed"
                return None
            if not system_enabled or not hardware_enabled:
                return "Hardware control is disabled"
            if self.test_mode != "disabled":
                return "Test mode is already enabled or pending"
            if (not self.connected or not self.conn or self.last_seen_epoch is None or
                    not 0 <= time.time() - self.last_seen_epoch <= 5):
                return "Node must be connected with fresh telemetry"
            disarmed = self.reported_sign == "STOP" or (self.standby_capable and self.reported_sign == "OFF")
            if self.control_protocol != 3 or not self.system_on or self.reported_armed is not False or not disarmed:
                return "Updated node firmware must report a disarmed watchdog"
            try:
                self.conn.sendall(b"ARM_TEST\n")
            except OSError as error:
                print(f"[{self.name}] Arm send error: {error}")
                self.connected = False
                self.conn = None
                return "Could not send arm request"
            self.reset_commands(keep_override=True)
            self.test_pending_since = time.monotonic()
            self.test_mode = "pending"
            return None

    def update_control_report(self, data):
        with self.lock:
            if (self.test_mode == "pending" and
                    time.monotonic() - self.test_pending_since > 5):
                self.set_test_mode(False)
            protocol = data.get("control_protocol")
            armed = data.get("control_armed")
            sign = data.get("control_sign")
            sign_ack, sound_ack = data.get("sign_ack"), data.get("sound_ack")
            self.system_on = data.get("system_on") if type(data.get("system_on")) is bool else None
            valid = (type(protocol) is int and protocol == 3 and self.system_on is not None and type(armed) is bool
                     and sign in (*VALID_COMMANDS, "CROSS") and type(data.get("audio_ready")) is bool
                     and type(sign_ack) is int and 0 <= sign_ack <= self.sign_seq
                     and type(sound_ack) is int and 0 <= sound_ack <= self.sound_seq)
            self.audio_ready = valid and data["audio_ready"]
            if valid:
                self.sign_ack, self.sound_ack = sign_ack, sound_ack
                if sign_ack == self.sign_seq and sign == self.current_sign:
                    if self.sign_sent_at is not None and self.sign_ack_ms is None:
                        self.sign_ack_ms = (time.perf_counter() - self.sign_sent_at) * 1000
                    self.sign_pending_since = None
                elif self.test_mode == "active" and self.sign_pending_since is None:
                    self.sign_pending_since = time.monotonic()
            self.control_protocol = protocol if valid else None
            self.standby_capable = valid and data.get("standby_capable") is True
            self.reported_armed = armed if valid else None
            self.reported_sign = sign if valid else None
            if not system_enabled or not self.system_on:
                self.test_mode = "disabled"
                self.reset_commands(keep_override=system_enabled and hardware_enabled)
                self.current_sign = "OFF"
                self.decision = "System off" if not system_enabled else "Waiting for system"
            elif self.test_mode == "pending" and valid and armed and sign == "STOP":
                self.test_mode = "active"
            elif self.test_mode == "active" and (not valid or not armed):
                self.set_test_mode(False)

    def test_heartbeat(self):
        with self.lock:
            if self.test_mode == "disabled":
                return
            stale = (not self.connected or not self.conn or self.last_seen_epoch is None or
                     not 0 <= time.time() - self.last_seen_epoch <= 5)
            if (not system_enabled or not hardware_enabled or stale or
                    (self.sign_pending_since is not None and time.monotonic() - self.sign_pending_since > 5) or
                    (self.test_mode == "pending" and time.monotonic() - self.test_pending_since > 5)):
                self.set_test_mode(False, keep_override=system_enabled and hardware_enabled and stale)
                return
            try:
                self.conn.sendall(b"HEARTBEAT\n")
            except OSError as error:
                print(f"[{self.name}] Heartbeat send error: {error}")
                self.test_mode = "disabled"
                self.reset_commands(keep_override=True)
                self.connected = False
                self.conn = None


def automatic_output(node, estimate):
    if not estimate or estimate["valid_for_seconds"] <= 0:
        return "STOP", "Live estimate unavailable", None
    route = estimate["routes"].get(node.id)
    if not route or route["status"] == "no_route":
        return "STOP", "No route", None
    if node.blocked:
        return "STOP", "Blockage reported", None
    if route["status"] != "prototype" or len(route["points"]) < 2:
        return "STOP", "Uncertain route", None
    next_point = route["points"][1]
    entry = SIGN_PREVIEW_MAP.get(node.id, {}).get(next_point)
    if not entry:
        return "STOP", "Unmapped direction", None
    if entry["arrow"] == "CROSS" and not node.audio_ready:
        return "STOP", "Stair audio unavailable", None
    if entry["track"] != {"LEFT": 1, "RIGHT": 2, "CROSS": 4}[entry["arrow"]]:
        return "STOP", "Unsupported audio mapping", None
    return entry["arrow"], "Live routing", next_point


def verified_estimate(estimate, fleet):
    unavailable = set(THERMAL_INSTALLED)
    previous = {}
    for node in fleet:
        with node.lock:
            if node.ready() and not node.override and not node.blocked and node.id in SIGN_PREVIEW_MAP:
                unavailable.discard(node.id)
                if (node.sign_seq and node.sign_ack == node.sign_seq and
                        node.current_sign == node.reported_sign and node.reported_sign != "OFF"):
                    previous[node.id] = "DOWN" if node.reported_sign == "CROSS" else node.reported_sign
    history = tuple(previous[n] for n in sorted(THERMAL_INSTALLED)) if previous.keys() >= THERMAL_INSTALLED.keys() else None
    return verified_control.decide(hardware_model, estimate, unavailable, history)


def verified_output(node, current, event, by_id):
    if not current or not event.get("paths"):
        return "STOP", "V5 unavailable or expired", None
    sign, reason, next_point = automatic_output(node, current)
    source = event["source"]
    if sign == "STOP":
        if node.blocked:
            reason = "Blockage reported"
        elif node.id in event["excluded"]:
            reason = "Board unavailable at decision time"
        elif current["routes"][node.id]["status"] == "no_route":
            reason = "No verified path"
        return sign, source + " / " + reason, None
    # A direction is withheld until each downstream board has acknowledged
    # the intended path. A manual sign is never used to complete an auto path.
    for point in event["paths"][node.id]:
        if point not in THERMAL_INSTALLED:
            continue
        other = by_id.get(point)
        if not other:
            return "STOP", "Missing downstream sign", None
        with other.lock:
            action = event["selected"][event["nodes"].index(point)]
            intended = "CROSS" if action == "DOWN" else action
            mapped = automatic_output(other, current)[0]
            if mapped != intended or not other.ready() or other.override or other.blocked:
                return "STOP", "Unverified sign mapping or board", None
            if point != node.id and not (other.sign_seq and other.sign_ack == other.sign_seq
                    and other.reported_sign == other.current_sign == intended):
                return "STOP", "Awaiting " + point + " acknowledgment", None
    return sign, source, next_point


def stop_sign_demo():
    """Called under hardware_lock. Never switch automatically to live routing."""
    global hardware_enabled, hardware_mode, demo_session
    if hardware_mode != "demo":
        return
    targets = demo_session["targets"]
    hardware_enabled, hardware_mode, demo_session = False, "graph", None
    failed = []
    for node in targets:
        if node.set_test_mode(False, standby=True):
            failed.append(node.id)
        socketio.emit("node_update", node.to_dict())
    socketio.emit("hardware_control", dict(enabled=False, mode="graph", unconfirmed=failed))
    return failed


def demo_cycle():
    if time.monotonic() >= demo_session["until"]:
        stop_sign_demo()
        return
    for node in demo_session["targets"]:
        with node.lock:
            node.test_heartbeat()
            sign = demo_session["signs"][node.id]
            if node.ready():
                node.decision = "Simulation demo"
                if not node.send_command(sign, automatic=True):
                    node.set_test_mode(False, standby=True)
        socketio.emit("node_update", node.to_dict())
    if all(n.test_mode == "disabled" for n in demo_session["targets"]):
        stop_sign_demo()


def control_cycle(*, arm=False):
    with hardware_lock:
        if not system_enabled or not hardware_enabled:
            return
        if hardware_mode == "demo":
            demo_cycle()
            return
        fleet = node_snapshot()
        by_id = {n.id: n for n in fleet}
        use_v5 = hardware_mode == "v5"
        expires = 0
        event = {"source": "STOP", "timestamp": time.time(), "fallback": "Live estimate unavailable"}
        try:
            estimate = live_route_estimate()
            expires = time.perf_counter() + estimate["valid_for_seconds"]
            if use_v5:
                estimate, event = verified_estimate(estimate, fleet)
        except Exception as error:
            print(f"[CONTROL] Live estimate failed: {error}")
            estimate = None
        event["boards"] = {}
        for node in fleet:
            with node.lock:
                if node.test_mode == "disabled":
                    if arm and node.id in SIGN_PREVIEW_MAP:
                        node.set_test_mode(True)
                else:
                    node.test_heartbeat()
                    if node.ready() and node.override and not node.sign_seq:
                        node.send_command(node.override_command)
                    elif node.ready() and not node.override:
                        current = estimate if estimate and time.perf_counter() < expires else None
                        if use_v5:
                            sign, node.decision, node.destination = verified_output(node, current, event, by_id)
                            if time.perf_counter() >= expires:
                                sign, node.decision, node.destination = "STOP", "V5 estimate expired", None
                        else:
                            sign, node.decision, node.destination = automatic_output(node, current)
                        node.send_command(sign, automatic=True)
                if use_v5:
                    event["boards"][node.id] = dict(mode=node.test_mode, override=node.override,
                        decision=node.decision, requested=node.current_sign, reported=node.reported_sign,
                        sequence=node.sign_seq, ack=node.sign_ack, ack_ms=node.sign_ack_ms)
            socketio.emit("node_update", node.to_dict())
        if use_v5:
            try:
                verified_control.record(DATABASE_PATH, event)
            except (sqlite3.Error, ValueError, TypeError):
                app.logger.exception("V5 cycle could not be recorded")


def supervised_heartbeat_worker():
    while True:
        control_cycle()
        time.sleep(1)

nodes = {cfg["id"]: NodeState(cfg) for cfg in NODE_CONFIG}
nodes_lock = threading.RLock()

def valid_sensor_reading(value, minimum=-300, maximum=300):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        reading = float(value)
    except OverflowError:
        return None
    if not math.isfinite(reading) or reading == -127 or not minimum <= reading <= maximum:
        return None
    return round(reading, 1)

def node_snapshot():
    with nodes_lock:
        return list(nodes.values())

baseline.register(app, baseline.Recorder(
    os.path.join(os.path.dirname(os.path.abspath(DATABASE_PATH)), "baseline_sessions"),
    node_snapshot, THERMAL_INSTALLED, lambda: system_enabled))

def get_node(node_id):
    if not isinstance(node_id, str):
        return None
    node_id = canonical_node_id(node_id)
    with nodes_lock:
        return nodes.get(node_id)

def valid_registry_id(value):
    return isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,32}', value) is not None

# ─────────────────────────────────────────────
# OPENCV DETECTION FUNCTIONS
# ─────────────────────────────────────────────
def estimate_distance(pixel_width):
    """Estimate distance in cm using pinhole camera model."""
    if pixel_width == 0:
        return None
    return (KNOWN_WIDTH * FOCAL_LENGTH) / pixel_width

def cache_clean_frame(cam, generation, data, frame, seen):
    if frame is None:
        return
    # Preserve the camera JPEG without a second lossy encode.
    if not data.startswith(bytes.fromhex("ffd8")):
        ok, encoded = cv2.imencode(".jpg", frame)
        if not ok:
            return
        data = encoded.tobytes()
    with cam.lock:
        if system_enabled and cam.enabled and generation == cam.marker_generation:
            cam.raw_frame, cam.raw_seen = data, seen


def fetch_frame(url, timeout=3, *, cam=None, camera_generation=None):
    """Fetch a JPEG frame from ESP32-CAM snapshot URL."""
    try:
        if not system_enabled:
            return None
        generation = system_generation
        resp   = urllib.request.urlopen(url, timeout=timeout)
        jpeg = resp.read()
        data = np.frombuffer(jpeg, dtype=np.uint8)
        if not system_enabled or generation != system_generation:
            return None
        frame  = cv2.imdecode(data, cv2.IMREAD_COLOR)
        if cam is not None:
            cache_clean_frame(cam, camera_generation, jpeg, frame, time.time())
        return frame
    except Exception as e:
        return None

def fetch_tcp_frame(cam):
    """Decode the newest JPEG received through the ESP32-CAM TCP stream."""
    with cam.lock:
        if not system_enabled or not cam.enabled:
            return None, None
        generation = cam.marker_generation
        data = cam.tcp_frame
        seen = cam.tcp_seen
        sequence = cam.tcp_sequence
        if data is None or sequence == cam.tcp_processed or time.time() - seen > 5:
            return None, None
        cam.tcp_processed = sequence
    encoded = np.frombuffer(data, dtype=np.uint8)
    frame = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
    cache_clean_frame(cam, generation, data, frame, seen)
    return frame, seen

def read_exact(conn, length):
    chunks = bytearray()
    while len(chunks) < length:
        chunk = conn.recv(length - len(chunks))
        if not chunk:
            return None
        chunks.extend(chunk)
    return bytes(chunks)

def handle_camera_stream(conn, addr):
    """Receive a camera ID followed by length-prefixed JPEG frames."""
    target = None
    try:
        conn.settimeout(15)
        id_length_data = read_exact(conn, 1)
        if id_length_data is None:
            return
        id_length = id_length_data[0]
        if id_length == 0 or id_length > 32:
            raise ValueError(f"Invalid camera ID length: {id_length}")

        id_data = read_exact(conn, id_length)
        if id_data is None:
            return
        camera_id = id_data.decode('ascii')
        target = get_camera(camera_id)
        if target is None:
            raise ValueError(f"Unknown camera ID {camera_id!r}")

        print(f"[CAM] {target.name} stream connected from {addr[0]}:{addr[1]}")
        with target.lock:
            target.ip = addr[0]
            target.stream_connections.add(conn)
            conn.sendall(b"1" if system_enabled and target.enabled else b"0")

        while True:
            header = read_exact(conn, 4)
            if header is None:
                break
            length = struct.unpack('<I', header)[0]
            if length == 0:  # Paused camera keepalive
                continue
            generation = system_generation
            if length > 200_000:
                raise ValueError(f"Invalid JPEG frame size: {length}")
            jpeg = read_exact(conn, length)
            if jpeg is None:
                break
            with target.lock:
                if not system_enabled or not target.enabled or generation != system_generation:
                    continue
                target.tcp_frame = jpeg
                target.tcp_seen = time.time()
                target.tcp_sequence += 1
                target.error = None
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"[CAM] Stream error from {addr[0]}: {exc}")
    finally:
        conn.close()
        if target:
            with target.lock:
                target.stream_connections.discard(conn)
            print(f"[CAM] {target.name} stream disconnected")
        else:
            print(f"[CAM] Unregistered stream disconnected: {addr[0]}")

def open_listener(host, port, backlog):
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            server.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind((host, port))
        server.listen(backlog)
        return server
    except OSError as error:
        server.close()
        raise RuntimeError(f"Cannot start listener on {host}:{port}: {error}") from error


def start_camera_stream_server(server=None):
    """Accept ESP32-CAM streams on port 8081."""
    server = server or open_listener("0.0.0.0", CAMERA_STREAM_PORT, 5)
    print(f"[CAM] TCP frame stream listening on 0.0.0.0:{CAMERA_STREAM_PORT}")

    while True:
        conn, addr = server.accept()
        stream_thread = threading.Thread(
            target=handle_camera_stream, args=(conn, addr), daemon=True
        )
        stream_thread.start()

def detect_blockage(frame):
    """
    Run OpenCV blockage detection on a frame.
    Returns: (blocked, debris_count, closest_distance, annotated_frame)
    """
    if frame is None:
        return False, 0, None, None

    # Processing pipeline
    gray    = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    _, thresh = cv2.threshold(
        blurred, BLOCKAGE_THRESHOLD, 255, cv2.THRESH_BINARY_INV
    )

    contours, _ = cv2.findContours(
        thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
    )

    debris_count    = 0
    closest_dist    = None
    annotated       = frame.copy()

    for cnt in contours:
        area = cv2.contourArea(cnt)
        if area < BLOCKAGE_MIN_AREA:
            continue

        debris_count += 1
        x, y, w, h   = cv2.boundingRect(cnt)
        distance      = estimate_distance(w)

        # Track closest object
        if distance is not None:
            if closest_dist is None or distance < closest_dist:
                closest_dist = distance

        # Color by distance
        if distance is not None and distance < 20:
            color = (0, 0, 255)      # Red — very close
        elif distance is not None and distance < 50:
            color = (0, 165, 255)    # Orange — medium
        else:
            color = (0, 255, 0)      # Green — far

        # Draw bounding box
        cv2.rectangle(annotated, (x, y), (x+w, y+h), color, 2)

        # These boxes represent dark contours, not classified objects.
        if distance is not None:
            cv2.putText(annotated, f"~{distance:.0f} cm", (x, max(14, y-5)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.4, color, 1, cv2.LINE_AA)

    blocked = (closest_dist is not None and
               closest_dist < BLOCKAGE_DISTANCE_WARN) or debris_count >= 2

    return blocked, debris_count, closest_dist, annotated

# ─────────────────────────────────────────────
# MLX90640 THERMAL FRAME RENDERING
# ─────────────────────────────────────────────
THERMAL_W        = 32     # MLX90640 native width
THERMAL_H        = 24     # MLX90640 native height
THERMAL_MIN_C    = 10.0   # colour-scale floor (°C)
THERMAL_MAX_C    = 60.0   # colour-scale ceiling (°C)
THERMAL_SCALE    = 10     # upscale factor for the preview image

def marker_overlay_rows(cam, blocked, now):
    """A recent printed match describes a sampled frame, not a physical hazard."""
    rows = [("Blockage: possible" if blocked else "Blockage: none flagged",
             (60, 180, 255) if blocked else (230, 230, 230))]
    recognizer = MARKER_RECOGNIZER
    with cam.lock:
        observed = cam.marker_last_epoch
        fresh = (system_enabled and cam.enabled and observed is not None
                 and 0 <= now - observed <= MAX_AGE_SECONDS)
        detections = cam.marker_detections if fresh else None
        error = cam.marker_error or MARKER_LOAD_ERROR
    for label in ("BLOCKAGE", "FIRE"):
        if error:
            state = "error"
        elif recognizer is None or label not in recognizer.classes:
            state = "no reference"
        elif detections is None:
            state = "unknown"
        elif any(item["class"] == label for item in detections):
            state = "MATCH"
        else:
            state = "no match"
        color = (55, 160, 255) if label == "BLOCKAGE" else (100, 100, 255)
        rows.append((f"{label.title()} print: {state}", color if state == "MATCH" else (210, 215, 220)))
    return rows


def draw_camera_overlay(frame, cam, blocked):
    rows = marker_overlay_rows(cam, blocked, time.time())
    font = cv2.FONT_HERSHEY_SIMPLEX
    scale = min(0.42, frame.shape[1] / 490)
    for index, (text, color) in enumerate(rows):
        (width, height), baseline = cv2.getTextSize(text, font, scale, 1)
        top = 3 + index * (height + baseline + 5)
        cv2.rectangle(frame, (3, top), (width + 12, top + height + baseline + 4), (18, 21, 25), -1)
        cv2.putText(frame, text, (7, top + height + 2), font, scale, color, 1, cv2.LINE_AA)


def render_thermal(frame_values):
    """
    Convert a flat 32x24 MLX90640 frame (list of °C) into a JPEG heatmap.
    Returns (jpeg_bytes, min_c, max_c) or (None, None, None) on failure.
    """
    try:
        arr = np.array(frame_values, dtype=np.float32).reshape((THERMAL_H, THERMAL_W))
    except (ValueError, TypeError):
        return None, None, None

    arr[arr < -40.0] = np.nan                      # drop failed / invalid pixels
    valid = arr[~np.isnan(arr)]
    if valid.size == 0:
        return None, None, None

    vmin = min(float(valid.min()), THERMAL_MIN_C)
    vmax = max(float(valid.max()), THERMAL_MAX_C)
    if vmax - vmin < 1e-3:
        vmax = vmin + 1.0

    norm = np.nan_to_num((arr - vmin) / (vmax - vmin), nan=0.0)
    norm = np.clip(norm * 255.0, 0, 255).astype(np.uint8)

    heat = cv2.applyColorMap(norm, cv2.COLORMAP_INFERNO)
    heat = cv2.resize(heat, (THERMAL_W * THERMAL_SCALE, THERMAL_H * THERMAL_SCALE),
                      interpolation=cv2.INTER_LINEAR)

    ok, jpeg = cv2.imencode('.jpg', heat, [cv2.IMWRITE_JPEG_QUALITY, 80])
    if not ok:
        return None, None, None

    return jpeg.tobytes(), float(valid.min()), float(valid.max())

def camera_loop(cam):
    """Background thread — runs detection continuously for one camera."""
    print(f"[CAM] {cam.name} detection started")
    last_status_at = None
    last_blocked = None

    while True:
        with cam.lock:
            enabled = system_enabled and cam.enabled
            marker_generation = cam.marker_generation
        if not enabled:
            time.sleep(2)
            continue

        frame, frame_epoch = fetch_tcp_frame(cam)
        if frame is None and cam.url and system_enabled:
            frame = fetch_frame(cam.url, cam=cam, camera_generation=marker_generation)
            frame_epoch = time.time() if frame is not None else None

        if not system_enabled or cam.marker_generation != marker_generation:
            continue
        if frame is None:
            with cam.lock:
                stream_recent = cam.tcp_frame is not None and time.time() - cam.tcp_seen <= 5
                if not stream_recent:
                    cam.error = "Cannot reach camera"
            time.sleep(0.05 if stream_recent else 2)
            continue

        blocked, debris_count, closest, annotated = detect_blockage(frame)

        if not system_enabled or cam.marker_generation != marker_generation:
            time.sleep(0.1)
            continue
        draw_camera_overlay(annotated, cam, blocked)
        # Encode annotated frame as JPEG for live view
        encoded, jpeg = cv2.imencode('.jpg', annotated, [cv2.IMWRITE_JPEG_QUALITY, 70])
        if not encoded:
            with cam.lock:
                cam.error = "Could not encode preview frame"
            time.sleep(0.1)
            continue

        with cam.lock:
            if not system_enabled or cam.marker_generation != marker_generation:
                continue
            cam.blocked        = blocked
            cam.debris_count   = debris_count
            cam.closest_debris = round(closest, 1) if closest else None
            cam.last_seen      = time.strftime("%H:%M:%S")
            cam.last_seen_epoch = time.time()
            cam.error          = None
            cam.latest_frame   = jpeg.tobytes()
            if MARKER_RECOGNIZER is not None and cam.enabled and cam.marker_generation == marker_generation:
                cam.marker_frame = frame
                cam.marker_frame_epoch = frame_epoch
                cam.marker_sequence += 1

        # Update the node this camera monitors
        node = get_node(cam.node_id)
        if node:
            with node.lock:
                if system_enabled and cam.marker_generation == marker_generation and node.blocked != blocked:
                    node.blocked = blocked
                    socketio.emit('node_update', node.to_dict())

        now = time.monotonic()
        if (last_status_at is None or blocked != last_blocked
                or now - last_status_at >= CAMERA_STATUS_INTERVAL_SECONDS):
            socketio.emit('camera_update', cam.to_dict())
            last_status_at = now
            last_blocked = blocked

        time.sleep(0.1)

def start_camera_worker(cam):
    threading.Thread(
        target=camera_loop,
        args=(cam,),
        name=f"camera-{cam.id}",
        daemon=True,
    ).start()

def process_printed_marker_frame(cam, recognizer):
    """Process at most one recent frame without affecting camera control."""
    with cam.lock:
        if (not system_enabled or not cam.enabled or cam.marker_frame is None or
                cam.marker_sequence == cam.marker_processed or
                cam.marker_frame_epoch is None or not 0 <= time.time() - cam.marker_frame_epoch <= 5):
            return
        frame = cam.marker_frame
        timestamp = cam.marker_frame_epoch
        generation = cam.marker_generation
        cam.marker_processed = cam.marker_sequence
    try:
        detections = recognizer.detect(frame)
    except (ValueError, cv2.error) as error:
        with cam.lock:
            if not system_enabled or not cam.enabled or cam.marker_generation != generation:
                return
            cam.marker_detections = None
            cam.marker_last_epoch = timestamp
            cam.marker_error = str(error)
        print(f"[CAM] Printed marker detection failed for {cam.id}: {error}")
        return
    with cam.lock:
        if not system_enabled or not cam.enabled or cam.marker_generation != generation:
            return
        cam.marker_detections = detections
        cam.marker_last_epoch = timestamp
        cam.marker_error = None


def printed_marker_worker(config):
    global MARKER_RECOGNIZER, MARKER_LOAD_ERROR
    while True:
        if system_enabled:
            if MARKER_RECOGNIZER is None:
                try:
                    MARKER_RECOGNIZER = load_recognizer(config)
                    MARKER_LOAD_ERROR = None
                    print("[CAM] Loaded print classes:", ", ".join(sorted(MARKER_RECOGNIZER.classes)))
                except (OSError, ValueError, cv2.error) as error:
                    MARKER_LOAD_ERROR = "Reference loading failed. Check the server log."
                    print(f"[CAM] Cannot load printed references: {error}")
                    time.sleep(10)
                    continue
            for cam in camera_snapshot():
                process_printed_marker_frame(cam, MARKER_RECOGNIZER)
        time.sleep(1)

# ─────────────────────────────────────────────
# CONNECTED DEVICES SCANNER
# ─────────────────────────────────────────────
device_cache      = []
device_cache_lock = threading.Lock()

def get_connected_devices():
    devices = []
    try:
        import glob
        for lease_file in glob.glob('/var/lib/NetworkManager/*.lease') + \
                          glob.glob('/var/lib/misc/dnsmasq.leases'):
            try:
                with open(lease_file, 'r') as f:
                    for line in f:
                        parts = line.strip().split()
                        if len(parts) >= 4:
                            mac      = parts[1]
                            ip       = parts[2]
                            hostname = parts[3] if parts[3] != '*' else 'Unknown'
                            if ip.endswith('.1') or ip.endswith('.255'):
                                continue
                            node_name   = 'Unknown Device'
                            device_type = 'unknown'
                            for node in node_snapshot():
                                if node.ip == ip:
                                    node_name   = node.name
                                    device_type = 'esp32'
                                    break
                            for cam in camera_snapshot():
                                if camera_matches_ip(cam, ip):
                                    node_name   = cam.name
                                    device_type = 'camera'
                                    break
                            alive = ping_device(ip)
                            devices.append({
                                'ip': ip, 'mac': mac,
                                'hostname': hostname,
                                'node_name': node_name,
                                'type': device_type,
                                'alive': alive,
                                'last_seen': time.strftime("%H:%M:%S") if alive else 'Inactive'
                            })
            except Exception:
                continue
    except Exception:
        pass

    if devices:
        return devices

    # ARP fallback
    try:
        result = subprocess.run(['arp', '-n'], capture_output=True, text=True, timeout=5)
        for line in result.stdout.split('\n'):
            match = re.search(
                r'(\d+\.\d+\.\d+\.\d+)\s+\S+\s+([0-9a-fA-F:]{17})', line
            )
            if match:
                ip  = match.group(1)
                mac = match.group(2)
                if ip.endswith('.1') or ip.endswith('.255'):
                    continue
                node_name   = 'Unknown Device'
                device_type = 'unknown'
                for node in node_snapshot():
                    if node.ip == ip:
                        node_name   = node.name
                        device_type = 'esp32'
                        break
                for cam in camera_snapshot():
                    if camera_matches_ip(cam, ip):
                        node_name   = cam.name
                        device_type = 'camera'
                        break
                alive = ping_device(ip)
                devices.append({
                    'ip': ip, 'mac': mac, 'hostname': 'N/A',
                    'node_name': node_name, 'type': device_type,
                    'alive': alive,
                    'last_seen': time.strftime("%H:%M:%S") if alive else 'Inactive'
                })
    except Exception as e:
        print(f"[ARP] Error: {e}")

    return devices

def ping_device(ip):
    try:
        import platform
        param  = '-n' if platform.system().lower() == 'windows' else '-c'
        result = subprocess.run(
            ['ping', param, '1', '-W', '1', ip],
            capture_output=True, timeout=2
        )
        return result.returncode == 0
    except Exception:
        return False

def scan_devices_loop():
    global device_cache
    while True:
        try:
            devices = get_connected_devices()
            with device_cache_lock:
                device_cache = devices
            socketio.emit('devices_update', devices)
        except Exception as e:
            print(f"[SCAN] Error: {e}")
        time.sleep(10)

# ─────────────────────────────────────────────
# TCP SERVER
# ─────────────────────────────────────────────
def find_node_by_ip(ip):
    for node in node_snapshot():
        if node.ip == ip:
            return node
    return None

def handle_esp32_connection(conn, addr):
    client_ip = addr[0]
    node      = find_node_by_ip(client_ip)
    registered = False

    try:
        conn.settimeout(NODE_SOCKET_TIMEOUT_SECONDS)
        buffer = b""
        while True:
            data = conn.recv(1024)
            if not data:
                break

            buffer += data
            while b'\n' in buffer:
                line_bytes, buffer = buffer.split(b'\n', 1)
                if len(line_bytes) > MAX_NODE_MESSAGE_BYTES:
                    raise ValueError("Node telemetry message exceeds size limit")
                line = line_bytes.decode('utf-8').strip()
                if not line:
                    continue

                try:
                    sensor_data = json.loads(line)
                    if not isinstance(sensor_data, dict):
                        raise ValueError("Sensor payload must be a JSON object")

                    reported_id = sensor_data.get("node_id")
                    if reported_id:
                        reported_node = get_node(reported_id)
                        if not reported_node:
                            print(f"[!] Unknown node ID {reported_id!r} from {client_ip}")
                            return
                        if registered and node is not reported_node:
                            print(f"[!] Node ID changed on connection from {client_ip}")
                            return
                        node = reported_node

                    if not node:
                        print(f"[!] Unknown ESP32 from {client_ip}; send a configured node_id")
                        return

                    if not registered:
                        with node.lock:
                            node.test_mode = "disabled"
                            node.reset_commands(keep_override=True)
                            node.control_protocol = None
                            node.reported_armed = None
                            node.reported_sign = None
                            node.ip        = client_ip
                            node.conn      = conn
                            node.connected = True
                            node.temperature_last_epoch = None
                            node.humidity_last_epoch = None
                            node.route_thermal_last_epoch = None
                            node.thermal_frame_last_epoch = None
                            node.last_seen_epoch = time.time()
                        registered = True
                        print(f"[+] {node.name} connected from {client_ip}")
                        socketio.emit('node_update', node.to_dict())

                    # Render the thermal frame outside the lock (it is CPU-bound)
                    generation = system_generation
                    imaging = system_enabled and sensor_data.get("system_on", True) is True
                    frame = sensor_data.get("thermal_frame") if imaging else None
                    thermal_img = thermal_min = thermal_max = None
                    if isinstance(frame, list) and len(frame) == THERMAL_W * THERMAL_H:
                        thermal_img, thermal_min, thermal_max = render_thermal(frame)

                    with node.lock:
                        if node.conn is not conn:
                            return
                        node.update_control_report(sensor_data)
                        if sensor_data.get("control_protocol") == 3 and node.system_on is not system_enabled:
                            if not node.write_control("SYSTEM_ON" if system_enabled else "SYSTEM_OFF"):
                                return
                        if not imaging or not system_enabled or generation != system_generation:
                            thermal_img = None
                            sensor_data.pop("thermal", None)
                            sensor_data.pop("thermal_frame", None)
                        if "temp" in sensor_data:
                            node.temperature = valid_sensor_reading(
                                sensor_data["temp"], minimum=-40, maximum=80
                            )
                            node.temperature_last_epoch = time.time() if node.temperature is not None else None
                        if "humidity" in sensor_data:
                            node.humidity = valid_sensor_reading(
                                sensor_data["humidity"], minimum=0, maximum=100
                            )
                            node.humidity_last_epoch = time.time() if node.humidity is not None else None
                        if "firmware_version" in sensor_data:
                            version = sensor_data["firmware_version"]
                            node.firmware_version = (
                                version.strip()[:40]
                                if isinstance(version, str) and version.strip()
                                else None
                            )
                        if "seismic" in sensor_data:
                            node.seismic = valid_sensor_reading(sensor_data["seismic"])
                        if "thermal" in sensor_data:
                            node.thermal = valid_sensor_reading(
                                sensor_data["thermal"], minimum=-40, maximum=300
                            )
                            node.route_thermal = node.thermal
                            node.route_thermal_last_epoch = time.time() if node.thermal is not None else None
                        if thermal_img:
                            node.thermal_img  = thermal_img
                            node.thermal_min  = round(thermal_min, 1)
                            node.thermal_max  = round(thermal_max, 1)
                            node.thermal_last = time.strftime("%H:%M:%S")
                            node.thermal_frame_last_epoch = time.time()
                            if "thermal" not in sensor_data:
                                node.route_thermal = valid_sensor_reading(
                                    thermal_max, minimum=-40, maximum=300
                                )
                                node.route_thermal_last_epoch = (
                                    time.time() if node.route_thermal is not None else None
                                )
                        elif "thermal" not in sensor_data and "thermal_frame" in sensor_data:
                            node.route_thermal = None
                            node.route_thermal_last_epoch = None
                        # Only update blocked from sensor if no camera is watching this node
                        cam_watching = any(c.node_id == node.id for c in camera_snapshot() if c.enabled)
                        if not cam_watching:
                            node.blocked = sensor_data.get("blocked", node.blocked)
                        node.last_seen = time.strftime("%H:%M:%S")
                        node.last_seen_epoch = time.time()

                    socketio.emit('node_update', node.to_dict())

                except (json.JSONDecodeError, ValueError):
                    try:
                        temp = float(line)
                        if not node:
                            print(f"[!] Unknown ESP32 from {client_ip}; send JSON with node_id")
                            return
                        if not registered:
                            with node.lock:
                                node.test_mode = "disabled"
                                node.reset_commands(keep_override=True)
                                node.control_protocol = None
                                node.reported_armed = None
                                node.reported_sign = None
                                node.ip        = client_ip
                                node.conn      = conn
                                node.connected = True
                                node.temperature_last_epoch = None
                                node.humidity_last_epoch = None
                                node.route_thermal_last_epoch = None
                                node.last_seen_epoch = time.time()
                            registered = True
                            print(f"[+] {node.name} connected from {client_ip}")
                            socketio.emit('node_update', node.to_dict())
                        with node.lock:
                            if node.conn is not conn:
                                return
                            node.update_control_report({})
                            node.temperature = valid_sensor_reading(
                                temp, minimum=-40, maximum=80
                            )
                            node.temperature_last_epoch = time.time() if node.temperature is not None else None
                            node.last_seen   = time.strftime("%H:%M:%S")
                            node.last_seen_epoch = time.time()
                        socketio.emit('node_update', node.to_dict())
                    except ValueError:
                        print(f"[{node.name}] Unparseable: {line}")
            if len(buffer) > MAX_NODE_MESSAGE_BYTES:
                raise ValueError("Incomplete node telemetry message exceeds size limit")

    except Exception as e:
        name = node.name if node else client_ip
        print(f"[{name}] Error: {e}")
    finally:
        if registered and node:
            print(f"[-] {node.name} disconnected")
            with node.lock:
                if node.conn is conn:
                    node.connected = False
                    node.conn      = None
                    node.test_mode = "disabled"
                    node.reset_commands(keep_override=True)
                    node.reported_armed = None
                    node.reported_sign = None
            socketio.emit('node_update', node.to_dict())
        conn.close()

def start_tcp_server(server=None):
    server = server or open_listener(PI_HOST, ESP32_SERVER_PORT, 20)
    print(f"[TCP] Listening on {PI_HOST}:{ESP32_SERVER_PORT}")
    while True:
        try:
            conn, addr = server.accept()
            t = threading.Thread(target=handle_esp32_connection, args=(conn, addr))
            t.daemon = True
            t.start()
        except Exception as e:
            print(f"[TCP] Error: {e}")

# ─────────────────────────────────────────────
# FLASK ROUTES
# ─────────────────────────────────────────────
@app.route('/')
def index():
    demo_path = os.path.join(os.path.dirname(__file__), "..", "UnitySimulation",
                             "Assets", "Resources", "DemoEpisodes.json")
    try:
        with open(demo_path, encoding="utf8") as stream:
            demos = [{"name": case["name"], "snapshot": case["snapshot"]} for case in json.load(stream)]
    except (OSError, ValueError, KeyError, TypeError):
        demos = []
    try:
        with open(os.path.join(os.path.dirname(demo_path), "DecisionCases.json"), encoding="utf8") as stream:
            bundle = json.load(stream)
        decisions = [dict(id=c["id"], name=c["name"], note=c["note"],
                          frames=[f["snapshot"] for f in c["frames"]]) for c in bundle["cases"]]
    except (OSError, ValueError, KeyError, TypeError):
        decisions = []
    return render_template_string(
        HTML_TEMPLATE,
        demos=demos,
        decisions=decisions,
        nodes=node_snapshot(),
        sound_tracks=SOUND_TRACKS,
        sign_preview_map=SIGN_PREVIEW_MAP,
        hardware_enabled=hardware_enabled,
        hardware_mode=hardware_mode,
        system_enabled=system_enabled,
        floor_map_nodes=FLOOR_MAP_NODES,
        alert_thresholds=ALERT_THRESHOLDS,
        building_graph=BUILDING_GRAPH,
        passage_ttl=PASSAGE_TTL,
        thermal_installed=THERMAL_INSTALLED,
    )

@app.route('/api/nodes')
def api_nodes():
    return jsonify([n.to_dict() for n in node_snapshot()])

@app.route('/api/prototype/simulated-routes', methods=['POST'])
def api_simulated_routes():
    snapshot = request.get_json(silent=True)
    try:
        return jsonify(calculate_simulated_snapshot(snapshot))
    except ValueError as error:
        return jsonify({"error": str(error)}), 400


@app.route('/api/prototype/ppo-comparison', methods=['POST'])
def api_ppo_comparison():
    try:
        snapshot = request.get_json(silent=True)
        previous = snapshot.pop("v61_previous", None) if isinstance(snapshot, dict) else None
        result = calculate_simulated_snapshot(snapshot)
        if previous is not None:
            prior = calculate_simulated_snapshot(previous)
            if previous["timestamp"] >= snapshot["timestamp"]:
                raise ValueError("V6.1 baseline must precede the current observation")
            previous = dict(source="simulated", timestamp=previous["timestamp"], nodes=previous["nodes"],
                            segments={k:e["state"] for k,e in prior["edges"].items()})
    except (ValueError, TypeError, OverflowError) as error:
        return jsonify(error=str(error)), 400
    try:
        from ppo_policy import compare
        if "camera_simulation" in result:
            snapshot = dict(snapshot, segments=result["camera_simulation"]["segments"])
        from sign_plans import ambient_comparison
        report = compare(snapshot, result, THERMAL_INSTALLED, previous=previous)
        report["ambient_comparison"] = ambient_comparison(result, THERMAL_INSTALLED)
        return jsonify(report)
    except Exception:
        app.logger.exception("PPO comparison unavailable")
        return jsonify(error="PPO unavailable. Check server logs, ONNX dependencies and checkpoint."), 503


def calculate_simulated_snapshot(snapshot):
    if not isinstance(snapshot, dict) or snapshot.get("source") != "simulated":
        raise ValueError("Expected a simulated snapshot")
    reports = snapshot.get("reports", {})
    if not isinstance(reports, dict) or (reports and "camera_observations" in snapshot):
        raise ValueError("Reports require manual simulation")
    for edge, report in reports.items():
        if edge not in EDGE_IDS or not isinstance(report, dict) or set(report) != {"condition", "timestamp"}:
            raise ValueError("Invalid segment report")
        condition, stamp = report["condition"], report["timestamp"]
        state = "blocked" if condition == "elevated" else condition
        segments = snapshot.get("segments")
        if (condition not in ("clear", "blocked", "unknown", "elevated")
                or not isinstance(segments, dict) or segments.get(edge) != state
                or type(stamp) not in (int, float) or not 0 <= stamp <= snapshot.get("timestamp")):
            raise ValueError("Inconsistent segment report")
    snapshot = {k: v for k, v in snapshot.items() if k != "reports"}
    camera_result = None
    if "camera_observations" in snapshot:
        if snapshot.get("segments") != {}:
            raise ValueError("Camera simulation cannot be combined with manual segment states")
        camera_result = map_camera_observations(
            snapshot["camera_observations"], EDGE_IDS, snapshot.get("timestamp"), MAX_AGE_SECONDS
        )
        snapshot = {key: value for key, value in snapshot.items() if key != "camera_observations"}
        snapshot["segments"] = camera_result["segments"]
    result = calculate_routes(snapshot)
    if reports:
        result["reports"] = reports
        result["sign_previews"] = {
            node: ("STOP" if route["status"] == "no_route" else
                   SIGN_PREVIEW_MAP.get(node, {}).get(route["points"][1], {}).get("arrow")
                   if route["status"] == "prototype" else None)
            for node, route in result["routes"].items()
        }
    if camera_result is not None:
        result["camera_simulation"] = camera_result
    return result


@app.route('/api/prototype/recordings', methods=['GET', 'POST'])
def api_recordings():
    if request.method == 'GET':
        return jsonify(scenario_recording.list_recordings(DATABASE_PATH))
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or set(data) != {"name", "snapshot"}:
        return jsonify({"error": "Expected name and simulated snapshot"}), 400
    try:
        result = calculate_simulated_snapshot(data["snapshot"])
        recording_id = scenario_recording.create(
            DATABASE_PATH, data["name"], data["snapshot"], result, BUILDING_GRAPH
        )
    except ValueError as error:
        return jsonify({"error": str(error)}), 400
    return jsonify({"id": recording_id}), 201


@app.route('/api/prototype/recordings/<int:recording_id>', methods=['GET'])
def api_recording(recording_id):
    try:
        result = scenario_recording.read(DATABASE_PATH, recording_id)
    except LookupError as error:
        return jsonify({"error": str(error)}), 404
    response = jsonify(result)
    response.headers["Cache-Control"] = "no-store"
    if request.args.get("download") == "1":
        response.headers["Content-Disposition"] = f'attachment; filename="gakuna-recording-{recording_id}.json"'
    return response


@app.route('/api/prototype/recordings/<int:recording_id>/frames', methods=['POST'])
def api_recording_frame(recording_id):
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or set(data) != {"sequence", "elapsed_ms", "snapshot"}:
        return jsonify({"error": "Expected sequence, elapsed_ms and simulated snapshot"}), 400
    try:
        result = calculate_simulated_snapshot(data["snapshot"])
        scenario_recording.append(
            DATABASE_PATH, recording_id, data["sequence"], data["elapsed_ms"],
            data["snapshot"], result, BUILDING_GRAPH
        )
    except LookupError as error:
        return jsonify({"error": str(error)}), 404
    except ValueError as error:
        return jsonify({"error": str(error)}), 400
    return jsonify({"sequence": data["sequence"]}), 201


@app.route('/api/prototype/recordings/<int:recording_id>/finish', methods=['POST'])
def api_recording_finish(recording_id):
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or set(data) != {"duration_ms"}:
        return jsonify({"error": "Expected duration_ms"}), 400
    try:
        scenario_recording.finish(DATABASE_PATH, recording_id, data["duration_ms"])
    except LookupError as error:
        return jsonify({"error": str(error)}), 404
    except ValueError as error:
        return jsonify({"error": str(error)}), 400
    return jsonify({"status": "finished"})

def live_marker_observations():
    observations = []
    for cam in camera_snapshot():
        regions = CAMERA_REGIONS.get(cam.id)
        if not regions:
            continue
        with cam.lock:
            available = (MARKER_RECOGNIZER is not None and cam.enabled
                         and not cam.marker_error and cam.marker_detections is not None)
            observations.append({
                "id": cam.id, "regions": regions,
                "timestamp": cam.marker_last_epoch if available else None,
                "detections": cam.marker_detections if available else [],
            })
    return observations


def passage_status(mapped, now):
    """Caller holds hardware_lock. Preserve evidence separately from routing states."""
    fire = {m["segment"] for m in mapped["markers"] if m["class"] == "FIRE"}
    unmapped = any(m["class"] in ("BLOCKAGE", "FIRE") for m in mapped["unmapped"])
    statuses = {}
    for edge in sorted(EDGE_IDS):
        camera = mapped["segments"].get(edge, "unknown")
        report, deadline = passage_reports.get(edge, (None, 0))
        if report == "clear" and (camera == "blocked" or edge in fire or unmapped):
            passage_reports.pop(edge)
            report = None
        remaining = max(0, deadline - now) if report else 0
        if camera == "blocked" or report == "blocked":
            state = "blocked"
        elif edge in fire or unmapped or report == "suspected":
            state = "suspected"
        elif remaining:
            state = report
        elif report:
            state = "expired"
        else:
            state = camera
        statuses[edge] = dict(state=state, operator=report, seconds=remaining)
    return statuses


@app.route("/api/hardware-control/passages", methods=["GET", "POST"])
def supervised_passages():
    with hardware_lock:
        if not system_enabled or not hardware_enabled or hardware_mode == "demo":
            return jsonify(error="Enable supervised hardware control first"), 409
        if request.method == "POST":
            if (request.remote_addr not in ("127.0.0.1", "::1")
                    or request.host.split(":")[0] not in ("localhost", "127.0.0.1")
                    or request.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin"
                    or request.headers.get("Origin", request.host_url.rstrip("/")) != request.host_url.rstrip("/")):
                return jsonify(error="Use localhost on the server laptop"), 403
            data = request.get_json(silent=True)
            if (not isinstance(data, dict) or set(data) != {"edge", "state"}
                    or not isinstance(data["edge"], str) or data["edge"] not in EDGE_IDS
                    or data["state"] not in ("clear", "suspected", "blocked", "unknown")):
                return jsonify(error="Select one passage and a valid observation"), 400
            edge, state = data["edge"], data["state"]
            if state == "unknown":
                passage_reports.pop(edge, None)
            else:
                # Only clearance expires automatically. Hazards require explicit review.
                passage_reports[edge] = (state, time.monotonic() + PASSAGE_TTL if state == "clear" else 0)
        mapped = map_camera_observations(live_marker_observations(), EDGE_IDS, time.time(), MAX_AGE_SECONDS)
        response = jsonify(passage_status(mapped, time.monotonic()))
        response.headers["Cache-Control"] = "no-store"
        return response


def live_route_estimate():
    now = time.time()
    readings = {}
    for node in node_snapshot():
        if node.id not in BUILDING_GRAPH["points"] or not BUILDING_GRAPH["points"][node.id].get("sensor"):
            continue
        with node.lock:
            data = {}
            if node.connected:
                if node.temperature is not None and node.temperature_last_epoch is not None:
                    data["air"] = {"value": node.temperature, "timestamp": node.temperature_last_epoch}
                if (node.route_thermal is not None and node.route_thermal_last_epoch is not None
                        and (hardware_mode != "v5" or THERMAL_INSTALLED.get(node.id) is True)):
                    data["thermal"] = {"value": node.route_thermal, "timestamp": node.route_thermal_last_epoch}
        readings[node.id] = data
    observations = live_marker_observations()
    mapped = map_camera_observations(observations, EDGE_IDS, now, MAX_AGE_SECONDS)
    with hardware_lock:
        passages = passage_status(mapped, time.monotonic())
    segments = {k: p["state"] if p["state"] in ("clear", "blocked") else "unknown"
                for k, p in passages.items()}
    result = calculate_routes({"timestamp": now, "source": "live", "nodes": readings,
                               "segments": segments})
    result["passages"] = passages
    result["live_markers"] = mapped
    for node_id, reading in result["nodes"].items():
        reading["thermal_installed"] = THERMAL_INSTALLED[node_id]
    remaining = [
        MAX_AGE_SECONDS - (now - reading["timestamp"])
        for node in readings.values()
        for reading in node.values()
        if 0 <= now - reading["timestamp"] <= MAX_AGE_SECONDS
    ]
    remaining.extend(p["seconds"] for p in passages.values() if p["seconds"] > 0)
    for observation in observations:
        observed = observation["timestamp"]
        if observed is not None and 0 <= now - observed <= MAX_AGE_SECONDS:
            remaining.append(MAX_AGE_SECONDS - (now - observed))
    result["valid_for_seconds"] = max(
        0, min([1.5] + remaining) - (time.time() - now)
    )
    return result


@app.route('/api/prototype/live-routes')
def api_live_routes():
    if not system_enabled:
        return jsonify(error="System off"), 503
    response = jsonify(live_route_estimate())
    response.headers["Cache-Control"] = "no-store"
    return response

@app.route('/api/settings/thresholds', methods=['GET', 'POST'])
def api_threshold_settings():
    global ALERT_THRESHOLDS

    if request.method == 'GET':
        return jsonify(ALERT_THRESHOLDS)

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Expected a JSON object"}), 400

    thresholds = {}
    for key in ALERT_THRESHOLD_KEYS:
        value = data.get(key)
        if value is None or value == '':
            thresholds[key] = None
            continue
        if isinstance(value, bool):
            return jsonify({"error": f"{key} must be a number or blank"}), 400
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return jsonify({"error": f"{key} must be a number or blank"}), 400
        minimum = -40 if key.startswith("ambient_") else -40
        maximum = 100 if key.startswith("ambient_") else 300
        if not math.isfinite(number) or not minimum <= number <= maximum:
            return jsonify({
                "error": f"{key} must be between {minimum} and {maximum} °C"
            }), 400
        thresholds[key] = number

    for kind in ("ambient", "thermal"):
        warning = thresholds[f"{kind}_warning_c"]
        critical = thresholds[f"{kind}_critical_c"]
        if (warning is None) != (critical is None):
            return jsonify({
                "error": f"Set both {kind} warning and critical thresholds, or leave both blank"
            }), 400
        if warning is not None and warning >= critical:
            return jsonify({
                "error": f"{kind.capitalize()} critical threshold must be higher than warning"
            }), 400

    with closing(sqlite3.connect(DATABASE_PATH)) as database:
        with database:
            database.executemany(
                "UPDATE dashboard_settings SET value = ? WHERE key = ?",
                [(thresholds[key], key) for key in ALERT_THRESHOLD_KEYS],
            )
    ALERT_THRESHOLDS = thresholds
    socketio.emit('thresholds_update', ALERT_THRESHOLDS)
    return jsonify(ALERT_THRESHOLDS)

@app.route('/api/nodes', methods=['POST'])
def api_add_node():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Expected a JSON object"}), 400

    node_id = canonical_node_id(data.get('id'))
    name = data.get('name')
    if not valid_registry_id(node_id):
        return jsonify({"error": "Node ID must be 1-32 letters, numbers, underscores, or hyphens"}), 400
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 80:
        return jsonify({"error": "Node name must be between 1 and 80 characters"}), 400

    config = {
        "id": node_id,
        "name": name.strip(),
        "ip": "DHCP",
        "port": ESP32_SERVER_PORT,
    }
    node = NodeState(config)
    try:
        with nodes_lock:
            with closing(sqlite3.connect(DATABASE_PATH)) as database:
                with database:
                    database.execute(
                        "INSERT INTO node_registry (id, name, ip, port) VALUES (?, ?, ?, ?)",
                        (config["id"], config["name"], config["ip"], config["port"]),
                    )
            nodes[node_id] = node
    except sqlite3.IntegrityError:
        return jsonify({"error": "A node with that ID already exists"}), 409

    socketio.emit('nodes_changed')
    return jsonify({"status": "created", "node": node.to_dict()}), 201

@app.route('/api/cameras')
def api_cameras():
    return jsonify([c.to_dict() for c in camera_snapshot()])

@app.route('/api/cameras', methods=['POST'])
def api_add_camera():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Expected a JSON object"}), 400

    camera_id = data.get('id')
    name = data.get('name')
    node_id = canonical_camera_node_id(camera_id, data.get('node_id'))
    url = data.get('url', '')
    if not valid_registry_id(camera_id):
        return jsonify({"error": "Camera ID must be 1-32 letters, numbers, underscores, or hyphens"}), 400
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 80:
        return jsonify({"error": "Camera name must be between 1 and 80 characters"}), 400
    if not isinstance(node_id, str) or not get_node(node_id):
        return jsonify({"error": "Select an existing node for this camera"}), 400
    if url is None:
        url = ''
    if not isinstance(url, str):
        return jsonify({"error": "Camera URL must be a string"}), 400
    url = url.strip() or None
    if url:
        try:
            parsed_url = urlparse(url)
        except ValueError:
            return jsonify({"error": "Camera URL must be a valid HTTP or HTTPS URL"}), 400
        if parsed_url.scheme not in ("http", "https") or not parsed_url.hostname:
            return jsonify({"error": "Camera URL must be a valid HTTP or HTTPS URL"}), 400
        if parsed_url.username is not None or parsed_url.password is not None:
            return jsonify({"error": "Camera URLs must not contain embedded credentials"}), 400

    config = {
        "id": camera_id,
        "name": name.strip(),
        "url": url,
        "node_id": node_id,
        "enabled": True,
    }
    camera = CameraState(config)
    try:
        with cameras_lock:
            with closing(sqlite3.connect(DATABASE_PATH)) as database:
                with database:
                    database.execute(
                        "INSERT INTO camera_registry (id, name, url, node_id, enabled) VALUES (?, ?, ?, ?, ?)",
                        (config["id"], config["name"], config["url"], config["node_id"], 1),
                    )
            cameras[camera_id] = camera
    except sqlite3.IntegrityError:
        return jsonify({"error": "A camera with that ID already exists"}), 409

    start_camera_worker(camera)
    socketio.emit('cameras_changed')
    return jsonify({"status": "created", "camera": camera.to_dict()}), 201

def sync_camera_power(cam):
    # Caller holds cam.lock. The stream is duplex, with a single state byte from the Pi.
    for conn in tuple(cam.stream_connections):
        try:
            conn.sendall(b"1" if system_enabled and cam.enabled else b"0")
        except OSError:
            cam.stream_connections.discard(conn)
            conn.close()


@app.route("/api/system-power", methods=["GET", "POST"])
def system_power():
    global system_enabled, system_generation, hardware_enabled, hardware_mode, hardware_model
    with hardware_lock:
        if request.method == "GET":
            return jsonify(enabled=system_enabled)
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or type(data.get("enabled")) is not bool:
            return jsonify(error="Expected boolean enabled"), 400
        if request.headers.get("Sec-Fetch-Site") == "cross-site":
            return jsonify(error="Use the local dashboard"), 403
        if data["enabled"] == system_enabled:
            return jsonify(enabled=system_enabled)
        stop_sign_demo()
        system_enabled = system_setting(data["enabled"])
        passage_reports.clear()
        hardware_enabled = False
        hardware_mode, hardware_model = "graph", None
        socketio.emit("hardware_control", {"enabled": False, "mode": "graph", "unconfirmed": []})
        system_generation += 1
        for node in node_snapshot():
            with node.lock:
                node.test_mode = "disabled"
                node.reset_commands()
                node.system_on = None
                node.current_sign = "OFF"
                node.thermal_img = node.thermal = node.thermal_min = node.thermal_max = None
                node.thermal_last = node.thermal_frame_last_epoch = None
                node.route_thermal = node.route_thermal_last_epoch = None
                node.temperature_last_epoch = node.humidity_last_epoch = None
                node.blocked = False
                if node.conn:
                    node.write_control("SYSTEM_ON" if system_enabled else "SYSTEM_OFF")
            socketio.emit("node_update", node.to_dict())
        for cam in camera_snapshot():
            with cam.lock:
                cam.marker_generation += 1
                cam.marker_frame = cam.marker_frame_epoch = cam.marker_detections = None
                cam.marker_last_epoch = cam.marker_error = None
                cam.tcp_frame = cam.latest_frame = cam.raw_frame = None
                cam.raw_seen = 0
                cam.tcp_seen = 0
                cam.blocked = False
                cam.debris_count = 0
                cam.closest_debris = cam.last_seen = cam.last_seen_epoch = cam.error = None
                sync_camera_power(cam)
            socketio.emit("camera_update", cam.to_dict())
        status = {"enabled": system_enabled}
        socketio.emit("system_power", status)
        return jsonify(status)


def toggle_camera_enabled(cam):
    with cam.lock:
        enabled = not cam.enabled
        with closing(sqlite3.connect(DATABASE_PATH)) as database:
            with database:
                result = database.execute(
                    "UPDATE camera_registry SET enabled = ? WHERE id = ?",
                    (int(enabled), cam.id),
                )
                if result.rowcount != 1:
                    raise RuntimeError(f"Camera {cam.id!r} is missing from the registry database")
        cam.enabled = enabled
        cam.tcp_frame = cam.latest_frame = cam.raw_frame = None
        cam.raw_seen = cam.tcp_seen = 0
        cam.last_seen = cam.last_seen_epoch = None
        sync_camera_power(cam)
        cam.marker_generation += 1
        cam.marker_frame = None
        cam.marker_last_epoch = None
        cam.marker_detections = None
        cam.marker_error = None
    return enabled

def new_preview_frames(source, frame_attribute, poll_interval):
    previous = None
    while True:
        with source.lock:
            frame = getattr(source, frame_attribute)
            if frame_attribute == "raw_frame" and not clean_frame_available(source):
                frame = None
        if system_enabled and frame and frame is not previous:
            previous = frame
            yield b'--frame\r\nContent-Type: image/jpeg\r\n\r\n' + frame + b'\r\n'
        time.sleep(poll_interval)


def clean_frame_available(cam):
    # Caller holds cam.lock.
    return (system_enabled and cam.enabled and cam.raw_frame is not None
            and 0 <= time.time() - cam.raw_seen <= 5)


@app.get('/api/camera/<cam_id>/snapshot')
def camera_snapshot_download(cam_id):
    cam = get_camera(cam_id)
    if not cam:
        return "Camera not found", 404
    with cam.lock:
        if not clean_frame_available(cam):
            return "No fresh camera frame available", 503, {"Cache-Control": "no-store"}
        frame, seen = cam.raw_frame, cam.raw_seen
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(seen))
    name = re.sub(r"[^A-Za-z0-9_-]", "_", cam.id)
    return Response(frame, mimetype="image/jpeg", headers={
        "Cache-Control": "no-store",
        "Content-Disposition": f'attachment; filename="{name}_{stamp}.jpg"',
    })


@app.route('/api/camera/<cam_id>/feed')
def camera_feed(cam_id):
    """Live MJPEG feed for a specific camera — view in browser."""
    cam = get_camera(cam_id)
    if not cam:
        return "Camera not found", 404

    attribute = 'raw_frame' if request.args.get('raw') == '1' else 'latest_frame'
    return Response(new_preview_frames(cam, attribute, 0.1),
                    headers={'Cache-Control': 'no-store'},
                    mimetype='multipart/x-mixed-replace; boundary=frame')

@app.route('/api/node/<node_id>/thermal')
def node_thermal(node_id):
    """Single latest thermal JPEG for a node."""
    node = get_node(node_id)
    if not node:
        return "Node not found", 404
    with node.lock:
        img = node.thermal_img if system_enabled else None
    if not img:
        return "No thermal data", 404
    return Response(img, mimetype='image/jpeg')

@app.route('/api/node/<node_id>/thermal/feed')
def node_thermal_feed(node_id):
    """Live MJPEG thermal preview for a node."""
    node = get_node(node_id)
    if not node:
        return "Node not found", 404

    return Response(new_preview_frames(node, 'thermal_img', 0.2),
                    mimetype='multipart/x-mixed-replace; boundary=frame')

@app.route('/api/camera/<cam_id>/toggle', methods=['POST'])
def toggle_camera(cam_id):
    cam = get_camera(cam_id)
    if not cam:
        return jsonify({"error": "Camera not found"}), 404
    enabled = toggle_camera_enabled(cam)
    socketio.emit('camera_update', cam.to_dict())
    return jsonify({"status": "ok", "enabled": enabled})

@app.route('/api/devices')
def api_devices():
    with device_cache_lock:
        return jsonify(device_cache)

@app.route('/api/devices/scan', methods=['POST'])
def api_scan():
    devices = get_connected_devices()
    with device_cache_lock:
        global device_cache
        device_cache = devices
    socketio.emit('devices_update', devices)
    return jsonify({"status": "ok", "count": len(devices)})

@app.route('/api/command', methods=['POST'])
def api_command():
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get("command"), str):
        return jsonify(error="Expected a sign command"), 400
    node_id = data.get('node_id')
    command = data.get('command', '').upper()

    if command not in VALID_COMMANDS:
        return jsonify({"error": f"Invalid command. Use: {VALID_COMMANDS}"}), 400

    if node_id == 'all':
        results = {}
        for node in node_snapshot():
            with node.lock:
                ok = node.send_command(command)
            results[node.id]      = ok
            socketio.emit('node_update', node.to_dict())
        return jsonify({"status": "broadcast", "results": results})

    else:
        node = get_node(node_id)
        if not node:
            return jsonify({"error": "Node not found"}), 404
        with node.lock:
            ok = node.send_command(command)
        socketio.emit('node_update', node.to_dict())
        if not ok:
            return jsonify({"error": "Hardware control is disabled or node is unavailable"}), 409
        return jsonify({"status": "sent", "sent": True})

@app.get('/api/hardware-control/v5-log')
def v5_history():
    response = jsonify(verified_control.history(DATABASE_PATH))
    response.headers["Content-Disposition"] = "attachment; filename=gakuna-v5-cycles.json"
    response.headers["Cache-Control"] = "no-store"
    return response


@app.route('/api/hardware-control', methods=['GET', 'POST'])
def hardware_control():
    global hardware_enabled, hardware_mode, hardware_model
    with hardware_lock:
        if request.method == "GET":
            return jsonify(enabled=hardware_enabled, mode=hardware_mode)
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or type(data.get("enabled")) is not bool:
            return jsonify(error="Expected boolean enabled"), 400
        if request.headers.get("Sec-Fetch-Site") == "cross-site":
            return jsonify(error="Use the local dashboard"), 403
        if data["enabled"] and not system_enabled:
            return jsonify(error="Turn the main system on first"), 409
        if hardware_mode == "demo" and not data["enabled"]:
            failed = stop_sign_demo()
            return jsonify(enabled=False, mode="graph", unconfirmed=failed)
        newly_enabled = data["enabled"] and not hardware_enabled
        if data["enabled"]:
            requested = data.get("mode", hardware_mode if hardware_enabled else "graph")
            if requested not in ("graph", "v5") or set(data) - {"enabled", "mode"}:
                return jsonify(error="Expected hardware mode graph or v5 only"), 400
            if hardware_enabled and requested != hardware_mode:
                return jsonify(error="Disable hardware before changing the routing mode"), 409
            if newly_enabled and requested == "v5":
                try:
                    hardware_model = verified_control.load_model()
                except Exception:
                    app.logger.exception("V5 hardware preflight failed")
                    return jsonify(error="V5 unavailable. Check the checkpoint and ONNX installation."), 503
            hardware_mode = requested
        else:
            hardware_mode, hardware_model = "graph", None
        hardware_enabled = data["enabled"]
        if not hardware_enabled or newly_enabled:
            passage_reports.clear()
        failed = []
        if hardware_enabled:
            control_cycle(arm=newly_enabled)
        else:
            for node in node_snapshot():
                if node.set_test_mode(False, standby=True):
                    failed.append(node.id)
                socketio.emit("node_update", node.to_dict())
        status = {"enabled": hardware_enabled, "mode": hardware_mode, "unconfirmed": failed}
        socketio.emit("hardware_control", status)
        return jsonify(status)


@app.route('/api/sound', methods=['POST'])
def api_sound():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Expected a JSON object"}), 400
    node_id = data.get('node_id')
    track   = data.get('track')

    if type(track) is not int or track not in SOUND_TRACKS:
        return jsonify({"error": f"Invalid track. Use one of: {list(SOUND_TRACKS)}"}), 400

    if node_id != 'all' and not isinstance(node_id, str):
        return jsonify({"error": "Node not found"}), 404

    if node_id == 'all':
        results = {node.id: node.send_sound(track) for node in node_snapshot()}
        return jsonify({"status": "broadcast", "track": track, "results": results})

    node = get_node(node_id)
    if not node:
        return jsonify({"error": "Node not found"}), 404
    sent = node.send_sound(track)
    if not sent:
        return jsonify({"error": "Hardware control is disabled or node is unavailable"}), 409
    return jsonify({"status": "sent", "track": track, "sent": True})

def release_overrides(node_id):
    with hardware_lock:
        targets = node_snapshot() if node_id == "all" else [get_node(node_id)]
        results = {}
        for node in targets:
            if node is None:
                continue
            with node.lock:
                results[node.id] = bool(node.ready())
                node.override = False
                node.override_command = None
        if any(results.values()):
            control_cycle()
            for node in targets:
                with node.lock:
                    results[node.id] = results[node.id] and bool(node.ready()) and not node.override
        return results


@app.route('/api/override/clear', methods=['POST'])
def clear_override():
    data = request.get_json(silent=True)
    results = release_overrides(data.get("node_id") if isinstance(data, dict) else None)
    if not results:
        return jsonify(error="Node not found"), 404
    return jsonify(results=results), 200 if any(results.values()) else 409


@socketio.on('connect')
def on_connect():
    emit("system_power", {"enabled": system_enabled})
    emit("hardware_control", {"enabled": hardware_enabled, "mode": hardware_mode})
    for node in node_snapshot():
        emit('node_update', node.to_dict())
    for cam in camera_snapshot():
        emit('camera_update', cam.to_dict())
    with device_cache_lock:
        emit('devices_update', device_cache)

def local_control(handler):
    @wraps(handler)
    def checked(*args, **kwargs):
        if has_request_context() and request.remote_addr not in ("127.0.0.1", "::1"):
            return {"error": "Use localhost for controls", "results": {}}
        return handler(*args, **kwargs)
    return checked


def demo_signs(snapshot):
    # Recompute on the server. Never accept raw board commands from the preview.
    routes = calculate_simulated_snapshot(snapshot)["routes"]
    signs = {}
    for node_id, route in routes.items():
        if route["status"] == "no_route":
            signs[node_id] = "STOP"
        elif route["status"] == "provisional":
            signs[node_id] = "OFF"
        elif route["status"] == "prototype":
            signs[node_id] = SIGN_PREVIEW_MAP[node_id][route["points"][1]]["arrow"]
        else:
            raise ValueError("Unsupported route")
    return signs


@socketio.on("start_sign_demo")
@local_control
def start_sign_demo(data):
    global hardware_enabled, hardware_mode, demo_session
    if not isinstance(data, dict) or data.get("bench_confirmed") is not True:
        return {"error": "Confirm an isolated prototype test first."}
    try:
        signs = demo_signs(data["snapshot"])
        if signs != data.get("preview") or not signs:
            raise ValueError("Preview changed")
    except (ValueError, KeyError, TypeError, IndexError, OverflowError):
        return {"error": "Invalid or changed preview. Run simulation again."}
    with hardware_lock:
        if not system_enabled:
            return {"error": "Turn the system on first."}
        if hardware_enabled and (hardware_mode != "demo" or demo_session["owner"] != request.sid):
            return {"error": "Another hardware session is active."}
        if hardware_enabled:
            targets = [n for n in demo_session["targets"] if n.test_mode != "disabled"]
            if any(signs[n.id] == "CROSS" and not n.audio_ready for n in targets):
                return {"error": "DOWN requires working stair audio. Previous frame retained."}
        else:
            hardware_enabled, hardware_mode = True, "demo"
            targets = []
            for node in node_snapshot():
                with node.lock:
                    if node.id not in signs or node.override or (signs[node.id] == "CROSS" and not node.audio_ready):
                        continue
                    if node.set_test_mode(True) is None:
                        targets.append(node)
        if not targets:
            hardware_enabled, hardware_mode, demo_session = False, "graph", None
            socketio.emit("hardware_control", dict(enabled=False, mode="graph"))
            return {"error": "No ready boards. Check connection, firmware and disarmed status."}
        passage_reports.clear()
        demo_session = dict(owner=request.sid, targets=targets, signs=signs, until=time.monotonic()+60)
        socketio.emit("hardware_control", dict(enabled=True, mode="demo"))
        return {"targets": [n.id for n in targets]}


@socketio.on("stop_sign_demo")
@local_control
def on_stop_sign_demo():
    with hardware_lock:
        stop_sign_demo()


@socketio.on("disconnect")
def end_socket_demo(reason=None):
    with hardware_lock:
        if hardware_mode == "demo" and demo_session["owner"] == request.sid:
            stop_sign_demo()


@socketio.on('resume_override')
@local_control
def on_resume_override(data):
    node_id = data.get("node_id") if isinstance(data, dict) else None
    node = get_node(node_id) if isinstance(node_id, str) else None
    if not node:
        return {"results": {}}
    with hardware_lock, node.lock:
        sent = (hardware_mode != "demo" and node.override and node.override_command == data.get("command")
                and node.set_test_mode(True) is None)
    socketio.emit("node_update", node.to_dict())
    return {"results": {node.id: sent}}

@socketio.on('send_command')
@local_control
def on_send_command(data):
    if not isinstance(data, dict) or not isinstance(data.get("command"), str):
        return {"error": "Expected a sign command", "results": {}}
    node_id = data.get('node_id')
    command = data.get('command', '').upper()
    if command not in VALID_COMMANDS:
        return
    target_nodes = node_snapshot() if node_id == 'all' else [get_node(node_id)]
    target_nodes = [n for n in target_nodes if n]
    results = {}
    for node in target_nodes:
        with node.lock:
            ok = node.send_command(command)
            results[node.id] = ok
        socketio.emit('node_update', node.to_dict())
    return {"results": results}

@socketio.on('play_sound')
@local_control
def on_play_sound(data):
    if not isinstance(data, dict):
        return
    node_id = data.get('node_id')
    track   = data.get('track')
    if type(track) is not int or track not in SOUND_TRACKS:
        return
    if node_id != 'all' and not isinstance(node_id, str):
        return
    target_nodes = node_snapshot() if node_id == 'all' else [get_node(node_id)]
    return {"results": {node.id: node.send_sound(track) for node in target_nodes if node}}

@socketio.on('clear_override')
@local_control
def on_clear_override(data):
    return {"results": release_overrides(data.get("node_id") if isinstance(data, dict) else None)}

@socketio.on('toggle_camera')
@local_control
def on_toggle_camera(data):
    if not isinstance(data, dict):
        return
    cam_id = data.get('cam_id')
    cam    = get_camera(cam_id)
    if cam:
        toggle_camera_enabled(cam)
        socketio.emit('camera_update', cam.to_dict())

# ─────────────────────────────────────────────
# HTML DASHBOARD
# ─────────────────────────────────────────────
HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>GaKuna Control</title>
<script src="/static/socketio.min.js"></script>
<script src="/static/prototype-simulation.js"></script>
<script defer src="/static/baseline.js"></script>
<style>
  :root {
    --bg: #080c10; --surface: #0d1117; --surface2: #161b22;
    --border: #21262d; --accent: #00ff88; --accent2: #00aaff;
    --warn: #ffaa00; --danger: #ff4455; --text: #e6edf3; --muted: #7d8590;
    --left-color: #00aaff; --right-color: #aa00ff;
    --stop-color: #ff4455; --off-color: #7d8590;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { background: var(--bg); color: var(--text); font-family: 'Exo 2', sans-serif; min-height: 100vh; overflow-x: hidden; }
  body::before {
    content: ''; position: fixed; inset: 0;
    background-image: linear-gradient(rgba(0,255,136,0.03) 1px, transparent 1px), linear-gradient(90deg, rgba(0,255,136,0.03) 1px, transparent 1px);
    background-size: 40px 40px; pointer-events: none; z-index: 0;
  }
  .container { max-width: 1200px; margin: 0 auto; padding: 24px 20px; position: relative; z-index: 1; }
  header { display: flex; align-items: center; justify-content: space-between; margin-bottom: 24px; padding-bottom: 20px; border-bottom: 1px solid var(--border); }
  .logo { display: flex; align-items: center; gap: 16px; }
  .logo-icon { width: 48px; height: 48px; background: linear-gradient(135deg, var(--accent), var(--accent2)); border-radius: 12px; display: flex; align-items: center; justify-content: center; font-size: 24px; box-shadow: 0 0 20px rgba(0,255,136,0.3); }
  .logo-text h1 { font-size: 28px; font-weight: 800; letter-spacing: 2px; background: linear-gradient(90deg, var(--accent), var(--accent2)); -webkit-background-clip: text; -webkit-text-fill-color: transparent; }
  .logo-text p { font-size: 11px; color: var(--muted); letter-spacing: 3px; text-transform: uppercase; font-family: 'Share Tech Mono', monospace; }
  .status-bar { display: flex; align-items: center; gap: 8px; font-family: 'Share Tech Mono', monospace; font-size: 12px; color: var(--muted); }
  .status-dot { width: 8px; height: 8px; border-radius: 50%; background: var(--accent); box-shadow: 0 0 8px var(--accent); animation: pulse 2s infinite; }
  @keyframes pulse { 0%,100%{opacity:1} 50%{opacity:0.3} }

  /* TABS */
  .tabs { display: flex; flex-wrap: wrap; gap: 4px; margin-bottom: 28px; border-bottom: 1px solid var(--border); }
  .tab-btn { padding: 10px 20px; background: none; border: none; border-bottom: 2px solid transparent; color: var(--muted); font-family: 'Exo 2', sans-serif; font-size: 13px; font-weight: 600; letter-spacing: 1px; text-transform: uppercase; cursor: pointer; transition: all 0.2s; margin-bottom: -1px; }
  .tab-btn:hover { color: var(--text); }
  .tab-btn.active { color: var(--accent); border-bottom-color: var(--accent); }
  .tab-panel { display: none; }
  #tab-simulation .map-card {max-width:1320px;margin:auto}
  #tab-simulation .sim-controls {margin:12px 0}
  #decision-tools [aria-pressed="true"], #decision-detail button:disabled {
    background:var(--accent); color:#102335; border-color:var(--accent); opacity:1;
  }
  #decision-detail {margin-bottom:12px; font-size:13px; line-height:1.6}
  #decision-note {margin-left:8px}
  #tab-simulation label {max-width:100%}
  #tab-simulation select {max-width:100%;padding:6px;border-radius:6px}
  #sim-banner {font-size:13px;margin:8px 0;overflow-wrap:anywhere}
  #sim-custom {border:1px solid var(--border);border-radius:10px;min-width:0;margin:8px 0;padding:10px 12px}
  #sim-workspace {display:grid;grid-template-columns:308px minmax(0,1fr);gap:18px}
  #sim-custom .model-tools {display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
  #sim-custom select,#sim-custom label {min-width:0;width:100%}
  #sim-custom #sim-heat-location {grid-column:1/-1}
  #sim-custom button {padding:8px 5px}
  #sim-workspace #sim-custom {margin:0}
  #sim-workspace #sim-banner {margin-top:0}
  #sim-workspace #sim-model #building-model-canvas {height:clamp(325px,36vw,540px)}
  #sim-workspace #v61-tools {font-size:12px;line-height:1.5;margin-top:10px}
  #sim-workspace #v61-status {display:block;margin-top:5px}
  #sim-workspace #sim-model .map-header {margin-bottom:6px}
  @media(max-width:920px) {
    #sim-workspace {grid-template-columns:minmax(0,1fr);gap:10px}
    #sim-workspace #sim-model #building-model-canvas {height:clamp(300px,55vw,480px)}
  }
  #sim-custom label {display:grid;gap:4px;font-size:12px;color:var(--muted)}
  #sim-custom select,#sim-quick,#sim-algorithm,#sim-start {background:var(--surface2);color:var(--text);border:1px solid var(--border)}
  #sim-custom button:disabled {opacity:.5;cursor:default}
  #sim-custom #sim-clear-case {border-color:var(--accent);color:var(--text);font-weight:600}
  #sim-help {font-size:12px;line-height:1.5;margin:8px 0 0}
  #demo-panel {margin:12px 0 18px}
  #demo-panel p {font-size:13px;color:var(--muted);margin:8px 0}
  #demo-panel #demo-status {color:var(--text);font-weight:600}
  #demo-table {width:100%;border-collapse:collapse;text-align:left;font-size:13px}
  #demo-table td,#demo-table th {padding:5px;border-bottom:1px solid var(--border)}
  #demo-table input,#demo-table select {background:var(--surface2);color:var(--text);border:1px solid var(--border);border-radius:5px;padding:6px}
  #demo-table input {width:80px}
  #demo-table select {width:100%;min-width:120px;max-width:240px}
  #demo-panel :disabled {opacity:.55}
  #demo-panel #demo-send:enabled {background:#176746;color:white}
  #demo-panel #demo-stop:enabled {background:#a62936;color:white}
  #sim-lamps {display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:5px;margin-bottom:10px}
  #sim-lamps:empty {display:none}
  #sim-lamps span {text-align:center;font-size:12px;background:var(--surface2);border-radius:6px;padding:6px 2px}
  #sim-lamps b {display:block;font-size:13px;margin-top:3px}
  #sim-lamps .lit {background:#176746;color:white}
  #sim-lamps .stop {background:#a62936;color:white}
  #sim-lamps .tentative {background:#805809;color:white}
  @media(max-width:600px) {
    #tab-simulation #decision-tools {display:none} /* same cases in Scenario */
    #sim-lamps span,#sim-lamps b {font-size:10px}
  }
  #v5-summary {overflow:auto; margin:8px 0}
  #v5-summary table {width:100%; text-align:center; border-collapse:collapse}
  #v5-summary th,#v5-summary td {padding:5px 8px; border-bottom:1px solid #8495a84d}
  #v5-summary th:first-child {text-align:left}
  #v5-summary .different {background:#f0a42040;font-weight:bold}
  #sim-model .building-model-hint,#sim-model #live-routing-status,
  #sim-model label:has(#building-live-route) {display:none}
  #sim-model #route-sign-preview {display:none}
  .tab-panel.active { display: block; }

  /* BROADCAST */
  .broadcast-bar { background: var(--surface); border: 1px solid var(--border); border-radius: 16px; padding: 20px 24px; margin-bottom: 32px; display: flex; align-items: center; gap: 16px; flex-wrap: wrap; }
  .broadcast-label { font-size: 11px; letter-spacing: 3px; text-transform: uppercase; color: var(--muted); font-family: 'Share Tech Mono', monospace; white-space: nowrap; }
  .btn-group { display: flex; gap: 8px; flex-wrap: wrap; flex: 1; }
  .btn { padding: 10px 20px; border: none; border-radius: 8px; font-family: 'Exo 2', sans-serif; font-weight: 600; font-size: 13px; letter-spacing: 1px; cursor: pointer; transition: all 0.2s; text-transform: uppercase; }
  .btn:active { transform: scale(0.96); }
  .btn-left  { background: rgba(0,170,255,0.15); color: var(--left-color);  border: 1px solid rgba(0,170,255,0.3); }
  .btn-right { background: rgba(170,0,255,0.15); color: var(--right-color); border: 1px solid rgba(170,0,255,0.3); }
  .btn-stop  { background: rgba(255,68,85,0.15);  color: var(--stop-color);  border: 1px solid rgba(255,68,85,0.3); }
  .btn-off   { background: rgba(125,133,144,0.15); color: var(--off-color); border: 1px solid rgba(125,133,144,0.3); }
  .btn-clear { background: rgba(0,255,136,0.1); color: var(--accent); border: 1px solid rgba(0,255,136,0.2); }
  .btn-scan  { background: rgba(0,170,255,0.1); color: var(--accent2); border: 1px solid rgba(0,170,255,0.2); }
  .btn-left:hover  { background: rgba(0,170,255,0.3); box-shadow: 0 0 12px rgba(0,170,255,0.3); }
  .btn-right:hover { background: rgba(170,0,255,0.3); box-shadow: 0 0 12px rgba(170,0,255,0.3); }
  .btn-stop:hover  { background: rgba(255,68,85,0.3);  box-shadow: 0 0 12px rgba(255,68,85,0.3); }
  .btn-off:hover   { background: rgba(125,133,144,0.3); }
  .btn-clear:hover { background: rgba(0,255,136,0.2); box-shadow: 0 0 12px rgba(0,255,136,0.2); }
  .btn-scan:hover  { background: rgba(0,170,255,0.2); box-shadow: 0 0 12px rgba(0,170,255,0.2); }

  .settings-intro { margin-bottom: 18px; }
  .settings-intro h2 { font-size: 18px; }
  .settings-intro p { margin-top: 5px; color: var(--muted); font-size: 12px; }
  .settings-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 18px; }
  .settings-card { background: var(--surface); border: 1px solid var(--border); border-radius: 16px; padding: 20px; }
  .settings-card h3 { font-size: 14px; margin-bottom: 5px; }
  .settings-help { color: var(--muted); font-size: 11px; line-height: 1.5; margin-bottom: 16px; }
  .settings-form { display: grid; gap: 12px; }
  .settings-fields { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
  .settings-field { display: flex; flex-direction: column; gap: 5px; font-size: 11px; color: var(--muted); }
  .settings-field input, .settings-field select { width: 100%; padding: 9px 11px; background: var(--surface2); color: var(--text); border: 1px solid var(--border); border-radius: 7px; font: inherit; }
  .settings-field input:focus, .settings-field select:focus { outline: none; border-color: var(--accent); }
  .settings-status { min-height: 16px; color: var(--danger); font-size: 11px; }

  /* NODE CARDS */
  .nodes-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(340px, 1fr)); gap: 20px; }
  .node-card { background: var(--surface); border: 1px solid var(--border); border-radius: 16px; overflow: hidden; transition: border-color 0.3s, box-shadow 0.3s; }
  .node-card.connected { border-color: rgba(0,255,136,0.2); box-shadow: 0 0 20px rgba(0,255,136,0.05); }
  .node-card.override-active { border-color: rgba(255,170,0,0.4); box-shadow: 0 0 20px rgba(255,170,0,0.1); }
  .node-header { padding: 16px 20px; background: var(--surface2); border-bottom: 1px solid var(--border); display: flex; align-items: center; justify-content: space-between; }
  .node-name { font-weight: 600; font-size: 15px; }
  .node-ip { font-family: 'Share Tech Mono', monospace; font-size: 11px; color: var(--muted); margin-top: 2px; }
  .node-status { display: flex; align-items: center; gap: 6px; font-size: 11px; font-family: 'Share Tech Mono', monospace; }
  .conn-dot { width: 8px; height: 8px; border-radius: 50%; background: var(--muted); transition: all 0.3s; }
  .conn-dot.online { background: var(--accent); box-shadow: 0 0 8px var(--accent); animation: pulse 2s infinite; }
  .sign-display { padding: 24px 20px 16px; display: flex; align-items: center; gap: 20px; }
  .sign-icon { width: 72px; height: 72px; border-radius: 12px; display: flex; align-items: center; justify-content: center; font-size: 32px; flex-shrink: 0; transition: all 0.3s; border: 2px solid transparent; }
  .sign-icon.LEFT  { background: rgba(0,170,255,0.15);  border-color: rgba(0,170,255,0.4);  box-shadow: 0 0 16px rgba(0,170,255,0.2); }
  .sign-icon.RIGHT { background: rgba(170,0,255,0.15);  border-color: rgba(170,0,255,0.4);  box-shadow: 0 0 16px rgba(170,0,255,0.2); }
  .sign-icon.STOP  { background: rgba(255,68,85,0.15);  border-color: rgba(255,68,85,0.4);  box-shadow: 0 0 16px rgba(255,68,85,0.2); }
  .sign-icon.OFF   { background: rgba(125,133,144,0.1); border-color: rgba(125,133,144,0.2); }
  .sign-info { flex: 1; }
  .sign-label { font-size: 11px; color: var(--muted); text-transform: uppercase; letter-spacing: 2px; font-family: 'Share Tech Mono', monospace; }
  .sign-state { font-size: 26px; font-weight: 800; letter-spacing: 2px; margin: 2px 0 4px; }
  .sign-state.LEFT  { color: var(--left-color); }
  .sign-state.RIGHT { color: var(--right-color); }
  .sign-state.STOP  { color: var(--stop-color); }
  .sign-state.OFF   { color: var(--off-color); }
  .override-badge { display: inline-flex; align-items: center; gap: 4px; background: rgba(255,170,0,0.15); border: 1px solid rgba(255,170,0,0.3); color: var(--warn); font-size: 10px; padding: 2px 8px; border-radius: 20px; letter-spacing: 1px; text-transform: uppercase; font-family: 'Share Tech Mono', monospace; }
  .auto-badge { display: inline-flex; align-items: center; gap: 4px; background: rgba(0,255,136,0.1); border: 1px solid rgba(0,255,136,0.2); color: var(--accent); font-size: 10px; padding: 2px 8px; border-radius: 20px; letter-spacing: 1px; text-transform: uppercase; font-family: 'Share Tech Mono', monospace; }
  .sensor-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 1px; background: var(--border); border-top: 1px solid var(--border); border-bottom: 1px solid var(--border); }
  .sensor-item { background: var(--surface); padding: 12px 16px; text-align: center; }
  .sensor-value { font-family: 'Share Tech Mono', monospace; font-size: 18px; color: var(--text); }
  .sensor-value.danger { color: var(--danger); }
  .sensor-value.warn   { color: var(--warn); }
  .sensor-value.normal { color: var(--accent); }
  .sensor-unit { font-size: 10px; color: var(--muted); text-transform: uppercase; letter-spacing: 1px; margin-top: 2px; font-family: 'Share Tech Mono', monospace; }
  .node-controls { padding: 14px 20px; display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
  .btn-sm { padding: 7px 14px; font-size: 11px; border-radius: 6px; }
  .last-seen { margin-left: auto; font-family: 'Share Tech Mono', monospace; font-size: 10px; color: var(--muted); }

  /* CAMERA CARDS */
  .cameras-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(380px, 1fr)); gap: 20px; margin-bottom: 32px; }
  .camera-card { background: var(--surface); border: 1px solid var(--border); border-radius: 16px; overflow: hidden; }
  .camera-card.blocked-active { border-color: rgba(255,68,85,0.5); box-shadow: 0 0 20px rgba(255,68,85,0.15); }
  .camera-tools:not([hidden]) { display:flex; justify-content:center; flex-wrap:wrap; gap:6px; padding:8px; }
  .camera-tools button { background:transparent; color:var(--text); border:1px solid var(--border); border-radius:7px; padding:7px 10px; cursor:pointer; }
  .camera-tools button[aria-pressed="true"] { color:var(--accent); border-color:currentColor; }
  .camera-tools button:disabled { opacity:.5; cursor:default; }
  .camera-tools [role=status]:not(:empty) { flex-basis:100%; text-align:center; font-size:12px; }
  .camera-card.camera-stale .camera-feed { opacity: 0.45; }
  .camera-header { padding: 14px 20px; background: var(--surface2); border-bottom: 1px solid var(--border); display: flex; align-items: center; justify-content: space-between; }
  .camera-name { font-weight: 600; font-size: 14px; }
  .camera-node { font-size: 11px; color: var(--muted); font-family: 'Share Tech Mono', monospace; }
  .camera-feed { display: block; width: 100%; height: auto; aspect-ratio: auto 4 / 3; object-fit: contain; background: #05070a; }
  .camera-feed-placeholder { width: 100%; height: 220px; background: #0d1117; display: flex; align-items: center; justify-content: center; color: var(--muted); font-family: 'Share Tech Mono', monospace; font-size: 12px; }
  .camera-stats { display: grid; grid-template-columns: repeat(3, 1fr); gap: 1px; background: var(--border); border-top: 1px solid var(--border); }
  .camera-stat { background: var(--surface); padding: 10px 14px; text-align: center; }
  .camera-stat-value { font-family: 'Share Tech Mono', monospace; font-size: 16px; }
  .camera-stat-label { font-size: 10px; color: var(--muted); text-transform: uppercase; letter-spacing: 1px; margin-top: 2px; font-family: 'Share Tech Mono', monospace; }
  .camera-footer { padding: 12px 16px; display: flex; align-items: center; justify-content: space-between; }
  .blocked-badge { display: inline-flex; align-items: center; gap: 4px; background: rgba(255,68,85,0.15); border: 1px solid rgba(255,68,85,0.3); color: var(--danger); font-size: 10px; padding: 2px 8px; border-radius: 20px; letter-spacing: 1px; text-transform: uppercase; font-family: 'Share Tech Mono', monospace; }
  .clear-badge { display: inline-flex; align-items: center; gap: 4px; background: rgba(0,255,136,0.1); border: 1px solid rgba(0,255,136,0.2); color: var(--accent); font-size: 10px; padding: 2px 8px; border-radius: 20px; letter-spacing: 1px; text-transform: uppercase; font-family: 'Share Tech Mono', monospace; }
  .toggle-cam-btn { background: rgba(125,133,144,0.15); border: 1px solid rgba(125,133,144,0.3); color: var(--muted); padding: 5px 12px; border-radius: 6px; font-size: 11px; cursor: pointer; font-family: 'Share Tech Mono', monospace; }
  .toggle-cam-btn:hover { border-color: var(--accent); color: var(--accent); }

  /* DEVICES TAB */
  .devices-header { display: flex; align-items: center; justify-content: space-between; margin-bottom: 20px; }
  .devices-title { font-size: 11px; letter-spacing: 3px; text-transform: uppercase; color: var(--muted); font-family: 'Share Tech Mono', monospace; }
  .device-count { background: rgba(0,255,136,0.1); border: 1px solid rgba(0,255,136,0.2); color: var(--accent); font-size: 11px; padding: 3px 10px; border-radius: 20px; font-family: 'Share Tech Mono', monospace; }
  .devices-table { background: var(--surface); border: 1px solid var(--border); border-radius: 16px; overflow: hidden; }
  .devices-table-header { display: grid; grid-template-columns: 140px 160px 1fr 120px 100px; padding: 12px 20px; background: var(--surface2); border-bottom: 1px solid var(--border); font-size: 10px; letter-spacing: 2px; text-transform: uppercase; color: var(--muted); font-family: 'Share Tech Mono', monospace; }
  .device-row { display: grid; grid-template-columns: 140px 160px 1fr 120px 100px; padding: 14px 20px; border-bottom: 1px solid var(--border); align-items: center; transition: background 0.2s; }
  .device-row:last-child { border-bottom: none; }
  .device-row:hover { background: var(--surface2); }
  .device-ip { font-family: 'Share Tech Mono', monospace; font-size: 13px; color: var(--accent2); }
  .device-mac { font-family: 'Share Tech Mono', monospace; font-size: 11px; color: var(--muted); }
  .device-name { font-size: 13px; font-weight: 600; }
  .device-type { font-size: 10px; padding: 3px 8px; border-radius: 20px; text-transform: uppercase; letter-spacing: 1px; font-family: 'Share Tech Mono', monospace; width: fit-content; }
  .device-type.esp32   { background: rgba(0,170,255,0.15); border: 1px solid rgba(0,170,255,0.3); color: var(--accent2); }
  .device-type.camera  { background: rgba(170,0,255,0.15); border: 1px solid rgba(170,0,255,0.3); color: #aa00ff; }
  .device-type.unknown { background: rgba(125,133,144,0.15); border: 1px solid rgba(125,133,144,0.3); color: var(--muted); }
  .device-alive { display: flex; align-items: center; gap: 6px; font-size: 11px; font-family: 'Share Tech Mono', monospace; }
  .alive-dot { width: 8px; height: 8px; border-radius: 50%; }
  .alive-dot.online  { background: var(--accent); box-shadow: 0 0 6px var(--accent); animation: pulse 2s infinite; }
  .alive-dot.offline { background: var(--muted); }
  .empty-devices { padding: 48px 20px; text-align: center; color: var(--muted); font-family: 'Share Tech Mono', monospace; font-size: 13px; }
  .scan-info { font-size: 11px; color: var(--muted); font-family: 'Share Tech Mono', monospace; }

  /* LOG */
  .log-section { margin-top: 32px; background: var(--surface); border: 1px solid var(--border); border-radius: 16px; overflow: hidden; }
  .log-header { padding: 14px 20px; background: var(--surface2); border-bottom: 1px solid var(--border); font-size: 11px; letter-spacing: 3px; text-transform: uppercase; color: var(--muted); font-family: 'Share Tech Mono', monospace; display: flex; justify-content: space-between; align-items: center; }
  .log-clear { background: none; border: 1px solid var(--border); color: var(--muted); padding: 4px 10px; border-radius: 4px; font-size: 10px; cursor: pointer; font-family: 'Share Tech Mono', monospace; letter-spacing: 1px; }
  .log-clear:hover { border-color: var(--accent); color: var(--accent); }
  #log-output { padding: 16px 20px; height: 180px; overflow-y: auto; font-family: 'Share Tech Mono', monospace; font-size: 12px; line-height: 1.8; }
  .log-entry { color: var(--muted); }
  .log-entry .ts { color: var(--accent2); margin-right: 8px; }
  .log-entry.cmd .ts  { color: var(--warn); }
  .log-entry.conn .ts { color: var(--accent); }
  .log-entry.err .ts  { color: var(--danger); }
  .log-entry.cam .ts  { color: #aa00ff; }
  ::-webkit-scrollbar { width: 4px; }
  ::-webkit-scrollbar-track { background: transparent; }
  ::-webkit-scrollbar-thumb { background: var(--border); border-radius: 2px; }

  /* ══════════════════════════════════════════════
     PROFESSIONAL THEME (overrides) — flat, modern
     ══════════════════════════════════════════════ */
  :root {
    --bg: #0e1116; --surface: #161a21; --surface2: #1c212a;
    --border: #262c36; --accent: #4c8dff; --accent2: #7aa2f7;
    --warn: #d29922; --danger: #f85149; --text: #e6e9ef; --muted: #8b95a5;
    --success: #3fb950;
    --left-color: #4c8dff; --right-color: #a371f7;
    --stop-color: #f85149; --off-color: #8b95a5;
  }
  .icon { width: 1em; height: 1em; display: inline-block; vertical-align: -0.14em; flex-shrink: 0; }
  body { font-family: 'Inter', system-ui, -apple-system, 'Segoe UI', sans-serif; background: var(--bg); font-size: 14px; }
  body::before { display: none; }
  button { font-family: 'Inter', system-ui, sans-serif; }
  .container { max-width: 1240px; }

  .logo-text p, .status-bar, .broadcast-label, .node-ip, .node-status, .sign-label,
  .sensor-value, .sensor-unit, .camera-node, .camera-stat-value, .camera-stat-label,
  .toggle-cam-btn, .devices-title, .device-count, .devices-table-header, .device-ip,
  .device-mac, .device-type, .device-alive, .empty-devices, .scan-info, .log-header,
  .log-clear, #log-output, .last-seen, .badge, .pill, .card-sub, .stat-value,
  .stat-label, .thermal-legend, .media-placeholder {
    font-family: 'JetBrains Mono', ui-monospace, monospace;
  }

  .logo-icon { width: 44px; height: 44px; border-radius: 11px; background: var(--surface2);
               border: 1px solid var(--border); box-shadow: none; color: var(--accent); }
  .logo-icon .icon { width: 24px; height: 24px; }
  .logo-text h1 { font-size: 22px; font-weight: 700; letter-spacing: 0.4px;
                  background: none; -webkit-text-fill-color: currentColor; color: var(--text); }
  .logo-text p { font-size: 11px; letter-spacing: 1.5px; color: var(--muted); text-transform: none; }
  .status-dot { background: var(--success); box-shadow: none; }
  .status-bar { color: var(--muted); letter-spacing: 0.5px; }

  .tabs { gap: 2px; }
  .tab-btn { display: inline-flex; align-items: center; gap: 8px; border-radius: 8px 8px 0 0;
             font-weight: 500; letter-spacing: 0.2px; text-transform: none; font-size: 13.5px; }
  .tab-btn .icon { width: 16px; height: 16px; }
  .tab-btn.active { color: var(--text); border-bottom-color: var(--accent); }

  .broadcast-bar { border-radius: 14px; }
  .btn { display: inline-flex; align-items: center; gap: 7px; border-radius: 8px;
         font-weight: 500; letter-spacing: 0.2px; text-transform: none; font-size: 13px;
         padding: 9px 16px; }
  .btn .icon { width: 15px; height: 15px; }
  .btn-left, .btn-right, .btn-stop, .btn-off, .btn-clear, .btn-scan {
    background: var(--surface2); border: 1px solid var(--border); box-shadow: none; }
  .btn-left  { color: var(--left-color); }
  .btn-right { color: var(--right-color); }
  .btn-stop  { color: var(--danger); }
  .btn-off   { color: var(--muted); }
  .btn-clear { color: var(--success); }
  .btn-scan  { color: var(--accent); }
  .btn-left:hover, .btn-right:hover, .btn-stop:hover, .btn-off:hover,
  .btn-clear:hover, .btn-scan:hover { background: #232a34; border-color: #333c48; box-shadow: none; }

  .node-card, .camera-card, .devices-table, .log-section, .thermal-card {
    border-radius: 14px; background: var(--surface); border: 1px solid var(--border); }
  .node-card.connected { border-color: #2f3a48; box-shadow: none; }
  .node-card.stale { border-color: rgba(210,153,34,0.65); }
  .node-card.override-active { border-color: rgba(210,153,34,0.55); box-shadow: none; }
  .node-header, .camera-header, .log-header { background: var(--surface2); }
  .conn-dot.online, .alive-dot.online { background: var(--success); box-shadow: none; animation: pulse 2s infinite; }

  .sign-icon { border-radius: 12px; box-shadow: none !important; }
  .sign-icon .icon { width: 34px; height: 34px; }
  .sign-icon.LEFT  { background: rgba(76,141,255,0.12);  border-color: rgba(76,141,255,0.35); }
  .sign-icon.RIGHT { background: rgba(163,113,247,0.12); border-color: rgba(163,113,247,0.35); }
  .sign-icon.STOP  { background: rgba(248,81,73,0.12);   border-color: rgba(248,81,73,0.35); }
  .sign-icon.OFF   { background: var(--surface2);        border-color: var(--border); }
  .sign-state { font-weight: 700; }

  .auto-badge, .override-badge, .blocked-badge, .clear-badge, .stale-badge, .disabled-badge, .device-count {
    display: inline-flex; align-items: center; gap: 6px; letter-spacing: 0.5px; font-weight: 500; }
  .auto-badge .icon, .override-badge .icon,
  .blocked-badge .icon, .clear-badge .icon { width: 12px; height: 12px; }
  .auto-badge     { background: rgba(63,185,80,0.12);  border: 1px solid rgba(63,185,80,0.30);  color: var(--success); }
  .override-badge { background: rgba(210,153,34,0.12); border: 1px solid rgba(210,153,34,0.30); color: var(--warn); }
  .clear-badge    { background: rgba(63,185,80,0.12);  border: 1px solid rgba(63,185,80,0.30);  color: var(--success); }
  .blocked-badge  { background: rgba(248,81,73,0.12);  border: 1px solid rgba(248,81,73,0.30);  color: var(--danger); }
  .device-count   { background: var(--surface2); border: 1px solid var(--border); color: var(--muted); }

  .sensor-value { font-size: 17px; }
  .sensor-value.normal { color: var(--accent); }
  .sensor-value.danger { color: var(--danger); }
  .sensor-value.warn   { color: var(--warn); }
  .camera-feed-placeholder { height: 240px; }
  .toggle-cam-btn { background: var(--surface2); border-color: var(--border); }
  .toggle-cam-btn:hover { border-color: var(--accent); color: var(--accent); }
  .log-clear { background: var(--surface2); border-color: var(--border); }

  /* THERMAL TAB */
  .thermal-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(380px, 1fr)); gap: 20px; }
  .thermal-card { overflow: hidden; }
  .card-title { font-weight: 600; font-size: 14px; }
  .card-sub { font-size: 11px; color: var(--muted); margin-top: 2px; }
  .pill { font-size: 10px; padding: 3px 9px; border-radius: 20px; letter-spacing: 0.5px;
          text-transform: uppercase; border: 1px solid var(--border); color: var(--muted);
          background: var(--surface2); }
  .pill-live { color: var(--success); border-color: rgba(63,185,80,0.30); background: rgba(63,185,80,0.12); }
  .pill-stale, .stale-badge { color: var(--warn); border-color: rgba(210,153,34,0.35); background: rgba(210,153,34,0.10); }
  .disabled-badge { color: var(--muted); border-color: var(--border); background: var(--surface2); }
  .thermal-card.stale-thermal .thermal-feed { opacity: 0.45; }
  .thermal-view { position: relative; background: #05070a; }
  .thermal-feed { width: 100%; height: 240px; object-fit: cover; display: block; }
  .media-placeholder { position: absolute; inset: 0; display: flex; align-items: center;
                       justify-content: center; background: var(--surface2); color: var(--muted); font-size: 12px; }
  .stat-row { display: grid; grid-template-columns: repeat(3, 1fr); gap: 1px;
              background: var(--border); border-top: 1px solid var(--border); }
  .stat { background: var(--surface); padding: 12px; text-align: center; }
  .stat-value { font-size: 17px; color: var(--text); }
  .stat-label { font-size: 10px; color: var(--muted); text-transform: uppercase;
                letter-spacing: 1px; margin-top: 3px; }
  .thermal-legend { display: flex; align-items: center; gap: 10px; padding: 12px 20px 16px;
                    font-size: 11px; color: var(--muted); }
  .legend-bar { flex: 1; height: 8px; border-radius: 4px;
                background: linear-gradient(90deg, #000004, #420a68, #932667, #dd513a, #fca50a, #fcffa4); }

  .overview-summary { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 14px; margin-bottom: 18px; }
  .overview-stat, .map-card, .selected-node-card { background: var(--surface); border: 1px solid var(--border); border-radius: 14px; }
  .overview-stat { padding: 16px; min-width: 0; }
  .overview-stat-label, .overview-stat-detail { color: var(--muted); font-size: 11px; }
  .overview-stat-value { font-size: 20px; font-weight: 650; margin: 8px 0 4px; overflow-wrap: anywhere; }
  .overview-stat-value.warn { color: var(--warn); }
  .overview-stat-value.danger { color: var(--danger); }
  .map-card { padding: 16px; }
  #overview-container.layout-a .map-card { margin-bottom: 18px; }
  .map-header, .selected-node-heading { display: flex; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 14px; }
  .floor-switcher, .media-switcher { display: flex; gap: 8px; flex-wrap: wrap; }
  .floor-switch, .media-switch { border: 1px solid var(--border); border-radius: 8px; padding: 8px 12px;
                                  color: var(--muted); background: var(--surface2); cursor: pointer; }
  .floor-switch.active, .media-switch.active { border-color: var(--accent); color: var(--text); }
  .model-level-switcher, .model-tools { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .model-level-btn, .model-tool-btn { border: 1px solid var(--border); border-radius: 8px; padding: 8px 11px;
                                      color: var(--muted); background: var(--surface2); cursor: pointer; }
  .model-level-btn.active, .model-tool-btn:hover { border-color: var(--accent); color: var(--text); }
  .model-explode-toggle { display: inline-flex; align-items: center; gap: 7px; color: var(--muted); font-size: 11px; }
  .model-explode-toggle input { accent-color: var(--accent); }
  .model-path-status { margin: 8px 0; color: var(--muted); font-size: 11px; }
  .simulation-panel { margin: 12px 0; padding: 12px; border: 1px solid var(--border); border-radius: 8px; }
  .simulation-panel summary { cursor: pointer; font-weight: 600; }
  .simulation-panel p { margin: 8px 0; color: var(--muted); font-size: 12px; }
  .simulation-panel fieldset { border: 0; margin-top: 12px; }
  .simulation-readings { display: flex; flex-wrap: wrap; gap: 12px; }
  .simulation-node { display: grid; gap: 4px; min-width: 115px; }
  .simulation-node label, .simulation-segment { color: var(--muted); font-size: 12px; }
  .simulation-panel input[type=number], .simulation-panel select {
    background: var(--surface2); color: var(--text); border: 1px solid var(--border);
    border-radius: 4px; padding: 5px; max-width: 125px;
  }
  .simulation-segments { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 8px; margin-top: 8px; }
  .simulation-segment { display: flex; justify-content: space-between; gap: 8px; align-items: center; }
  .simulation-camera { display: grid; gap: 4px; min-width: 0; }
  .simulation-camera label { display: grid; gap: 3px; color: var(--muted); font-size: 12px; }
  .simulation-camera select { max-width: 100%; }
  .recording-controls { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin: 8px 0; }
  .recording-controls input, .recording-controls select { max-width: 220px; }
  .recording-snapshot { max-height: 180px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; }
  .building-model-viewport { position: relative; overflow: hidden; border: 1px solid var(--border);
                             border-radius: 10px; background: #0c121a; }
  #building-model-canvas { --model-height: 600px; display: block; width: 100%; height: var(--model-height); touch-action: none; cursor: grab; }
  #building-model-canvas.dragging { cursor: grabbing; }
  .building-model-hint { position: absolute; left: 12px; bottom: 10px; padding: 6px 9px;
                         border: 1px solid rgba(139,149,165,0.2); border-radius: 7px;
                         background: rgba(14,17,22,0.88); color: var(--muted); font-size: 10px; pointer-events: none; }
  .model-node-list { display: grid; grid-template-columns: repeat(auto-fit, minmax(145px, 1fr)); gap: 8px; margin-top: 12px; }
  .model-node-pick { display: grid; grid-template-columns: 9px 1fr auto; align-items: center; gap: 7px;
                     padding: 9px 10px; border: 1px solid var(--border); border-radius: 8px;
                     background: var(--surface2); color: var(--text); text-align: left; cursor: pointer; }
  .model-node-pick:hover, .model-node-pick.selected { border-color: var(--accent); }
  .model-node-dot { width: 8px; height: 8px; border-radius: 50%; background: var(--muted); }
  .model-node-pick.online .model-node-dot { background: var(--success); }
  .model-node-pick.stale .model-node-dot { background: var(--warn); }
  .model-node-pick.blocked .model-node-dot { background: var(--danger); }
  .model-node-label { font-size: 11px; font-weight: 600; }
  .model-node-area, .model-node-state { color: var(--muted); font-size: 9px; }
  .model-node-area { grid-column: 2 / 4; }
  .model-node-state { justify-self: end; }
  .map-2d-details { margin-top: 14px; border-top: 1px solid var(--border); padding-top: 12px; }
  .map-2d-details summary { color: var(--muted); font-size: 12px; cursor: pointer; }
  .map-2d-content { padding-top: 12px; }
  .map-2d-content .floor-switcher { margin-bottom: 10px; }
  .floor-plan { display: none; }
  .floor-plan.active { display: block; }
  .map-stage { position: relative; overflow: hidden; border-radius: 8px; background: #fff; line-height: 0; }
  .map-image { display: block; width: 100%; height: auto; }
  .map-node-marker { position: absolute; z-index: 2; transform: translate(-50%, -50%); display: grid; gap: 2px;
                     min-width: 74px; padding: 6px 9px; border: 2px solid #536274; border-radius: 10px;
                     background: rgba(22,26,33,0.95); color: var(--text); text-align: center; line-height: 1.2;
                     cursor: pointer; box-shadow: 0 2px 8px rgba(0,0,0,0.28); }
  .map-node-marker.edge-left { transform: translate(0, -50%); }
  .map-node-marker.edge-right { transform: translate(-100%, -50%); }
  .map-node-marker:hover, .map-node-marker:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
  .map-node-marker.online { border-color: var(--success); }
  .map-node-marker.stale { border-color: var(--warn); }
  .map-node-marker.offline { border-color: #536274; }
  .map-node-marker.blocked { border-color: var(--danger); }
  .map-node-number { font-weight: 700; font-size: 12px; }
  .map-node-state { font-size: 9px; color: #d7dce3; }
  .map-note { color: var(--muted); font-size: 11px; margin-top: 10px; }
  .selected-node-card { padding: 18px; }
  #selected-node-controls .node-controls { padding: 8px 0; }
  .selected-control-heading { margin: 14px 0 8px; font-size: 13px; }
  .selected-sign-buttons { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }
  .selected-sign-buttons .selected-sign-button {
    display: flex; flex-direction: column; justify-content: center; gap: 4px;
    min-height: 76px; padding: 6px; font-size: 12px;
  }
  .selected-sign-button .icon { width: 34px; height: 34px; }
  .selected-audio-group { margin-top: 10px; }
  .selected-audio-group h5 { margin: 0 0 5px; font-size: 11px; color: var(--muted); }
  .selected-audio-tracks { display: flex; flex-wrap: wrap; gap: 6px; }
  #selected-node-controls button:disabled { opacity: 0.55; cursor: not-allowed; }
  .selected-node-subtitle { color: var(--muted); font-size: 11px; margin-top: 4px; }
  .selected-node-details { display: flex; flex-wrap: wrap; gap: 8px 18px; color: var(--muted); font-size: 11px; }
  .selected-node-details strong { color: var(--text); font-weight: 500; }
  .overview-data-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 1px;
                         background: var(--border); border: 1px solid var(--border); border-radius: 10px; overflow: hidden; margin: 14px 0; }
  .overview-data { padding: 10px 5px; background: var(--surface); text-align: center; overflow-wrap: anywhere; }
  .overview-data-value { font: 600 13px 'JetBrains Mono', monospace; }
  .overview-data-label { color: var(--muted); font-size: 10px; margin-top: 4px; }
  .overview-media { position: relative; min-height: 220px; background: #05070a; border-radius: 10px; overflow: hidden; margin-top: 12px; }
  .overview-media img { display: block; width: 100%; max-height: 440px; object-fit: contain; margin: 0 auto; }
  .overview-media-placeholder { position: absolute; inset: 0; min-height: 220px; display: flex; align-items: center;
                                justify-content: center; color: var(--muted); text-align: center; padding: 18px; }
  .overview-controls { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 14px; }
  .overview-controls select, .threshold-form input { padding: 9px 11px; background: var(--surface2); color: var(--text);
                                                    border: 1px solid var(--border); border-radius: 7px; }
  .threshold-form { margin-top: 18px; }
  .threshold-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
  .threshold-help { color: var(--muted); font-size: 11px; line-height: 1.5; margin-bottom: 12px; }
  .node-version { color: var(--muted); font-size: 10px; margin-top: 3px; }

  /* ══════════════════════════════════════════════
     LAYOUT SWITCHING
     ══════════════════════════════════════════════ */
  .layout-toggle { display: inline-flex; align-items: center; gap: 10px; font-size: 11px; color: var(--muted); }
  .layout-toggle-btn { padding: 6px 12px; border: 1px solid var(--border); border-radius: 6px; background: var(--surface2);
                       color: var(--muted); cursor: pointer; transition: all 0.2s; }
  .layout-toggle-btn.active { border-color: var(--accent); color: var(--text); }
  .layout-toggle-btn:hover { border-color: var(--accent); }

  /* LAYOUT A: Classic (default) */
  #overview-container { display: grid; grid-template-columns: 1fr; gap: 18px; }
  #overview-container.layout-b { grid-template-columns: 1fr 1fr; gap: 14px; }

  .map-card { grid-column: 1; }
  .selected-node-card { grid-column: 1; }
  .overview-other-nodes { grid-column: 1; display: none; }

  /* LAYOUT B: Compact side-by-side (3D model left, selected node info right) */
  #overview-container.layout-b .map-card { 
    grid-column: 1; 
    grid-row: 1; 
    overflow: auto; 
    display: flex; 
    flex-direction: column; 
    min-width: 0;
    max-width: 100%;
  }
  #overview-container.layout-b .selected-node-card { 
    grid-column: 2; 
    grid-row: 1;
    min-width: 0;
  }
  #overview-container.layout-b .overview-other-nodes { display: none; }
  
  #overview-container.layout-b .map-card .model-node-list { display: none; }
  #overview-container.layout-b .map-card #building-model-canvas { height: min(var(--model-height), 560px); }

  .overview-other-nodes { grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); gap: 12px; padding: 14px; background: var(--surface); border: 1px solid var(--border); border-radius: 14px; }
  .overview-other-nodes-title { grid-column: 1 / -1; font-size: 12px; font-weight: 600; color: var(--text); letter-spacing: 0.5px; margin-bottom: 2px; }
  .node-preview-card { background: var(--surface2); border: 1px solid var(--border); border-radius: 10px; padding: 11px; display: flex; flex-direction: column; gap: 8px; cursor: pointer; transition: all 0.2s; }
  .node-preview-card:hover { border-color: var(--accent); }
  .node-preview-card.selected { border-color: var(--accent); background: rgba(76,141,255,0.08); }
  .node-preview-name { font-size: 11px; font-weight: 600; color: var(--text); }
  .node-preview-status { font-size: 10px; color: var(--muted); }
  .node-preview-sensors { display: flex; flex-direction: column; gap: 4px; font-size: 10px; }
  .node-preview-sensor { display: flex; justify-content: space-between; align-items: center; }
  .node-preview-sensor-label { color: var(--muted); }
  .node-preview-sensor-value { color: var(--accent); font-family: 'JetBrains Mono', monospace; font-size: 9px; }
  .node-preview-sensor-value.warn { color: var(--warn); }
  .node-preview-sensor-value.danger { color: var(--danger); }
  .node-preview-media-toggle { display: flex; gap: 4px; }
  .node-preview-media-btn { flex: 1; padding: 4px 6px; font-size: 9px; border: 1px solid var(--border); border-radius: 4px; background: var(--surface); color: var(--muted); cursor: pointer; transition: all 0.2s; }
  .node-preview-media-btn.active { border-color: var(--accent); color: var(--accent); }
  .node-preview-media-btn:hover { border-color: var(--accent); }

  @media (max-width: 600px) {
    .broadcast-bar { flex-direction: column; align-items: flex-start; }
    .settings-grid, .settings-fields, .threshold-grid { grid-template-columns: 1fr; }
    .overview-summary { grid-template-columns: 1fr; }
    .map-card { padding: 10px; }
    #building-model-canvas { --model-height: 460px; }
    .map-node-marker { min-width: 54px; padding: 4px 5px; }
    .map-node-state { font-size: 8px; }
    .map-header, .selected-node-heading { align-items: flex-start; flex-direction: column; }
    header { flex-direction: column; gap: 12px; align-items: flex-start; }
    .devices-table-header, .device-row { grid-template-columns: 120px 1fr 80px 80px; }
    .device-mac { display: none; }
    #overview-container.layout-b { grid-template-columns: 1fr; }
    #overview-container.layout-b .map-card, #overview-container.layout-b .selected-node-card, #overview-container.layout-b .overview-other-nodes { grid-column: auto; grid-row: auto; }
    .layout-toggle { flex-direction: column; align-items: flex-start; }
  }
</style>
<link rel="stylesheet" href="/static/dashboard-design.css">
</head>
<body>
<svg xmlns="http://www.w3.org/2000/svg" style="display:none" aria-hidden="true">
  <symbol id="i-shield" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/></symbol>
  <symbol id="i-cpu" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="16" height="16" x="4" y="4" rx="2"/><rect width="6" height="6" x="9" y="9" rx="1"/><path d="M15 2v2M15 20v2M2 15h2M2 9h2M20 15h2M20 9h2M9 2v2M9 20v2"/></symbol>
  <symbol id="i-camera" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14.5 4h-5L7 7H4a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V9a2 2 0 0 0-2-2h-3l-2.5-3z"/><circle cx="12" cy="13" r="3"/></symbol>
  <symbol id="i-flame" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.38-.5-2-1-3-1.072-2.143-.224-4.054 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.153.433-2.294 1-3a2.5 2.5 0 0 0 2.5 2.5z"/></symbol>
  <symbol id="i-list" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/></symbol>
  <symbol id="i-arrow-left" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m12 19-7-7 7-7"/><path d="M19 12H5"/></symbol>
  <symbol id="i-arrow-right" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14"/><path d="m12 5 7 7-7 7"/></symbol>
  <symbol id="i-octagon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="7.86 2 16.14 2 22 7.86 22 16.14 16.14 22 7.86 22 2 16.14 2 7.86 7.86 2"/><path d="M9 12h6"/></symbol>
  <symbol id="i-play" viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></symbol>
  <symbol id="i-power" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2v10"/><path d="M18.4 6.6a9 9 0 1 1-12.77.04"/></symbol>
  <symbol id="i-rotate" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/></symbol>
  <symbol id="i-scan" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 7V5a2 2 0 0 1 2-2h2"/><path d="M17 3h2a2 2 0 0 1 2 2v2"/><path d="M21 17v2a2 2 0 0 1-2 2h-2"/><path d="M7 21H5a2 2 0 0 1-2-2v-2"/></symbol>
  <symbol id="i-activity" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 12h-4l-3 9L9 3l-3 9H2"/></symbol>
  <symbol id="i-alert" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z"/><path d="M12 9v4M12 17h.01"/></symbol>
  <symbol id="i-check" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><path d="m9 11 3 3L22 4"/></symbol>
  <symbol id="i-thermometer" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 4v10.54a4 4 0 1 1-4 0V4a2 2 0 0 1 4 0Z"/></symbol>
  <symbol id="i-x" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 6 6 18M6 6l12 12"/></symbol>
</svg>
<div class="container">

  <header>
    <div class="logo">
      <div class="logo-text">
        <h1>GaKuna</h1>
      </div>
    </div>
    <div class="main-power">
      <button id="system-switch" type="button" role="switch" aria-label="Main system power"
              aria-checked="{{ 'true' if system_enabled else 'false' }}" onclick="changeSystemPower()">
        <span class="power-track"></span><span id="system-label">System {{ 'on' if system_enabled else 'off' }}</span>
      </button>
      <span id="system-message" role="status"></span>
    </div>
    <div class="status-bar">
      <div class="status-dot"></div>
      <span id="server-status" role="status">Connecting to server</span>
      <time id="dashboard-clock"></time>
      <button type="button" class="theme-toggle" id="theme-toggle" aria-pressed="false">Light theme</button>
    </div>
    <button type="button" class="mobile-menu" id="mobile-menu" aria-expanded="false" aria-controls="primary-navigation">Menu</button>
  </header>

  <nav class="tabs" id="primary-navigation" aria-label="Primary navigation">
    <button class="tab-btn active" onclick="switchTab('overview', this)"><svg class="icon"><use href="#i-shield"/></svg>Emergency Mode</button>
    <button class="tab-btn" onclick="switchTab('nodes', this)"><svg class="icon"><use href="#i-cpu"/></svg>Node Information</button>
    <button class="tab-btn" onclick="switchTab('cameras', this)"><svg class="icon"><use href="#i-camera"/></svg>ESP32 Cameras</button>
    <button class="tab-btn" onclick="switchTab('thermal', this)"><svg class="icon"><use href="#i-flame"/></svg>Thermal Cameras</button>
    <button class="tab-btn" id="sim-tab" onclick="switchTab('simulation', this)">Simulation</button>
    <button class="tab-btn" onclick="switchTab('settings', this)"><svg class="icon"><use href="#i-list"/></svg>Settings &amp; Configuration</button>
  </nav>

  <div class="tab-panel" id="tab-simulation">
    <section class="map-card">
      <p class="eyebrow">PREVIEW BY DEFAULT / SUPERVISED BENCH TEST</p>
      <div class="model-tools"><h2>Evacuation simulation</h2>
        <label class="model-explode-toggle"><input id="simulation-enabled" type="checkbox"> Simulation enabled</label>
      </div>
      <script type="application/json" id="decision-cases">{{ decisions | tojson }}</script>
      {% if decisions %}
      <div class="model-tools sim-controls" id="decision-tools">
        <strong>Unity · PPO V6.1</strong>
        {% for c in decisions %}
        <button class="model-tool-btn" type="button" disabled data-decision="{{ c.id }}">{{ c.id }} · {{ c.name }}</button>
        {% endfor %}
      </div>
      <div id="decision-detail" hidden>
        <button class="model-tool-btn" type="button" id="decision-before">Before</button>
        <button class="model-tool-btn" type="button" id="decision-after">After +5 s</button>
        <span id="decision-note" role="status"></span>
      </div>
      {% endif %}
      <div class="model-tools sim-controls">
        <label>Scenario <select id="sim-quick">
          <option value="">Custom inputs</option>
          {% for demo in demos %}<option value="{{ loop.index0 }}">{{ loop.index }}. {{ demo.name }}</option>{% endfor %}
        </select></label>
        <label>Map algorithm <select id="sim-algorithm">
          <option value="graph">Hazard-aware graph</option>
          <option value="v61">PPO V6.1</option>
          <option value="v5">PPO V5</option>
          <option value="v5ref">V5 deterministic reference</option>
          <option value="ppo">PPO V1</option><option value="v2">PPO V2</option>
          <option value="raw">PPO V3B raw proposal</option>
          <option value="checked">V3B with verification</option>
        </select></label>
        <label>Start <select id="sim-start">
          <option value="">All nodes</option>
          {% for n in ['11','12','21','22','23'] %}<option value="node_{{ n }}">Node {{ n }}</option>{% endfor %}
        </select></label>
        <button class="model-tool-btn" onclick="captureAngle()">Rear view</button>
        <button class="model-tool-btn" id="sim-png" onclick="saveSimulationImage()" disabled>Save PNG</button>
      </div>
      <section id="demo-panel">
        <div class="model-tools">
          <button type="button" class="model-tool-btn" id="demo-reset">Reset all</button>
          <button type="button" class="model-tool-btn" id="demo-run">Run simulation</button>
          <button type="button" class="model-tool-btn" id="demo-send" disabled>Send to hardware</button>
          <button type="button" class="model-tool-btn" id="demo-stop" disabled>Stop hardware test</button>
          <label><input type="checkbox" id="demo-cameras"> Use simulated cameras</label>
        </div>
        <p id="demo-status" role="status"></p>
        <div style="overflow-x:auto">
          <table id="demo-table">
            <thead><tr><th>Node</th><th>Air &deg;C</th><th>Thermal &deg;C</th><th>Camera coverage</th><th>Detection</th><th>Preview</th><th>Board</th></tr></thead>
            <tbody></tbody>
          </table>
        </div>
        <p id="demo-hint"></p>
      </section>
      <div id="sim-workspace">
      <div>
      <fieldset id="sim-custom" disabled>
        <div class="model-tools">
          <button type="button" class="model-tool-btn" id="sim-clear-case" title="Reset simulated temperatures to 25 °C air and 30 °C surface, clear all 14 links and remove pinned history.">New clear case</button>
          <button type="button" class="model-tool-btn" id="sim-edit">Edit all inputs</button>
          {% for key,title in [('left','Left stairs'),('middle','Middle stairs'),('right','Right stairs'),('exit','Exit passage')] %}
          <label>{{ title }}<select data-quick-link="{{ key }}"></select></label>
          {% endfor %}
          <label id="sim-heat-location">Heat location<select id="sim-heat-target">
            <option value="11,21">Left side</option><option value="12,23">Right side</option>
            {% for n in ['11','12','21','22','23'] %}<option value="{{ n }}">Node {{ n }}</option>{% endfor %}
          </select></label>
          <button type="button" class="model-tool-btn" id="sim-heat">Add heat</button>
          <button type="button" class="model-tool-btn" id="sim-cool">Reset heat</button>
        </div>
        <p id="sim-help" role="status"></p>
      </fieldset>
      <div id="v61-tools" hidden>
        <button type="button" class="model-tool-btn" id="v61-pin" disabled>Pin starting conditions</button>
        <button type="button" class="model-tool-btn" id="v61-clear" disabled>Clear baseline</button>
        <span id="v61-status" role="status"></span>
      </div>
      </div>
      <div>
      <p id="sim-banner" role="status"></p>
      <div id="sim-lamps" aria-label="Simulated signs"></div>
      <p class="model-path-status" id="sim-legend"></p>
      <div id="sim-model"></div>
      </div>
      </div>
      <div id="v5-summary" hidden></div>
      <div id="sim-controls">
        <details class="simulation-panel" id="sim-advanced">
          <summary>All inputs, camera reports, comparisons and recordings</summary>
          <p>LEFT and RIGHT face the viewer of each sign. The red cross at Node 22 represents DOWN to the middle stairs. Amber arrows are tentative. V1 and V2 use independent starts. Only V3B checked mode substitutes a reference plan.</p>
          <details>
            <summary>PPO vs. hazard-aware routing</summary>
            <p>Simulation only. V6.1 uses the pinned starting conditions when available. Other comparisons start without previous actions. Recordings replay the hazard-aware graph. JSON includes V5 and V6.1 proposals and sign references.</p>
            <button type="button" id="ppo-run" disabled>Compare five starts</button>
            <button type="button" id="ppo-export" disabled>Export comparison JSON</button>
            <div id="ppo-results" aria-live="polite" style="overflow:auto"></div>
          </details>
          <fieldset id="simulation-inputs" disabled>
            <script type="application/json" id="unity-demos">{{ demos | tojson }}</script>
            <button type="button" class="model-tool-btn" id="sim-inventory" title="Keep air readings and passages. Remove surface readings from unequipped nodes.">Apply installed sensors</button>
            <button type="button" id="reset-profile">Restore installed sensor defaults</button>
            <p id="preset-note" role="status">{% if demos %}Unity presets simulate thermal sensors at all five nodes.{% else %}Unity presets unavailable. Check DemoEpisodes.json.{% endif %}</p>
            <div class="simulation-readings">
              {% for node_id, point in building_graph.points.items() if point.sensor %}
              <div class="simulation-node">
                <strong>Node {{ node_id[-2:] }}</strong>
                <label>Air °C <input type="number" step="0.1" min="-40" max="100" value="25" data-sim-node="{{ node_id }}" data-sim-source="air"></label>
                <label>Thermal °C <input type="number" step="0.1" min="-40" max="300" value="{{ '' if thermal_installed[node_id] is sameas false else '30' }}" data-sim-node="{{ node_id }}" data-sim-source="thermal"></label>
                <label><input type="checkbox" data-air-only="{{ node_id }}" {% if thermal_installed[node_id] is sameas false %}checked{% endif %}> DHT22 only</label>
              </div>
              {% endfor %}
            </div>
            <p>DHT22 only uses ambient temperature and leaves the surface reading unknown. Partial routes remain provisional. Numeric defaults are synthetic. Choose each segment's assumed state.</p>
            <label><input id="simulation-cameras-enabled" type="checkbox"> Use simulated camera observations instead of manual segment states</label>
            <details>
              <summary>Synthetic camera observations</summary>
              <p>Each row represents one imagined camera covering one chosen segment. It is not a real camera mapping or image recognition. A stale or missing observation is unknown.</p>
              <div class="simulation-segments">
                {% for camera_number in range(1, 6) %}
                <div class="simulation-camera" data-sim-camera="{{ camera_number }}">
                  <strong>Simulated camera {{ camera_number }}</strong>
                  <label>Coverage
                    <select data-sim-camera-segment>
                      <option value="">No coverage</option>
                      {% for edge in building_graph.edges %}
                      <option value="{{ edge | sort | join('|') }}">{{ edge[0] | replace('_', ' ') }} ↔ {{ edge[1] | replace('_', ' ') }}</option>
                      {% endfor %}
                    </select>
                  </label>
                  <label>Observation
                    <select data-sim-camera-observation>
                      <option value="unknown">Unknown / no match</option>
                      <option value="CLEAR">CLEAR test image</option>
                      <option value="BLOCKAGE">BLOCKAGE test image</option>
                      <option value="FIRE">FIRE test image</option>
                      <option value="FIRE,BLOCKAGE">FIRE + BLOCKAGE test images</option>
                      <option value="CLEAR,FIRE">CLEAR + FIRE test images</option>
                      <option value="CLEAR,BLOCKAGE">CLEAR + BLOCKAGE test images</option>
                      <option value="stale">Stale BLOCKAGE image</option>
                    </select>
                  </label>
                </div>
                {% endfor %}
              </div>
              <p>BLOCKAGE wins; CLEAR requires all cameras covering the segment to report CLEAR. FIRE or stale input prevents CLEAR.</p>
              <p>3D markers show an approximate segment position, not an object's measured location.</p>
              <p id="camera-simulation-summary" role="status" aria-live="polite">Synthetic camera observations inactive.</p>
            </details>
            <label><input type="checkbox" id="map-report"> Report on map (simulation only)</label>
            <p>Pick a numbered link or edit the list. Elevated temperature closes the link for this scenario. No sensor reading is created.</p>
            <details id="report-list">
              <summary>Simulated segment states</summary>
              <p>Ignored while simulated camera observations are enabled.</p>
              <div class="simulation-segments">
                {% for edge in building_graph.edges %}
                {% set edge_id = (edge | sort | join('|')) %}
                <label class="simulation-segment"><span>{{ loop.index }}. {{ edge[0] | replace('_', ' ') }} ↔ {{ edge[1] | replace('_', ' ') }}</span>
                  <select data-sim-segment="{{ edge_id }}">
                    <option value="unknown">Unknown</option>
                    <option value="clear">Assumed clear</option>
                    <option value="blocked">Blocked</option>
                    <option value="elevated">Elevated temperature</option>
                  </select>
                </label>
                {% endfor %}
              </div>
            </details>
          </fieldset>
          <p id="simulation-status" role="status" aria-live="polite">Simulation disabled.</p>
          <details>
            <summary>Scenario recording and replay</summary>
            <p>Records simulated inputs and calculated results only. Replay displays saved results; it never sends device commands.</p>
            <div class="recording-controls">
              <label>Recording name <input id="recording-name" type="text" maxlength="100" placeholder="Experiment name"></label>
              <button type="button" class="btn btn-clear btn-sm" id="recording-start">Start recording</button>
              <button type="button" class="btn btn-clear btn-sm" id="recording-stop" disabled>Stop recording</button>
            </div>
            <div class="recording-controls">
              <label>Saved recording <select id="recording-list"><option value="">Select a recording</option></select></label>
              <button type="button" class="btn btn-clear btn-sm" id="recording-refresh">Refresh list</button>
              <button type="button" class="btn btn-clear btn-sm" id="recording-replay">Replay</button>
              <button type="button" class="btn btn-clear btn-sm" id="recording-exit" disabled>Exit replay</button>
              <a id="recording-export" hidden>Export JSON</a>
            </div>
            <p id="recording-status" role="status" aria-live="polite">No recording active.</p>
            <details id="replay-snapshot" hidden>
              <summary>Recorded input for this frame</summary>
              <pre class="recording-snapshot" id="replay-snapshot-content"></pre>
            </details>
          </details>
        </details>
      </div>
    </section>
  </div>
  <!-- TAB: EVACUATION OVERVIEW -->
  <div class="tab-panel active" id="tab-overview">
    <div id="overview-container" class="layout-b">
      <section class="map-card">
        <div class="map-header">
          <div>
            <p class="eyebrow">BUILDING MONITORING</p>
            <h2>Interactive 3D building model</h2>
            <p class="selected-node-subtitle">Select a node in the model or list to inspect its live details.</p>
          </div>
          <button type="button" class="model-tool-btn" id="immersive-toggle" aria-pressed="false">Full screen</button>
        </div>
        <div id="overview-model"><div id="shared-model">
        <div class="map-header">
          <div class="model-level-switcher" role="group" aria-label="Visible building floors">
            <button type="button" class="model-level-btn active" aria-pressed="true" onclick="setBuildingLevel('both', this)">Both floors</button>
            <button type="button" class="model-level-btn" aria-pressed="false" onclick="setBuildingLevel('1', this)">Floor 1</button>
            <button type="button" class="model-level-btn" aria-pressed="false" onclick="setBuildingLevel('2', this)">Floor 2</button>
          </div>
        </div>
        <div class="model-tools">
          <button type="button" class="model-tool-btn" onclick="resetBuildingView()">Reset view</button>
          <button type="button" class="model-tool-btn" aria-label="Zoom in" onclick="zoomBuildingModel(1.2)">+</button>
          <button type="button" class="model-tool-btn" aria-label="Zoom out" onclick="zoomBuildingModel(0.83)">−</button>
          <label class="model-explode-toggle">
            <input type="checkbox" id="building-model-explode">
            Separate floors
          </label>
          <label class="model-explode-toggle">
            <input type="checkbox" id="building-model-cutaway" checked>
            Cutaway upper floor
          </label>
          <label class="model-explode-toggle">
            <input type="checkbox" id="building-model-path" checked>
            Show paths
          </label>
          <button type="button" class="model-tool-btn" id="building-all-paths" aria-pressed="true">All nodes</button>
          <label class="model-explode-toggle">
            <input type="checkbox" id="building-live-route">
            Live prototype route
          </label>
          <label class="model-explode-toggle">
            <input type="checkbox" id="building-heatmap">
            Estimated heatmap
          </label>
        </div>
        <p class="model-path-status" id="building-path-status" role="status" aria-live="polite">Select a node to generate its schematic path to the Floor 1 exit.</p>
        <p class="model-path-status" id="live-routing-status" role="status" aria-live="polite">Live routing and heatmap inactive.</p>
        <p class="model-path-status" id="building-heat-legend" hidden>Normalized heat estimate: blue = lower, red = higher, gray = unknown, stripes = partial data. Schematic interpolation is not a measured temperature or fire location.</p>
        <div class="building-model-viewport">
          <canvas id="building-model-canvas" aria-label="Interactive isometric 3D schematic of both building floors">
            Interactive building model. Use the node list below to select a node.
          </canvas>
          <div class="building-model-hint">Drag to orbit · scroll to zoom · Shift+drag to pan · click a node for details</div>
        </div>
        <p class="model-path-status" id="building-sign-source">Model signs show device reports.</p>
        <p class="model-path-status" id="route-sign-preview" hidden></p>
        </div></div>
        <section class="overview-summary" aria-label="Monitoring summary" aria-live="polite">
          <div class="overview-stat">
            <div class="overview-stat-label">Hottest live thermal area</div>
            <div class="overview-stat-value" id="summary-hotspot-value">No live thermal data</div>
            <div class="overview-stat-detail" id="summary-hotspot-detail">MLX90640 hotspot · thresholds not configured</div>
          </div>
          <div class="overview-stat">
            <div class="overview-stat-label">Node connectivity</div>
            <div class="overview-stat-value" id="summary-health-value">Checking nodes…</div>
            <div class="overview-stat-detail" id="summary-health-detail">Stale readings are not treated as live.</div>
          </div>
          <div class="overview-stat">
            <div class="overview-stat-label">Reported blocked areas</div>
            <div class="overview-stat-value" id="summary-blocked-value">--</div>
            <div class="overview-stat-detail" id="summary-blocked-detail">From configured node/camera sensors.</div>
          </div>
        </section>
        <details class="simulation-panel" id="baseline-panel" hidden>
          <summary>Live temperature baseline · laptop</summary>
          <p>Five installed nodes · every 5 seconds for 30 minutes. Keep the laptop awake and server running. Only live sensor reports are recorded.</p>
          <label>Session <input id="base-label" value="morning" maxlength="40"></label>
          <button type="button" id="base-start">Start session</button>
          <button type="button" id="base-stop" disabled>Stop early</button>
          <p id="base-status"></p>
          <label>Reference at <select id="base-node">
            {% for id, point in building_graph.points.items() if point.sensor %}
            <option value="{{ id }}">Node {{ id[-2:] }}</option>
            {% endfor %}
          </select></label>
          <label>Air °C <input type="number" id="base-value" step="any" min="-40" max="80"></label>
          <label>RH % (optional) <input type="number" id="base-rh" step="any" min="0" max="100"></label>
          <button type="button" id="base-pair" disabled>Save reference pair</button>
          <p id="base-feedback" role="status"></p>
          <label>Saved sessions <select id="base-files" style="max-width:100%"></select></label>
          <a id="base-download" hidden>Download CSV</a>
        </details>
        <section class="priority-panel" aria-label="Priority monitoring alerts">
          <p class="eyebrow">PRIORITY QUEUE</p>
          <h2>Monitoring alerts</h2>
          <div id="priority-alerts" aria-live="polite">Waiting for node data.</div>
        </section>
        <p class="map-note">Paths are prototype visualizations, not validated evacuation guidance. The normal view does not automatically reroute around reported blocks; the Simulation tab uses synthetic inputs.</p>
        <details class="map-2d-details">
          <summary>View original 2D floor plans</summary>
          <div class="map-2d-content">
            <div class="floor-switcher" role="tablist" aria-label="Select 2D floor plan">
              <button type="button" class="floor-switch active" data-floor="1" onclick="selectFloor(1, this)">Floor 1 · Ground</button>
              <button type="button" class="floor-switch" data-floor="2" onclick="selectFloor(2, this)">Floor 2</button>
            </div>
            <div class="floor-plan active" id="floor-plan-1">
              <div class="map-stage">
                <img class="map-image" src="/static/maps/floor-1.png" alt="Floor 1 ground floor schematic for CDM Building 2">
                {% for marker in floor_map_nodes if marker.floor == 1 %}
                <button type="button" class="map-node-marker offline {% if marker.edge %}edge-{{ marker.edge }}{% endif %}" data-node-id="{{ marker.id }}"
                        style="left:{{ marker.left }}%;top:{{ marker.top }}%"
                        aria-label="Select Node {{ marker.label }}, {{ marker.area }}">
                  <span class="map-node-number">Node {{ marker.label }}</span>
                  <span class="map-node-state">Loading</span>
                </button>
                {% endfor %}
              </div>
              <p class="map-note">Schematic, not to scale. Dashed node links are not validated route recommendations.</p>
            </div>
            <div class="floor-plan" id="floor-plan-2">
              <div class="map-stage">
                <img class="map-image" src="/static/maps/floor-2.png" alt="Floor 2 schematic for CDM Building 2">
                {% for marker in floor_map_nodes if marker.floor == 2 %}
                <button type="button" class="map-node-marker offline {% if marker.edge %}edge-{{ marker.edge }}{% endif %}" data-node-id="{{ marker.id }}"
                        style="left:{{ marker.left }}%;top:{{ marker.top }}%"
                        aria-label="Select Node {{ marker.label }}, {{ marker.area }}">
                  <span class="map-node-number">Node {{ marker.label }}</span>
                  <span class="map-node-state">Loading</span>
                </button>
                {% endfor %}
              </div>
              <p class="map-note">Schematic, not to scale. Dashed node links are not validated route recommendations.</p>
            </div>
          </div>
        </details>
      </section>
      <div class="monitoring-sidebar">
      <section class="node-picker" aria-label="Node readings">
        <p class="eyebrow">SELECT A NODE</p>
        <div class="model-node-list" aria-label="Select a node">
          {% for marker in floor_map_nodes | sort(attribute='floor', reverse=true) %}
          <button type="button" class="model-node-pick" data-model-node-id="{{ marker.id }}">
            <span class="model-node-dot" aria-hidden="true"></span>
            <span class="model-node-label">Node {{ marker.label }}</span>
            <span class="model-node-state">Loading</span>
            <span class="model-node-area">{{ marker.area }}</span>
            <span class="control-mode">Unknown</span>
            <span class="node-readings">
              <span>Temp <strong data-reading="temperature">—</strong></span>
              <span>Humidity <strong data-reading="humidity">—</strong></span>
              <span>Hotspot <strong data-reading="hotspot">—</strong></span>
              <span data-distance hidden>Blockage <strong data-reading="distance">—</strong></span>
            </span>
          </button>
          {% endfor %}
        </div>
      </section>
      <section class="selected-node-card" aria-live="polite">
        <p class="eyebrow">SELECTED NODE</p>
        <div class="selected-node-heading">
          <div>
            <h2 id="selected-node-name">Node 11 - Floor 1 left end</h2>
            <p class="selected-node-subtitle" id="selected-node-status">Waiting for node data</p>
          </div>
          <div class="selected-node-details">
            <span>ID: <strong id="selected-node-id">node_11</strong></span>
            <span>IP: <strong id="selected-node-ip">--</strong></span>
            <span>Firmware: <strong id="selected-node-firmware">--</strong></span>
            <span>Camera: <strong id="selected-camera-info">--</strong></span>
            <span>Fire / blockage prints: <strong id="selected-marker-info">--</strong></span>
            <span>Last seen: <strong id="selected-node-seen">--</strong></span>
          </div>
        </div>
        <div class="overview-data-grid">
          <div class="overview-data"><div class="overview-data-value" id="selected-node-ambient">--</div><div class="overview-data-label">DHT22 ambient °C</div></div>
          <div class="overview-data"><div class="overview-data-value" id="selected-node-humidity">--</div><div class="overview-data-label">DHT22 humidity</div></div>
          <div class="overview-data"><div class="overview-data-value" id="selected-node-hotspot">--</div><div class="overview-data-label">MLX90640 hotspot °C</div></div>
          <div class="overview-data"><div class="overview-data-value" id="selected-node-blocked">--</div><div class="overview-data-label">Reported blockage</div></div>
        </div>
        <p id="selected-temperature-source" style="color:var(--muted);font-size:13px">Checking temperature sources…</p>
        <div class="floor-switcher" role="group" aria-label="Select node camera view">
          <button type="button" class="media-switch active" data-media="thermal" onclick="selectNodeMedia('thermal', this)">Thermal array</button>
          <button type="button" class="media-switch" data-media="camera" onclick="selectNodeMedia('camera', this)">ESP32-CAM</button>
        </div>
        <div class="overview-media">
          <img id="selected-thermal-feed" alt="Selected node MLX90640 thermal view" style="display:none">
          <img id="selected-camera-feed" alt="Selected node ESP32-CAM view" style="display:none">
          <div class="overview-media-placeholder" id="selected-media-placeholder">Waiting for thermal data…</div>
        </div>
        <template id="camera-actions">
          <button type="button" data-mode="live" aria-pressed="true" title="Show detections">Live</button>
          <button type="button" data-mode="raw" aria-pressed="false" title="Hide detections">Raw</button>
          <button type="button" data-snapshot title="Download a clean JPEG without detections">Snapshot</button>
          <span role="status"></span>
        </template>
        <div class="camera-tools" id="selected-camera-tools" hidden></div>
        <section class="node-test-controls" id="selected-node-controls" aria-labelledby="selected-controls-title">
          <h3 id="selected-controls-title">Signage and audio controls</h3>
          <div class="control-summary">
            <strong class="control-mode" id="selected-mode">Unknown</strong>
            <span id="selected-test-status" role="status"></span>
          </div>
          <p id="control-guidance">Choose a sign to override Auto. Audio plays once without changing the sign.</p>
          <h4 class="selected-control-heading" id="selected-sign-heading">Signage state</h4>
          <p id="selected-direction-guide"></p>
          <div class="selected-sign-buttons" role="group" aria-labelledby="selected-sign-heading">
            <button type="button" class="btn btn-left selected-sign-button" data-selected-test-command disabled onclick="sendCommand(selectedNodeId, 'LEFT')">
              <svg class="icon" aria-hidden="true"><use href="#i-arrow-left"/></svg>Left
            </button>
            <button type="button" class="btn btn-stop selected-sign-button" data-selected-test-command disabled onclick="sendCommand(selectedNodeId, 'STOP')">
              <svg class="icon" aria-hidden="true"><use href="#i-octagon"/></svg>Stop
            </button>
            <button type="button" class="btn btn-right selected-sign-button" data-selected-test-command disabled onclick="sendCommand(selectedNodeId, 'RIGHT')">
              <svg class="icon" aria-hidden="true"><use href="#i-arrow-right"/></svg>Right
            </button>
          </div>
          <div class="node-controls" role="group" aria-label="Other signage controls">
            <button type="button" class="btn btn-off btn-sm" data-selected-test-command disabled onclick="sendCommand(selectedNodeId, 'OFF')">Off</button>
            <button type="button" class="btn btn-clear btn-sm" id="selected-auto" data-selected-test-command disabled onclick="clearOverride(selectedNodeId)">Auto</button>
            <button type="button" class="btn btn-clear btn-sm" id="resume-override" hidden onclick="resumeOverride(selectedNodeId)">Resume override</button>
          </div>
          <h4 class="selected-control-heading">Play audio on node</h4>
          {% for group, tracks in [('Hallway directions', [1, 2, 6]), ('Stair directions', [4, 5]), ('Stop instruction', [3])] %}
          <div class="selected-audio-group" role="group" aria-label="{{ group }}">
            <h5>{{ group }}</h5>
            <div class="selected-audio-tracks">
              {% for track in tracks %}
              <button type="button" class="btn btn-clear btn-sm" data-selected-test-command disabled
                onclick="playSound(selectedNodeId, {{ track }})" aria-label="Play: {{ sound_tracks[track] }}">
                <svg class="icon" aria-hidden="true"><use href="#i-play"/></svg>{{ sound_tracks[track] }}
              </button>
              {% endfor %}
            </div>
          </div>
          {% endfor %}
        </section>
      </section>
      </div>

      <div class="overview-other-nodes">
        <div class="overview-other-nodes-title">Other nodes</div>
        <div id="node-previews">
          <!-- Populated by JS -->
        </div>
      </div>
    </div>
  </div>

  <!-- TAB: NODES -->
  <div class="tab-panel" id="tab-nodes">
    <div class="screen-heading"><p class="eyebrow">FLEET MONITORING</p><h2>Node Information</h2><p>Inspect node readings and connection status. Device commands are for supervised testing only and may operate physical outputs.</p></div>
    <label class="node-search">Search nodes <input id="node-search" type="search" placeholder="Search node ID, name, or location"></label>
    <details class="broadcast-bar">
      <summary>Broadcast controls</summary>
      <p>Commands can operate connected physical outputs when supervised testing is armed. Reported commands are not physical feedback.</p>
      <span class="broadcast-label">All ready nodes</span>
      <div class="btn-group">
        <button class="btn btn-left"  onclick="broadcastAll('LEFT')"><svg class="icon"><use href="#i-arrow-left"/></svg>Left</button>
        <button class="btn btn-right" onclick="broadcastAll('RIGHT')">Right<svg class="icon"><use href="#i-arrow-right"/></svg></button>
        <button class="btn btn-stop"  onclick="broadcastAll('STOP')"><svg class="icon"><use href="#i-octagon"/></svg>Stop</button>
        <button class="btn btn-off"   onclick="broadcastAll('OFF')"><svg class="icon"><use href="#i-power"/></svg>Off</button>
        <button class="btn btn-clear" onclick="clearAllOverrides()"><svg class="icon"><use href="#i-rotate"/></svg>Auto All</button>
      </div>
    </details>

    <div class="nodes-grid" id="nodes-grid">
      {% for node in nodes %}
      <div class="node-card" id="card-{{ node.id }}" data-node-search="{{ node.id }} {{ node.name }}">
        <div class="node-header">
          <div>
            <div class="node-name">{{ node.name }}</div>
            <div class="node-ip" id="node-ip-{{ node.id }}">{{ node.ip }}:{{ node.port }}</div>
            <div class="node-version" id="firmware-{{ node.id }}">Firmware: --</div>
          </div>
          <div class="node-status">
            <div class="conn-dot" id="dot-{{ node.id }}"></div>
            <span id="conn-label-{{ node.id }}">OFFLINE</span>
          </div>
        </div>
        <div class="sign-display">
          <div class="sign-icon OFF" id="sign-icon-{{ node.id }}"></div>
          <div class="sign-info">
            <div class="sign-label">Last requested sign (not physical feedback)</div>
            <div class="sign-state OFF" id="sign-state-{{ node.id }}">OFF</div>
            <span class="auto-badge" id="mode-badge-{{ node.id }}"><svg class="icon"><use href="#i-rotate"/></svg>Waiting</span>
          </div>
        </div>
        <div class="sensor-grid">
          <div class="sensor-item">
            <div class="sensor-value normal" id="temp-{{ node.id }}">--</div>
            <div class="sensor-unit">°C Temp</div>
          </div>
          <div class="sensor-item">
            <div class="sensor-value normal" id="humidity-{{ node.id }}">--</div>
            <div class="sensor-unit">% Humidity</div>
          </div>
          <div class="sensor-item">
            <div class="sensor-value" id="thermal-{{ node.id }}">--</div>
            <div class="sensor-unit">°C Thermal surface max</div>
          </div>
          <div class="sensor-item">
            <div class="sensor-value normal" id="blocked-{{ node.id }}">--</div>
            <div class="sensor-unit">Blocked</div>
          </div>
        </div>
        <details class="node-test-controls">
        <summary>Signage and audio</summary>
        <p>Commands can operate physical outputs when armed; reported commands do not verify those outputs.</p>
        <div class="node-controls">
          <span class="last-seen" id="test-status-{{ node.id }}">Hardware off</span>
        </div>
        <div class="node-controls">
          <button class="btn btn-left btn-sm"  onclick="sendCommand('{{ node.id }}', 'LEFT')"><svg class="icon"><use href="#i-arrow-left"/></svg>Left</button>
          <button class="btn btn-right btn-sm" onclick="sendCommand('{{ node.id }}', 'RIGHT')">Right<svg class="icon"><use href="#i-arrow-right"/></svg></button>
          <button class="btn btn-stop btn-sm"  onclick="sendCommand('{{ node.id }}', 'STOP')"><svg class="icon"><use href="#i-octagon"/></svg>Stop</button>
          <button class="btn btn-off btn-sm"   onclick="sendCommand('{{ node.id }}', 'OFF')"><svg class="icon"><use href="#i-power"/></svg>Off</button>
          <button class="btn btn-clear btn-sm" onclick="clearOverride('{{ node.id }}')"><svg class="icon"><use href="#i-rotate"/></svg>Auto</button>
          <span class="last-seen" id="lastseen-{{ node.id }}"></span>
        </div>
        <div class="node-controls">
          <span class="last-seen">Play sound:</span>
          {% for track, label in sound_tracks.items() %}
          <button class="btn btn-clear btn-sm" onclick="playSound('{{ node.id }}', {{ track }})">{{ label }}</button>
          {% endfor %}
        </div>
        </details>
      </div>
      {% endfor %}
    </div>

    <div class="log-section">
      <div class="log-header">
        <span style="display:inline-flex;align-items:center;gap:8px;"><svg class="icon"><use href="#i-activity"/></svg>Event Log</span>
        <button class="log-clear" onclick="clearLog()">CLEAR</button>
      </div>
      <div id="log-output"></div>
    </div>
  </div>

  <!-- TAB: CAMERAS -->
  <div class="tab-panel" id="tab-cameras">
    <div class="screen-heading"><p class="eyebrow">VISUAL MONITORING</p><h2>ESP32 Cameras</h2><p>Printed-image matches are experimental test results, not real fire detection or verified emergency events.</p></div>
    <div class="cameras-grid" id="cameras-grid">
      <!-- Populated by JS -->
    </div>
    <div id="no-cameras" style="display:none; padding:48px; text-align:center; color:var(--muted);">
      No cameras registered yet
    </div>
  </div>

  <!-- TAB: THERMAL -->
  <div class="tab-panel" id="tab-thermal">
    <div class="screen-heading"><p class="eyebrow">THERMAL SURFACE MONITORING</p><h2>Thermal Cameras</h2><p>Surface measurements are distinct from ambient air temperature.</p></div>
    <div class="thermal-grid" id="thermal-grid">
      <!-- Populated by JS -->
    </div>
    <div id="no-thermal" style="display:none; padding:48px; text-align:center; color:var(--muted);">
      No nodes with a thermal sensor configured
    </div>
  </div>

  <!-- TAB: SETTINGS -->
  <div class="tab-panel" id="tab-settings">
    <div class="settings-intro">
      <p class="eyebrow">LOCAL PROTOTYPE CONFIGURATION</p>
      <h2>Settings &amp; Configuration</h2>
      <p>Register nodes and cameras. Settings are saved locally on this Raspberry Pi. Discovery does not verify physical outputs.</p>
    </div>
    <section class="settings-card hardware-panel">
      <h3>Hardware control</h3>
      <label for="hardware-mode">Automatic sign routing</label>
      <select id="hardware-mode" disabled>
        <option value="graph">Deterministic live routing</option>
        <option value="demo" disabled hidden>Simulation bench test</option>
        <option value="v5">Verified PPO V5 · supervised test</option>
      </select>
      <p>V5 checks all five actions against the deterministic sign reference. Incomplete heat or passage evidence can leave all signs at STOP. Live routing ignores simulation inputs. Bench tests are separate.</p>
      <a href="/api/hardware-control/v5-log" download>Download V5 test log (JSON)</a>
      <label><input type="checkbox" role="switch" id="hardware-switch" onchange="changeHardware(this)" disabled>
        Enable physical signage and audio</label>
      <p id="hardware-status" role="status"></p>
      <p id="fleet-check"></p>
      <details id="passage-panel">
        <summary>Supervised passage reports</summary>
        <p>Use localhost on the server laptop during hardware tests. Check the entire passage before confirming. Clear expires after {{ passage_ttl }} seconds. Suspected and blocked reports remain until reviewed or hardware is disabled. Thermal checks still apply.</p>
        <label for="passage-edge">Passage</label>
        <select id="passage-edge">
          {% for edge in building_graph.edges %}
          <option value="{{ edge | sort | join('|') }}">{{ edge | join(' ↔ ') | replace('_', ' ') }}</option>
          {% endfor %}
        </select>
        <label for="passage-state">Operator observation</label>
        <select id="passage-state">
          <option value="suspected">Suspected obstruction</option>
          <option value="blocked">Blocked</option>
          <option value="clear">Visually confirmed clear</option>
          <option value="unknown">Withdraw report</option>
        </select>
        <button type="button" class="model-tool-btn" id="passage-submit" disabled>Record observation</button>
        <p id="passage-feedback" role="status"></p>
        <ul id="passage-list"></ul>
      </details>
      <p>Supervised activation only. Switching hardware off requests dark, silent standby on compatible boards. Legacy boards request STOP. Loss of communication during guidance holds STOP. Check the board before rearming.</p>
    </section>
    <section class="discovery-section" aria-label="Device discovery">
    <div class="devices-header">
      <div>
        <div class="devices-title" style="display:inline-flex;align-items:center;gap:8px;"><svg class="icon"><use href="#i-list"/></svg>Devices on Hotspot</div>
        <div class="scan-info" id="last-scan-time">Scanning every 10 seconds</div>
      </div>
      <div style="display:flex;align-items:center;gap:12px;">
        <span class="device-count" id="device-count">0 devices</span>
        <button class="btn btn-scan" onclick="triggerScan()"><svg class="icon"><use href="#i-scan"/></svg>Scan Now</button>
      </div>
    </div>
    <div class="devices-table">
      <div class="devices-table-header">
        <span>IP Address</span>
        <span>MAC Address</span>
        <span>Device Name</span>
        <span>Type</span>
        <span>Status</span>
      </div>
      <div id="devices-list">
        <div class="empty-devices">Scanning for devices...</div>
      </div>
    </div>
    </section>
    <div class="settings-grid">
      <section class="settings-card">
        <h3>Add a node</h3>
        <p class="settings-help">The node ID must match <code>NODE_ID</code> in its ESP32 firmware.</p>
        <form id="add-node-form" class="settings-form">
          <div class="settings-fields">
            <label class="settings-field">
              Node ID
              <input name="id" required maxlength="32" pattern="[A-Za-z0-9_-]{1,32}" placeholder="node_3">
            </label>
            <label class="settings-field">
              Display name
              <input name="name" required maxlength="80" placeholder="Node 13 - Floor 2">
            </label>
          </div>
          <button class="btn btn-clear" type="submit">Add Node</button>
          <div class="settings-status" id="node-add-status" role="status" aria-live="polite"></div>
        </form>
      </section>

      <section class="settings-card">
        <h3>Add a camera</h3>
        <p class="settings-help">The camera ID must match <code>CAMERA_ID</code> in its ESP32-CAM firmware. Leave URL blank for the TCP stream.</p>
        <form id="add-camera-form" class="settings-form">
          <div class="settings-fields">
            <label class="settings-field">
              Camera ID
              <input name="id" required maxlength="32" pattern="[A-Za-z0-9_-]{1,32}" placeholder="cam_2">
            </label>
            <label class="settings-field">
              Display name
              <input name="name" required maxlength="80" placeholder="Camera - Node 12">
            </label>
            <label class="settings-field">
              Monitored node
              <select name="node_id" required>
                {% for node in nodes %}
                <option value="{{ node.id }}">{{ node.name }} ({{ node.id }})</option>
                {% endfor %}
              </select>
            </label>
            <label class="settings-field">
              HTTP snapshot URL (optional)
              <input name="url" type="url" placeholder="http://192.168.1.20/capture">
            </label>
          </div>
          <button class="btn btn-clear" type="submit">Add Camera</button>
          <div class="settings-status" id="camera-add-status" role="status" aria-live="polite"></div>
        </form>
      </section>
      <section class="settings-card threshold-form">
        <h3>Site temperature alerts</h3>
        <p class="threshold-help">
          Set thresholds approved for this site. These classify displayed readings only; they do not choose an evacuation route
          or change the prototype automatic sign rules. They do not trigger alarms or automatic emergency activation. Leave a pair blank until validated.
        </p>
        <form id="threshold-form" class="settings-form">
          <div class="threshold-grid">
            <label class="settings-field">Ambient warning °C
              <input name="ambient_warning_c" type="number" step="0.1" min="-40" max="100"
                     value="{{ alert_thresholds.ambient_warning_c if alert_thresholds.ambient_warning_c is not none else '' }}">
            </label>
            <label class="settings-field">Ambient critical °C
              <input name="ambient_critical_c" type="number" step="0.1" min="-40" max="100"
                     value="{{ alert_thresholds.ambient_critical_c if alert_thresholds.ambient_critical_c is not none else '' }}">
            </label>
            <label class="settings-field">Thermal warning °C
              <input name="thermal_warning_c" type="number" step="0.1" min="-40" max="300"
                     value="{{ alert_thresholds.thermal_warning_c if alert_thresholds.thermal_warning_c is not none else '' }}">
            </label>
            <label class="settings-field">Thermal critical °C
              <input name="thermal_critical_c" type="number" step="0.1" min="-40" max="300"
                     value="{{ alert_thresholds.thermal_critical_c if alert_thresholds.thermal_critical_c is not none else '' }}">
            </label>
          </div>
          <button class="btn btn-clear" type="submit">Save thresholds</button>
          <div class="settings-status" id="threshold-status" role="status" aria-live="polite"></div>
        </form>
      </section>
    </div>
  </div>

  <footer class="dashboard-footer">GaKuna research prototype · Supervised hardware tests only · Device reports do not verify physical outputs</footer>
</div>

<script>
  const socket = io();
  let systemEnabled = {{ system_enabled | tojson }};
  let hardwareEnabled = {{ hardware_enabled | tojson }};
  let hardwareMode = {{ hardware_mode | tojson }};
  let switchingHardware = false;
  const SIGN_ICON_ID = { LEFT: 'i-arrow-left', RIGHT: 'i-arrow-right', STOP: 'i-octagon', CROSS: 'i-octagon', OFF: 'i-power' };
  const svgIcon = (id, cls = 'icon') => `<svg class="${cls}"><use href="#${id}"/></svg>`;
  const escapeHtml = value => String(value).replace(/[&<>"']/g, character => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[character]));
  const MAP_NODE_IDS = ['node_11', 'node_12', 'node_21', 'node_22', 'node_23'];
  let alertThresholds = {{ alert_thresholds | tojson }};
  const overviewNodes = {};
  let overviewRenderPending = false;
  const overviewCameras = [];
  let selectedNodeId = 'node_11';
  let buildingRouteNodeId = null;
  let selectedMedia = 'thermal';
  const BUILDING_GRAPH = {{ building_graph | tojson }};
  const SIGN_PREVIEW_MAP = {{ sign_preview_map | tojson }};
  const PREVIEW_TRACKS = {{ sound_tracks | tojson }};
  const BUILDING_NODE_POSITIONS = Object.fromEntries(
    Object.entries(BUILDING_GRAPH.points).filter(([, point]) => point.sensor)
  );
  const BUILDING_WIDTH = 12;
  const BUILDING_DEPTH = 6.1;
  const buildingView = {
    level: 'both', yaw: -0.72, elevation: 0.62, zoom: 1, panX: 0, panY: 0,
    exploded: false, cutaway: true, showPath: true
  };
  const BUILDING_ROUTE_POINTS = Object.fromEntries(
    Object.entries(BUILDING_GRAPH.points).map(([id, point]) =>
      [id, { ...point, nodeId: point.sensor ? id : undefined }])
  );
  const BUILDING_ROUTE_EDGES = BUILDING_GRAPH.edges.map(([from, to]) => ({
    from, to, kind: BUILDING_ROUTE_POINTS[from].floor === BUILDING_ROUTE_POINTS[to].floor ? 'hallway' : 'stairs'
  }));
  const prototypeSimulation = GakunaSimulation.create(BUILDING_GRAPH, () => {
    renderBuildingModel();
    renderHardwareSwitch();
  }, (node, route) => buildingSignState(node, true, route));
  const liveRouteControl = document.getElementById('building-live-route');
  const heatmapControl = document.getElementById('building-heatmap');
  const prototypeLive = GakunaLive.create(
    BUILDING_GRAPH,
    () => systemEnabled && !prototypeSimulation.enabled() && (liveRouteControl.checked || heatmapControl.checked),
    () => renderBuildingModel()
  );
  function updatePrototypeSource() {
    liveRouteControl.disabled = !systemEnabled || prototypeSimulation.enabled();
    document.getElementById('building-heat-legend').hidden = !heatmapControl.checked;
    prototypeLive.refresh();
  }
  liveRouteControl.addEventListener('change', updatePrototypeSource);
  heatmapControl.addEventListener('change', updatePrototypeSource);
  document.getElementById('simulation-enabled').addEventListener('change', updatePrototypeSource);
  let reportHits = [];
  let buildingNodeHits = [];
  let buildingDrag = null;
  let buildingFaceLayer = null;

  // ── TABS ───────────────────────────────────
  let previewTab = 'overview';

  const simEnabled = document.getElementById('simulation-enabled');
  const simStart = document.getElementById('sim-start');
  const simBanner = document.getElementById('sim-banner');
  const simPng = document.getElementById('sim-png');
  let savedView;
  simStart.onchange = () => {
    buildingRouteNodeId = simStart.value || null;
    renderBuildingModel();
  };

  function captureAngle() {
    Object.assign(buildingView, {yaw: Math.PI - 0.10, elevation: 0.34, zoom: 1,
      panX:0, panY:0, exploded:true, cutaway:true, showPath:true});
    for (const key of ['explode','cutaway','path']) document.getElementById('building-model-'+key).checked = true;
    setBuildingLevel('both',document.querySelector('.model-level-btn'));
  }

  function simulationCaption() {
    const data = prototypeSimulation.result();
    const model = prototypeSimulation.model();
    const independent = ['PPO V1','PPO V2'].includes(model);
    const preset = document.getElementById('sim-quick');
    const scenario = prototypeSimulation.replaying() ? 'Replay' : preset.selectedOptions[0].textContent;
    const heading = [scenario, model, data?.ambient ? 'PROVISIONAL DHT22' : '',
      data?.decisionPhase || '',
      model==='PPO V6.1' ? 'SIMULATION ONLY' : '',
      (model.includes('raw') || model==='PPO V5' || model==='PPO V6.1') && data?.rejected ? 'REJECTED' : '', independent ? 'Independent starts' : '', data?.fallback ? 'REFERENCE FALLBACK' : '',
      buildingRouteNodeId ? 'Node '+buildingRouteNodeId.slice(-2) : 'All starts'].filter(Boolean).join(' | ');
    return [heading, Object.entries(data?.routes || {}).map(([id,r]) => {
      const state = r.action || buildingSignState(id,true,r) || 'withheld';
      return id.slice(-2)+' '+state+' ('+(r.outcome || r.status)+(r.outcome==='exit' && r.uncertain_edges ? ', uncertain' : '')+')';
    }).join('   ')];
  }

  function saveSimulationImage() {
    if (previewTab !== 'simulation' || !prototypeSimulation.enabled() || !prototypeSimulation.result()) return;
    const src = document.getElementById('building-model-canvas');
    const out = document.createElement('canvas');
    out.width = Math.max(1400,src.width);
    out.height = Math.round(src.height*out.width/src.width)+132;
    const ctx = out.getContext('2d');
    ctx.fillStyle='#101924';ctx.fillRect(0,0,out.width,out.height);
    ctx.drawImage(src,0,84,out.width,out.height-132);
    const [heading,states] = simulationCaption();
    ctx.fillStyle='#9cdff6';ctx.font='bold 20px sans-serif';
    ctx.fillText('GaKuna  /  SIMULATION ONLY  /  '+heading,24,32,out.width-48);
    ctx.fillStyle='#ffffff';ctx.fillText(states,24,67,out.width-48);
    ctx.font='18px sans-serif';
    ctx.fillText(document.getElementById('building-path-status').textContent,24,out.height-18,out.width-48);
    const link = document.createElement('a');
    link.download='GaKuna-'+prototypeSimulation.model().replaceAll(' ','-')+'-'+(buildingRouteNodeId || 'all')+'-'+Date.now()+'.png';
    link.href=out.toDataURL();link.click();
  }

  function switchTab(name, btn) {
    if (previewTab === name && name==='simulation') return;
    if (previewTab !== name && (name==='simulation' || previewTab==='simulation')) {
      const entering = name==='simulation';
      if (!entering && prototypeSimulation.locked()) {
        simBanner.textContent='Finish recording or exit replay before leaving Simulation.';
        simBanner.scrollIntoView();return;
      }
      if (entering) {
        savedView={...buildingView, start:buildingRouteNodeId};
        buildingRouteNodeId=simStart.value || null;
      } else {
        if (simEnabled.checked) simEnabled.click();
        document.getElementById('shared-model').hidden=false;
        const {start,...view}=savedView;
        Object.assign(buildingView,view);
        buildingRouteNodeId=start;
        for (const [key,value] of Object.entries({explode:view.exploded,cutaway:view.cutaway,path:view.showPath}))
          document.getElementById('building-model-'+key).checked=value;
        setBuildingLevel(view.level,Array.from(document.querySelectorAll('.model-level-btn'))[['both','1','2'].indexOf(view.level)]);
      }
      document.getElementById(entering?'sim-model':'overview-model').append(document.getElementById('shared-model'));
    }
    // Hidden MJPEG streams can exhaust the browser's per-host connections.
    if (previewTab !== name) {
      previewTab = name;
      stopOverviewStreams();
      document.querySelectorAll('.thermal-feed, .camera-feed').forEach(image => {
        image.removeAttribute('src');
        delete image.dataset.started;
      });
      if (name === 'cameras') overviewCameras.forEach(refreshCameraPreview);
      if (name === 'thermal') Object.values(overviewNodes).forEach(updateThermalCard);
      if (name === 'overview') renderSelectedMedia();
    }
    document.querySelectorAll('.tab-panel').forEach(p => p.classList.remove('active'));
    document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
    document.getElementById('tab-' + name).classList.add('active');
    btn.classList.add('active');
    document.getElementById('primary-navigation').classList.remove('open');
    document.getElementById('mobile-menu').setAttribute('aria-expanded', 'false');
    if (name !== 'overview') setImmersive(false);
    if (name==='simulation') {
      if (!simEnabled.checked && !simEnabled.disabled) simEnabled.click();
      captureAngle();
    }
    if (name === 'overview') window.requestAnimationFrame(renderBuildingModel);
  }

  function setImmersive(enabled) {
    document.body.classList.toggle('immersive', enabled);
    const button = document.getElementById('immersive-toggle');
    button.textContent = enabled ? 'Exit full screen' : 'Full screen';
    button.setAttribute('aria-pressed', String(enabled));
    window.requestAnimationFrame(renderBuildingModel);
  }
  document.getElementById('immersive-toggle').addEventListener('click', () =>
    setImmersive(!document.body.classList.contains('immersive')));
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && document.body.classList.contains('immersive')) setImmersive(false);
  });
  document.getElementById('mobile-menu').addEventListener('click', event => {
    const open = document.getElementById('primary-navigation').classList.toggle('open');
    event.currentTarget.setAttribute('aria-expanded', String(open));
  });
  document.getElementById('theme-toggle').addEventListener('click', event => {
    const light = document.body.classList.toggle('theme-light');
    event.currentTarget.textContent = light ? 'Dark theme' : 'Light theme';
    event.currentTarget.setAttribute('aria-pressed', String(light));
  });
  document.getElementById('node-search').addEventListener('input', event => {
    const query = event.currentTarget.value.trim().toLowerCase();
    document.querySelectorAll('[data-node-search]').forEach(card => {
      card.hidden = !card.dataset.nodeSearch.toLowerCase().includes(query);
    });
  });
  function updateDashboardClock() {
    const clock = document.getElementById('dashboard-clock');
    const now = new Date();
    clock.dateTime = now.toISOString();
    clock.textContent = now.toLocaleTimeString();
  }
  updateDashboardClock();
  window.setInterval(updateDashboardClock, 1000);

  function selectFloor(floor, button) {
    document.querySelectorAll('.floor-switch').forEach(item => item.classList.remove('active'));
    document.querySelectorAll('.floor-plan').forEach(item => item.classList.remove('active'));
    button.classList.add('active');
    document.getElementById(`floor-plan-${floor}`).classList.add('active');
  }

  function setBuildingLevel(level, button) {
    buildingView.level = level;
    document.querySelectorAll('.model-level-btn').forEach(item => {
      item.classList.toggle('active', item === button);
      item.setAttribute('aria-pressed', item === button ? 'true' : 'false');
    });
    renderBuildingModel();
  }

  function resetBuildingView() {
    buildingView.yaw = -0.72;
    buildingView.elevation = 0.62;
    buildingView.zoom = 1;
    buildingView.panX = 0;
    buildingView.panY = 0;
    renderBuildingModel();
  }

  function zoomBuildingModel(factor) {
    buildingView.zoom = Math.max(0.65, Math.min(2.5, buildingView.zoom * factor));
    renderBuildingModel();
  }

  function initializeBuildingModel() {
    const canvas = document.getElementById('building-model-canvas');
    if (!canvas) return;

    canvas.addEventListener('pointerdown', event => {
      if (event.button !== 0 && event.button !== 1 && event.button !== 2) return;
      buildingDrag = {
        pointerId: event.pointerId,
        x: event.clientX,
        y: event.clientY,
        moved: false,
        pan: event.shiftKey || event.button !== 0
      };
      canvas.setPointerCapture(event.pointerId);
      event.preventDefault();
    });
    canvas.addEventListener('pointermove', event => {
      if (!buildingDrag || buildingDrag.pointerId !== event.pointerId) {
        const hit = nearestBuildingNode(event.offsetX, event.offsetY);
        canvas.style.cursor = hit ? 'pointer' : 'grab';
        return;
      }
      const dx = event.clientX - buildingDrag.x;
      const dy = event.clientY - buildingDrag.y;
      if (Math.abs(dx) + Math.abs(dy) > 2) buildingDrag.moved = true;
      if (buildingDrag.pan) {
        buildingView.panX -= dx;
        buildingView.panY -= dy;
      } else {
        buildingView.yaw -= dx * 0.008;
        buildingView.elevation = Math.max(0.2, Math.min(1.05, buildingView.elevation + dy * 0.006));
      }
      buildingDrag.x = event.clientX;
      buildingDrag.y = event.clientY;
      canvas.classList.add('dragging');
      renderBuildingModel();
    });
    canvas.addEventListener('pointerup', event => {
      if (!buildingDrag || buildingDrag.pointerId !== event.pointerId) return;
      const moved = buildingDrag.moved;
      buildingDrag = null;
      canvas.classList.remove('dragging');
      if (!moved) {
        const bounds = canvas.getBoundingClientRect();
        if (prototypeSimulation.reporting()) {
          const target = reportHits.find(p => Math.hypot(p.x - event.clientX + bounds.left,
            p.y - event.clientY + bounds.top) <= 13);
          if (target) {
            document.getElementById('report-list').open = true;
            const field = document.querySelectorAll('[data-sim-segment]')[target.index];
            field.focus();
            field.scrollIntoView({block: 'center'});
          }
          return;
        }
        const hit = nearestBuildingNode(event.clientX - bounds.left, event.clientY - bounds.top);
        if (hit) selectOverviewNode(hit);
        else showAllBuildingPaths();
      }
    });
    canvas.addEventListener('pointercancel', () => {
      buildingDrag = null;
      canvas.classList.remove('dragging');
    });
    canvas.addEventListener('wheel', event => {
      event.preventDefault();
      buildingView.zoom = Math.max(0.65, Math.min(2.5, buildingView.zoom * Math.exp(-event.deltaY * 0.001)));
      renderBuildingModel();
    }, { passive: false });
    canvas.addEventListener('contextmenu', event => event.preventDefault());
    document.querySelectorAll('.model-node-pick').forEach(button => {
      button.addEventListener('click', () => selectOverviewNode(button.dataset.modelNodeId));
    });
    document.getElementById('building-model-explode').addEventListener('change', event => {
      buildingView.exploded = event.target.checked;
      renderBuildingModel();
    });
    document.getElementById('building-model-cutaway').addEventListener('change', event => {
      buildingView.cutaway = event.target.checked;
      renderBuildingModel();
    });
    document.getElementById('building-all-paths').addEventListener('click', showAllBuildingPaths);
    document.getElementById('building-model-path').addEventListener('change', event => {
      buildingView.showPath = event.target.checked;
      renderBuildingModel();
    });
    window.addEventListener('resize', renderBuildingModel);
    renderBuildingModel();
  }

  function nearestBuildingNode(x, y) {
    let nearest = null;
    let nearestDistance = 25;
    buildingNodeHits.forEach(hit => {
      const distance = Math.hypot(hit.x - x, hit.y - y);
      if (distance < nearestDistance) {
        nearest = hit.id;
        nearestDistance = distance;
      }
    });
    return nearest;
  }

  function visibleBuildingFloors() {
    return buildingView.level === 'both' ? [1, 2] : [Number(buildingView.level)];
  }

  function shortestBuildingRoute(startId) {
    const pointIds = Object.keys(BUILDING_ROUTE_POINTS);
    const distance = {};
    const previous = {};
    const previousEdge = {};
    const unvisited = new Set(pointIds);
    pointIds.forEach(id => { distance[id] = Infinity; });
    distance[startId] = 0;

    while (unvisited.size) {
      let current = null;
      unvisited.forEach(id => {
        if (current === null || distance[id] < distance[current]) current = id;
      });
      if (current === null || !Number.isFinite(distance[current])) break;
      unvisited.delete(current);
      if (current === 'floor1_exit') break;

      BUILDING_ROUTE_EDGES.forEach(edge => {
        const next = edge.from === current ? edge.to :
          edge.to === current ? edge.from : null;
        if (!next || !unvisited.has(next)) return;
        const fromPoint = BUILDING_ROUTE_POINTS[current];
        const toPoint = BUILDING_ROUTE_POINTS[next];
        const fromHeight = fromPoint.floor === 1 ? 0 : 2.65;
        const toHeight = toPoint.floor === 1 ? 0 : 2.65;
        const cost = Math.hypot(
          toPoint.x - fromPoint.x,
          toPoint.y - fromPoint.y,
          toHeight - fromHeight
        );
        if (distance[current] + cost < distance[next]) {
          distance[next] = distance[current] + cost;
          previous[next] = current;
          previousEdge[next] = edge.kind;
        }
      });
    }

    if (!Number.isFinite(distance.floor1_exit)) return [];
    const routeIds = [];
    for (let cursor = 'floor1_exit'; cursor; cursor = previous[cursor]) {
      routeIds.unshift(cursor);
      if (cursor === startId) break;
    }
    if (routeIds[0] !== startId) return [];
    return routeIds.map((id, index) => ({
      id,
      ...BUILDING_ROUTE_POINTS[id],
      edgeFromPrevious: index ? previousEdge[id] : null
    }));
  }

  function buildingRouteStatus(route) {
    const unknownNodes = [];
    const blockedNodes = [];
    route.forEach(point => {
      if (!point.nodeId) return;
      const node = overviewNodes[point.nodeId];
      const freshness = nodeFreshness(node);
      if (freshness !== 'online') {
        unknownNodes.push(point.nodeId);
        return;
      }
      const cameraBlocked = overviewCameras.some(camera =>
        camera.node_id === point.nodeId && cameraFreshness(camera) === 'online' && camera.blocked
      );
      if (node.blocked || cameraBlocked) blockedNodes.push(point.nodeId);
    });
    if (blockedNodes.length) {
      return {
        kind: 'blocked',
        message: `Blockage reported at ${blockedNodes.join(', ')}; route status unknown. No auto-reroute.`
      };
    }
    if (unknownNodes.length) {
      return {
        kind: 'unknown',
        message: `Sensor status unknown at ${unknownNodes.join(', ')}; dashed path is schematic only.`
      };
    }
    return {
      kind: 'clear',
      message: 'No blockage reported by path nodes; route is still not verified.'
    };
  }

  function drawBuildingRouteSegment(context, start, end, layout, color, dashed) {
    const first = projectBuildingPoint(start.x, start.y, start.z, layout);
    const last = projectBuildingPoint(end.x, end.y, end.z, layout);
    context.save();
    context.lineCap = 'round';
    context.lineJoin = 'round';
    context.setLineDash(dashed ? [6, 5] : []);
    context.beginPath();
    context.moveTo(first.x, first.y);
    context.lineTo(last.x, last.y);
    context.strokeStyle = '#081018';
    context.lineWidth = 9;
    context.stroke();
    context.strokeStyle = color;
    context.lineWidth = 4;
    context.stroke();
    context.restore();
    return { first, last };
  }

  function drawBuildingChevron(context, first, last, color) {
    const x = first.x + (last.x - first.x) * 0.62;
    const y = first.y + (last.y - first.y) * 0.62;
    const angle = Math.atan2(last.y - first.y, last.x - first.x);
    const wing = 7;
    context.beginPath();
    context.moveTo(x - Math.cos(angle - 0.65) * wing, y - Math.sin(angle - 0.65) * wing);
    context.lineTo(x, y);
    context.lineTo(x - Math.cos(angle + 0.65) * wing, y - Math.sin(angle + 0.65) * wing);
    context.strokeStyle = color;
    context.lineWidth = 2.5;
    context.stroke();
  }

  function drawBuildingStairBadge(context, point, direction, color) {
    const center = projectBuildingPoint(point.x, point.y, point.z, point.layout);
    if (prototypeSimulation.enabled()) center.y -= 27;
    const text = `${direction} · STAIRS`;
    context.save();
    context.font = '700 9px "Rethink Sans", sans-serif';
    context.textAlign = 'center';
    context.textBaseline = 'middle';
    const width = context.measureText(text).width + 12;
    context.fillStyle = 'rgba(8,12,16,0.94)';
    context.fillRect(center.x - width / 2, center.y - 9, width, 18);
    context.strokeStyle = color;
    context.lineWidth = 1;
    context.strokeRect(center.x - width / 2, center.y - 9, width, 18);
    context.fillStyle = color;
    context.fillText(text, center.x, center.y);
    context.restore();
  }

  function buildingSignFacing(position) {
    const hallDirection = Math.sign(BUILDING_WIDTH / 2 - position.x);
    const stairAngle = 30 * Math.PI / 180;
    return {
      x: hallDirection * Math.cos(stairAngle),
      y: hallDirection ? -Math.sin(stairAngle) : -1
    };
  }

  function buildingSignState(id, simulation, route) {
    if (simulation) {
      if (route?.action) return route.action === 'DOWN' ? 'CROSS' : route.action;
      if (route?.status === 'no_route') return 'STOP';
      if (route?.status === 'provisional') return null;
      return SIGN_PREVIEW_MAP[id]?.[route?.points[1]]?.arrow || null;
    }
    const node = overviewNodes[id];
    return nodeFreshness(node) === 'online' ? node.reported_sign : null;
  }

  function drawBuildingNodeSign(context, position, state, provisional, layout) {
    const { x: frontX, y: frontY } = buildingSignFacing(position);
    const rightX = frontY;
    const rightY = -frontX;
    const floor = buildingFloorBase(position.floor);
    const centerZ = floor + 0.87;
    const halfWidth = prototypeSimulation.enabled() ? 1.04 : 0.76;
    const halfHeight = prototypeSimulation.enabled() ? 0.29 : 0.22;
    const halfDepth = 0.08;
    const project = (across, depth, up) => projectBuildingPoint(
      position.x + across * rightX + depth * frontX,
      position.y + across * rightY + depth * frontY,
      centerZ + up, layout
    );
    const frontVisible = frontX * layout.sinYaw + frontY * layout.cosYaw > 0.01;
    const visibleSide = Math.sign(rightX * layout.sinYaw + rightY * layout.cosYaw);
    const face = (corners, color) => {
      const points = corners.map(([across, depth, up]) => project(across, depth, up));
      context.beginPath();
      context.moveTo(points[0].x, points[0].y);
      points.slice(1).forEach(point => context.lineTo(point.x, point.y));
      context.closePath();
      context.fillStyle = color;
      context.fill();
      context.stroke();
    };
    const w = halfWidth, h = halfHeight, d = halfDepth;
    context.save();
    const mount = project(0, 0, floor + 0.48 - centerZ);
    const base = project(0, 0, -h);
    context.beginPath();
    context.moveTo(mount.x, mount.y);
    context.lineTo(base.x, base.y);
    context.lineWidth = 3;
    context.strokeStyle = '#566579';
    context.stroke();
    context.lineWidth = 1;
    context.strokeStyle = '#78899a';
    face([[-w, -d, h], [w, -d, h], [w, d, h], [-w, d, h]], '#566579');
    if (visibleSide) {
      const side = visibleSide * w;
      face([[side, -d, -h], [side, d, -h], [side, d, h], [side, -d, h]], '#263442');
    }
    if (!frontVisible) {
      face([[-w, -d, -h], [w, -d, -h], [w, -d, h], [-w, -d, h]], '#344354');
      context.restore();
      return;
    }

    const origin = project(0, d, 0);
    const right = project(w, d, 0);
    const bottom = project(0, d, -h);
    context.transform((right.x - origin.x) / 31, (right.y - origin.y) / 31,
      (bottom.x - origin.x) / 9, (bottom.y - origin.y) / 9, origin.x, origin.y);
    context.fillStyle = '#101923';
    context.fillRect(-31, -9, 62, 18);
    context.strokeStyle = '#78899a';
    context.lineWidth = 1;
    context.strokeRect(-31, -9, 62, 18);
    context.textAlign = 'center';
    context.textBaseline = 'middle';
    const center = state === 'CROSS' ? ['CROSS', '✕'] : ['STOP', 'STOP'];
    [['LEFT', '←'], center, ['RIGHT', '→']].forEach(([mode, symbol], index) => {
      const x = (index - 1) * 20;
      const active = state === mode;
      context.fillStyle = active
        ? (index === 1 ? '#a62936' : provisional ? '#8a610b' : '#176746')
        : '#1c2733';
      context.fillRect(x - 9, -7, 18, 14);
      context.fillStyle = active ? '#fff' : '#8290a0';
      context.font = `700 ${mode === 'STOP' ? 6 : 13}px "Rethink Sans", sans-serif`;
      context.fillText(symbol, x, 0);
    });
    context.restore();
  }

  function renderBuildingPath(context, layout, floors) {
    const status = document.getElementById('building-path-status');
    if (!buildingView.showPath) {
      status.textContent = 'Path overlay hidden. Schematic routes are not verified guidance.';
      return;
    }
    const simulation = prototypeSimulation.enabled();
    const live = liveRouteControl.checked;
    const result = simulation ? prototypeSimulation.result() : live ? prototypeLive.result() : null;
    const source = simulation ? prototypeSimulation.model()
      : live ? 'LIVE PROTOTYPE' : 'SCHEMATIC';
    if ((simulation || live) && !result) {
      status.textContent = `${source} · ${simulation ? prototypeSimulation.messageForMap() : prototypeLive.message()}`;
      return;
    }

    const ids = buildingRouteNodeId ? [buildingRouteNodeId] : Object.keys(BUILDING_NODE_POSITIONS);
    const segments = new Map();
    const severity = { clear: 0, unknown: 1, blocked: 2 };
    let routesShown = 0;
    let selectedMessage = '';
    ids.forEach(id => {
      const computed = result?.routes[id];
      const route = result ? (computed?.points || []).map(pointId => ({
        id: pointId, ...BUILDING_ROUTE_POINTS[pointId]
      })) : shortestBuildingRoute(id);
      if (!route.length) return;
      if (!computed?.outcome || computed.outcome === 'exit' || computed.outcome === 'unverified') routesShown++;
      const routeState = result
        ? { kind: computed.status === 'prototype' ? 'clear' : 'unknown',
            message: `${computed.uncertain_edges} uncertain segments` }
        : buildingRouteStatus(route);
      const outcome = computed?.outcome === 'stop' && route.length > 1
        ? 'STOP after '+(route.length-1)+' moves (incomplete trace)' : computed?.outcome;
      selectedMessage = [outcome,routeState.message].filter(Boolean).join(' | ');
      for (let index = 1; index < route.length; index++) {
        const from = route[index - 1];
        const to = route[index];
        const key = [from.id, to.id].sort().join('|');
        const kind = result && !buildingRouteNodeId && !computed.outcome
          ? (result.edges[key].uncertain ? 'unknown' : 'clear') : routeState.kind;
        const existing = segments.get(key);
        if (!existing || severity[kind] > severity[existing.kind]) {
          segments.set(key, { from, to, kind });
        }
      }
    });
    const summary = buildingRouteNodeId
      ? (selectedMessage || 'No route for the selected node')
      : `All nodes · ${routesShown}/${ids.length} paths`;
    status.textContent = `${source} · ${summary} · Prototype paths, not verified guidance.`;

    context.save();
    for (const { from, to, kind } of segments.values()) {
      const color = kind === 'blocked' ? '#f85149' : kind === 'unknown' ? '#d29922' : '#4c8dff';
      const dashed = kind !== 'clear';
      const stairs = from.floor !== to.floor;
      const fromVisible = floors.includes(from.floor);
      const toVisible = floors.includes(to.floor);
      const fromPoint = {
        x: from.x, y: from.y, z: buildingFloorBase(from.floor) + 0.14
      };
      const toPoint = {
        x: to.x, y: to.y, z: buildingFloorBase(to.floor) + 0.14
      };

      if (fromVisible && toVisible) {
        const line = drawBuildingRouteSegment(
          context, fromPoint, toPoint, layout, color, dashed
        );
        if (stairs) {
          const direction = from.floor > to.floor ? 'DOWN' : 'UP';
          drawBuildingStairBadge(context, {
            x: from.x,
            y: from.y,
            z: (fromPoint.z + toPoint.z) / 2,
            layout
          }, direction, color);
          if (!dashed) drawBuildingChevron(context, line.first, line.last, color);
        } else if (!dashed) {
          drawBuildingChevron(context, line.first, line.last, color);
        }
      } else if (stairs && (fromVisible || toVisible)) {
        const visible = fromVisible ? fromPoint : toPoint;
        const visibleFloor = fromVisible ? from.floor : to.floor;
        const stub = {
          x: visible.x,
          y: visible.y,
          z: visible.z + (visibleFloor === 1 ? 0.72 : -0.72)
        };
        drawBuildingRouteSegment(context, visible, stub, layout, color, true);
        drawBuildingStairBadge(context, {
          x: visible.x,
          y: visible.y,
          z: (visible.z + stub.z) / 2,
          layout
        }, `TO F${visibleFloor === 1 ? 2 : 1}`, color);
      }
    }
    context.restore();
  }

  function activeRouteEstimate() {
    return prototypeSimulation.enabled() ? prototypeSimulation.result() :
      liveRouteControl.checked ? prototypeLive.result() : null;
  }

  function renderRouteBlockages(context, layout, floors) {
    const result = activeRouteEstimate();
    if (!result) return;
    BUILDING_ROUTE_EDGES.forEach(edge => {
      const edgeId = [edge.from, edge.to].sort().join('|');
      if (result.edges[edgeId].state !== 'blocked') return;
      const first = BUILDING_ROUTE_POINTS[edge.from];
      const second = BUILDING_ROUTE_POINTS[edge.to];
      if (!floors.includes(first.floor) || !floors.includes(second.floor)) return;
      const start = { ...first, z: buildingFloorBase(first.floor) + 0.18 };
      const end = { ...second, z: buildingFloorBase(second.floor) + 0.18 };
      const line = drawBuildingRouteSegment(context, start, end, layout, '#f85149', true);
      if (result.camera_simulation || result.live_markers) return;
      const x = (line.first.x + line.last.x) / 2;
      const y = (line.first.y + line.last.y) / 2;
      context.save();
      context.font = '700 10px "Rethink Sans", sans-serif';
      context.textAlign = 'center';
      context.fillStyle = '#ffb2ac';
      context.shadowColor = '#080c10';
      context.shadowBlur = 4;
      context.fillText('SIM BLOCKED', x, y - 6);
      context.restore();
    });
  }

  function buildingFloorBase(floor) {
    if (floor === 1) return 0;
    return buildingView.exploded ? 4.6 : 2.65;
  }

  function buildingPalette(kind) {
    const palettes = {
      slab: { top: '#2c3745', x: '#1b2530', y: '#222d3a', stroke: '#526174' },
      wall: { top: '#7f8da0', x: '#435163', y: '#59697d', stroke: '#9aa7b7' },
      room: { top: '#63373d', x: '#3e292f', y: '#512f36', stroke: '#b55b64' },
      stair: { top: '#735b35', x: '#43371f', y: '#5d492b', stroke: '#c69a50' },
      exit: { top: '#286b47', x: '#17452f', y: '#20573a', stroke: '#54c989' },
      node: { top: '#4c8dff', x: '#274b87', y: '#3669b0', stroke: '#a5c5ff' },
      stale: { top: '#d29922', x: '#785315', y: '#9a6c1b', stroke: '#f0c45b' },
      blocked: { top: '#f85149', x: '#852c2a', y: '#b33b37', stroke: '#ff9b94' },
      'test-fire': { top: '#ffa657', x: '#9a4f20', y: '#c76b2c', stroke: '#ffd0a1' },
      offline: { top: '#7b8795', x: '#434d58', y: '#5d6876', stroke: '#a3adba' }
    };
    return palettes[kind];
  }

  function addBuildingPrism(boxes, x1, x2, y1, y2, z1, z2, kind) {
    boxes.push({ x1, x2, y1, y2, z1, z2, kind, colors: buildingPalette(kind) });
  }

  function addCameraMarkers(boxes, labels, floors) {
    const result = activeRouteEstimate();
    const observations = result?.camera_simulation || result?.live_markers;
    if (!observations) return;
    const source = result.live_markers ? 'PRINTED' : 'SIM';
    const fireSegments = new Set(observations.markers
      .filter(marker => marker.class === 'FIRE').map(marker => marker.segment));
    BUILDING_ROUTE_EDGES.forEach(edge => {
      const edgeId = [edge.from, edge.to].sort().join('|');
      const blocked = result.edges[edgeId].state === 'blocked';
      const fire = fireSegments.has(edgeId);
      if (!blocked && !fire) return;
      const first = BUILDING_ROUTE_POINTS[edge.from];
      const second = BUILDING_ROUTE_POINTS[edge.to];
      const positions = first.floor === second.floor
        ? [{ floor: first.floor, x: (first.x + second.x) / 2, y: (first.y + second.y) / 2 }]
        : [first, second];
      positions.filter(point => floors.includes(point.floor)).forEach(point => {
        const base = buildingFloorBase(point.floor);
        const kind = blocked ? 'blocked' : 'test-fire';
        addBuildingPrism(boxes, point.x - 0.17, point.x + 0.17,
          point.y - 0.17, point.y + 0.17, base + 0.1, base + 0.5, kind);
        boxes[boxes.length - 1].floor = point.floor;
        labels.push({
          text: source + (blocked && fire ? ' BLOCKAGE + FIRE IMAGE' :
            blocked ? ' BLOCKAGE' : ' FIRE IMAGE'),
          x: point.x, y: point.y, z: base + 0.68,
          color: blocked ? '#ffb2ac' : '#ffd0a1'
        });
      });
    });
  }

  function addBuildingArea(boxes, labels, x1, x2, y1, y2, base, kind, label, stairAxis) {
    const colors = buildingPalette(kind);
    addBuildingPrism(boxes, x1 + 0.04, x2 - 0.04, y1 + 0.04, y2 - 0.04,
      base + 0.02, base + 0.08, kind);
    const wallHeight = kind === 'room' ? 0.46 : 0.36;
    const thickness = 0.1;
    addBuildingPrism(boxes, x1, x2, y1, y1 + thickness, base + 0.04, base + wallHeight, kind);
    addBuildingPrism(boxes, x1, x2, y2 - thickness, y2, base + 0.04, base + wallHeight, kind);
    addBuildingPrism(boxes, x1, x1 + thickness, y1, y2, base + 0.04, base + wallHeight, kind);
    addBuildingPrism(boxes, x2 - thickness, x2, y1, y2, base + 0.04, base + wallHeight, kind);

    if (kind === 'stair') {
      const steps = 5;
      if (stairAxis === 'y') {
        const run = (y2 - y1 - 0.3) / steps;
        for (let index = 0; index < steps; index++) {
          addBuildingPrism(boxes, x1 + 0.16, x2 - 0.16,
            y1 + 0.15 + index * run, y1 + 0.15 + (index + 1) * run,
            base + 0.08, base + 0.12 + (index + 1) * 0.055, 'stair');
        }
      } else {
        const run = (x2 - x1 - 0.3) / steps;
        for (let index = 0; index < steps; index++) {
          addBuildingPrism(boxes,
            x1 + 0.15 + index * run, x1 + 0.15 + (index + 1) * run,
            y1 + 0.16, y2 - 0.16, base + 0.08,
            base + 0.12 + (index + 1) * 0.055, 'stair');
        }
      }
    }

    labels.push({
      text: label,
      x: (x1 + x2) / 2,
      y: (y1 + y2) / 2,
      z: base + wallHeight + 0.08,
      color: colors.stroke
    });
  }

  function createBuildingLevel(floor, boxes, labels) {
    const boxStart = boxes.length;
    const base = buildingFloorBase(floor);
    const depth = BUILDING_DEPTH;
    addBuildingPrism(boxes, 0, BUILDING_WIDTH, 0, depth, base - 0.2, base, 'slab');
    addBuildingArea(boxes, labels, 1.25, 4.95, 0.28, 3.2, base, 'room', 'ROOM · LEFT');
    addBuildingArea(boxes, labels, 7.05, 10.75, 0.28, 3.2, base, 'room', 'ROOM · RIGHT');
    addBuildingArea(boxes, labels, 0.2, 1.05, 0.28, 3.2, base, 'stair', 'STAIRS · LEFT', 'y');
    addBuildingArea(boxes, labels, 10.95, 11.8, 0.28, 3.2, base, 'stair', 'STAIRS · RIGHT', 'y');
    addBuildingArea(boxes, labels, 5.4, 6.6, 0.28, 1.35, base, 'stair', 'STAIRS · MID', 'x');
    labels.push({ text: 'CORRIDOR', x: 6, y: 4.1, z: base + 0.08, color: '#9aa7b7' });

    const wallBase = base + 0.04;
    const wallTop = base + 0.58;
    addBuildingPrism(boxes, 0, BUILDING_WIDTH, -0.12, 0, wallBase, wallTop, 'wall');
    addBuildingPrism(boxes, -0.12, 0, 0, depth, wallBase, wallTop, 'wall');
    addBuildingPrism(boxes, BUILDING_WIDTH, BUILDING_WIDTH + 0.12, 0, depth, wallBase, wallTop, 'wall');
    if (floor === 1) {
      addBuildingPrism(boxes, 0, 5.32, depth, depth + 0.12, wallBase, wallTop, 'wall');
      addBuildingPrism(boxes, 6.68, BUILDING_WIDTH, depth, depth + 0.12, wallBase, wallTop, 'wall');
      addBuildingPrism(boxes, 5.52, 6.48, depth + 0.2, depth + 0.62,
        base, base + 0.1, 'exit');
      labels.push({ text: 'EXIT', x: 6, y: depth + 0.88, z: base + 0.22, color: '#70dfa1' });
    } else {
      addBuildingPrism(boxes, 0, BUILDING_WIDTH, depth, depth + 0.12, wallBase, wallTop, 'wall');
    }

    Object.entries(BUILDING_NODE_POSITIONS).forEach(([id, position]) => {
      if (position.floor !== floor) return;
      const node = overviewNodes[id];
      const freshness = prototypeSimulation.enabled() ? 'simulation' : nodeFreshness(node);
      const cameraBlocked = overviewCameras.some(camera =>
        camera.node_id === id && cameraFreshness(camera) === 'online' && camera.blocked
      );
      const blocked = freshness === 'online' && ((node && node.blocked) || cameraBlocked);
      const kind = freshness === 'simulation' ? 'node' : blocked ? 'blocked' :
        freshness === 'online' ? 'node' :
        freshness === 'stale' ? 'stale' : 'offline';
      const labelX = position.x < BUILDING_WIDTH / 2 ? position.x + 1.1 :
        position.x > BUILDING_WIDTH / 2 ? position.x - 1.1 : position.x;
      addBuildingPrism(boxes, position.x - 0.17, position.x + 0.17,
        position.y - 0.17, position.y + 0.17, base + 0.08, base + 0.48, kind);
      labels.push({
        text: prototypeSimulation.enabled() ? 'Node '+id.slice(-2) : `Node ${id.slice(-2)} · ${blocked ? 'BLOCKED' : freshness.toUpperCase()}`,
        x: labelX,
        y: position.y,
        z: base + 0.64,
        color: blocked ? '#ff9b94' : freshness === 'online' ? '#b7d1ff' :
          freshness === 'stale' ? '#f0c45b' : '#c1c8d2'
      });
      if (node && freshness === 'online' && node.temperature != null &&
          Number.isFinite(Number(node.temperature))) {
        labels.push({
          text: `${Number(node.temperature).toFixed(1)} °C`,
          x: labelX,
          y: position.y,
          z: base + 0.82,
          color: '#d8e0ea'
        });
      }
    });
    boxes.slice(boxStart).forEach(box => { box.floor = floor; });
  }

  function buildingModelLayout(width, height, floors) {
    const bases = floors.map(buildingFloorBase);
    const minZ = Math.min(...bases) - 0.2;
    const maxZ = Math.max(...bases) + 0.9;
    const cosYaw = Math.cos(buildingView.yaw);
    const sinYaw = Math.sin(buildingView.yaw);
    const sinElevation = Math.sin(buildingView.elevation);
    const cosElevation = Math.cos(buildingView.elevation);
    const projected = [];
    [0, BUILDING_WIDTH].forEach(x => [-0.3, BUILDING_DEPTH + 1.1].forEach(y => {
      [minZ, maxZ].forEach(z => projected.push({
        x: x * cosYaw - y * sinYaw,
        y: (x * sinYaw + y * cosYaw) * sinElevation - z * cosElevation
      }));
    }));
    const minX = Math.min(...projected.map(point => point.x));
    const maxX = Math.max(...projected.map(point => point.x));
    const minY = Math.min(...projected.map(point => point.y));
    const maxY = Math.max(...projected.map(point => point.y));
    const scale = Math.min((width - 72) / (maxX - minX), (height - 72) / (maxY - minY)) *
      buildingView.zoom;
    return {
      scale,
      centerX: width / 2 - (minX + maxX) * scale / 2 + buildingView.panX,
      centerY: height / 2 - (minY + maxY) * scale / 2 + buildingView.panY,
      cosYaw,
      sinYaw,
      sinElevation,
      cosElevation
    };
  }

  function projectBuildingPoint(x, y, z, layout) {
    return {
      x: layout.centerX + (x * layout.cosYaw - y * layout.sinYaw) * layout.scale,
      y: layout.centerY + ((x * layout.sinYaw + y * layout.cosYaw) * layout.sinElevation -
        z * layout.cosElevation) * layout.scale
    };
  }

  function buildingFaceOpacity(floor, floors) {
    if (buildingView.cutaway && floor === 2) return 0.32;
    return floors.length > 1 && floor === Math.max(...floors) ? 0.32 : 1;
  }

  function buildingBoxFaces(box, layout, floors) {
    const points = (coords, color, forceKind) => {
      const projected = coords.map(([x, y, z]) => projectBuildingPoint(x, y, z, layout));
      const depth = coords.reduce((sum, [x, y, z]) =>
        sum + (x * layout.sinYaw + y * layout.cosYaw) * layout.cosElevation +
          z * layout.sinElevation, 0) / coords.length;
      const zCoords = coords.map(c => c[2]);
      return {
        points: projected,
        color,
        depth,
        floor: box.floor,
        kind: forceKind || box.kind,
        z: (Math.min(...zCoords) + Math.max(...zCoords)) / 2,
        stroke: box.colors.stroke,
        opacity: buildingFaceOpacity(box.floor, floors)
      };
    };
    const xSide = layout.sinYaw > 0 ? box.x2 : box.x1;
    const ySide = layout.cosYaw > 0 ? box.y2 : box.y1;
    const faces = [];
    faces.push(points([
      [box.x1, box.y1, box.z2], [box.x2, box.y1, box.z2],
      [box.x2, box.y2, box.z2], [box.x1, box.y2, box.z2]
    ], box.colors.top, 'slab'));
    if (box.kind !== 'slab') {
      faces.push(points([
        [xSide, box.y1, box.z1], [xSide, box.y2, box.z1],
        [xSide, box.y2, box.z2], [xSide, box.y1, box.z2]
      ], box.colors.x));
      faces.push(points([
        [box.x1, ySide, box.z1], [box.x2, ySide, box.z1],
        [box.x2, ySide, box.z2], [box.x1, ySide, box.z2]
      ], box.colors.y));
    }
    return faces;
  }

  function drawBuildingLabel(context, label, layout) {
    const point = projectBuildingPoint(label.x, label.y, label.z, layout);
    context.save();
    context.font = '600 10px "Rethink Sans", sans-serif';
    context.textAlign = 'center';
    context.textBaseline = 'middle';
    context.fillStyle = label.color;
    context.shadowColor = '#080c10';
    context.shadowBlur = 4;
    context.fillText(label.text, point.x, point.y);
    context.restore();
  }

  function renderBuildingNodeList() {
    document.querySelectorAll('.model-node-pick').forEach(button => {
      const id = button.dataset.modelNodeId;
      const node = overviewNodes[id];
      const freshness = nodeFreshness(node);
      const cameras = overviewCameras.filter(camera =>
        camera.node_id === id && cameraFreshness(camera) === 'online'
      );
      const blocked = (freshness === 'online' && node.blocked) || cameras.some(camera => camera.blocked);
      const distances = cameras.map(camera => camera.closest_debris)
        .filter(value => Number.isFinite(value) && value > 0);
      const setReading = (key, value, unit) => {
        const field = button.querySelector(`[data-reading="${key}"]`);
        const text = Number.isFinite(value) ? value.toFixed(1) + unit : '—';
        if (field.textContent !== text) field.textContent = text;
      };
      setReading('temperature', readingFreshness(node, 'temperature_age_seconds') === 'online' ? node.temperature : null, ' °C');
      setReading('humidity', freshness === 'online' ? node.humidity : null, '%');
      setReading('hotspot', readingFreshness(node, 'thermal_frame_age_seconds') === 'online' ? node.thermal_max : null, ' °C');
      button.querySelector('[data-distance]').hidden = !distances.length;
      setReading('distance', distances.length ? Math.min(...distances) : null, ' cm');
      button.classList.remove('online', 'stale', 'offline', 'blocked');
      button.classList.add(freshness === 'unregistered' ? 'offline' : freshness);
      if (blocked) button.classList.add('blocked');
      showControlMode(button.querySelector('.control-mode'), node);
      button.classList.toggle('selected', id === selectedNodeId);
      button.setAttribute('aria-pressed', id === selectedNodeId ? 'true' : 'false');
      button.querySelector('.model-node-state').textContent = blocked ? 'Blocked' :
        freshness === 'unregistered' ? 'Not registered' :
        freshness === 'online' ? 'Online' :
        freshness === 'stale' ? 'Stale' : 'Offline';
    });
  }

  function drawBuildingFaces(context, faces, ignoreOpacity) {
    faces.forEach(face => {
      context.beginPath();
      context.moveTo(face.points[0].x, face.points[0].y);
      face.points.slice(1).forEach(point => context.lineTo(point.x, point.y));
      context.closePath();
      context.fillStyle = face.color;
      context.globalAlpha = ignoreOpacity && face.kind !== 'heatmap' ? 1 : face.opacity;
      context.fill();
      context.strokeStyle = face.stroke;
      context.lineWidth = 0.65;
      context.stroke();
      if (face.hatch) {
        context.beginPath();
        context.moveTo((face.points[0].x + face.points[1].x) / 2, (face.points[0].y + face.points[1].y) / 2);
        context.lineTo((face.points[2].x + face.points[3].x) / 2, (face.points[2].y + face.points[3].y) / 2);
        context.strokeStyle = '#e5e7eb';
        context.lineWidth = 1;
        context.stroke();
      }
      context.globalAlpha = 1;
    });
  }

  function addHeatmapFaces(faces, layout, floors) {
    if (!heatmapControl.checked) return;
    const simulation = prototypeSimulation.enabled();
    const result = simulation ? prototypeSimulation.result() : prototypeLive.result();
    const legend = document.getElementById('building-heat-legend');
    const source = simulation ? (prototypeSimulation.replaying() ? 'RECORDED REPLAY' : 'SIMULATED') : 'LIVE';
    const description = 'Normalized estimate: blue = lower, red = higher, gray = unknown, stripes = partial. Not a measured temperature or fire location.';
    legend.textContent = result ? `${source} · ${description}` : `${source} · Waiting for an estimate. ${description}`;
    if (!result || !result.heatmap) return;
    const grid = result.heatmap;
    const width = grid.width / grid.columns;
    const depth = grid.depth / grid.rows;
    floors.forEach(floor => {
      const cells = grid.floors[String(floor)];
      cells.forEach((cell, index) => {
        const x = (index % grid.columns) * width;
        const y = Math.floor(index / grid.columns) * depth;
        const z = buildingFloorBase(floor) + 0.015;
        const score = cell.score;
        const color = score === null ? '#78828d' :
          `rgb(${Math.round(40 + score * 205)}, ${Math.round(132 - score * 77)}, ${Math.round(215 - score * 180)})`;
        faces.push({
          points: [[x, y], [x + width, y], [x + width, y + depth], [x, y + depth]]
            .map(([px, py]) => projectBuildingPoint(px, py, z, layout)),
          color, floor, z, depth: 0, kind: 'heatmap', stroke: color,
          opacity: 0.55, hatch: score !== null && cell.partial
        });
      });
    });
  }

  function destinationLabel(point) {
    if (point === 'floor1_hall_mid') return 'Exit';
    if (point === 'floor2_mid_stairs') return 'Middle stairs';
    if (point.endsWith('_stairs')) return 'Stairs';
    return point.replace('node_', 'Node ');
  }

  function signPreviewText(nodeId, route) {
    const next = route.points[1];
    const mapping = SIGN_PREVIEW_MAP[nodeId]?.[next];
    if (route.status === 'no_route') return 'No route · STOP · ' + PREVIEW_TRACKS[3];
    if (route.status === 'provisional') return 'Uncertain route · Direction withheld';
    if (!mapping) return 'No sign mapping for ' + destinationLabel(next);
    const sign = mapping.arrow === 'CROSS' ? 'Red ✕ · Middle stairs' :
      mapping.arrow + ' toward ' + destinationLabel(next);
    return sign + ' · Audio “' + PREVIEW_TRACKS[mapping.track] + '”';
  }

  function renderSignPreview() {
    const panel = document.getElementById('route-sign-preview');
    const estimate = activeRouteEstimate();
    const route = previewTab==='simulation' ? null : estimate?.routes[selectedNodeId];
    panel.hidden = !route;
    if (!route) return;
    const prefix = 'Preview only · ' + selectedNodeId.replace('_', ' ') + ' · ';
    panel.textContent = prefix + signPreviewText(selectedNodeId, route);
  }

  function renderSimulatedSigns(data) {
    const strip = document.getElementById('sim-lamps');
    const states = Object.entries(data?.routes || {}).map(([id,route]) => {
      const lamp = buildingSignState(id,true,route);
      const stop = lamp === 'STOP' || lamp === 'CROSS';
      const style = !lamp ? '' : stop ? 'stop' : route.status === 'provisional' ? 'tentative' : 'lit';
      return [id.slice(-2), lamp === 'CROSS' ? '✕ DOWN' : lamp || 'Unlit', style];
    });
    // Orbiting the model redraws the canvas, but need not rebuild the sign labels.
    const key = JSON.stringify(states);
    if (strip.dataset.states === key) return;
    strip.dataset.states = key;
    const hints = [];
    if (states.some(([, , style]) => style === 'tentative')) hints.push('Amber arrows use estimated or incomplete information.');
    if (states.some(([, action]) => action === 'Unlit')) hints.push('Unlit signs have no confirmed direction.');
    if (states.some(([, action]) => action === '✕ DOWN')) hints.push('DOWN is the middle stair instruction at Node 22.');
    if (states.some(([, action]) => action === 'STOP')) hints.push('STOP withholds a direction.');
    document.getElementById('sim-legend').textContent = hints.join(' ');
    strip.replaceChildren(...states.map(([node,action,style]) => {
      const tile = document.createElement('span');
      tile.className = style;
      tile.textContent = 'Node ' + node;
      const text = document.createElement('b');
      text.textContent = action;
      tile.append(text);
      return tile;
    }));
  }

  function renderBuildingModel() {
    if (previewTab === 'simulation') {
      const active=prototypeSimulation.enabled();
      document.getElementById('shared-model').hidden=!active;
      simPng.disabled=!active || !prototypeSimulation.result();
      const data = active && prototypeSimulation.result();
      simBanner.textContent=!active ? (simEnabled.disabled ? 'Simulation inactive. Hardware control must be off.' : 'Enable simulation to preview signs.') :
        !data ? prototypeSimulation.messageForMap() : simulationCaption()[0];
      renderSimulatedSigns(data);
      if (!active) return;
    } else document.getElementById('shared-model').hidden=false;
    renderBuildingNodeList();
    renderSignPreview();
    document.getElementById('building-all-paths').setAttribute('aria-pressed', String(!buildingRouteNodeId));
    const simulation = prototypeSimulation.enabled();
    document.getElementById('building-sign-source').textContent = simulation
      ? `Model signs · ${prototypeSimulation.replaying() ? 'Recorded simulation' : 'Simulated states'}`
      : 'Model signs · Device-reported states (software feedback)';
    if (systemEnabled && hardwareEnabled && hardwareMode !== 'demo') {
      document.getElementById('building-sign-source').textContent += ' · Hardware enabled on live data';
    }
    const canvas = document.getElementById('building-model-canvas');
    if (!canvas) return;
    const bounds = canvas.getBoundingClientRect();
    if (!bounds.width || !bounds.height) return;

    const pixelRatio = Math.min(window.devicePixelRatio || 1, 2);
    const pixelWidth = Math.round(bounds.width * pixelRatio);
    const pixelHeight = Math.round(bounds.height * pixelRatio);
    if (canvas.width !== pixelWidth || canvas.height !== pixelHeight) {
      canvas.width = pixelWidth;
      canvas.height = pixelHeight;
    }
    const context = canvas.getContext('2d');
    context.setTransform(pixelRatio, 0, 0, pixelRatio, 0, 0);
    context.clearRect(0, 0, bounds.width, bounds.height);
    context.fillStyle = '#0c121a';
    context.fillRect(0, 0, bounds.width, bounds.height);

    const floors = visibleBuildingFloors();
    const layout = buildingModelLayout(bounds.width, bounds.height, floors);
    const boxes = [];
    const labels = [];
    floors.forEach(floor => createBuildingLevel(floor, boxes, labels));
    addCameraMarkers(boxes, labels, floors);
    const faces = boxes.flatMap(box => buildingBoxFaces(box, layout, floors));
    addHeatmapFaces(faces, layout, floors);
    faces.sort((left, right) => {
      if (left.floor !== right.floor) return left.floor - right.floor;
      if (Math.abs(left.z - right.z) > 0.01) return left.z - right.z;
      const leftIsSlab = left.kind === 'slab' ? 0 : 1;
      const rightIsSlab = right.kind === 'slab' ? 0 : 1;
      if (leftIsSlab !== rightIsSlab) return leftIsSlab - rightIsSlab;
      return left.depth - right.depth;
    });
    const lowerFaces = faces.filter(face => face.floor === 1);
    const upperFaces = faces.filter(face => face.floor === 2);
    drawBuildingFaces(context, lowerFaces, false);
    if (floors.length > 1 && upperFaces.length) {
      if (!buildingFaceLayer) buildingFaceLayer = document.createElement('canvas');
      if (buildingFaceLayer.width !== pixelWidth || buildingFaceLayer.height !== pixelHeight) {
        buildingFaceLayer.width = pixelWidth;
        buildingFaceLayer.height = pixelHeight;
      }
      const layerContext = buildingFaceLayer.getContext('2d');
      layerContext.setTransform(pixelRatio, 0, 0, pixelRatio, 0, 0);
      layerContext.clearRect(0, 0, bounds.width, bounds.height);
      drawBuildingFaces(layerContext, upperFaces, true);
      context.globalAlpha = 0.4;
      context.drawImage(buildingFaceLayer, 0, 0, bounds.width, bounds.height);
      context.globalAlpha = 1;
    } else {
      drawBuildingFaces(context, upperFaces, false);
    }
    renderRouteBlockages(context, layout, floors);
    renderBuildingPath(context, layout, floors);
    labels.forEach(label => drawBuildingLabel(context, label, layout));

    const simulatedRoutes = simulation ? prototypeSimulation.result()?.routes : null;
    buildingNodeHits = [];
    Object.entries(BUILDING_NODE_POSITIONS).forEach(([id, position]) => {
      if (!floors.includes(position.floor)) return;
      const point = projectBuildingPoint(position.x, position.y,
        buildingFloorBase(position.floor) + 0.5, layout);
      buildingNodeHits.push({ id, x: point.x, y: point.y });
      if (id === buildingRouteNodeId) {
        context.beginPath();
        context.arc(point.x, point.y, 13, 0, Math.PI * 2);
        context.strokeStyle = '#ffffff';
        context.lineWidth = 2;
        context.stroke();
      }
      if (simulation || !buildingRouteNodeId || id === buildingRouteNodeId) {
        const route = simulatedRoutes?.[id];
        drawBuildingNodeSign(context, position, buildingSignState(id, simulation, route),
          route?.status === 'provisional', layout);
      }
    });

    context.font = '600 10px "Rethink Sans", sans-serif';
    context.textAlign = 'left';
    context.textBaseline = 'top';
    reportHits = [];
    if (prototypeSimulation.reporting()) {
      context.save();
      context.textAlign = 'center';
      context.textBaseline = 'middle';
      const fields = document.querySelectorAll('[data-sim-segment]');
      BUILDING_ROUTE_EDGES.forEach(({from, to}, index) => {
        const ends = [BUILDING_ROUTE_POINTS[from], BUILDING_ROUTE_POINTS[to]];
        if (!ends.every(p => floors.includes(p.floor))) return;
        const [a, b] = ends.map(p => projectBuildingPoint(p.x, p.y, buildingFloorBase(p.floor) + 0.14, layout));
        const x = (a.x + b.x) / 2, y = (a.y + b.y) / 2;
        reportHits.unshift({x, y, index});
        context.beginPath();
        context.arc(x, y, 11, 0, 2 * Math.PI);
        context.fillStyle = {clear:'#166534', blocked:'#991b1b', elevated:'#9a3412', unknown:'#334155'}[fields[index].value];
        context.fill();
        context.strokeStyle = '#fff';
        context.lineWidth = 1;
        context.stroke();
        context.fillStyle = '#fff';
        context.fillText(String(index + 1), x, y);
      });
      context.restore();
    }
    floors.forEach((floor, index) => {
      context.fillStyle = '#cbd5e1';
      context.fillText(floor === 1 ? 'FLOOR 1 · GROUND' : 'FLOOR 2', 14, 14 + index * 16);
    });
  }

  function selectOverviewNode(nodeId) {
    if (previewTab==='simulation') {simStart.value=nodeId;simStart.onchange();return;}
    stopOverviewStreams();
    selectedNodeId = nodeId;
    buildingRouteNodeId = nodeId;
    renderSelectedNode();
    renderBuildingModel();
  }

  function showAllBuildingPaths() {
    if (previewTab==='simulation') {simStart.value='';simStart.onchange();return;}
    buildingRouteNodeId = null;
    renderSelectedNodeControls();
    renderBuildingModel();
  }

  function selectNodeMedia(media, button) {
    stopOverviewStreams();
    selectedMedia = media;
    document.querySelectorAll('.media-switch').forEach(item => item.classList.remove('active'));
    button.classList.add('active');
    renderSelectedMedia();
  }

  function stopOverviewStreams() {
    [document.getElementById('selected-thermal-feed'),
     document.getElementById('selected-camera-feed')].forEach(image => {
      image.onload = null;
      image.onerror = null;
      image.removeAttribute('src');
      delete image.dataset.source;
      delete image.dataset.failed;
      delete image.dataset.loaded;
    });
  }

  // ── SOCKET ─────────────────────────────────
  renderSystemPower();
  socket.on('system_power', applySystemPower);
  socket.on('hardware_control', applyHardwareStatus);
  socket.on('connect', () => {
    renderHardwareSwitch();
    document.getElementById('server-status').textContent = 'Server connected';
    document.querySelector('.status-dot').classList.add('connected');
    addLog('Connected to GaKuna server', 'conn');
  });
  socket.on('disconnect', () => {
    renderHardwareSwitch();
    scheduleOverviewRender();
    document.getElementById('server-status').textContent = 'Server disconnected · data may be stale';
    document.querySelector('.status-dot').classList.remove('connected');
    addLog('Disconnected from server', 'err');
  });
  socket.on('node_update',    node    => updateNodeCard(node));
  socket.on('nodes_changed', () => window.location.reload());
  socket.on('camera_update',  cam     => updateCameraCard(cam));
  socket.on('cameras_changed', () => window.location.reload());
  socket.on('devices_update', devices => renderDevices(devices));
  socket.on('thresholds_update', thresholds => {
    alertThresholds = thresholds;
    scheduleOverviewRender();
  });

  document.querySelectorAll('.map-node-marker').forEach(marker => {
    marker.addEventListener('click', () => selectOverviewNode(marker.dataset.nodeId));
  });
  initializeBuildingModel();
  registerSettingsForm(
    'threshold-form',
    '/api/settings/thresholds',
    ['ambient_warning_c', 'ambient_critical_c', 'thermal_warning_c', 'thermal_critical_c'],
    'threshold-status'
  );
  window.setInterval(scheduleOverviewRender, 1000);
  Promise.all([
    fetch('/api/nodes').then(response => {
      if (!response.ok) throw new Error('Could not load nodes');
      return response.json();
    }),
    fetch('/api/cameras').then(response => {
      if (!response.ok) throw new Error('Could not load cameras');
      return response.json();
    }),
    fetch('/api/settings/thresholds').then(response => {
      if (!response.ok) throw new Error('Could not load alert thresholds');
      return response.json();
    })
  ]).then(([nodes, cameras, thresholds]) => {
    alertThresholds = thresholds;
    nodes.forEach(updateNodeCard);
    cameras.forEach(updateCameraCard);
    scheduleOverviewRender();
  }).catch(error => addLog(`Overview data error: ${error.message}`, 'err'));

  // ── NODE CARDS ─────────────────────────────
  function lastSeenText(device) {
    const age = device?.last_seen_age_seconds;
    if (!Number.isFinite(age) || !Number.isFinite(device.__receivedAt)) return '--';
    const seconds = Math.floor(age + Math.max(0, Date.now() - device.__receivedAt) / 1000);
    if (seconds < 5) return 'just now';
    const [scale, unit] = seconds < 60 ? [1, 'sec'] :
      seconds < 3600 ? [60, 'min'] :
      seconds < 86400 ? [3600, 'hour'] : [86400, 'day'];
    const count = Math.floor(seconds / scale);
    return `${count} ${unit}${count === 1 ? '' : 's'} ago`;
  }

  function nodeFreshness(node) {
    if (!node) return 'unregistered';
    if (!node.connected) return 'offline';
    const ageAtReceipt = Number(node.last_seen_age_seconds);
    const ageNow = Number.isFinite(ageAtReceipt)
      ? ageAtReceipt + (Date.now() - node.__receivedAt) / 1000
      : Infinity;
    if (node.stale || !node.__receivedAt || ageNow > 5) return 'stale';
    return 'online';
  }

  function cameraFreshness(camera) {
    if (!camera) return 'unregistered';
    if (!camera.enabled) return 'disabled';
    const ageAtReceipt = Number(camera.last_seen_age_seconds);
    const ageNow = Number.isFinite(ageAtReceipt)
      ? ageAtReceipt + (Date.now() - camera.__receivedAt) / 1000
      : Infinity;
    return camera.stale || !camera.__receivedAt || ageNow > 5 ? 'stale' : 'online';
  }

  function readingFreshness(node, ageField) {
    const nodeState = nodeFreshness(node);
    if (nodeState !== 'online') return nodeState;
    if (node[ageField] == null) return 'unknown';
    const age = Number(node[ageField]) + (Date.now() - node.__receivedAt) / 1000;
    return Number.isFinite(age) && age <= 5 ? 'online' : 'stale';
  }

  function refreshNodeCardStatus(node) {
    const lastSeen = document.getElementById(`lastseen-${node.id}`);
    if (lastSeen) lastSeen.textContent = lastSeenText(node);
    const card = document.getElementById(`card-${node.id}`);
    if (!card) return;
    const freshness = nodeFreshness(node);
    document.getElementById(`dot-${node.id}`).classList.toggle('online', freshness === 'online');
    document.getElementById(`conn-label-${node.id}`).textContent = freshness.toUpperCase();
    card.classList.toggle('connected', freshness === 'online');
    card.classList.toggle('stale', freshness === 'stale');
    const temperature = document.getElementById(`temp-${node.id}`);
    if (node.temperature != null) {
      const current = readingFreshness(node, 'temperature_age_seconds') === 'online';
      temperature.textContent = `${Number(node.temperature).toFixed(1)}${current ? '' : ' (not current)'}`;
      temperature.className = `sensor-value ${current ? sensorSeverity(node.temperature, 'ambient') : ''}`;
    }
    const blocked = document.getElementById(`blocked-${node.id}`);
    blocked.textContent = freshness !== 'online' ? 'UNKNOWN' : node.blocked ? 'YES' : 'NO';
    blocked.className = `sensor-value ${freshness !== 'online' ? '' : node.blocked ? 'danger' : 'normal'}`;
    const thermal = document.getElementById(`thermal-${node.id}`);
    const thermalCurrent = readingFreshness(node, 'thermal_frame_age_seconds') === 'online';
    thermal.textContent = node.thermal_max == null ? '--' :
      `${Number(node.thermal_max).toFixed(1)}${thermalCurrent ? '' : ' (not current)'}`;
    thermal.className = `sensor-value ${thermalCurrent && node.thermal_max != null ? sensorSeverity(node.thermal_max, 'thermal') : ''}`;
  }

  function updateCameraStatus(camera) {
    const seenEl = document.getElementById(`cam-seen-${camera.id}`);
    if (seenEl) seenEl.textContent = lastSeenText(camera);
    const statusEl = document.getElementById(`cam-status-${camera.id}`);
    const markerEl = document.getElementById(`cam-marker-${camera.id}`);
    const card = document.getElementById(`cam-card-${camera.id}`);
    if (markerEl) markerEl.textContent = `Fire / blockage prints: ${printedMarkerStatus(camera)}`;
    if (!statusEl) return;
    const freshness = cameraFreshness(camera);
    const isBlocked = freshness === 'online' && camera.blocked;
    statusEl.className = isBlocked ? 'blocked-badge' :
      freshness === 'online' ? 'clear-badge' :
      freshness === 'stale' ? 'stale-badge' : 'disabled-badge';
    statusEl.textContent = isBlocked ? 'BLOCKAGE: POSSIBLE' :
      freshness === 'online' ? 'BLOCKAGE: NOT REPORTED' :
      freshness === 'stale' ? 'BLOCKAGE: STALE' : 'BLOCKAGE: DISABLED';
    if (card) card.classList.toggle('blocked-active', isBlocked);
    if (card) card.classList.toggle('camera-stale', freshness !== 'online');
  }

  function printedMarkerStatus(camera) {
    if (!camera) return 'No camera';
    const marker = camera.printed_markers;
    if (!systemEnabled || !camera.enabled) return 'Paused';
    if (!marker || marker.status === 'disabled') return 'No references loaded';
    if (marker.status === 'error') return `Error: ${marker.error || 'recognition failed'}`;
    const age = Number(marker.age_seconds) + (Date.now() - camera.__receivedAt) / 1000;
    if (cameraFreshness(camera) !== 'online' || marker.status !== 'matched' ||
        marker.age_seconds == null || !Number.isFinite(age) || age > 5) return 'Unknown';
    return marker.detections.map(item => item.class).join(', ') + ' (test images only)';
  }

  function sensorSeverity(value, kind) {
    if (value == null) return 'normal';
    const warning = alertThresholds[`${kind}_warning_c`];
    const critical = alertThresholds[`${kind}_critical_c`];
    if (critical != null && value >= critical) return 'danger';
    if (warning != null && value >= warning) return 'warn';
    return 'normal';
  }

  function updateNodeCard(node) {
    node.__receivedAt = Date.now();
    overviewNodes[node.id] = node;

    const card      = document.getElementById(`card-${node.id}`);
    const dot       = document.getElementById(`dot-${node.id}`);
    const connLabel = document.getElementById(`conn-label-${node.id}`);
    const signIcon  = document.getElementById(`sign-icon-${node.id}`);
    const signState = document.getElementById(`sign-state-${node.id}`);
    const modeBadge = document.getElementById(`mode-badge-${node.id}`);
    const tempEl    = document.getElementById(`temp-${node.id}`);
    const humidityEl = document.getElementById(`humidity-${node.id}`);
    const blockedEl = document.getElementById(`blocked-${node.id}`);
    const firmwareEl = document.getElementById(`firmware-${node.id}`);
    const ipEl = document.getElementById(`node-ip-${node.id}`);
    if (!card) {
      scheduleOverviewRender();
      return;
    }

    const freshness = nodeFreshness(node);
    dot.classList.toggle('online', freshness === 'online');
    connLabel.textContent = freshness.toUpperCase();
    card.classList.toggle('connected', freshness === 'online');
    card.classList.toggle('stale', freshness === 'stale');

    const sign = node.reported_sign || 'UNKNOWN';
    signIcon.className   = `sign-icon ${sign}`;
    signIcon.innerHTML   = svgIcon(SIGN_ICON_ID[sign] || 'i-power');
    signState.className  = `sign-state ${sign}`;
    signState.textContent = sign;

    card.classList.toggle('override-active', node.override);
    modeBadge.textContent = controlMode(node);

    if (node.temperature != null) {
      tempEl.textContent = parseFloat(node.temperature).toFixed(1);
      tempEl.className = `sensor-value ${sensorSeverity(node.temperature, 'ambient')}`;
    } else {
      tempEl.textContent = '--';
      tempEl.className = 'sensor-value normal';
    }
    if (humidityEl) {
      humidityEl.textContent = node.humidity == null ? '--' : `${parseFloat(node.humidity).toFixed(1)}`;
    }
    if (node.blocked != null) {
      blockedEl.textContent = node.blocked ? 'YES' : 'NO';
      blockedEl.className   = 'sensor-value ' + (node.blocked ? 'danger' : 'normal');
    }
    if (firmwareEl) firmwareEl.textContent = `Firmware: ${node.firmware_version || '--'}`;
    if (ipEl) ipEl.textContent = `${node.ip || 'DHCP'}:${node.port || 5001}`;

    updateThermalCard(node);
    scheduleOverviewRender();
  }

  const MAP_NODE_AREAS = {
    node_11: 'Floor 1 · Left end',
    node_12: 'Floor 1 · Right end',
    node_21: 'Floor 2 · Left end',
    node_22: 'Floor 2 · Middle',
    node_23: 'Floor 2 · Right end'
  };

  function renderPriorityAlerts() {
    const alerts = [];
    MAP_NODE_IDS.forEach(id => {
      const node = overviewNodes[id];
      const freshness = nodeFreshness(node);
      if (freshness !== 'online') {
        alerts.push({ id, severity: 'stale', label: freshness === 'unregistered' ? 'NOT REGISTERED' : freshness.toUpperCase(), text: MAP_NODE_AREAS[id] });
        return;
      }
      const cameraBlocked = overviewCameras.some(camera =>
        camera.node_id === id && cameraFreshness(camera) === 'online' && camera.blocked);
      if (node.blocked || cameraBlocked) {
        alerts.push({ id, severity: 'critical', text: `${MAP_NODE_AREAS[id]} · Blockage reported` });
      }
      [['thermal_max', 'thermal', 'Thermal surface', 'thermal_frame_age_seconds'],
       ['temperature', 'ambient', 'Air temperature', 'temperature_age_seconds']].forEach(([field, kind, label, ageField]) => {
        if (node[field] == null) return;
        const readingState = readingFreshness(node, ageField);
        if (readingState !== 'online') {
          alerts.push({ id, severity: 'stale', label: readingState.toUpperCase(), text: `${MAP_NODE_AREAS[id]} · ${label} not current` });
          return;
        }
        const severity = sensorSeverity(node[field], kind);
        if (severity !== 'normal') alerts.push({
          id, severity: severity === 'danger' ? 'critical' : 'warning',
          text: `${MAP_NODE_AREAS[id]} · ${label} ${Number(node[field]).toFixed(1)} °C · ${severity === 'danger' ? 'Critical' : 'Warning'}`
        });
      });
    });
    const rank = { critical: 0, warning: 1, stale: 2 };
    alerts.sort((a, b) => rank[a.severity] - rank[b.severity]);
    const container = document.getElementById('priority-alerts');
    const signature = JSON.stringify(alerts);
    if (container.dataset.signature === signature) return;
    container.dataset.signature = signature;
    container.replaceChildren();
    if (!alerts.length) {
      container.textContent = 'No alerts reported. Unobserved conditions are unknown.';
      return;
    }
    alerts.forEach(alert => {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = `priority-alert ${alert.severity}`;
      button.textContent = `${alert.label || alert.severity.toUpperCase()} · ${alert.text}`;
      button.addEventListener('click', () => selectOverviewNode(alert.id));
      container.appendChild(button);
    });
  }

  function scheduleOverviewRender() {
    if (overviewRenderPending) return;
    overviewRenderPending = true;
    window.requestAnimationFrame(() => {
      overviewRenderPending = false;
      renderOverview();
    });
  }

  function renderOverview() {
    const mappedNodes = MAP_NODE_IDS.map(id => overviewNodes[id]).filter(Boolean);
    const freshNodes = socket.connected ? mappedNodes.filter(n => nodeFreshness(n) === 'online') : [];
    const count = predicate => freshNodes.filter(predicate).length;
    const air = count(n => readingFreshness(n, 'temperature_age_seconds') === 'online');
    const thermal = freshNodes.some(n => n.id === 'node_23' &&
      readingFreshness(n, 'route_thermal_age_seconds') === 'online');
    const armed = count(n => n.reported_armed === true);
    const confirmed = count(n => n.reported_armed && n.sign_acknowledged);
    document.getElementById('fleet-check').textContent = !socket.connected
      ? 'Fleet state unknown. Waiting for the laptop server.'
      : 'Fresh nodes ' + freshNodes.length + '/5 · Ambient ' + air + '/5 · Node 23 thermal ' +
        (thermal ? 'current' : 'unavailable') + ' · Reported armed ' + armed +
        '/5 · Signs acknowledged ' + confirmed + '/5';
    let online = 0;
    let stale = 0;
    let offline = MAP_NODE_IDS.length - mappedNodes.length;
    const blocked = [];

    document.querySelectorAll('.map-node-marker').forEach(marker => {
      const node = overviewNodes[marker.dataset.nodeId];
      const freshness = nodeFreshness(node);
      const cameraBlocked = overviewCameras.some(camera =>
        camera.node_id === marker.dataset.nodeId &&
        cameraFreshness(camera) === 'online' &&
        camera.blocked
      );
      const nodeBlocked = freshness === 'online' && node.blocked;
      marker.classList.remove('online', 'stale', 'offline', 'blocked');
      marker.classList.add(freshness === 'unregistered' ? 'offline' : freshness);
      if (cameraBlocked || nodeBlocked) marker.classList.add('blocked');
      if (freshness === 'online') online++;
      else if (freshness === 'stale') stale++;
      else if (freshness === 'offline') offline++;
      if (cameraBlocked || nodeBlocked) {
        blocked.push(MAP_NODE_AREAS[marker.dataset.nodeId]);
      }
      marker.querySelector('.map-node-state').textContent =
        freshness === 'unregistered' ? 'Not registered' :
        cameraBlocked || nodeBlocked ? 'Blocked' :
        freshness === 'stale' ? 'Stale data' :
        freshness === 'online' ? 'Online' : 'Offline';
    });
    document.querySelectorAll('.broadcast-bar button').forEach(button => {
      button.disabled = !Object.values(overviewNodes).some(canControl);
    });
    overviewCameras.forEach(updateCameraStatus);
    Object.values(overviewNodes).forEach(node => {
      refreshNodeCardStatus(node);
      updateSupervisedStatus(node);
      if (document.getElementById(`t-status-${node.id}`)) updateThermalStatus(node);
    });

    const liveThermalNodes = MAP_NODE_IDS
      .map(id => overviewNodes[id])
      .filter(node => node && readingFreshness(node, 'thermal_frame_age_seconds') === 'online' && node.thermal_max != null);
    liveThermalNodes.sort((a, b) => b.thermal_max - a.thermal_max);
    const hotspotValue = document.getElementById('summary-hotspot-value');
    const hotspotDetail = document.getElementById('summary-hotspot-detail');
    hotspotValue.className = 'overview-stat-value';
    if (liveThermalNodes.length) {
      const hottest = liveThermalNodes[0];
      const severity = sensorSeverity(hottest.thermal_max, 'thermal');
      const thresholdsConfigured = alertThresholds.thermal_warning_c != null;
      hotspotValue.textContent = `${MAP_NODE_AREAS[hottest.id]} · ${Number(hottest.thermal_max).toFixed(1)} °C`;
      hotspotValue.classList.add(severity);
      hotspotDetail.textContent = `MLX90640 hotspot at ${hottest.thermal_last || 'latest frame'} · ${
        thresholdsConfigured ? (severity === 'normal' ? 'Below warning threshold' : severity.toUpperCase()) : 'No thermal thresholds configured'
      }`;
    } else {
      hotspotValue.textContent = 'No live thermal data';
      hotspotDetail.textContent = 'Offline, stale, or not-yet-reported thermal data is excluded.';
    }

    document.getElementById('summary-health-value').textContent =
      `${online} online · ${stale} stale · ${offline} offline`;
    document.getElementById('summary-health-detail').textContent =
      `${mappedNodes.length} of ${MAP_NODE_IDS.length} map nodes registered; stale/offline data is not treated as live.`;
    document.getElementById('summary-blocked-value').textContent =
      blocked.length ? `${blocked.length} reported` : 'None reported';
    document.getElementById('summary-blocked-detail').textContent =
      blocked.length ? blocked.join(' · ') : 'Offline or stale areas have unknown status.';

    renderPriorityAlerts();
    renderSelectedNode();
    renderBuildingModel();
  }

  function renderSelectedNode() {
    const node = overviewNodes[selectedNodeId];
    const freshness = nodeFreshness(node);
    const area = MAP_NODE_AREAS[selectedNodeId] || 'Unmapped node';
    document.getElementById('selected-node-name').textContent =
      node ? node.name : `Node ${selectedNodeId.replace('node_', '')}`;
    document.getElementById('selected-node-status').textContent =
      freshness === 'online' ? `${area} · ONLINE` :
      freshness === 'stale' ? `${area} · STALE DATA — readings may be outdated` :
      freshness === 'offline' ? `${area} · OFFLINE — last readings are not live` :
      `${area} · NOT REGISTERED`;
    document.getElementById('selected-node-id').textContent = selectedNodeId;
    document.getElementById('selected-node-ip').textContent = node ? `${node.ip || 'DHCP'}:${node.port || 5001}` : '--';
    document.getElementById('selected-node-firmware').textContent = node?.firmware_version || '--';
    const camera = overviewCameras.find(item => item.node_id === selectedNodeId);
    document.getElementById('selected-camera-info').textContent =
      camera ? `${camera.id} · ${camera.ip || 'IP unknown'}${camera.enabled ? '' : ' · disabled'}` : 'None registered';
    document.getElementById('selected-marker-info').textContent = printedMarkerStatus(camera);
    document.getElementById('selected-node-seen').textContent = lastSeenText(node);
    const freshAir = node?.temperature != null && readingFreshness(node, 'temperature_age_seconds') === 'online';
    const freshThermal = node && readingFreshness(node, 'route_thermal_age_seconds') === 'online';
    const thermalNote = node?.thermal_installed === false ? 'MLX90640 not installed.' :
      node?.thermal_installed === true ? 'Expected MLX90640 reading missing or stale.' :
      'MLX90640 unavailable. Installation unconfirmed.';
    document.getElementById('selected-temperature-source').textContent = freshThermal ?
      ((freshAir ? 'DHT22 + MLX90640' : 'Thermal only · partial coverage') +
       (node.thermal_installed === false ? ' · Check sensor inventory' : '')) :
      ((freshAir ? 'DHT22 only · ambient estimate, no surface reading. ' : 'No current temperature. ') + thermalNote);
    document.getElementById('selected-node-ambient').textContent =
      node?.temperature == null ? '--' : `${Number(node.temperature).toFixed(1)} °C${readingFreshness(node, 'temperature_age_seconds') === 'online' ? '' : ' (not current)'}`;
    document.getElementById('selected-node-humidity').textContent =
      node?.humidity == null ? '--' : `${Number(node.humidity).toFixed(1)} %`;
    document.getElementById('selected-node-hotspot').textContent =
      node?.thermal_max == null ? '--' : `${Number(node.thermal_max).toFixed(1)} °C${readingFreshness(node, 'thermal_frame_age_seconds') === 'online' ? '' : ' (not current)'}`;
    document.getElementById('selected-node-blocked').textContent =
      freshness !== 'online' ? 'UNKNOWN' : node.blocked ? 'BLOCKED' : 'No blockage reported';
    renderSelectedNodeControls();
    renderSelectedMedia();
  }

  function renderSelectedNodeControls() {
    const destinations = Object.entries(SIGN_PREVIEW_MAP[selectedNodeId] || {});
    const guide = ['LEFT', 'RIGHT'].map(arrow => {
      const labels = destinations.filter(([, entry]) => entry.arrow === arrow)
        .map(([point]) => destinationLabel(point));
      const label = labels.join(', ') || 'Unmapped';
      return arrow === 'LEFT' ? '← ' + label : label + ' →';
    });
    document.getElementById('selected-direction-guide').textContent = guide.join(' · ');
    const node = overviewNodes[selectedNodeId];
    showControlMode(document.getElementById('selected-mode'), node);
    document.getElementById('selected-test-status').textContent = controlDetail(node);
    document.getElementById('selected-auto').textContent = node?.override ? 'Return to Auto' : 'Auto';
    document.getElementById('control-guidance').textContent = !systemEnabled
      ? 'System off · Signs, audio and imaging paused.' : prototypeSimulation.enabled()
      ? 'Use the Simulation tab for supervised sign tests. Replay is preview only.'
      : !hardwareEnabled ? 'Enable hardware control in Settings for a supervised test.'
      : 'Choose a sign to override Auto. Audio plays once. Acknowledgment confirms software state only.';
    setCommandAvailability(document.getElementById('selected-node-controls'), node);
    const resume = document.getElementById('resume-override');
    resume.hidden = !(node?.override && node.test_mode === 'disabled');
    resume.style.display = resume.hidden ? 'none' : '';
    resume.textContent = 'Resume ' + (node?.override_command || 'override');
    resume.disabled = hardwareMode === 'demo' || !systemEnabled || !hardwareEnabled || !socket.connected ||
      prototypeSimulation.enabled() || !node || nodeFreshness(node) !== 'online' ||
      !node.system_on || node.reported_armed !== false || node.reported_sign !== 'STOP';
  }

  function cameraSource(id, tools) {
    return '/api/camera/' + encodeURIComponent(id) + '/feed' +
      (tools.dataset.mode === 'raw' ? '?raw=1' : '');
  }

  function setupCameraTools(tools, id, refresh) {
    if (tools.dataset.camera === id) return;
    tools.dataset.camera = id;
    tools.dataset.mode = 'live';
    tools.replaceChildren(document.getElementById('camera-actions').content.cloneNode(true));
    const modes = tools.querySelectorAll('[data-mode]');
    const status = tools.querySelector('[role=status]');
    modes.forEach(button => button.onclick = () => {
      tools.dataset.mode = button.dataset.mode;
      modes.forEach(item => item.setAttribute('aria-pressed', String(item === button)));
      status.textContent = '';
      refresh();
    });
    const snapshot = tools.querySelector('[data-snapshot]');
    snapshot.onclick = async () => {
      snapshot.disabled = true;
      status.textContent = '';
      try {
        const response = await fetch('/api/camera/' + encodeURIComponent(id) + '/snapshot', {cache:'no-store'});
        if (!response.ok) throw new Error('No fresh frame available. Check the camera connection.');
        const link = document.createElement('a');
        link.download = response.headers.get('Content-Disposition')?.split('"')[1] || id + '.jpg';
        link.href = URL.createObjectURL(await response.blob());
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 30000);
      } catch (error) {
        status.textContent = error.message;
      } finally {
        snapshot.disabled = false;
      }
    };
  }

  function renderSelectedMedia() {
    if (previewTab !== 'overview') return;
    const tools = document.getElementById('selected-camera-tools');
    tools.hidden = true;
    const thermalImage = document.getElementById('selected-thermal-feed');
    const cameraImage = document.getElementById('selected-camera-feed');
    const placeholder = document.getElementById('selected-media-placeholder');
    thermalImage.style.display = 'none';
    cameraImage.style.display = 'none';
    placeholder.style.display = 'flex';

    if (!systemEnabled) {
      placeholder.textContent = 'System off · Imaging paused';
      return;
    }
    if (selectedMedia === 'thermal') {
      const node = overviewNodes[selectedNodeId];
      if (!node || !node.has_thermal) {
        placeholder.textContent = node?.thermal_installed === false ?
          'No thermal array installed. Use ESP32-CAM for the hallway view.' :
          'No MLX90640 thermal frame received from this node yet.';
        return;
      }
      if (readingFreshness(node, 'thermal_frame_age_seconds') !== 'online') {
        placeholder.textContent = `Thermal feed is not live. Last frame: ${node.thermal_last || node.last_seen || 'unknown'}.`;
        return;
      }
      const source = `/api/node/${encodeURIComponent(selectedNodeId)}/thermal/feed`;
      if (thermalImage.dataset.source !== source) {
        thermalImage.dataset.source = source;
        thermalImage.dataset.failed = '';
        thermalImage.dataset.loaded = '';
        thermalImage.onerror = () => {
          thermalImage.dataset.failed = '1';
          thermalImage.style.display = 'none';
          placeholder.style.display = 'flex';
          placeholder.textContent = 'Thermal stream is unavailable.';
        };
        thermalImage.onload = () => {
          thermalImage.dataset.loaded = '1';
          placeholder.style.display = 'none';
        };
        thermalImage.src = source;
      }
      if (thermalImage.dataset.failed) {
        placeholder.style.display = 'flex';
        return;
      }
      thermalImage.style.display = thermalImage.dataset.loaded ? 'block' : 'none';
      placeholder.style.display = thermalImage.dataset.loaded ? 'none' : 'flex';
      placeholder.textContent = 'Connecting to the MLX90640 thermal feed…';
      return;
    }

    const camera = overviewCameras.find(item => item.node_id === selectedNodeId && item.enabled);
    if (!camera) {
      placeholder.textContent = 'No enabled ESP32-CAM is registered for this node.';
      return;
    }
    if (cameraFreshness(camera) !== 'online') {
      placeholder.textContent = `ESP32-CAM is stale or offline. Last frame: ${camera.last_seen || 'unknown'}.`;
      return;
    }
    tools.hidden = false;
    setupCameraTools(tools, camera.id, renderSelectedMedia);
    const source = cameraSource(camera.id, tools);
    if (cameraImage.dataset.source !== source) {
      cameraImage.dataset.source = source;
      cameraImage.dataset.failed = '';
      cameraImage.dataset.loaded = '';
      cameraImage.onerror = () => {
        cameraImage.dataset.failed = '1';
        cameraImage.style.display = 'none';
        placeholder.style.display = 'flex';
        placeholder.textContent = 'ESP32-CAM stream is unavailable.';
      };
      cameraImage.onload = () => {
        cameraImage.dataset.loaded = '1';
        cameraImage.style.display = 'block';
        placeholder.style.display = 'none';
      };
      cameraImage.removeAttribute('src');
      cameraImage.src = source;
    }
    if (cameraImage.dataset.failed) {
      placeholder.style.display = 'flex';
      return;
    }
    cameraImage.style.display = cameraImage.dataset.loaded ? 'block' : 'none';
    placeholder.style.display = cameraImage.dataset.loaded ? 'none' : 'flex';
    placeholder.textContent = 'Connecting to the ESP32-CAM feed…';
  }

  function renderNodePreviews() {
    const container = document.getElementById('node-previews');
    if (!container) return;
    container.innerHTML = '';
    const otherNodes = MAP_NODE_IDS.filter(id => id !== selectedNodeId);
    otherNodes.forEach(nodeId => {
      const node = overviewNodes[nodeId];
      if (!node) return;
      const freshness = nodeFreshness(node);
      const thermalValue = node.thermal != null ? node.thermal.toFixed(1) : '--';
      const tempValue = node.temperature != null ? node.temperature.toFixed(1) : '--';
      const humidityValue = node.humidity != null ? node.humidity.toFixed(0) : '--';
      const isBlocked = freshness === 'online' && node.blocked ? 'Yes' : 'No';
      const hasCamera = overviewCameras.some(c => c.node_id === nodeId && c.enabled);
      const hasThermal = node.has_thermal;
      const card = document.createElement('div');
      card.className = `node-preview-card ${nodeId === selectedNodeId ? 'selected' : ''}`;
      card.innerHTML = `
        <div class="node-preview-name">${node.name}</div>
        <div class="node-preview-status">${freshness.toUpperCase()}</div>
        <div class="node-preview-sensors">
          <div class="node-preview-sensor">
            <span class="node-preview-sensor-label">Temp:</span>
            <span class="node-preview-sensor-value ${sensorSeverity(node.temperature, 'ambient')}">${tempValue}°C</span>
          </div>
          <div class="node-preview-sensor">
            <span class="node-preview-sensor-label">Humidity:</span>
            <span class="node-preview-sensor-value">${humidityValue}%</span>
          </div>
          <div class="node-preview-sensor">
            <span class="node-preview-sensor-label">Blocked:</span>
            <span class="node-preview-sensor-value">${isBlocked}</span>
          </div>
          ${hasThermal ? `
          <div class="node-preview-sensor">
            <span class="node-preview-sensor-label">Thermal:</span>
            <span class="node-preview-sensor-value ${sensorSeverity(node.thermal, 'thermal')}">${thermalValue}°C</span>
          </div>
          ` : ''}
        </div>
        ${hasCamera || hasThermal ? `
        <div class="node-preview-media-toggle">
          ${hasThermal ? `<button type="button" class="node-preview-media-btn active">Thermal</button>` : ''}
          ${hasCamera ? `<button type="button" class="node-preview-media-btn">Camera</button>` : ''}
        </div>
        ` : ''}
      `;
      card.addEventListener('click', () => selectNodeFromPreview(nodeId));
      container.appendChild(card);
    });
  }

  function selectNodeFromPreview(nodeId) {
    if (!MAP_NODE_IDS.includes(nodeId)) return;
    selectOverviewNode(nodeId);
    renderNodePreviews();
  }

  // ── THERMAL CARDS ──────────────────────────
  const thermalCards = {};

  function updateThermalStatus(node) {
    const status = document.getElementById(`t-status-${node.id}`);
    const card = thermalCards[node.id];
    if (!status || !card) return;
    if (!node.has_thermal) {
      status.className = 'pill';
      status.textContent = 'No data';
      card.classList.remove('stale-thermal');
      return;
    }

    const freshness = readingFreshness(node, 'thermal_frame_age_seconds');
    status.className = freshness === 'online' ? 'pill pill-live' :
      freshness === 'stale' ? 'pill pill-stale' : 'pill';
    status.textContent = freshness === 'online' ? 'Live' :
      freshness === 'stale' ? 'Stale' : freshness === 'unknown' ? 'Unknown' : 'Offline';
    card.classList.toggle('stale-thermal', freshness !== 'online');
  }

  function updateThermalCard(node) {
    let card = thermalCards[node.id];
    if (!card) {
      card = document.createElement('div');
      card.className = 'thermal-card';
      card.id = `tcard-${node.id}`;
      card.innerHTML = `
        <div class="node-header">
          <div>
            <div class="card-title"></div>
            <div class="card-sub" id="t-last-${node.id}">MLX90640 thermal camera · Last frame: unknown</div>
          </div>
          <span class="pill" id="t-status-${node.id}">No data</span>
        </div>
        <div class="thermal-view">
          <img class="thermal-feed" id="tfeed-${node.id}" alt="Thermal preview">
          <div class="media-placeholder" id="tph-${node.id}">Waiting for thermal data...</div>
        </div>
        <div class="stat-row">
          <div class="stat"><div class="stat-value" id="t-hot-${node.id}">--</div><div class="stat-label">Hotspot &deg;C</div></div>
          <div class="stat"><div class="stat-value" id="t-min-${node.id}">--</div><div class="stat-label">Min &deg;C</div></div>
          <div class="stat"><div class="stat-value" id="t-amb-${node.id}">--</div><div class="stat-label">Ambient &deg;C</div></div>
        </div>
        <div class="thermal-legend"><span>10&deg;C</span><div class="legend-bar"></div><span>60&deg;C+</span></div>
      `;
      card.querySelector('.card-title').textContent = node.name;
      document.getElementById('thermal-grid').appendChild(card);
      document.getElementById('no-thermal').style.display = 'none';
      thermalCards[node.id] = card;
    }

    const img    = document.getElementById(`tfeed-${node.id}`);
    const ph     = document.getElementById(`tph-${node.id}`);
    document.getElementById(`t-last-${node.id}`).textContent =
      `MLX90640 thermal camera · Last frame: ${node.thermal_last || 'unknown'}`;

    if (previewTab === 'thermal' && systemEnabled && node.has_thermal) {
      if (!img.dataset.started) {
        img.dataset.started = '1';
        img.onload = () => { ph.style.display = 'none'; };
        img.onerror = () => {
          ph.textContent = 'Thermal stream unavailable.';
          ph.style.display = 'flex';
        };
        img.src = `/api/node/${node.id}/thermal/feed`;
      }
    }

    const hot = document.getElementById(`t-hot-${node.id}`);
    const min = document.getElementById(`t-min-${node.id}`);
    const amb = document.getElementById(`t-amb-${node.id}`);
    if (node.thermal_max != null) hot.textContent = parseFloat(node.thermal_max).toFixed(1);
    if (node.thermal_min != null) min.textContent = parseFloat(node.thermal_min).toFixed(1);
    if (node.temperature != null) amb.textContent = parseFloat(node.temperature).toFixed(1);
    updateThermalStatus(node);
  }

  // ── CAMERA CARDS ───────────────────────────
  const cameraCards = {};

  function refreshCameraPreview(cam) {
    const card = cameraCards[cam.id];
    const tools = card.querySelector('.camera-tools');
    const image = card.querySelector('.camera-feed');
    const placeholder = card.querySelector('.camera-feed-placeholder');
    tools.hidden = !systemEnabled || !cam.enabled;
    if (previewTab !== 'cameras' || tools.hidden) {
      placeholder.textContent = 'Camera offline or disabled';
      image.removeAttribute('src');
      image.style.display = 'none';
      placeholder.style.display = 'flex';
      return;
    }
    setupCameraTools(tools, cam.id, () => {
      const current = overviewCameras.find(item => item.id === cam.id);
      if (current) refreshCameraPreview(current);
    });
    const source = cameraSource(cam.id, tools);
    if (image.getAttribute('src') === source) return;
    image.removeAttribute('src');
    image.style.display = 'none';
    placeholder.style.display = 'flex';
    placeholder.textContent = 'Connecting to camera…';
    image.onload = () => {
      image.style.display = 'block';
      placeholder.style.display = 'none';
    };
    image.onerror = () => {
      image.removeAttribute('src');
      image.style.display = 'none';
      placeholder.style.display = 'flex';
      placeholder.textContent = 'Camera unavailable. Waiting for a new frame…';
    };
    image.src = source;
  }

  function updateCameraCard(cam) {
    cam.__receivedAt ??= Date.now();
    const cameraIndex = overviewCameras.findIndex(item => item.id === cam.id);
    if (cameraIndex === -1) overviewCameras.push(cam);
    else overviewCameras[cameraIndex] = cam;
    scheduleOverviewRender();

    const grid = document.getElementById('cameras-grid');
    const none = document.getElementById('no-cameras');

    if (!cameraCards[cam.id]) {
      // Create card
      const card = document.createElement('div');
      card.className = 'camera-card';
      card.id = `cam-card-${cam.id}`;
      card.innerHTML = `
        <div class="camera-header">
          <div>
            <div class="camera-name"></div>
            <div class="camera-node"></div>
          </div>
          <button class="toggle-cam-btn" onclick="toggleCamera('${cam.id}')">
            ${cam.enabled ? 'Disable' : 'Enable'}
          </button>
        </div>
        <img class="camera-feed" id="feed-${cam.id}" alt="ESP32-CAM preview">
        <div class="camera-feed-placeholder" id="placeholder-${cam.id}" style="display:none">
          Camera offline or disabled
        </div>
        <div class="camera-tools"></div>
        <div class="camera-stats">
          <div class="camera-stat">
            <div class="camera-stat-value" id="cam-debris-${cam.id}">--</div>
            <div class="camera-stat-label">Dark regions</div>
          </div>
          <div class="camera-stat">
            <div class="camera-stat-value" id="cam-dist-${cam.id}">--</div>
            <div class="camera-stat-label">Est. distance (cm)</div>
          </div>
          <div class="camera-stat">
            <div class="camera-stat-value" id="cam-seen-${cam.id}">--</div>
            <div class="camera-stat-label">Last Seen</div>
          </div>
        </div>
        <div class="camera-footer">
          <span class="stale-badge" id="cam-status-${cam.id}">BLOCKAGE: UNKNOWN</span>
          <span style="font-size:10px;color:var(--muted)" id="cam-error-${cam.id}"></span>
        </div>
        <p class="map-note" id="cam-marker-${cam.id}">Fire / blockage prints: Unknown</p>
      `;
      card.querySelector('.camera-name').textContent = cam.name;
      card.querySelector('.camera-node').textContent = `Monitoring: ${cam.node_id} · ${cam.id}`;
      grid.appendChild(card);
      cameraCards[cam.id] = card;
      none.style.display = 'none';
    }

    // Update values
    const card    = cameraCards[cam.id];
    refreshCameraPreview(cam);
    const debrisEl = document.getElementById(`cam-debris-${cam.id}`);
    const distEl   = document.getElementById(`cam-dist-${cam.id}`);
    const errorEl  = document.getElementById(`cam-error-${cam.id}`);
    const toggleButton = card.querySelector('.toggle-cam-btn');

    if (toggleButton) toggleButton.textContent = cam.enabled ? 'Disable' : 'Enable';
    const cameraNode = card.querySelector('.camera-node');
    if (cameraNode) cameraNode.textContent = `Monitoring: ${cam.node_id} · ${cam.id} · ${cam.ip || 'IP unknown'}`;
    if (debrisEl) debrisEl.textContent = cam.debris_count ?? '--';
    if (distEl)   distEl.textContent   = cam.closest_debris ? `${cam.closest_debris}` : '--';

    if (errorEl) errorEl.textContent = cam.error ?? '';

    updateCameraStatus(cam);

    const currentlyBlocked = cameraFreshness(cam) === 'online' && cam.blocked;
    if (currentlyBlocked && !cam.__loggedBlocked) {
      addLog(`Camera ${cam.name} reported blockage at ${cam.node_id}`, 'cam');
    }
    cam.__loggedBlocked = currentlyBlocked;
  }

  function toggleCamera(camId) {
    socket.emit('toggle_camera', { cam_id: camId });
  }

  function registerSettingsForm(formId, endpoint, fields, statusId) {
    const form = document.getElementById(formId);
    form.addEventListener('submit', async event => {
      event.preventDefault();
      const status = document.getElementById(statusId);
      const submit = form.querySelector('button[type="submit"]');
      const values = new FormData(form);
      const payload = Object.fromEntries(fields.map(field => [field, values.get(field)]));
      submit.disabled = true;
      status.textContent = '';

      try {
        const response = await fetch(endpoint, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload)
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || 'Could not save settings');
        window.location.reload();
      } catch (error) {
        status.textContent = error.message;
        submit.disabled = false;
      }
    });
  }

  registerSettingsForm('add-node-form', '/api/nodes', ['id', 'name'], 'node-add-status');
  registerSettingsForm('add-camera-form', '/api/cameras', ['id', 'name', 'node_id', 'url'], 'camera-add-status');

  // ── DEVICES ────────────────────────────────
  function renderDevices(devices) {
    const list  = document.getElementById('devices-list');
    const count = document.getElementById('device-count');
    const ts    = document.getElementById('last-scan-time');

    count.textContent = `${devices.length} device${devices.length !== 1 ? 's' : ''}`;
    ts.textContent    = `Last scan: ${new Date().toLocaleTimeString('en-US', {hour12:false})}`;

    if (!devices.length) {
      list.innerHTML = '<div class="empty-devices">No devices found on hotspot</div>';
      return;
    }

    list.innerHTML = devices.map(d => `
      <div class="device-row">
        <div class="device-ip">${escapeHtml(d.ip)}</div>
        <div class="device-mac">${escapeHtml(d.mac)}</div>
        <div class="device-name" style="color:${d.type==='esp32'?'var(--accent2)':d.type==='camera'?'#aa00ff':'var(--text)'}">
          ${escapeHtml(d.node_name)}
        </div>
        <div><span class="device-type ${escapeHtml(d.type)}">${d.type==='esp32'?'ESP32':d.type==='camera'?'CAM':'Device'}</span></div>
        <div class="device-alive">
          <div class="alive-dot ${d.alive?'online':'offline'}"></div>
          <span style="color:${d.alive?'var(--accent)':'var(--muted)'}">${d.alive?'Online':'Offline'}</span>
        </div>
      </div>
    `).join('');
  }

  function triggerScan() {
    addLog('Manual scan triggered...', 'conn');
    fetch('/api/devices/scan', { method: 'POST' })
      .then(r => r.json())
      .then(d => addLog(`Scan complete: ${d.count} device(s)`, 'conn'))
      .catch(() => addLog('Scan failed', 'err'));
  }

  // ── NODE CONTROLS ──────────────────────────
  function canControl(node) {
    return systemEnabled && socket.connected && hardwareEnabled && hardwareMode !== 'demo' && !prototypeSimulation.enabled() &&
      nodeFreshness(node) === 'online' && node.test_mode === 'active' && node.reported_armed;
  }

  function controlMode(node) {
    if (!systemEnabled) return 'System off';
    if (!node || !socket.connected) return 'Unknown';
    if (nodeFreshness(node) !== 'online') return node.connected ? 'Stale' : 'Offline';
    if (!hardwareEnabled) return 'Hardware off';
    if (node.control_protocol !== 3) return 'Firmware required';
    if (node.test_mode !== 'active') return 'Waiting';
    return node.override ? 'Manual override' : 'Auto';
  }

  function showControlMode(el, node) {
    const mode = controlMode(node);
    el.dataset.mode = mode;
    const active = mode === 'Auto' || mode === 'Manual override';
    const sign = active ? node.reported_sign : null;
    el.dataset.sign = sign || '';
    el.textContent = active ? mode + ' · ' + (sign || 'Unknown') +
      (node.sign_acknowledged ? '' : ' · Pending') : mode;
  }

  function controlDetail(node) {
    if (!node || !socket.connected || nodeFreshness(node) !== 'online') return 'Waiting for fresh telemetry';
    if (!systemEnabled) return node.system_on === false ? 'Off acknowledged' : 'Off requested · Awaiting node';
    if (!hardwareEnabled) return 'Physical control disabled';
    if (node.control_protocol !== 3) return 'Requires ESP32 protocol 3';
    if (node.test_mode === 'disabled' && node.override) return 'Disarmed - Check the node before resuming ' + node.override_command;
    if (node.test_mode === 'disabled') return 'Disarmed · switch hardware off and on after checking the node';
    if (node.test_mode !== 'active') return 'Waiting for device readiness';
    const destination = node.destination ? ' to ' + destinationLabel(node.destination) : '';
    const ack = node.sign_acknowledged ? 'Acknowledged' : 'Awaiting acknowledgment';
    const audio = !node.audio_ready ? ' · Audio unavailable' : node.sound_pending ? ' · Audio pending' : '';
    const request = node.current_sign === 'CROSS' ? 'Red cross + Go down' : node.current_sign;
    return node.decision + destination + ' · Requested ' + request + ' · ' + ack + audio;
  }

  function setCommandAvailability(container, node) {
    container?.querySelectorAll('button').forEach(button => {
      button.disabled = !canControl(node) ||
        (button.getAttribute('onclick')?.startsWith('playSound') && !node.audio_ready);
    });
  }

  function updateSupervisedStatus(node) {
    const status = document.getElementById('test-status-' + node.id);
    if (!status) return;
    status.textContent = controlDetail(node);
    setCommandAvailability(status.closest('.node-test-controls'), node);
    const badge = document.getElementById('mode-badge-' + node.id);
    badge.className = 'control-mode';
    showControlMode(badge, node);
  }

  function renderSystemPower() {
    document.body.classList.toggle('system-off', !systemEnabled);
    document.getElementById('system-switch').setAttribute('aria-checked', String(systemEnabled));
    document.getElementById('system-label').textContent = systemEnabled ? 'System on' : 'System off';
    document.getElementById('system-message').textContent = systemEnabled ? '' :
      'Signs and imaging paused';
    liveRouteControl.disabled = !systemEnabled || prototypeSimulation.enabled();
  }

  function applySystemPower(state) {
    const changed = systemEnabled !== state.enabled;
    systemEnabled = state.enabled;
    if (!systemEnabled) hardwareEnabled = false;
    renderSystemPower();
    renderHardwareSwitch();
    if (!changed) return;
    stopOverviewStreams();
    document.querySelectorAll('.thermal-feed, .camera-feed').forEach(img => {
      img.removeAttribute('src');
      delete img.dataset.started;
    });
    overviewCameras.forEach(camera => {
      if (cameraCards[camera.id]) updateCameraCard({...camera, stale:true});
    });
    updatePrototypeSource();
    scheduleOverviewRender();
  }

  async function changeSystemPower() {
    const button = document.getElementById('system-switch');
    button.disabled = true;
    try {
      const response = await fetch('/api/system-power', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({enabled: !systemEnabled})
      });
      if (!response.ok) throw new Error('Power change failed');
      applySystemPower(await response.json());
    } catch (error) {
      document.getElementById('system-message').textContent = 'Power unconfirmed · Check server';
    } finally {
      button.disabled = false;
    }
  }

  const passagePanel = document.getElementById('passage-panel');
  const passageButton = document.getElementById('passage-submit');
  const passageList = document.getElementById('passage-list');
  const passageFeedback = document.getElementById('passage-feedback');
  let passageBusy = false;
  function reportsEnabled() {
    return systemEnabled && hardwareEnabled && hardwareMode !== 'demo' && socket.connected && !switchingHardware && !prototypeSimulation.enabled();
  }
  async function refreshPassages(write = false) {
    if (!reportsEnabled() || !passagePanel.open || passageBusy) return;
    const select = document.getElementById('passage-edge');
    const edge = select.value;
    const state = document.getElementById('passage-state').value;
    if (write && !confirm(select.selectedOptions[0].textContent + ' — ' +
        (state === 'clear' ? 'I checked the entire passage and confirm it is clear.' :
         state === 'unknown' ? 'Withdraw this report and return to sensor evidence?' : state + '?'))) return;
    passageBusy = true;
    passageButton.disabled = true;
    try {
      const response = await fetch('/api/hardware-control/passages', write ? {
        method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({edge,state})
      } : {cache:'no-store'});
      const data = await response.json();
      if (!response.ok) throw Error(data.error);
      if (!reportsEnabled()) return;
      if (write) passageFeedback.textContent = state === 'clear' && data[edge].state !== 'clear'
        ? 'Clearance rejected due to conflicting evidence.' : 'Updated ' + select.querySelector('option[value="' + edge + '"]').textContent;
      passageList.replaceChildren(...Array.from(select.options, option => {
        const row = document.createElement('li');
        const p = data[option.value];
        row.textContent = option.textContent + ' · ' + p.state +
          (p.operator ? ' (operator' + (p.seconds ? ', ' + Math.ceil(p.seconds) + ' s' : '') + ')' : '');
        return row;
      }));
    } catch (error) {
      passageList.replaceChildren();
      passageFeedback.textContent = error.message;
    } finally {
      passageBusy = false;
      passageButton.disabled = !reportsEnabled();
    }
  }
  passageButton.addEventListener('click', () => refreshPassages(true));
  passagePanel.addEventListener('toggle', () => refreshPassages());
  setInterval(() => refreshPassages(), 1000);

  const demoSend = document.getElementById('demo-send');
  const demoStop = document.getElementById('demo-stop');
  const demoStatus = document.getElementById('demo-status');
  let demoBusy = false, demoNote = '', demoUntil = 0, demoFrame = null;

  function renderDemo() {
    const testing = hardwareMode === 'demo';
    const frame = prototypeSimulation.demoFrame();
    const connected = socket.connected && systemEnabled;
    demoSend.disabled = demoBusy || !connected || !frame || switchingHardware || (hardwareEnabled && !testing);
    demoStop.disabled = !socket.connected || (!testing && !demoBusy);
    const seconds = Math.max(0,Math.ceil((demoUntil-Date.now())/1000));
    const message = !socket.connected ? 'Disconnected. Board status unknown.' :
      testing ? 'Hardware test active' + (seconds ? ' ('+seconds+' s)' : '') + '. Edits stay in preview until sent.' :
      hardwareEnabled ? 'Disable live hardware control before a bench test.' :
      !systemEnabled ? 'Turn the system on to test the signs.' :
      !simEnabled.checked ? 'Enable simulation to edit readings.' :
      document.getElementById('sim-algorithm').value !== 'graph' ? 'Choose Hazard-aware graph to send a validation case.' :
      'Preview only. Send a snapshot to isolated test boards for up to 60 seconds.';
    demoStatus.textContent = message + ' ' + demoNote;
    for (const cell of document.querySelectorAll('[data-board]')) {
      const id = cell.dataset.board, n = overviewNodes[id];
      const online = socket.connected && n && nodeFreshness(n)==='online';
      cell.textContent = !online ? 'Offline' : !testing ? n.reported_sign || 'Idle' :
        demoFrame && !demoFrame.targets.includes(id) ? 'Skipped' :
        n.test_mode==='disabled' ? 'Disarmed' :
        n.sign_acknowledged && (!demoFrame || demoFrame.preview[id]===n.reported_sign) ?
          n.reported_sign+' confirmed' : 'Pending';
    }
  }
  demoSend.onclick = () => {
    const frame = prototypeSimulation.demoFrame();
    if (!frame || demoSend.disabled) return;
    const summary = Object.entries(frame.preview).map(([id,v])=>id.slice(-2)+' '+v).join(' / ');
    if (!confirm('Isolated prototype boards only. Signs and audio may activate for 60 seconds. Never use for occupied evacuation paths. Send to ready boards? '+summary)) return;
    demoBusy=true;
    demoNote='Waiting for server...';
    renderDemo();
    socket.timeout(5000).emit('start_sign_demo', {...frame,bench_confirmed:true}, (err,res)=>{
      demoBusy=false;
      demoNote=err ? 'Request unconfirmed. Check boards.' : res.error || '';
      if (res?.targets) {
        demoUntil=Date.now()+60000;
        demoFrame={targets:res.targets,preview:frame.preview};
        demoNote=res.targets.length+' of 5 boards selected.';
      }
      renderDemo();
    });
  };
  function stopDemo() {
    if (socket.connected && (hardwareMode==='demo'||demoBusy)) socket.emit('stop_sign_demo');
  }
  demoStop.onclick=stopDemo;
  simEnabled.addEventListener('change',()=>{if (!simEnabled.checked) stopDemo();});
  window.addEventListener('pagehide',stopDemo);
  setInterval(()=>{if (previewTab==='simulation') renderDemo();},1000);

  function renderHardwareSwitch() {
    const toggle = document.getElementById('hardware-switch');
    const mode = document.getElementById('hardware-mode');
    if (hardwareEnabled) mode.value = hardwareMode;
    toggle.checked = hardwareEnabled;
    const simulation = prototypeSimulation.enabled();
    toggle.disabled = switchingHardware || ((!systemEnabled || !socket.connected || simulation) && !hardwareEnabled);
    mode.disabled = hardwareEnabled || toggle.disabled;
    prototypeSimulation.setHardwareLock((hardwareEnabled && hardwareMode !== 'demo') || switchingHardware);
    renderDemo();
    passageButton.disabled = passageBusy || !reportsEnabled();
    if (!reportsEnabled()) {
      passageList.replaceChildren();
      passageFeedback.textContent = '';
    }
    document.getElementById('hardware-status').textContent = !systemEnabled
      ? 'System off · Hardware must be enabled separately'
      : !socket.connected
      ? 'Server connection unavailable. Hardware state unknown.'
      : hardwareMode === 'demo' ? 'Bench test active. Turn off to disarm.'
      : hardwareEnabled ? 'On · ' + (hardwareMode === 'v5' ? 'Verified PPO V5' : 'Deterministic live routing') + ' · Uncertain routes hold STOP.'
      : simulation ? 'Off · Exit simulation or replay before enabling hardware.' : 'Off · Monitoring only';
  }

  function applyHardwareStatus(state) {
    if (hardwareMode==='demo' && !state.enabled) {
      demoFrame=null;
      demoUntil=0;
      demoNote=state.unconfirmed?.length ? 'Check disarm on '+state.unconfirmed.join(', ') : 'Test ended. Verify board states.';
    }
    hardwareEnabled = state.enabled;
    hardwareMode = state.mode || 'graph';
    document.getElementById('hardware-mode').value = hardwareMode;
    renderSystemPower();
    renderHardwareSwitch();
    scheduleOverviewRender();
  }

  async function changeHardware(toggle) {
    const enabled = toggle.checked;
    const selector = document.getElementById('hardware-mode');
    const mode = selector.value;
    if (enabled && prototypeSimulation.enabled()) {
      renderHardwareSwitch();
      return;
    }
    if (enabled && !window.confirm('Enable ' + selector.selectedOptions[0].textContent + ' for a supervised hardware test? Physical signs and audio may activate. Unknown routes request STOP.')) {
      renderHardwareSwitch();
      return;
    }
    switchingHardware = true;
    renderHardwareSwitch();
    let errorMessage = '';
    try {
      const response = await fetch('/api/hardware-control', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({enabled, mode})
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || 'Request failed');
      applyHardwareStatus(result);
      if (result.unconfirmed?.length) errorMessage = 'Disarm unconfirmed for ' + result.unconfirmed.join(', ');
    } catch (error) {
      errorMessage = 'Hardware state unconfirmed. Refresh to check. ' + error.message;
    } finally {
      switchingHardware = false;
      renderHardwareSwitch();
      if (errorMessage) document.getElementById('hardware-status').textContent = errorMessage;
    }
  }

  function reportCommandResult(description, result) {
    if (!result || !result.results || !Object.keys(result.results).length ||
        Object.values(result.results).some(sent => !sent)) {
      addLog(`${description}: some or all commands were not sent; check hardware control and node readiness`, 'err');
    } else {
      addLog(`${description}: sent; physical state unconfirmed`, 'cmd');
    }
  }
  function sendControl(event, nodeId, payload, description) {
    if (!systemEnabled || !socket.connected || !hardwareEnabled || prototypeSimulation.enabled()) return;
    if (nodeId !== 'all' && !canControl(overviewNodes[nodeId])) return;
    socket.timeout(5000).emit(event, {node_id: nodeId, ...payload},
      (error, result) => reportCommandResult(description, error ? null : result));
  }
  function resumeOverride(nodeId) {
    const command = overviewNodes[nodeId]?.override_command;
    if (!command || !socket.connected || prototypeSimulation.enabled() ||
        !window.confirm('Re-arm ' + nodeId + ' and resume ' + command + '?')) return;
    socket.timeout(5000).emit('resume_override', {node_id: nodeId, command},
      (error, result) => reportCommandResult('Re-arm ' + nodeId, error ? null : result));
  }
  function sendCommand(nodeId, command) {
    sendControl('send_command', nodeId, {command}, 'Override ' + nodeId + ' ' + command);
  }
  function playSound(nodeId, track) {
    sendControl('play_sound', nodeId, {track}, 'Audio ' + nodeId + ' ' + track);
  }
  function clearOverride(nodeId) {
    sendControl('clear_override', nodeId, {}, 'Auto ' + nodeId);
  }
  function broadcastAll(command) { sendCommand('all', command); }
  function clearAllOverrides() { clearOverride('all'); }

  // ── LOG ────────────────────────────────────
  function addLog(msg, type = '') {
    const log   = document.getElementById('log-output');
    const ts    = new Date().toLocaleTimeString('en-US', { hour12: false });
    const entry = document.createElement('div');
    const timestamp = document.createElement('span');
    entry.className = `log-entry ${type}`;
    timestamp.className = 'ts';
    timestamp.textContent = `[${ts}]`;
    entry.append(timestamp, document.createTextNode(msg));
    log.appendChild(entry);
    log.scrollTop = log.scrollHeight;
  }
  function clearLog() { document.getElementById('log-output').innerHTML = ''; }

  addLog('GaKuna dashboard loaded', 'conn');
</script>
</body>
</html>
"""

# ─────────────────────────────────────────────
# ENTRY POINT
# ─────────────────────────────────────────────
if __name__ == '__main__':
    marker_config = os.environ.get("GAKUNA_MARKERS_CONFIG")
    if not marker_config and os.path.isdir(MARKER_DIRECTORY) and reference_config(MARKER_DIRECTORY)[1]:
        marker_config = MARKER_DIRECTORY
    region_config = os.environ.get("GAKUNA_CAMERA_REGIONS")
    if region_config:
        CAMERA_REGIONS = load_camera_regions(region_config, cameras, EDGE_IDS)
        if CAMERA_REGIONS and not marker_config:
            print("[CAM] No printed references yet. Mapped segments remain unknown.")
    # Surface bind failures before starting workers or advertising a working dashboard.
    node_listener = open_listener(PI_HOST, ESP32_SERVER_PORT, 20)
    try:
        camera_listener = open_listener("0.0.0.0", CAMERA_STREAM_PORT, 5)
    except RuntimeError:
        node_listener.close()
        raise
    threading.Thread(target=supervised_heartbeat_worker, name="supervised-heartbeat", daemon=True).start()
    if marker_config:
        threading.Thread(
            target=printed_marker_worker, args=(marker_config,),
            name="printed-marker-worker", daemon=True,
        ).start()
        print(f"[CAM] Fire / blockage prints: {len(CAMERA_REGIONS)} cameras mapped for live estimates")

    # TCP server for ESP32 nodes
    tcp_thread = threading.Thread(target=start_tcp_server, args=(node_listener,))
    tcp_thread.daemon = True
    tcp_thread.start()

    # TCP server for ESP32-CAM JPEG frames
    camera_stream_thread = threading.Thread(target=start_camera_stream_server, args=(camera_listener,))
    camera_stream_thread.daemon = True
    camera_stream_thread.start()

    # Device scanner
    scan_thread = threading.Thread(target=scan_devices_loop)
    scan_thread.daemon = True
    scan_thread.start()

    # Start camera detection threads
    for cam in camera_snapshot():
        start_camera_worker(cam)
        if cam.enabled:
            print(f"[CAM] Started detection for {cam.name}")

    print("=" * 50)
    print("  GaKuna Server Starting")
    print("=" * 50)
    print("  Dashboard:  http://127.0.0.1:8080")
    for address in sorted(LAN_ADDRESSES):
        print(f"  Laptop IP viewing: http://{address}:8080")
    print(f"  ESP32 TCP:  0.0.0.0:{ESP32_SERVER_PORT}")
    print(f"  ESP32-CAM stream: 0.0.0.0:{CAMERA_STREAM_PORT}")
    print(f"  Focal Len:  {FOCAL_LENGTH:.1f}px")
    print(f"  Cameras:    {len([c for c in camera_snapshot() if c.enabled])} active")
    print("=" * 50)

    socketio.run(app, host='0.0.0.0' if LAN_ADDRESSES else '127.0.0.1', port=8080, debug=False, allow_unsafe_werkzeug=True)
