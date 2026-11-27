"""Mock Smitch bulb TCP server for local testing.

Listens on a port, receives CR-terminated frames, records them and (optionally)
echoes a JSON state blob so the `/api/query` read path can be exercised.

    python3 mock_bulb.py 9090
"""

from __future__ import annotations

import json
import socket
import sys
import threading

HOST = "127.0.0.1"


def handle(conn: socket.socket) -> None:
    with conn:
        buf = b""
        while True:
            chunk = conn.recv(4096)
            if not chunk:
                break
            buf += chunk
            while b"\r" in buf:
                frame, buf = buf.split(b"\r", 1)
                cmd = frame.decode("utf-8", "replace")
                print("RECV", json.dumps({"cmd": cmd}), flush=True)
                if cmd.startswith("0001xx03"):
                    state = {
                        "values": [{
                            "r": 255, "g": 179, "b": 92, "temp": 4000,
                            "rainbow": 0, "candle": 0, "flash": 0,
                            "brightness": 100, "powerState": 1,
                        }],
                        "mac_address": "AA:BB:CC:DD:EE:FF",
                        "firmware_version": "2.0.0",
                        "hw_model": "mock",
                        "status": "online",
                        "model": "RGB Bulb",
                        "switches": [],
                        "device_type": "RGB",
                        "device_sub_type": "bulb",
                        "hardware_version": "2.0.0",
                        "type": "bulb",
                        "version": "1",
                        "ip_address": "127.0.0.1",
                    }
                    conn.sendall(json.dumps(state).encode() + b"\r")


def main() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 9090
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((HOST, port))
    srv.listen(16)
    print(f"mock bulb listening on {HOST}:{port}", flush=True)
    while True:
        conn, _ = srv.accept()
        threading.Thread(target=handle, args=(conn,), daemon=True).start()


if __name__ == "__main__":
    main()
