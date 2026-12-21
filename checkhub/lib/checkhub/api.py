"""Loopback-only experimental API; approvals remain a local CLI operation."""
import functools
import http.server
import ipaddress
import json
import os
import urllib.parse

from . import daemon, discover, params, requests


class Handler(http.server.BaseHTTPRequestHandler):
    def __init__(self, *args, cfg=None, **kwargs):
        self.cfg = cfg
        super().__init__(*args, **kwargs)

    def reply(self, status, body):
        data = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path.rstrip("/")
        try:
            if path == "/api/v1/daemon/status":
                return self.reply(200, daemon.status(self.cfg))
            if path == "/api/v1/packages":
                packages, errors = discover.discover(self.cfg)
                return self.reply(200, {"packages": [dict(p.as_dict(), effective_params=params.parse_file(p.params_file))
                                                       for p in packages], "errors": errors})
            if path == "/api/v1/batches":
                store = requests.Store(self.cfg)
                try:
                    ids = [r[0] for r in store.db.execute("SELECT id FROM requests ORDER BY created DESC LIMIT 100")]
                    return self.reply(200, {"batches": [store.get(i) for i in ids], "limit": 100})
                finally:
                    store.close()
            if path.startswith("/api/v1/batches/"):
                store = requests.Store(self.cfg)
                try:
                    return self.reply(200, store.get(path.split("/")[-1]))
                finally:
                    store.close()
            return self.reply(404, {"error": "not found"})
        except KeyError:
            return self.reply(404, {"error": "unknown batch"})
        except Exception:
            self.log_error("GET failed")
            return self.reply(500, {"error": "internal error; see server log"})

    def do_POST(self):
        # No wildcard CORS and no browser-origin writes in this initial curl API.
        if self.headers.get("Origin"):
            return self.reply(403, {"error": "browser-origin writes disabled in experimental API"})
        if urllib.parse.urlsplit(self.path).path.rstrip("/") != "/api/v1/batches":
            return self.reply(404, {"error": "not found"})
        if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            return self.reply(415, {"error": "application/json required"})
        try:
            if self.headers.get("Transfer-Encoding"):
                raise ValueError("chunked requests not supported")
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 65536:
                raise ValueError("body must contain 1..65536 bytes")
            body = json.loads(self.rfile.read(size).decode("utf-8"))
            result = requests.create(self.cfg, body)
            return self.reply(202, result)
        except (ValueError, TypeError) as exc:
            return self.reply(400, {"error": str(exc)})
        except Exception as exc:
            self.log_error("POST failed: %s", type(exc).__name__)
            return self.reply(500, {"error": "internal error; see server log"})


def serve(cfg, host="127.0.0.1", port=8766):
    if not ipaddress.ip_address(host).is_loopback:
        raise ValueError("experimental API only supports loopback; authenticated deployment required for intranet")
    server = http.server.ThreadingHTTPServer((host, port), functools.partial(Handler, cfg=cfg))
    server.daemon_threads = True
    print("checkhub API http://%s:%s/api/v1 (real submissions require CLI approval)" % (host, server.server_port), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
