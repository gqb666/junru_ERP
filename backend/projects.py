"""Personal, encrypted project snapshots. Never point the app at a host checkout."""
from __future__ import annotations

import base64
import difflib
import hashlib
import io
import json
import re
import zipfile
import zlib

from fastapi import APIRouter,Request
from sqlalchemy import select
from sqlalchemy.orm import defer
from cloud.developer_job import valid_path,validate_tree,command,COMMANDS

from . import admin,ai_access,auth,cloud,config,db,task_journal,workspace_files
from .core import Rule,check_version,choice,need,only,trace,txt
from .models import CodeProject,CodeEvent,now,uid

router=APIRouter(prefix="/api/projects")
MISSING="项目不存在或不可见。"
CHANGED="项目已更新，请重新读取文件和版本。"


def require(s,u):
    ai_access.require_flag(u,"developer",admin.effective(s,u)[0])


def project(s,u,key,*,lock=False,light=False):
    require(s,u)
    need(isinstance(key,str) and re.fullmatch("[a-f0-9]{32}",key),MISSING,404)
    q=select(CodeProject).filter_by(id=key,actor_id=u.id,removed=False)
    if lock:q=q.with_for_update()
    if light:q=q.options(defer(CodeProject.original),defer(CodeProject.tree))
    row=s.scalar(q)
    need(row,MISSING,404,"NOT_FOUND")
    workspace_files.resolve(s,u,row.folder)
    return row


def event(s,row,kind,body):
    s.add(CodeEvent(id=uid(),project=row.id,revision=row.version,kind=kind,details=task_journal.seal(body)))


def info(row):
    return dict(id=row.id,name=config.decrypt(row.name_enc),folder=row.folder,updated=row.updated,
                version=row.version,revision=row.revision)


def catalog_root():
    return config.HOME/"developer-catalog"


def catalog(u,ident=""):
    root=catalog_root()
    if not root.is_dir():return
    for path in root.glob("*.seed"):
        if (not re.fullmatch("[a-f0-9]{32}",path.stem) or path.is_symlink()
            or ident and ident!=path.stem):continue
        data=task_journal.unseal(json.loads(path.read_text(encoding="utf8")))
        if u.id in data["members"]:yield path.stem,data


def new(s,u,d):
    require(s,u)
    only(d,("name","source","folder"))
    folder=workspace_files.resolve(s,u,d.get("folder",""))
    name=workspace_files.title(txt(d.get("name"),"项目名称",58))
    source=txt(d.get("source"),"源仓库",48,False)
    tree={}
    revision=""
    if source:
        snapshot=next((item for key,item in catalog(u,source)),None)
        need(snapshot,"未分配此仓库。",403,"FORBIDDEN")
        tree=snapshot["files"]
        revision=snapshot["revision"]
        validate_tree(tree)
    sealed=task_journal.seal(tree)
    row=CodeProject(id=uid(),actor_id=u.id,folder=folder.id if folder.parent_id else "",
                    name_enc=config.encrypt(name),source=source,revision=revision,original=sealed,tree=sealed)
    s.add(row)
    s.flush()
    trace(s,u,"创建个人开发副本",row.id)
    return info(row)


def digest(text):
    return hashlib.sha256(text.encode("utf8")).hexdigest()[:20]


def listing(files,base):
    return [dict(path=k,size=len(files[k].encode()),digest=digest(files[k]),
                 state="new" if k not in base else "modified" if files[k]!=base[k] else "clean")
            for k in sorted(files)]


def changes(files,base):
    for path in sorted(set(files)|set(base)):
        if files.get(path)==base.get(path):continue
        before="a/"+path if path in base else "/dev/null"
        after="b/"+path if path in files else "/dev/null"
        yield "diff --git a/"+path+" b/"+path+"\n"
        if path not in base:yield "new file mode 100644\n"
        if path not in files:yield "deleted file mode 100644\n"
        for line in difflib.unified_diff(base.get(path,"").splitlines(True),files.get(path,"").splitlines(True),before,after):
            yield line
            if not line.endswith("\n"):yield "\n\\ No newline at end of file\n"


def current(row,version):
    need(type(version) is int and row.version==version,CHANGED,409,"TASK_INPUT")


