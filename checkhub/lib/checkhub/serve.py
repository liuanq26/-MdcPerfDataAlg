# -*- coding: utf-8 -*-
"""Local preview server for the public/ tree (index.html lives in the site)."""
from __future__ import print_function

import http.server
import os
import socketserver
import sys


class Handler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.send_header("Access-Control-Allow-Origin", "*")
        http.server.SimpleHTTPRequestHandler.end_headers(self)

    def log_message(self, fmt, *args):
        sys.stderr.write("  %s\n" % (fmt % args))


class Server(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    allow_reuse_address = True


def main(cfg, host=None, port=None, root=None):
    host = host or cfg.get("serve.host") or "0.0.0.0"
    port = int(port or cfg.get("serve.port") or 8765)
    root = os.path.abspath(root or cfg.root)
    if not os.path.isfile(os.path.join(root, "index.html")):
        print("note: %s has no index.html (serve the site clone instead)" % root)
    os.chdir(root)
    try:
        httpd = Server((host, port), Handler)
    except OSError as exc:
        print("error: cannot bind %s:%d (%s)" % (host, port, exc), file=sys.stderr)
        return 1
    print("checkhub serve: http://%s:%d/  (root %s)" % (host, port, root))
    print("  datasets: http://%s:%d/index.json" % (host, port))
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n  bye")
    finally:
        httpd.server_close()
    return 0
