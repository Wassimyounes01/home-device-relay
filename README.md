# Home Device Relay

**Control a TV by name while keeping its address and credentials on your home network.** Send a request such as `living-room power-on` from a phone or computer. A relay on the TV’s Wi-Fi looks up the action locally and reports the outcome.

[Quick start](#quick-start) · [How it works](#how-it-works) · [Device setup](#device-setup) · [Local queue](#local-queue) · [Phone setup](#phone-setup) · [Job states](#job-states)

## Can you test a TV shortcut without switching on the TV?

A family wants one shortcut for turning on the living-room TV. With the included example inventory, the request `living-room power-on` returns `simulated`. This lets you check that the name and action are recognized before sending anything to the television.

- **Check a new shortcut** — Try a supported TV action in simulation. Catch a misspelled room or unknown command before connecting the control.
- **Organize several devices** — Keep the TV and a media bridge in separate inventory entries. Update the local address in one place when a device moves.

> [!TIP]
> Inspect [the fictional devices](examples/devices.example.json). Run `python -m home_device_relay run living-room power-on --inventory examples/devices.example.json` in simulation mode.

A simulation confirms the local request. It cannot prove a real TV is reachable or supports the selected action.

## Keep a delayed TV command from firing after everyone leaves

A shortcut that waits indefinitely for an offline controller can deliver a power command long after the person who requested it has left the room.

**Worked example** — Using the sample inventory and simulation, queue `living-room power-off` while the relay is stopped. Leave it unclaimed for more than two minutes, then check the job status. Expect `expired`. Now let the relay request its next job. It should skip the old command. Submit a fresh request under a new ID and check for `simulated`.

**What you gain** — You can test how the queue handles stale commands without affecting a television. A claimed job with a missing acknowledgement instead becomes `unknown` after its deadline.

**When to keep it simple** — For one device in reach, a remote is simpler. A simulated result cannot confirm the TV’s physical state.

[Compare related tools](../../../genesis-suite/blob/codex/initial-release/TOOLS.md) · [Test against your current workflow](../../../genesis-suite/blob/codex/initial-release/WORKFLOWS.md)

## Quick start

Use **Python 3.11+ with SQLite** from the repository root. Try a simulation before connecting a device.

```sh
python -m home_device_relay run living-room power-on --inventory examples/devices.example.json
```

Expected output

```json
{"state": "simulated"}
```

This checks the [sample inventory](examples/devices.example.json) without sending a command to a TV. **The `run` and `relay` commands simulate by default.** Add `--send` only when you intend to act on a device.

Install with `python -m pip install .` to add the `home-relay` command. Run `python -m unittest discover -s tests -v` for offline checks of role separation, duplicate jobs, concurrent claims and a queue round trip. The suite starts a temporary loopback broker and mocks device actions.

## How it works

```text
Controller  ── queue, status ──▶  Broker  ◀── claim, result ──  Relay  ──▶  TV
                                  SQLite                     local inventory
```

- **Controller** submits an alias, an action and a job ID. It can check the job’s status later.
- **Broker** holds one inventory’s queue in SQLite. It tracks IDs, aliases, action names, status and claim receipts.
- **Relay** polls for work on the device network. Its local inventory determines which actions are allowed and where to send them. Device addresses, credentials and response bodies stay on the relay.

## Device setup

1. **Find the TV.** Run `python -m home_device_relay discover` on its Wi-Fi to look for Roku and DIAL responses over SSDP. You can also find the address on your router. Some TVs require you to enable local control.
2. **Define the allowed actions.** Copy [the example](examples/devices.example.json) to `devices.json` on the relay. Replace the sample addresses and hardware ID. Give each device a stable private IPv4 address.
3. **Preview locally.** Run `python -m home_device_relay run living-room power-on`. After checking the inventory, append `--send` to issue that command.

| Action kind | Inventory fields | Local operation |
| --- | --- | --- |
| `roku` | `"key": "PowerOn"`, `"PowerOff"` or `"Power"` | Roku ECP keypress on port 8060 |
| `sony` | `"on": true` or `false`, optional `"psk_env": "TV_PSK"` | Bravia power request on port 80, with the key read from a local environment variable |
| `wake` | `"mac": "02:00:00:00:00:01"` | Wake-on-LAN broadcast on port 9 |
| `samsung-toggle` | Optional `port` | Power key over WebSocket on port 8001 for a compatible, paired TV. Install `python -m pip install ".[samsung]"` first. |
| `http` | `path`, optional `method` and JSON `body` | GET, POST or PUT to a local bridge, such as a home automation service controlling a webOS TV |

All actions accept a numeric `port` override. **Use trusted Wi-Fi.** HTTP device actions use plain HTTP with redirects disabled. Keep credentials and your actual inventory private.

## Local queue

This simulation runs the broker, controller and relay on one computer. Use **two different random keys** of at least 32 printable ASCII characters without spaces. In a POSIX shell, run the following together using a fresh database and an unused port.

```sh
export CONTROL_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
export RELAY_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
export BROKER_URL="http://127.0.0.1:8787"
python -m home_device_relay serve --db relay.sqlite &
broker_pid=$!
sleep 1
python -m home_device_relay queue living-room power-off --id test-01
python -m home_device_relay relay --inventory examples/devices.example.json
python -m home_device_relay status test-01
kill "$broker_pid"
```

The job should move from `queued` to `simulated`. **A simulation consumes its job.** Use a fresh ID for each intentional action. Repeating the same ID, alias and action returns the existing state. A conflicting request is rejected.

**Windows.** Set `$env:CONTROL_KEY` and `$env:RELAY_KEY` in PowerShell and run the broker in a separate terminal. Use the matching controller key for `queue` and `status`, and the matching relay key for `relay`. Use the local broker URL above. Stop the server with Ctrl+C.

## Phone setup

The broker listens on `127.0.0.1:8787`. Route a **private HTTPS endpoint** through your VPN’s reverse proxy to that listener. Use the root HTTPS URL for `BROKER_URL` on the phone. Keep the controller and relay keys separate.

### Phone as controller

In iOS Shortcuts, use **Generate UUID** for the job ID and **Get Contents of URL** for each POST. Set the `Authorization` header to `Bearer <controller key>` using a private key source.

| Endpoint | JSON body |
| --- | --- |
| `/queue` | `{"device":"living-room","action":"power-on","id":"<unique-id>"}` |
| `/status` | `{"id":"<same-id>"}` |

Replace both ID placeholders with the same generated UUID. The relay’s `--send` setting determines whether the request controls a physical device.

### Phone as relay

Copy the package folder and inventory into an iOS Python environment with local network access. Set `BROKER_URL` and `RELAY_KEY`. On the TV’s Wi-Fi, run `python -m home_device_relay relay --inventory devices.json --loop` to simulate polling. Add `--send` for physical control. Keep the session in the foreground. A home computer on that network can also run the relay.

## Job states

| State | Meaning |
| --- | --- |
| `queued` → `expired` | No relay claimed the job within two minutes. |
| `claimed` → `unknown` | A relay claimed the job but supplied no result within one minute. **Check the device before retrying a toggle.** |
| `simulated` | The relay consumed the job without acting on hardware. |
| `sent` | The relay dispatched the request or received protocol acceptance. Verify the physical state on the TV. |
| `failed` | The relay could not complete the action. Check its local inventory and connection. |

The broker retains job IDs and results across restarts in its SQLite file.