def read(row,op,path="",term="",offset=0):
    files=task_journal.unseal(row.tree)
    need(type(offset) is int and offset>=0,"请核对读取位置。",422,"TASK_INPUT")
    result=dict(version=row.version)
    need(isinstance(path,str) and isinstance(term,str),"请核对文件名和搜索内容。")
    if op in ("read","search"):
        need(not path or valid_path(path) and path in files,"没有这个文件，请重新列出文件。",422,"TASK_INPUT")
    if op=="list":
        items=listing(files,task_journal.unseal(row.original))
        return result|dict(items=items[offset:offset+100],total=len(items),summary=f"{len(items)} 个项目文件")
    if op=="search":
        term=txt(term,"要查找的内容",180).casefold()
        matches=[]
        count=0
        for name in sorted([path] if path else files):
            for n,line in enumerate(files[name].splitlines(),1):
                pos=line.casefold().find(term)
                if pos<0:continue
                if offset<=count<offset+40:matches.append(dict(path=name,line=n,text=line[max(0,pos-80):pos+200]))
                count+=1
        return result|dict(matches=matches,total=count,summary=f"匹配 {count} 处")
    if op=="diff":
        text="".join(changes(files,task_journal.unseal(row.original)))
        label=f"变更 {len(text)} 字"
    else:
        need(op=="read" and path in files,"请选择文件。",422,"TASK_INPUT")
        text=files[path]
        label=path
        result["digest"]=digest(text)
    return result|dict(text=text[offset:offset+18000],characters=len(text),offset=offset,more=offset+18000<len(text),summary=label)


def edit(s,u,row,updates):
    files=task_journal.unseal(row.tree)
    old=files.copy()
    touched=[]
    for change in updates:
        key=change["path"]
        mode=change["op"]
        need(valid_path(key) and key not in touched,"请使用项目内有效的相对路径，每个文件只改一次。",422,"TASK_INPUT")
        touched.append(key)
        if mode=="create":
            need(key not in files and "content" in change,"文件已存在或缺少新文件正文。",422,"TASK_INPUT")
        else:
            need(key in files and change.get("digest")==digest(files[key]),CHANGED,409,"TASK_INPUT")
        if mode=="delete":
            del files[key]
        elif mode=="replace":
            before=change.get("before","")
            need(before and files[key].count(before)==1 and "content" in change,
                 "待替换文本须在文件中唯一出现，请读取最新内容。",422,"TASK_INPUT")
            files[key]=files[key].replace(before,change["content"])
        else:
            need(mode in ("create","write") and "content" in change,"请提供文件内容。",422,"TASK_INPUT")
            files[key]=change["content"]
    try:validate_tree(files)
    except ValueError:raise Rule("文件名冲突、格式不支持或超过项目容量。",422,"TASK_INPUT") from None
    need(files!=old,"文件没有变化。",422,"TASK_INPUT")
    row.tree=task_journal.seal(files)
    row.version+=1
    row.updated=now()
    summary=f"已更新 {len(touched)} 个文件"
    event(s,row,"edit",dict(paths=touched,summary=summary))
    trace(s,u,"更新开发副本",row.id,summary)
    return dict(version=row.version,summary=summary,files=[
        dict(path=key,digest=digest(files[key]) if key in files else "",deleted=key not in files) for key in touched])


def archive(row):
    files=task_journal.unseal(row.tree)
    need(files,"项目中还没有文件。",422,"TASK_INPUT")
    stream=io.BytesIO()
    with zipfile.ZipFile(stream,"w",compression=zipfile.ZIP_DEFLATED) as output:
        for name,text in sorted(files.items()):output.writestr(name,text.encode("utf8"))
    return stream.getvalue()


def launch(row,text,stdin=None):
    files=task_journal.unseal(row.tree)
    try:argv=command(text,files)
    except ValueError:raise Rule("命令无法解析，请检查引号和命令内容后重试。",422,"TASK_INPUT") from None
    job=dict(files=files,command=text)
    if argv[0]=="git":job["base"]=task_journal.unseal(row.original)
    if stdin is not None:
        job["input"]=stdin
    raw=config.serialize(job).encode("utf8")
    need(len(raw)<24*1024*1024,"请仅选择本次脚本需要的表和列。",422,"TASK_INPUT")
    compressed=zlib.compress(raw,3)
    payload=base64.b64encode(compressed).decode("ascii")
    result=cloud.request(dict(action="project",payload=payload))
    code=result.get("exit_code")
    need(type(code) is int and isinstance(result.get("output"),str) and result.get("network") is False,
         "未取得开发环境的退出状态。",502,"JOB_FAILED")
    output=re.sub(r"\x1b\[[\d;]*[A-Za-z]","",result["output"])
    testing=argv[:3] in (["python","-m","unittest"],["python","-m","pytest"]) or argv[:2]==["node","--test"]
    zero=testing and bool(re.search(r"\bRan 0 tests?\b|\bno tests ran\b|^# tests 0\b",output,re.M))
    result=dict(summary=("未发现测试用例" if zero else f"退出码 {code}")+" · "+text[:65],
                output=output[:60000],exit_code=code,command=text,
                # Keep the receipt field used by the graph's delivery checks
                # while allowing arbitrary shell commands.  A non-test
                # command is considered passed when its process exits zero.
                passed=code==0 and not zero,test=testing,version=row.version)
    if zero:result["test_observation"]="没有发现测试用例"
    return result


