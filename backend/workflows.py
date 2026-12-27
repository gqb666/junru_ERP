"""Personal schedules and ordered agent instructions. One queue per ERP database.

A saved workflow is a versioned grant, never an authenticated browser session.
The runner owns a lease on one slot. Uncertain effects are left for inspection.
"""
from __future__ import annotations

import asyncio
from contextlib import aclosing,asynccontextmanager
from dataclasses import dataclass
from datetime import date,datetime,timedelta
import json
import logging
import re

import anyio
from fastapi import APIRouter,Request
from sqlalchemy import select
from agent.extended_schemas import WRITES

from . import (agent_space,ai_access,auth,config,db,task_journal,
               workflow_inquiries,workspace_files)
from .core import CST,Rule,check_version,choice,datestr,need,only,trace,txt
from .models import TaskRun,User,Workflow,WorkflowRun,Workspace,now,uid

router=APIRouter(prefix="/api/workflows")
log=logging.getLogger("junru")
INSTANCE=uid()
ACTIVE=("queued","running")
STATES={"queued":"排队中","running":"执行中","done":"已完成","failed":"未完成",
        "partial":"部分完成","stopped":"已停止","review":"待核对"}
DENIED="任务所属账号、权限或配置有变动，请检查后重新保存。"
FILE_TOOLS={"write_file","create_workbook","draw_chart","run_python"}
# A step can require a specific receipt, regardless of how the model gets it.
# No inferred requirements or route selection from the instruction text.
RECEIPTS = {
    "auto": "", "query": "已核实的查询结果", "compute": "实际运行计算",
    "file": "可下载文件", "file/xlsx": "可下载的 Excel 工作簿",
    "file/png": "可下载的 PNG 图片", "file/html": "可下载的 HTML 报告",
}


def clock():
    return datetime.now(CST)


def next_due(spec,after):
    if spec["cadence"]=="manual":return 0
    h,m=map(int,spec["time"].split(":"))
    local=after.astimezone(CST)
    candidate=local.replace(hour=h,minute=m,second=0,microsecond=0)
    if candidate<=local:candidate+=timedelta(days=1)
    if spec["cadence"]=="weekly":
        candidate+=timedelta(days=(spec["weekday"]-candidate.weekday())%7)
    return int(candidate.timestamp())


def spec_of(row):
    return json.loads(config.decrypt(row.spec_enc))


def validate(d):
    need(isinstance(d,dict),"请填写工作流。")
    only(d,("name","kind","cadence","time","weekday","channel","profile","steps","inquiry","folder","receipts"))
    spec=dict(name=txt(d.get("name"),"任务名称",80),
              kind=choice(d.get("kind"),("agent","inquiry"),"任务类型"),
              cadence=choice(d.get("cadence"),("manual","daily","weekly"),"频率"),
              time=txt(d.get("time","09:00"),"运行时间",5),weekday=d.get("weekday",0),
              folder=txt(d.get("folder"),"工作区",48,False))
    need(re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]",spec["time"]),"请使用 24 小时制的时分。")
    need(type(spec["weekday"]) is int and 0<=spec["weekday"]<=6,"请选择星期。")
    if spec["kind"]=="agent":
        steps=d.get("steps")
        need(isinstance(steps,list) and 1<=len(steps)<=60,"请填写 1 至 60 步任务说明。")
        steps=[txt(x,"任务说明",12000) for x in steps]
        if "receipts" in d:
            receipts = d["receipts"]
            need(isinstance(receipts, list) and len(receipts) == len(steps)
                 and all(isinstance(v, str) and v in RECEIPTS for v in receipts), "请核对每个步骤的交付要求。")
            if any(value != "auto" for value in receipts):
                spec["receipts"] = receipts
        need(sum(map(len,steps))<=32000,"任务说明合计过长。")
        spec.update(steps=steps,channel=choice(d.get("channel"),("chat","agent1688"),"智能体"),
                    profile=txt(d.get("profile"),"智能体",48,False))
    else:
        need("receipts" not in d and isinstance(d.get("inquiry"),dict),"请选择采集范围。")
        spec["inquiry"]=workflow_inquiries.validate(d["inquiry"])
    return spec


