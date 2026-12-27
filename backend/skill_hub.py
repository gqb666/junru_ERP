"""Unified local/official skill discovery, encrypted credentials and execution."""
from __future__ import annotations
import hashlib, json, os, re, subprocess, sys, tempfile, time, uuid
from pathlib import Path
from . import artifacts, config, permissions, db, runtime_env, skill_catalog, skill_manifest
from .core import Rule, need, rights, txt

ROOT=config.ROOT/"skills_hub"
MANIFEST=ROOT/"manifest.json"
CREDENTIALS=("ALI_1688_AK","JST_APP_KEY","JST_APP_SECRET","JST_ACCESS_TOKEN")
HTTP_TRACE_PROBE=Path(__file__).resolve().parent/"skill_runtime_probe"
SHARED_VM_ROOT=Path(os.environ.get("JUNRU_SHARED_VM_ROOT", "/srv/shared-vm"))

def _manifest():
    try:
        doc=json.loads(MANIFEST.read_text(encoding="utf8"))
        return dict(doc,skills=skill_manifest.validate(doc))
    except (OSError,ValueError):return {"skills":[]}

def runtime_path():
    return config.HOME / "skills-hub"


def settings(user):
    return permissions.workspace(user).options


def disabled_for(user):
    return set(settings(user).get("disabled_hub_skills", ()))


def credentials(s,u,store=""):
    data=permissions.workspace(u).options.get("skill_credentials_enc","")
    try:values=json.loads(config.decrypt(data)) if data else {}
    except Exception:values={}
    workspace = values.get("workspace", {}) if isinstance(values, dict) else {}
    selected = values.get(store, {}) if store and isinstance(values, dict) else {}
    return {key:bool(selected.get(key) or workspace.get(key) or os.getenv(key)) for key in CREDENTIALS}

def save_credentials(s,u,data,store=""):
    need("admin" in rights(u) or u.role=="owner","仅管理员可以配置技能凭据。",403,"FORBIDDEN")
    need(isinstance(data,dict),"凭据格式有误。",422)
    values={key:txt(data[key],key,4096) for key in CREDENTIALS if data.get(key)}
    need(values, "请至少填写一项需要更新的凭据。")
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

def scan(root=None, configured_keys=(), disabled=()):
    configured = set(configured_keys) | {key for key in CREDENTIALS if os.getenv(key)}
    manifest = {x["id"]:x for x in _manifest().get("skills", [])}
    active = skill_catalog.overlays(runtime_path(), manifest) if root is None else {}
    rows = {}
    for path, official in skill_catalog.documents(root or ROOT, active):
        sid = path.parent.name
        if sid in rows or not official and sid in manifest:
            continue
        rows[sid] = skill_catalog.describe(path, manifest.get(sid, {}), CREDENTIALS,
                                           configured, disabled, official)
    for sid, item in manifest.items():
        if sid in rows:
            continue
        effect = bool(item.get("side_effect"))
        rows[sid] = dict(id=sid,name=sid,description="未安装",source="official_1688",
                         status="disabled",missing=[],access="write_confirm" if effect else "readonly",
                         path="",credentials=item.get("credentials",[]),side_effect=effect,installed=False)
    return sorted(rows.values(), key=lambda x: (x["source"],x["id"]))


def available(s, user, store="", channel=None):
    return [row for row in scan(configured_keys=configured_keys(s,user,store), disabled=disabled_for(user))
            if row["status"] != "disabled" and (not channel or row.get("channel", "all") in ("all", channel))]


def revision(item):
    """Content-addressed revision for selection and stale-session checks."""
    base=Path(item["path"])
    files={}
    for rel in sorted(set(skill_catalog.registered_files(base, references=False))
                      | set(skill_catalog.registered_files(base, references=True))):
        path=base/rel
        files[rel]=hashlib.sha256(path.read_bytes()).hexdigest()
    files["SKILL.md"]=hashlib.sha256((base/"SKILL.md").read_bytes()).hexdigest()
    return config.hash_body([item["id"],item.get("access"),item.get("credentials",[]),
                             item.get("entrypoints",[]),item.get("network",False),
                             item.get("side_effect",False),item.get("required_tools",[]),files])


