"""Loopback path adapter for the Codex CLI's ChatGPT login. Never log headers or bodies."""
import http.client
import http.server
import threading
from contextlib import contextmanager
from urllib.parse import urlsplit


class Adapter(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        if self.path != "/v1/responses":
            return self.send_error(404)
        self.forward()

    def do_GET(self):
        if urlsplit(self.path).path != "/v1/models":
            return self.send_error(404)
        self.forward()

    def forward(self):
        skip = {"host", "connection", "accept-encoding", "transfer-encoding", "content-length"}
        headers = {k: v for k, v in self.headers.items() if k.lower() not in skip}
        body = self.rfile.read(int(self.headers["Content-Length"])) if self.command == "POST" else None
        conn = http.client.HTTPSConnection("chatgpt.com", timeout=180)
        try:
            conn.request(self.command, "/backend-api/codex" + self.path[3:], body, headers)
            response = conn.getresponse()
            self.send_response(response.status)
            if self.command == "POST" and response.status == 200 and not response.getheader("Content-Type"):
                self.send_header("Content-Type", "text/event-stream")
            for name, value in response.getheaders():
                if name.lower() not in skip:
                    self.send_header(name, value)
            self.end_headers()
            while data := response.read1(65536):
                self.wfile.write(data)
        finally:
            conn.close()


@contextmanager
def bridge():
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Adapter) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
