"""Project shell transport and export verification. No host commands."""
import base64
import json
import inspect
import re
import shlex
import zlib

from cloud.developer_job import valid_path
from . import ai_access,artifacts,cloud,config,db,projects,runtime_env,task_journal,upload_validation
from .core import Rule,need,trace


def capability(tool):
    return tool("project_shell","在君如协同独立执行虚拟机运行 POSIX Shell。每个成员、项目和会话有隔离的持久工作目录，"
        "脚本、生成文件和已安装依赖可在后续对话继续使用。network=true 可通过代理访问公网 HTTP/HTTPS，"
        "可自行选择网站、API 和下载地址，无需用户预先提供域名。可用 Python urllib.request。"
        "独立 pip install 包名 或 包名==版本 安装到当前成员本工作区的共享 Python 环境，"
        "项目 Shell 与技能脚本（run_skill_script）共用，后续对话也可复用。"
        "请将环境检查、计算和产物生成尽量合并到一次脚本；成功后直接使用输出交付，"
        "不要重复执行相同目的的探查命令，除非上一次明确失败、缺少文件或结果不足。"
        "用户要求 Word、PPT、PDF 或 ZIP 时，必须在共享 VM 中编写并运行生成脚本，"
        "必要时先用 requirements.txt 安装 python-docx、python-pptx、reportlab 等依赖，"
        "并在 outputs 中明确填写最终文件名。命令成功且文件回读校验通过后才算完成，不能只返回代码或口头说明。"
        "普通 python 文件.py 缺少已知包会自动补装。"
        "导入的个人技能可用 skill_id 临时挂载到 skill/，如 python skill/scripts/main.py。"
        "outputs 只填写要交付的相对文件路径。命令可以自由组合 pip、npm、curl、脚本和文件生成，"
        "可同时使用联网与 source 传入的本轮工具结果或业务表数据。"
        "处理本轮工具结果时使用 source=results；处理已有业务表时使用 source=current 或 source=inputs，并在 tables 中填写完整表名，columns 只填写实际列名。"
        "不要把表名写进脚本或凭空猜测。系统原样回传退出码与全部输出，由模型判断每一步是否成功。",dict(
            skill_id=dict(type="string",minLength=1,maxLength=48),
            skill_version=dict(type="integer",minimum=1),
             command=dict(type="string",minLength=1,maxLength=120000),
            network=dict(type="boolean",description="联网时设为 true（完全访问模式下默认开启）。"),
            source=dict(type="string",enum=["results","current","previous","documents","inputs","ledger"]),
            tables=dict(type="array",minItems=1,uniqueItems=True,items=dict(type="string",maxLength=31),
                        description="从本轮可用表清单中选择完整表名"),
            columns=dict(type="array",minItems=1,uniqueItems=True,items=dict(type="string",maxLength=100),
                         description="只选择所选表实际存在的列"),
            primary_table=dict(type="string",maxLength=31,
                               description="用户最关心的结果表完整表名，用于交付时定位主表"),
            outputs=dict(type="array",maxItems=10,uniqueItems=True,items=dict(type="string",maxLength=240))),["command"])


def packages(command):
    matches=list(re.finditer(r"(?:python3?\s+-m\s+pip|pip3?)\s+install\b",command,re.I))
    if not matches:return []
    deps=[]
    for match in matches:
        tail=command[match.end():]
        tail=re.split(r"&&|[;|]",tail,1)[0]
        try:values=shlex.split(tail)
        except ValueError:return []
        for value in values:
            if re.match(r"^\d?[<>]",value):break
            if value.startswith("-"):break
            if not re.fullmatch(r"[a-zA-Z0-9][\w.-]{0,99}(?:==[\w.+-]{1,80})?",value,re.ASCII):return []
            deps.append(value)
    return list(dict.fromkeys(deps))[:30]


