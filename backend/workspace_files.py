"""Employee-owned logical paths; only server-issued names touch the filesystem."""
import os
import re
import tempfile
import unicodedata
from contextlib import contextmanager
from contextvars import ContextVar

from fastapi import APIRouter,Request
from sqlalchemy import select

from . import ai_access,artifacts,auth,config,db
from .core import Rule,check_version,need,only,trace,txt
from .models import CodeProject,PersonalFolder,User,Workflow,uid

router=APIRouter(prefix="/api/work")
ACTIVE=ContextVar("personal_work_folder",default="")


@contextmanager
def selected(folder):
    token=ACTIVE.set(folder or "")
    try:yield
    finally:ACTIVE.reset(token)


def root_key(actor):
    return config.sign("workspace-root",actor)[:32]


def storage(actor,ident):
    # A folder may only use an opaque numeric/hex storage key. Moving a folder
    # changes its parent assignment, never a user-controlled filesystem path.
    need(isinstance(ident,str) and re.fullmatch("[a-f0-9]{32}",ident),"目录编号无效。")
    home=config.HOME/"workspaces"/root_key(actor)
    return home if ident==root_key(actor) else home/"nodes"/ident


def provision(connection,actor):
    key=root_key(actor)
    storage(actor,key).mkdir(mode=0o700,parents=True,exist_ok=True)
    connection.execute(PersonalFolder.__table__.insert().values(
        id=key,actor_id=actor,parent_id="",name_enc=config.encrypt("我的工作目录"),name_tag="root"))


def backfill(s):
    # A fresh database may be upgraded from an earlier build or restored
    # without its empty directory skeleton.
    s.flush()
    roots=set(s.scalars(select(PersonalFolder.actor_id).where(PersonalFolder.parent_id=="")))
    for actor in s.scalars(select(User.id)):
        if actor not in roots:provision(s.connection(),actor)
    for actor,key in s.execute(select(PersonalFolder.actor_id,PersonalFolder.id).where(PersonalFolder.removed.is_(False))):
        storage(actor,key).mkdir(mode=0o700,parents=True,exist_ok=True)


def resolve(s,u,key="",*,child=False):
    need(isinstance(key,str) and (not key or re.fullmatch("[a-f0-9]{32}",key)),"目录不存在或已不可用。",404)
    folder=s.get(PersonalFolder,key or root_key(u.id))
    need(folder and folder.actor_id==u.id and not folder.removed,"目录不存在或已不可用。",404,"NOT_FOUND")
    if child:need(folder.parent_id,"个人根目录由系统管理。",403,"FORBIDDEN")
    return folder


def current(u,key=None):
    target=ACTIVE.get() if key is None else key
    if target=="":return ""
    with db.Session() as s:
        node=resolve(s,u,target)
        return node.id if node.parent_id else ""


def title(text):
    value=unicodedata.normalize("NFC",txt(text,"目录名称",90))
    need(value not in (".","..") and not value.endswith(".") and not re.search(r'[/\\:*?"<>|\x00-\x1f\x7f]',value),
         "请使用有效的目录名称，不能包含路径或特殊字符。")
    return value


def info(node):
    return dict(id=node.id,parent=node.parent_id,name=config.decrypt(node.name_enc),
                version=node.version,created=node.created_at)


def snapshot(s,u):
    nodes=list(s.scalars(select(PersonalFolder).filter_by(actor_id=u.id,removed=False)
                         .order_by(PersonalFolder.created_at,PersonalFolder.id)))
    return dict(root=root_key(u.id),folders=[info(n) for n in nodes])


