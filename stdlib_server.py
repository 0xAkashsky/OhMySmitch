#!/usr/bin/env python3
"""Zero-dependency Smitch Local server (Python 3.7+, no pip installs).

Use this if FastAPI/uvicorn is unavailable or awkward on your machine
(e.g. Windows + Python 3.8). It serves the same UI and API as server.py.

    cd smitch-bulb-web
    python stdlib_server.py            # http://localhost:8080
    python stdlib_server.py 9000       # custom port

Discovery via mDNS needs the optional `zeroconf` package; without it the
Discover button reports an error and you use "Scan network" or a manual IP.
"""

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import smitch_protocol as proto

BASE = Path(__file__).resolve().parent


class Handler(BaseHTTPRequestHandler):
    server_version = "SmitchLocal/1.0"

    # -- helpers ---------------------------------------------------------
    def _send(self, code, body, ctype="application/json"):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj), "application/json")

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            return json.loads(raw or b"{}")
        except Exception:
            raise ValueError("invalid JSON body")

    # -- routes ----------------------------------------------------------
    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path in ("/", "/index.html"):
            self._send(200, (BASE / "index.html").read_bytes(), "text/html; charset=utf-8")
            return
        if parsed.path == "/api/discover":
            try:
                self._json(200, {"devices": proto.discover(timeout=4.0)})
            except RuntimeError as exc:
                self._json(503, {"detail": str(exc)})
            return
        if parsed.path == "/api/scan":
            query = parse_qs(parsed.query)
            subnet = query.get("subnet", [None])[0]
            port = int(query.get("port", ["80"])[0])
            try:
                self._json(200, {"hosts": proto.scan(subnet=subnet, port=port)})
            except RuntimeError as exc:
                self._json(400, {"detail": str(exc)})
            return
        self._json(404, {"detail": "not found"})

    def do_POST(self):
        parsed = urlparse(self.path)
        try:
            body = self._body()
        except ValueError as exc:
            self._json(400, {"detail": str(exc)})
            return

        try:
            code, payload = self._dispatch(parsed.path, body)
        except KeyError as exc:
            code, payload = 400, {"detail": "missing field: %s" % exc}
        except (ValueError, TypeError) as exc:
            code, payload = 400, {"detail": str(exc)}
        except OSError as exc:
            code, payload = 502, {"detail": "device unreachable: %s" % exc}
        except Exception as exc:  # noqa: BLE001
            code, payload = 500, {"detail": str(exc)}
        self._json(code, payload)

    def _dispatch(self, path, body):
        if path == "/api/provision":
            results = proto.provision(
                body["ssid"],
                body["password"],
                host=body.get("host", proto.AP_GATEWAY),
                port=int(body.get("port", 80)),
            )
            return 200, {"ok": True, "results": results}

        # /api/query sends the target as the whole body; everything else wraps it.
        target = body if path == "/api/query" else body["target"]
        host = target["host"]
        port = int(target.get("port", 80))
        model = target.get("model", "RGB")

        def run(commands, read=False):
            results = proto.send_many(host, commands, port=port, read=read)
            return 200, {"ok": True, "commands": commands, "results": results}

        if path == "/api/power":
            return run([proto.power_command(bool(body["on"]), model)])
        if path == "/api/brightness":
            return run([proto.brightness_command(int(body["value"]), model)])
        if path == "/api/color":
            return run([proto.color_command(int(body["r"]), int(body["g"]), int(body["b"]))])
        if path == "/api/temperature":
            return run([proto.temperature_command(int(body["kelvin"]), model)])
        if path == "/api/effect":
            return run(proto.effect_command(body["effect"], bool(body["on"]), model))
        if path == "/api/query":
            return run([proto.query_command()], read=True)
        if path == "/api/raw":
            return run([body["command"]], read=bool(body.get("read", False)))
        if path == "/api/factory-reset":
            return run([proto.factory_reset_command()])
        raise KeyError("unknown endpoint %s" % path)


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
    httpd = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    print("Smitch Local running on http://0.0.0.0:%d  (Ctrl+C to stop)" % port)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopping")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