def terminal(user,key,version,text,stdin=None):
    # Never hold SQL locks across command execution. Verify again before
    # publishing output, including when a project has advanced while testing.
    with db.Session() as s:
        u=user(s)
        row=project(s,u,key)
        current(row,version)
        s.expunge(row)
    data=launch(row,text,stdin)
    with task_journal.transaction() as s:
        u=user(s)
        current(project(s,u,key,lock=True,light=True),version)
        # A project can outlive a table or merchant grant. Keep business output
        # in the authorized turn only, never in the project's shared command log.
        public=data if stdin is None else dict(data,output="业务数据已处理，结果请在原对话中查看。")
        event(s,row,"command",public)
        trace(s,u,"执行隔离开发命令",row.id,"退出码 "+str(data["exit_code"]))
    return data


@router.get("")
def projects(req:Request):
    with db.Session() as s:
        u=auth.current(req,s)
        require(s,u)
        rows=s.scalars(select(CodeProject).filter_by(actor_id=u.id,removed=False)
            .options(defer(CodeProject.tree),defer(CodeProject.original)).order_by(CodeProject.updated.desc()))
        return dict(items=[info(r) for r in rows],commands=COMMANDS,
                    sources=[dict(id=k,name=d["name"],revision=d["revision"],files=len(d["files"])) for k,d in catalog(u)])


@router.post("")
def create(req:Request,d:dict):
    with db.write() as (s,_):return new(s,auth.current(req,s),d)


@router.get("/{key}")
def detail(key:str,req:Request):
    with db.Session() as s:
        row=project(s,auth.current(req,s),key)
        files=task_journal.unseal(row.tree)
        base=task_journal.unseal(row.original)
        logs=s.scalars(select(CodeEvent).filter_by(project=row.id).order_by(CodeEvent.created_at.desc(),CodeEvent.id.desc()).limit(12))
        return info(row)|dict(files=listing(files,base),deleted=sorted(base.keys()-files.keys()),
            activity=[dict(id=i.id,kind=i.kind,at=i.created_at,revision=i.revision,**task_journal.unseal(i.details)) for i in logs])


@router.post("/{key}/read")
def inspect(key:str,req:Request,d:dict):
    only(d,("op","path","term","offset","version"))
    with db.Session() as s:
        row=project(s,auth.current(req,s),key)
        check_version(row,d.get("version"))
        return read(row,d.get("op"),d.get("path",""),d.get("term",""),d.get("offset",0))


@router.post("/{key}/command")
def run(key:str,req:Request,d:dict):
    only(d,("command","version"))
    return terminal(lambda s:auth.current(req,s),key,d.get("version"),txt(d.get("command"),"项目命令",512))


@router.post("/{key}/manage")
def manage(key:str,req:Request,d:dict):
    only(d,("action","version","folder"))
    with db.write() as (s,_):
        u=auth.current(req,s)
        row=project(s,u,key,lock=True)
        check_version(row,d.get("version"))
        action=choice(d.get("action"),("move","remove"),"操作")
        if action=="remove":
            row.removed=True
            row.original=row.tree={}
            row.name_enc=""
            for e in s.scalars(select(CodeEvent).filter_by(project=key)):e.details={}
            trace(s,u,"移除个人开发副本",row.id)
        else:
            node=workspace_files.resolve(s,u,d.get("folder",""))
            row.folder=node.id if node.parent_id else ""
            trace(s,u,"移动个人开发副本",row.id)
        row.version+=1
        row.updated=now()
        return dict(id=key,version=row.version)


@router.get("/{key}/download")
def download(key:str,version:int,req:Request):
    from .work_api import attachment
    with db.Session.begin() as s:
        u=auth.current(req,s)
        row=project(s,u,key)
        check_version(row,version)
        trace(s,u,"下载个人开发副本",row.id)
        return attachment(archive(row),config.decrypt(row.name_enc)+".zip","application/zip")
