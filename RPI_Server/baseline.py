"""Laptop-side, live-only baseline sessions. No device control or simulation input."""
import csv
import math
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from flask import abort, jsonify, request, send_from_directory

INTERVAL = 5
COLUMNS = ("kind", "timestamp_utc", "timestamp_local", "slot", "node", "connection",
           "air_c", "air_status", "air_age_s", "humidity_pct", "humidity_status",
           "humidity_age_s", "surface_max_c", "surface_status", "surface_age_s",
           "reference_air_c", "air_error_c", "reference_humidity_pct", "humidity_error_pp")


def sample(nodes, inventory, enabled, now, slot, reference=None):
    fleet = {n.id: n for n in nodes}
    utc = datetime.fromtimestamp(now, timezone.utc)
    for key in sorted(inventory):
        if reference and key != reference[0]:
            continue
        node = fleet.get(key)
        data = {}
        if node:
            with node.lock:
                data = vars(node).copy()
        state = "paused" if not enabled else "online" if data.get("connected") else "offline"

        def reading(field, stamp):
            value, ts = data.get(field), data.get(stamp)
            if state != "online":
                return None, state, None
            if value is None or ts is None or not math.isfinite(value) or value == -127:
                return None, "missing", None
            age = now - ts
            if age < 0 or age > INTERVAL:
                return None, "stale" if age > 0 else "clock_error", round(age, 3)
            return value, "current", round(age, 3)

        air = reading("temperature", "temperature_last_epoch")
        humidity = reading("humidity", "humidity_last_epoch")
        thermal = reading("route_thermal", "route_thermal_last_epoch")
        if inventory[key] is False:
            thermal = (None, "inventory_mismatch" if thermal[0] is not None else "not_installed", None)
        if reference and air[0] is None:
            raise ValueError("Wait for a current air reading at this node.")
        rh = reference[2] if reference and len(reference) > 2 else None
        if rh is not None and humidity[0] is None:
            raise ValueError("Humidity is not current. Wait or leave reference humidity blank.")
        yield ["reference" if reference else "baseline", utc.isoformat(timespec="milliseconds"),
               utc.astimezone().isoformat(timespec="milliseconds"), slot, key, state,
               *air, *humidity, *thermal, reference[1] if reference else None,
               round(air[0]-reference[1], 3) if reference else None,
               rh, round(humidity[0]-rh, 3) if rh is not None else None]


class Recorder:
    def __init__(self, directory, fleet, inventory, enabled):
        self.directory = Path(directory)
        self.fleet, self.inventory, self.enabled = fleet, inventory, enabled
        self.lock = threading.Lock()
        self.active = None
        self.message = "Ready"

    def _append(self, slot, ref=None):
        rows = list(sample(self.fleet(), self.inventory, self.enabled(), time.time(), slot, ref))
        with self.active.open("a", newline="", encoding="utf-8") as file:
            csv.writer(file).writerows(rows)
        return rows

    def start(self, label):
        if not isinstance(label, str) or not re.fullmatch("[A-Za-z0-9_-]{1,40}", label):
            raise ValueError("Use 1-40 letters, numbers, underscores or dashes.")
        with self.lock:
            if self.active:
                raise ValueError("A session is already running.")
            self.directory.mkdir(parents=True, exist_ok=True)
            path = self.directory / (datetime.now().strftime("%Y%m%d-%H%M%S-%f-") + label + ".csv")
            with path.open("x", newline="", encoding="utf-8") as file:
                csv.writer(file).writerow(COLUMNS)
            self.active = path
            self.count = self.pairs = 0
            self.cancel = threading.Event()
            self.started = time.monotonic()
            self.message = "Recording"
            threading.Thread(target=self._run, args=(self.cancel,), daemon=True).start()

    def _run(self, cancel):
        next_slot = 0
        try:
            while not cancel.is_set():
                with self.lock:
                    if cancel is not self.cancel or cancel.is_set():
                        return
                    elapsed = time.monotonic() - self.started
                    if elapsed >= 1800:
                        self.message = f"Finished · {self.count}/360 samples per node · {self.pairs} pairs"
                        self.active = None
                        return
                    slot = int(elapsed // INTERVAL)
                    if slot >= next_slot:
                        self._append(slot)
                        self.count += 1
                        next_slot = slot + 1
                    delay = self.started + next_slot * INTERVAL - time.monotonic()
                cancel.wait(max(0, delay))
        except Exception as error:
            with self.lock:
                if cancel is self.cancel:
                    self.active = None
                    self.message = f"Recording interrupted ({type(error).__name__}). Check file and disk."

    def stop(self):
        with self.lock:
            if self.active:
                self.cancel.set()
                self.message = f"Stopped · {self.count}/360 samples per node · {self.pairs} pairs"
                self.active = None

    def pair(self, key, value, rh=None):
        if rh is not None and (type(rh) not in (int, float) or not 0 <= rh <= 100):
            raise ValueError("Reference humidity must be between 0 and 100%.")
        if (not isinstance(key, str) or key not in self.inventory or type(value) not in (float,int)
                or not -40 <= value <= 80):
            raise ValueError("Select a node and enter a reference temperature in degrees Celsius.")
        with self.lock:
            if not self.active:
                raise ValueError("Start a session first.")
            row = self._append(None, (key, value, rh))[0]
            self.pairs += 1
            return dict(error_c=row[-3], humidity_error_pp=row[-1])

    def status(self):
        with self.lock:
            text = self.message
            if self.active:
                text += f" · {self.count}/360 samples per node · {self.pairs} pairs"
            return dict(active=self.active.name if self.active else None, message=text,
                        files=sorted((f.name for f in self.directory.glob("*.csv") if not f.is_symlink()), reverse=True))


def register(app, recorder):
    def local():
        if request.remote_addr not in ("127.0.0.1", "::1") or request.host.split(":")[0] not in ("localhost","127.0.0.1"):
            abort(403)

    @app.route("/api/baseline", methods=["GET", "POST"])
    def baseline():
        local()
        if request.method == "GET":
            return jsonify(recorder.status())
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or request.headers.get("X-GaKuna-Baseline") != "1":
            abort(400)
        try:
            action = data.get("action")
            if action == "start":
                recorder.start(data.get("label"))
            elif action == "stop":
                recorder.stop()
            elif action == "pair":
                return jsonify(recorder.pair(data.get("node"), data.get("value"), data.get("rh")))
            else:
                abort(400)
            return jsonify(recorder.status())
        except ValueError as error:
            return jsonify(error=str(error)), 400

    @app.get("/api/baseline/<name>")
    def download_baseline(name):
        local()
        if name not in recorder.status()["files"]:
            abort(404)
        return send_from_directory(recorder.directory, name, as_attachment=True, max_age=0)
