"""A stand-in for GitHub's "latest release" for the update test on the Windows runner: answers
/latest like api.github.com does (with the installer's SHA-256 as its digest), and serves the
installer. Usage: python fake_release_server.py <installer.exe> <port> <version>"""

import hashlib
import http.server
import json
import sys
from pathlib import Path

setup, port, version = Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
payload = setup.read_bytes()
release = {"tag_name": f"v{version}", "draft": False, "prerelease": False,
           "assets": [{"name": f"dodobe-companion-setup-{version}.exe", "size": len(payload),
                       "digest": "sha256:" + hashlib.sha256(payload).hexdigest(),
                       "browser_download_url": f"http://127.0.0.1:{port}/setup.exe"}]}


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps(release).encode() if self.path == "/latest" else payload if self.path == "/setup.exe" else None
        self.send_response(200 if body is not None else 404)
        self.send_header("Content-Length", str(len(body or b"")))
        self.end_headers()
        self.wfile.write(body or b"")


http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
