"""Accio's official shop-independent library. Never extract a ZIP or run a downloaded script."""
from concurrent.futures import ThreadPoolExecutor,as_completed
from datetime import datetime,timezone
from pathlib import PurePosixPath
import io
import hashlib
import json
import os
import re
import stat
import tempfile
import threading
import time
import zipfile

import httpx

from . import commerce,config
from .core import need,Rule
from scripts.import_accio import (describe,NAME,reference_names,reference_candidate,
    REFERENCE_COUNT,REFERENCE_FILE,REFERENCE_TOTAL)

VERSION=re.compile(r"\d{1,5}\.\d{1,5}\.\d{1,5}")
LIMIT=24*1024*1024
FORMAT=3
LOCK=threading.Lock()
STATE=threading.RLock()
ACTIVE={}
def target():
    return config.HOME/"accio-official.json"

def manifest():
    path=target()
    if not path.is_file():return {}
    need(not path.is_symlink() and path.stat().st_size<=48*1024*1024,"技能索引异常，请重新同步。",409)
    try:doc=json.loads(path.read_bytes())
    except (ValueError,OSError):raise Rule("技能索引不可读，请重新同步。",409) from None
    need(isinstance(doc,dict) and isinstance(doc.get("items"),list),"技能索引异常。",409)
    return doc

def status():
    with STATE:info=ACTIVE.copy()
    if not info:
        doc=manifest()
        info=dict(phase="ready" if doc else "idle",checked=doc.get("checked",""),completed=len(doc.get("items",[])),
                  total=len(doc.get("items",[])),failed=0)
    return info

def official_path(name,version):
    if not (isinstance(name,str) and NAME.fullmatch(name) and isinstance(version,str) and VERSION.fullmatch(version)):
        raise ValueError("Invalid skill archive")
    return f"https://skill.accio.com/skills/phoenix/official/{version}/{name}.zip"

def supplementary(z,entries,main):
    """Inspect only bounded text from this skill's own directory, without extracting it."""
    base=PurePosixPath(main.filename).parent
    budget=REFERENCE_TOTAL
    count=0
    for info in sorted(entries,key=lambda f:f.filename):
        if count>=REFERENCE_COUNT or budget<=0:break
        path=PurePosixPath(info.filename)
        if info.is_dir() or not path.is_relative_to(base) or not reference_candidate(path.relative_to(base).parts):continue
        if not 0<info.file_size<=min(REFERENCE_FILE,budget):continue
        count+=1;budget-=info.file_size
        with z.open(info) as f:raw=f.read(info.file_size+1)
        if len(raw)!=info.file_size:raise ValueError("Skill source length mismatch")
        yield raw

def read_package(blob,name,version,known=()):
    official_path(name,version)
    if len(blob)>LIMIT:raise ValueError("Oversize skill")
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        entries=z.infolist()
        if not entries or len(entries)>6000:raise ValueError("Unexpected file count")
        matches=[];executable=False
        for f in entries:
            path=PurePosixPath(f.filename)
            if (f.flag_bits&1 or path.is_absolute() or ".." in path.parts or "\\" in f.orig_filename or
                ":" in f.filename or stat.S_ISLNK(f.external_attr>>16)):
                raise ValueError("Unsafe skill entry")
            if f.filename in (name+"/SKILL.md","SKILL.md"):matches.append(f)
            if path.suffix.lower() in (".py",".js",".mjs",".sh",".exe",".ps1") or "scripts" in path.parts:executable=True
        if len(matches)!=1 or not 0<matches[0].file_size<=900000:raise ValueError("Unexpected skill document")
        with z.open(matches[0]) as f:raw=f.read(900001)
        if len(raw)>900000:raise ValueError("Oversize handbook")
        body=raw.decode("utf-8-sig").strip()
        if not body:raise ValueError("Empty handbook")
        refs=reference_names(body,known,supplementary(z,entries,matches[0]))
    item=describe(name,body,executable)
    return item|dict(version=version,origin="official",digest=hashlib.sha256(blob).hexdigest(),references=refs)

