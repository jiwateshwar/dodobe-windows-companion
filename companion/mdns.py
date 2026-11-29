"""A small multicast DNS client (RFC 6762), just what finding the box needs: browse a service type
(`_smb._tcp.local`, which the box's Avahi announces for Samba), resolve `<name>.local` to IPv4, and
look up the `.local` name of an address. Questions ask for unicast replies (the "QU" bit), so
answers come straight back to this socket; Avahi honours that.

Plain sockets, no other packages. `parse` is separate so it can be tested on crafted packets.
"""

import socket
import struct
import time
from dataclasses import dataclass, field

GROUP, PORT = "224.0.0.251", 5353
A, PTR, TXT, SRV, ANY = 1, 12, 16, 33, 255
QU = 0x8000  # "answer me directly"


@dataclass
class Records:
    ptr: dict[str, set[str]] = field(default_factory=dict)            # service type -> instance names
    srv: dict[str, tuple[str, int]] = field(default_factory=dict)     # instance -> (host, port)
    a: dict[str, set[str]] = field(default_factory=dict)              # host -> IPv4 addresses
    names: dict[str, str] = field(default_factory=dict)               # IPv4 -> host (from reverse PTR)
    sources: dict[str, set[str]] = field(default_factory=dict)        # host -> the addresses its replies came from

    def merge(self, other: "Records", source: str | None = None) -> None:
        for k, v in other.ptr.items():
            self.ptr.setdefault(k, set()).update(v)
        self.srv.update(other.srv)
        for k, v in other.a.items():
            self.a.setdefault(k, set()).update(v)
            if source:
                self.sources.setdefault(k, set()).add(source)
        self.names.update(other.names)


def _name(labels: str) -> bytes:
    out = b""
    for part in labels.rstrip(".").split("."):
        raw = part.encode("utf-8")
        out += bytes([len(raw)]) + raw
    return out + b"\0"


def question(qs: list[tuple[str, int]]) -> bytes:
    head = struct.pack("!HHHHHH", 0, 0, len(qs), 0, 0, 0)  # mDNS questions carry id 0
    return head + b"".join(_name(n) + struct.pack("!HH", t, 1 | QU) for n, t in qs)


def _read_name(data: bytes, pos: int, depth: int = 0) -> tuple[str, int]:
    labels, jumped, end = [], False, pos
    while True:
        if pos >= len(data) or depth > 20:
            raise ValueError("bad name")
        n = data[pos]
        if n == 0:
            pos += 1
            break
        if n & 0xC0 == 0xC0:  # a pointer to a name earlier in the packet
            if pos + 1 >= len(data):
                raise ValueError("bad pointer")
            target = ((n & 0x3F) << 8) | data[pos + 1]
            if not jumped:
                end = pos + 2
            jumped, pos, depth = True, target, depth + 1
            continue
        labels.append(data[pos + 1:pos + 1 + n].decode("utf-8", "replace"))
        pos += 1 + n
    return ".".join(labels).lower(), (end if jumped else pos)


def parse(data: bytes) -> Records:
    """Every record in a reply (answers and the extra ones Avahi adds), as Records."""
    out = Records()
    if len(data) < 12:
        return out
    _, flags, qd, an, ns, ar = struct.unpack("!HHHHHH", data[:12])
    pos = 12
    for _ in range(qd):
        _, pos = _read_name(data, pos)
        pos += 4
    for _ in range(an + ns + ar):
        name, pos = _read_name(data, pos)
        rtype, _, _, length = struct.unpack("!HHIH", data[pos:pos + 10])
        pos += 10
        rdata = data[pos:pos + length]
        if rtype == A and length == 4:
            out.a.setdefault(name, set()).add(socket.inet_ntoa(rdata))
        elif rtype == PTR:
            target, _ = _read_name(data, pos)
            if name.endswith(".in-addr.arpa"):
                parts = name.split(".")[:4]
                out.names[".".join(reversed(parts))] = target
            else:
                out.ptr.setdefault(name, set()).add(target)
        elif rtype == SRV and length >= 7:
            _, _, port = struct.unpack("!HHH", rdata[:6])
            target, _ = _read_name(data, pos + 6)
            out.srv[name] = (target, port)
        pos += length
    return out


def ask(qs: list[tuple[str, int]], timeout: float = 1.5, interfaces: list[str] | None = None) -> Records:
    """Ask on the local network and gather what comes back within `timeout` seconds. With
    `interfaces` (this PC's IPv4 addresses), the question goes out on each of them."""
    out = Records()
    packet = question(qs)
    socks = []
    for iface in interfaces or [""]:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
            if iface:
                s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(iface))
            s.bind((iface, 0))
            s.settimeout(0.2)
            s.sendto(packet, (GROUP, PORT))
            socks.append(s)
        except OSError:
            continue
    deadline = time.monotonic() + timeout
    try:
        while time.monotonic() < deadline and socks:
            for s in socks:
                try:
                    data, (src, _) = s.recvfrom(9000)
                except (TimeoutError, socket.timeout, OSError):
                    continue
                try:
                    out.merge(parse(data), src)
                except (ValueError, struct.error):
                    continue
    finally:
        for s in socks:
            s.close()
    return out


def browse(service: str = "_smb._tcp.local", timeout: float = 1.5, interfaces: list[str] | None = None) -> Records:
    """The hosts announcing `service`, with their addresses (Avahi sends SRV and A with the PTR)."""
    recs = ask([(service, PTR)], timeout, interfaces)
    hosts = {recs.srv[i][0] for i in recs.ptr.get(service, set()) if i in recs.srv}
    missing = [h for h in hosts if h not in recs.a]
    if missing:  # some responders send only the PTR and SRV: ask for the addresses too
        recs.merge(ask([(h, A) for h in missing], timeout / 2, interfaces))
    return recs


def resolve(host: str, timeout: float = 1.0, interfaces: list[str] | None = None) -> set[str]:
    host = host.lower().rstrip(".")
    return ask([(host, A)], timeout, interfaces).a.get(host, set())


def reverse(ip: str, timeout: float = 1.0, interfaces: list[str] | None = None) -> str | None:
    """The `.local` name of an address on this network, or None."""
    arpa = ".".join(reversed(ip.split("."))) + ".in-addr.arpa"
    return ask([(arpa, PTR)], timeout, interfaces).names.get(ip)
