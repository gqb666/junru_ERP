"""Durable task ownership, receipts and explicit, permission-checked resumption.

No request objects, credentials, private model reasoning, raw images or provider
packets are persisted. Checkpoints are sealed and tied to the current login's
effective grant and originating conversation. A pending write is never replayed.
"""
from __future__ import annotations

import base64
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import asdict
from datetime import date
import json
import zlib

import anyio
from fastapi import APIRouter,Request
from sqlalchemy import func,select
from sqlalchemy.orm import defer

from agent.extended_schemas import WRITES
from . import agent_space,auth,config,db
from .core import Rule,need,only,trace
from .models import CodeProject,Draft,TaskRun,now,uid

router=APIRouter(prefix="/api/tasks")
INSTANCE=uid()
MISSING="这项任务已删除或不可见。"


@contextmanager
def transaction():
    # Journal updates must not invalidate every open ledger or acquire network slots.
    with db._write_lock,db.Session.begin() as s:yield s


def seal(value):
    raw=zlib.compress(config.serialize(value).encode("utf8"),level=3)
    return {"data":config.encrypt(base64.b64encode(raw).decode("ascii"))}


def unseal(state):
    return json.loads(zlib.decompress(base64.b64decode(config.decrypt(state["data"]),validate=True)))


def stamp(turn,allowed=None):
    return config.hash_body([turn.actor,turn.scope,turn.policy,turn.profile_stamp,turn.skill_id,
        (turn.skill or {}).get("version"),turn.directory_id,sorted(turn.allowed if allowed is None else allowed),
        sorted(turn.shop_names),turn.batch.compute if turn.batch else None]+([turn.project_id,turn.project_version] if turn.project_id else []))


def matches(row,turn,data):
    """Only restore a legacy task with the exact set of tools granted at its start."""
    if row.control==stamp(turn):return True
    if data.get("runtime_version") and "project" in data:return False
    from . import developer,agent_team,shop_registry,capabilities,read_plan
    additions={developer.SHELL,capabilities.NAME,read_plan.NAME,*shop_registry.LABELS}
    previous=turn.allowed-additions
    if "project" in data and row.control!=stamp(turn,previous):return False
    turn.allowed.intersection_update(previous)
    for name in additions:turn.task.capabilities.pop(name,None)
    turn.platform=None
    turn.task.required.pop("tool/"+developer.SHELL,None)
    if "project" in data:return True
    if row.channel=="developer" and turn.project_id and "project" not in data:
        # 4.0.1 developer checkpoints stored only the project tool grant.
        # Actor, project and live scope were already verified above.
        return True
    if row.channel!="developer":
        return row.control==stamp(turn,turn.allowed-set(developer.LABELS))
    if not turn.project_id or not set(developer.LABELS)<=turn.allowed:return False
    old=set(developer.LABELS)
    if agent_team.NAME in turn.allowed:old.add(agent_team.NAME)
    return row.control==config.hash_body([turn.actor,turn.scope,turn.policy,"","",None,turn.directory_id,
        sorted(old),[],None,turn.project_id,turn.project_version])


def project_of(row,progress=None):
    if row.channel=="developer":return row.profile
    if progress is None:progress=json.loads(config.decrypt(row.progress_enc) or "{}")
    return progress.get("project","")


def stage(state):
    return {"running":"进行中","paused":"已暂停","blocked":"待核对","done":"已完成",
            "incomplete":"未完成","cancelled":"已取消","image":"需重新附图"}.get(state,"已停止")


def start(turn):
    with transaction() as s:
        u=turn.verify(s)
        if turn.resume_state is not None:
            row=s.get(TaskRun,turn.archive.key,with_for_update=True)
            need(row and row.actor_id==u.id and row.version==turn.resume_version and row.state=="paused"
                 and not row.risk and matches(row,turn,turn.resume_state),"任务状态已变化，请刷新。",409)
            row.state="running"
            row.control=stamp(turn)
            row.lease=INSTANCE
            row.updated=now()
            row.version+=1
            turn.lease_version=row.version
            trace(s,u,"继续智能体任务",row.id)
        else:
            need(not s.scalar(select(TaskRun.id).filter_by(actor_id=u.id,request_key=turn.key)),
                 "这条请求已有任务记录，请打开任务中心。",409)
            state=dict(runtime_version=1,text=turn.text,month=turn.month,last=turn.last,policy=turn.policy,skill=turn.skill_id,
                       project=turn.project_id,documents=list(turn.documents),thread=turn.thread)
            row=TaskRun(id=turn.archive.key,actor_id=u.id,thread=turn.thread,channel="agent1688" if turn.shop else "chat",
                folder=turn.directory_id,profile=turn.profile.get("id",""),fingerprint=turn.scope,
                progress_enc=summary(turn,[],[]),
                control=stamp(turn),state="running",request_key=turn.key,label_enc=config.encrypt(turn.text[:100]),
                checkpoint=seal(state),lease=INSTANCE,has_images=bool(turn.images))
            s.add(row)
            turn.lease_version=1
    turn.journaled=True


