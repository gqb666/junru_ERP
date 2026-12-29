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
from datetime import date,datetime,timezone
import json
import zlib

import anyio
from fastapi import APIRouter,Request
from sqlalchemy import func,select
from sqlalchemy.orm import defer

from agent.extended_schemas import WRITES
from . import agent_space,auth,config,db,turn_updates
from .core import Rule,need,only,trace
from .models import CodeProject,Draft,TaskRun,now,uid

router=APIRouter(prefix="/api/tasks")
INSTANCE=uid()
MISSING="这项任务已删除或不可见。"
# A model request is bounded by chat_model.TOTAL_SECONDS and tool calls have
# shorter deadlines.  A running row that has not checkpointed for this long is
# therefore a lost worker/DB reconnect, rather than a live turn.  It is made
# resumable from its last sealed checkpoint on the next read or startup.
STALE_AFTER_SECONDS=390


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
    if data.get("runtime_version") == 1 and "project" in data:
        # Paused 4.4 jobs must not acquire installation rights simply because
        # their actor can use the 4.5 tools in a new conversation.
        from . import extension_tools, office_tools
        additions = set(extension_tools.LABELS) | set(office_tools.LABELS)
        previous = turn.allowed - additions
        if row.control != stamp(turn, previous):
            return False
        turn.allowed.intersection_update(previous)
        for name in additions:
            turn.task.capabilities.pop(name, None)
        turn.kernel = None
        from . import chat
        chat.ensure_kernel(turn)
        return True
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
    return {"running":"进行中","paused":"已暂停","approval":"待确认","blocked":"待核对","done":"已完成",
            "incomplete":"未完成","cancelled":"已取消","image":"需重新附图"}.get(state,"已停止")


