# mc-sleeper

A lightweight Minecraft server sleep/wake proxy. Automatically stops the server when idle and wakes it when a player connects — no client-side changes needed.

## How It Works

```
Player connects to :25565
        │
        ▼
   mc-sleeper (TCP proxy)
        │
        ├── Server stopped → "Waking up..." → Start container → Player reconnects
        │
        └── Server running → Transparent proxy → Normal gameplay
        │
        └── No players for 10 min → Auto-stop container
```

Players just connect to `your-server:25565` as usual. The proxy is completely transparent.

## Features

- **Auto sleep** — Stops Docker container after configurable idle timeout
- **Auto wake** — Starts container when a player tries to connect
- **Transparent proxy** — No client modifications required
- **MC protocol messages** — Shows "waking up" / "starting" status to connecting players
- **Lightweight** — ~8MB memory, pure Python, no external dependencies (except `mcstatus` for player counting)

## Requirements

- Python 3.8+
- Docker
- `mcstatus` (`pip install mcstatus`) — for idle detection via player count query

## Quick Start

```bash
# Clone
git clone https://github.com/JasonJarvan/mc-sleeper.git
cd mc-sleeper

# Configure (edit mc-sleeper.py top section)
#   CONTAINER    — your Docker container name
#   LISTEN_PORT  — player-facing port (default: 25565)
#   SERVER_PORT  — container's host port mapping (default: 25566)
#   IDLE_TIMEOUT_MINUTES — auto-stop after N minutes idle (default: 10)

# Run
python3 mc-sleeper.py
```

## Docker Compose Setup

Your `compose.yaml` should map the container to a different host port so mc-sleeper can bind 25565:

```yaml
services:
  mc:
    image: itzg/minecraft-server
    ports:
      - "25566:25565"  # host:container — NOT 25565:25565
    # ...
```

## Run as systemd Service

```ini
# ~/.config/systemd/user/mc-sleeper.service
[Unit]
Description=Minecraft Server Sleeper
After=docker.service

[Service]
Type=simple
ExecStart=/usr/bin/python3 /path/to/mc-sleeper.py
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
```

```bash
systemctl --user daemon-reload
systemctl --user enable --now mc-sleeper.service
```

## Configuration

Edit the top of `mc-sleeper.py`:

| Variable | Default | Description |
|----------|---------|-------------|
| `CONTAINER` | `mc182` | Docker container name |
| `LISTEN_PORT` | `25565` | Player-facing port |
| `SERVER_PORT` | `25566` | Container's host port |
| `IDLE_TIMEOUT_MINUTES` | `10` | Minutes before auto-stop |
| `CHECK_INTERVAL_SECONDS` | `60` | Idle check interval |
| `START_TIMEOUT_SECONDS` | `180` | Max wait for server start |

## Testing

```bash
cd test/

# Full test (stops and starts server, ~2 min)
python3 test_sleeper.py

# Status-only test (no server interruption)
python3 test_sleeper.py --skip-wake
```

## License

MIT