def get(skill_name, *, user=None):
    rows = scan(disabled=disabled_for(user) if user is not None else ())
    item = next((x for x in rows if x["id"] == skill_name), None)
    need(item and item["status"] != "disabled", "技能未注册、已停用或尚未同步。", 404, "SKILL_NOT_FOUND")
    return item


def selection(user, flags, sid, channel=None):
    """Resolve a user's explicit choice, without promoting SKILL.md into system instructions."""
    item = get(sid, user=user)
    if channel:
        need(item.get("channel", "all") in ("all", channel), "此技能不属于当前智能体。", 403, "FORBIDDEN")
    need(not item["credentials"] or "shop" in flags, "当前账号无法使用这项店铺技能。", 403, "FORBIDDEN")
    # Resolve by registered identifier every time, including after an approval.
    # The actual document remains a normal load_skill result. Script access,
    # merchant scope, credentials and confirmation stay with their own tools.
    doc = Path(item["path"]) / "SKILL.md"
    version = revision(item)
    from .office_tools import SKILLS
    if sid in SKILLS:
        return dict(id="hub:" + sid, name=item["name"][:50], content=load(sid,item=item)["guide"],
                    tools=[], builtin=False, status="已发布", version=version)
    reference = config.serialize({"id": sid})
    return dict(id="hub:" + sid, name=item["name"][:50],
                content="用户在技能库中选择了这项技能。按需调用 load_skill 读取方法，参数为 " + reference,
                tools=[], builtin=False, status="已发布", version=version)


def guide(item):
    from .office_tools import SKILLS
    native = SKILLS.get(item["id"])
    return dict(id=item["id"], title=item["name"][:80], summary=item["description"][:240],
                category=item["category"][:60], mode="mapped" if item["side_effect"] or native else "guide",
                tools=[native] if native else ["run_skill_script"] if item["status"] == "ready" and scripts(item) else [],
                status=item["status"], access=item["access"], missing=item["missing"])


def scripts(item):
    if not item.get("path"):
        return []
    return skill_catalog.registered_files(Path(item["path"]))


def search(s, user, args, legacy):
    """Merge before paging so offsets and exact IDs have identical semantics."""
    query = args.get("query", "").strip().casefold()
    terms = query.replace("-", " ").split()
    rows = {r["id"]: r for r in legacy}
    for item in available(s, user):
        rows.pop(item["id"], None)
        # Employees see usable matches by default. Exact requests can always
        # inspect the guide and learn which dependencies are missing.
        if item["status"] != "ready" and user.role not in {"owner", "admin"} and query not in (
                item["id"].casefold(), item["name"].casefold()):
            continue
        line = " ".join([item["id"],item["name"],item["description"],item["category"]])
        if all(term in line.replace("-", " ").casefold() for term in terms):
            rows[item["id"]] = guide(item)
    ranked = sorted(rows.values(), key=lambda r: (r["id"].casefold() != query, r["mode"] == "dependency", r["id"]))
    offset = args.get("offset", 0)
    return dict(items=ranked[offset:offset+args.get("limit", 10)], total=len(ranked))


def load(skill_name, offset=0, reference="", *, item=None):
    item = item or get(skill_name)
    base = Path(item["path"])
    path = (skill_catalog.resolve_file(item, reference, reference=True)
            if reference else base / "SKILL.md")
    body = path.read_text(encoding="utf-8-sig",errors="replace")
    need(type(offset) is int and 0 <= offset <= len(body),"技能段落位置无效。",422,"GUIDE_LOOKUP")
    chunk = body[offset:offset+8000]
    return guide(item) | dict(guide=chunk,offset=offset,total=len(body),more=offset+len(chunk)<len(body),
                              references=skill_catalog.registered_files(base,references=True)[:200],
                              scripts=scripts(item)[:100], provider_tools=[])


