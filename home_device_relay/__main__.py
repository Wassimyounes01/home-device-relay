"""Command-line interface for a single household's device relay."""

import argparse
import json
import os
import secrets
import socket
import sys
import time

from .broker import make_server
from .client import Client
from .devices import discover, execute, load_inventory


def parser():
    command = argparse.ArgumentParser(prog="home-relay")
    command.add_argument(
        "--url", default=os.getenv("BROKER_URL", "http://127.0.0.1:8787")
    )
    commands = command.add_subparsers(dest="command", required=True)
    commands.add_parser(
        "discover", help="List local media devices advertising over SSDP"
    )
    server = commands.add_parser("serve", help="Start the loopback broker")
    server.add_argument("--db", default="relay.sqlite")
    server.add_argument("--port", type=int, default=8787)
    for mode in ("run", "queue", "relay", "status"):
        sub = commands.add_parser(mode)
        if mode in ("run", "queue"):
            sub.add_argument("device")
            sub.add_argument("action")
        if mode in ("run", "relay"):
            sub.add_argument("--inventory", default="devices.json")
            sub.add_argument(
                "--send", action="store_true", help="Enable physical device actions"
            )
        if mode == "queue":
            sub.add_argument(
                "--id",
                default=secrets.token_hex(12),
                help="Reuse this ID to retry a submission",
            )
        if mode == "relay":
            sub.add_argument(
                "--loop", action="store_true", help="Keep polling every three seconds"
            )
        if mode == "status":
            sub.add_argument("id")
    return command


def run(args):
    if args.command == "discover":
        return {"devices": discover()}
    if args.command == "serve":
        with make_server(
            args.db, args.port, os.environ["CONTROL_KEY"], os.environ["RELAY_KEY"]
        ) as server:
            print(f"Listening on 127.0.0.1:{server.server_port}", flush=True)
            server.serve_forever()
    if args.command in ("run", "relay"):
        inventory = load_inventory(args.inventory)
        if args.command == "run":
            return {
                "state": execute(
                    inventory, args.device, args.action, dry_run=not args.send
                )
            }
        client = Client(args.url, os.environ["RELAY_KEY"])
        backoff = 3
        while True:
            try:
                outcome = client.process_one(inventory, dry_run=not args.send)
            except (ConnectionError, TimeoutError, socket.gaierror):
                if not args.loop:
                    raise
                print(
                    f"Broker unavailable. Polling again in {backoff}s.", file=sys.stderr
                )
                time.sleep(backoff)
                backoff = min(60, backoff * 2)
                continue
            backoff = 3
            if not args.loop:
                return outcome
            if outcome["state"] != "idle":
                print(json.dumps(outcome), flush=True)
            time.sleep(3)
    client = Client(args.url, os.environ["CONTROL_KEY"])
    if args.command == "status":
        return client.post("/status", {"id": args.id})
    return client.post(
        "/queue", {"id": args.id, "device": args.device, "action": args.action}
    )


def main():
    try:
        result = run(parser().parse_args())
    except KeyboardInterrupt:
        return 0
    except (KeyError, ValueError, OSError, RuntimeError) as error:
        print(f"Relay error: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result))
    return int(result.get("state") in ("failed", "expired", "unknown"))


if __name__ == "__main__":
    sys.exit(main())
