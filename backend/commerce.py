"""Administrative connection to the separately authorized MCP provider.

The application keeps a private, encrypted index of verified shop aliases, never the
provider session. Neither sales data nor the upstream tool directory go into MySQL.
"""
from __future__ import annotations
import json
import os
import re
import socket
import sys
import tempfile
import threading
import time
from contextlib import nullcontext
from pathlib import Path

from . import ai_access,config
from .core import Rule,choice,need,require
from .models import now,uid
from .cloud import SHOP_NAMES

LOCK=threading.RLock()
IO_LOCK=threading.Lock()
CLIENT=None
CLOUD=os.environ.get("JUNRU_CLOUD_SITE")=="1" and sys.platform=="linux"
ENDPOINT=Path("/srv/connect/provider.sock")
RUNTIME="commerce-client.protected"
INDEX="commerce-index.enc"
ERRORS={
    "CONFIG":"连接组件尚未安装或版本已变化，请管理员核对。",
    "LOGIN_REQUIRED":"平台账号尚未登录或授权已过期，请管理员重新授权。",
    "UNREACHABLE":"暂时无法连接店铺服务。请检查网络，稍后重试。",
    "BAD_LINK":"服务返回了无法验证的授权链接，已停止跳转。",
    "BAD_CALLBACK":"登录回调已失效，请回到君如协同重新发起。",
    "BAD_RESPONSE":"服务返回的数据不完整，未更改绑定。",
    "TOO_LARGE":"结果过大，请缩小查询范围。",
    "TIMEOUT":"请求超时。请重新核对授权或执行结果。",
    "RATE_LIMITED":"服务暂时限流，请稍后再试。",
    "BUSY":"连接繁忙，请稍后重试。",
    "PENDING":"已有授权正在进行，完成或取消后再试。",
    "STALE":"连接状态已变化，请刷新后再试。",
    "PORT_IN_USE":"本机回调端口忙，请关闭其他正在登录的窗口后重试。",
    "PROVIDER_FAILED":"服务没有完成请求，请核对账户权限和参数。"
}
TRANSIENT_AUTH_ERRORS={
    "CONNECTOR_PROVIDER_FAILED",
    "CONNECTOR_UNREACHABLE",
    "CONNECTOR_TIMEOUT",
    "CONNECTOR_BUSY",
    "CONNECTOR_RATE_LIMITED",
}

def fault(code,raw=None):
    status=409 if code in ("LOGIN_REQUIRED","PENDING","STALE","PORT_IN_USE") else 422 if code in ("BAD_LINK","BAD_CALLBACK","TOO_LARGE") else 503
    return Rule(ERRORS.get(code,ERRORS["PROVIDER_FAILED"]),status,"CONNECTOR_"+code,raw=raw)

def broker(data):
    global CLIENT
    if CLOUD:
        buf=json.dumps(data,ensure_ascii=False,allow_nan=False,separators=(",",":")).encode()
        need(len(buf)<65536,"单次请求过大")
        with socket.socket(socket.AF_UNIX) as c:
            c.settimeout(53)
            c.connect(str(ENDPOINT))
            c.sendall(buf+b"\n")
            raw=c.makefile("rb").readline(10*1024*1024+2)
            if not raw.endswith(b"\n"):raise fault("BAD_RESPONSE")
            return json.loads(raw)
    if sys.platform!="win32" or not (config.HOME/RUNTIME).is_file():raise fault("CONFIG")
    with IO_LOCK:
        if CLIENT is None:
            from cloud.connector_bridge import Broker
            c=config.read_secret(config.HOME/RUNTIME)
            CLIENT=Broker(c["node"],c["client"],c["pin"],config.HOME/"commerce",existing=c.get("existing",False))
    return CLIENT.respond(data)

def rpc(op,**data):
    try:
        reply=broker(dict(op=op,**data))
        if reply.get("error"):raise fault(reply["error"],raw=reply)
        return reply["data"]
    except Rule:raise
    except Exception:raise fault("UNREACHABLE") from None

def installed():
    return ENDPOINT.is_socket() if CLOUD else sys.platform=="win32" and (config.HOME/RUNTIME).is_file()

def status():
    if not installed():return dict(available=False,configured=False,generation="")
    return rpc("status")

def generation():
    s=status()
    if not s["available"]:raise fault("CONFIG")
    if not s["configured"]:raise fault("LOGIN_REQUIRED")
    return s["generation"]

def load(name=None):
    path=config.HOME/(name or INDEX)
    if not path.exists():return {}
    try:return json.loads(config.decrypt(path.read_text(encoding="ascii")))
    except Exception:raise fault("CONFIG") from None

def save(doc,name=None):
    raw=config.encrypt(config.serialize(doc)).encode("ascii")
    handle,path=tempfile.mkstemp(dir=config.HOME,prefix=".commerce-")
    try:
        with os.fdopen(handle,"wb") as f:f.write(raw)
        os.replace(path,config.HOME/(name or INDEX))
    finally:Path(path).unlink(missing_ok=True)

