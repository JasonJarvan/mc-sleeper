#!/usr/bin/env python3
"""
Minecraft Server Sleeper v2 — TCP proxy approach.

Architecture:
  - Sleeper always listens on port 25565 (the player-facing port)
  - Docker container binds to 25566:25565 (internal)
  - When server is stopped: show "waking up" to connecting players, start container
  - When server is running: proxy TCP traffic from 25565 → 25566
  - When idle: stop container, stop proxying, re-listen on 25565
"""

import socket
import subprocess
import threading
import time
import sys
import logging
from datetime import datetime

# Configuration
CONTAINER = "mc182"
LISTEN_PORT = 25565       # Player-facing port (sleeper always binds this)
SERVER_PORT = 25566       # Container's host port (MC server runs here)
IDLE_TIMEOUT_MINUTES = 10
CHECK_INTERVAL_SECONDS = 60
START_TIMEOUT_SECONDS = 180
LOG_FILE = "/home/shenzhou/Softwares/minecraft/mc-sleeper/mc-sleeper.log"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE),
        logging.StreamHandler(sys.stdout),
    ],
)
log = logging.getLogger("mc-sleeper")

# States
STATE_STOPPED = "stopped"
STATE_STARTING = "starting"
STATE_RUNNING = "running"


def run_cmd(cmd):
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=120)
        return r.stdout.strip(), r.returncode
    except subprocess.TimeoutExpired:
        return "", -1


def is_container_running():
    out, _ = run_cmd(f"docker inspect -f '{{{{.State.Running}}}}' {CONTAINER} 2>/dev/null")
    return "true" in out.lower()


def is_server_ready(since_time=None):
    """Check if server is ready: try actual connection first, then fall back to logs."""
    # Fast path: try connecting to the MC server port directly
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(3)
        sock.connect(("127.0.0.1", SERVER_PORT))
        sock.close()
        return True
    except (OSError, ConnectionError):
        pass
    # Slow path: check logs for startup completion message
    if since_time:
        out, _ = run_cmd(f"docker logs --since {since_time} {CONTAINER} 2>&1")
    else:
        out, _ = run_cmd(f"docker logs --tail 30 {CONTAINER} 2>&1")
    return "Done" in out and "For help" in out


def get_player_count():
    """Query server status via mcstatus."""
    try:
        from mcstatus import JavaServer
        server = JavaServer.lookup(f"127.0.0.1:{SERVER_PORT}")
        status = server.status()
        return status.players.online
    except Exception:
        return -1


def start_container():
    log.info("Starting Docker container %s", CONTAINER)
    start_time = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
    run_cmd(f"docker start {CONTAINER}")
    start = time.time()
    while time.time() - start < START_TIMEOUT_SECONDS:
        if is_server_ready(since_time=start_time):
            log.info("Server is ready!")
            return True
        time.sleep(3)
    log.warning("Server failed to start within %ds", START_TIMEOUT_SECONDS)
    return False


def stop_container():
    log.info("Stopping Docker container %s", CONTAINER)
    run_cmd(f"docker stop {CONTAINER}")


def tcp_proxy(src, dst):
    """Forward data from src to dst until one side closes."""
    try:
        while True:
            data = src.recv(65536)
            if not data:
                break
            dst.sendall(data)
    except (OSError, ConnectionError):
        pass
    finally:
        try:
            src.close()
        except Exception:
            pass
        try:
            dst.close()
        except Exception:
            pass


