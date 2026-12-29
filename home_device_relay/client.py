"""Private broker client. Resolve actions on the phone or home computer."""

import http.client
import json
from urllib.parse import urlsplit

from .devices import execute


class Client:
    def __init__(self, address, key):
        parsed = urlsplit(address)
        if (
            not parsed.hostname
            or parsed.username is not None
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Use the root URL of the broker")
        if parsed.scheme == "https":
            self.transport = http.client.HTTPSConnection
        elif parsed.scheme == "http" and parsed.hostname == "127.0.0.1":
            self.transport = http.client.HTTPConnection
        else:
            raise ValueError("Use HTTPS for a remote broker")
        self.host = parsed.hostname
        self.port = parsed.port
        self.key = key

    def post(self, path, data):
        connection = self.transport(self.host, self.port, timeout=10)
        try:
            connection.request(
                "POST",
                path,
                json.dumps(data).encode(),
                {
                    "Content-Type": "application/json",
                    "Authorization": "Bearer " + self.key,
                },
            )
            response = connection.getresponse()
            body = response.read(4096)
            if response.status in (502, 503, 504):
                raise ConnectionError("Broker unavailable")
            if response.status != 200:
                raise OSError(f"Broker returned HTTP {response.status}")
            return json.loads(body)
        finally:
            connection.close()

    def process_one(self, inventory, *, dry_run=True):
        job = self.post("/next", {})
        if not job:
            return {"state": "idle"}
        try:
            state = execute(inventory, job["device"], job["action"], dry_run=dry_run)
        except Exception:
            # Never transmit a local device address, secret, HTTP body or exception trace.
            state = "failed"
        return self.post(
            "/complete", {"id": job["id"], "receipt": job["receipt"], "state": state}
        )
