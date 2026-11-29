"""Finding the box and filling in the settings: python3 tests/test_discovery.py (runs anywhere).
On the Windows runner, tests/windows_smb_test.py finds a stand-in box on the runner's own network
and sets itself up against a real SMB share."""

import http.server
import socket
import struct
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "companion"))

import config  # noqa: E402
import discover  # noqa: E402
import mdns  # noqa: E402
from config import Folder  # noqa: E402
from discover import Found  # noqa: E402


def name(n: str) -> bytes:
    return mdns._name(n)


def rr(owner: bytes, rtype: int, rdata: bytes) -> bytes:
    return owner + struct.pack("!HHIH", rtype, 0x8001, 120, len(rdata)) + rdata


def test_mdns_reply_parsing():
    # What Avahi sends for _smb._tcp: the PTR, and as extras the SRV and the A, with name compression.
    head = struct.pack("!HHHHHH", 0, 0x8400, 0, 1, 0, 2)
    ptr_owner = name("_smb._tcp.local")                        # at offset 12
    instance = b"\x06dodobe" + b"\xc0\x0c"                      # "dodobe" + pointer to _smb._tcp.local
    answer = rr(ptr_owner, mdns.PTR, instance)
    inst_off = 12 + len(ptr_owner) + 10                         # where the instance name starts
    srv_target = b"\x06dodobe\x05local\x00"
    srv = rr(bytes([0xC0 | (inst_off >> 8), inst_off & 0xFF]), mdns.SRV, struct.pack("!HHH", 0, 0, 445) + srv_target)
    a = rr(name("dodobe.local"), mdns.A, socket.inet_aton("192.168.0.246"))
    recs = mdns.parse(head + answer + srv + a)
    assert recs.ptr == {"_smb._tcp.local": {"dodobe._smb._tcp.local"}}
    assert recs.srv == {"dodobe._smb._tcp.local": ("dodobe.local", 445)}
    assert recs.a == {"dodobe.local": {"192.168.0.246"}}

    rev = struct.pack("!HHHHHH", 0, 0x8400, 0, 1, 0, 0) + rr(name("246.0.168.192.in-addr.arpa"), mdns.PTR,
                                                               name("dodobe.local"))
    assert mdns.parse(rev).names == {"192.168.0.246": "dodobe.local"}
    for junk in (b"", b"\x00" * 11, head + b"\xc0"):  # broken packets don't raise anything but ValueError
        try:
            mdns.parse(junk)
        except (ValueError, struct.error):
            pass
    q = mdns.question([("_smb._tcp.local", mdns.PTR)])
    assert q[12:] == name("_smb._tcp.local") + struct.pack("!HH", mdns.PTR, 0x8001)


class Fake(http.server.BaseHTTPRequestHandler):
    kind = "dodobe"

    def log_message(self, *a):
        pass

    def do_GET(self):
        k = self.server.kind
        if k == "nginx":  # a TrueNAS: everything redirects to its UI
            return self.send(302, "<title>302 Found</title>", {"Location": "/ui/"})
        if self.path == "/healthz":
            return self.send(200, "ok")
        if self.path == "/login":
            if k == "setup":
                return self.send(303, "", {"Location": "/setup"})
            if k == "dodobe":
                return self.send(200, "<html><head><title>Sign in · dodobe</title></head></html>")
            return self.send(200, "<title>Sign in · Grafana</title>")  # a healthz "ok" alone isn't enough
        self.send(404, "")

    def send(self, status, body, headers=None):
        self.send_response(status)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        data = body.encode()
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def serve(kind):
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    s.kind = kind
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


def test_only_dodobe_passes_the_check():
    servers = {k: serve(k) for k in ("dodobe", "setup", "nginx", "other")}
    try:
        got = {k: discover.check("127.0.0.1", s.server_address[1]) for k, s in servers.items()}
    finally:
        for s in servers.values():
            s.shutdown()
    assert got == {"dodobe": (True, False), "setup": (True, True), "nginx": (False, False), "other": (False, False)}
    assert discover.check("127.0.0.1", 1) == (False, False)  # nothing there


def test_address_kinds():
    assert discover.is_tailnet("100.90.151.85") and not discover.is_local("100.90.151.85")
    assert discover.is_local("192.168.0.246") and discover.is_local("10.1.0.4") and discover.is_local("172.20.1.2")
    assert not discover.is_local("127.0.0.1") and not discover.is_local("169.254.1.1") and not discover.is_local("8.8.8.8")