def start(turn):
    with transaction() as s:
        u=turn.verify(s)
        if turn.resume_state is not None:
            row=s.get(TaskRun,turn.archive.key,with_for_update=True)
            expected = "approval" if turn.confirmed_actions else "paused"
            need(row and row.actor_id==u.id and row.version==turn.resume_version and row.state==expected
                 and not row.risk and matches(row,turn,turn.resume_state),"任务状态已变化，请刷新。",409)
            row.state="running"
            # A confirmed write is claimed atomically by this version.
            # A crash after the claim must not create an executable retry.
            if expected == "approval":
                row.risk = True
                row.checkpoint = None
            row.control=stamp(turn)
            row.lease=INSTANCE
            row.updated=now()
            row.version+=1
            turn.lease_version=row.version
            trace(s,u,"继续智能体任务",row.id)
        else:
            need(not s.scalar(select(TaskRun.id).filter_by(actor_id=u.id,request_key=turn.key)),
                 "这条请求已有任务记录，请打开任务中心。",409)
            state=dict(runtime_version=2,text=turn.text,month=turn.month,last=turn.last,policy=turn.policy,skill=turn.skill_id,
                       project=turn.project_id,documents=list(turn.documents),thread=turn.thread)
            row=TaskRun(id=turn.archive.key,actor_id=u.id,thread=turn.thread,channel="agent1688" if turn.shop else "chat",
                folder=turn.directory_id,profile=turn.profile.get("id",""),fingerprint=turn.scope,
                progress_enc=summary(turn,[],[]),
                control=stamp(turn),state="running",request_key=turn.key,label_enc=config.encrypt(turn.text[:100]),
                checkpoint=seal(state),lease=INSTANCE,has_images=bool(turn.images))
            s.add(row)
            turn.lease_version=1
    turn.journaled=True
    turn_updates.register(turn)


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
    current=datetime.now(timezone.utc)
    for row in s.scalars(select(TaskRun).where(TaskRun.state=="running",TaskRun.lease!=INSTANCE)):
        row.state="blocked" if row.risk else "image" if row.has_images else "paused"
        if row.state!="paused":row.checkpoint=None
        row.updated=now()
        row.version+=1
    # A process can lose its DB connection while the detached producer is
    # finishing.  In that case its lease still names this process but no
    # checkpoint has advanced.  Reconcile the stale lease to the same
    # resumable state rather than leaving the conversation permanently
    # labelled as running.
    for row in s.scalars(select(TaskRun).where(TaskRun.state=="running",TaskRun.lease==INSTANCE)):
        try:
            age=(current-datetime.fromisoformat(row.updated)).total_seconds()
        except (TypeError,ValueError):
            age=STALE_AFTER_SECONDS+1
        if age<=STALE_AFTER_SECONDS:
            continue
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
        if data.get("status") in ("unavailable","error","failed"):continue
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
    runtime = (turn.resume_state or {}).get("runtime_version", 2)
    checkpoint=dict(runtime_version=runtime,text=turn.text,month=turn.month,last=turn.last,policy=turn.policy,skill=turn.skill_id,
         project=turn.project_id,project_rules=getattr(turn,"project_rules",""),documents=list(turn.documents),thread=turn.thread,requests=turn.requests,attempts=turn.attempts,
        compact_through=turn.window.through, receipt_summary=turn.window.summary,
        photo_turn=turn.window.photo_turn,
        steps=[s for s in ctx.log.steps if s["status"]!="running"],
        blocks={k:v for k,v in turn.archive.blocks.items() if k.startswith("s")},
        executed=ctx.executed,records=ctx.records,items=turn.task.items,required=turn.task.required,
        updates=turn.task.updates,file_gaps=turn.task.file_gaps,queued=turn.task.queued,tables=turn.task.tables,focus=turn.task.focus,generated=turn.generated_table,
        workbooks=turn.task.workbooks,
        team_done=turn.task.team_done,team_failed=turn.task.team_failed,team_pending=turn.task.team_pending,team_grants=turn.task.team_grants,
        evidence=dict(values=ev.values,sources=ev.sources,refs=sorted(ev.refs),used=sorted(ev.used),
                      rows=ev.rows,windows=sorted(ev.store_windows),formats=ev.store_formats),
        # Public text is safe to retain and lets the chat page restore a
        # timeout/disconnect result without sending the user to a task page.
        answer=getattr(ctx,"answer",""),masked=getattr(ctx,"masked",""),
        scope={k:getattr(sc,k) for k in ("targets","choices","dates","calls","blocked","resolved")})
    if turn.batch:
        batch=turn.batch
        checkpoint["batch"]=dict(tables=batch.tables,inputs=batch.inputs,ids=batch.ids,tools=sorted(batch.tools),
            warnings=sorted(batch.warnings),focus=batch.focus,script=batch.script,calculated=batch.calculated,
            exported=batch.exported,fetched=[[list(k),v] for k,v in batch.fetched.items()])
        if batch.request and batch.samples:
            spec = batch.request
            checkpoint["overlap"] = dict(
                stores=spec.stores, start=str(spec.start), end=str(spec.end),
                export=spec.export, view=spec.view, buyers=spec.buyers, complete=bool(batch.audit),
                samples=[dict(**{k:v for k,v in asdict(row).items() if k not in ("crm","chats")},
                              crm=sorted(row.crm), chats=sorted(row.chats)) for row in batch.samples.values()])
    return checkpoint


def checkpoint(ctx):
    turn=ctx.turn
    if not turn.journaled:return
    data = checkpoint_data(ctx)
    value = seal(data)
    brief=summary(turn,ctx.records,ctx.log.steps)
    with transaction() as s:
        row=active(s,turn,True)
        row.updated=now()
        row.progress_enc=brief
        edits = turn_updates.pending(turn)
        if edits:
            data["updates"] = turn.task.updates + edits
            value = seal(data)
        row.checkpoint=value
        if turn.project_id or any(r["tool"] == "add_mcp" and r["result"].get("success") for r in ctx.records):
            row.control=stamp(turn)
        row.risk=turn.unknown_effect


