"""Updating itself: python3 tests/test_updates.py (runs anywhere). On the Windows runner the
installed app updates itself from a stand-in releases server (tests/fake_release_server.py)."""

import hashlib
import http.server
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "companion"))

import updater  # noqa: E402


def test_versions():
    assert updater.parse("v1.2.0") == (1, 2, 0) and updater.parse("1.10.3") == (1, 10, 3)
    assert updater.parse("v1.2") is None and updater.parse("latest") is None
    assert updater.newer("v1.10.0", "1.9.9") and updater.newer("1.2.1", "1.2.0")
    assert not updater.newer("1.2.0", "1.2.0") and not updater.newer("1.1.9", "1.2.0")
    assert not updater.newer("9.9.9", "0.0.0")  # a copy run from the source never updates itself
    assert not updater.newer("junk", "1.0.0")


class Releases(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        srv = self.server
        if self.path == "/latest":
            body = json.dumps(srv.release).encode()
        elif self.path == "/setup.exe":
            body = srv.payload
        else:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def serve(payload: bytes, version: str = "1.3.0", digest: str | None = None, name: str | None = None, **extra):
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Releases)
    base = f"http://127.0.0.1:{s.server_address[1]}"
    s.payload = payload
    s.release = {"tag_name": f"v{version}", "draft": False, "prerelease": False, **extra,
                 "assets": [{"name": name or f"dodobe-companion-setup-{version}.exe", "size": len(payload),
                             "digest": digest if digest is not None else "sha256:" + hashlib.sha256(payload).hexdigest(),
                             "browser_download_url": f"{base}/setup.exe"}]}
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s, f"{base}/latest"


def test_latest_and_a_checked_download():
    payload = os.urandom(300_000)
    s, url = serve(payload)
    try:
        rel = updater.latest(url)
        assert (rel.version, rel.size) == ("1.3.0", len(payload))
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            (folder / "dodobe-companion-setup-1.2.0.exe").write_bytes(b"old")
            got = updater.download(rel, folder)
            assert got.read_bytes() == payload and got.name == "dodobe-companion-setup-1.3.0.exe"
            assert not (folder / "dodobe-companion-setup-1.2.0.exe").exists()  # the earlier one is cleared away
            assert updater.download(rel, folder) == got  # already there and checked: not fetched again

            s.payload = payload[:-1] + bytes([payload[-1] ^ 1])  # the same size, one bit off
            got.unlink()
            try:
                updater.download(rel, folder)
                raise AssertionError("a damaged download was kept")
            except updater.UpdateError as exc:
                assert "checksum" in str(exc)
            assert not list(folder.iterdir())  # nothing left behind

            s.payload = payload + b"more"
            try:
                updater.download(rel, folder)
                raise AssertionError("an oversized download was kept")
            except updater.UpdateError:
                pass
            s.payload = payload[:1000]
            try:
                updater.download(rel, folder)
                raise AssertionError("a short download was kept")
            except updater.UpdateError:
                pass
    finally:
        s.shutdown()


def test_releases_it_wont_install():
    for kw in ({"digest": ""}, {"digest": "md5:abc"}, {"name": "something-else.exe"},
               {"name": "dodobe-companion-setup-1.2.9.exe"}, {"prerelease": True}, {"draft": True}):
        s, url = serve(b"x" * 10, **kw)
        try:
            assert updater.latest(url) is None, kw
        finally:
            s.shutdown()


def test_only_https_except_to_this_pc():
    assert updater._allowed("https://api.github.com/x") and updater._allowed("http://127.0.0.1:9/x")
    assert not updater._allowed("http://api.github.com/x") and not updater._allowed("ftp://x/y")
    rel = updater.Release("1.3.0", "dodobe-companion-setup-1.3.0.exe", "http://example.com/s.exe", 10, "0" * 64)
    try:
        updater.download(rel, Path(tempfile.mkdtemp()))
        raise AssertionError("fetched over plain http")
    except updater.UpdateError as exc:
        assert "https" in str(exc)
    try:
        updater.latest("http://example.com/latest")
        raise AssertionError("asked over plain http")
    except updater.UpdateError:
        pass


def test_a_version_that_didnt_install_waits_a_day():
    now = time.time()
    assert updater.may_try({}, "1.3.0", now)
    st = {"tried": "1.3.0", "at": now - 3600}
    assert not updater.may_try(st, "1.3.0", now) and updater.may_try(st, "1.3.1", now)
    assert updater.may_try({"tried": "1.3.0", "at": now - 25 * 3600}, "1.3.0", now)
    with tempfile.TemporaryDirectory() as d:
        updater.save_state(Path(d), st)
        assert updater.load_state(Path(d)) == st
    assert updater.load_state(Path("/nonexistent")) == {}


def test_the_install_command():
    cmd = updater.install_command(Path(r"C:\Users\Ana B\AppData\Local\dodobe-companion\updates\s.exe"),
                                  r"C:\Users\Ana B\AppData\Local\Programs\dodobe companion\dodobe-companion.exe",
                                  Path(r"C:\Users\Ana B\AppData\Local\dodobe-companion\update-install.log"))
    assert cmd.startswith('cmd.exe /d /s /c ""C:\\Users\\Ana B\\AppData\\Local\\dodobe-companion\\updates\\s.exe" '
                          '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART')
    assert cmd.endswith('& start "" "C:\\Users\\Ana B\\AppData\\Local\\Programs\\dodobe companion\\dodobe-companion.exe"'
                        ' --after-update"')


if __name__ == "__main__":
    for n, fn in list(globals().items()):
        if n.startswith("test_"):
            fn()
            print("ok", n)
    print("all ok")
