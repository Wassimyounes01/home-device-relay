# Home Device Relay

Control named TV and media actions from a phone or a computer. A small broker queues requests. A relay on the device's Wi-Fi pulls each request, looks up the action in its **local inventory**, and reports the result. The controller needs only a device alias and an action name.

```text
Controller ── queue, status ──▶ Broker ◀── claim, result ── Relay ──▶ TV
                                SQLite                     local inventory
```

Python 3.11+ with SQLite is enough for the core package. Run the examples from the repository root. Installing with `python -m pip install .` also provides the `home-relay` command.

## Start with a simulation

```sh
python -m home_device_relay run living-room power-on --inventory examples/devices.example.json
python -m unittest discover -s tests -v
```

Expect `{"state": "simulated"}`. The test suite starts a temporary loopback broker and checks role separation, duplicate jobs, concurrent claims and a round trip. The device calls in the tests use mocks.

## Control a device on your Wi-Fi

1. Run `python -m home_device_relay discover` on the device network. It listens for Roku and DIAL responses over SSDP. A TV may need local control enabled. You can also read its address from your router.
2. Copy [the sample inventory](examples/devices.example.json) to `devices.json` on the relay. Replace the sample addresses and hardware ID with your own. Give the device a stable address and define the actions you want the relay to accept.
3. Preview with `python -m home_device_relay run living-room power-on`. To send that command, append `--send`.

| Action kind | Local inventory settings | What happens |
| --- | --- | --- |
| `roku` | `"key": "PowerOn"`, `"PowerOff"` or `"Power"` | Roku ECP keypress on port 8060 |
| `sony` | `"on": true` or `false`, optional `"psk_env": "TV_PSK"` | Bravia power request on port 80. The key comes from a local environment variable |
| `wake` | `"mac": "02:00:00:00:00:01"` | Wake-on-LAN broadcast on port 9 |
| `samsung-toggle` | Optional `port` | Power key on a compatible, paired TV using WebSocket port 8001. Install with `python -m pip install ".[samsung]"` |
| `http` | `path`, optional `method` and JSON `body` | GET, POST or PUT on a local bridge, for example a home automation service that controls a webOS TV |

Each action accepts a numeric `port` override. Destinations must be private IPv4 addresses. HTTP device actions use local plain HTTP with redirects disabled. Use trusted Wi-Fi and keep device credentials on the relay. The broker receives command IDs, aliases, action names and status only.

## Try the queue on one computer

Use two separate, random keys of at least 32 printable ASCII characters. To create temporary keys for this example in a POSIX shell, run the following commands together.

```sh
export CONTROL_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
export RELAY_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
python -m home_device_relay serve --db relay.sqlite &
broker_pid=$!
sleep 1
python -m home_device_relay queue living-room power-off --id test-01
python -m home_device_relay relay --inventory examples/devices.example.json
python -m home_device_relay status test-01
kill "$broker_pid"
```

On Windows, set `$env:CONTROL_KEY` and `$env:RELAY_KEY` in PowerShell and run the server in a separate terminal. Supply the same controller key in the submitting shell and the relay key in the polling shell. Use a new job ID for each intentional action. Reusing an ID with the same action returns its previous state.

## Connect a phone

Run the broker on your computer. It listens on `127.0.0.1:8787`. To reach it from a phone, route a private HTTPS endpoint through your VPN's reverse proxy to that listener. Set `BROKER_URL` to the root HTTPS URL on the phone. Keep the controller and relay keys separate.

- **Phone as controller.** In iOS Shortcuts, use Get Contents of URL to POST JSON to `/queue` with `{"device":"living-room","action":"power-on","id":"<unique-id>"}`. Replace the ID with the output of Generate UUID. Set the Authorization header to `Bearer <controller key>` using a private key source. To check the result, POST `{"id":"<same-id>"}` to `/status` with the same header.
- **Phone as relay.** In an iOS Python environment with local network access, copy the package folder and your inventory. Set `BROKER_URL` and `RELAY_KEY`, then run `python -m home_device_relay relay --inventory devices.json --loop --send` on the TV's Wi-Fi. Keep the session in the foreground. A home computer on that Wi-Fi can also run the relay.

One broker serves one inventory. Run the relay without `--send` for a simulation. A simulation consumes its job. A queued job expires after two minutes. A claim with no result after one minute becomes `unknown`. Check the device before submitting another toggle. The broker retains IDs and outcomes in its SQLite file across restarts. A `sent` outcome records dispatch or protocol acceptance. Check the TV itself for physical power state.
