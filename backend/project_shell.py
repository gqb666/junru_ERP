"""Project shell transport and export verification. No host commands."""
import base64
import re
import shlex
import zlib
from urllib.parse import urlsplit

from cloud.developer_job import valid_path
from cloud.https_relay import DOCS,HOST
from . import ai_access,artifacts,cloud,config,db,projects,task_journal,upload_validation
from .core import Rule,need,trace


def capability(tool):
    return tool("project_shell","在本人项目的隔离环境运行 POSIX Shell。网络模式可读官方文档和用户本轮指定的 HTTPS 主机。"
        "独立 pip install 包名 或 包名==版本 持久安装。普通 python 文件.py 缺少已知包会自动补装。"
        "outputs 只填写要交付的相对文件路径。传业务输入时禁止联网。",dict(
            command=dict(type="string",minLength=1,maxLength=8192),
            network=dict(type="boolean",description="需要访问授权的公网 HTTPS 站点时才开启"),
            source=dict(type="string",enum=["results","current","previous","documents","inputs","ledger"]),
            outputs=dict(type="array",maxItems=10,uniqueItems=True,items=dict(type="string",maxLength=240))),["command"])


def packages(command):
    if not re.match(r"^(?:python3?\s+-m\s+)?pip3?\s+install\b",command):return []
    try:values=shlex.split(command)
    except ValueError:raise Rule("请检查安装命令。",422,"TASK_INPUT") from None
    deps=values[values.index("install")+1:]
    need(deps and len(deps)<=30 and all(re.fullmatch(r"[a-zA-Z0-9][\w.-]{0,99}(?:==[\w.+-]{1,80})?",v,re.ASCII) for v in deps),
         "请单独运行 pip install 包名，可指定 ==版本。",422,"TASK_INPUT")
    return deps


def hosts(text):
    names=set(DOCS)
    for link in re.findall(r'https://[A-Za-z0-9.-]+(?=[/:\s?#，。]|$)',text):
        name=urlsplit(link).hostname
        if name and HOST.fullmatch(name):names.add(name)
    return sorted(names)


def run(turn,args,records):
    from . import developer,agent_tasks,agent_data,programs
    command=args["command"].strip()
    need(command and "\0" not in command,"请提供有效命令。",422,"TASK_INPUT")
    deps=packages(command)
    outputs=args.get("outputs",[])
    online=args.get("network",False)
    source=args.get("source")
    need(all(valid_path(p) for p in outputs),"输出文件须在项目内。",422,"TASK_INPUT")
    need(not (source and (deps or online)) and not (deps and outputs),"请分开安装、联网和业务数据计算。",422,"TASK_INPUT")
    with task_journal.transaction() as s:
        u=turn.verify(s)
        ai_access.require_flag(u,"shell")
        row=developer.workspace_project(s,u,turn,create=True)
        developer.bind(turn,row)
        files=task_journal.unseal(row.tree)
        env=config.sign("shell-env",config.serialize([u.id,row.id]))
    job=dict(command=command,files=files,environment=env,packages=deps,hosts=hosts(turn.text) if online else [],
             outputs=outputs,repair=not online)
    if source:
        job["input"]=agent_tasks.results(records,queries_only=True) if source=="results" else agent_data.resolve(turn,args,records)
    body=config.serialize(job).encode()
    need(len(body)<24*1024**2,"请先筛选命令输入。",422,"TASK_INPUT")
    try:result=cloud.request(dict(action="shell",payload=base64.b64encode(zlib.compress(body,3)).decode("ascii")))
    except Rule as e:
        if e.code=="CLOUD_UNAVAILABLE":turn.unknown_effect=True
        raise
    code=result.get("exit_code")
    output=result.get("output")
    need(type(code) is int and type(output) is str and type(result.get("network")) is bool and result["network"]==online,
         "未收到可核验的命令结果。",502,"JOB_FAILED")
    test=bool(re.fullmatch(r"(?:python3? -m (?:unittest|pytest)|node --test|pytest)(?: [\w./ -]+)?",command))
    zero=test and bool(re.search(r"\bRan 0 tests?\b|\bno tests ran\b|^# tests 0\b",output,re.M))
    received=result.get("files",[])
    complete=sorted(i["name"] for i in received)==sorted(p.split("/")[-1] for p in outputs)
    passed=code==0 and complete and not zero
    title="未发现测试用例" if zero else "缺少输出文件" if not complete and not code else f"退出码 {code}"
    installed=result.get("installed",[])
    if installed:title+=" · 已安装 "+ "、".join(installed)
    data=dict(command=command,summary=title,exit_code=code,passed=passed,test=test,version=turn.project_version,
              installed=installed,versions=result.get("versions",{}),network=online,output=output[:16000],files=[])
    if not passed:data["next"]="核对退出码、输出和依赖版本，修正后只重跑未完成的部分。"
    verified=[]
    if passed:
        for item in received:
            if item["name"].lower().endswith(".xlsx"):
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
        for name,raw in verified:
            item=artifacts.save(u,name,raw,"project",directory=row.folder)
            turn.evidence.sources.append(dict(title=name,file_id=item["id"],file_kind=item["kind"],tool=developer.SHELL,month=turn.month))
            data["files"].append(dict(name=name,kind=item["kind"],size=item["size"]))
        projects.event(s,row,"command",data|dict(command="Shell · "+title,output="在原会话中查看执行明细。"))
        trace(s,u,"执行项目 Shell",row.id,title)
    return data