def await_approval(ctx, batch, exc):
    """Freeze the exact unexecuted action and continuation, never model credentials."""
    turn = ctx.turn
    need(turn.journaled and not turn.unknown_effect, "上一步结果待核实。", 409)
    state = checkpoint_data(ctx)
    remaining = [call for group in ctx.batches[batch:] for call in group]
    need(len(ctx.jobs) == 1 and remaining, "确认操作必须独立执行。", 409)
    state["attempts"] = max(0, turn.attempts - 1)
    label = ctx.labels.get(exc.tool_name)
    if label and label != exc.tool_name:
        exc.payload["tool_label"] = label
    state["waiting"] = dict(id=exc.approval_id, action=exc.tool_name,
                            calls=remaining, preview=exc.payload.copy())
    if turn.images:
        # Never persist original image bytes. Keep only the same encrypted
        # previews and metadata allowed in a normal conversation.
        state["attachments"] = list(turn.attachments)
        state["blocks"].update({k:v for k,v in turn.archive.blocks.items() if k.startswith("p")})
    checkpoint = seal(state)
    with transaction() as session:
        user = turn.verify(session)
        row = active(session, turn, True)
        need(not row.risk, "上一步操作仍待核实。", 409)
        row.state = "approval"
        row.control = stamp(turn)
        row.checkpoint = checkpoint
        row.progress_enc = summary(turn, ctx.records, ctx.log.steps)
        row.updated = now()
        row.version += 1
        exc.payload.update(task_id=row.id, version=row.version, thread_id=row.thread)
        trace(session, user, "等待确认智能体操作", row.id)


def before_effect(turn, automatic=()):
    if not turn.journaled:return
    with transaction() as s:
        user = turn.verify(s)
        row=active(s,turn,True)
        row.risk=True
        row.updated=now()
        for name in automatic:
            trace(s, user, "智能体自动批准", row.id, name)


def effect_for(turn, name, args):
    from . import agent_runtime,shop_batch
    if name in turn.external:
        return not agent_runtime.read_plan.readonly(turn, name)
    if name == shop_batch.NAME:
        return bool(args.get("export"))
    return name in WRITES-{"run_python"} or name in agent_runtime.RUNTIME_WRITES


def side_effect(turn, job):
    return not job.error and effect_for(turn, job.name, job.args)


@router.post("/{key}/updates")
def update_task(key: str, req: Request, d: dict):
    return turn_updates.submit(req, key, d)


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
    if not data:
        return
    turn.task.updates = list(data.get("updates", ()))
    turn.project_rules = data.get("project_rules", getattr(turn, "project_rules", ""))
    if "evidence" not in data:
        return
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
    turn.window.through=data.get("compact_through",0)
    turn.window.summary=data.get("receipt_summary","")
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
    turn.task.workbooks = data.get("workbooks", [turn.generated_table] if turn.generated_table else [])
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
        shell_data=r["result"].get("data",{})
        if (r["tool"]==developer.SHELL and shell_data.get("exit_code")==0
                and not shell_data.get("test_observation")):
            ctx.seen.add(developer.signature(developer.SHELL,r["resolved"],r["result"]["data"]["version"],ctx.records[:index+1]))
        if r.get("step"):r["step"]=by_id.get(r["step"]["id"],r["step"])
    # Checkpoints created before the CLI failure fix can carry a stale scope
    # block. Reopen only the known no-side-effect install_cli failure so the
    # model can select the native office tool on the next request.
    from . import tool_recovery
    tool_recovery.reopen_after_safe_failure(turn, ctx.records)
    if turn.batch and "batch" in data:
        for k,value in data["batch"].items():
            if k=="fetched":value={tuple(key):row for key,row in value}
            setattr(turn.batch,k,set(value) if k in ("tools","warnings") else value)
    if "overlap" in data and turn.batch:
        d=data["overlap"]
        request=overlap.Request(tuple(d["stores"]), date.fromisoformat(d["start"]), date.fromisoformat(d["end"]),
                                d["export"], d.get("view", "overlap"), d.get("buyers", "none"))
        turn.batch.request=request
        for r in d["samples"]:
            row=overlap.Sample(**(r|dict(chats=set(r["chats"]),crm=set(r["crm"]))))
            turn.batch.samples[row.store,row.day]=row
        if d["complete"]:
            rows = [s for s in turn.batch.samples.values() if s.store in request.stores
                    and d["start"] <= s.day <= d["end"]]
            turn.batch.audit=overlap.Report(request,rows)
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


