"""Offline dashboard checks with synthetic devices and a loopback HTTP server."""
import os
import json
import importlib.util
from pathlib import Path
import sys
import tempfile
import threading
import time
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright, expect


def check_streams(browser, server, jpeg):
    """Exercise real concurrent MJPEG connections with visually distinct frames."""
    from werkzeug.serving import make_server, WSGIRequestHandler

    class QuietHandler(WSGIRequestHandler):
        def log_request(self, *args, **kwargs):
            pass

    cameras = server.camera_snapshot()
    white = server.np.full((240, 320, 3), 255, server.np.uint8)
    annotated = server.cv2.imencode(".jpg", white)[1].tobytes()
    stop = threading.Event()

    def publish():
        while not stop.is_set():
            for camera in cameras:
                with camera.lock:
                    camera.enabled = True
                    camera.last_seen_epoch = camera.raw_seen = time.time()
                    camera.latest_frame = memoryview(annotated).tobytes()
                    camera.raw_frame = memoryview(jpeg).tobytes()
            stop.wait(.1)

    http = make_server("127.0.0.1", 0, server.app, threaded=True, request_handler=QuietHandler)
    page = browser.new_page()
    page.set_default_timeout(7000)
    threading.Thread(target=publish, daemon=True).start()
    threading.Thread(target=http.serve_forever, daemon=True).start()
    try:
        page.goto(f"http://127.0.0.1:{http.server_port}/", wait_until="domcontentloaded")
        expect(page.locator("#server-status")).to_have_text("Server connected")
        expect(page.locator("#fleet-check")).to_contain_text("Fresh nodes")
        expect(page.locator(".camera-card")).to_have_count(5)
        expect(page.locator(".camera-feed[src]")).to_have_count(0)
        page.locator(".tab-btn").nth(2).click()
        for mode in ("live", "raw", "live", "raw"):
            page.locator(f'.camera-card [data-mode="{mode}"]').evaluate_all(
                "buttons => buttons.forEach(b => b.click())")
            page.wait_for_function("""raw => {
                const ctx = document.createElement('canvas').getContext('2d');
                return Array.from(document.querySelectorAll('.camera-feed')).every(img => {
                    if (!img.naturalWidth) return false;
                    ctx.drawImage(img, 0, 0, 1, 1);
                    return (ctx.getImageData(0,0,1,1).data[0] < 100) === raw;
                });
            }""", arg=mode == "raw")
        with page.expect_download() as download:
            page.locator(".camera-card [data-snapshot]").first.click()
        assert download.value.path().read_bytes() == jpeg
        page.locator(".tab-btn").first.click()
        expect(page.locator(".camera-feed[src]")).to_have_count(0)
    finally:
        page.close()
        http.shutdown()
        http.server_close()
        stop.set()


def check_demo_socket(browser, server):
    """Exercise the real dashboard transport with a protocol 3 bench board."""
    from werkzeug.serving import make_server, WSGIRequestHandler

    class QuietHandler(WSGIRequestHandler):
        def log_request(self, *args, **kwargs):
            pass

    board = server.NodeState({"id":"node_11", "name":"Bench", "ip":"DHCP", "port":5001})
    board.connected, board.conn = True, Mock()
    report = dict(control_protocol=3, system_on=True, control_armed=False, control_sign="STOP",
                  audio_ready=True, sign_ack=0, sound_ack=0)
    with patch.multiple(server, nodes={board.id:board}, cameras={}, system_enabled=True,
                        hardware_enabled=False, hardware_mode="graph", demo_session=None):
        http = make_server("127.0.0.1", 0, server.app, threaded=True, request_handler=QuietHandler)
        threading.Thread(target=http.serve_forever,daemon=True).start()
        page = browser.new_page()
        page.on("dialog", lambda dialog: dialog.accept())
        try:
            page.goto(f"http://127.0.0.1:{http.server_port}/")
            page.locator("#sim-tab").click()
            page.locator("#sim-quick").select_option("case-01")
            send = page.locator("#demo-send")
            expect(send).to_be_enabled()
            board.last_seen_epoch = time.time()
            board.update_control_report(report)
            send.click()
            expect(page.locator("#demo-status")).to_contain_text("1 of 5 boards selected")
            board.conn.sendall.assert_called_with(b"ARM_TEST\n")
            report.update(control_armed=True)
            board.update_control_report(report)
            server.control_cycle()
            board.conn.sendall.assert_called_with(b"SET:1:LEFT\n")
            board.update_control_report(dict(report,control_sign="LEFT",sign_ack=1))
            server.control_cycle()
            expect(page.locator('[data-board="node_11"]')).to_have_text("LEFT confirmed")
            page.locator("#sim-quick").select_option("case-06")
            expect(send).to_be_enabled()
            server.control_cycle()
            assert board.current_sign == "LEFT"
            page.locator("#demo-stop").click()
            expect(page.locator("#demo-stop")).to_be_disabled()
            board.conn.sendall.assert_called_with(b"DISARM_TEST\n")
            assert not server.hardware_enabled
        finally:
            page.close()
            http.shutdown()
            http.server_close()


