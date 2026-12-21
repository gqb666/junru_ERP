"""Provision the empty demo owner once from a locally generated Argon2id hash on stdin."""
import json
import os
import sys
from argon2 import extract_parameters,Type
from sqlalchemy import select
from backend import config,db
from backend.core import trace
from backend.models import User

def install(value):
    params=extract_parameters(value)
    if (params.type!=Type.ID or not 2<=params.time_cost<=8 or not 32768<=params.memory_cost<=131072
        or not 1<=params.parallelism<=8 or params.hash_len<24 or params.salt_len<16):raise ValueError("Unexpected password format")
    with db.write() as (s,ws):
        u=s.get(User,"U0")
        if not ws.options.get("trial") or not u or not u.enabled or u.role!="owner" or u.pw_hash or u.username not in ("admin","owner"):
            raise RuntimeError("Only an empty, enabled trial owner can be initialized")
        if s.scalar(select(User.id).where(User.username=="admin",User.id!=u.id)):raise RuntimeError("Login already exists")
        u.username="admin"
        u.pw_hash=value
        u.auth_version+=1
        u.version+=1
        marker=config.HOME/"first-public-login.json"
        tmp=config.HOME/"first-public-login.tmp"
        tmp.write_text(json.dumps(dict(user=u.id,version=u.auth_version)),encoding="utf-8")
        os.replace(tmp,marker)
        trace(s,u,"初始化公网登录",u.id,"首次公网登录需修改密码")
    return True

if __name__=="__main__":
    if os.getenv("JUNRU_CLOUD_SITE")!="1" or not db.use_mysql() or not config.TRIAL:raise SystemExit(2)
    os.umask(0o077)
    install(sys.stdin.read(256).strip())
    print("Owner ready. Password change required on first public sign-in.")