def require_visible_refs(session, user, data):
    from . import chat

    references = defaultdict(set)
    for name, ident in data.get("evidence", {}).get("refs", []):
        references[name].add(ident)
    allowed = chat.visible_refs(session, user, references)
    need(all((k, v) in allowed for k, ids in references.items() for v in ids), MISSING, 404)


def prepare(s,req,key,version,approval_id=None,*,access_mode="ask"):
    from . import chat
    u,row=visible(s,req,key)
    expected = "approval" if approval_id else "paused"
    need(row.version==version and row.state==expected and not row.risk and row.checkpoint,
         "任务已变更或不能自动继续，请检查执行记录。",409)
    data=unseal(row.checkpoint)
    if approval_id:
        need(isinstance(approval_id, str) and data.get("waiting", {}).get("id") == approval_id,
             "这项确认已失效，请查看当前任务。", 409, "STALE_VERSION")
    require_visible_refs(s, u, data)
    question=dict(text=data["text"],key=row.request_key.split(":",1)[1],month=data["month"],policy=data["policy"],
                  folder=row.folder,skill=data["skill"],profile=row.profile,thread_id=row.thread if data["last"] else "",
                  file_ids=data["documents"])
    question["project"]=data.get("project",project_of(row))
    if row.channel=="developer":question["profile"]=""
    if not data["documents"]:question.pop("file_ids")
    # The client chooses the mode on each request. Never recover a standing
    # consent from a checkpoint, an earlier message or a scheduled workflow.
    question["access_mode"] = access_mode
    turn=chat.prepare(s,req,question,row.channel=="agent1688")
    need(turn.last==data["last"] and matches(row,turn,data),"模型、权限或会话已更新，请重新发起任务。",409)
    need(data.get("requests",0)<60 and data.get("attempts",0)<60,"本轮执行额度已用完，请在会话中继续。",409)
    turn.thread=row.thread
    turn.kernel_ctx.session_id = row.thread
    turn.archive.key=row.id
    turn.resume_state=data
    turn.resume_version=row.version
    if approval_id:
        turn.confirmed_actions.add(approval_id)
        turn.attachments = tuple(data.get("attachments", turn.attachments))
    return turn


