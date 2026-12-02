"""Tiny dependency-free web server: static dashboard + JSON API."""
import json
import mimetypes
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import config, db, stats

WEB = config.ROOT / "web"
_cache = {}
_lock = threading.Lock()


def cached(key, ttl, fn):
    now = time.time()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    val = fn()
    with _lock:
        _cache[key] = (now, val)
    return val


class Handler(BaseHTTPRequestHandler):
    server_version = "btcwin/1.0"

    def log_message(self, fmt, *args):  # quiet
        pass

    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj):
        self._send(200, json.dumps(obj, separators=(",", ":")).encode(), "application/json")

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        try:
            if u.path.startswith("/api/"):
                return self.api(u.path[5:], q)
            rel = "index.html" if u.path in ("/", "") else u.path.lstrip("/")
            f = (WEB / rel).resolve()
            if WEB.resolve() not in f.parents and f != WEB.resolve() or not f.is_file():
                return self._send(404, b"not found", "text/plain")
            ctype = mimetypes.guess_type(str(f))[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
                ctype += "; charset=utf-8"
            self._send(200, f.read_bytes(), ctype)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:  # noqa
            try:
                self._send(500, json.dumps({"error": str(e)}).encode(), "application/json")
            except Exception:
                pass

    def api(self, name, q):
        con = db.connect()
        try:
            if name == "state":
                return self._json(stats.state(con))
            if name == "chart":
                return self._json(stats.chart(con, int(q.get("minutes", ["90"])[0])))
            if name == "scoreboard":
                return self._json(cached("sb", 3, lambda: stats.scoreboard(con)))
            if name == "results":
                return self._json(stats.results(con, int(q.get("n", ["35"])[0])))
            if name == "patterns":
                return self._json(cached("pat", 30, lambda: stats.patterns(con)))
            if name == "backtest":
                m = int(q.get("minute", [config.DECISION_MIN])[0])
                return self._json(cached(("bt", m), 15, lambda: stats.backtest(con, m)))
            if name == "config":
                return self._json({"series": config.SERIES, "decision_min": config.DECISION_MIN, "primary": config.PRIMARY_MODEL,
                                   "min_edge": config.MIN_EDGE, "goal_days": config.GOAL_DAYS, "paper_only": True})
            return self._send(404, b'{"error":"unknown endpoint"}', "application/json")
        finally:
            con.close()


def make_server():
    return ThreadingHTTPServer((config.HOST, config.PORT), Handler)
