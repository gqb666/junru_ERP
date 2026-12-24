"""Unified local/official skill discovery, encrypted credentials and execution."""
from __future__ import annotations
import json, os, re, subprocess, sys, tempfile
from pathlib import Path
from . import artifacts, config, permissions
from .core import Rule, need, rights, txt

ROOT=config.ROOT/"skills_hub"
MANIFEST=ROOT/"manifest.json"
CREDENTIALS=("ALI_1688_AK","JST_APP_KEY","JST_APP_SECRET","JST_ACCESS_TOKEN")
SECRET_RE=re.compile(r"(?i)(?:ak|token|secret|key|password|bearer)[\s:=]+[^\s,;]+")

def _manifest():
    try:return json.loads(MANIFEST.read_text(encoding="utf8"))
    except (OSError,ValueError):return {"skills":[]}

def _meta(path):
    raw=path.read_text(encoding="utf8",errors="replace")[:12000]
    front={}
    if raw.startswith("---"):
        end=raw.find("\n---",3)
        if end>0:
            for line in raw[3:end].splitlines():
                if ":" in line:
                    key,value=line.split(":",1);front[key.strip()]=value.strip().strip('"\'')
    name=front.get("name") or path.parent.name
    description=front.get("description") or next((l[1:].strip() for l in raw.splitlines() if l.startswith("# ")),name)
    metadata=front.get("metadata","")
    credentials=["ALI_1688_AK"] if "1688" in name else []
    if "JST" in metadata or "jushuitan" in name:credentials += ["JST_APP_KEY","JST_APP_SECRET","JST_ACCESS_TOKEN"]
    return name[:120],description[:300],credentials

def credentials(s,u,store=""):
    data=permissions.workspace(u).options.get("skill_credentials_enc","")
    try:values=json.loads(config.decrypt(data)) if data else {}
    except Exception:values={}
    values=values.get(store or "workspace",{}) if isinstance(values,dict) else {}
    return {key:bool(values.get(key)) for key in CREDENTIALS}

def save_credentials(s,u,data,store=""):
    need("admin" in rights(u) or u.role=="owner","仅管理员可以配置技能凭据。",403,"FORBIDDEN")
    need(isinstance(data,dict),"凭据格式有误。",422)
    values={key:str(data[key]) for key in CREDENTIALS if data.get(key)}
    ws=permissions.workspace(u)
    all_values={}
    old=ws.options.get("skill_credentials_enc","")
    if old:
        try:all_values=json.loads(config.decrypt(old))
        except Exception:all_values={}
    all_values[store or "workspace"]={**all_values.get(store or "workspace",{}),**values}
    ws.options={**ws.options,"skill_credentials_enc":config.encrypt(config.serialize(all_values))}
    return {"store":store or "workspace","configured":credentials(s,u,store)}

def configured_keys(s=None, u=None, store=""):
    keys={key for key in CREDENTIALS if os.getenv(key)}
    if s is not None and u is not None:
        keys.update(key for key,ready in credentials(s,u,store).items() if ready)
    return keys

def scan(root=None, configured_keys=()):
    root=root or ROOT
    configured=set(configured_keys or ())
    configured.update(key for key in CREDENTIALS if os.getenv(key))
    manifest={x["id"]:x for x in _manifest().get("skills",[]) if isinstance(x,dict)}
    rows=[]
    for path in root.rglob("SKILL.md") if root.is_dir() else ():
        if ".git" in path.parts:continue
        sid=path.parent.name; name,description,required=_meta(path)
        item=manifest.get(sid,{})
        missing=[x for x in required if x not in configured]
        rows.append(dict(id=sid,name=name,description=description,source="official_1688" if "next-1688" in path.parts else "local",
                         status="needs_config" if missing else "ready",missing=missing,access="write_confirm" if item.get("side_effect") else "readonly",
                         path=str(path.parent),credentials=required,side_effect=bool(item.get("side_effect"))))
    existing={x["id"] for x in rows}
    for sid,item in manifest.items():
        if sid in existing:continue
        rows.append(dict(id=sid,name=sid,description="官方技能尚未同步到本机。",source="official_1688",status="disabled",missing=[],access="write_confirm" if item.get("side_effect") else "readonly",path="",credentials=item.get("credentials",[]),side_effect=bool(item.get("side_effect"))))
    return sorted(rows,key=lambda x:x["id"])

def get(skill_name):
    rows={x["id"]:x for x in scan()}; item=rows.get(skill_name)
    need(item and item["status"]!="disabled","技能未注册或尚未同步。",404,"SKILL_NOT_FOUND")
    return item

