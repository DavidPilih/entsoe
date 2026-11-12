"""Lokalni test widgetov Domžale brez TB brskalnika: http://localhost:8765/?w=1200 (ali ?w=390 za telefon).
/api/* posreduje (samo GET) na TB s prijavo iz .env, ostalo streže harness.html in datoteke widgetov.
"""
import json, os, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qsl
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
import config  # naloži .env
from thingsboard_send_data import _request

WIDGETS = os.path.join(ROOT, "widgets", "domzale")


class Handler(BaseHTTPRequestHandler):
    def send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlsplit(self.path)
        if u.path.startswith("/api/"):
            r = _request("GET", u.path, params=dict(parse_qsl(u.query)))
            return self.send(r.status_code, r.content, "application/json")
        if u.path.startswith("/w/"):
            p = os.path.normpath(os.path.join(WIDGETS, u.path[3:]))
            if p.startswith(WIDGETS) and os.path.isfile(p):
                return self.send(200, open(p, "rb").read(), "text/plain; charset=utf-8")
            return self.send(404, b"", "text/plain")
        return self.send(200, open(os.path.join(HERE, "harness.html"), "rb").read(), "text/html; charset=utf-8")

    def log_message(self, *a):
        pass


ThreadingHTTPServer(("127.0.0.1", 8765), Handler).serve_forever()