def download(client,name,version,known=()):
    url=official_path(name,version)
    for attempt in range(3):
        try:
            with client.stream("GET",url) as r:
                r.raise_for_status()
                if int(r.headers.get("Content-Length",0))>LIMIT:raise ValueError("Oversize archive")
                buf=bytearray()
                for piece in r.iter_bytes(65536):
                    buf.extend(piece)
                    if len(buf)>LIMIT:raise ValueError("Oversize archive")
            return read_package(bytes(buf),name,version,known)
        except (httpx.TimeoutException,httpx.NetworkError,httpx.RemoteProtocolError,httpx.HTTPStatusError):
            if attempt==2:raise
            time.sleep(.35*(attempt+1))

def change(**values):
    with STATE:ACTIVE.update(values)

def sync(authorize=None):
    """Replace the last complete snapshot only after verifying all advertised versions."""
    need(LOCK.acquire(blocking=False),"技能目录正在更新。",409,"BUSY")
    try:
        with STATE:
            ACTIVE.clear()
            ACTIVE.update(phase="fetching",total=0,completed=0,failed=0,checked="")
        previous=manifest()
        change(checked=previous.get("checked",""))
        gen=commerce.generation()
        packages=commerce.rpc("skills",generation=gen)
        need(isinstance(packages,list) and 0<len(packages)<=3000,"Accio 未返回完整技能目录。",409)
        wanted={}
        for row in packages:
            name=row["name"]
            official_path(name,row["version"])
            need(name not in wanted,"平台返回了重复技能，请重试。",409)
            wanted[name]=row["version"]
        kept={i["id"]:i for i in previous.get("items",[]) if i.get("version")==wanted.get(i["id"]) and i["id"] in wanted
              and previous.get("format")==FORMAT and i.get("origin")=="official" and i.get("manual")}
        from . import merchant_tools
        catalog=merchant_tools.catalog(refresh=True)
        methods={n:dict(mode=t["mode"],scoped=t["scoped"],title=merchant_tools.safe_text(t.get("description"),160))
                 for n,t in catalog.items() if t["mode"] in ("read","review")}
        # Re-check references if the provider adds a tool to an unchanged package.
        if methods.keys()-previous.get("methods",{}).keys():kept.clear()
        count=len(kept)
        change(total=len(wanted),completed=count,phase="downloading")
        failures=[]
        with httpx.Client(timeout=httpx.Timeout(22,connect=7),trust_env=False,follow_redirects=False,
                          limits=httpx.Limits(max_connections=5,max_keepalive_connections=5)) as client:
            with ThreadPoolExecutor(5) as executor:
                pending={executor.submit(download,client,k,v,methods):k for k,v in wanted.items() if k not in kept}
                for future in as_completed(pending):
                    name=pending[future]
                    try:kept[name]=future.result()
                    except Exception as exc:failures.append((name,type(exc).__name__))
                    change(completed=len(kept),failed=len(failures))
        if failures:
            change(failures=[a for a,b in failures[:8]])
            raise Rule(f"{len(failures)} 个技能包未通过下载或内容检查，已保留上次完整目录。",409,"SYNC_INCOMPLETE")
        need(len(kept)==len(wanted) and gen==commerce.generation(),"授权或版本已发生变化，请重新同步。",409)
        if authorize:authorize()
        checked=datetime.now(timezone.utc).isoformat(timespec="seconds")
        raw=config.serialize(dict(format=FORMAT,checked=checked,methods=methods,items=[kept[k] for k in sorted(kept)])).encode()
        need(len(raw)<=48*1024*1024,"技能索引超过容量限制。")
        fd,tmp=tempfile.mkstemp(dir=config.HOME,prefix=".skill-index-")
        try:
            with os.fdopen(fd,"wb") as out:
                out.write(raw);out.flush();os.fsync(out.fileno())
            os.replace(tmp,target())
        finally:
            if os.path.exists(tmp):os.unlink(tmp)
        change(phase="ready",checked=checked,changed=len(kept)-count)
        return status()
    except Exception as exc:
        message=exc.message if isinstance(exc,Rule) else "更新未完成，仍可使用上次的技能目录。"
        change(phase="failed",message=message)
        if isinstance(exc,Rule):raise
        raise Rule(message,503,"SYNC_FAILED") from None
    finally:LOCK.release()