def test_local_first_then_the_box_seen_before():
    boxes = [Found("100.90.151.85", "tailnet", "dodobe", "dodobe.tail348e2b.ts.net"),
             Found("192.168.0.30", "lan", "other", "other.local", "aa:aa:aa:aa:aa:aa"),
             Found("192.168.0.246", "lan", "dodobe", "dodobe.local", "00:1a:2b:3c:4d:5e"),
             Found("192.168.0.20", "lan", "newbox", "192.168.0.20", setup=True)]
    assert [f.ip for f in discover.order(boxes)] == ["192.168.0.246", "192.168.0.30", "192.168.0.20", "100.90.151.85"]
    known = discover.order(boxes, "other", "")
    assert known[0].ip == "192.168.0.30" and known[-1].kind == "tailnet"
    by_mac = discover.order(boxes, "renamed", "AA:AA:AA:AA:AA:AA")  # the same card, whatever it's called now
    assert by_mac[0].ip == "192.168.0.30"
    assert boxes[0].same_box("dodobe.local", None) and not boxes[1].same_box("dodobe", "00:1a:2b:3c:4d:5e")


def test_find_prefers_this_network_and_falls_back_to_the_tailnet():
    real = {k: getattr(discover, k) for k in ("check", "sweep", "tailscale_peers", "_system_ips", "_resolves_to")}
    real_browse, real_ask, real_reverse = mdns.browse, mdns.ask, mdns.reverse
    dodobes = {"192.168.0.246", "100.90.151.85"}
    lan_up = {"on": True}

    def browse(service, timeout, ifaces):
        r = mdns.Records()
        r.a = {"truenas.local": {"192.168.0.200"}}
        if lan_up["on"]:
            r.a["dodobe.local"] = {"192.168.0.246"}
        return r
    try:
        mdns.browse, mdns.ask, mdns.reverse = browse, lambda *a, **k: mdns.Records(), lambda *a, **k: None
        discover.check = lambda ip, port=80, timeout=2.0: (ip in dodobes and (ip != "192.168.0.246" or lan_up["on"]),
                                                            False)
        discover.sweep = lambda own, port=80, timeout=0.4: ["192.168.0.1", "192.168.0.200"] + (
            ["192.168.0.246"] if lan_up["on"] else [])
        discover.tailscale_peers = lambda: [{"name": "dodobe", "dns": "dodobe.tail348e2b.ts.net", "ip": "100.90.151.85"},
                                            {"name": "truenas", "dns": "arc-truenas.tail348e2b.ts.net",
                                             "ip": "100.127.133.11"}]
        discover._system_ips = lambda n: ["100.90.151.85"] if n == "dodobe" else []  # MagicDNS answers "dodobe"
        discover._resolves_to = lambda n, ip: (n, ip) in {("dodobe.local", "192.168.0.246"),
                                                           ("dodobe.tail348e2b.ts.net", "100.90.151.85")}
        found = discover.find(own=["192.168.0.135"], mac_of=lambda ip: "00:1a:2b:3c:4d:5e")
        assert [(f.host, f.kind, f.mac) for f in found] == [("dodobe.local", "lan", "00:1a:2b:3c:4d:5e")]  # not the tailnet

        lan_up["on"] = False  # away from home
        found = discover.find(own=["10.0.0.5"])
        assert [(f.host, f.kind, f.name) for f in found] == [("dodobe.tail348e2b.ts.net", "tailnet", "dodobe")]
    finally:
        for k, v in real.items():
            setattr(discover, k, v)
        mdns.browse, mdns.ask, mdns.reverse = real_browse, real_ask, real_reverse


def test_the_folders_this_login_may_open_become_drives():
    folders = [Folder("By species", "The Library by species (read-only)", True, False),
               Folder("Dumpsite", "Imports: cards, drops, uploads", True, True),
               Folder("Library", "Culled photos, filed by place and date", True, False),
               Folder("Pool", "", False, False)]                          # admins only: not this login
    drives, dump = config.plan(folders, taken={"C", "D", "M"})             # M is a USB disk here
    assert {d.share: d.letter for d in drives} == {"By species": "S", "Dumpsite": "Z", "Library": "L"}
    assert dump == "Dumpsite"
    renamed = [Folder("Imports", "", True, True), Folder("Library", "", True, False)]
    assert config.plan(renamed, set())[1] == "Imports"                     # found by its Drop here, not its name
    assert config.plan([Folder("Dumpsite", "", True, False)], set())[1] == "Dumpsite"
    assert config.plan([Folder("Library", "", False, False)], set()) == ([], None)


def test_old_settings_files_still_load():
    import json
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "config.json"
        p.write_text(json.dumps({"host": "dodobe", "username": "ana", "drives": [{"share": "Library", "letter": "L"}]}))
        cfg = config.load(p)
        assert cfg.auto and cfg.box_name == "" and cfg.via == "" and cfg.dumpsite == "Dumpsite"
        cfg.box_name, cfg.via = "dodobe", "lan"
        config.save(cfg, p)
        assert config.load(p) == cfg


if __name__ == "__main__":
    for n, fn in list(globals().items()):
        if n.startswith("test_"):
            fn()
            print("ok", n)
    print("all ok")
