"""Public HTTP(S) egress. Only the gateway can resolve and dial remote hosts.

Each online job has a temporary loopback proxy inside the compute container.
The worker never receives a host list or the gateway socket.
"""
import ipaddress
import os
import re
import selectors
import socket
import socketserver
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

GATE = "/srv/egress/tls.sock"
HEADER_LIMIT = 64 * 1024
LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def normalize(host):
    """Accept public DNS names, IDNs and literal IPs. Never search local domains."""
    if not host or "%" in host:
        raise ValueError("invalid hostname")
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        name = host.removesuffix(".").encode("idna").decode("ascii").lower()
        if len(name) > 253 or "." not in name or not all(LABEL.fullmatch(s) for s in name.split(".")):
            raise ValueError("invalid hostname") from None
        return name


def public(host, port=443):
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("invalid port")
    addresses = socket.getaddrinfo(normalize(host), port, type=socket.SOCK_STREAM)
    if not addresses:
        raise OSError("no address")
    for *_, sockaddr in addresses:
        address = ipaddress.ip_address(sockaddr[0])
        if address.version == 6 and address.ipv4_mapped:
            address = address.ipv4_mapped
        if (not address.is_global or address.is_multicast or address.is_reserved
                or address.is_loopback or address.is_link_local or address.is_unspecified):
            raise ValueError("public addresses only")
    return addresses


def dial(host, port):
    # Only the numeric addresses already checked above may reach connect().
    for family, kind, proto, _, addr in public(host, port):
        try:
            sock = socket.socket(family, kind, proto)
        except OSError:
            continue
        try:
            sock.settimeout(9)
            sock.connect(addr)
            return sock
        except OSError:
            sock.close()
    raise OSError("connection unavailable")


def copy(a, b):
    remaining = 128 * 1024 * 1024
    deadline = time.monotonic() + 95
    with selectors.DefaultSelector() as sel:
        sel.register(a, selectors.EVENT_READ, b)
        sel.register(b, selectors.EVENT_READ, a)
        while remaining > 0 and time.monotonic() < deadline:
            ready = sel.select(16)
            if not ready:
                break
            for item, _ in ready:
                part = item.fileobj.recv(65536)
                if not part:
                    return
                remaining -= len(part)
                item.data.sendall(part)


def destination(head):
    """Return the authority and origin-form HTTP header, or None for CONNECT."""
    request, *fields = head.split(b"\r\n")
    method, raw, version = request.split(b" ")
    if version not in (b"HTTP/1.0", b"HTTP/1.1") or not re.fullmatch(rb"[A-Z]+", method):
        raise ValueError("invalid request")
    target = raw.decode("ascii")
    if not target or "\\" in target or any(ord(c) <= 32 or ord(c) == 127 for c in target):
        raise ValueError("invalid target")
    tunnel = method == b"CONNECT"
    parsed = urlsplit("//" + target if tunnel else target)
    if parsed.username is not None or parsed.password is not None or parsed.fragment:
        raise ValueError("invalid authority")
    host = normalize(parsed.hostname)
    port = parsed.port
    if tunnel:
        if not port or parsed.netloc != target:
            raise ValueError("invalid CONNECT authority")
        return host, port, None
    if parsed.scheme != "http" or port == 0:
        raise ValueError("absolute HTTP URL required")
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    authority = f"[{host}]" if ":" in host else host
    if port is not None:
        authority += f":{port}"
    lines = [b" ".join((method, path.encode("ascii"), version)),
             b"Host: " + authority.encode("ascii"), b"Connection: close"]
    for field in fields:
        name, sep, value = field.partition(b":")
        if not sep or not name or name.strip() != name or b"\r" in value or b"\n" in value:
            raise ValueError("invalid HTTP header")
        if name.lower() not in (b"host", b"connection", b"proxy-connection", b"proxy-authorization"):
            lines.append(field)
    return host, port or 80, b"\r\n".join(lines) + b"\r\n\r\n"


class Forward(socketserver.BaseRequestHandler):
    """Gateway end. The entire connection stays pinned to one public endpoint."""

    def handle(self):
        src = self.request
        src.settimeout(12)
        data = bytearray()
        try:
            while b"\r\n\r\n" not in data:
                chunk = src.recv(4096)
                if not chunk:
                    return
                data.extend(chunk)
                if len(data) > HEADER_LIMIT:
                    raise ValueError("header too long")
            header, _, tail = data.partition(b"\r\n\r\n")
            host, port, origin = destination(bytes(header))
            dest = dial(host, port)
        except (OSError, ValueError) as error:
            status = b"403 Forbidden" if isinstance(error, ValueError) else b"502 Bad Gateway"
            try:
                src.sendall(b"HTTP/1.1 " + status + b"\r\nConnection: close\r\n\r\n")
            except OSError:
                pass
            return
        with dest:
            try:
                if origin is None:
                    src.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                else:
                    dest.sendall(origin)
                if tail:
                    dest.sendall(tail)
                copy(src, dest)
            except OSError:
                # Never insert a second HTTP response into an established TLS stream.
                return


class Project(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.settimeout(16)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as relay:
            relay.settimeout(16)
            try:
                relay.connect(GATE)
                copy(self.request, relay)
            except OSError:
                return


class Local(socketserver.ThreadingTCPServer):
    daemon_threads = True


class Gateway(getattr(socketserver, "ThreadingUnixStreamServer", socketserver.ThreadingTCPServer)):
    daemon_threads = True


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1:] == ["gateway"]:
        Path(GATE).unlink(missing_ok=True)
        with Gateway(GATE, Forward) as gate:
            gate.serve_forever()
    elif sys.argv[1:] == ["project"]:
        with Local(("127.0.0.1", 0), Project) as local:
            print(local.server_address[1], flush=True)
            local.serve_forever()
    else:
        raise SystemExit("expected project or gateway")
