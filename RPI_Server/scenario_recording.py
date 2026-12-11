"""SQLite storage for display-only simulation timelines."""

import json
import sqlite3
import time
from contextlib import closing


MAX_FRAMES = 1000
MAX_DURATION_MS = 6 * 60 * 60 * 1000


def initialize(path):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS simulation_recordings (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                created_at REAL NOT NULL,
                finished_at REAL,
                duration_ms INTEGER,
                graph_json TEXT NOT NULL,
                graph_version TEXT NOT NULL,
                algorithm_version TEXT NOT NULL
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS simulation_frames (
                recording_id INTEGER NOT NULL,
                sequence INTEGER NOT NULL,
                elapsed_ms INTEGER NOT NULL,
                snapshot_json TEXT NOT NULL,
                result_json TEXT NOT NULL,
                PRIMARY KEY (recording_id, sequence),
                FOREIGN KEY (recording_id) REFERENCES simulation_recordings(id)
            )
        """)


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def create(path, name, snapshot, result, graph):
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 100:
        raise ValueError("Recording name must contain 1 to 100 characters")
    with closing(sqlite3.connect(path)) as db, db:
        cursor = db.execute(
            """INSERT INTO simulation_recordings
               (name, created_at, graph_json, graph_version, algorithm_version)
               VALUES (?, ?, ?, ?, ?)""",
            (name.strip(), time.time(), _json(graph), result["graph_version"], result["algorithm_version"]),
        )
        db.execute(
            "INSERT INTO simulation_frames VALUES (?, 0, 0, ?, ?)",
            (cursor.lastrowid, _json(snapshot), _json(result)),
        )
        return cursor.lastrowid


def append(path, recording_id, sequence, elapsed_ms, snapshot, result, graph):
    if (type(sequence) is not int or sequence < 1 or sequence >= MAX_FRAMES or
            type(elapsed_ms) is not int or not 0 <= elapsed_ms <= MAX_DURATION_MS):
        raise ValueError("Invalid frame number or elapsed time; recording limit exceeded")
    with closing(sqlite3.connect(path)) as db:
        db.execute("BEGIN IMMEDIATE")
        recording = db.execute(
            "SELECT finished_at, graph_version, algorithm_version, graph_json FROM simulation_recordings WHERE id = ?",
            (recording_id,),
        ).fetchone()
        if recording is None:
            raise LookupError("Recording not found")
        if recording[0] is not None:
            raise ValueError("Recording is already finished")
        if ((recording[1], recording[2]) != (result["graph_version"], result["algorithm_version"])
                or json.loads(recording[3]) != graph):
            raise ValueError("Routing version changed during recording")
        last = db.execute(
            """SELECT sequence, elapsed_ms FROM simulation_frames
               WHERE recording_id = ? ORDER BY sequence DESC LIMIT 1""",
            (recording_id,),
        ).fetchone()
        if sequence != last[0] + 1 or elapsed_ms < last[1]:
            raise ValueError("Frames must be consecutive and in time order")
        db.execute(
            "INSERT INTO simulation_frames VALUES (?, ?, ?, ?, ?)",
            (recording_id, sequence, elapsed_ms, _json(snapshot), _json(result)),
        )
        db.commit()


def finish(path, recording_id, duration_ms):
    if type(duration_ms) is not int or not 0 <= duration_ms <= MAX_DURATION_MS:
        raise ValueError("Invalid recording duration")
    with closing(sqlite3.connect(path)) as db:
        db.execute("BEGIN IMMEDIATE")
        recording = db.execute(
            "SELECT finished_at FROM simulation_recordings WHERE id = ?", (recording_id,)
        ).fetchone()
        if recording is None:
            raise LookupError("Recording not found")
        if recording[0] is not None:
            raise ValueError("Recording is already finished")
        last = db.execute(
            "SELECT MAX(elapsed_ms) FROM simulation_frames WHERE recording_id = ?", (recording_id,)
        ).fetchone()[0]
        if duration_ms < last:
            raise ValueError("Duration cannot precede the last frame")
        db.execute(
            "UPDATE simulation_recordings SET finished_at = ?, duration_ms = ? WHERE id = ?",
            (time.time(), duration_ms, recording_id),
        )
        db.commit()


def list_recordings(path):
    with closing(sqlite3.connect(path)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("""
            SELECT r.id, r.name, r.created_at, r.finished_at, r.duration_ms,
                   r.graph_version, r.algorithm_version, COUNT(f.sequence) AS frame_count
            FROM simulation_recordings r
            JOIN simulation_frames f ON f.recording_id = r.id
            GROUP BY r.id ORDER BY r.id DESC
        """).fetchall()
    return [dict(row) for row in rows]


def read(path, recording_id):
    with closing(sqlite3.connect(path)) as db:
        db.row_factory = sqlite3.Row
        row = db.execute(
            "SELECT * FROM simulation_recordings WHERE id = ?", (recording_id,)
        ).fetchone()
        if row is None:
            raise LookupError("Recording not found")
        frames = db.execute(
            """SELECT sequence, elapsed_ms, snapshot_json, result_json FROM simulation_frames
               WHERE recording_id = ? ORDER BY sequence""",
            (recording_id,),
        ).fetchall()
    return {
        "format": "gakuna-simulation-recording-v1",
        "id": row["id"], "name": row["name"], "created_at": row["created_at"],
        "finished_at": row["finished_at"], "duration_ms": row["duration_ms"],
        "graph_version": row["graph_version"], "algorithm_version": row["algorithm_version"],
        "graph": json.loads(row["graph_json"]),
        "frames": [{
            "sequence": frame["sequence"], "elapsed_ms": frame["elapsed_ms"],
            "snapshot": json.loads(frame["snapshot_json"]), "result": json.loads(frame["result_json"]),
        } for frame in frames],
    }
