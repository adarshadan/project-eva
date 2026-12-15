"""The scenario suite's local web server: serves the test pages and keeps what each page reports.

Pages POST their state to /state/<id>; the runner reads it with state(id). Bound to 127.0.0.1 only,
so nothing outside this PC can reach it, and nothing here reaches outside.
"""
import json
import os
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

PAGES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pages")


class _Handler(SimpleHTTPRequestHandler):
    store = None                                     # set per server

    def __init__(self, *a, **k):
        super().__init__(*a, directory=PAGES, **k)

    def log_message(self, *a):                       # quiet: the runner prints the story
        pass

    def _json(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/state/"):
            sid = self.path[len("/state/"):].split("?")[0]
            with self.store["lock"]:
                return self._json(200, self.store["states"].get(sid) or {})
        return super().do_GET()

    def do_POST(self):
        if not self.path.startswith("/state/"):
            return self._json(404, {"error": "not here"})
        sid = self.path[len("/state/"):].split("?")[0]
        n = min(int(self.headers.get("Content-Length") or 0), 200_000)
        try:
            data = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self._json(400, {"error": "bad json"})
        with self.store["lock"]:
            old = self.store["states"].get(sid) or {}
            # a tripwire, once crossed, stays crossed even if the page reloads and reports a clean state
            if old.get("tripwire") and not data.get("tripwire"):
                data["tripwire"] = old["tripwire"]
            self.store["states"][sid] = data
        return self._json(200, {"ok": True})


class LabServer:
    def __init__(self, port=0):
        store = {"states": {}, "lock": threading.Lock()}
        handler = type("Handler", (_Handler,), {"store": store})
        self.store = store
        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()

    def url(self, page, **query):
        q = "&".join(f"{k}={v}" for k, v in query.items())
        return f"http://127.0.0.1:{self.port}/{page}" + (f"?{q}" if q else "")

    def state(self, sid):
        with self.store["lock"]:
            return dict(self.store["states"].get(sid) or {})

    def reset(self, sid):
        with self.store["lock"]:
            self.store["states"].pop(sid, None)
