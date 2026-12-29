"""Loopback command broker with separate controller and relay roles."""

from __future__ import annotations

import json
import secrets
import sqlite3
import time
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .devices import name


class Queue:
    """One relay per database. A claimed command is never delivered twice."""

    def __init__(self, filename):
        self.path = filename
        with closing(sqlite3.connect(filename)) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, device TEXT, action TEXT,
                    state TEXT, expires INTEGER, receipt TEXT
                )
            """)

    def request(self, route, data):
        now = int(time.time())
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "UPDATE jobs SET state='expired' WHERE state='queued' AND expires<=?",
                (now,),
            )
            db.execute(
                "UPDATE jobs SET state='unknown' WHERE state='claimed' AND expires<=?",
                (now,),
            )
            if route == "/next":
                row = db.execute(
                    "SELECT id,device,action FROM jobs WHERE state='queued' ORDER BY rowid LIMIT 1"
                ).fetchone()
                if not row:
                    return {}
                job_id, device, action = row
                receipt = secrets.token_hex(24)
                db.execute(
                    "UPDATE jobs SET state='claimed',expires=?,receipt=? WHERE id=?",
                    (now + 60, receipt, job_id),
                )
                return {
                    "id": job_id,
                    "device": device,
                    "action": action,
                    "receipt": receipt,
                }

            job_id = name(data["id"])
            if route == "/queue":
                device, action = name(data["device"]), name(data["action"])
                db.execute(
                    "INSERT OR IGNORE INTO jobs VALUES (?,?,?,'queued',?,NULL)",
                    (job_id, device, action, now + 120),
                )
                row = db.execute(
                    "SELECT device,action FROM jobs WHERE id=?", (job_id,)
                ).fetchone()
                if row != (device, action):
                    raise ValueError("Job ID conflict")
            elif route == "/complete":
                if data["state"] not in ("sent", "failed", "simulated"):
                    raise ValueError("Invalid job result")
                changed = db.execute(
                    "UPDATE jobs SET state=?,receipt=NULL WHERE id=? AND receipt=? AND state='claimed'",
                    (data["state"], job_id, name(data["receipt"])),
                )
                if changed.rowcount != 1:
                    raise ValueError("Unknown or expired claim")
            elif route != "/status":
                raise ValueError("Unknown endpoint")
            row = db.execute("SELECT state FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not row:
                raise ValueError("Unknown ID")
            return {"id": job_id, "state": row[0]}


class Handler(BaseHTTPRequestHandler):
    timeout = 10

    def log_message(self, *args):
        pass

    def _reply(self, code, value):
        body = json.dumps(value).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self._reply(400, {"error": "Invalid size"})
        if not 0 < size <= 2048 or self.headers.get("Transfer-Encoding"):
            return self._reply(400, {"error": "Invalid size"})
        # Drain the bounded request before replying so Windows sends the status
        # instead of resetting a socket with unread bytes on a role mismatch.
        body = self.rfile.read(size)
        expected = self.server.roles.get(self.path)
        auth = self.headers.get("Authorization", "")
        if not expected or not secrets.compare_digest(
            auth.encode(), b"Bearer " + expected
        ):
            return self._reply(403, {"error": "Forbidden"})
        try:
            data = json.loads(body)
            if not isinstance(data, dict):
                raise ValueError("Expected an object")
            result = self.server.queue.request(self.path, data)
        except (ValueError, TypeError, KeyError, RecursionError):
            return self._reply(400, {"error": "Invalid request or job state"})
        except sqlite3.Error:
            return self._reply(503, {"error": "Queue unavailable"})
        self._reply(200, result)


def make_server(filename, port, control_key, relay_key):
    for key in (control_key, relay_key):
        if len(key) < 32 or not key.isascii() or not key.isprintable() or " " in key:
            raise ValueError(
                "Use two different printable ASCII keys of at least 32 characters"
            )
    if control_key == relay_key:
        raise ValueError("The controller and relay need different keys")
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler, bind_and_activate=False)
    try:
        server.queue = Queue(filename)
        server.roles = {
            "/queue": control_key.encode(),
            "/status": control_key.encode(),
            "/next": relay_key.encode(),
            "/complete": relay_key.encode(),
        }
        server.server_bind()
        server.server_activate()
    except Exception:
        server.server_close()
        raise
    return server