def change(s,u,d):
    only(d,("action","name","id","parent","version"))
    action=d.get("action")
    need(action in ("create","rename","move","remove"),"无效目录操作。")
    if action=="create":
        parent=resolve(s,u,d.get("parent",""))
        node=PersonalFolder(id=uid(),actor_id=u.id)
        name=title(d.get("name"))
    else:
        node=resolve(s,u,d.get("id"),child=True)
        check_version(node,d.get("version"))
        node.version+=1
        if action=="remove":
            need(not s.scalar(select(PersonalFolder.id).filter_by(actor_id=u.id,parent_id=node.id,removed=False)),
                 "请先移出子目录。",409)
            need(not s.scalar(select(CodeProject.id).filter_by(actor_id=u.id,folder=node.id,removed=False)),
                 "请先移出目录中的开发项目。",409)
            need(not s.scalar(select(Workflow.id).filter_by(actor_id=u.id,folder=node.id,removed=False)),
                 "工作流正在使用这个目录，请先更换工作流的工作区。",409)
            # Include files hidden by a previous role. Never silently orphan them.
            with artifacts.LOCK:
                base=config.HOME/"artifacts"/config.sign("file-home",u.id)
                if ai_access.configured(u,"files"):base=artifacts.home(u)
                for p in base.glob("*.meta"):
                    meta=artifacts.metadata(base,p.stem)
                    need(meta.get("folder")!=node.id,"目录中仍有文件，请先移出。",409)
                node.removed=True
                node.name_enc=""
                node.name_tag="deleted-"+node.id
                path=storage(u.id,node.id)
                if path.is_dir():
                    try:path.rmdir()
                    except OSError:raise Rule("目录仍在使用，无法删除。",409) from None
            trace(s,u,"移除空目录",node.id)
            return dict(id=node.id,removed=True)
        name=title(d.get("name")) if action=="rename" else config.decrypt(node.name_enc)
        parent=resolve(s,u,d.get("parent") if action=="move" else node.parent_id)
        cursor=parent
        seen=set()
        while cursor.parent_id:
            need(cursor.id!=node.id and cursor.id not in seen,"无法移动到自身或下级目录。",409)
            seen.add(cursor.id)
            cursor=resolve(s,u,cursor.parent_id)
    tag=config.sign("folder-name",unicodedata.normalize("NFKC",name).casefold())
    duplicate=s.scalar(select(PersonalFolder.id).where(PersonalFolder.actor_id==u.id,
        PersonalFolder.parent_id==parent.id,PersonalFolder.name_tag==tag,PersonalFolder.id!=node.id))
    need(not duplicate,"该目录下已有同名子目录。",409,"CONFLICT")
    node.name_enc=config.encrypt(name)
    node.name_tag=tag
    node.parent_id=parent.id
    if action=="create":
        s.add(node)
        storage(u.id,node.id).mkdir(mode=0o700,parents=True,exist_ok=True)
    s.flush()
    trace(s,u,{"create":"创建工作目录","rename":"更名工作目录","move":"移动工作目录"}[action],node.id)
    return info(node)


def move_file(s,u,d):
    only(d,("id","folder","version","name"))
    key=artifacts.file_id(d.get("id"))
    with artifacts.LOCK:
        meta=artifacts.read(u,key,True)
        need(meta.get("source")!="input","临时附件不能移入工作目录。",403,"FORBIDDEN")
        need(type(d.get("version")) is int and meta.get("version",1)==d["version"],"文件已更新，请刷新后重试。",409)
        node=resolve(s,u,d.get("folder",meta.get("folder","")))
        name=artifacts.filename(d.get("name",meta["name"]),generated=True)
        need(name.rsplit(".",1)[-1].lower()==meta["kind"],"重命名不能改变文件格式。")
        meta.update(folder=node.id if node.parent_id else "",name=name,version=d["version"]+1)
        folder=artifacts.home(u)
        fd,tmp=tempfile.mkstemp(dir=folder)
        try:
            with os.fdopen(fd,"wb") as f:f.write(config.encrypt(config.serialize(meta)).encode("ascii"))
            os.replace(tmp,folder/(key+".meta"))
        finally:
            if os.path.exists(tmp):os.unlink(tmp)
    trace(s,u,"整理个人文件",key)
    return dict(id=key,name=name,version=meta["version"],folder=meta["folder"])


@router.get("/folders")
def folders(req:Request):
    with db.Session() as s:return snapshot(s,auth.current(req,s))


@router.post("/folders")
def update(req:Request,d:dict):
    with db._write_lock,artifacts.LOCK,db.write() as (s,_):return change(s,auth.current(req,s),d)


@router.post("/organize")
def organize(req:Request,d:dict):
    with db.write() as (s,_):return move_file(s,auth.current(req,s),d)