def strip_install_commands(command):
    """Replace pip install clauses after the shared installer has run."""
    start=re.match(r"\s*(?:python3?\s+-m\s+pip|pip3?)\s+install\b",command,re.I)
    if start:
        tail=command[start.end():]
        separator=re.search(r"&&|[;|]",tail)
        if separator:
            return "true"+separator.group()+tail[separator.end():]
        return "true"
    pattern=re.compile(r"(?:python3?\s+-m\s+pip|pip3?)\s+install\b[^;&|]*(?P<sep>&&|[;|]|$)",re.I)
    return pattern.sub(lambda match:"true"+match.group("sep"),command)


def resolve_skill(turn, args):
    if not args.get("skill_id"):
        return args
    from . import personal_install, skill_hub
    with db.Session() as s:
        user = turn.verify(s)
        ai_access.require_flag(user, "library")
        try:
            doc, _ = personal_install.selected(s, user, turn, args["skill_id"])
        except Rule as error:
            if error.status != 403:
                raise
            # A hub skill is not a personal asset document. Give the model a
            # recoverable tool error instead of aborting the whole turn with a
            # generic FORBIDDEN when it tries to mount one.
            try:
                listed = skill_hub.get(args["skill_id"], user=user)
            except Rule:
                listed = None
            if listed:
                raise Rule("project_shell 的 skill_id 仅用于已导入的个人技能；官方或技能库技能请直接使用 run_skill_script，"
                           "它会在当前共享 Python 环境中运行。", 422, "TASK_INPUT") from None
            raise
        need(args.get("skill_version", doc.version) == doc.version,
             "技能版本已更改，请重新核对文件。", 409, "STALE_VERSION")
        return dict(args, skill_version=doc.version)


def skill_files(session, user, turn, args, files):
    skill_id = args.get("skill_id") or ""
    auto_mounted = False
    if not skill_id and getattr(turn, "skill_id", ""):
        # Auto-mount the selected personal skill's packaged scripts/assets into
        # skill/ when the project does not already have a skill/ directory.
        if not any(k.split("/")[0] == "skill" for k in files):
            skill_id = turn.skill_id
            auto_mounted = True
    if not skill_id:
        return {}
    from . import personal_install, skill_packages
    ai_access.require_flag(user, "library")
    try:
        doc, data = personal_install.selected(session, user, turn, skill_id)
    except Rule:
        if auto_mounted:
            return {}
        raise
    if not auto_mounted:
        need(args.get("skill_version") == doc.version, "技能版本已更改。", 409, "STALE_VERSION")
        need(not any(k.split("/")[0] == "skill" for k in files), "项目中已有 skill 目录，请先更换目录名。")
    values = skill_packages.resources(doc.actor_id, (doc.result or {}).get("package", ""))
    if auto_mounted and not values:
        return {}
    values["SKILL.md"] = data["content"].encode("utf8")
    return {path: base64.b64encode(body).decode("ascii") for path, body in values.items()
            if valid_path(path)}