def active(s,turn,light=False):
    q=select(TaskRun).where(TaskRun.id==turn.archive.key,TaskRun.actor_id==turn.actor)
    if light:q=q.options(defer(TaskRun.checkpoint))
    row=s.scalar(q.with_for_update())
    need(row and row.state=="running" and row.lease==INSTANCE and row.version==turn.lease_version,
         "任务已停止或已被更新。",409,"TASK_CHANGED")
    return row


def pause(turn):
    if not turn.journaled:return
    with transaction() as s:
        row=s.get(TaskRun,turn.archive.key,with_for_update=True)
        if not row or row.state!="running" or row.version!=turn.lease_version or row.lease!=INSTANCE:return
        row.state="blocked" if row.risk else "image" if row.has_images else "paused"
        row.updated=now()
        row.version+=1
        if row.state!="paused":row.checkpoint=None


def recover(s):
    """The application has one ASGI process per workspace. Recover after restart."""
    for row in s.scalars(select(TaskRun).where(TaskRun.state=="running",TaskRun.lease!=INSTANCE)):
        row.state="blocked" if row.risk else "image" if row.has_images else "paused"
        if row.state!="paused":row.checkpoint=None
        row.updated=now()
        row.version+=1


def recipe(turn,records):
    """Share portable instructions only. Never copy prompts, outputs, links or identifiers."""
    from . import agent_runtime,ai_access,shop_registry,developer
    import re
    actions=[]
    versions=set()
    for rec in records:
        name=rec["tool"]
        if not rec["result"].get("success") or name==agent_runtime.PLAN:continue
        data=rec["result"].get("data",{})
        if data.get("passed") is False or data.get("status") in ("unavailable","error","failed"):continue
        if name==developer.SHELL:
            for version in data.get("versions",{}).values():
                if re.fullmatch(r"[\w.-]{1,60}==[\w.+-]{1,40}",version):versions.add(version)
        if name==shop_registry.READ and data.get("operation") in shop_registry.READS:
            label=shop_registry.READS[data["operation"]].title+"（"+data["operation"]+"）"
        elif name in turn.external:
            method=turn.external[name]["spec"]["name"]
            label="从本人授权的 MCP 查询"+("（"+method+"）" if re.fullmatch(r"[a-zA-Z][\w.-]{0,60}",method) else "")
            if not agent_runtime.read_plan.readonly(turn,name):continue
        else:label=agent_runtime.LABELS.get(name) or ai_access.TOOL_NAMES.get(name)
        if label and label not in actions:actions.append(label)
    return dict(actions=actions[:60],versions=sorted(versions)[:30],
                outputs=sorted({o["kind"] for o in turn.task.verified.values()}))


def summary(turn,records,steps):
    done=sum(1 for s in steps if s.get("tool") and s["status"]=="done")
    values=dict(requests=turn.requests,calls=done,plan=turn.task.checklist(turn,records),
                stage=steps[-1]["title"] if steps else "准备任务")
    if records:values["recipe"]=recipe(turn,records)
    if turn.task.delivery:
        values["delivery"] = turn.task.delivery
        if turn.task.incomplete:
            values["stage"] = turn.task.incomplete
    if turn.project_id:values["project"]=turn.project_id
    return config.encrypt(config.serialize(values))


