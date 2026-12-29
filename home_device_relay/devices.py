"""Local media controls. Only the device-side inventory supplies network destinations."""

from __future__ import annotations

import base64
import http.client
import ipaddress
import json
import os
import re
import socket
import time
from pathlib import Path
from urllib.parse import quote

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,62}")
_LAN_NETS = tuple(
    ipaddress.ip_network(cidr)
    for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)
_MAC = re.compile(r"(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}")


def name(value):
    if not isinstance(value, str) or not _NAME.fullmatch(value):
        raise ValueError(
            "Use a short device or action name with letters, digits, - or _"
        )
    return value


def private_ip(value):
    if not isinstance(value, str):
        raise ValueError("A private IPv4 address is required")
    address = ipaddress.IPv4Address(value)
    if not any(address in network for network in _LAN_NETS):
        raise ValueError("Device addresses must be in RFC 1918 private IPv4 space")
    return str(address)


def port(value):
    if type(value) is not int or not 1 <= value <= 65535:
        raise ValueError("Invalid device port")
    return value


def magic_packet(mac):
    if not isinstance(mac, str) or not _MAC.fullmatch(mac):
        raise ValueError("Use six pairs of hexadecimal digits for the MAC address")
    raw = bytes.fromhex(mac.replace("-", "").replace(":", ""))
    return b"\xff" * 6 + raw * 16


def load_inventory(filename):
    devices = json.loads(Path(filename).read_text(encoding="utf-8"))
    if not isinstance(devices, dict) or not devices:
        raise ValueError("Provide a nonempty device map")
    for alias, device in devices.items():
        name(alias)
        if not isinstance(device, dict) or not isinstance(device.get("actions"), dict):
            raise ValueError("Each device needs a map of actions")
        private_ip(device.get("ip"))
        for action in device["actions"]:
            execute(devices, alias, name(action), dry_run=True)
    return devices


def discover(seconds=1.5):
    """Listen for standard TV advertisements after an SSDP media search."""
    if not 0 < seconds <= 5:
        raise ValueError("Choose a discovery timeout of up to five seconds")
    hits = set()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) as sock:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
        for target in (
            "urn:roku-com:device:player:1-0",
            "urn:dial-multiscreen-org:service:dial:1",
        ):
            message = (
                "M-SEARCH * HTTP/1.1\r\n"
                "HOST: 239.255.255.250:1900\r\n"
                'MAN: "ssdp:discover"\r\n'
                "MX: 1\r\n"
                f"ST: {target}\r\n\r\n"
            ).encode("ascii")
            sock.sendto(message, ("239.255.255.250", 1900))
        deadline = time.monotonic() + seconds
        while (remaining := deadline - time.monotonic()) > 0:
            sock.settimeout(remaining)
            try:
                packet, peer = sock.recvfrom(4096)
                if packet.startswith(b"HTTP/1.1 200 "):
                    hits.add(private_ip(peer[0]))
            except TimeoutError:
                break
            except ValueError:
                continue
    return sorted(hits)


def _http(ip, spec, dry_run):
    kind = spec["kind"]
    headers = {}
    body = None
    method = "POST"
    if kind == "roku":
        key = spec.get("key")
        if key not in ("PowerOn", "PowerOff", "Power"):
            raise ValueError("Unknown power key")
        path = "/keypress/" + key
        default_port = 8060
    elif kind == "sony":
        if type(spec.get("on")) is not bool:
            raise ValueError("Sony requires a boolean on value")
        path = "/sony/system"
        default_port = 80
        body = {
            "method": "setPowerStatus",
            "id": 1,
            "params": [{"status": spec["on"]}],
            "version": "1.0",
        }
        if not dry_run and spec.get("psk_env"):
            headers["X-Auth-PSK"] = os.environ[name(spec["psk_env"])]
    else:
        default_port = 80
        method = spec.get("method", "POST")
        path = spec.get("path")
        body = spec.get("body")
        if method not in ("GET", "POST", "PUT") or not isinstance(path, str):
            raise ValueError("Specify a method and local path")
        if (
            not re.fullmatch(r"/[A-Za-z0-9_./~-]{0,511}", path)
            or "//" in path
            or ".." in path.split("/")
        ):
            raise ValueError("Use a simple absolute path on the configured device")
    number = port(spec.get("port", default_port))
    if dry_run:
        return
    if body is not None:
        body = json.dumps(body, allow_nan=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    connection = http.client.HTTPConnection(ip, number, timeout=4)
    try:
        connection.request(method, path, body, headers)
        response = connection.getresponse()
        if not 200 <= response.status < 300:
            raise OSError(f"Device returned HTTP {response.status}")
        if kind == "sony" and "error" in json.loads(response.read(8192)):
            raise OSError("Device rejected the power command")
    finally:
        connection.close()


def _samsung_toggle(ip, number):
    try:
        from websockets.sync.client import connect
    except ImportError as exc:
        raise RuntimeError("Install the samsung extra for WebSocket control") from exc
    label = quote(base64.b64encode(b"Device Relay").decode("ascii"), safe="")
    url = f"ws://{ip}:{number}/api/v2/channels/samsung.remote.control?name={label}"
    with connect(url, proxy=None, open_timeout=4, close_timeout=2) as channel:
        if json.loads(channel.recv(timeout=6)).get("event") != "ms.channel.connect":
            raise OSError("TV pairing required")
        channel.send(
            json.dumps(
                {
                    "method": "ms.remote.control",
                    "params": {
                        "Cmd": "Click",
                        "DataOfCmd": "KEY_POWER",
                        "Option": "false",
                        "TypeOfRemote": "SendRemoteKey",
                    },
                }
            )
        )


def execute(inventory, device, action, *, dry_run=True):
    """Resolve an allowlisted operation locally. Never return LAN response bodies."""
    entry = inventory[name(device)]
    ip = private_ip(entry["ip"])
    spec = entry["actions"][name(action)]
    if not isinstance(spec, dict):
        raise ValueError("Expected a device action object")
    kind = spec.get("kind")
    if kind in ("roku", "sony", "http"):
        _http(ip, spec, dry_run)
    elif kind == "wake":
        packet = magic_packet(spec.get("mac"))
        number = port(spec.get("port", 9))
        if not dry_run:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                sock.sendto(packet, ("255.255.255.255", number))
    elif kind == "samsung-toggle":
        number = port(spec.get("port", 8001))
        if not dry_run:
            _samsung_toggle(ip, number)
    else:
        raise ValueError("Unsupported device action")
    return "simulated" if dry_run else "sent"