def run(turn,args,records):
    from . import developer,agent_tasks,agent_data,programs
    command=args["command"].strip()
    need(command and "\0" not in command,"请提供有效命令。",422,"TASK_INPUT")
    full=getattr(turn,"full_access",False)
    deps=packages(command)
    outputs=args.get("outputs",[])
    online=True if full and "network" not in args else args.get("network",False)
    source=args.get("source") or ("current" if args.get("tables") or args.get("columns") else None)
    need(source not in {"ledger","results","current","previous","documents","inputs"} or turn is not None,
         "业务输入必须来自当前已授权会话。",422,"TASK_INPUT")
    need(all(valid_path(p) for p in outputs),"输出文件须在项目内。",422,"TASK_INPUT")
    with task_journal.transaction() as s:
        u=turn.verify(s)
        ai_access.require_flag(u,"shell")
        row=developer.workspace_project(s,u,turn,create=True)
        developer.bind(turn,row)
        files=task_journal.unseal(row.tree)
        resources = skill_files(s, u, turn, args, files)
        env=runtime_env.environment_key(u.id,turn.directory_id or "")
        workspace=runtime_env.workspace_key(u.id,turn.directory_id or "",row.id,turn.thread)
    job=dict(command=strip_install_commands(command) if deps else command,files=files,environment=env,workspace=workspace,
             packages=deps,network=online,
             outputs=outputs,repair=True)
    if resources:
        job["skill_files"] = resources
    if source:
        job["input"]=agent_tasks.results(records,queries_only=True) if source=="results" else agent_data.resolve(turn,args,records)
    body=config.serialize(job).encode()
    need(len(body)<24*1024**2,"请先筛选命令输入。",422,"TASK_INPUT")
    on_chunk=getattr(turn,"_tool_output_cb",None)
    wire=dict(action="shell",payload=base64.b64encode(zlib.compress(body,3)).decode("ascii"))
    request_fn=cloud.request
    try:
        supports_callback="on_chunk" in inspect.signature(request_fn).parameters
    except (TypeError,ValueError):
        supports_callback=False
    try:result=request_fn(wire,on_chunk=on_chunk) if on_chunk is not None and supports_callback else request_fn(wire)
    except Rule as e:
        if e.code=="CLOUD_UNAVAILABLE":turn.unknown_effect=True
        raise
    code=result.get("exit_code")
    output=result.get("output")
    if not (type(code) is int and type(output) is str and type(result.get("network")) is bool and result["network"]==online):
        raise Rule("未收到可核验的命令结果。原始回执见 raw。",502,"JOB_FAILED",raw=result)
    test=bool(re.fullmatch(r"(?:python3? -m (?:unittest|pytest)|node --test|pytest)(?: [\w./ -]+)?",command))
    zero=test and bool(re.search(r"\bRan 0 tests?\b|\bno tests ran\b|^# tests 0\b",output,re.M))
    # A shell pipeline can hide pip's failure behind a successful `tail` or
    # similar final process. Treat explicit read-only installation errors as
    # failed even when the process exit code is zero.
    received=result.get("files",[])
    expected=[p.split("/")[-1] for p in outputs]
    # The worker can discover a newly-created office/report artifact when the
    # model omitted ``outputs``. In that case the returned files themselves
    # are the completion evidence. Explicit outputs retain exact matching.
    complete=(True if not expected else
              sorted(i["name"] for i in received)==sorted(expected))
    title=f"已收到 Shell 回执 · 退出码 {code}"
    installed=result.get("installed",[])
    if installed:title+=" · 已安装 "+ "、".join(installed)
    data=dict(command=command,summary=title,exit_code=code,test=test,version=turn.project_version,
               installed=installed,versions=result.get("versions",{}),metrics=result.get("metrics",{}),network=online,output=output,files=[],
              expected_outputs=expected,returned_outputs=[i["name"] for i in received])
    if zero:data["test_observation"]="没有发现测试用例"
    if not complete:data["missing_outputs"]=[name for name in expected if name not in {i["name"] for i in received}]
    verified=[]
    # Validate file integrity before registration. The exit code and raw
    # output remain visible to the model, which decides whether the task met
    # the user's objective.
    if received:
        for item in received:
            suffix=item["name"].rsplit(".",1)[-1].lower() if "." in item["name"] else ""
            if suffix in ("pptx","docx"):
                from . import office_files
                filename=artifacts.filename(item["name"],generated=True)
                raw=base64.b64decode(item["body"],validate=True)
                office_files.contents(raw,suffix,generated=True)
            elif suffix=="pdf":
                filename=artifacts.filename(item["name"],generated=True)
                raw=base64.b64decode(item["body"],validate=True)
                need(raw.startswith(b"%PDF-"),"PDF 文件格式无效。",422,"OUTPUT_INVALID")
            elif suffix=="zip":
                from io import BytesIO
                from zipfile import ZipFile
                filename=artifacts.filename(item["name"],generated=True)
                raw=base64.b64decode(item["body"],validate=True)
                with ZipFile(BytesIO(raw)) as archive:need(bool(archive.namelist()) and not archive.testzip(),"压缩包无效。",422,"OUTPUT_INVALID")
            elif item["name"].lower().endswith(".xlsx"):
                filename=artifacts.filename(item["name"],generated=True)
                raw=base64.b64decode(item["body"],validate=True)
                upload_validation.spreadsheet(raw)
            else:filename,raw,_=programs.decode(item,turn,args)
            verified.append((filename,raw))
    with task_journal.transaction() as s:
        u=turn.verify(s)
        ai_access.require_flag(u,"shell")
        row=projects.project(s,u,turn.project_id,lock=True,light=True)
        projects.current(row,turn.project_version)
        if args.get("skill_id"):
            from . import personal_install
            ai_access.require_flag(u, "library")
            doc, _ = personal_install.selected(s, u, turn, args["skill_id"])
            need(args.get("skill_version") == doc.version, "技能版本已更改。", 409, "STALE_VERSION")
        existing={(source.get("title"),source.get("file_kind")):source
                  for source in turn.evidence.sources if source.get("file_id")}
        for name,raw in verified:
            kind=name.rsplit(".",1)[-1].lower()
            if (name,kind) in existing:
                # A repeated Shell call often re-discovers the same workbook
                # or chart. Keep the first verified artifact in this turn and
                # avoid producing duplicate download cards.
                continue
            item=artifacts.save(u,name,raw,"project",directory=row.folder)
            source=dict(title=name,file_id=item["id"],file_kind=item["kind"],tool=developer.SHELL,month=turn.month)
            turn.evidence.sources.append(source)
            existing[(name,kind)]=source
            data["files"].append(dict(name=name,kind=item["kind"],size=item["size"]))
        projects.event(s,row,"command",data|dict(command="Shell · "+title,output="在原会话中查看执行明细。"))
        trace(s,u,"执行项目 Shell",row.id,title)
    return data