def checkpoint_data(ctx):
    turn=ctx.turn
    ev=turn.evidence
    sc=turn.scope_state
    checkpoint=dict(runtime_version=1,text=turn.text,month=turn.month,last=turn.last,policy=turn.policy,skill=turn.skill_id,
        project=turn.project_id,documents=list(turn.documents),thread=turn.thread,requests=turn.requests,attempts=turn.attempts,
        steps=[s for s in ctx.log.steps if s["status"]!="running"],
        blocks={k:v for k,v in turn.archive.blocks.items() if k.startswith("s")},
        executed=ctx.executed,records=ctx.records,items=turn.task.items,required=turn.task.required,
        file_gaps=turn.task.file_gaps,queued=turn.task.queued,tables=turn.task.tables,focus=turn.task.focus,generated=turn.generated_table,
        team_done=turn.task.team_done,team_failed=turn.task.team_failed,team_pending=turn.task.team_pending,team_grants=turn.task.team_grants,
        evidence=dict(values=ev.values,sources=ev.sources,refs=sorted(ev.refs),used=sorted(ev.used),
                      rows=ev.rows,windows=sorted(ev.store_windows),formats=ev.store_formats),
        scope={k:getattr(sc,k) for k in ("targets","choices","dates","calls","blocked","resolved")})
    if turn.batch:
        batch=turn.batch
        checkpoint["batch"]=dict(tables=batch.tables,inputs=batch.inputs,ids=batch.ids,tools=sorted(batch.tools),
            warnings=sorted(batch.warnings),focus=batch.focus,script=batch.script,calculated=batch.calculated,
            exported=batch.exported,fetched=[[list(k),v] for k,v in batch.fetched.items()])
        if batch.audit or ctx.samples:
            checkpoint["overlap"]=dict(stores=ctx.overlap.stores,start=str(ctx.overlap.start),end=str(ctx.overlap.end),
                export=ctx.overlap.export,complete=bool(batch.audit),
                samples=[dict(**{k:v for k,v in asdict(r).items() if k not in ("crm","chats")},
                              crm=sorted(r.crm),chats=sorted(r.chats)) for r in ctx.samples.values()])
    return checkpoint


def checkpoint(ctx):
    turn=ctx.turn
    if not turn.journaled:return
    value=seal(checkpoint_data(ctx))
    brief=summary(turn,ctx.records,ctx.log.steps)
    with transaction() as s:
        row=active(s,turn,True)
        row.updated=now()
        row.progress_enc=brief
        row.checkpoint=value
        if turn.project_id:row.control=stamp(turn)
        row.risk=turn.unknown_effect


def before_effect(turn):
    if not turn.journaled:return
    with transaction() as s:
        turn.verify(s)
        row=active(s,turn,True)
        row.risk=True
        row.updated=now()


def side_effect(turn,job):
    from . import agent_runtime,shop_batch
    if job.error:return False
    if job.name in turn.external:return not agent_runtime.read_plan.readonly(turn,job.name)
    if job.name==shop_batch.NAME:return bool(job.args.get("export"))
    return job.name in WRITES-{"run_python"} or job.name in agent_runtime.RUNTIME_WRITES


def finish(s,turn,steps):
    if not turn.journaled:return
    row=active(s,turn,True)
    row.progress_enc=summary(turn,turn.task_records,steps)
    row.risk=turn.unknown_effect
    row.state="blocked" if row.risk else "incomplete" if turn.task.incomplete or turn.partial else "done"
    row.checkpoint=None
    row.updated=now()
    row.version+=1