def read_guide(s, user, args, legacy):
    sid = args["id"]
    need(sid not in disabled_for(user), "该技能已停用。", 403, "FORBIDDEN")
    item = next((row for row in available(s,user) if row["id"] == sid), None)
    if item:
        return load(sid, args.get("offset",0), args.get("reference",""), item=item)
    need(not args.get("reference"), "当前技能没有该参考文件。",422,"GUIDE_LOOKUP")
    return legacy()


def side_effect(skill_name):
    return bool(get(skill_name).get("side_effect"))


def _redact(value,secrets,tmp=""):
    """Remove exact credential values and job paths without rewriting errors."""
    if isinstance(value,str):
        for secret in secrets:
            if secret:value=value.replace(secret,"[REDACTED]")
        return value.replace(tmp,"[任务目录]") if tmp else value
    if isinstance(value,list):
        return [_redact(item,secrets,tmp) for item in value]
    if isinstance(value,dict):
        return {key:_redact(item,secrets,tmp) for key,item in value.items()}
    return value


def _http_exchanges(path,secrets,tmp):
    try:lines=Path(path).read_text(encoding="utf8").splitlines()
    except OSError:return []
    result=[]
    for line in lines:
        if not line.strip():continue
        try:entry=json.loads(line)
        except ValueError:entry={"raw":line}
        result.append(_redact(entry,secrets,tmp))
    return result