def require_manager(user):
    require(user,"admin")
    need(user.role in ("admin","owner"),"仅管理员可管理平台连接",403,"FORBIDDEN")

def clean_label(t):
    return "".join(c for c in str(t or "") if c.isprintable() and c not in "<>{}")[:100]

def mask(k):
    return "•••• "+k[-4:]

def accounts(gen):
    rows=rpc("accounts",generation=gen)
    need(len(rows)<=200,"授权数超出当前工作区上限")
    unique={}
    for a in rows:
        k=a["key"]
        need(re.fullmatch(r"[A-Za-z0-9_-]{4,96}",k) and k not in unique,"授权记录重复，请检查上游状态。")
        unique[k]=dict(key=k,ref=config.sign("platform-account",gen+":"+k),company=clean_label(a["company"]),title=clean_label(a["title"]))
    return unique

def seller(gen,account):
    result=rpc("call",generation=gen,shop=account["key"],name="is_current_user_seller",args={})
    if type(result) is not dict or result.get("success") is not True or type(result.get("data")) is not dict:return None
    value=result["data"].get("value")
    return value if type(value) is bool else None

def suggested(account):
    # A simultaneous match or the absence of a merchant identity always needs a human.
    if account.get("seller") is not True:return ""
    names=[k for k in SHOP_NAMES if k.removeprefix("1688") in account["company"]+account["title"]]
    return names[0] if len(names)==1 else ""

def identity(a):
    return (a["ref"],a.get("company"),a.get("title"))

def record(a,shared=False):
    return {**a,"shared":shared,"updated":now()}

def invalidate():
    with LOCK:
        idx=load()
        if idx and not idx.get("expired"):
            idx.update(expired=True,version=uid())
            save(idx)


def alias_names(private=False,idx=None):
    if idx is None:
        with LOCK:idx=load()
    return tuple(dict.fromkeys([*SHOP_NAMES,*(k for k,v in idx.get("stores",{}).items() if private or v["shared"])]))

def display_name(short):
    from .store_sources import retired
    from .core import norm
    value=norm(short).removeprefix("1688").strip()
    need(re.fullmatch(r"[a-zA-Z0-9\u4e00-\u9fff（）()·-]{2,26}",value) and not value.isnumeric()
         and "联营" not in value and not retired(value) and not re.search(r"\d{8,}",value),
         "请输入 2 至 26 个字的在用店铺简称，不含手机号、账号或停用方案。")
    return "1688"+value

def stable_identity(a):
    return config.hash_body(["store",a["key"],a["company"]])

def sync(auto=False):
    gen=generation()
    with LOCK:
        prior=load()
        stamp=prior.get("version")
        excluded=set(prior.get("excluded",[]))
    try:
        records={k:a for k,a in accounts(gen).items() if config.sign("removed-account",k) not in excluded}
        for a in records.values():
            try:a["seller"]=seller(gen,a)
            except Rule as e:
                if e.code=="CONNECTOR_LOGIN_REQUIRED":raise
                a["seller"]=None
    except Rule as e:
        if e.code=="CONNECTOR_LOGIN_REQUIRED":invalidate()
        raise
    with LOCK:
        idx=load()
        need(stamp==idx.get("version") and gen==generation(),"授权已变化，请重新同步。",409,"CONFLICT")
        same=gen==idx.get("generation")
        by_ref={v["ref"]:v for v in records.values()}
        saved={}
        # Keep manual releases across store additions and account renewals. An
        # explicit re-bind, never an unattended sync, can undo this choice.
        blocked=set(idx.get("blocked",[]))
        current_ids={stable_identity(v):v for v in by_ref.values()}
        for name,linked in idx.get("stores",{}).items():
            candidate=current_ids.get(stable_identity(linked))
            if not same:
                if name in SHOP_NAMES and sum(suggested(x)==name for x in by_ref.values())>1:continue
                if candidate and candidate["seller"] is True and candidate["title"]==linked.get("title"):
                    saved[name]=record(candidate)
                continue
            usable=candidate and identity(candidate)==identity(linked) and candidate.get("seller") is True
            saved[name]=linked|{"stale":not bool(usable)}
            if not usable:saved[name]["shared"]=False
        if auto:
            for name in SHOP_NAMES:
                possible=[v for v in by_ref.values() if suggested(v)==name and stable_identity(v) not in blocked]
                if len(possible)!=1 or name in saved:continue
                if any(val["ref"]==possible[0]["ref"] for val in saved.values()):continue
                saved[name]=record(possible[0])
        current=dict(generation=gen,version=uid(),stores=saved,accounts=by_ref,excluded=sorted(excluded),blocked=sorted(blocked),checked=now(),expired=False)
        save(current)
        return current

