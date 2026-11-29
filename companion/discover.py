"""Finding the Dodobe box, local network first, Tailscale only when it isn't on this one.

1. On this network: hosts announcing Samba over mDNS (the box's Avahi does), `dodobe.local` and the
   box's own name, and a quick sweep of this PC's networks (/24) for anything answering on port 80
   (mDNS is blocked on some Wi-Fi). Each candidate must answer like Dodobe's gateway: `/healthz`
   says "ok" and the sign-in page is "Sign in · dodobe" (or a new box's first-time setup). A NAS,
   router or TV doesn't pass.
2. Only if none answers here: the box on the tailnet (the Tailscale app's peers, or MagicDNS, which
   may also be what "dodobe" resolves to even at home: that's why local addresses come first).

The address kept for a box on this network is its `.local` name when this PC resolves that to the
box (it then follows the box if its address changes), else its address. On the tailnet: its
MagicDNS name, else its Tailscale address.
"""

import http.client
import ipaddress
import json
import logging
import os
import shutil
import socket
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import mdns

log = logging.getLogger("discover")

TAILNET = ipaddress.IPv4Network("100.64.0.0/10")
PORT = 80
TAILSCALE = [r"C:\Program Files\Tailscale\tailscale.exe", r"C:\Program Files (x86)\Tailscale\tailscale.exe",
             "/Applications/Tailscale.app/Contents/MacOS/Tailscale"]


@dataclass
class Found:
    ip: str
    kind: str            # "lan" or "tailnet"
    name: str = ""       # the box's own name ("dodobe"), from mDNS or Tailscale
    host: str = ""       # what to connect to
    mac: str = ""
    setup: bool = False  # a new box still in its first-time setup

    def same_box(self, name: str | None, mac: str | None) -> bool:
        if mac and self.mac:
            return self.mac.lower() == mac.lower()
        return bool(name) and self.name.lower() == name.split(".")[0].lower()


def is_tailnet(ip: str) -> bool:
    try:
        return ipaddress.IPv4Address(ip) in TAILNET
    except ValueError:
        return False


def is_local(ip: str) -> bool:
    try:
        a = ipaddress.IPv4Address(ip)
    except ValueError:
        return False
    return a.is_private and not a.is_loopback and not a.is_link_local and a not in TAILNET


# ---- is it Dodobe? -------------------------------------------------------------------------------

def _get(ip: str, path: str, port: int, timeout: float) -> tuple[int, dict, str]:
    conn = http.client.HTTPConnection(ip, port, timeout=timeout)
    try:
        conn.request("GET", path, headers={"User-Agent": "dodobe-companion", "Accept": "text/html"})
        r = conn.getresponse()
        return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read(16384).decode("utf-8", "replace")
    finally:
        conn.close()


def check(ip: str, port: int = PORT, timeout: float = 2.0) -> tuple[bool, bool]:
    """(is Dodobe, is still in first-time setup)."""
    try:
        status, _, body = _get(ip, "/healthz", port, timeout)
        if status != 200 or body.strip() != "ok":
            return False, False
        status, headers, body = _get(ip, "/login", port, timeout)
    except (OSError, http.client.HTTPException):
        return False, False
    if status == 200 and "· dodobe</title>" in body.lower():
        return True, False
    if status in (302, 303) and headers.get("location", "").split("?")[0].endswith("/setup"):
        return True, True
    return False, False


# ---- where to look ---------------------------------------------------------------------------------

def local_ipv4s() -> list[str]:
    """This PC's addresses on local networks (not the tailnet, not loopback)."""
    found = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.append(info[4][0])
    except OSError:
        pass
    try:  # the address of the way out to the internet (no packet is sent)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            found.insert(0, s.getsockname()[0])
    except OSError:
        pass
    out = []
    for ip in found:
        if is_local(ip) and ip not in out:
            out.append(ip)
    return out


def _open(ip: str, port: int, timeout: float) -> bool:
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def sweep(own: list[str], port: int = PORT, timeout: float = 0.4) -> list[str]:
    """Addresses on this PC's networks (each taken as a /24) that accept a connection on `port`."""
    targets = []
    for ip in own:
        net = ipaddress.IPv4Network(f"{ip}/24", strict=False)
        targets += [str(h) for h in net.hosts() if str(h) not in targets]
    with ThreadPoolExecutor(max_workers=128) as pool:
        return [ip for ip, ok in zip(targets, pool.map(lambda t: _open(t, port, timeout), targets)) if ok]