def run():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import GAKUNA_SERVER_V3 as server

    client = server.app.test_client()
    cam = server.camera_snapshot()[0]
    cam.enabled = True
    server.MARKER_RECOGNIZER = Mock()
    server.CAMERA_REGIONS = {cam.id: [{"segment": "floor2_left_stairs|node_21",
                                      "polygon": [[0, 0], [1, 0], [1, 1], [0, 1]]}]}
    detections = [{"class": "BLOCKAGE", "polygon": [[.1, .1], [.4, .1], [.4, .4], [.1, .4]]}]
    cam.marker_detections = detections
    errors = []
    # Four distinct corners expose clipping on either axis in the rendered preview.
    frame = server.np.zeros((240, 320, 3), dtype=server.np.uint8)
    colors = [(0, 0, 255), (0, 255, 0), (255, 0, 0), (0, 255, 255)]
    for (x, y), color in zip([(0, 0), (296, 0), (0, 216), (296, 216)], colors):
        frame[y:y+24, x:x+24] = color
    jpeg = server.cv2.imencode(".jpg", frame)[1].tobytes()

    def check_corners(preview):
        expect(preview).to_be_visible()
        pixels = server.cv2.imdecode(server.np.frombuffer(preview.screenshot(), server.np.uint8), 1)
        for color in colors:
            mask = server.np.max(abs(pixels.astype(int) - color), axis=2) < 25
            assert mask.sum() > 30, f"Missing camera corner {color} in {pixels.shape}"

    def respond(route):
        url = urlsplit(route.request.url)
        if url.hostname == "dashboard.test" and url.path in (
                "/api/hardware-control", "/api/system-power", "/api/prototype/simulated-routes",
                "/api/hardware-control/passages", "/api/prototype/ppo-comparison") and route.request.method == "POST":
            with client.post(url.path, json=route.request.post_data_json) as response:
                return route.fulfill(status=response.status_code, json=response.get_json())
        if url.hostname != "dashboard.test" or route.request.method != "GET":
            errors.append(route.request.url)
            return route.abort()
        if url.path == "/static/socketio.min.js":
            return route.fulfill(content_type="application/javascript", body="""
                window.sent = [];
                window.io = () => ({connected:true, on(){}, timeout(){return this},
                  emit(event, data, done) {
                    window.sent.push({event, data});
                    if(event==='start_sign_demo') return done(null, {targets:Object.keys(data.preview)});
                    done(null, {results:{[data.node_id]:true}});
                  }});
            """)
        if url.path.startswith("/api/camera/") and url.path.endswith("/feed"):
            return route.fulfill(content_type="image/jpeg", body=jpeg)
        if url.path.endswith("/feed"):
            # A real MJPEG endpoint never completes and no devices run in this test.
            return route.fulfill(status=204)
        if url.path.endswith("/snapshot"):
            cam.raw_frame, cam.raw_seen = jpeg, time.time()
            with client.get(url.path) as response:
                return route.fulfill(headers=dict(response.headers), body=response.data)
        if url.path == "/api/prototype/live-routes":
            cam.marker_last_epoch = time.time()
        with client.get(url.path) as response:
            route.fulfill(status=response.status_code, content_type=response.content_type,
                          body=response.get_data())

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome", headless=True, args=["--disable-gpu"])
        page = browser.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/*", respond)
        page.goto("http://dashboard.test/")
        page.set_default_timeout(5000)
        if importlib.util.find_spec("onnx"):
            page.locator("#sim-tab").click()
            page.locator("#simulation-enabled").check()
            expect(page.locator("#sim-lamps .lit")).to_have_count(5)
            # Every case must produce exactly the sign vector accepted by the demo server.
            send = page.locator("#demo-send")
            for case in range(1,17):
                page.locator("#sim-quick").select_option(f"case-{case:02}")
                expect(send).to_be_enabled()
                frame_data = page.evaluate("prototypeSimulation.demoFrame()")
                assert frame_data["preview"] == server.demo_signs(frame_data["snapshot"])
            page.locator("#demo-reset").click()
            page.get_by_label("Node 11 air", exact=True).fill("42")
            page.get_by_label("Node 11 thermal", exact=True).fill("70")
            page.locator("#demo-cameras").check()
            page.get_by_label("Node 11 coverage", exact=True).select_option("floor1_left_stairs|floor2_left_stairs")
            page.get_by_label("Node 11 detection", exact=True).select_option("BLOCKAGE")
            page.locator("#demo-run").click()
            expect(send).to_be_enabled()
            assert not page.evaluate("window.sent.length")
            page.once("dialog", lambda dialog: dialog.accept())
            send.click()
            message = page.evaluate("window.sent.pop()")
            assert message["event"] == "start_sign_demo"
            data = message["data"]["snapshot"]
            assert data["nodes"]["node_11"]["thermal"]["value"] == 70
            assert data["nodes"]["node_11"]["air"]["value"] == 42
            assert data["camera_observations"][0]["detections"][0]["class"] == "BLOCKAGE"
            page.locator("#demo-reset").click()
            expect(page.locator("#sim-lamps .lit")).to_have_count(5)
            # Manual shortcuts must drive the same graph as the synthetic validation cases.
            lamps = page.locator("#sim-lamps b")
            clear_case = page.locator("#sim-clear-case")
            def route_snapshot():
                expect(page.locator("#sim-png")).to_be_enabled()
                return page.evaluate("prototypeSimulation.result().routes")

            original = route_snapshot()
            page.locator("#sim-heat").click()
            heated = route_snapshot()
            assert heated != original
            page.locator("#sim-cool").click()
            assert route_snapshot() == original
            page.locator("#sim-quick").select_option("case-02")
            assert route_snapshot() == heated
            clear_case.click()
            middle = page.locator('[data-quick-link="middle"]')
            middle.select_option("blocked")
            closed = route_snapshot()
            page.locator("#sim-quick").select_option("case-10")
            assert route_snapshot() == closed
            expect(middle).to_have_value("blocked")
            page.locator('[data-quick-link="exit"]').select_option("blocked")
            expect(lamps).to_have_text(["STOP"] * 5)
            page.locator("#sim-quick").select_option("case-14")
            expect(middle).to_be_disabled()
            expect(lamps).to_have_text(["Unlit"] * 5)
            clear_case.click()
            expect(middle).to_be_enabled()
            assert route_snapshot() == original
            page.locator("#sim-algorithm").select_option("v61")
            middle.select_option("blocked")
            page.locator("#sim-heat-target").select_option("12,23")
            page.locator("#sim-heat").click()
            custom = route_snapshot()
            expect(lamps).to_have_text([row["action"] for row in custom.values()])
            assert custom["node_22"]["action"] == "RIGHT"
            page.locator("#sim-algorithm").select_option("graph")
            clear_case.click()
            assert route_snapshot() == original
            assert not page.evaluate("window.sent.length")
            page.locator("#sim-edit").click()
            demos = json.loads(page.locator("#unity-demos").text_content())
            assert len(demos) == 6
            for index, demo in enumerate(demos):
                with page.expect_response("**/api/prototype/simulated-routes") as pending:
                    page.locator("#sim-quick").select_option(str(index))
                response = pending.value
                assert response.ok
                actual = response.request.post_data_json
                expected = demo["snapshot"]
                shift = actual["timestamp"] - expected["timestamp"]
                actual["timestamp"] -= shift
                for node in actual["nodes"].values():
                    for reading in node.values():
                        reading["timestamp"] -= shift
                assert actual == expected, demo["name"]
            page.locator("#reset-profile").click()
            expect(page.locator("[data-air-only]:checked")).to_have_count(4)
            page.locator("#sim-quick").select_option("0")
            page.locator("#sim-start").select_option("node_21")
            with page.expect_response("**/api/prototype/ppo-comparison") as response:
                page.locator("#sim-algorithm").select_option("v2")
            payload = response.value.json()
            for mode in ("v2", "ppo", "raw", "checked", "v5", "v5ref", "v61"):
                page.locator("#sim-algorithm").select_option(mode)
                expect(page.locator("#sim-png")).to_be_enabled()
                shown = page.evaluate("prototypeSimulation.result().routes.node_21")
                if mode in ("v2", "ppo"):
                    assert shown["points"] == payload["rows"]["node_21"][mode]["points"]
                elif mode == "v61":
                    assert shown["action"] == payload["v61"]["proposal"][2]
                    assert shown["points"] == payload["v61"]["proposal_paths"]["node_21"]
                    expect(page.locator("#v5-summary")).to_contain_text("Travel (s)")
                elif mode in ("v5", "v5ref"):
                    plan = payload["v5"]
                    key = "proposal" if mode == "v5" else "reference"
                    assert shown["action"] == plan[key][2]
                    assert shown["points"] == plan[key + "_paths"]["node_21"]
                    expect(page.locator("#v5-summary table tr")).to_have_count(4)
                else:
                    plan = payload["coordinated"]
                    assert shown["action"] == plan["proposal" if mode == "raw" else "selected"][2]
                if mode == "v2":
                    with page.expect_download() as image:
                        page.locator("#sim-png").click()
                    assert image.value.suggested_filename.endswith(".png")
                if mode == "checked" and not plan["accepted"]:
                    expect(page.locator("#sim-banner")).to_contain_text("REFERENCE FALLBACK")
            page.locator("#v61-pin").click()
            with page.expect_response("**/api/prototype/ppo-comparison") as response:
                page.locator("[data-sim-segment]").first.evaluate("""el => {
                  el.value='blocked'; el.dispatchEvent(new Event('input', {bubbles:true}));
                }""")
            assert response.value.json()["v61"]["previous"] == payload["v61"]["proposal"]
            expect(page.locator("#v5-summary")).to_contain_text("Before change")
            with page.expect_download() as image:
                page.locator("#sim-png").click()
            assert "PPO-V6.1" in image.value.suggested_filename
            with page.expect_response("**/api/prototype/ppo-comparison") as response:
                page.locator("#v61-clear").click()
            assert response.value.json()["v61"]["previous"] is None
            page.locator("#v61-pin").click()
            with page.expect_response("**/api/prototype/ppo-comparison") as response:
                page.locator("#sim-quick").select_option("1")
            assert response.value.json()["v61"]["previous"] is None
            with page.expect_response("**/api/prototype/ppo-comparison"):
                page.locator("#sim-quick").select_option("0")
            page.locator("#sim-algorithm").select_option("v5")
            with page.expect_response("**/api/prototype/ppo-comparison") as response:
                page.locator("#sim-inventory").click()
            plan = response.value.json()["v5"]
            assert plan["provisional"] and plan["states"] == ["exit"] * 5
            expect(page.locator("#sim-banner")).to_contain_text("PROVISIONAL DHT22")
            expect(page.locator("#v5-summary")).to_contain_text("11, 12, 21, 22")
            with page.expect_download() as image:
                page.locator("#sim-png").click()
            assert "PPO-V5" in image.value.suggested_filename
            if os.environ.get("GAKUNA_CAPTURE_DIR"):
                folder = Path(os.environ["GAKUNA_CAPTURE_DIR"])
                folder.mkdir(exist_ok=True)
                for index, start in enumerate([21, 21, 21, 23, 22, 21]):
                    page.locator("#sim-start").select_option(f"node_{start}")
                    with page.expect_response("**/api/prototype/ppo-comparison") as response:
                        page.locator("#sim-quick").select_option(str(index))
                    assert response.value.ok
                    for mode in ("v5", "v5ref", "v2", "raw", "checked", "graph"):
                        page.locator("#sim-algorithm").select_option(mode)
                        expect(page.locator("#sim-png")).to_be_enabled()
                        with page.expect_download() as image:
                            page.locator("#sim-png").click()
                        image.value.save_as(folder / f"preset-{index+1}-{mode}.png")
                    page.locator("#sim-algorithm").select_option("v2")
            evidence = Path(__file__).resolve().parents[2] / "UnitySimulation/Artifacts/decision-unity.json"
            unity = json.loads(evidence.read_bytes())
            cases = json.loads(page.locator("#decision-cases").text_content())
            assert [c["id"] for c in cases] == ["D1","D2","D3","D4"]
            for case in cases:
                for phase in (1, 0, 1):
                    with page.expect_response("**/api/prototype/ppo-comparison") as response:
                        if phase == 0:
                            page.locator("#decision-before").click()
                        elif page.locator("#sim-quick").input_value() == case["id"]:
                            page.locator("#decision-after").click()
                        else:
                            page.locator('[data-decision="'+case["id"]+'"]').click()
                    expect(page.locator("#sim-algorithm")).to_have_value("v61")
                    expect(page.locator("#sim-start")).to_have_value("node_22")
                    expected = unity["decisions"][case["id"]][phase]
                    body = response.value.request.post_data_json
                    assert body.pop("v61_previous", None) == (case["frames"][0] if phase else None)
                    assert body == case["frames"][phase]
                    plan = response.value.json()["v61"]
                    assert plan["sha256"] == unity["source_checkpoint"]
                    assert all(plan[k] == v for k,v in expected.items())
                    expect(page.locator("#sim-png")).to_be_enabled()
                    routes = page.evaluate("prototypeSimulation.result().routes")
                    for i,n in enumerate(plan["nodes"]):
                        assert routes[n]["action"] == expected["proposal"][i]
                        assert routes[n]["points"] == expected["proposal_paths"][n]
                        assert routes[n]["outcome"] == expected["states"][i]
            for width in [390, 1024, 1440]:
                page.set_viewport_size({"width": width, "height": 920})
                expect(page.locator("#sim-model canvas")).to_be_visible()
                assert page.locator("#sim-model canvas").bounding_box()["width"] <= width
            # Switching cases restores the graph, camera coverage and pictured start.
            for number, start, status, stair in [
                ("14", "21", "provisional", "left"), ("13", "21", "provisional", "mid"),
                ("06", "21", "no_route", None), ("07", "23", "prototype", "left"),
                ("10", "22", "prototype", "left"), ("11", "23", "prototype", "left"),
            ]:
                page.locator("#sim-quick").select_option("case-" + number)
                expect(page.locator("#sim-algorithm")).to_have_value("graph")
                expect(page.locator("#sim-start")).to_have_value("node_" + start)
                page.wait_for_function("prototypeSimulation.result() !== null")
                route = page.evaluate("prototypeSimulation.result().routes")["node_" + start]
                assert route["status"] == status
                if stair:
                    assert f"floor2_{stair}_stairs" in route["points"]
                else:
                    assert not route["points"]
            page.locator("#sim-algorithm").select_option("graph")
            page.locator("#reset-profile").click()
            page.locator("#map-report").check()
            page.wait_for_function("reportHits.length > 0")
            hit = page.evaluate("reportHits[0]")
            page.locator("#building-model-canvas").click(position={"x":hit["x"], "y":hit["y"]})
            field = page.locator("[data-sim-segment]").nth(hit["index"])
            expect(field).to_be_focused()
            field.select_option("elevated")
            expect(page.locator("#simulation-status")).to_contain_text("routes calculated")
            field.select_option("unknown")
            page.locator("#map-report").uncheck()
            expect(page.locator("#hardware-switch")).to_be_disabled()
            page.locator('[data-air-only="node_11"]').check()
            expect(page.locator('[data-sim-node="node_11"][data-sim-source="thermal"]')).to_be_disabled()
            expect(page.locator("#simulation-status")).to_contain_text("DHT22 only")
            page.get_by_text("PPO vs. hazard-aware routing", exact=True).click()
            page.locator("#ppo-run").click()
            expect(page.locator("#ppo-results .individual-start")).to_have_count(5)
            with page.expect_download() as download:
                page.locator("#ppo-export").click()
            report = json.loads(download.value.path().read_bytes())
            assert len(report["rows"]) == 5
            assert report["v5"]["seed"] == 41209 and report["v5"]["provisional"]
            assert report["v61"]["seed"] == 41209 and report["v61"]["provisional"]
            assert set(report["v61"]["proposal_travel"]) == set(report["rows"])
            assert report["travel_profile"]["hall_mps"] > 0
            expect(page.locator("#ppo-results")).to_contain_text("Single traveler")
            path = report["rows"]["node_11"]["graph"]
            assert path["travel_s"] > 0
            assert path["heat_time_fraction"] < 1 and path["exposure_score_s"] is None
            assert "thermal" not in report["snapshot"]["nodes"]["node_11"]
            assert report["ambient_comparison"]["ambient_nodes"] == ["node_11","node_12","node_21","node_22"]
            assert report["ambient_comparison"]["provisional"]
            expect(page.locator("#ppo-results")).to_contain_text("DHT22 fallback experiment")
            if report.get("v3_sha256"):
                assert len(report["coordinated"]["selected"]) == 5
                expect(page.locator("#ppo-results")).to_contain_text("V3 pilot")
            if report["v2_sha256"]:
                assert all("v2" in item for item in report["rows"].values())
            page.locator("#simulation-cameras-enabled").check()
            expect(page.locator("#ppo-export")).to_be_disabled()
            page.locator("#ppo-run").click()
            expect(page.locator("#ppo-results .individual-start")).to_have_count(5)
            page.locator("#simulation-enabled").uncheck()
            expect(page.locator("#ppo-results")).to_be_empty()
            page.locator(".tab-btn").first.click()
            assert not page.evaluate("window.sent.length")
        expect(page.locator("#selected-test-toggle")).to_have_count(0)
        expect(page.locator("#selected-auto")).to_be_disabled()
        power = page.locator("#system-switch")
        expect(power).to_have_attribute("aria-checked", "true")
        power.click()
        expect(power).to_have_attribute("aria-checked", "false")
        expect(page.locator("#selected-media-placeholder")).to_contain_text("Imaging paused")
        expect(page.locator("#building-live-route")).to_be_disabled()
        power.click()
        expect(power).to_have_attribute("aria-checked", "true")
        expect(page.locator("#building-live-route")).to_be_enabled()
        assert cam.marker_detections is None
        cam.marker_detections = detections  # New observation after resuming.
        page.on("dialog", lambda dialog: dialog.accept())
        page.locator(".tab-btn").last.click()
        page.evaluate("renderHardwareSwitch()")
        expect(page.locator("#hardware-mode")).to_have_value("graph")
        page.locator("#hardware-mode").select_option("v5")
        page.locator("#hardware-switch").click()
        expect(page.locator("#hardware-status")).to_contain_text("Verified PPO V5")
        page.locator("#passage-panel summary").click()
        page.locator("#passage-submit").click()
        expect(page.locator("#passage-list")).to_contain_text("suspected (operator)")
        page.locator("#passage-panel summary").click()
        expect(page.locator("#hardware-mode")).to_be_disabled()
        expect(page.locator("#simulation-enabled")).to_be_disabled()
        page.locator("#hardware-switch").click()
        expect(page.locator("#hardware-mode")).to_have_value("graph")
        expect(page.locator("#hardware-mode")).to_be_enabled()
        page.locator("#hardware-switch").click()
        expect(page.locator("#hardware-status")).to_contain_text("On")
        expect(page.locator("#simulation-enabled")).to_be_disabled()
        page.locator(".tab-btn").first.click()
        page.evaluate("""() => {
            const node = overviewNodes.node_11;
            updateNodeCard({...node, connected:true, stale:false, last_seen_age_seconds:0,
              control_protocol:3, system_on:true, test_mode:'active', reported_armed:true, reported_sign:'STOP',
              current_sign:'STOP', decision:'Uncertain route', sign_acknowledged:true, audio_ready:true});
        }""")
        expect(page.locator("#selected-mode")).to_contain_text("Auto")
        page.locator("#selected-node-controls .btn-left").click()
        page.evaluate("""updateNodeCard({...overviewNodes.node_11, override:true, reported_sign:'LEFT',
                       current_sign:'LEFT', decision:'Manual override'})""")
        expect(page.locator("#selected-auto")).to_have_text("Return to Auto")
        page.locator("#selected-node-controls .selected-audio-tracks button").first.click()
        expect(page.locator("#selected-mode")).to_contain_text("Manual override")
        page.locator("#selected-auto").click()
        assert page.evaluate("sent.map(item => item.event)") == ["send_command", "play_sound", "clear_override"]
        page.locator(".tab-btn").last.click()
        page.locator("#hardware-switch").click()
        expect(page.locator("#hardware-status")).to_contain_text("Off")
        expect(page.locator("#simulation-enabled")).to_be_enabled()
        page.locator(".tab-btn").first.click()
        expect(page.locator("#selected-auto")).to_be_disabled()
        directions = {
            21: ("node_22", "floor2_left_stairs"),
            22: ("node_23", "node_21"),
            23: ("floor2_right_stairs", "node_22"),
            11: ("floor1_hall_mid", "floor1_left_stairs"),
            12: ("floor1_right_stairs", "floor1_hall_mid"),
        }
        for number, hops in directions.items():
            for track, hop in enumerate(hops, 1):
                state = page.evaluate("""([node, next]) => [
                    buildingSignState(node, true, {status:'prototype', points:[node, next]}),
                    SIGN_PREVIEW_MAP[node][next].track
                ]""", [f"node_{number}", hop])
                assert state == ["LEFT" if track == 1 else "RIGHT", track], state
        for status, expected, message in [
                ("prototype", "CROSS", "Go down"),
                ("provisional", None, "Direction withheld"),
                ("no_route", "STOP", "Do not proceed here")]:
            state, text = page.evaluate("""status => {
                const route = {status, points: status === 'no_route' ? [] : ['node_22', 'floor2_mid_stairs']};
                return [buildingSignState('node_22', true, route), signPreviewText('node_22', route)];
            }""", status)
            assert state == expected and message in text, (state, text)
        for width in (1440, 1024, 390):
            page.set_viewport_size({"width": width, "height": 900})
            for number in (21, 22, 23, 11, 12):
                card = page.locator(f'[data-model-node-id="node_{number}"]')
                card.click(timeout=3000)
                expect(card).to_have_attribute("aria-pressed", "true", timeout=2000)
                expect(page.locator("#selected-node-name")).to_contain_text(str(number))
                labels = page.evaluate("points => points.map(destinationLabel)", directions[number])
                expect(page.locator("#selected-direction-guide")).to_have_text(f"← {labels[0]} · {labels[1]} →")
                assert card.evaluate("el => el.scrollWidth <= el.clientWidth"), width
            positions = page.locator(".model-node-pick").evaluate_all(
                "cards => cards.map(el => [el.offsetLeft, el.offsetTop])")
            (a, b, c, d, e) = positions
            assert a[0] == d[0] < b[0] < c[0] == e[0], positions
            assert a[1] == b[1] == c[1] < d[1] == e[1], positions
        expect(page.locator("#selected-node-controls")).to_be_visible()
        assert page.evaluate("lastSeenText({last_seen_age_seconds:300,__receivedAt:Date.now()})") == "5 mins ago"
        page.locator("#building-live-route").check()
        expect(page.locator("#live-routing-status")).to_contain_text("1 printed", timeout=4000)
        expect(page.locator("#route-sign-preview")).to_contain_text("Direction withheld")
        page.locator("#building-live-route").uncheck()
        expect(page.locator("#route-sign-preview")).to_be_hidden()
        for width in (1440, 1024, 390):
            page.set_viewport_size({"width": width, "height": 900})
            page.evaluate("""cam => {
                updateCameraCard({...cam, stale:false, last_seen_age_seconds:0});
                selectOverviewNode(cam.node_id);
            }""", cam.to_dict())
            page.locator('[data-media="camera"]').click()
            def check_tools(selector, image):
                tools = page.locator(selector)
                tools.locator('[data-mode="raw"]').click()
                expect(image).to_have_attribute("src", f"/api/camera/{cam.id}/feed?raw=1")
                check_corners(image)
                tools.locator('[data-mode="live"]').click()
                expect(image).to_have_attribute("src", f"/api/camera/{cam.id}/feed")
                with page.expect_download() as download:
                    tools.locator("[data-snapshot]").click()
                assert download.value.suggested_filename.startswith(cam.id + "_")
                assert download.value.path().read_bytes() == jpeg
            check_tools("#selected-camera-tools", page.locator("#selected-camera-feed"))
            page.locator(".tab-btn").nth(2).evaluate("button => button.click()")
            check_tools("#cam-card-" + cam.id + " .camera-tools", page.locator("#feed-" + cam.id))
            page.locator(".tab-btn").first.evaluate("button => button.click()")
        assert not errors, errors
        page.close()
        check_streams(browser, server, jpeg)
        check_demo_socket(browser, server)
        browser.close()
        print("Dashboard checks passed at 1440, 1024 and 390 pixels")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        os.environ["GAKUNA_DATABASE_PATH"] = str(Path(directory) / "test.db")
        run()