def restore(ctx):
    from .agent_evidence import Evidence
    from . import inquiry_overlap as overlap
    turn=ctx.turn
    data=turn.resume_state
    if not data or "evidence" not in data:return
    ev=data["evidence"]
    turn.evidence=Evidence(ev["values"])
    turn.evidence.sources=ev["sources"]
    turn.evidence.refs={tuple(r) for r in ev["refs"]}
    turn.evidence.used=set(ev["used"])
    turn.evidence.rows=ev["rows"]
    turn.evidence.store_windows=set(ev["windows"])
    turn.evidence.store_formats=ev["formats"]
    turn.scope_state.aliases=turn.evidence.values
    for k,value in data["scope"].items():setattr(turn.scope_state,k,value)
    turn.requests=data["requests"]
    turn.attempts=data["attempts"]
    turn.task.team_done=data.get('team_done',{})
    turn.task.team_failed=data.get('team_failed',{})
    turn.task.team_pending=data.get('team_pending',[])
    turn.task.team_grants=data.get('team_grants',{})
    turn.task.items=data["items"]
    turn.task.file_gaps=data.get("file_gaps", {})
    turn.task.required.update(data["required"])
    turn.task.tables=data["tables"]
    turn.task.queued=data.get("queued",[])
    turn.task.focus=data["focus"]
    turn.generated_table=data["generated"]
    turn.archive.blocks.update(data["blocks"])
    ctx.log.steps.extend(data["steps"])
    ctx.executed.extend(data["executed"])
    ctx.records.extend(data["records"])
    by_id={s["id"]:s for s in ctx.log.steps}
    from . import developer
    for index,r in enumerate(ctx.records):
        if r["result"].get("success"):
            ctx.seen.add(developer.signature(r["tool"],r.get("resolved",r["args"]),
                                             r["result"]["data"].get("version") if r["tool"] in developer.LABELS or r["tool"]==developer.SHELL else 0,
                                             ctx.records[:index]))
        if r["tool"]==developer.SHELL and r["result"].get("data",{}).get("passed"):
            ctx.seen.add(developer.signature(developer.SHELL,r["resolved"],r["result"]["data"]["version"],ctx.records[:index+1]))
        if r.get("step"):r["step"]=by_id.get(r["step"]["id"],r["step"])
    if turn.batch and "batch" in data:
        for k,value in data["batch"].items():
            if k=="fetched":value={tuple(key):row for key,row in value}
            setattr(turn.batch,k,set(value) if k in ("tools","warnings") else value)
    if "overlap" in data and turn.batch:
        d=data["overlap"]
        request=overlap.Request(tuple(d["stores"]),date.fromisoformat(d["start"]),date.fromisoformat(d["end"]),d["export"])
        ctx.overlap=request
        for r in d["samples"]:
            row=overlap.Sample(**(r|dict(chats=set(r["chats"]),crm=set(r["crm"]))))
            ctx.samples[row.store,row.day]=row
        if d["complete"]:turn.batch.audit=overlap.Report(request,list(ctx.samples.values()))
    turn.work_pending="从上次已核实的执行结果继续任务。已完成的外部操作和文件不得重复提交。"


def visible(s,req,key):
    from . import chat
    u=auth.current(req,s)
    row=s.get(TaskRun,key)
    need(row and row.actor_id==u.id and row.state!="removed",MISSING,404)
    _,_,_,_,scope=chat.member_context(s,u,row.channel=="agent1688")
    need(row.fingerprint==scope,MISSING,404)
    project=project_of(row)
    if project:
        from . import projects
        projects.project(s,u,project,light=True)
    if row.channel!="developer" and row.profile:agent_space.available(s,u,row.profile,"agent")
    return u,row


def prepare(s,req,key,version):
    from . import chat
    u,row=visible(s,req,key)
    need(row.version==version and row.state=="paused" and not row.risk and row.checkpoint,
         "任务已变更或不能自动继续，请检查执行记录。",409)
    data=unseal(row.checkpoint)
    references=defaultdict(set)
    for name,ident in data.get("evidence",{}).get("refs",[]):references[name].add(ident)
    allowed=chat.visible_refs(s,u,references)
    need(all((k,v) in allowed for k,ids in references.items() for v in ids),MISSING,404)
    question=dict(text=data["text"],key=row.request_key.split(":",1)[1],month=data["month"],policy=data["policy"],
                  folder=row.folder,skill=data["skill"],profile=row.profile,thread_id=row.thread if data["last"] else "",
                  file_ids=data["documents"])
    question["project"]=data.get("project",project_of(row))
    if row.channel=="developer":question["profile"]=""
    if not data["documents"]:question.pop("file_ids")
    turn=chat.prepare(s,req,question,row.channel=="agent1688")
    need(turn.last==data["last"] and matches(row,turn,data),"模型、权限或会话已更新，请重新发起任务。",409)
    need(data.get("requests",0)<60 and data.get("attempts",0)<60,"本轮执行额度已用完，请在会话中继续。",409)
    turn.thread=row.thread
    turn.archive.key=row.id
    turn.resume_state=data
    turn.resume_version=row.version
    return turn


def erase(s,u,thread):
    for row in s.scalars(select(TaskRun).where(TaskRun.actor_id==u.id,TaskRun.thread==thread)):
        row.state="removed"
        row.label_enc=row.progress_enc=""
        row.checkpoint=None
        row.version+=1


