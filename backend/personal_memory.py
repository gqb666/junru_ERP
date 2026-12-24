"""Explicit working preferences. Scope to a member, a workspace and an agent."""
import re

from fastapi import APIRouter,Request
from sqlalchemy import select

from . import agent_space,auth,config,db,workspace_files
from .core import Rule,check_version,need,only,trace,txt
from .models import AgentMemory,uid,now

router=APIRouter(prefix="/api/memory")
REMEMBER="remember_preference"
INTENT=re.compile(r"记住|记下来|存入记忆|保存为偏好|以后都|请记得|\bremember\b",re.I)
NEGATIVE=re.compile(r"不要记|不用记|不必记|忘掉|忘记|删除记忆|don.?t remember",re.I)


def wants_save(text):
    """Compatibility helper. Intent is selected by the model, not a regex."""
    return bool(str(text or '').strip())


def scope(channel,profile,folder,fingerprint,model):
    return config.hash_body([channel,profile or "",folder or "",fingerprint,model])


def context(s,u,channel,profile,folder):
    from . import chat
    need(channel in ("chat","agent1688"),"请选择记忆所属的智能体。")
    _,model,flags,items,fingerprint=chat.member_context(s,u,channel=="agent1688")
    if profile:
        agent_space.activate(s,u,flags,items,profile,channel=="agent1688")
    owner=workspace_files.resolve(s,u,folder)
    folder=owner.id if owner.parent_id else ""
    return folder,scope(channel,profile,folder,fingerprint,chat.model_key(model))


def read(s,u,turn):
    channel="agent1688" if turn.shop else "chat"
    fingerprint=scope(channel,turn.profile.get("id"),turn.directory_id,turn.scope,turn.policy)
    rows=s.scalars(select(AgentMemory).filter_by(actor_id=u.id,fingerprint=fingerprint,enabled=True)
        .order_by(AgentMemory.updated.desc()))
    # Select complete items. Newest explicit preference wins for the same topic.
    result=[]
    budget=8000
    for row in rows:
        value=config.decrypt(row.content_enc)
        if not value or len(value)>budget:continue
        result.append(value)
        budget-=len(value)
    return result


def public(row):
    return dict(id=row.id,version=row.version,text=config.decrypt(row.content_enc),
                profile=row.profile,folder=row.folder,channel=row.channel,updated=row.updated,enabled=row.enabled)


def save(s,u,d):
    only(d,("id","version","action","channel","profile","folder","text"))
    action=d.get("action")
    need(action in ("save","pause","enable","remove"),"不支持此操作。")
    if d.get("id"):
        row=s.get(AgentMemory,txt(d["id"],"记忆编号",48))
        need(row and row.actor_id==u.id and row.content_enc,"找不到该项个人记忆。",404)
        check_version(row,d.get("version"))
        if action!="remove":
            _,key=context(s,u,row.channel,row.profile,row.folder)
            need(key==row.fingerprint,"智能体配置或权限有变动，不能沿用该记忆。",409)
        row.version+=1
    else:
        need(action=="save","无法找到需要更新的内容。")
        channel=d.get("channel","chat")
        profile=txt(d.get("profile"),"智能体",48,False)
        folder,key=context(s,u,channel,profile,d.get("folder",""))
        row=AgentMemory(id=uid(),channel=channel,actor_id=u.id,profile=profile,folder=folder,fingerprint=key)
        s.add(row)
    if action=="save":
        value=txt(d.get("text"),"偏好",1000)
        need(not re.search(r"(?i)(?:github_pat_|ghp_|sk-[a-z0-9]{20}|bearer\s+\S+|密码[：:=]|密钥[：:=])",value),
             "请不要将密码或访问密钥存入记忆。",422,"TASK_INPUT")
        if not d.get("id"):
            for existing in s.scalars(select(AgentMemory).filter_by(actor_id=u.id,fingerprint=key,enabled=True)):
                if config.decrypt(existing.content_enc)==value:
                    s.expunge(row)
                    return public(existing)
        row.content_enc=config.encrypt(value)
    elif action=="remove":
        row.content_enc=""
        row.enabled=False
    else:row.enabled=action=="enable"
    row.updated=now()
    s.flush()
    trace(s,u,{"save":"保存个人记忆","pause":"停用个人记忆","enable":"启用个人记忆","remove":"删除个人记忆"}[action],row.id)
    return public(row)


def remember(turn,args):
    text=args["text"].strip()
    need(text and not re.search(r"(?i)(?:github_pat_|ghp_|sk-[a-z0-9]{20}|bearer\s+\S+|密码[：:=]|密钥[：:=])",text),
         "请不要将密码或访问密钥存入记忆。",422,"TASK_INPUT")
    with db.write() as (s,_):
        u=turn.verify(s)
        save(s,u,dict(action="save",text=text,folder=turn.directory_id,
                      channel="agent1688" if turn.shop else "chat",profile=turn.profile.get("id","")))
    return dict(summary="已保存到本工作区的个人记忆")


@router.get("")
def listing(req:Request):
    with db.Session() as s:
        u=auth.current(req,s)
        rows=s.scalars(select(AgentMemory).filter(AgentMemory.actor_id==u.id,AgentMemory.content_enc!="")
                       .order_by(AgentMemory.updated.desc()))
        result=[]
        scopes={}
        for row in rows:
            target=(row.channel,row.profile,row.folder)
            if target not in scopes:
                try:scopes[target]=context(s,u,*target)[1]
                except Rule:scopes[target]=None
            if scopes[target]==row.fingerprint:result.append(public(row))
            else:result.append(dict(id=row.id,version=row.version,text="原工作区或授权已变化",enabled=False,stale=True))
        return dict(items=result)


@router.post("")
def update(req:Request,d:dict):
    with db.write() as (s,_):return save(s,auth.current(req,s),d)