def stamp(s,u,spec):
    from . import chat, ai_access
    need(u and u.enabled,DENIED,403,"FORBIDDEN")
    workspace_files.resolve(s,u,spec["folder"])
    values=[u.id,u.auth_version,u.team,u.role,u.department_id,auth.grant_stamp(s.get(Workspace,"main"),u)]
    if spec["kind"]=="inquiry":values+=workflow_inquiries.permission(s,u,spec["inquiry"])
    else:
        shop=spec["channel"]=="agent1688"
        _,model,flags,items,scope=chat.member_context(s,u,shop)
        need(model["mode"]=="remote","请先配置可用的聊天模型。",409)
        _,_,binding=agent_space.activate(s,u,flags,items,spec["profile"],shop)
        values+=[scope,chat.model_key(model),binding,sorted(flags - ai_access.INSTALL_GRANTS)]
    return config.hash_body(values)


def authorized(s,flow):
    u=s.get(User,flow.actor_id)
    spec=spec_of(flow)
    need(stamp(s,u,spec)==flow.stamp,DENIED,403,"FORBIDDEN")
    return u,spec


def owned(s,u,key):
    row=s.get(Workflow,txt(key,"任务编号",48),with_for_update=True)
    need(row and row.actor_id==u.id and not row.removed,"工作流不存在或不可见。",404)
    return row


def public_job(item):
    return dict(id=item.id,status=item.state,label=STATES[item.state],date=item.business_day,
                progress=item.progress,updated=item.updated,scheduled=item.slot.startswith("auto:"),
                result=item.result)


def public(s,row):
    stale=False
    try:_,spec=authorized(s,row)
    except Rule:
        spec=spec_of(row)
        stale=True
    jobs=s.scalars(select(WorkflowRun).filter_by(flow_id=row.id).order_by(
        WorkflowRun.created_at.desc(),WorkflowRun.id.desc()).limit(15))
    return dict(id=row.id,version=row.version,spec=spec,enabled=row.enabled,stale=stale,
                due=datetime.fromtimestamp(row.due,CST).isoformat() if row.due else "",
                runs=[public_job(r)|dict(result={}) if stale else public_job(r) for r in jobs])


def enqueue(s,flow,slot,day):
    found=s.scalar(select(WorkflowRun).filter_by(flow_id=flow.id,slot=slot))
    if found:return found
    need(not s.scalar(select(WorkflowRun.id).where(WorkflowRun.flow_id==flow.id,WorkflowRun.state.in_(ACTIVE))),
         "这项工作流还在执行。",409)
    job=WorkflowRun(id=uid(),flow_id=flow.id,revision=flow.version,slot=slot,business_day=day,state="queued")
    s.add(job)
    s.flush()
    return job


def change(s,u,d):
    only(d,("id","action","version","spec","key","date"))
    op=choice(d.get("action"),("save","pause","enable","remove","run"),"操作")
    if not d.get("id"):
        need(op=="save","请先保存工作流。")
        row=Workflow(id=uid(),actor_id=u.id,version=1)
        s.add(row)
    else:
        row=owned(s,u,d["id"])
        check_version(row,d.get("version"))
        if op=="run":
            need(row.enabled,"工作流已暂停。",409)
            _,spec=authorized(s,row)
            key=txt(d.get("key"),"请求编号",80)
            need(re.fullmatch(r"[a-zA-Z0-9_-]{8,80}",key),"请求编号有误。")
            today=clock().date()
            day=datestr(d.get("date") or (today-timedelta(days=1)).isoformat())
            need(date.fromisoformat(day)<=today,"不能采集未来日期。")
            job=enqueue(s,row,"manual:"+key,day)
            need(job.business_day==day,"请求编号已用于其他日期。",409)
            return public_job(job)
        for run in s.scalars(select(WorkflowRun).where(WorkflowRun.flow_id==row.id,WorkflowRun.state.in_(ACTIVE))):
            need(op in ("pause","remove"),"请先暂停正在执行的任务。",409)
            run.state="stopped"
            run.updated=now()
        row.version+=1
    if op=="save":
        spec=validate(d.get("spec"))
        row.stamp=stamp(s,u,spec)
        row.spec_enc=config.encrypt(config.serialize(spec))
        row.folder=spec["folder"]
    elif op=="enable":
        _,spec=authorized(s,row)
    row.enabled=op in ("save","enable")
    row.due=next_due(spec,clock()) if row.enabled else 0
    row.updated=now()
    if op=="remove":
        row.removed=True
        row.spec_enc=""
    trace(s,u,dict(save="保存工作流",pause="暂停工作流",enable="启用工作流",remove="删除工作流")[op],row.id)
    s.flush()
    return dict(id=row.id,version=row.version)