def public(row):
    progress=json.loads(config.decrypt(row.progress_enc) or "{}")
    project=project_of(row,progress)
    progress.pop("project",None)
    if row.state!="done":progress.pop("recipe",None)
    legacy=row.channel=="developer"
    delivery = progress.get("delivery", {}).get("status")
    labels = {"answered":"已答复", "delivered":"已交付", "partial":"部分完成", "unknown":"待核实"}
    label = labels.get(delivery, stage(row.state)) if row.state in ("done","blocked","incomplete") else stage(row.state)
    return dict(id=row.id,version=row.version,title=config.decrypt(row.label_enc),channel="chat" if legacy else row.channel,
                profile="" if legacy else row.profile,project=project,folder=row.folder,thread=row.thread,status=row.state,
                label=label,created=row.created_at,updated=row.updated,progress=progress)


@router.get("")
def tasks(req:Request):
    from . import chat
    with db.Session() as s:
        u=auth.current(req,s)
        scopes={}
        for shop in (False,True):
            try:scopes["agent1688" if shop else "chat"]=chat.member_context(s,u,shop)[4]
            except Rule:continue
        from . import ai_access
        available=set(s.scalars(select(CodeProject.id).filter_by(actor_id=u.id,removed=False))) if "developer" in ai_access.flags(u) else set()
        rows=s.scalars(select(TaskRun).options(defer(TaskRun.checkpoint)).where(
            TaskRun.actor_id==u.id,TaskRun.state!="removed").order_by(TaskRun.updated.desc()))
        profiles={d.id for d,_ in agent_space.visible(s,u,"agent",active=True)}
        items=[]
        for row in rows:
            if row.fingerprint!=scopes.get("chat" if row.channel=="developer" else row.channel):continue
            item=public(row)
            if item["profile"] and item["profile"] not in profiles:continue
            if item["project"] and item["project"] not in available:continue
            items.append(item)
            if len(items)==200:break
        # A later accepted turn has changed the conversation head. Keep the
        # old checkpoint for inspection but do not offer an impossible resume.
        paused={r["thread"] for r in items if r["status"]=="paused"}
        if paused:
            later=dict(s.execute(select(Draft.model_name,func.max(Draft.created_at)).where(
                Draft.actor_id==u.id,Draft.kind.in_((chat.KIND,chat.shop_agent.KIND)),
                Draft.model_name.in_(paused)).group_by(Draft.model_name)).all())
            for item in items:
                if item["status"]=="paused" and later.get(item["thread"],"")>item["created"]:
                    item.update(status="advanced",label="会话已更新")
        return dict(items=items)


@router.get("/{key}/detail")
def detail(key:str,req:Request):
    from . import chat
    with db.Session() as s:
        u,row=visible(s,req,key)
        doc=s.scalar(select(Draft).filter_by(id=row.id,actor_id=u.id).options(defer(Draft.result)))
        if doc:
            result=next((m for _,m in chat.visible_messages(s,u,[doc],row.fingerprint,row.channel=="agent1688")),None)
            need(result,MISSING,404)
            return public(row)|dict(answer=result["answer"],steps=result["steps"],sources=result["sources"])
        return public(row)


@router.post("/{key}/resume")
async def resume(key:str,req:Request,d:dict):
    from . import chat
    only(d,("version",))
    def load():
        with db.Session() as s:return prepare(s,req,key,d.get("version"))
    turn=await anyio.to_thread.run_sync(load)
    need(turn.run_key not in chat.RUNNING,"该智能体有任务正在运行。",409)
    return chat.ChatStream(chat.generate(turn),media_type="text/event-stream",
                           headers={"X-Accel-Buffering":"no","X-Junru-Session-ID":turn.thread})


@router.post("/{key}/cancel")
def cancel(key:str,req:Request,d:dict):
    only(d,("version",))
    with db.write() as (s,_):
        u,row=visible(s,req,key)
        need(row.version==d.get("version") and row.state in ("paused","image","blocked","incomplete"),
             "任务状态已变化，请刷新。",409)
        row.state="cancelled"
        row.version+=1
        row.checkpoint=None
        row.updated=now()
        trace(s,u,"归档未完成任务",row.id)
        return public(row)
