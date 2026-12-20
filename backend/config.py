"""Secrets belong to the local service account, never to the browser or a database connection string."""
from __future__ import annotations
import base64
import hashlib
import hmac
import json
import os
import secrets
import sys
from pathlib import Path
from cryptography.fernet import Fernet

ROOT=Path(__file__).resolve().parents[1]
HOME=Path(os.getenv("JUNRU_HOME") or Path(os.getenv("LOCALAPPDATA", Path.home()))/"Junru"/"Workspace")
HOME.mkdir(exist_ok=True,parents=True)
TRIAL=os.getenv("JUNRU_TRIAL","1")=="1"
WEB_PORT=int(os.getenv("JUNRU_PORT","17320"))

def seal_local(raw: bytes)->bytes:
    if sys.platform=="win32":
        import win32crypt
        return win32crypt.CryptProtectData(raw,"Junru Workspace",None,None,None,1)
    return raw

def unseal_local(raw: bytes)->bytes:
    if sys.platform=="win32":
        import win32crypt
        return bytes(win32crypt.CryptUnprotectData(raw,None,None,None,1)[1])
    return raw

def read_secret(path: Path):
    return json.loads(unseal_local(path.read_bytes()).decode('utf-8'))

def write_private(path: Path, raw: bytes):
    # mkstemp and atomic publish avoid partially provisioned secrets.
    import tempfile
    fd, tmp=tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as f:
            f.write(seal_local(raw))
        if path.exists():
            raise FileExistsError(path.name)
        os.replace(tmp,path)
    finally:
        Path(tmp).unlink(missing_ok=True)

def local_master():
    path=HOME/"key.protected"
    if not path.exists():
        if (HOME/"database.protected").exists() or (HOME/"sample.sqlite3").exists():
            raise RuntimeError("缺少本机保护密钥，请从备份恢复。")
        write_private(path,secrets.token_bytes(32))
    return unseal_local(path.read_bytes())

_MASTER=local_master()
def sign(purpose, value):
    return hmac.new(_MASTER,(purpose+"\x00"+value).encode("utf-8"),hashlib.sha256).hexdigest()

def encrypt(text):
    if not text:return ""
    return Fernet(base64.urlsafe_b64encode(_MASTER)).encrypt(text.encode("utf-8")).decode("ascii")

def decrypt(text):
    if not text:return ""
    return Fernet(base64.urlsafe_b64encode(_MASTER)).decrypt(text.encode("ascii")).decode("utf-8")

def serialize(payload):
    return json.dumps(payload,ensure_ascii=False,separators=(",",":"),sort_keys=True)

def hash_body(payload):
    return sign("body",serialize(payload))

def mysql_config():
    c=read_secret(HOME/"database.protected")
    if not c["database"].startswith("jr_agent_test_") or not c["user"].startswith("jrw_"):
        raise RuntimeError("数据库不属于本机授权的工作区。")
    return c
