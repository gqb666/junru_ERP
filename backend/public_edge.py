"""Strict HTTPS front door for the private cloud process. Disabled by default."""
import hmac
import json
import os
import re
from urllib.parse import urlsplit
from . import config

def read():
    path=config.HOME/"public-edge.json"
    if os.getenv("JUNRU_CLOUD_SITE")!="1" or not path.is_file():return ("","")
    settings=json.loads(path.read_text(encoding="utf8"))
    url=urlsplit(settings["origin"])
    if (url.scheme!="https" or not url.hostname or url.username or url.password or
        url.path or url.query or url.fragment or url.port is None or url.port<1024 or
        not re.fullmatch(r"[a-zA-Z0-9.-]+:\d{4,5}",url.netloc) or
        not re.fullmatch(r"[a-f0-9]{64}",settings["key"])):
        raise RuntimeError("Invalid public edge profile")
    return url.netloc,settings["key"]

HOST,KEY=read()

def public(req):
    return bool(getattr(getattr(req,"state",None),"public_site",False))

def recognized(headers):
    supplied=headers.get("x-junru-edge","")
    return (bool(HOST and KEY) and headers.get("host")==HOST and
            headers.get("x-forwarded-proto")=="https" and supplied.isascii()
            and hmac.compare_digest(supplied,KEY))

def permitted(path):
    return not (path.startswith("/api/local/") or path.rstrip("/")=="/api/session/launch"
                or path.startswith("/auth/"))

def password_due(req,user):
    # A temporary external password never prevents a signed, private server
    # maintenance check. Any actual password change increments auth_version.
    if user.must_change:return True
    if not public(req) or user.role!="owner":return False
    marker=config.HOME/"first-public-login.json"
    if not marker.is_file():return False
    row=json.loads(marker.read_text("utf8"))
    return row["user"]==user.id and row["version"]==user.auth_version