@router.get("")
def listing(req:Request):
    with db.Session() as s:
        u=auth.current(req,s)
        rows=s.scalars(select(Workflow).filter_by(actor_id=u.id,removed=False).order_by(Workflow.updated.desc()))
        return dict(items=[public(s,row) for row in rows],inquiry=workflow_inquiries.options(s,u),
                    previous=(clock().date()-timedelta(days=1)).isoformat())


@router.post("")
async def update(req:Request,d:dict):
    def save():
        with db.write() as (s,_):return change(s,auth.current(req,s),d)
    result=await anyio.to_thread.run_sync(save)
    req.app.state.workflow_wake.set()
    return result


@dataclass(frozen=True)
class Identity:
    """Only constructed after a service-side claim. Never deserialized from HTTP."""
    actor:str
    run:str

    def resolve(self,s):
        job=s.get(WorkflowRun,self.run)
        need(job and job.state=="running" and job.lease==INSTANCE,"工作流已停止。",409)
        flow=s.get(Workflow,job.flow_id)
        need(flow and flow.actor_id==self.actor and flow.version==job.revision and
             flow.enabled and not flow.removed,"工作流已变更。",409)
        u,spec=authorized(s,flow)
        return u,spec,job

    def checkpoint(self):
        with db.Session() as s:self.resolve(s)


def receipt_for(s,job,spec,actor):
    prefix="chat1688:" if spec["channel"]=="agent1688" else "chat:"
    return s.scalar(select(TaskRun).filter_by(actor_id=actor,request_key=prefix+job.id+"_"+str(job.progress)))


def recover(s):
    for run in s.scalars(select(WorkflowRun).where(WorkflowRun.state=="running",WorkflowRun.lease!=INSTANCE)):
        run.state="review"
        run.updated=now()
        run.result={**run.result,"summary":"上次执行中断，请核对已保存的结果。"}
        flow=s.get(Workflow,run.flow_id)
        if not flow or not flow.enabled or flow.removed or flow.version!=run.revision:continue
        try:u,spec=authorized(s,flow)
        except Rule:continue
        if spec["kind"]!="agent" or run.progress>=len(spec["steps"]):continue
        receipt=receipt_for(s,run,spec,u.id)
        if receipt and (receipt.risk or receipt.state not in ("done","paused")):continue
        if not receipt and not run.progress:continue
        run.state="queued"
        run.result={**run.result,"summary":"从最后一次确认的步骤继续"}


def tick(local):
    """Materialize at most one missed slot per flow and pass. No side effects here."""
    due=int(local.timestamp())
    with task_journal.transaction() as s:
        for flow in s.scalars(select(Workflow).where(Workflow.enabled.is_(True),Workflow.removed.is_(False),
            Workflow.due>0,Workflow.due<=due).order_by(Workflow.due).with_for_update()):
            at=datetime.fromtimestamp(flow.due,CST)
            try:
                _,spec=authorized(s,flow)
            except Rule:
                flow.enabled=False
                flow.due=0
                flow.updated=now()
                flow.version+=1
                u=s.get(User,flow.actor_id)
                if u:trace(s,u,"工作流授权变更，已暂停",flow.id)
                continue
            try:enqueue(s,flow,"auto:"+str(flow.due),(at.date()-timedelta(days=1)).isoformat())
            except Rule:continue
            # Import every missed inquiry day. Agent prompts run once on catch-up.
            flow.due=next_due(spec,at if spec["kind"]=="inquiry" else local)


