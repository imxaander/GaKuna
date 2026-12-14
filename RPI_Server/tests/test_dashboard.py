import os
import json
import itertools
import socket
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch


DATABASE_DIRECTORY = tempfile.TemporaryDirectory(prefix="gakuna-dashboard-tests-")
os.environ["GAKUNA_DATABASE_PATH"] = str(Path(DATABASE_DIRECTORY.name) / "dashboard.db")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import GAKUNA_SERVER_V3 as server


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.client = server.app.test_client()

    def test_preview_sends_each_published_frame_once_per_viewer(self):
        node = server.NodeState({"id": "node_11", "name": "Test", "ip": "DHCP", "port": 5001})
        node.thermal_img = b"first"
        first_viewer = server.new_preview_frames(node, "thermal_img", 0.2)
        second_viewer = server.new_preview_frames(node, "thermal_img", 0.2)
        self.assertIn(b"first", next(first_viewer))
        self.assertIn(b"first", next(second_viewer))

        def publish_next(_interval):
            node.thermal_img = b"second"

        with patch.object(server.time, "sleep", side_effect=publish_next) as poll:
            self.assertIn(b"second", next(first_viewer))
            self.assertIn(b"second", next(second_viewer))
        self.assertEqual(poll.call_count, 2)

    def test_node_receiver_closes_overlong_telemetry(self):
        for terminator in (b"", b"\n"):
            with self.subTest(terminator=terminator):
                conn = Mock()
                chunks = [b"x" * 1024] * (server.MAX_NODE_MESSAGE_BYTES // 1024)
                conn.recv.side_effect = [*chunks, b"x" + terminator]
                with (
                    patch.object(server, "find_node_by_ip", return_value=None),
                    patch.object(server, "get_node") as lookup,
                ):
                    server.handle_esp32_connection(conn, ("127.0.0.1", 1))
                lookup.assert_not_called()
                conn.settimeout.assert_called_once_with(server.NODE_SOCKET_TIMEOUT_SECONDS)
                self.assertEqual(conn.recv.call_count, len(chunks) + 1)
                conn.close.assert_called_once()

    def tearDown(self):
        with closing(server.sqlite3.connect(server.DATABASE_PATH)) as database:
            with database:
                database.executemany(
                    "UPDATE dashboard_settings SET value = NULL WHERE key = ?",
                    [(key,) for key in server.ALERT_THRESHOLD_KEYS],
                )
        server.ALERT_THRESHOLDS = {
            key: None for key in server.ALERT_THRESHOLD_KEYS
        }

    def test_map_nodes_expose_new_telemetry_fields(self):
        response = self.client.get("/api/nodes")
        self.assertEqual(response.status_code, 200)

        nodes = {node["id"]: node for node in response.get_json()}
        mapped_ids = {marker["id"] for marker in server.FLOOR_MAP_NODES}
        self.assertTrue(mapped_ids <= set(nodes))
        for node_id in mapped_ids:
            self.assertIn("humidity", nodes[node_id])
            self.assertIn("firmware_version", nodes[node_id])
            self.assertIn("last_seen_epoch", nodes[node_id])
            self.assertIn("last_seen_age_seconds", nodes[node_id])

        cameras = self.client.get("/api/cameras")
        self.assertEqual(cameras.status_code, 200)
        self.assertTrue(cameras.get_json()[0]["stale"])

    def test_node_sensor_ages_are_independent_of_connection_telemetry(self):
        node = server.NodeState({"id": "node_11", "name": "Test", "ip": "DHCP", "port": 5001})
        node.connected = True
        node.last_seen_epoch = 99
        node.temperature_last_epoch = 98
        node.thermal_frame_last_epoch = 90
        with patch.object(server.time, "time", return_value=100):
            snapshot = node.to_dict()
        self.assertEqual(snapshot["last_seen_age_seconds"], 1)
        self.assertEqual(snapshot["temperature_age_seconds"], 2)
        self.assertEqual(snapshot["thermal_frame_age_seconds"], 10)

        node.temperature_last_epoch = None
        node.thermal_frame_last_epoch = None
        snapshot = node.to_dict()
        self.assertIsNone(snapshot["temperature_age_seconds"])
        self.assertIsNone(snapshot["thermal_frame_age_seconds"])

    def test_overview_renders_floor_plans_and_prototype_warning(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b"Prototype guidance", response.data)
        self.assertIn(b"not validated evacuation guidance", response.data)
        self.assertIn(b'id="building-model-canvas"', response.data)
        self.assertIn(b"function renderBuildingModel()", response.data)
        self.assertIn(b"function shortestBuildingRoute(startId)", response.data)
        self.assertIn(b"id=\"building-model-cutaway\"", response.data)
        self.assertIn(b"id=\"building-model-path\"", response.data)
        self.assertIn(b"id=\"building-path-status\"", response.data)
        self.assertIn(b"View original 2D floor plans", response.data)
        self.assertIn(b"Shift+drag to pan", response.data)
        for marker in server.FLOOR_MAP_NODES:
            self.assertIn(
                f'data-model-node-id="{marker["id"]}"'.encode(),
                response.data,
            )
        self.assertIn(b"edge-left", response.data)
        self.assertIn(b"edge-right", response.data)
        floor_one = self.client.get("/static/maps/floor-1.png")
        floor_two = self.client.get("/static/maps/floor-2.png")
        self.assertEqual(floor_one.status_code, 200)
        self.assertEqual(floor_two.status_code, 200)
        floor_one.close()
        floor_two.close()

    def test_simulated_routes_use_shared_graph_without_device_commands(self):
        state = {
            "timestamp": 100,
            "source": "simulated",
            "nodes": {},
            "segments": {"floor2_mid_stairs|node_22": "blocked"},
        }
        with patch.object(server.NodeState, "send_command") as send_command:
            response = self.client.post("/api/prototype/simulated-routes", json=state)
        self.assertEqual(response.status_code, 200)
        result = response.get_json()
        self.assertEqual(result["source"], "simulated")
        self.assertEqual(result["graph_version"], server.BUILDING_GRAPH["version"])
        self.assertNotIn("floor2_mid_stairs", result["routes"]["node_22"]["points"])
        send_command.assert_not_called()
        dashboard = self.client.get("/")
        self.assertIn(b"prototype-simulation.js", dashboard.data)
        self.assertIn(b"simulation-enabled", dashboard.data)
        self.assertIn(b"floor2_mid_stairs|node_22", dashboard.data)

    def test_simulated_routes_reject_live_and_invalid_inputs(self):
        state = {"timestamp": 100, "source": "live", "nodes": {}, "segments": {}}
        self.assertEqual(self.client.post("/api/prototype/simulated-routes", json=state).status_code, 400)
        state["source"] = "simulated"
        state["segments"] = {"invalid": "blocked"}
        response = self.client.post("/api/prototype/simulated-routes", json=state)
        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.get_json())

    def test_recording_persists_ordered_inputs_and_calculated_results(self):
        state = {
            "timestamp": 100, "source": "simulated", "nodes": {},
            "segments": {},
        }
        with patch.object(server.NodeState, "send_command") as send_command, \
                patch.object(server.NodeState, "send_sound") as send_sound:
            response = self.client.post("/api/prototype/recordings", json={"name": "Trial", "snapshot": state})
            self.assertEqual(response.status_code, 201)
            recording_id = response.get_json()["id"]
            state["segments"] = {"floor2_left_stairs|node_21": "blocked"}
            frame = {"sequence": 1, "elapsed_ms": 1250, "snapshot": state}
            response = self.client.post(f"/api/prototype/recordings/{recording_id}/frames", json=frame)
            self.assertEqual(response.status_code, 201)
            response = self.client.post(f"/api/prototype/recordings/{recording_id}/finish",
                                        json={"duration_ms": 2000})
            self.assertEqual(response.status_code, 200)
            response = self.client.get(f"/api/prototype/recordings/{recording_id}?download=1")
            self.assertIn("attachment", response.headers["Content-Disposition"])
            recording = response.get_json()
            self.assertEqual(recording["graph"], server.BUILDING_GRAPH)
            self.assertEqual(recording["duration_ms"], 2000)
            self.assertEqual([frame["elapsed_ms"] for frame in recording["frames"]], [0, 1250])
            self.assertEqual(recording["frames"][1]["snapshot"], state)
            self.assertEqual(recording["frames"][1]["result"]["edges"]["floor2_left_stairs|node_21"]["state"], "blocked")
            self.assertNotIn("floor2_left_stairs", recording["frames"][1]["result"]["routes"]["node_21"]["points"])
            self.assertEqual(self.client.post(f"/api/prototype/recordings/{recording_id}/frames", json=frame).status_code, 400)
            send_command.assert_not_called()
            send_sound.assert_not_called()
        self.assertIn(recording_id, [item["id"] for item in self.client.get("/api/prototype/recordings").get_json()])

    def test_recording_rejects_bad_frames_and_preserves_partial_recording(self):
        state = {"timestamp": 100, "source": "simulated", "nodes": {}, "segments": {}}
        self.assertEqual(self.client.post("/api/prototype/recordings",
                                          json={"name": "", "snapshot": state}).status_code, 400)
        response = self.client.post("/api/prototype/recordings", json={"name": "Partial", "snapshot": state})
        recording_id = response.get_json()["id"]
        url = f"/api/prototype/recordings/{recording_id}/frames"
        self.assertEqual(self.client.post(url, json={"sequence": 2, "elapsed_ms": 1, "snapshot": state}).status_code, 400)
        invalid = {**state, "source": "live"}
        self.assertEqual(self.client.post(url, json={"sequence": 1, "elapsed_ms": 1, "snapshot": invalid}).status_code, 400)
        self.assertEqual(self.client.post(url, json={"sequence": 1, "elapsed_ms": 10, "snapshot": state}).status_code, 201)
        self.assertEqual(self.client.post(url, json={"sequence": 2, "elapsed_ms": 9, "snapshot": state}).status_code, 400)
        self.assertEqual(self.client.post(f"/api/prototype/recordings/{recording_id}/finish",
                                          json={"duration_ms": 9}).status_code, 400)
        recording = self.client.get(f"/api/prototype/recordings/{recording_id}").get_json()
        self.assertIsNone(recording["finished_at"])
        self.assertEqual(len(recording["frames"]), 2)
        self.assertEqual(self.client.get("/api/prototype/recordings/99999999").status_code, 404)

    def test_recording_keeps_original_synthetic_camera_observations(self):
        camera = {"id": "test", "timestamp": 100,
                  "regions": [{"segment": "floor2_left_stairs|node_21",
                               "polygon": [[0, 0], [1, 0], [1, 1], [0, 1]]}],
                  "detections": [{"class": "BLOCKAGE",
                                  "polygon": [[0.1, 0.1], [0.4, 0.1], [0.4, 0.4], [0.1, 0.4]]}]}
        state = {"timestamp": 100, "source": "simulated", "nodes": {}, "segments": {},
                 "camera_observations": [camera]}
        recording_id = self.client.post("/api/prototype/recordings",
                                        json={"name": "Synthetic", "snapshot": state}).get_json()["id"]
        frame = self.client.get(f"/api/prototype/recordings/{recording_id}").get_json()["frames"][0]
        self.assertEqual(frame["snapshot"], state)
        self.assertEqual(frame["result"]["camera_simulation"]["segments"]["floor2_left_stairs|node_21"], "blocked")

    def test_synthetic_camera_pipeline_routes_and_never_controls_devices(self):
        edge = "floor2_left_stairs|node_21"
        polygon = [[0.1, 0.1], [0.4, 0.1], [0.4, 0.4], [0.1, 0.4]]
        state = {
            "timestamp": 100, "source": "simulated", "nodes": {}, "segments": {},
            "camera_observations": [{
                "id": "synthetic-1", "timestamp": 100,
                "regions": [{"segment": edge, "polygon": [[0, 0], [1, 0], [1, 1], [0, 1]]}],
                "detections": [{"class": "BLOCKAGE", "polygon": polygon}],
            }],
        }
        with patch.object(server.NodeState, "send_command") as send_command, \
                patch.object(server.NodeState, "send_sound") as send_sound:
            response = self.client.post("/api/prototype/simulated-routes", json=state)
            self.assertEqual(response.status_code, 200)
            result = response.get_json()
            self.assertEqual(result["edges"][edge]["state"], "blocked")
            self.assertNotIn("floor2_left_stairs", result["routes"]["node_21"]["points"])
            self.assertEqual(result["camera_simulation"]["markers"][0]["segment"], edge)
            state["camera_observations"][0]["detections"].append({"class": "FIRE", "polygon": polygon})
            result = self.client.post("/api/prototype/simulated-routes", json=state).get_json()
            self.assertEqual(result["edges"][edge]["state"], "blocked")
            self.assertEqual({marker["class"] for marker in result["camera_simulation"]["markers"]},
                             {"BLOCKAGE", "FIRE"})
            state["camera_observations"][0]["timestamp"] = 94
            result = self.client.post("/api/prototype/simulated-routes", json=state).get_json()
            self.assertEqual(result["edges"][edge]["state"], "unknown")
            self.assertEqual(result["camera_simulation"]["markers"], [])
            send_command.assert_not_called()
            send_sound.assert_not_called()
        state["segments"] = {edge: "clear"}
        self.assertEqual(self.client.post("/api/prototype/simulated-routes", json=state).status_code, 400)
        state["segments"] = {}
        state["camera_observations"][0]["detections"] = [None]
        self.assertEqual(self.client.post("/api/prototype/simulated-routes", json=state).status_code, 400)

    def test_live_routes_use_independent_reading_freshness_and_no_segments(self):
        node = server.NodeState({
            "id": "node_11", "name": "Test", "ip": "DHCP", "port": 5001,
        })
        node.connected = True
        node.temperature = 45
        node.temperature_last_epoch = time.time() - 6
        node.route_thermal = 80
        node.route_thermal_last_epoch = time.time()
        with patch.object(server, "node_snapshot", return_value=[node]), \
                patch.object(server.NodeState, "send_command") as send_command:
            response = self.client.get("/api/prototype/live-routes")
            result = response.get_json()
            self.assertEqual(result["source"], "live")
            self.assertEqual(result["nodes"]["node_11"]["score"], 1)
            self.assertTrue(result["nodes"]["node_11"]["partial"])
            self.assertTrue(all(edge["state"] == "unknown" for edge in result["edges"].values()))
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            node.connected = False
            result = self.client.get("/api/prototype/live-routes").get_json()
            self.assertIsNone(result["nodes"]["node_11"]["score"])
            send_command.assert_not_called()

    def test_invalid_fresh_samples_do_not_reuse_old_thermal_frame(self):
        node = server.NodeState({
            "id": "node_11", "name": "Test", "ip": "DHCP", "port": 5001,
        })
        payload = {
            "node_id": "node_11", "temp": -127, "thermal": -127,
            "thermal_frame": [30] * (server.THERMAL_W * server.THERMAL_H),
        }
        conn = Mock()
        conn.recv.side_effect = [(json.dumps(payload) + "\n").encode(), b""]
        with patch.object(server, "find_node_by_ip", return_value=None), \
                patch.object(server, "get_node", return_value=node), \
                patch.object(server, "camera_snapshot", return_value=[]), \
                patch.object(server, "render_thermal", return_value=(b"frame", 30, 30)), \
                patch.object(server.socketio, "emit"):
            server.handle_esp32_connection(conn, ("127.0.0.1", 1))
        self.assertIsNone(node.temperature_last_epoch)
        self.assertIsNone(node.route_thermal)
        self.assertIsNone(node.route_thermal_last_epoch)
        self.assertEqual(node.thermal_max, 30)

    def test_sensor_timestamps_are_independent_across_messages(self):
        node = server.NodeState({
            "id": "node_11", "name": "Test", "ip": "DHCP", "port": 5001,
        })
        conn = Mock()
        conn.recv.side_effect = [
            (json.dumps({"node_id": "node_11", "temp": 25, "thermal": 30}) + "\n").encode(),
            (json.dumps({"node_id": "node_11", "thermal": 50}) + "\n").encode(),
            b"",
        ]
        with patch.object(server, "find_node_by_ip", return_value=None), \
                patch.object(server, "get_node", return_value=node), \
                patch.object(server, "camera_snapshot", return_value=[]), \
                patch.object(server.socketio, "emit"), \
                patch.object(server.time, "time", side_effect=itertools.count(100)):
            server.handle_esp32_connection(conn, ("127.0.0.1", 1))
        self.assertEqual(node.temperature, 25)
        self.assertEqual(node.route_thermal, 50)
        self.assertLess(node.temperature_last_epoch, node.route_thermal_last_epoch)

    def test_printed_markers_expire_and_do_not_send_commands(self):
        cam = server.CameraState({
            "id": "cam_test", "name": "Test", "url": "", "node_id": "node_11", "enabled": True,
        })
        cam.marker_frame = server.np.zeros((50, 50, 3), dtype=server.np.uint8)
        cam.marker_frame_epoch = time.time()
        cam.marker_sequence = 1
        recognizer = Mock()
        recognizer.detect.return_value = [{"class": "FIRE", "reference": "fire"}]
        with patch.object(server, "MARKER_RECOGNIZER", recognizer), \
                patch.object(server.NodeState, "send_command") as send_command:
            server.process_printed_marker_frame(cam, recognizer)
            self.assertEqual(cam.to_dict()["printed_markers"]["status"], "matched")
            server.process_printed_marker_frame(cam, recognizer)
            recognizer.detect.assert_called_once()
            cam.marker_last_epoch = time.time() - 6
            self.assertEqual(cam.to_dict()["printed_markers"]["status"], "unknown")
            self.assertEqual(cam.to_dict()["printed_markers"]["detections"], [])
            send_command.assert_not_called()

    def test_supervised_test_requires_watchdog_and_fresh_acknowledgement(self):
        node = server.NodeState({
            "id": "node_11", "name": "Test", "ip": "DHCP", "port": 5001,
        })
        node.conn = Mock()
        node.connected = True
        node.last_seen_epoch = time.time()
        self.assertFalse(node.send_command("LEFT"))
        self.assertFalse(node.send_sound(1))
        self.assertIn("firmware", node.set_test_mode(True))
        node.conn.sendall.assert_not_called()

        node.update_control_report({"control_protocol": 1, "control_armed": False, "control_sign": "STOP"})
        self.assertIsNone(node.set_test_mode(True))
        self.assertEqual(node.test_mode, "pending")
        self.assertFalse(node.send_command("LEFT"))
        node.test_heartbeat()
        node.update_control_report({"control_protocol": 1, "control_armed": True, "control_sign": "STOP"})
        self.assertEqual(node.test_mode, "active")
        self.assertTrue(node.send_command("RIGHT"))
        self.assertTrue(node.send_sound(1))
        self.assertEqual([call.args[0] for call in node.conn.sendall.call_args_list],
                         [b"ARM_TEST\n", b"HEARTBEAT\n", b"RIGHT\n", b"PLAY:1\n"])

        node.update_control_report({"control_protocol": 1, "control_armed": False, "control_sign": "STOP"})
        self.assertEqual(node.test_mode, "disabled")
        self.assertFalse(node.send_command("LEFT"))
        self.assertIsNone(node.set_test_mode(True))
        self.assertIsNone(node.set_test_mode(False))
        self.assertEqual(node.conn.sendall.call_args.args[0], b"DISARM_TEST\n")

    def test_supervised_timeout_and_disconnect_do_not_rearm(self):
        node = server.NodeState({
            "id": "node_11", "name": "Test", "ip": "DHCP", "port": 5001,
        })
        node.conn = Mock()
        node.connected = True
        node.last_seen_epoch = time.time()
        node.update_control_report({"control_protocol": 1, "control_armed": False, "control_sign": "STOP"})
        self.assertIsNone(node.set_test_mode(True))
        node.test_pending_since = time.monotonic() - 6
        node.update_control_report({"control_protocol": 1, "control_armed": True, "control_sign": "STOP"})
        self.assertEqual(node.test_mode, "disabled")
        self.assertEqual(node.conn.sendall.call_args.args[0], b"DISARM_TEST\n")
        self.assertIn("disarmed", node.set_test_mode(True))

        node.update_control_report({"control_protocol": 1, "control_armed": False, "control_sign": "STOP"})
        self.assertIsNone(node.set_test_mode(True))
        node.update_control_report({"control_protocol": 1, "control_armed": True, "control_sign": "STOP"})
        node.last_seen_epoch = time.time() - 6
        self.assertFalse(node.send_command("LEFT"))
        node.test_heartbeat()
        self.assertEqual(node.test_mode, "disabled")
        self.assertEqual(node.conn.sendall.call_args.args[0], b"DISARM_TEST\n")

    def test_control_endpoints_reject_unarmed_commands(self):
        node = server.NodeState({
            "id": "node_11", "name": "Test", "ip": "DHCP", "port": 5001,
        })
        node.conn = Mock()
        node.connected = True
        node.last_seen_epoch = time.time()
        with patch.object(server, "get_node", return_value=node), \
                patch.object(server.socketio, "emit"):
            self.assertEqual(self.client.post("/api/command", json={"node_id": node.id, "command": "LEFT"}).status_code, 409)
            self.assertEqual(self.client.post("/api/sound", json={"node_id": node.id, "track": 1}).status_code, 409)
            self.assertEqual(self.client.post("/api/supervised-test", json={"node_id": node.id, "enabled": True}).status_code, 409)
            self.assertFalse(node.override)
            node.conn.sendall.assert_not_called()

    def test_supervised_handshake_over_node_connection(self):
        node = server.NodeState({
            "id": "node_11", "name": "Test", "ip": "DHCP", "port": 5001,
        })
        server_conn, device_conn = socket.socketpair()
        device_conn.settimeout(2)
        handler = threading.Thread(target=server.handle_esp32_connection, args=(server_conn, ("127.0.0.1", 1)))

        def telemetry(armed):
            device_conn.sendall((json.dumps({
                "node_id": node.id, "temp": 25, "control_protocol": 1,
                "control_armed": armed, "control_sign": "STOP",
            }) + "\n").encode())

        def wait_for(predicate):
            deadline = time.monotonic() + 2
            while not predicate() and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(predicate())

        with patch.object(server, "find_node_by_ip", return_value=None), \
                patch.object(server, "get_node", return_value=node), \
                patch.object(server, "camera_snapshot", return_value=[]), \
                patch.object(server.socketio, "emit"):
            handler.start()
            try:
                telemetry(False)
                wait_for(lambda: node.control_protocol == 1)
                response = self.client.post("/api/supervised-test", json={"node_id": node.id, "enabled": True})
                self.assertEqual(response.get_json()["test_mode"], "pending")
                self.assertEqual(device_conn.recv(128), b"ARM_TEST\n")
                telemetry(True)
                wait_for(lambda: node.test_mode == "active")
                self.assertEqual(device_conn.recv(128), b"LEFT\n")
                response = self.client.post("/api/command", json={"node_id": node.id, "command": "RIGHT"})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(device_conn.recv(128), b"RIGHT\n")
                telemetry(False)
                wait_for(lambda: node.test_mode == "disabled")
                self.assertEqual(self.client.post("/api/command", json={"node_id": node.id, "command": "LEFT"}).status_code, 409)
            finally:
                device_conn.close()
                handler.join(timeout=2)
                self.assertFalse(handler.is_alive())
        self.assertFalse(node.connected)

    def test_tcp_frame_uses_receipt_time_and_is_processed_once(self):
        cam = server.CameraState({
            "id": "cam_test", "name": "Test", "url": "", "node_id": "node_11", "enabled": True,
        })
        encoded, jpeg = server.cv2.imencode(".jpg", server.np.zeros((50, 50, 3), dtype=server.np.uint8))
        self.assertTrue(encoded)
        cam.tcp_frame = jpeg.tobytes()
        cam.tcp_seen = 100
        cam.tcp_sequence = 1
        with patch.object(server.time, "time", return_value=104):
            frame, timestamp = server.fetch_tcp_frame(cam)
            self.assertIsNotNone(frame)
            self.assertEqual(timestamp, 100)
            self.assertEqual(server.fetch_tcp_frame(cam), (None, None))
        cam.tcp_sequence = 2
        with patch.object(server.time, "time", return_value=106):
            self.assertEqual(server.fetch_tcp_frame(cam), (None, None))

    def test_printed_marker_errors_are_visible_and_old_results_cleared(self):
        cam = server.CameraState({
            "id": "cam_test", "name": "Test", "url": "", "node_id": "node_11", "enabled": True,
        })
        cam.marker_frame = server.np.zeros((50, 50, 3), dtype=server.np.uint8)
        cam.marker_frame_epoch = time.time()
        cam.marker_sequence = 1
        cam.marker_detections = [{"class": "CLEAR"}]
        recognizer = Mock()
        recognizer.detect.side_effect = ValueError("invalid test frame")
        with patch.object(server, "MARKER_RECOGNIZER", recognizer):
            server.process_printed_marker_frame(cam, recognizer)
            result = cam.to_dict()["printed_markers"]
        self.assertEqual(result["status"], "error")
        self.assertIn("invalid test frame", result["error"])
        self.assertEqual(result["detections"], [])

    def test_camera_toggle_discards_in_flight_marker_frames_and_results(self):
        cam = server.CameraState({
            "id": "cam_test", "name": "Test", "url": "", "node_id": "node_11", "enabled": True,
        })
        frame = server.np.zeros((50, 50, 3), dtype=server.np.uint8)
        recognizer = Mock()

        def toggle_during_frame(_frame):
            with cam.lock:
                cam.marker_generation += 2
            return False, 0, None, frame

        with patch.object(server, "MARKER_RECOGNIZER", recognizer), \
                patch.object(server, "fetch_tcp_frame", return_value=(frame, time.time())), \
                patch.object(server, "detect_blockage", side_effect=toggle_during_frame), \
                patch.object(server, "get_node", return_value=None), \
                patch.object(server.socketio, "emit"), \
                patch.object(server.time, "sleep", side_effect=RuntimeError("stop loop")):
            with self.assertRaisesRegex(RuntimeError, "stop loop"):
                server.camera_loop(cam)
        self.assertIsNone(cam.marker_frame)

        cam.marker_frame = frame
        cam.marker_frame_epoch = time.time()
        cam.marker_sequence = 1

        def toggle_during_recognition(_frame):
            with cam.lock:
                cam.marker_generation += 2
            return [{"class": "FIRE"}]

        recognizer.detect.side_effect = toggle_during_recognition
        server.process_printed_marker_frame(cam, recognizer)
        self.assertIsNone(cam.marker_detections)

    def test_threshold_pairs_must_be_complete_and_ordered(self):
        incomplete = self.client.post(
            "/api/settings/thresholds",
            json={"ambient_warning_c": 30},
        )
        self.assertEqual(incomplete.status_code, 400)

        reversed_pair = self.client.post(
            "/api/settings/thresholds",
            json={"thermal_warning_c": 60, "thermal_critical_c": 55},
        )
        self.assertEqual(reversed_pair.status_code, 400)

        valid = self.client.post(
            "/api/settings/thresholds",
            json={
                "ambient_warning_c": 30,
                "ambient_critical_c": 40,
                "thermal_warning_c": 60,
                "thermal_critical_c": 80,
            },
        )
        self.assertEqual(valid.status_code, 200)
        self.assertEqual(
            self.client.get("/api/settings/thresholds").get_json(),
            valid.get_json(),
        )
        out_of_range = self.client.post(
            "/api/settings/thresholds",
            json={"ambient_warning_c": 101, "ambient_critical_c": 110},
        )
        self.assertEqual(out_of_range.status_code, 400)

    def test_invalid_sensor_sentinel_is_not_reported_as_temperature(self):
        self.assertIsNone(server.valid_sensor_reading(-127.0))
        self.assertIsNone(server.valid_sensor_reading(float("nan")))
        self.assertIsNone(server.valid_sensor_reading(101, minimum=0, maximum=100))
        self.assertEqual(server.valid_sensor_reading(42.36), 42.4)

    def test_connected_node_with_old_telemetry_is_stale(self):
        node = server.NodeState({
            "id": "node_test",
            "name": "Test node",
            "ip": "DHCP",
            "port": server.ESP32_SERVER_PORT,
        })
        node.connected = True
        node.last_seen_epoch = time.time() - 6
        self.assertTrue(node.to_dict()["stale"])

    def test_seeded_node_and_camera_ids_migrate(self):
        original_database_path = server.DATABASE_PATH
        with tempfile.TemporaryDirectory(prefix="gakuna-legacy-test-") as directory:
            server.DATABASE_PATH = str(Path(directory) / "legacy.db")
            try:
                with closing(server.sqlite3.connect(server.DATABASE_PATH)) as database:
                    with database:
                        database.execute("""
                            CREATE TABLE node_registry (
                                id TEXT PRIMARY KEY, name TEXT NOT NULL,
                                ip TEXT NOT NULL, port INTEGER NOT NULL
                            )
                        """)
                        database.execute(
                            "INSERT INTO node_registry VALUES (?, ?, ?, ?)",
                            ("node_1", "Node 11 - Floor 1 Left", "DHCP", 5001),
                        )
                        database.execute("""
                            CREATE TABLE camera_registry (
                                id TEXT PRIMARY KEY, name TEXT NOT NULL, url TEXT,
                                node_id TEXT NOT NULL, enabled INTEGER NOT NULL
                            )
                        """)
                        database.execute(
                            "INSERT INTO camera_registry VALUES (?, ?, ?, ?, ?)",
                            ("cam_1", "Camera - Node 11", None, "node_1", 1),
                        )

                nodes = server.load_node_configs()
                cameras = server.load_camera_configs()
                self.assertIn("node_11", {node["id"] for node in nodes})
                self.assertNotIn("node_1", {node["id"] for node in nodes})
                self.assertEqual(cameras[0]["node_id"], "node_11")
            finally:
                server.DATABASE_PATH = original_database_path

    def test_legacy_node_slots_merge_and_camera_bindings_normalize(self):
        original_database_path = server.DATABASE_PATH
        with tempfile.TemporaryDirectory(prefix="gakuna-legacy-slots-") as directory:
            server.DATABASE_PATH = str(Path(directory) / "legacy.db")
            try:
                with closing(server.sqlite3.connect(server.DATABASE_PATH)) as database:
                    with database:
                        database.execute("""
                            CREATE TABLE node_registry (
                                id TEXT PRIMARY KEY, name TEXT NOT NULL,
                                ip TEXT NOT NULL, port INTEGER NOT NULL
                            )
                        """)
                        database.executemany(
                            "INSERT INTO node_registry VALUES (?, ?, ?, ?)",
                            [
                                ("node_3", "Node 13 - Floor 2", "192.168.1.30", 5030),
                                ("node_21", "Old Node 21", "DHCP", 5001),
                                ("node_4", "Node 14 - Floor 2", "192.168.1.40", 5040),
                                ("node_22", "Old Node 22", "192.168.1.22", 5001),
                            ],
                        )
                        database.execute("""
                            CREATE TABLE camera_registry (
                                id TEXT PRIMARY KEY, name TEXT NOT NULL, url TEXT,
                                node_id TEXT NOT NULL, enabled INTEGER NOT NULL
                            )
                        """)
                        database.executemany(
                            "INSERT INTO camera_registry VALUES (?, ?, ?, ?, ?)",
                            [
                                ("cam_1", "Cam 1", None, "node_1", 1),
                                ("cam_2", "Cam 2", None, "node_2", 1),
                                ("cam_3", "Cam 3", None, "node_1", 1),
                                ("cam_4", "Cam 4", None, "node_1", 1),
                            ],
                        )

                nodes = server.load_node_configs()
                cameras = server.load_camera_configs()
                nodes_by_id = {node["id"]: node for node in nodes}
                cameras_by_id = {camera["id"]: camera for camera in cameras}

                self.assertNotIn("node_3", nodes_by_id)
                self.assertNotIn("node_4", nodes_by_id)
                self.assertEqual(nodes_by_id["node_21"]["name"], "Node 21 - Floor 2 left end")
                self.assertEqual(nodes_by_id["node_21"]["ip"], "192.168.1.30")
                self.assertEqual(nodes_by_id["node_21"]["port"], 5030)
                self.assertEqual(nodes_by_id["node_22"]["name"], "Node 22 - Floor 2 middle")
                self.assertEqual(nodes_by_id["node_22"]["ip"], "192.168.1.22")
                self.assertIn("node_23", nodes_by_id)
                self.assertEqual(
                    {camera_id: camera["node_id"] for camera_id, camera in cameras_by_id.items()},
                    {
                        "cam_1": "node_11",
                        "cam_2": "node_12",
                        "cam_3": "node_21",
                        "cam_4": "node_22",
                        "cam_5": "node_23",
                    },
                )

                with closing(server.sqlite3.connect(server.DATABASE_PATH)) as database:
                    with database:
                        database.execute(
                            "UPDATE camera_registry SET node_id = ? WHERE id = ?",
                            ("node_12", "cam_3"),
                        )
                cameras = server.load_camera_configs()
                self.assertEqual(
                    {camera["id"]: camera["node_id"] for camera in cameras}["cam_3"],
                    "node_12",
                )
            finally:
                server.DATABASE_PATH = original_database_path

    def test_legacy_node_ids_resolve_to_canonical_slots(self):
        for legacy_id, canonical_id in server.LEGACY_NODE_ID_MAP.items():
            with self.subTest(legacy_id=legacy_id):
                self.assertIs(server.get_node(legacy_id), server.get_node(canonical_id))

        duplicate = self.client.post(
            "/api/nodes",
            json={"id": "node_5", "name": "Legacy fifth node"},
        )
        self.assertEqual(duplicate.status_code, 409)

        invalid_camera = self.client.post(
            "/api/cameras",
            json={"id": ["invalid"], "name": "Invalid camera", "node_id": "node_1"},
        )
        self.assertEqual(invalid_camera.status_code, 400)


if __name__ == "__main__":
    unittest.main()