def _run_shared(code, data, actor_id="", thread_id="", directory_id="", project_id="inline"):
    from . import runtime_env
    body = dict(
        command="python3 .junru_inline.py",
        files={".junru_inline.py": "import json,sys\ndata=json.load(sys.stdin)\n" + code},
        # Inline calculations use the immutable shared dependency layer.  Their
        # files and caches remain isolated by the workspace key below.
        environment=runtime_env.environment_key(),
        workspace=runtime_env.workspace_key(actor_id, directory_id, project_id, thread_id or "inline"),
        network=False,
        input=data,
        outputs=[],
        repair=True,
    )
    encoded = base64.b64encode(zlib.compress(config.serialize(body).encode("utf8"), 3)).decode("ascii")
    result = cloud.request(dict(action="shell", payload=encoded))
    code_value = result.get("exit_code")
    output = result.get("output", "")
    need(type(code_value) is int and isinstance(output, str),
         "未收到可核验的共享虚拟机回执。", 502, "JOB_FAILED")
    return dict(stdout=output, output=output, engine="shared-vm", exit_code=code_value,
                success=code_value == 0, installed=result.get("installed", []),
                 files=result.get("files", []), metrics=result.get("metrics", {}))


def run_inline(turn, code, data):
    """Run model-authored Python in the shared execution VM.

    This is the common path for execute_script and program file generation.
    It deliberately uses the same persistent environment as project_shell so
    installed packages and generated scripts are reusable across calls.
    """
    from . import ai_access
    need(isinstance(code, str) and 1 <= len(code) <= 120000,
         "脚本内容过长或为空。", 422, "TASK_INPUT")
    with db.Session() as s:
        user = turn.verify(s)
        need(ai_access.permitted(user, "run_python"), "计算权限已变化。", 403)
    return _run_shared(code, data, getattr(user, "id", ""), getattr(turn, "thread", ""),
                       getattr(turn, "directory_id", ""), getattr(turn, "project_id", "inline"))


def run_actor(user, code, data):
    """Compatibility API path that also uses the shared VM in production."""
    from . import ai_access
    need(ai_access.permitted(user, "run_python"), "计算权限已变化。", 403)
    return _run_shared(code, data, getattr(user, "id", ""), "actor", "", "inline")


def require_inline_success(result):
    if result.get("success") is True:
        return result
    code_value = result.get("exit_code")
    out = (result.get("output") or result.get("stdout") or "").strip()
    tail = out[-1500:] if len(out) > 1500 else out
    detail = f"共享虚拟机脚本执行失败（退出码 {code_value}）"
    if tail:
        detail += f"：\n{tail}"
    else:
        detail += "，请读取退出码和输出后修复并重跑。"
    raise Rule(detail, 422, "JOB_FAILED")