def claim(exclude):
    with task_journal.transaction() as s:
        rows=s.execute(select(WorkflowRun,Workflow).join(Workflow,Workflow.id==WorkflowRun.flow_id)
            .where(WorkflowRun.state=="queued").order_by(WorkflowRun.created_at,WorkflowRun.id).with_for_update())
        for job,flow in rows:
            if flow.actor_id in exclude:continue
            if not flow.enabled or flow.removed or flow.version!=job.revision:
                job.state="stopped"
                job.updated=now()
                continue
            job.state="running"
            job.lease=INSTANCE
            job.updated=now()
            return Identity(flow.actor_id,job.id)


def describe(identity):
    with db.Session() as s:
        u,spec,job=identity.resolve(s)
        return spec,job.business_day,ai_access.query_concurrency(u)


def finish_inquiry(identity,entries):
    from . import commerce
    # Contact the connector *outside* the write transaction. Freeze the local
    # binding with the same DB -> stores lock order used by configuration.
    for link,_ in entries:commerce.verify_snapshot(link)
    with db._write_lock,commerce.LOCK,db.write() as (s,_):
        snapshot=commerce.load()
        need(all(link["stamp"]==snapshot.get("version") and link["generation"]==snapshot.get("generation")
                 for link,_ in entries),"店铺授权已更新。",409)
        u,spec,job=identity.resolve(s)
        job.state,job.result=workflow_inquiries.store(s,u,job,spec["inquiry"],entries)
        job.progress=1
        job.updated=now()


def prepare_turn(identity,step):
    from . import admin,chat
    with db.Session() as s:
        u,spec,job=identity.resolve(s)
        need(step==job.progress and step<len(spec["steps"]),"工作流执行位置已变化。",409)
        model,_=admin.effective(s,u)
        text=spec["steps"][step].replace("{业务日期}",job.business_day).replace("{今天}",clock().date().isoformat())
        d=dict(text=text,key=job.id+"_"+str(step),month=job.business_day[:7],policy=chat.model_key(model),
               folder=spec["folder"],profile=spec["profile"],thread_id=job.result.get("thread",""))
        existing=receipt_for(s,job,spec,u.id)
        if existing:
            need(existing.state=="paused" and existing.checkpoint and not existing.risk,
                 "已有执行记录，请先核对。",409)
            state=task_journal.unseal(existing.checkpoint)
            need(state["text"]==text and state["policy"]==d["policy"] and state.get("requests",0)<60
                 and state.get("attempts",0)<60,"任务输入已变更或额度已用完。",409)
        turn=chat.prepare(s,identity,d,spec["channel"]=="agent1688")
        expected = spec["receipts"][step] if "receipts" in spec else "auto"
        if expected != "auto":
            turn.task.expect(expected, RECEIPTS[expected])
        # Unattended work may read authorized data, compute and produce personal
        # files. No memory updates, changes to external systems or developer tools.
        from . import read_plan,shop_discovery
        allowed_private={"search_capabilities","task_plan","execute_script","inspect_tables","delegate_tasks",read_plan.NAME,*shop_discovery.LABELS}
        permitted={k:v for k,v in turn.external.items() if read_plan.readonly(turn,k)}
        turn.allowed.difference_update((set(turn.external)-set(permitted))|(WRITES-FILE_TOOLS))
        turn.external=permitted
        for name in tuple(turn.task.capabilities):
            if name not in allowed_private:
                turn.task.capabilities.pop(name)
                turn.allowed.discard(name)
        if existing:
            need(turn.last==state["last"] and task_journal.matches(existing,turn,state),"原始授权或会话不再一致。",409)
            refs=state.get("evidence",{}).get("refs",[])
            required={}
            for name,key in refs:required.setdefault(name,set()).add(key)
            visible=chat.visible_refs(s,u,required)
            need(all((k,v) in visible for k,v in refs),"原始数据范围已变更。",403)
            turn.thread=existing.thread
            turn.archive.key=existing.id
            turn.resume_state=state
            turn.resume_version=existing.version
        return turn