def tailscale_peers() -> list[dict]:
    """Online peers from the Tailscale app on this PC: [{"name", "dns", "ip"}], or [] without it."""
    exe = next((p for p in TAILSCALE if os.path.exists(p)), None) or shutil.which("tailscale")
    if not exe:
        return []
    flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
    try:
        out = subprocess.run([exe, "status", "--json"], capture_output=True, timeout=8, creationflags=flags).stdout
        status = json.loads(out)
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return []
    peers = []
    for p in (status.get("Peer") or {}).values():
        ips = [ip for ip in p.get("TailscaleIPs") or [] if is_tailnet(ip)]
        if p.get("Online") and ips:
            peers.append({"name": (p.get("HostName") or "").lower(), "dns": (p.get("DNSName") or "").rstrip("."),
                          "ip": ips[0]})
    return peers


def _resolves_to(name: str, ip: str) -> bool:
    try:
        return ip in {i[4][0] for i in socket.getaddrinfo(name, None, socket.AF_INET)}
    except OSError:
        return False


def _system_ips(name: str) -> list[str]:
    try:
        return sorted({i[4][0] for i in socket.getaddrinfo(name, None, socket.AF_INET)})
    except OSError:
        return []


# ---- putting it together ---------------------------------------------------------------------------

def order(found: list[Found], known_name: str = "", known_mac: str = "") -> list[Found]:
    """Best first: this network before the tailnet; then the box seen before (same network card,
    else same name); then one called "dodobe"; a box still being set up last."""
    return sorted(found, key=lambda f: (f.kind != "lan", not f.same_box(known_name, known_mac), f.name != "dodobe",
                                        f.setup, ipaddress.IPv4Address(f.ip)))


def find(known_name: str = "", known_mac: str = "", mac_of=None, port: int = PORT, use_sweep: bool = True,
         use_tailnet: bool = True, own: list[str] | None = None, extra: list[str] | None = None) -> list[Found]:
    """Every Dodobe box found, best first: on this network before the tailnet; the box seen before
    (same network card or name) first within each; then one called "dodobe".

    mac_of(ip) -> "aa:bb:..." or None (ARP, Windows); extra: addresses to try as well (the one in use)."""
    own = local_ipv4s() if own is None else own
    names = {"dodobe"} | ({known_name.split(".")[0].lower()} if known_name else set())
    recs = mdns.browse("_smb._tcp.local", 1.5, own or None)
    for n in names:
        recs.merge(mdns.ask([(f"{n}.local", mdns.A)], 1.0, own or None))
    by_ip: dict[str, str] = {}
    for host, ips in recs.a.items():
        for ip in ips:
            by_ip.setdefault(ip, host.removesuffix(".local"))
    candidates = {ip for ip in by_ip if is_local(ip)}
    for n in names:  # the PC's own resolver: NetBIOS, the router's DNS (may give a tailnet address too)
        candidates |= {ip for ip in _system_ips(n) if is_local(ip)}
    candidates |= {ip for ip in extra or [] if is_local(ip)}
    if use_sweep and own:
        candidates |= set(sweep(own, port))
    log.info("looking at %d addresses on this network", len(candidates))

    found: list[Found] = []
    with ThreadPoolExecutor(max_workers=32) as pool:
        for ip, (ok, setup) in zip(sorted(candidates), pool.map(lambda i: check(i, port), sorted(candidates))):
            if ok:
                name = by_ip.get(ip) or (mdns.reverse(ip, 1.0, own or None) or "").removesuffix(".local")
                host = f"{name}.local" if name and _resolves_to(f"{name}.local", ip) else ip
                found.append(Found(ip, "lan", name, host, (mac_of(ip) or "") if mac_of else "", setup))

    if use_tailnet and not found:
        tail: dict[str, dict] = {}
        for p in tailscale_peers():
            tail[p["ip"]] = p
        for n in names:
            for ip in _system_ips(n):
                if is_tailnet(ip):
                    tail.setdefault(ip, {"name": n, "dns": n, "ip": ip})
        for ip in extra or []:
            if is_tailnet(ip):
                tail.setdefault(ip, {"name": "", "dns": "", "ip": ip})
        with ThreadPoolExecutor(max_workers=16) as pool:
            for ip, (ok, setup) in zip(list(tail), pool.map(lambda i: check(i, port, 3.0), list(tail))):
                if ok:
                    p = tail[ip]
                    host = p["dns"] if p["dns"] and _resolves_to(p["dns"], ip) else ip
                    found.append(Found(ip, "tailnet", p["name"], host, "", setup))

    found = order(found, known_name, known_mac)
    log.info("found: %s", ", ".join(f"{f.host} ({f.kind}, {f.ip})" for f in found) or "nothing")
    return found
