#!/usr/bin/env python3
"""
mc-sleeper smoke test.

Tests:
  1. Status request while server is running (proxy should forward to MC)
  2. Wake-on-connect: stop server, connect, expect disconnect message, wait for server to start, then verify connectivity

Usage:
  python3 test_sleeper.py [--host HOST] [--port PORT]
"""

import socket
import json
import time
import sys
import argparse
import subprocess

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 25565
CONTAINER = "mc182"
SERVER_PORT = 25566
WAKE_TIMEOUT = 120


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


def decode_varint(data, offset):
    val = 0
    shift = 0
    while True:
        b = data[offset]
        val |= (b & 0x7F) << shift
        offset += 1
        if not (b & 0x80):
            break
        shift += 7
    return val, offset


def build_status_request(host, port):
    handshake_payload = (
        encode_varint(0x00)
        + encode_varint(758)
        + encode_varint(len(host))
        + host.encode()
        + port.to_bytes(2, "big")
        + encode_varint(1)
    )
    handshake_packet = encode_varint(len(handshake_payload)) + handshake_payload
    status_payload = encode_varint(0x00)
    status_packet = encode_varint(len(status_payload)) + status_payload
    return handshake_packet + status_packet


def parse_mc_response(data):
    """Parse MC response. Returns (type, dict). type is 'status' or 'disconnect'."""
    try:
        pkt_len, pos = decode_varint(data, 0)
        pkt_id, pos = decode_varint(data, pos)
        str_len, pos = decode_varint(data, pos)
        json_str = data[pos : pos + str_len].decode("utf-8")
        obj = json.loads(json_str)
        if "players" in obj and "version" in obj:
            return "status", obj
        elif "translate" in obj or "text" in obj:
            return "disconnect", obj
        return "unknown", obj
    except Exception:
        return "error", {}


def mc_query(host, port, timeout=5):
    """Send status request, return (type, parsed_json) or (None, None)."""
    try:
        s = socket.socket()
        s.settimeout(timeout)
        s.connect((host, port))
        s.sendall(build_status_request(host, port))
        time.sleep(0.5)
        data = s.recv(4096)
        s.close()
        return parse_mc_response(data)
    except Exception:
        return None, None


def run_cmd(cmd):
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=120)
    return r.stdout.strip(), r.returncode


def is_container_running():
    out, _ = run_cmd(
        f"docker inspect -f '{{{{.State.Running}}}}' {CONTAINER} 2>/dev/null"
    )
    return "true" in out.lower()


def stop_container():
    run_cmd(f"docker stop {CONTAINER}")


def wait_for_server(host, port, timeout=120):
    """Wait until MC server responds with valid status."""
    start = time.time()
    while time.time() - start < timeout:
        rtype, resp = mc_query(host, port, timeout=3)
        if rtype == "status":
            return True, time.time() - start
        time.sleep(3)
    return False, timeout


# --- Test Cases ---


def test_status_running(host, port):
    """Test 1: Status request while server is running."""
    print("[TEST 1] Status request (server running)...")

    # Make sure container is running first
    if not is_container_running():
        print("  Container not running, starting...")
        run_cmd(f"docker start {CONTAINER}")
        ok, elapsed = wait_for_server(host, port, timeout=WAKE_TIMEOUT)
        if not ok:
            print("  FAIL: Could not start server")
            return False
        print(f"  Server started in {elapsed:.0f}s")

    # Wait for sleeper to detect server is ready
    time.sleep(3)

    rtype, resp = mc_query(host, port)
    if rtype == "status":
        p = resp.get("players", {})
        v = resp.get("version", {})
        print(f"  OK: Players {p.get('online','?')}/{p.get('max','?')}, Version {v.get('name','?')}")
        return True
    elif rtype == "disconnect":
        text = resp.get("text", resp.get("translate", ""))
        print(f"  FAIL: Got disconnect instead of status: {text}")
        return False
    else:
        print("  FAIL: No response or unparseable")
        return False


def test_wake_on_connect(host, port):
    """Test 2: Stop server, connect to trigger wake, wait for server to come up."""
    print("[TEST 2] Wake-on-connect test...")

    # Step 1: Stop the container
    print("  Stopping container...")
    stop_container()
    time.sleep(2)
    if is_container_running():
        print("  FAIL: Container still running after stop")
        return False
    print("  Container stopped.")

    # Step 2: Connect — should get disconnect/wake message
    print("  Connecting to trigger wake...")
    rtype, resp = mc_query(host, port, timeout=5)
    if rtype == "disconnect":
        text = resp.get("text", resp.get("translate", ""))
        if "waking" in text.lower() or "starting" in text.lower():
            print(f"  OK: Got wake message: {text}")
        else:
            print(f"  WARN: Got disconnect: {text}")
    elif rtype == "status":
        print("  WARN: Got status response (server may not have stopped yet)")
    else:
        print("  WARN: No response (connection may have been closed immediately)")

    # Step 3: Wait for server to start
    print(f"  Waiting up to {WAKE_TIMEOUT}s for server to start...")
    ok, elapsed = wait_for_server(host, port, timeout=WAKE_TIMEOUT)
    if ok:
        rtype, resp = mc_query(host, port)
        if rtype == "status":
            p = resp.get("players", {})
            v = resp.get("version", {})
            print(f"  OK: Server is up after {elapsed:.0f}s")
            print(f"       Players {p.get('online','?')}/{p.get('max','?')}, Version {v.get('name','?')}")
        else:
            print(f"  OK: Server is up after {elapsed:.0f}s (status parse issue)")
        return True
    else:
        print(f"  FAIL: Server did not come up within {WAKE_TIMEOUT}s")
        return False


def main():
    parser = argparse.ArgumentParser(description="mc-sleeper smoke test")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument(
        "--skip-wake",
        action="store_true",
        help="Skip wake-on-connect test",
    )
    args = parser.parse_args()

    print(f"Testing mc-sleeper at {args.host}:{args.port}")
    print()

    results = []

    ok = test_status_running(args.host, args.port)
    results.append(("Status (running)", ok))

    if not args.skip_wake:
        print()
        ok = test_wake_on_connect(args.host, args.port)
        results.append(("Wake-on-connect", ok))

    print()
    print("=== Results ===")
    all_pass = True
    for name, ok in results:
        status = "PASS" if ok else "FAIL"
        print(f"  [{status}] {name}")
        if not ok:
            all_pass = False

    if all_pass:
        print("\nAll tests passed!")
    else:
        print("\nSome tests failed.")
        sys.exit(1)


if __name__ == "__main__":
    main()
