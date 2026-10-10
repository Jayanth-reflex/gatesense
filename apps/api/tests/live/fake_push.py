"""Stand-in for a browser push service: accepts the encrypted POST, logs it."""

import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

LOG = sys.argv[1]


class H(BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers.get("content-length", 0))
        self.rfile.read(n)
        with open(LOG, "a") as f:
            f.write(
                f"{self.path} bytes={n} enc={self.headers.get('content-encoding')} "
                f"vapid={'yes' if 'vapid' in (self.headers.get('authorization') or '').lower() else 'no'}\n"
            )
        # /gone/* simulates an expired subscription
        self.send_response(410 if self.path.startswith("/gone") else 201)
        self.end_headers()

    def log_message(self, *a):
        pass


HTTPServer(("127.0.0.1", int(sys.argv[2]) if len(sys.argv) > 2 else 9911), H).serve_forever()