def exclude_nonmerchant(ref,version):
    """Disconnect one explicitly selected non-seller locally, never a linked merchant."""
    with LOCK:
        idx=load()
        need(isinstance(ref,str) and idx.get("version")==version,"授权已变化，请刷新。",409,"CONFLICT")
        a=idx.get("accounts",{}).get(ref)
        need(a and a.get("seller") is False,"仅可移除已核实的非商家账号。")
        need(not any(b["ref"]==ref for b in idx["stores"].values()),"该授权仍在使用，请先核对店铺。",409)
        excluded=set(idx.get("excluded",[]))
        excluded.add(config.sign("removed-account",a["key"]))
        idx["accounts"].pop(ref)
        idx.update(excluded=sorted(excluded),version=uid())
        save(idx)
    return True

def public_status():
    current=status()
    with LOCK:index=load()
    same=current["configured"] and current["generation"]==index.get("generation")
    shops=index.get("stores",{}) if same else {}
    a=index.get("accounts",{}) if same else {}
    def public(v):
        return dict(ref=v["ref"],mask=mask(v["key"]),seller=v.get("seller"),company=v.get("company") or v.get("title") or "未提供店铺名称",suggested=suggested(v))
    return dict(available=current["available"],configured=current["configured"],expired=bool(same and index.get("expired")),
                environment="cloud" if CLOUD else "desktop",checked=index.get("checked") if same else None,
                shops=[dict(store=name,
                            binding=public(v)|dict(updated=v["updated"],shared=v["shared"],stale=v.get("stale",False)) if (v:=shops.get(name)) else None)
                       for name in alias_names(True,index) if same or name in SHOP_NAMES],accounts=[public(v) for v in a.values()],
                version=index.get("version",""))

def manage(name,version,decision,ref="",shared=False,*,write_guard=nullcontext):
    choice(decision,("bind","add","release","share"),"操作")
    need(type(shared) is bool,"请核对授权范围")
    with LOCK:idx=load()
    need(idx and idx.get("version")==version,"授权已变化，请刷新。",409,"CONFLICT")
    rows=idx["stores"]
    blocked=set(idx.get("blocked",[]))
    if decision=="add":
        name=display_name(name)
        need(all(k.casefold()!=name.casefold() for k in alias_names(True,idx)),"店铺名称已使用，请核对现有关联。",409)
        need(len(alias_names(True,idx))<100,"店铺数量已达当前上限。")
    else:choice(name,alias_names(True,idx),"店铺")
    if decision=="release":
        need(name in rows,"店铺还未绑定")
        blocked.add(stable_identity(rows.pop(name)))
    elif decision=="share" and not shared:
        need(name in rows,"店铺尚未关联。")
        rows[name].update(shared=False,updated=now())
    else:
        gen=generation()
        need(idx["generation"]==gen and not idx.get("expired"),"请重新同步授权。",409)
        if decision=="share":
            need(name in rows and not rows[name].get("stale"),"请先核对该店铺授权。")
            ref=rows[name]["ref"]
        old=idx["accounts"].get(ref)
        need(old and old.get("seller") is True,"请选择已经核实的商家授权。")
        need(name not in SHOP_NAMES or not suggested(old) or suggested(old)==name,"企业名称与店铺不一致。")
        need(not any(k!=name and a["ref"]==ref for k,a in rows.items()),"该授权已绑定其他店铺，不能重复绑定。")
        latest=accounts(gen).get(old["key"])
        need(latest and identity(latest)==identity(old) and seller(gen,latest) is True,
             "账号或商家状态发生变化，请同步授权。",409,"CONFLICT")
        if name in rows:blocked.add(stable_identity(rows[name]))
        blocked.discard(stable_identity(old))
        rows[name]=record(old,decision=="share" and shared)
    if decision in ("bind","add") or decision=="share" and shared:
        need(generation()==idx["generation"],"登录状态已变化，请重新核对。",409,"CONFLICT")
    with write_guard(),LOCK:
        need(load().get("version")==version,"授权已变化，请重新核对。",409,"CONFLICT")
        idx.update(version=uid(),blocked=sorted(blocked))
        save(idx)
    return name

def authorized(name,private=False,check=False):
    if not isinstance(name,str):return None
    with LOCK:idx=load()
    b=idx.get("stores",{}).get(name)
    if not b or not (private or b["shared"]):return None
    if not check:return b|{"stale":b.get("stale") or idx.get("expired") or not installed()}
    gen=generation()
    need(idx.get("generation")==gen and not b.get("stale") and not idx.get("expired"),
         "店铺授权已变化，请管理员重新同步。",409,"SHOP_AUTH_REQUIRED")
    for attempt in range(2):
        try:
            a=accounts(gen).get(b["key"])
            need(a and identity(a)==identity(b) and seller(gen,a) is True,
                 "已绑定的商家身份发生变化，请管理员重新核实。",409,"SHOP_AUTH_REQUIRED")
            break
        except Rule as e:
            if e.code=="CONNECTOR_LOGIN_REQUIRED":invalidate()
            if e.code not in TRANSIENT_AUTH_ERRORS or attempt:
                raise
            time.sleep(.35)
    return b|dict(generation=gen,stamp=idx["version"])

def verify_snapshot(binding):
    with LOCK:idx=load()
    need(binding["stamp"]==idx.get("version") and binding["generation"]==generation(),
         "授权发生变化，已丢弃本次结果。",409,"CONFLICT")
