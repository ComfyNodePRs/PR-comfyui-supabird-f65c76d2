"""A local stand-in for the SupaBird API, for tests. Never used by the nodes themselves."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Mock:
    def __init__(self, port=0):
        self.requests = []  # (method, path, headers, body)
        self.fail = {}  # "METHOD /path" -> list of (status, headers, body) returned first
        mock = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _go(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                mock.requests.append((self.command, self.path, dict(self.headers), body))
                queued = mock.fail.get(f"{self.command} {self.path}")
                status, headers, payload = queued.pop(0) if queued else mock.answer(self.command, self.path, body)
                data = json.dumps(payload).encode()
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PUT = _go

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def answer(self, method, path, body):
        ok = lambda payload, status=200: (status, {}, payload)
        if path == "/v1/social-sets":
            return ok({"data": [{"id": "set1", "name": "Mock set", "is_default": True,
                                 "socials": [{"network": "x", "username": "mock"}]}]})
        if (method, path) == ("POST", "/v1/media"):
            return ok({"id": "up1", "upload_url": self.url + "/upload/abc"}, 201)
        if path == "/upload/abc/video-url":
            return ok({"uploadUrl": self.url + "/storage/v", "method": "PUT",
                       "headers": {"Content-Type": "video/mp4"}, "r2_key": "r2/v.mp4"})
        if path in ("/upload/abc", "/storage/v"):
            return ok({"success": True})
        if path == "/v1/media/up1":
            return ok({"id": "up1", "status": "ready"})
        if (method, path) == ("POST", "/v1/drafts"):
            return ok({"id": f"draft{self.count('POST', '/v1/drafts')}"}, 201)
        if (method, path) == ("POST", "/v1/posts"):
            sent = json.loads(body)
            return ok({"id": "post1", "status": "scheduled",
                       "scheduled_at": sent.get("scheduled_at") or "2099-01-01T09:00:00Z"}, 201)
        return 404, {}, {"error": "not_found", "message": "nope"}

    def count(self, method, path):
        return sum(1 for r in self.requests if r[0] == method and r[1] == path)

    def bodies(self, method, path):
        return [r[3] for r in self.requests if r[0] == method and r[1] == path]

    def close(self):
        self.server.shutdown()
        self.server.server_close()


if __name__ == "__main__":
    m = Mock(8765)
    while True:
        time.sleep(60)
