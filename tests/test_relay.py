import json
import secrets
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from home_device_relay.broker import make_server
from home_device_relay.__main__ import parser, run
from home_device_relay.client import Client
from home_device_relay.devices import execute, load_inventory, magic_packet, private_ip

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "devices.example.json"


class DeviceTests(unittest.TestCase):
    def test_reconnect_only_for_a_polling_relay(self):
        args = parser().parse_args(["relay", "--inventory", str(EXAMPLE)])
        with (
            patch.dict("os.environ", {"RELAY_KEY": secrets.token_hex(32)}),
            patch.object(
                Client,
                "process_one",
                side_effect=[ConnectionError, TimeoutError, KeyboardInterrupt],
            ),
            patch("time.sleep") as wait,
            patch("sys.stderr"),
        ):
            with self.assertRaises(ConnectionError):
                run(args)
            wait.assert_not_called()
            args.loop = True
            with self.assertRaises(KeyboardInterrupt):
                run(args)
            wait.assert_called_once_with(3)

    def test_example_has_no_side_effects(self):
        with patch("socket.socket", side_effect=AssertionError("network call")):
            inventory = load_inventory(EXAMPLE)
            for device, entry in inventory.items():
                for action in entry["actions"]:
                    self.assertEqual(execute(inventory, device, action), "simulated")

    def test_address_validation(self):
        for invalid in (
            "localhost",
            "127.0.0.1",
            "203.0.113.20",
            "169.254.1.2",
            "::1",
            1,
            None,
        ):
            with self.subTest(value=invalid), self.assertRaises(ValueError):
                private_ip(invalid)

    def test_power_request_and_redirect_handling(self):
        inventory = load_inventory(EXAMPLE)
        with patch("http.client.HTTPConnection") as connection:
            response = connection.return_value.getresponse.return_value
            response.status = 204
            self.assertEqual(
                execute(inventory, "living-room", "power-off", dry_run=False), "sent"
            )
            connection.return_value.request.assert_called_once_with(
                "POST", "/keypress/PowerOff", None, {}
            )
            response.status = 302
            with self.assertRaises(OSError):
                execute(inventory, "living-room", "power-off", dry_run=False)
            self.assertEqual(connection.return_value.request.call_count, 2)

    def test_invalid_inventory_rejected(self):
        for bad in (
            {"port": True},
            {"port": 65536},
            {"path": "//example.org"},
            {"method": "TRACE"},
        ):
            inventory = load_inventory(EXAMPLE)
            inventory["media-bridge"]["actions"]["status"].update(bad)
            with self.assertRaises(ValueError):
                execute(inventory, "media-bridge", "status")

    def test_magic_packet(self):
        self.assertEqual(len(magic_packet("02:00:00:00:00:01")), 102)
        with self.assertRaises(ValueError):
            magic_packet("incomplete")

    def test_remote_broker_requires_https(self):
        with self.assertRaises(ValueError):
            Client("http://example.org", "unused")


class QueueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        keys = (secrets.token_urlsafe(32), secrets.token_urlsafe(32))
        server = make_server(Path(directory.name) / "relay.sqlite", 0, *keys)
        cls.addClassCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        cls.addClassCleanup(thread.join)
        cls.addClassCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_port}"
        cls.control, cls.relay = [Client(url, key) for key in keys]
        cls.inventory = load_inventory(EXAMPLE)

    def job(self):
        return {
            "id": secrets.token_hex(8),
            "device": "living-room",
            "action": "power-on",
        }

    def test_loopback_round_trip(self):
        job = self.job()
        self.control.post("/queue", job)
        result = self.relay.process_one(self.inventory)
        self.assertEqual(result, {"id": job["id"], "state": "simulated"})
        self.assertEqual(self.control.post("/status", {"id": job["id"]}), result)
        self.assertEqual(self.control.post("/queue", job), result)
        self.assertEqual(self.relay.process_one(self.inventory)["state"], "idle")
        with self.assertRaises(OSError):
            self.control.post("/queue", dict(job, action="power-off"))

    def test_separate_roles(self):
        with self.assertRaisesRegex(OSError, "403"):
            self.control.post("/next", {})
        with self.assertRaisesRegex(OSError, "403"):
            self.relay.post("/queue", self.job())

    def test_unconfigured_name_fails_privately(self):
        self.control.post("/queue", dict(self.job(), device="not-paired"))
        result = self.relay.process_one(self.inventory)
        self.assertEqual(result["state"], "failed")
        self.assertNotIn("not-paired", json.dumps(result))

    def test_competing_pollers_claim_once(self):
        self.control.post("/queue", self.job())
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(lambda _: self.relay.post("/next", {}), range(3)))
        claims = [result for result in results if result]
        self.assertEqual(len(claims), 1)
        claim = claims[0]
        with self.assertRaises(OSError):
            self.relay.post("/complete", dict(claim, receipt="wrong", state="sent"))
        self.relay.post("/complete", dict(claim, state="simulated"))

    def test_expired_claim_stays_closed(self):
        job = self.job()
        self.control.post("/queue", job)
        self.relay.post("/next", {})
        with patch("home_device_relay.broker.time.time", return_value=4_000_000_000):
            self.assertEqual(self.control.post("/status", job)["state"], "unknown")
        self.assertEqual(self.relay.post("/next", {}), {})