def advance(identity,turn,total):
    with task_journal.transaction() as s:
        u,spec,job=identity.resolve(s)
        receipt=s.get(TaskRun,turn.archive.key)
        ok=bool(receipt and receipt.actor_id==u.id and receipt.state=="done" and not receipt.risk)
        if ok and "receipts" in spec:
            expected = spec["receipts"][job.progress]
            if expected != "auto":
                progress = task_journal.public(receipt)["progress"]
                ok = any(i.get("done") and (i.get("proof")==expected or
                         expected=="file" and i.get("proof","").startswith("file/"))
                         for i in progress.get("plan", ()))
        if ok:job.progress+=1
        job.updated=now()
        job.result=dict(thread=turn.thread,task=turn.archive.key,
                        summary=f"完成 {job.progress} / {total} 步"+("" if ok else "，请查看任务记录"))
        if not ok:job.state="partial"
        elif job.progress==total:
            job.state="done"
            trace(s,u,"工作流已完成",job.id)
        return ok


async def agent(identity,spec):
    from . import chat
    total=len(spec["steps"])
    with db.Session() as s:
        start=identity.resolve(s)[2].progress
    for index in range(start,total):
        # Let a foreground chat finish first. Do not consume an attempt while busy.
        while chat.channel_running(identity.actor,spec["channel"]=="agent1688"):
            await anyio.to_thread.run_sync(identity.checkpoint)
            await asyncio.sleep(1)
        # A process can stop after the chat commit but before advancing the workflow.
        # Adopt its exact receipt instead of submitting the instruction again.
        from types import SimpleNamespace
        for attempt in range(2):
            with db.Session() as s:
                u,_,job=identity.resolve(s)
                previous=receipt_for(s,job,spec,u.id)
                if previous and previous.state=="done" and not previous.risk:
                    turn=SimpleNamespace(thread=previous.thread,archive=SimpleNamespace(key=previous.id))
                    break
            turn=await anyio.to_thread.run_sync(prepare_turn,identity,index)
            async with aclosing(chat.generate(turn)) as frames:
                async for _ in frames:pass
            with db.Session() as s:
                receipt=s.get(TaskRun,turn.archive.key)
                if not receipt or receipt.state!="paused" or receipt.risk:break
            if not attempt:await asyncio.sleep(.5)
        if not await anyio.to_thread.run_sync(advance,identity,turn,total):break


def failed(identity,reason):
    with task_journal.transaction() as s:
        job=s.get(WorkflowRun,identity.run,with_for_update=True)
        if not job or job.state!="running" or job.lease!=INSTANCE:return
        job.state="failed"
        job.updated=now()
        job.result={**job.result,"summary":reason}
        u=s.get(User,identity.actor)
        if u:trace(s,u,"工作流未完成",job.id)


async def execute(identity):
    try:
        spec,day,limit=await anyio.to_thread.run_sync(describe,identity)
        if spec["kind"]=="inquiry":
            values=await workflow_inquiries.collect(identity,spec["inquiry"],day,limit)
            await anyio.to_thread.run_sync(finish_inquiry,identity,values)
        else:
            await agent(identity,spec)
    except Rule as exc:
        await anyio.to_thread.run_sync(failed,identity,DENIED if exc.status in (401,403,404) else "步骤未完成，请核对任务配置和数据来源。")
    except Exception as exc:
        log.warning("workflow incomplete run=%s (%s)",identity.run,type(exc).__name__)
        await anyio.to_thread.run_sync(failed,identity,"工作流执行中断，请核对结果。")


async def worker(wake):
    active={}
    async def start(item):
        try:await execute(item)
        finally:
            active.pop(item.actor,None)
            wake.set()
    try:
        while True:
            wake.clear()
            try:
                await anyio.to_thread.run_sync(tick,clock())
                while len(active)<4:
                    item=await anyio.to_thread.run_sync(claim,set(active))
                    if not item:break
                    active[item.actor]=asyncio.create_task(start(item))
            except Exception as exc:
                log.warning("workflow queue unavailable (%s)",type(exc).__name__)
            try:await asyncio.wait_for(wake.wait(),timeout=15)
            except asyncio.TimeoutError:pass
    finally:
        pending=list(active.values())
        for task in pending:task.cancel()
        await asyncio.gather(*pending,return_exceptions=True)


@asynccontextmanager
async def lifespan(app):
    with task_journal.transaction() as s:recover(s)
    wake=app.state.workflow_wake=asyncio.Event()
    service=asyncio.create_task(worker(wake))
    try:yield
    finally:
        service.cancel()
        await asyncio.gather(service,return_exceptions=True)
