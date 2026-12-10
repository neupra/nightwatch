"""Night Watch HTTP service: GET /health, POST /decide.  Pure Python stdlib, no dependencies."""
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from nightwatch.engine import Engine
from nightwatch import compiler

ENGINE = Engine()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "NightWatch/1.0"

    def log_message(self, fmt, *args):  # quiet access log
        if os.environ.get("ACCESS_LOG") == "1":
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, status, obj):
        data = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = self.path.split("?", 1)[0].rstrip("/")
        if path in ("/health", ""):
            self._send(200, {"status": "ok"})
        else:
            self._send(404, {"error": "NOT_FOUND"})

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        path = self.path.split("?", 1)[0].rstrip("/")
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n > 0 else b""
        if path != "/decide":
            self._send(404, {"error": "NOT_FOUND"})
            return
        try:
            status, body = ENGINE.handle(raw)
        except Exception as e:  # never crash a request
            import traceback
            traceback.print_exc()
            status, body = 400, {"error": "MALFORMED_JSON"}
        if os.environ.get("DEBUG_LOG") == "1":
            sys.stderr.write(f"{raw[:300]!r} -> {status} {json.dumps(body)[:300]}\n")
        self._send(status, body)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 256


def main():
    port = int(os.environ.get("PORT", "8000"))
    srv = Server(("0.0.0.0", port), Handler)
    print(f"Night Watch listening on :{port}  (LLM provider: {compiler.llm_provider() or 'none, parser only'})",
          flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