def continue_approval(s, req, request, shop):
    """Compatibility path for older clients that confirm on /chat/.../stream."""
    user = auth.current(req, s)
    thread = request.get("thread_id")
    token = request.get("approval_id")
    need(isinstance(thread, str) and isinstance(token, str) and len(token) == 32,
         "确认信息不完整。", 409, "STALE_VERSION")
    rows = s.scalars(select(TaskRun).filter_by(actor_id=user.id, state="approval", thread=thread,
                                             channel="agent1688" if shop else "chat"))
    for row in rows:
        if not row.checkpoint or unseal(row.checkpoint)["waiting"]["id"] != token:
            continue
        turn = prepare(s, req, row.id, row.version, token,
                       access_mode=request.get("access_mode", "ask"))
        need(request.get("text") == turn.text and request.get("policy") == turn.policy
             and (request.get("profile") or "") == row.profile and (request.get("skill") or "") == turn.skill_id
             and request.get("month") == turn.month and (request.get("folder") or "") == row.folder
             and (not request.get("project") or request["project"] == turn.project_id)
             and not any(request.get(k) for k in ("image", "file_id", "file_ids", "attachments")),
             "任务内容或工作区已变化，请重新发起操作。", 409, "STALE_VERSION")
        return turn
    raise Rule("操作已处理或当前会话已变化，请查看任务记录。", 409, "STALE_VERSION")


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
    # Reconcile a lost detached producer before rendering the queue.  This is
    # intentionally a no-op for fresh rows and keeps a browser reconnect from
    # being trapped behind a stale `running` label.
    with transaction() as journal:
        recover(journal)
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
    with transaction() as journal:
        recover(journal)
    with db.Session() as s:
        u,row=visible(s,req,key)
        if row.state == "approval" and row.checkpoint:
            pending = unseal(row.checkpoint)["waiting"]
            prepare(s, req, key, row.version, pending["id"])
            return public(row) | {"approval": pending["preview"]}
        doc=s.scalar(select(Draft).filter_by(id=row.id,actor_id=u.id).options(defer(Draft.result)))
        if doc:
            result=next((m for _,m in chat.visible_messages(s,u,[doc],row.fingerprint,row.channel=="agent1688")),None)
            need(result,MISSING,404)
            return public(row)|dict(answer=result["answer"],steps=result["steps"],sources=result["sources"])
        if row.checkpoint:
            state=unseal(row.checkpoint)
            evidence=state.get("evidence") or {}
            text=state.get("answer") or state.get("masked") or ""
            return public(row)|dict(answer=text,steps=state.get("steps",()),sources=evidence.get("sources",()),
                                  incomplete=state.get("incomplete") or "")
        return public(row)


@router.post("/{key}/resume")
async def resume(key:str,req:Request,d:dict):
    from . import chat
    only(d,("version","approval_id","access_mode"))
    def load():
        with db.Session() as s:
            return prepare(s, req, key, d.get("version"), d.get("approval_id"),
                           access_mode=d.get("access_mode", "ask"))
    turn=await anyio.to_thread.run_sync(load)
    need(turn.run_key not in chat.RUNNING,"该智能体有任务正在运行。",409)
    return chat.DetachedChatStream(turn)


@router.get("/{key}/events")
async def task_events(key: str, req: Request, after: int = 0):
    """Reconnect to a live or recently-finished task SSE stream from ``after``."""
    from .agent_core.events import broker
    from . import chat

    def check_owner():
        with db.Session() as s:
            u, row = visible(s, req, key)
            return u.id, row.thread, row.state

    actor_id, thread_id, _ = await anyio.to_thread.run_sync(check_owner)
    stream = broker.get(key)
    need(stream is not None and stream.actor_id == actor_id, "当前任务没有可续播的实时流。", 410, "STREAM_EXPIRED")
    cursor = max(0, int(after))
    header_id = req.headers.get("last-event-id", "").strip()
    if header_id.isdigit():
        cursor = max(cursor, int(header_id))

    async def body():
        async for frame in stream.subscribe(after=cursor):
            yield frame

    return chat.ChatStream(
        body(),
        media_type="text/event-stream",
        headers={
            "X-Accel-Buffering": "no",
            "X-Junru-Session-ID": thread_id,
            "X-Junru-Task-ID": key,
        },
    )


@router.post("/{key}/cancel")
def cancel(key:str,req:Request,d:dict):
    only(d,("version",))
    with db.write() as (s,_):
        u,row=visible(s,req,key)
        need((d.get("version") is None or row.version==d.get("version")) and row.state in ("running","paused","image","blocked","incomplete","approval"),
             "任务状态已变化，请刷新。",409)
        row.state="cancelled"
        row.version+=1
        row.checkpoint=None
        row.updated=now()
        trace(s,u,"归档未完成任务",row.id)
        return public(row)