def load(skill_name,offset=0):
    item=get(skill_name); path=Path(item["path"])/"SKILL.md"
    need(path.is_file(),"技能正文不存在，请重新同步。",404,"SKILL_NOT_FOUND")
    body=path.read_text(encoding="utf8",errors="replace"); need(0<=offset<=len(body),"技能段落位置无效。",422,"SKILL_OFFSET")
    chunk=body[offset:offset+8000]
    return dict(id=skill_name,title=item["name"],summary=item["description"],
                category="1688 经营" if item.get("source")=="official_1688" else "文档与通用",
                guide=chunk,offset=offset,total=len(body),more=offset+len(chunk)<len(body),
                mode="mapped" if item.get("side_effect") else "guide",tools=[],provider_tools=[])

def side_effect(skill_name):return bool(get(skill_name).get("side_effect"))

def _redact(text,secrets):
    result=text
    for value in secrets:
        if value:result=result.replace(value,"[REDACTED]")
    return SECRET_RE.sub(lambda m:m.group(0).split()[0]+" [REDACTED]",result)

def run(turn,args,records=()):
    skill=txt(args.get("skill_name"),"技能名称",120); item=get(skill)
    path=txt(args.get("script_path"),"脚本路径",300)
    need(not Path(path).is_absolute() and "\\" not in path and ".." not in Path(path).parts,"脚本路径不在技能目录内。",403,"SKILL_PATH")
    script=(Path(item["path"])/path).resolve(); base=Path(item["path"]).resolve()
    need(script.is_relative_to(base) and script.is_file(),"脚本未在已注册技能目录中。",403,"SKILL_PATH")
    values=credentials_for_turn(turn,item)
    env={k:v for k,v in os.environ.items() if k in ("PATH","SYSTEMROOT","WINDIR")}
    env.update(values)
    suffix=script.suffix.lower()
    command=[sys.executable,str(script)] if suffix==".py" else ["node",str(script)] if suffix in (".js",".mjs") else [str(script)]
    if isinstance(args.get("args"),list):command.extend(str(x) for x in args["args"][:30])
    before={p:(p.stat().st_mtime_ns,p.stat().st_size) for p in base.rglob("*") if p.is_file() and p.suffix.lower() in {".html",".xlsx",".pdf",".png",".csv"}}
    try:proc=subprocess.run(command,cwd=base,env=env,text=True,capture_output=True,timeout=120)
    except (OSError,subprocess.TimeoutExpired) as exc:raise Rule("技能脚本执行失败。",502,"SKILL_FAILED") from exc
    stdout=_redact(proc.stdout,values.values()); stderr=_redact(proc.stderr,values.values())
    files=[]
    if proc.returncode==0:
        after={p:(p.stat().st_mtime_ns,p.stat().st_size) for p in base.rglob("*") if p.is_file() and p.suffix.lower() in {".html",".xlsx",".pdf",".png",".csv"}}
        changed=[p for p,state in after.items() if before.get(p)!=state]
        if changed:
            with __import__("backend.db",fromlist=["Session"]).Session() as s:
                user=turn.verify(s)
            for source in changed[:40]:
                raw=source.read_bytes()
                if not raw or len(raw)>artifacts.LIMIT:continue
                relative=source.relative_to(base).as_posix().replace("/","_")
                name=re.sub(r"[^A-Za-z0-9_.-]","_",f"{skill}_{relative}")[:105]
                item=artifacts.save(user,name,raw,"program")
                files.append(artifacts.public(item))
                evidence=getattr(turn,"evidence",None)
                if evidence is not None:
                    evidence.sources.append(dict(title=item["name"],file_id=item["id"],file_kind=item["kind"],tool="run_skill_script"))
    return dict(skill_name=skill,script_path=path,exit_code=proc.returncode,stdout=stdout[:48000],stderr=stderr[:12000],success=proc.returncode==0,files=files)

def credentials_for_turn(turn,item):
    with __import__("backend.db",fromlist=["Session"]).Session() as s:
        user=turn.verify(s)
        configured=credentials(s,user,getattr(turn,"shop_scope",""))
        row=permissions.workspace(user).options.get("skill_credentials_enc","")
        try:all_values=json.loads(config.decrypt(row)) if row else {}
        except Exception:all_values={}
    values=all_values.get(getattr(turn,"shop_scope","") or "workspace",{}) if isinstance(all_values,dict) else {}
    return {k:values[k] for k in item.get("credentials",[]) if values.get(k)}