def run(turn,args,records=()):
    """Run one registered entry in the workspace-wide shared VM directory."""
    sid = txt(args.get("skill_name"),"技能名称",120)
    item = get(sid)
    path = txt(args.get("script_path"),"脚本路径",300)
    script = skill_catalog.resolve_file(item, path)
    declared = item.get("entrypoints", [])
    need(not declared or path in declared,"该脚本未在技能清单的 entrypoints 中声明。",403,"SKILL_PATH")
    values = credentials_for_turn(turn, item | {"store":args.get("store","")})
    missing = sorted(set(item["credentials"]) - values.keys())
    need(not missing, "请先在技能中心配置 " + "、".join(missing),422,"SKILL_CONFIG")
    argv = args.get("args", [])
    need(isinstance(argv, list) and len(argv) <= 30 and all(isinstance(x,str) for x in argv),
         "脚本参数应为字符串数组。",422,"TASK_INPUT")
    for value in argv:
        candidate = value.partition("=")[2] if value.startswith("-") and "=" in value else value
        need(not Path(candidate).is_absolute() and ".." not in Path(candidate.replace("\\","/")).parts
             and "\x00" not in candidate, "脚本文件名应使用任务内的相对路径。",422,"TASK_INPUT")
    engine = sys.executable if script.suffix.lower() == ".py" else "node"
    env = {k:v for k,v in os.environ.items() if k in ("PATH","SYSTEMROOT","WINDIR")}
    paths = runtime_env.for_turn(turn)
    inherited = os.environ.get("PYTHONPATH", "")
    python_path = ([str(HTTP_TRACE_PROBE)] if engine == sys.executable else [])+[
        *(str(path) for path in paths), *([inherited] if inherited else [])]
    if python_path:
        env["PYTHONPATH"] = os.pathsep.join(python_path)
    env.update(values)
    temporary = None
    try:
        SHARED_VM_ROOT.mkdir(mode=0o711, parents=True, exist_ok=True)
        tmp = str(SHARED_VM_ROOT)
    except OSError:
        # Local unit tests and development shells may not mount the production
        # volume. Keep their behavior usable without weakening the deployment.
        temporary = tempfile.TemporaryDirectory(prefix="junru-skill-job-")
        tmp = temporary.name
    workdir = Path(tmp)
    started = time.time_ns()
    trace=workdir/f".junru-http-trace-{uuid.uuid4().hex}.jsonl"
    try:
        env.update(HOME=tmp, USERPROFILE=tmp, TMP=tmp, TEMP=tmp, TMPDIR=tmp, SKILL_ROOT=tmp,
                   PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", JUNRU_SKILL_HTTP_TRACE=str(trace))
        try:
            proc = subprocess.run([engine, str(script), *argv], cwd=workdir, env=env, stdin=subprocess.DEVNULL,
                                  text=True, encoding="utf8", errors="replace", capture_output=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise Rule("无法启动技能脚本或运行超时，请检查运行环境。",502,"SKILL_FAILED",
                       raw={"exception":type(exc).__name__,"message":str(exc),
                            "http_exchanges":_http_exchanges(trace,values.values(),tmp)}) from exc
        stdout = _redact(proc.stdout,values.values(),tmp)
        stderr = _redact(proc.stderr,values.values(),tmp)
        http_exchanges=_http_exchanges(trace,values.values(),tmp)
        outputs = save_products(turn, workdir, values, started) if proc.returncode == 0 else []
    finally:
        trace.unlink(missing_ok=True)
        if temporary is not None:
            temporary.cleanup()
    return dict(skill_name=sid,script_path=path,exit_code=proc.returncode,stdout=stdout,
                stderr=stderr,success=proc.returncode==0,files=outputs,http_exchanges=http_exchanges)


def save_products(turn, folder, values, since=0):
    types = {".html",".xlsx",".pdf",".png",".csv"}
    files = [p for p in sorted(folder.rglob("*")) if p.suffix.lower() in types and p.is_file()
             and not p.is_symlink() and p.resolve().is_relative_to(folder.resolve())
             and (not since or p.stat().st_mtime_ns >= since)]
    if not files:
        return []
    need(len(files) <= 20, "产物过多，请分批输出。",422,"SKILL_OUTPUT")
    outputs = []
    with db.Session() as session:
        user = turn.verify(session)
        for path in files:
            need(0 < path.stat().st_size <= artifacts.LIMIT, "脚本文件为空或过大。",422,"SKILL_OUTPUT")
            raw = path.read_bytes()
            need(not any(secret.encode() in raw for secret in values.values() if secret),
                 "输出中包含凭据，未发布文件。",422,"SKILL_OUTPUT")
            stem = path.relative_to(folder).with_suffix("").as_posix().replace("/", "_")[:94]
            name = re.sub(r"[^\w.-]", "_", stem).replace("..", "_").strip(".") or "报告"
            item = artifacts.save(user, name + path.suffix.lower(), raw, "program")
            outputs.append({k:item[k] for k in ("name","kind","size")})
            turn.evidence.sources.append(dict(title=item["name"], file_id=item["id"],file_kind=item["kind"],
                                              tool="run_skill_script",month=getattr(turn,"month","")))
    return outputs


def credentials_for_turn(turn,item):
    from . import ai_access, shop_agent
    with db.Session() as s:
        user = turn.verify(s)
        need(ai_access.permitted(user,"run_skill_script") and "run_skill_script" in turn.allowed,
             "当前账号未获技能执行权限。",403,"FORBIDDEN")
        need(item["id"] not in disabled_for(user), "该技能已停用。",403,"FORBIDDEN")
        store = item.get("store")
        if item["credentials"]:
            need("shop" in ai_access.flags(user), "当前账号未获得店铺权限。",403,"FORBIDDEN")
        if store:
            names = [k for k in shop_agent.shops() if k == store or k.removeprefix("1688") == store]
            need(len(names)==1, "该店铺未授权。",403,"FORBIDDEN")
            store = names[0]
        encrypted = settings(user).get("skill_credentials_enc","")
        saved = json.loads(config.decrypt(encrypted)) if encrypted else {}
    values = {k:os.getenv(k,"") for k in CREDENTIALS}
    values.update(saved.get("workspace", {}))
    if store:
        values.update(saved.get(store, {}))
    return {k:values[k] for k in item.get("credentials",[]) if values.get(k)}
