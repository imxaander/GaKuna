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
    def test_sign_demo_checks_preview_sends_and_disarms(self):
        node = server.NodeState({"id":"node_11", "name":"Bench", "ip":"DHCP", "port":5001})
        node.conn = Mock()
        node.connected = True
        node.last_seen_epoch = time.time()
        report = dict(control_protocol=3, system_on=True, control_armed=False, control_sign="STOP",
                      audio_ready=True, sign_ack=0, sound_ack=0)
        node.update_control_report(report)
        snapshot = dict(source="simulated", timestamp=100,
                        nodes={k:dict(air=dict(value=25,timestamp=100), thermal=dict(value=30,timestamp=100))
                               for k in server.SIGN_PREVIEW_MAP},
                        segments={k:"clear" for k in server.EDGE_IDS})
        frame = dict(bench_confirmed=True, snapshot=snapshot, preview={})
        with patch.multiple(server, nodes={node.id:node}, system_enabled=True, hardware_enabled=False,
                            hardware_mode="graph", demo_session=None), patch.object(server.socketio, "emit"), \
             patch.object(server, "live_route_estimate") as live, \
             server.app.test_request_context("/", environ_base={"REMOTE_ADDR":"127.0.0.1"}):
            server.request.sid = "bench"
            self.assertIn("error",server.start_sign_demo(frame))
            node.conn.sendall.assert_not_called()
            frame["preview"] = server.demo_signs(snapshot)
            self.assertEqual(server.start_sign_demo(frame)["targets"],[node.id])
            node.conn.sendall.assert_called_with(b"ARM_TEST\n")
            node.update_control_report(dict(report,control_armed=True))
            server.control_cycle()
            node.conn.sendall.assert_called_with(b"SET:1:LEFT\n")
            self.assertFalse(node.send_command("RIGHT"))
            self.assertFalse(node.send_sound(1))
            server.request.sid = "other"
            self.assertIn("error",server.start_sign_demo(frame))
            server.end_socket_demo()
            self.assertTrue(server.hardware_enabled)
            server.request.sid = "bench"
            for seq, state, expected in [(2,"blocked","STOP"),(3,"unknown","OFF")]:
                snapshot["segments"]["floor1_exit|floor1_hall_mid"] = state
                frame["preview"] = server.demo_signs(snapshot)
                self.assertIn("targets",server.start_sign_demo(frame))
                server.control_cycle()
                node.conn.sendall.assert_called_with(f"SET:{seq}:{expected}\n".encode())
            server.demo_session["until"] = 0
            server.control_cycle()
            node.conn.sendall.assert_called_with(b"DISARM_TEST\n")
            self.assertFalse(server.hardware_enabled)
            live.assert_not_called()
            node.update_control_report(report)
            self.assertIn("targets",server.start_sign_demo(frame))
            server.end_socket_demo()
            self.assertFalse(server.hardware_enabled)
            self.assertIsNone(server.demo_session)

    @patch.object(server, "LAN_ADDRESSES", {"192.168.7.54"})
    def test_lan_viewing(self):
        options = dict(base_url="http://192.168.7.54:8080", environ_base={"REMOTE_ADDR": "192.168.7.54"})
        self.assertEqual(self.client.get("/", **options).status_code, 200)
        self.assertEqual(self.client.get("/socket.io/?EIO=4&transport=polling", **options).status_code, 200)
        self.assertEqual(self.client.post("/api/command", **options).status_code, 403)
        with server.app.test_request_context("/", **options):
            self.assertIn("error", server.on_send_command(None))
        options["environ_base"]["REMOTE_ADDR"] = "192.168.7.20"
        self.assertEqual(self.client.get("/", **options).status_code, 403)

    def test_occupied_device_port_fails_before_startup(self):
        with server.open_listener("127.0.0.1", 0, 1) as first:
            port = first.getsockname()[1]
            with self.assertRaisesRegex(RuntimeError, str(port)):
                server.open_listener("127.0.0.1", port, 1)

    def test_dashboard_boundary_includes_socket_transport(self):
        for path in ("/", "/api/nodes", "/socket.io/?EIO=4&transport=polling"):
            for options in (dict(environ_base={"REMOTE_ADDR":"192.0.2.10"}),
                            dict(headers={"Origin":"http://example.invalid"}),
                            dict(headers={"Host":"example.invalid"})):
                self.assertEqual(self.client.get(path, **options).status_code, 403)
        self.assertEqual(self.client.get("/", base_url="http://127.0.0.1:8080").status_code, 200)
        self.assertEqual(self.client.post("/api/command", json={"command": 2}).status_code, 400)
        self.assertEqual(server.on_send_command(None)["results"], {})

    @patch.object(server, "system_enabled", True)
    @patch.object(server, "hardware_enabled", False)
    def test_five_node_session_no_implicit_rearm(self):
        fleet = {}
        report = dict(control_protocol=3, system_on=True, control_armed=False, control_sign="STOP",
                      audio_ready=True, sign_ack=0, sound_ack=0)
        for key in server.THERMAL_INSTALLED:
            node = server.NodeState(dict(id=key, name=key, ip="DHCP", port=5001))
            node.connected, node.conn, node.last_seen_epoch = True, Mock(), time.time()
            node.update_control_report(report)
            fleet[key] = node
        with (patch.object(server, "nodes", fleet), patch.object(server.socketio, "emit"),
              patch.object(server, "live_route_estimate", return_value={"valid_for_seconds":0})):
            self.client.post("/api/hardware-control", json={"enabled":True})
            for node in fleet.values():
                node.conn.sendall.assert_called_once_with(b"ARM_TEST\n")
                node.update_control_report(dict(report, control_armed=True))
            server.control_cycle()
            for node in fleet.values():
                node.conn.sendall.assert_called_with(b"SET:1:STOP\n")
                node.update_control_report(dict(report, control_armed=True, sign_ack=1))
            failed = fleet["node_23"]
            failed.last_seen_epoch -= 6
            server.control_cycle()
            failed.conn.sendall.assert_called_with(b"DISARM_TEST\n")
            failed.last_seen_epoch = time.time()
            failed.update_control_report(report)
            failed.conn.sendall.reset_mock()
            server.control_cycle()
            self.client.post("/api/hardware-control", json={"enabled":True})
            failed.conn.sendall.assert_not_called()
            self.assertEqual(sum(bool(n.ready()) for n in fleet.values()), 4)
            self.client.post("/api/hardware-control", json={"enabled":False})
            self.client.post("/api/hardware-control", json={"enabled":True})
            failed.conn.sendall.assert_called_once_with(b"ARM_TEST\n")

    def test_joint_sign_results(self):
        import importlib.util
        import csv
        if not importlib.util.find_spec("onnx"):
            self.skipTest("Optional ONNX dependency unavailable")
        folder = Path(__file__).resolve().parents[2] / "UnitySimulation/Artifacts"
        cases = json.loads((folder / "v3b-test.json").read_bytes())
        with (folder / "v3b-signs.csv").open() as stream:
            expected = [r for r in csv.DictReader(stream) if r["policy"] == "B41209"]
        self.assertEqual(len(expected), 40)
        for i in (0, 1, 10, 11):
            response = self.client.post("/api/prototype/ppo-comparison", json=cases[i]["snapshot"])
            self.assertEqual(response.status_code, 200)
            plan = response.get_json()["coordinated"]
            self.assertEqual(plan["proposal"], [expected[i][n] for n in plan["nodes"]])
            self.assertEqual(plan["accepted"], expected[i]["accepted"] == "True")
            self.assertEqual(plan["selected"], plan["proposal"] if plan["accepted"] else plan["reference"])

    def test_v5_matches_archived_first_frames_without_substitution(self):
        import importlib.util
        import csv
        if not importlib.util.find_spec("onnx"):
            self.skipTest("Optional ONNX dependency unavailable")
        folder = Path(__file__).resolve().parents[2] / "UnitySimulation/Artifacts"
        cases = json.loads((folder / "v5-pairs.json").read_bytes())
        with (folder / "v5-41209-frames.csv").open() as stream:
            rows = [row for row in csv.DictReader(stream)
                    if row["method"] == "V5" and row["group"] != "legacy" and row["frame"] == "0"]
        self.assertEqual(len(rows), 100)
        for i in (0, 1, 4, 5, 6, 7, 18, 19):
            snapshot = cases[i]["frames"][0]
            data = self.client.post("/api/prototype/ppo-comparison", json=snapshot).get_json()
            plan = data["v5"]
            self.assertEqual(plan["proposal"], rows[i]["actions"].split())
            self.assertEqual(plan["reference"], rows[i]["reference"].split())
            self.assertEqual(plan["states"], rows[i]["states"].split())
            self.assertEqual(plan["provisional"], cases[i]["ambient"])
            self.assertNotIn("selected", plan)
            self.assertIsNone(plan["previous"])
            for node, path in plan["proposal_paths"].items():
                self.assertEqual(path[0], node)
                if plan["provisional"]:
                    self.assertIsNone(plan["proposal_travel"][node]["exposure_score_s"])

    def test_v61_two_frame_parity_and_isolation(self):
        import csv
        import importlib.util
        if not importlib.util.find_spec("onnx"):
            self.skipTest("Optional ONNX dependency unavailable")
        import ppo_policy
        folder = Path(__file__).resolve().parents[2] / "UnitySimulation/Artifacts"
        cases = json.loads((folder / "operational-test.json").read_bytes())["cases"]
        with (folder / "final-V61-41209.csv").open() as f:
            truth = {(r["profile"],r["case"]):r for r in csv.DictReader(f)}
        url = "/api/prototype/ppo-comparison"
        for profile in ("full", "installed"):
            for case in cases:
                if case["category"] != "dynamic":
                    continue
                old, current = json.loads(json.dumps(case["frames"]))
                if profile == "installed":
                    for frame in (old,current):
                        for n,d in frame["nodes"].items():
                            if n != "node_23":
                                d.pop("thermal",None)
                plan = ppo_policy.compare_v61(current, server.THERMAL_INSTALLED, old)
                expected = truth[profile,case["id"]]
                self.assertEqual(" ".join(plan["previous"]),expected["initial"])
                self.assertEqual(" ".join(plan["proposal"]),expected["revised"])
                self.assertNotIn("selected",plan)
        result = self.client.post(url,json=dict(current,v61_previous=old)).get_json()["v61"]
        self.assertEqual(result["proposal"], list(plan["proposal"]))
        self.assertEqual(result["ambient_nodes"], ["node_11","node_12","node_21","node_22"])
        self.assertIsNone(self.client.post(url,json=current).get_json()["v61"]["previous"])
        for bad in (current,dict(old,source="live"),dict(old,actions=[])):
            self.assertEqual(self.client.post(url,json=dict(current,v61_previous=bad)).status_code,400)
        self.assertEqual(self.client.post('/api/hardware-control',json=dict(enabled=True,mode='v61')).status_code,400)

    def test_ppo_comparison(self):
        import importlib.util
        if not importlib.util.find_spec("onnx"):
            self.skipTest("Optional ONNX dependency unavailable")
        root = Path(__file__).resolve().parents[2]
        archive = json.loads((root / "simulation-evaluation-held-out.json").read_text())
        saved = json.loads((root / "UnitySimulation/Artifacts/ppo-held-out.json").read_text())
        v2 = root / "UnitySimulation/Artifacts/v2-report.json"
        if v2.exists():
            expected = json.loads(v2.read_bytes())
            paths = {(r["case"], r["start"]): r["points"] for r in expected["regression"]["rows"]
                     if r["policy"] == "41209"}
        url = "/api/prototype/ppo-comparison"
        self.assertEqual(self.client.post(url, json={"source": "live"}).status_code, 400)
        for case in archive["runs"]:
            response = self.client.post(url, json=case["snapshot"])
            self.assertEqual(response.status_code, 200)
            report = response.get_json()
            self.assertEqual(report["model_sha256"], saved["model_sha256"])
            for row in saved["ppo"]:
                if row["case"] == case["id"]:
                    pair = report["rows"][row["start"]]
                    if v2.exists():
                        self.assertEqual(report["v2_sha256"], expected["models"]["41209"])
                        self.assertEqual(pair["v2"]["points"], paths[case["id"], row["start"]])
                    self.assertEqual(pair["ppo"]["points"], row["points"])
                    self.assertEqual(pair["ppo"]["outcome"], row["outcome"])
                    self.assertEqual(pair["graph"]["points"],
                                     case["routing_result"]["routes"][row["start"]]["points"])

    def setUp(self):
        self.client = server.app.test_client()

    def test_clean_camera_download_and_stream(self):
        cam = server.CameraState(dict(id="cam_1", name="Test", url="", node_id="node_11", enabled=True))
        jpeg = server.cv2.imencode(".jpg", server.np.zeros((32, 32, 3), server.np.uint8))[1].tobytes()
        cam.tcp_frame, cam.tcp_seen, cam.tcp_sequence = jpeg, time.time(), 1
        cam.latest_frame = b"annotated"
        url = "/api/camera/cam_1/snapshot"
        with patch.object(server, "cameras", {cam.id: cam}), patch.object(server, "system_enabled", True):
            self.assertEqual(self.client.get(url).status_code, 503)
            server.fetch_tcp_frame(cam)
            response = self.client.get(url)
            self.assertEqual(response.data, jpeg)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            with self.client.get("/api/camera/cam_1/feed?raw=1") as stream:
                self.assertIn(jpeg, next(iter(stream.response)))
            cam.enabled = False
            self.assertEqual(self.client.get(url).status_code, 503)
            cam.enabled = True
            with patch.object(server, "system_enabled", False):
                self.assertEqual(self.client.get(url).status_code, 503)
            cam.raw_seen -= 6
            self.assertEqual(self.client.get(url).status_code, 503)

    def test_main_switch_clears_outputs_images_and_overrides(self):
        node = server.NodeState(dict(id="node_11", name="Test", ip="DHCP", port=5001))
        node.conn, node.connected, node.override = Mock(), True, True
        node.thermal_img, node.route_thermal = b"thermal", 32
        node.test_mode, node.control_protocol, node.system_on = "active", 3, True
        node.reported_armed, node.last_seen_epoch = True, time.time()
        cam = server.CameraState(dict(id="cam_1", name="Test", url="", node_id=node.id, enabled=True))
        stream = Mock()
        cam.stream_connections.add(stream)
        cam.latest_frame = cam.tcp_frame = b"old"
        cam.marker_detections = [{"class": "BLOCKAGE"}]
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(server, "DATABASE_PATH", str(Path(directory) / "system.db")), \
                patch.object(server, "system_enabled", True), patch.object(server, "hardware_enabled", True), \
                patch.object(server, "nodes", {node.id: node}), patch.object(server, "cameras", {cam.id: cam}), \
                patch.object(server.socketio, "emit"):
            self.assertTrue(server.system_setting())
            response = self.client.post("/api/system-power", json={"enabled": False})
            self.assertFalse(response.get_json()["enabled"])
            self.assertFalse(server.system_setting())
            node.conn.sendall.assert_called_once_with(b"SYSTEM_OFF\n")
            stream.sendall.assert_called_once_with(b"0")
            self.assertFalse(node.override)
            self.assertFalse(node.send_command("LEFT"))
            self.assertFalse(node.send_sound(1))
            self.assertIsNone(cam.latest_frame)
            self.assertIsNone(cam.tcp_frame)
            self.assertIsNone(cam.marker_detections)
            self.assertIsNone(node.thermal_img)
            self.assertIsNone(node.route_thermal)
            self.assertEqual(self.client.get("/api/prototype/live-routes").status_code, 503)
            self.assertEqual(self.client.post("/api/hardware-control", json={"enabled": True}).status_code, 409)
            with patch.object(server, "live_route_estimate") as estimate:
                server.control_cycle()
                estimate.assert_not_called()
            self.client.post("/api/system-power", json={"enabled": True})
            self.assertTrue(server.system_setting())
            stream.sendall.assert_called_with(b"1")
            node.conn.sendall.assert_called_with(b"SYSTEM_ON\n")
            self.assertFalse(server.hardware_enabled)
            self.assertFalse(node.ready())
            self.assertEqual(node.test_mode, "disabled")
            self.assertIsNone(cam.latest_frame)

    @patch.object(server, "system_enabled", False)
    def test_paused_camera_receives_state_and_can_resume_on_same_connection(self):
        cam = server.CameraState(dict(id="cam_1", name="Test", url="", node_id="node_11", enabled=True))
        pi, device = socket.socketpair()
        device.settimeout(3)
        with patch.object(server, "get_camera", return_value=cam):
            worker = threading.Thread(target=server.handle_camera_stream, args=(pi, ("127.0.0.1", 1)))
            worker.start()
            try:
                device.sendall(b"\x05cam_1")
                self.assertEqual(device.recv(1), b"0")
                device.sendall(bytes(4))  # Keepalive while paused
                server.system_enabled = True
                with cam.lock:
                    server.sync_camera_power(cam)
                self.assertEqual(device.recv(1), b"1")
                device.sendall((3).to_bytes(4, "little") + b"new")
            finally:
                device.close()
                worker.join(timeout=3)
        self.assertFalse(worker.is_alive())
        self.assertEqual(cam.tcp_frame, b"new")
        self.assertFalse(cam.stream_connections)

    @patch.object(server, "system_enabled", False)
    def test_main_off_skips_camera_processing_and_new_node_thermal(self):
        cam = server.CameraState(dict(id="cam_1", name="Test", url="http://unused", node_id="node_11", enabled=True))
        cam.marker_frame = cam.tcp_frame = b"ignored"
        cam.tcp_seen = cam.marker_frame_epoch = time.time()
        cam.marker_sequence = cam.tcp_sequence = 1
        recognizer = Mock()
        with patch.object(server.cv2, "imdecode") as decode, patch.object(server, "detect_blockage") as detect, \
                patch.object(server.urllib.request, "urlopen") as fetch, \
                patch.object(server.time, "sleep", side_effect=RuntimeError("end")):
            self.assertEqual(server.fetch_tcp_frame(cam), (None, None))
            self.assertIsNone(server.fetch_frame(cam.url))
            server.process_printed_marker_frame(cam, recognizer)
            with self.assertRaisesRegex(RuntimeError, "end"):
                server.camera_loop(cam)
            decode.assert_not_called()
            detect.assert_not_called()
            fetch.assert_not_called()
            recognizer.detect.assert_not_called()
        node = server.NodeState(dict(id="node_11", name="Test", ip="DHCP", port=5001))
        conn = Mock()
        report = dict(node_id=node.id, control_protocol=3, system_on=True, control_armed=False,
                      control_sign="STOP", sign_ack=0, sound_ack=0, audio_ready=True,
                      thermal=30, thermal_frame=[30] * 768)
        conn.recv.side_effect = [(json.dumps(report) + "\n").encode(), b""]
        with patch.object(server, "get_node", return_value=node), patch.object(server, "render_thermal") as render, \
                patch.object(server.socketio, "emit"):
            server.handle_esp32_connection(conn, ("127.0.0.1", 1))
            render.assert_not_called()
            conn.sendall.assert_called_once_with(b"SYSTEM_OFF\n")
            self.assertIsNone(node.route_thermal)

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

    def test_manual_heat_report(self):
        edge = "floor2_mid_stairs|node_22"
        report = {"timestamp": 99, "condition": "elevated"}
        snapshot = {"timestamp": 100, "source": "simulated", "nodes": {},
                    "segments": {edge: "blocked"}, "reports": {edge: report}}
        url = "/api/prototype/simulated-routes"
        result = self.client.post(url, json=snapshot).get_json()
        self.assertEqual(result["reports"][edge], report)
        self.assertNotIn("floor2_mid_stairs", result["routes"]["node_22"]["points"])
        self.assertIsNone(result["sign_previews"]["node_22"])
        report["timestamp"] = 101
        self.assertEqual(self.client.post(url, json=snapshot).status_code, 400)
        report["timestamp"] = 99
        snapshot["segments"][edge] = "clear"
        self.assertEqual(self.client.post(url, json=snapshot).status_code, 400)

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

    def test_preview_map_rejects_disconnected_or_conflicting_signs(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "signs.json"
            for destination, track in [("node_23", 1), ("node_22", 2), ("node_22", 3)]:
                path.write_text(json.dumps({"node_21": {destination: {"arrow": "LEFT", "track": track}}}))
                with self.assertRaises(ValueError):
                    server.load_sign_map(path)
            mapping = {"node_21": {"node_22": {"arrow": "LEFT", "track": 1}}}
            path.write_text(json.dumps(mapping))
            self.assertEqual(server.load_sign_map(path), mapping)

    def test_live_marker_reroutes_display_only_and_expires(self):
        edge = "floor2_left_stairs|node_21"
        cam = server.CameraState({"id": "cam_test", "name": "Test", "url": "",
                                  "node_id": "node_21", "enabled": True})
        regions = {cam.id: [{"segment": edge, "polygon": [[0, 0], [1, 0], [1, 1], [0, 1]]}]}
        cam.marker_detections = [{"class": "BLOCKAGE", "polygon": [[.1,.1],[.4,.1],[.4,.4],[.1,.4]]}]
        cam.marker_last_epoch = 95.5
        with patch.object(server, "CAMERA_REGIONS", regions), \
                patch.object(server, "MARKER_RECOGNIZER", Mock()), \
                patch.object(server, "camera_snapshot", return_value=[cam]), \
                patch.object(server.time, "time", return_value=100), \
                patch.object(server.NodeState, "send_command") as sign, \
                patch.object(server.NodeState, "send_sound") as sound:
            def request_route():
                return self.client.get("/api/prototype/live-routes").get_json()

            data = request_route()
            self.assertEqual(data["edges"][edge]["state"], "blocked")
            self.assertEqual(data["valid_for_seconds"], .5)
            self.assertEqual(data["live_markers"]["markers"][0]["camera_id"], cam.id)
            self.assertNotIn("floor2_left_stairs", data["routes"]["node_21"]["points"])
            for timestamp, enabled, error in [(94, True, None), (101, True, None),
                                               (99, False, None), (99, True, "error")]:
                cam.marker_last_epoch, cam.enabled, cam.marker_error = timestamp, enabled, error
                data = request_route()
                self.assertEqual(data["edges"][edge]["state"], "unknown")
                self.assertEqual(data["live_markers"]["markers"], [])
            sign.assert_not_called()
            sound.assert_not_called()

    def test_overlay_with_reference_folders_and_expiring_matches(self):
        cam = server.CameraState(dict(id="test", name="Test", node_id="node_11", enabled=True, url=""))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "FIRE").mkdir()
            self.assertEqual(server.reference_config(root)[1], [])
            with patch.object(server, "MARKER_RECOGNIZER", None):
                rows = server.marker_overlay_rows(cam, True, 100)
                self.assertEqual(rows[0][0], "Blockage: possible")
                self.assertEqual(rows[2][0], "Fire print: no reference")
            image = server.np.random.default_rng(42).integers(0, 256, (150, 130), dtype=server.np.uint8)
            (root / "FIRE" / "example.png").write_bytes(server.cv2.imencode(".png", image)[1].tobytes())
            recognizer = server.load_recognizer(root)
            frame = server.np.full((240, 320, 3), 245, dtype=server.np.uint8)
            frame[40:190, 10:140] = image[:, :, None]
            cam.marker_detections = recognizer.detect(frame)
            cam.marker_last_epoch = 100
            with patch.object(server, "MARKER_RECOGNIZER", recognizer):
                rows = server.marker_overlay_rows(cam, False, 101)
                self.assertEqual(rows[1][0], "Blockage print: no reference")
                self.assertEqual(rows[2][0], "Fire print: MATCH")
                self.assertEqual(server.marker_overlay_rows(cam, False, 106)[2][0], "Fire print: unknown")
                cam.marker_detections = []
                self.assertEqual(server.marker_overlay_rows(cam, False, 101)[2][0], "Fire print: no match")
                with patch.object(server.cv2, "putText", wraps=server.cv2.putText) as draw:
                    server.draw_camera_overlay(frame, cam, False)
                    self.assertEqual(len(draw.call_args_list), 3)
                    self.assertFalse(any("Debris" in call.args[1] for call in draw.call_args_list))

    def test_printed_reference_to_live_route_with_overlapping_coverage(self):
        from printed_markers import PrintedMarkerRecognizer
        image = server.np.random.default_rng(42).integers(0, 256, (150, 130), dtype=server.np.uint8)
        recognizer = PrintedMarkerRecognizer({"test": {"class": "BLOCKAGE", "image": image}})
        frame = server.np.full((240, 320), 245, dtype=server.np.uint8)
        frame[40:190, 10:140] = image
        edge = "floor1_exit|floor1_hall_mid"
        region = [{"segment": edge, "polygon": [[0, 0], [1, 0], [1, 1], [0, 1]]}]
        cams = [server.CameraState({"id": key, "name": key, "url": "",
                                   "node_id": "node_11", "enabled": True}) for key in ("one", "two")]
        cams[0].marker_frame = frame
        cams[0].marker_frame_epoch = time.time()
        cams[0].marker_sequence = 1
        cams[1].marker_last_epoch = time.time()
        cams[1].marker_detections = [{"class": "CLEAR", "polygon": [[.1,.1],[.4,.1],[.4,.4],[.1,.4]]}]
        with patch.object(server, "CAMERA_REGIONS", {cam.id: region for cam in cams}), \
                patch.object(server, "MARKER_RECOGNIZER", recognizer), \
                patch.object(server, "camera_snapshot", return_value=cams):
            server.process_printed_marker_frame(cams[0], recognizer)
            result = self.client.get("/api/prototype/live-routes").get_json()
            self.assertEqual(result["edges"][edge]["state"], "blocked")
            self.assertTrue(all(route["status"] == "no_route" for route in result["routes"].values()))
            cams[0].enabled = False
            result = self.client.get("/api/prototype/live-routes").get_json()
            self.assertEqual(result["edges"][edge]["state"], "unknown")
            cams[0].enabled = True
            cams[0].marker_detections = cams[1].marker_detections
            result = self.client.get("/api/prototype/live-routes").get_json()
            self.assertEqual(result["edges"][edge]["state"], "clear")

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

    @patch.object(server, "hardware_enabled", False)
    def test_hardware_switch_auto_override_audio_and_disarm(self):
        node = server.NodeState({"id": "node_22", "name": "Middle", "ip": "DHCP", "port": 5001})
        node.conn = Mock()
        node.connected = True
        node.last_seen_epoch = time.time()
        report = dict(control_protocol=3, system_on=True, control_armed=False, control_sign="STOP",
                      audio_ready=True, sign_ack=0, sound_ack=0)
        node.update_control_report(report)
        self.assertFalse(node.send_command("LEFT"))
        self.assertFalse(node.send_sound(1))
        self.assertFalse(self.client.get("/api/hardware-control").get_json()["enabled"])
        estimate = {"valid_for_seconds": 1, "routes": {node.id: {
            "status": "prototype", "points": [node.id, "floor2_mid_stairs"]}}}
        with patch.object(server, "nodes", {node.id: node}), \
                patch.object(server, "live_route_estimate", return_value=estimate), \
                patch.object(server.socketio, "emit"):
            self.client.post("/api/hardware-control", json={"enabled": True})
            node.conn.sendall.assert_called_once_with(b"ARM_TEST\n")
            self.assertFalse(node.send_command("LEFT"))
            report["control_armed"] = True
            node.update_control_report(report)
            server.control_cycle()
            self.assertEqual(node.conn.sendall.call_args.args[0], b"SET:1:CROSS\n")
            self.assertFalse(node.to_dict()["sign_acknowledged"])
            node.update_control_report(dict(report, sign_ack=1, control_sign="CROSS"))
            self.assertTrue(node.to_dict()["sign_acknowledged"])
            self.assertTrue(server.on_send_command({"node_id": node.id, "command": "LEFT"})["results"][node.id])
            self.assertEqual(node.conn.sendall.call_args.args[0], b"SET:2:LEFT\n")
            self.assertTrue(node.override)
            self.assertTrue(node.send_sound(6))
            self.assertFalse(node.send_sound(6))
            self.assertEqual(node.conn.sendall.call_args.args[0], b"PLAY:1:6\n")
            self.assertTrue(node.to_dict()["sound_pending"])
            node.update_control_report(dict(report, sign_ack=2, control_sign="LEFT", sound_ack=1))
            self.assertFalse(node.to_dict()["sound_pending"])
            server.control_cycle()
            self.assertEqual(node.conn.sendall.call_args.args[0], b"HEARTBEAT\n")
            self.assertEqual(node.current_sign, "LEFT")
            self.assertTrue(node.override)
            result = server.on_clear_override({"node_id": node.id})
            self.assertTrue(result["results"][node.id])
            self.assertFalse(node.override)
            self.assertEqual(node.conn.sendall.call_args.args[0], b"SET:3:CROSS\n")
            estimate["routes"][node.id]["status"] = "provisional"
            server.control_cycle()
            self.assertEqual(node.conn.sendall.call_args.args[0], b"SET:4:STOP\n")
            self.assertTrue(node.send_command("OFF"))
            self.client.post("/api/hardware-control", json={"enabled": False})
            self.assertFalse(node.override)
            self.assertFalse(node.send_command("LEFT"))
            self.assertEqual(node.conn.sendall.call_args.args[0], b"DISARM_TEST\n")
            self.assertFalse(server.hardware_enabled)

    @patch.object(server, "hardware_enabled", True)
    def test_override_survives_disconnect_until_supervised_resume(self):
        node = server.NodeState(dict(id="node_11", name="Test", ip="DHCP", port=5001))
        node.connected, node.conn, node.last_seen_epoch = True, Mock(), time.time()
        report = dict(control_protocol=3, system_on=True, control_armed=False, control_sign="STOP",
                      audio_ready=True, sign_ack=0, sound_ack=0)
        node.update_control_report(report)
        self.assertIsNone(node.set_test_mode(True))
        node.update_control_report(dict(report, control_armed=True))
        self.assertTrue(node.send_command("LEFT"))
        self.assertTrue(node.send_sound(1))
        node.conn.sendall.side_effect = OSError("lost connection")
        node.test_heartbeat()
        self.assertFalse(node.connected)
        self.assertEqual(node.override_command, "LEFT")
        self.assertEqual((node.sign_seq, node.sound_seq), (0, 0))

        node.connected, node.conn, node.last_seen_epoch = True, Mock(), time.time()
        node.update_control_report(dict(report, system_on=False))
        node.update_control_report(report)
        with patch.object(server, "nodes", {node.id: node}), patch.object(server.socketio, "emit"), \
                patch.object(server, "live_route_estimate", return_value={"valid_for_seconds": 0}):
            server.control_cycle()
            node.conn.sendall.assert_not_called()
            server.on_resume_override(dict(node_id=node.id, command="LEFT"))
            node.conn.sendall.assert_called_once_with(b"ARM_TEST\n")
            node.update_control_report(dict(report, control_armed=True))
            server.control_cycle()
            server.control_cycle()
            self.assertEqual([c.args[0] for c in node.conn.sendall.call_args_list],
                             [b"ARM_TEST\n", b"HEARTBEAT\n", b"SET:1:LEFT\n", b"HEARTBEAT\n"])
            self.assertTrue(node.override)
            node.set_test_mode(False)
            self.assertFalse(node.override)

    @patch.object(server, "hardware_enabled", True)
    def test_auto_uses_live_graph_and_requires_coverage(self):
        now = time.time()
        fleet = {}
        for marker in server.FLOOR_MAP_NODES:
            node = server.NodeState(dict(id=marker["id"], name="Test", ip="DHCP", port=5001))
            node.connected = node.audio_ready = True
            node.temperature, node.route_thermal = 25, 30
            node.temperature_last_epoch = node.route_thermal_last_epoch = now
            fleet[node.id] = node
        states = dict.fromkeys(server.EDGE_IDS, "clear")
        with patch.object(server, "nodes", fleet), \
                patch.object(server, "map_camera_observations", return_value={"segments": states, "markers": [], "unmapped": []}):
            def outputs():
                estimate = server.live_route_estimate()
                return {key: server.automatic_output(node, estimate)[0] for key, node in fleet.items()}
            # Ground middle stairs have no heat coverage within the graph's radius.
            self.assertEqual(outputs(), {"node_11": "LEFT", "node_12": "RIGHT", "node_21": "RIGHT",
                                         "node_22": "RIGHT", "node_23": "LEFT"})
            states["node_21|node_22"] = "blocked"
            self.assertEqual(outputs()["node_22"], "LEFT")
            states["node_22|node_23"] = "blocked"
            self.assertEqual(outputs()["node_22"], "STOP")
            fleet["node_22"].audio_ready = False
            mapped = {"valid_for_seconds": 1, "routes": {"node_22": {
                "status": "prototype", "points": ["node_22", "floor2_mid_stairs"]}}}
            self.assertEqual(server.automatic_output(fleet["node_22"], mapped)[1], "Stair audio unavailable")
            states["floor1_exit|floor1_hall_mid"] = "unknown"
            self.assertEqual(set(outputs().values()), {"STOP"})
            states["floor1_exit|floor1_hall_mid"] = "blocked"
            self.assertEqual(set(outputs().values()), {"STOP"})

    @patch.object(server, "hardware_enabled", True)
    def test_old_protocol_and_missing_acknowledgment(self):
        node = server.NodeState(dict(id="node_11", name="Test", ip="DHCP", port=5001))
        node.connected, node.conn, node.last_seen_epoch = True, Mock(), time.time()
        report = dict(control_protocol=1, control_armed=False, control_sign="STOP",
                      audio_ready=True, sign_ack=0, sound_ack=0)
        node.update_control_report(report)
        self.assertIn("firmware", node.set_test_mode(True))
        node.conn.sendall.assert_not_called()
        report.update(control_protocol=3, system_on=True)
        node.update_control_report(report)
        self.assertIsNone(node.set_test_mode(True))
        node.update_control_report(dict(report, control_armed=True))
        self.assertTrue(node.send_command("RIGHT"))
        node.sign_pending_since = time.monotonic() - 6
        node.test_heartbeat()
        self.assertEqual(node.conn.sendall.call_args.args[0], b"DISARM_TEST\n")
        self.assertFalse(node.override)
        self.assertFalse(node.send_command("LEFT"))

    @patch.object(server, "hardware_enabled", True)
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

        node.update_control_report({"control_protocol": 3, "system_on": True, "sign_ack": 0, "sound_ack": 0, "audio_ready": True, "control_armed": False, "control_sign": "STOP"})
        self.assertIsNone(node.set_test_mode(True))
        self.assertEqual(node.test_mode, "pending")
        self.assertFalse(node.send_command("LEFT"))
        node.test_heartbeat()
        node.update_control_report({"control_protocol": 3, "system_on": True, "sign_ack": 0, "sound_ack": 0, "audio_ready": True, "control_armed": True, "control_sign": "STOP"})
        self.assertEqual(node.test_mode, "active")
        self.assertTrue(node.send_command("RIGHT"))
        self.assertTrue(node.send_sound(1))
        self.assertEqual([call.args[0] for call in node.conn.sendall.call_args_list],
                         [b"ARM_TEST\n", b"HEARTBEAT\n", b"SET:1:RIGHT\n", b"PLAY:1:1\n"])

        node.update_control_report({"control_protocol": 3, "system_on": True, "sign_ack": 0, "sound_ack": 0, "audio_ready": True, "control_armed": False, "control_sign": "STOP"})
        self.assertEqual(node.test_mode, "disabled")
        self.assertFalse(node.send_command("LEFT"))
        self.assertIsNone(node.set_test_mode(True))
        self.assertIsNone(node.set_test_mode(False))
        self.assertEqual(node.conn.sendall.call_args.args[0], b"DISARM_TEST\n")

    @patch.object(server, "hardware_enabled", True)
    def test_supervised_timeout_and_disconnect_do_not_rearm(self):
        node = server.NodeState({
            "id": "node_11", "name": "Test", "ip": "DHCP", "port": 5001,
        })
        node.conn = Mock()
        node.connected = True
        node.last_seen_epoch = time.time()
        node.update_control_report({"control_protocol": 3, "system_on": True, "sign_ack": 0, "sound_ack": 0, "audio_ready": True, "control_armed": False, "control_sign": "STOP"})
        self.assertIsNone(node.set_test_mode(True))
        node.test_pending_since = time.monotonic() - 6
        node.update_control_report({"control_protocol": 3, "system_on": True, "sign_ack": 0, "sound_ack": 0, "audio_ready": True, "control_armed": True, "control_sign": "STOP"})
        self.assertEqual(node.test_mode, "disabled")
        self.assertEqual(node.conn.sendall.call_args.args[0], b"DISARM_TEST\n")
        self.assertIn("disarmed", node.set_test_mode(True))

        node.update_control_report({"control_protocol": 3, "system_on": True, "sign_ack": 0, "sound_ack": 0, "audio_ready": True, "control_armed": False, "control_sign": "STOP"})
        self.assertIsNone(node.set_test_mode(True))
        node.update_control_report({"control_protocol": 3, "system_on": True, "sign_ack": 0, "sound_ack": 0, "audio_ready": True, "control_armed": True, "control_sign": "STOP"})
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
            self.assertEqual(self.client.post("/api/supervised-test", json={"node_id": node.id, "enabled": True}).status_code, 404)
            self.assertFalse(node.override)
            node.conn.sendall.assert_not_called()

    @patch.object(server, "hardware_enabled", False)
    def test_supervised_handshake_over_node_connection(self):
        node = server.NodeState({
            "id": "node_11", "name": "Test", "ip": "DHCP", "port": 5001,
        })
        server_conn, device_conn = socket.socketpair()
        device_conn.settimeout(2)
        handler = threading.Thread(target=server.handle_esp32_connection, args=(server_conn, ("127.0.0.1", 1)))

        def telemetry(armed):
            device_conn.sendall((json.dumps({
                "node_id": node.id, "temp": 25, "control_protocol": 3, "system_on": True, "sign_ack": 0, "sound_ack": 0, "audio_ready": True,
                "control_armed": armed, "control_sign": "STOP",
            }) + "\n").encode())

        def wait_for(predicate):
            deadline = time.monotonic() + 2
            while not predicate() and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(predicate())

        with patch.object(server, "find_node_by_ip", return_value=None), \
                patch.object(server, "node_snapshot", return_value=[node]), \
                patch.object(server, "get_node", return_value=node), \
                patch.object(server, "camera_snapshot", return_value=[]), \
                patch.object(server.socketio, "emit"):
            handler.start()
            try:
                telemetry(False)
                wait_for(lambda: node.control_protocol == 3)
                response = self.client.post("/api/hardware-control", json={"enabled": True})
                self.assertTrue(response.get_json()["enabled"])
                self.assertEqual(node.test_mode, "pending")
                self.assertEqual(device_conn.recv(128), b"ARM_TEST\n")
                telemetry(True)
                wait_for(lambda: node.test_mode == "active")
                server.control_cycle()
                received = device_conn.recv(128)
                if received == b"HEARTBEAT\n":
                    received += device_conn.recv(128)
                self.assertEqual(received, b"HEARTBEAT\nSET:1:STOP\n")
                response = self.client.post("/api/command", json={"node_id": node.id, "command": "RIGHT"})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(device_conn.recv(128), b"SET:2:RIGHT\n")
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