class SleeperServer:
    def __init__(self):
        self.state = STATE_STOPPED
        self.idle_since = None
        self._lock = threading.Lock()
        self._listener_socket = None
        self._active_proxies = 0
        self._proxy_lock = threading.Lock()

    def _close_listener(self):
        if self._listener_socket:
            try:
                self._listener_socket.close()
            except Exception:
                pass
            self._listener_socket = None

    def _inc_proxy(self):
        with self._proxy_lock:
            self._active_proxies += 1

    def _dec_proxy(self):
        with self._proxy_lock:
            self._active_proxies -= 1

    def handle_client(self, conn, addr):
        """Handle an incoming player connection."""
        with self._lock:
            state = self.state

        if state == STATE_RUNNING:
            # Server is running — proxy to SERVER_PORT
            self._proxy_connection(conn)
        elif state == STATE_STARTING:
            # Server is starting — check if it's actually ready now
            if is_server_ready():
                with self._lock:
                    self.state = STATE_RUNNING
                    self.idle_since = None
                log.info("Server confirmed ready on connection, state → RUNNING")
                self._proxy_connection(conn)
            else:
                self._send_disconnect(conn, "Server is starting, please wait ~60s and reconnect...")
        else:
            # Server is stopped — wake it up
            self._send_disconnect(conn, "Server is waking up, please wait ~60s and reconnect...")
            with self._lock:
                if self.state == STATE_STOPPED:
                    self.state = STATE_STARTING
                    threading.Thread(target=self._do_wake, daemon=True).start()

    def _proxy_connection(self, conn):
        """Proxy a player's connection to the MC server."""
        try:
            server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            server_sock.settimeout(10)
            server_sock.connect(("127.0.0.1", SERVER_PORT))
        except Exception as e:
            log.warning("Failed to connect to server port %d: %s", SERVER_PORT, e)
            # Server might have stopped — trigger wake-up
            self._send_disconnect(conn, "Server is waking up, please wait ~60s and reconnect...")
            with self._lock:
                if self.state == STATE_RUNNING:
                    self.state = STATE_STARTING
                    threading.Thread(target=self._do_wake, daemon=True).start()
            return

        self._inc_proxy()
        # Bidirectional proxy
        t1 = threading.Thread(target=tcp_proxy, args=(conn, server_sock), daemon=True)
        t2 = threading.Thread(target=tcp_proxy, args=(server_sock, conn), daemon=True)
        t1.start()
        t2.start()
        t1.join()
        t2.join()
        self._dec_proxy()

    def _send_disconnect(self, conn, message):
        """Send a disconnect message to the player (MC protocol)."""
        try:
            # Build a MC 1.18.2 disconnect packet (login disconnect, JSON chat)
            import json
            chat = json.dumps({"text": message, "color": "yellow"})
            chat_bytes = chat.encode("utf-8")

            # Varint encode helper
            def encode_varint(val):
                out = b""
                while True:
                    b = val & 0x7F
                    val >>= 7
                    if val:
                        out += bytes([b | 0x80])
                    else:
                        out += bytes([b])
                        break
                return out

            # Packet: length (varint) + packet_id (varint) + chat (varint-len + bytes)
            payload = encode_varint(0x00) + encode_varint(len(chat_bytes)) + chat_bytes
            packet = encode_varint(len(payload)) + payload

            conn.sendall(packet)
        except Exception:
            pass
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def _do_wake(self):
        """Start the container and transition to RUNNING state."""
        ok = start_container()
        with self._lock:
            if ok:
                self.state = STATE_RUNNING
                self.idle_since = None
                log.info("State → RUNNING, proxying on port %d → %d", LISTEN_PORT, SERVER_PORT)
            else:
                self.state = STATE_STOPPED
                log.error("Failed to start container, back to STOPPED")

    def idle_monitor(self):
        """Monitor player count, stop container when idle."""
        while True:
            time.sleep(CHECK_INTERVAL_SECONDS)
            with self._lock:
                if self.state != STATE_RUNNING:
                    continue

            if not is_container_running():
                with self._lock:
                    self.state = STATE_STOPPED
                    self.idle_since = None
                log.info("Container stopped externally, state → STOPPED")
                continue

            count = get_player_count()
            if count > 0:
                with self._lock:
                    self.idle_since = None
            else:
                with self._lock:
                    if self.idle_since is None:
                        self.idle_since = datetime.now()

                if self.idle_since:
                    idle_min = (datetime.now() - self.idle_since).total_seconds() / 60
                    if idle_min >= IDLE_TIMEOUT_MINUTES:
                        # Wait for active proxies to close
                        with self._proxy_lock:
                            if self._active_proxies > 0:
                                log.info("Idle but %d active connections, waiting...", self._active_proxies)
                                self.idle_since = datetime.now()
                                continue

                        stop_container()
                        with self._lock:
                            self.state = STATE_STOPPED
                            self.idle_since = None
                        log.info("Server stopped after %.0f min idle", idle_min)

    def run(self):
        # Check initial state
        if is_container_running():
            self.state = STATE_RUNNING
            log.info("Container already running, state → RUNNING, proxying %d → %d", LISTEN_PORT, SERVER_PORT)
        else:
            self.state = STATE_STOPPED
            log.info("Container stopped, state → STOPPED")

        # Start listener — always on LISTEN_PORT
        try:
            server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            server.bind(("0.0.0.0", LISTEN_PORT))
            server.listen(128)
            self._listener_socket = server
            log.info("Listening on port %d", LISTEN_PORT)
        except OSError as e:
            log.error("Failed to bind port %d: %s", LISTEN_PORT, e)
            sys.exit(1)

        # Start idle monitor
        threading.Thread(target=self.idle_monitor, daemon=True).start()

        # Accept loop
        while True:
            try:
                conn, addr = server.accept()
                threading.Thread(target=self.handle_client, args=(conn, addr), daemon=True).start()
            except OSError as e:
                log.error("Accept error: %s", e)
                break


if __name__ == "__main__":
    SleeperServer().run()
