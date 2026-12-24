"""Bounded HTTPS egress. Only the relay container has an external network.
The unprivileged job sees a temporary loopback proxy, never the relay socket.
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

GATE="/srv/egress/tls.sock"
PACKAGES=("pypi.org","files.pythonhosted.org")
DOCS=("docs.python.org","packaging.python.org","developer.mozilla.org","nodejs.org",
      "pandas.pydata.org","openpyxl.readthedocs.io","numpy.org","pypi.org",
      "files.pythonhosted.org","mirrors.aliyun.com","github.com",
      "raw.githubusercontent.com","registry.npmjs.org")
HOST=re.compile(r"(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")


def public(host):
    if not HOST.fullmatch(host):raise ValueError("invalid hostname")
    addresses=socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)
    if not addresses:raise ValueError("no address")
    for _,_,_,_,sockaddr in addresses:
        ip=ipaddress.ip_address(sockaddr[0])
        if not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local:
            raise ValueError("public addresses only")
    return addresses


def dial(host):
    for family,kind,proto,_,addr in public(host):
        if family!=socket.AF_INET:continue
        sock=socket.socket(family,kind,proto)
        try:
            sock.settimeout(9)
            sock.connect(addr)
            return sock
        except OSError:sock.close()
    raise OSError("connection unavailable")


def copy(a,b):
    remaining=128*1024*1024
    deadline=time.monotonic()+95
    with selectors.DefaultSelector() as sel:
        sel.register(a,selectors.EVENT_READ,b)
        sel.register(b,selectors.EVENT_READ,a)
        while remaining>0 and time.monotonic()<deadline:
            ready=sel.select(16)
            if not ready:break
            for item,_ in ready:
                part=item.fileobj.recv(65536)
                if not part:return
                remaining-=len(part)
                item.data.sendall(part)


class Forward(socketserver.BaseRequestHandler):
    def handle(self):
        src=self.request
        src.settimeout(12)
        try:
            data=bytearray()
            while len(data)<8192:
                chunk=src.recv(1024)
                if not chunk:return
                data.extend(chunk)
                if b"\r\n\r\n" in data:break
            header,sep,tail=data.partition(b"\r\n\r\n")
            match=re.fullmatch(rb"CONNECT ([a-zA-Z0-9.-]+):443 HTTP/1\.[01]",header.split(b"\r\n")[0])
            if not match or not sep:raise ValueError("HTTPS only")
            host=match[1].decode("ascii").lower()
            if not HOST.fullmatch(host):raise ValueError("invalid host")
            allowed=self.server.hosts
            if allowed is None:
                with dial(host) as dest:
                    src.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                    if tail:dest.sendall(tail)
                    copy(src,dest)
            elif host in allowed:
                with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as dest:
                    dest.settimeout(16)
                    dest.connect(GATE)
                    dest.sendall(data)
                    copy(src,dest)
            else:raise ValueError("host not requested")
        except (OSError,ValueError):
            try:src.sendall(b"HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n")
            except OSError:pass


class Local(socketserver.ThreadingTCPServer):
    daemon_threads=True


class Gateway(getattr(socketserver,'ThreadingUnixStreamServer',socketserver.ThreadingTCPServer)):
    daemon_threads=True


if __name__=="__main__":
    os.umask(0o077)
    if sys.argv[1:]==["gateway"]:
        Path(GATE).unlink(missing_ok=True)
        with Gateway(GATE,Forward) as gate:
            gate.hosts=None
            gate.serve_forever()
    else:
        with Local(("127.0.0.1",0),Forward) as local:
            local.hosts=set(sys.argv[1:])
            print(local.server_address[1],flush=True)
            local.serve_forever()
