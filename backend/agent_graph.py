"""LangGraph execution for business chat, shop chat and their user-created agents.

The compiled graph is shared. Each run gets new control state and a private TurnContext.
Only the existing SSE projection may leave a node. No checkpoint contains request
objects, tool payloads, member credentials, attachments or model input.
"""
from __future__ import annotations

import asyncio
from contextlib import aclosing
from dataclasses import dataclass, field, replace
from typing import Any, Literal, TypedDict

import anyio
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langsmith import tracing_context

from agent.extended_schemas import EXTRA
from . import (call_edits,turn_updates,developer,agent_team,agent_flow,agent_result,agent_tasks,agent_runtime,
               workspace_files,task_journal,ai_access,chat,chat_media,config,step_notes,
               tool_recovery,lifecycle,read_plan,table_details)
from .agent_context import KINDS
from .core import Rule, need


class ChatState(TypedDict, total=False):
    """Routing state only. Keep the member's content in the request context."""
    allow_tools: bool
    stage: str
    description: str
    retrying: bool
    repairing: bool
    retry_length: bool
    decision: Literal["retry", "tools", "reply", "fallback", "inputs"]
    round_no: int
    before: int
    batch: int
    batch_count: int
    retry_reads: bool
    more_batches: bool
    reused: bool
    covered: bool
    completed: bool
    extension: bool


@dataclass(repr=False)
class TurnContext:
    turn: chat.Turn
    log: chat.Timeline
    records: list[dict] = field(default_factory=list)
    executed: list[str] = field(default_factory=list)
    seen: set[tuple] = field(default_factory=set)
    pending: list[dict] = field(default_factory=list)
    batches: list[list[dict]] = field(default_factory=list)
    jobs: list[chat.Query] = field(default_factory=list)
    masked: str = ""
    answer: str = ""
    verified: str = ""
    timed_out: bool = False
    overlap: Any = None
    corrections: set[str] = field(default_factory=set)
    repair_prompts: set[str] = field(default_factory=set)
    samples: dict = field(default_factory=dict)

    @property
    def labels(self):
        return lifecycle.labels(self.turn)

    def reset(self,emit):
        self.masked=self.answer=""
        self.turn.evidence.buffer=""
        emit(self.log.reset())

    def delta(self,emit,part):
        if not part:return
        if not self.answer.strip() and part.strip():emit(self.log.reply())
        self.answer+=part
        emit(chat.event("delta",text=part))


async def authorize(state: ChatState, runtime: Runtime[TurnContext]):
    ctx=runtime.context
    turn,log,emit=ctx.turn,ctx.log,runtime.stream_writer
    if turn.resume_state is not None:
        task_journal.restore(ctx)
        failures = await anyio.to_thread.run_sync(agent_runtime.deliverables.check_files,turn)
        for failure in failures:
            turn.task.file_gaps[failure["kind"]] = failure["reason"]
        for step in log.steps:emit(chat.event("step",step=step))
    emit(log.begin("核对会话权限"))
    await anyio.to_thread.run_sync(turn.checkpoint)
    detail=f"衔接最近 {len(turn.memory)//2} 轮对话" if turn.memory else "新问题"
    if turn.template and turn.template.mode=="reference":detail+=" · 已参考本会话的表格模板"
    elif turn.template and turn.template.previews:detail+=" · 已附上本会话的参考图"
    if lifecycle.knowledge_public(turn) and turn.profile.get("skills"):
        detail+=" · 已加载"+"、".join("「"+v["name"]+"」" for v in turn.profile["skills"][:4])
    if turn.skill:detail+=" · 已加载「"+turn.skill["name"]+"」"
    if turn.include_excel_guide:detail+=" · 已加载「Excel 工作簿」"
    emit(log.finish(detail))
    opening=step_notes.received(turn.attachments,step_notes.english(turn.text))
    if turn.resume_state is not None:
        emit(log.begin("从最近的任务记录继续"))
        emit(log.finish(f"已保留 {len(ctx.executed)} 次成功操作"))
    ctx.overlap=ctx.overlap or lifecycle.start_overlap(turn,chat.day())
    direct=ctx.overlap is not None and not (turn.batch and turn.batch.audit)
    if direct and turn.batch and turn.batch.compute:
        # Describe the available source, not a finished report. The first model
        # call can submit its program without waiting for any store reads.
        turn.batch.planned=ctx.overlap
        direct=False
    waiting = (turn.resume_state or {}).get("waiting")
    if waiting and turn.confirmed_actions:
        ctx.pending = waiting["calls"]
        direct = False
    else:
        ctx.pending=lifecycle.initial_pending(turn,ctx.records)
    return ChatState(extension=direct,decision="tools" if ctx.pending else "retry",stage="阅读问题",description=opening,allow_tools=True,retrying=False,
                     repairing=False,retry_length=False,round_no=0 if ctx.pending else turn.requests+1)


def proposed_call(turn,value,allowed):
    need(allowed and isinstance(value,dict) and isinstance(value.get("name"),str)
         and value["name"] in turn.allowed and isinstance(value.get("arguments"),dict),
         "模型请求了未开放的工具，请核对权限。",403)
    raw=dict(value["arguments"])
    caption=raw.pop("progress","") if value["name"] not in turn.external else ""
    if not step_notes.public_phrase(caption,28) or len(caption)<2:
        caption=""
    return dict(name=value["name"],arguments=raw,caption=caption)


async def model(state: ChatState, runtime: Runtime[TurnContext]):
    """A node runs exactly one metered request, including on capability retries."""
    ctx=runtime.context
    turn,log,emit=ctx.turn,ctx.log,runtime.stream_writer
    edits = turn_updates.consume(turn)
    if edits:
        emit(log.begin("收到补充要求"))
        emit(log.finish("继续使用已核实的数据。"))
    if turn.task.queued and state["allow_tools"] and turn.attempts<agent_flow.MAX_CALLS:
        ctx.pending=turn.task.queued.copy()
        return ChatState(decision="tools")
    if lifecycle.knowledge_grounded(turn) and not any(lifecycle.knowledge_content(lifecycle.knowledge_method_name(turn,k)) for k in turn.external):
        ctx.masked=lifecycle.knowledge_gap(turn,ctx.records)
        turn.task.incomplete="知识库正文检索未开放"
        ctx.delta(emit,turn.evidence.visible(ctx.masked,True))
        return ChatState(decision="reply")
    if (lifecycle.knowledge_grounded(turn) and
            any(lifecycle.knowledge_content(lifecycle.knowledge_method_name(turn,r["tool"])) and r["result"].get("success")
                for r in ctx.records) and
            not lifecycle.knowledge_evidence(turn,ctx.records)):
        # A model may decide which source to read, but an empty or metadata-only
        # result can never be promoted to a customer-facing factual answer.
        ctx.masked=lifecycle.knowledge_gap(turn,ctx.records)
        turn.task.incomplete="知识库正文未取得可核实内容"
        ctx.delta(emit,turn.evidence.visible(ctx.masked,True))
        return ChatState(decision="reply")
    missing=agent_tasks.outstanding(turn,ctx.records) or turn.task.outstanding(turn,ctx.records)
    # Do not stream a premature "done" while a requested result is still missing.
    hold=bool(missing)
    retryable = (tool_recovery.retry_candidate(ctx.records, ctx.repair_prompts)
                 if state["allow_tools"] and turn.requests < agent_flow.MAX_REQUESTS - 2
                 and turn.attempts < agent_flow.MAX_CALLS and not turn.unknown_effect else None)
    clock=asyncio.get_running_loop().time
    if not state["retrying"]:
        emit(log.begin(state["stage"],turn.model,model=True,purpose=state["description"],finding=ctx.verified))
    proposed=set()
    ctx.pending=[]
    last_at=0
    progress_size=len(log.steps[-1].get("caption",""))
    response=agent_flow.invoke(turn,ctx.records,state["allow_tools"],
                               repairing=state["repairing"],retry_length=state["retry_length"])
    async with aclosing(response):
        async for kind,value in response:
            if kind=="retry_model":
                need(not ctx.pending,"未能完整核对工具请求。",502)
                return ChatState(decision="retry",retrying=True,**value)
            if kind=="recovery":
                emit(log.finish("模型未完整返回，正在调整本次请求。"))
                progress_size=0
                note="Retrying with a shorter request." if step_notes.english(turn.text) else "正在精简本轮请求。"
                if ctx.records:note+=" Keeping existing results." if step_notes.english(turn.text) else "已保留返回的结果。"
                emit(log.begin(value,turn.model,model=True,purpose=note,finding=ctx.verified))
            elif kind=="progress":
                if ctx.masked or ctx.pending or not isinstance(value,str) or not value:continue
                if not step_notes.public_phrase(value,160-progress_size):continue
                if not progress_size or clock()-last_at>0.7:
                    await anyio.to_thread.run_sync(turn.checkpoint)
                    last_at=clock()
                progress_size+=len(value)
                emit(log.progress(value))
            elif kind=="format_error":
                ctx.timed_out=value=="MODEL_TIMEOUT"
                return ChatState(decision="fallback")
            elif kind=="reset":
                ctx.reset(emit)
            elif kind=="call":
                item=proposed_call(turn,value,state["allow_tools"])
                request=(item["name"],config.serialize(item["arguments"]))
                if request not in proposed:
                    proposed.add(request)
                    ctx.pending.append(item)
            elif kind=="text" and not ctx.pending:
                need(isinstance(value,str) and len(ctx.masked)+len(value)<=agent_flow.MAX_ANSWER,
                     "模型回复过长，请缩小范围。")
                if not ctx.masked or clock()-last_at>0.7:
                    await anyio.to_thread.run_sync(turn.checkpoint)
                    last_at=clock()
                ctx.masked+=value
                if not hold and not retryable:ctx.delta(emit,turn.evidence.visible(value))
    await anyio.to_thread.run_sync(turn.checkpoint)
    close_input = not ctx.pending or any(
        task_journal.effect_for(turn, call["name"], call["arguments"]) for call in ctx.pending
    )
    if turn_updates.consume(turn, close=close_input):
        # A new instruction arrived while generating the previous proposal.
        # Discard the unexecuted proposal, never an already completed action.
        ctx.pending.clear()
        if ctx.answer:
            ctx.reset(emit)
        else:
            ctx.masked = ""
        emit(log.finish("收到补充要求，已调整下一步。"))
        return ChatState(decision="retry", stage="按补充要求继续",
                         description="沿用已有数据，核对新要求。", round_no=turn.requests+1,
                         retrying=False, repairing=False, retry_length=False)
    directory_only=lifecycle.knowledge_grounded(turn) and ctx.records and all(
        lifecycle.knowledge_list(turn,c["name"]) for c in ctx.pending)
    if (not ctx.pending or directory_only) and hold and state["allow_tools"] and turn.attempts<agent_flow.MAX_CALLS and turn.requests<agent_flow.MAX_REQUESTS:
        ctx.pending=lifecycle.knowledge_retry(turn,ctx.records) or ctx.pending
    if not ctx.pending:
        if retryable:
            # Keep the speculative reply private while an actionable result is missing.
            ctx.repair_prompts.update(r["id"] for r in ctx.records if tool_recovery.auto_repairable(r))
            ctx.masked = ""
            turn.work_pending = ("上次尝试尚未完成。请根据错误回执修改调用参数，或换用其他已授权方法。"
                                 "复用已有数据。确需用户补充时说明具体缺口，不能重复已成功的写入。")
            emit(log.finish("已保留数据，正在尝试修正。"))
            return ChatState(decision="retry", stage="修复工具错误",
                             description="检查未完成的操作并选择下一步。",
                             round_no=turn.requests+1, retrying=False, repairing=True, retry_length=False)
        if hold:
            ctx.masked=""
            unavailable="compute" in turn.task.required and agent_runtime.SCRIPT not in turn.allowed and "run_python" not in turn.allowed
            if not unavailable and missing not in ctx.corrections and state["allow_tools"] and turn.requests<agent_flow.MAX_REQUESTS-1 and turn.attempts<agent_flow.MAX_CALLS:
                ctx.corrections.add(missing)
                turn.work_pending=missing
                emit(log.finish("仍有未交付的项目，继续处理。"))
                return ChatState(decision="retry",stage="补齐未完成的项目",description="对照原问题核对所需的明细和文件。",
                                 round_no=turn.requests+1,retrying=False,repairing=False,retry_length=False)
            if turn.task.outstanding(turn,ctx.records):
                ctx.masked=turn.task.mark_incomplete(turn,ctx.records)
                if unavailable:ctx.masked+=" 当前账号或所选技能未开放云端计算。"
            else:
                ctx.masked=agent_tasks.unfinished(turn,ctx.records)
                turn.task.incomplete="部分操作"
            log.steps[-1]["partial_result"]=True
            log.steps[-1]["incomplete"]=True
            ctx.delta(emit,turn.evidence.visible(ctx.masked,True))
        ctx.delta(emit,turn.evidence.visible("",True))
        need(ctx.answer.strip(),"模型没有返回答复，请重试。",502,"EMPTY_COMPLETION")
        emit(log.finish("仍有未完成项目" if turn.task.incomplete else "已根据本轮查询作答" if ctx.executed else "已回复"))
        return ChatState(decision="reply")
    if hold or retryable:ctx.masked=""
    elif ctx.masked:ctx.reset(emit)
    turn.work_pending=""
    labels=ctx.labels
    selected=dict.fromkeys(labels[item["name"]] for item in ctx.pending)
    emit(log.finish("模型选择 · "+"、".join(selected)))
    if turn.batch and turn.batch.planned and any(item["name"] in (lifecycle.batch_name(),agent_runtime.SCRIPT,lifecycle.inspect_name(),developer.CLI) and
            item["arguments"].get("source") in ("inputs","current") for item in ctx.pending):
        need(turn.attempts+len(ctx.overlap.stores)<agent_flow.MAX_CALLS,"本轮剩余查询次数不足以读取指定店铺。")
        return ChatState(decision="inputs")
    return ChatState(decision="tools")


async def fallback(state: ChatState, runtime: Runtime[TurnContext]):
    """Present only previously verified facts, with no further tool calls."""
    ctx=runtime.context
    turn,log,emit=ctx.turn,ctx.log,runtime.stream_writer
    scope=turn.scope_state
    if turn_updates.consume(turn, close=True):
        turn.task.incomplete = "本次补充尚未处理"
    gap=lifecycle.knowledge_gap(turn,ctx.records)
    if gap:
        if ctx.masked:ctx.reset(emit)
        ctx.masked=gap
        turn.task.incomplete="核实知识库资料"
        ctx.delta(emit,turn.evidence.visible(gap,True))
        emit(log.finish("本轮未取得可核实的正文"))
        return ChatState(decision="reply")
    need(not ctx.pending and not scope.blocked and not scope.choices,
         "未能完成查询，请补充对象或日期后重试。",502)
    count=sum(bool(src.get("file_id")) for src in turn.evidence.sources)
    # An external result may look like an ERP table. It must not be rendered
    # as a trusted ledger row, or suppress verified results from other tools.
    visible=[r for r in ctx.records if r["tool"] not in turn.external and
             r["tool"] not in lifecycle.shop_guides() and r["tool"]!="list_1688_stores"]
    en=step_notes.english(turn.text)
    if turn.task.team_done or turn.task.team_failed:
        text=agent_team.summary(turn)
    elif turn.batch and turn.batch.audit:
        text=agent_tasks.unfinished(turn,ctx.records)
    elif count:
        text=(f"Files generated: {count}. You can download them below." if en else
              f"已生成 {count} 个文件，可在下方下载。模型未完成文字说明，请核对文件和执行记录。")
    else:
        # Long traces already have per-call results in the expandable execution log.
        if (ctx.timed_out or turn.partial) and len(visible)>3:
            text=agent_result.execution(visible,en)
        else:
            text=agent_result.render(visible,agent_flow.MAX_ANSWER-(128 if ctx.timed_out else 0),partial=ctx.timed_out,english=en)
    if ctx.timed_out:
        reason=("The model timed out while preparing the response. Completed steps are saved." if en else
                "模型整理答复时超时，已保留实际执行记录。")
        if not text and any(r["result"]["success"] for r in ctx.records):
            text="Review the completed steps in the activity log." if en else "可展开执行记录查看已完成的步骤。"
        if text:text="> "+reason+"\n\n"+text
    if (ctx.timed_out or turn.partial) and not count and turn.excel_method and text:
        text+="\n\n"+("No Excel file was created." if en else "Excel 未生成。")
    need(text and len(text)<=agent_flow.MAX_ANSWER,"模型没有完成答复，请重试。",502,"MODEL_NO_ANSWER")
    await anyio.to_thread.run_sync(turn.checkpoint)
    if ctx.masked:ctx.reset(emit)
    turn.evidence.buffer=""
    ctx.masked=text
    ctx.delta(emit,turn.evidence.visible(text,True))
    if ctx.timed_out:
        log.steps[-1]["partial_result"]=True
        if not turn.task.incomplete:turn.task.incomplete="模型未完成答复"
    emit(log.finish("已保留本轮结果" if ctx.timed_out else "已展示本轮查询结果"))
    return ChatState(decision="reply")


async def plan_batches(state: ChatState, runtime: Runtime[TurnContext]):
    ctx=runtime.context
    turn,log,emit=ctx.turn,ctx.log,runtime.stream_writer
    scope=turn.scope_state
    history=scope.calls or scope.previous.get("calls",[])
    if ctx.pending and "parallel" not in ctx.pending[0]:
        if turn.batch:ctx.pending=lifecycle.batch_coalesce(turn,ctx.pending)
        ctx.pending=tool_recovery.split_ranges(ctx.pending,agent_flow.MAX_CALLS,history)
    if any(p.get("segment") for p in ctx.pending):
        emit(log.begin("核对投放日期"))
        emit(log.finish("单次最多查询 31 天，已按连续日期分段查询，不重复计算交界日。"))
    ctx.batches=list(chat.groups(ctx.pending,turn.concurrency))
    return ChatState(before=len(ctx.records),batch=0,batch_count=len(ctx.batches),reused=False,covered=False)


async def resolve_batch(state: ChatState, runtime: Runtime[TurnContext]):
    """Resolve each batch after its dependencies have updated the conversation scope."""
    ctx=runtime.context
    turn,labels=ctx.turn,ctx.labels
    scope=turn.scope_state
    ctx.jobs=[]
    reused,covered=state["reused"],state["covered"]
    for item in ctx.batches[state["batch"]]:
        if turn.attempts>=agent_flow.MAX_CALLS:
            turn.partial=True
            break
        name=item["name"]
        if name=="load_skill" and any(r["tool"]==name and r.get("repairable")
                and r["args"]==item["arguments"] for r in ctx.records):
            reused=True
            continue
        title="查找业务对象" if name=="find_subjects" else "查询"+labels[name]
        if name in EXTRA or name in turn.external or name in turn.task.capabilities or name in (lifecycle.batch_name(),table_details.TOOL):title=labels[name]
        if name==developer.SHELL:turn.task.expect("tool/"+name,"运行并核对 Shell 命令")
        job=chat.Query(name,item["arguments"],title,item["caption"],segment=item.get("segment",""),span=item.get("span",()))
        try:
            job.raw = call_edits.expand(name, job.raw, ctx.records)
            raw=agent_tasks.with_results(job.raw,ctx.records) if name=="run_python" else job.raw
            args=await anyio.to_thread.run_sync(turn.resolve_sync,name,raw)
            signature=developer.signature(name,args,turn.project_version,ctx.records)
            if signature in ctx.seen or agent_result.covered_plan(name,args,ctx.records):
                previous = next((r for r in reversed(ctx.records) if r["tool"] == name
                                 and r.get("resolved") == args), None)
                if (previous and not previous["result"].get("success") and signature in ctx.seen
                        and name in call_edits.EDITABLE | {lifecycle.batch_name()}):
                    job.args = args
                    previous_reason = previous["result"].get("error", "上次调用失败")
                    job.error = Rule(previous_reason if previous["result"].get("error_code") == "REPAIR_REQUIRED"
                                     else f"未重复执行。请修改调用参数。{previous_reason}", 422, "REPAIR_REQUIRED")
                    if "location" in previous["result"]:
                        job.error.location = previous["result"]["location"]
                    ctx.jobs.append(job)
                    turn.attempts += 1
                    continue
                reused=True
                continue
            if agent_result.covered_status(name,args,ctx.records):
                reused=covered=True
                continue
            ctx.seen.add(signature)
            job.args=args
            job.targets=scope.targets.copy()
            job.detail="MCP 服务" if name in turn.external else chat.describe(scope,name,args)
            if args.get("date_basis")=="entered":job.title="查询录单记录"
        except (ValueError,Rule) as exc:
            if isinstance(exc,Rule) and exc.status in (401,403):raise
            job.error=exc
        ctx.jobs.append(job)
        turn.attempts+=1
    return ChatState(reused=reused,covered=covered,retry_reads=False)



def begin_job(ctx,job,emit):
    turn,log=ctx.turn,ctx.log
    store=job.args.get("store","")
    hint=next((s.removeprefix("1688") for s in turn.shop_names if store in (s,s.removeprefix("1688"))),"")
    if job.name==lifecycle.batch_name() and job.args.get("code"):
        job.title="运行本次分析脚本"
    if job.name==lifecycle.shop_detail() and job.args.get("view")=="messages":
        job.title="1688 询盘聊天记录"
    label=lifecycle.decorate_tool_label(job.name,job.args)
    if label:job.title=label
    if job.name in lifecycle.shop_lookups() and job.args.get("solution_id"):
        job.title="1688 SKA 方案核对" if not job.previous_step else "重试 · 1688 SKA 方案核对"
    if job.segment:hint=" · ".join(filter(None,(hint,job.segment)))
    frame=log.begin(job.title,"核对条件与可见范围",job.name,caption=job.caption,
                    summary=hint,inspect=turn.archive.key,
                    purpose=step_notes.purpose(job.name,job.args) if not job.error else "")
    job.step=log.steps[-1]
    turn.archive.capture(job,"running")
    emit(frame)


def fail_job(ctx,job,emit,can_retry):
    turn,log=ctx.turn,ctx.log
    exc=job.error
    code=exc.code if isinstance(exc,Rule) else "INVALID_ARGUMENT"
    reason=exc.message if isinstance(exc,Rule) else "该工具的参数不完整或不符合要求，请核对条件。"
    turn.archive.capture(job,"error",reason)
    if (can_retry and code in tool_recovery.TRANSIENT and tool_recovery.readonly(job.name)
            and turn.attempts<agent_flow.MAX_CALLS):
        job.retry=True
        turn.attempts+=1
        emit(log.finish(reason+"正在核对授权并重试。",True,step=job.step))
        return
    job.repair=tool_recovery.repairable(job,ctx.records)
    if code in ("BATCH_INPUT","TASK_INPUT") or job.name in (lifecycle.batch_name(),"run_python",agent_runtime.SCRIPT,read_plan.NAME,developer.SHELL) and code in ("JOB_FAILED","INVALID_ARGUMENT"):
        job.repair=not any(r["tool"]==job.name and r.get("repairable") and r["args"]==job.raw for r in ctx.records)
    if lifecycle.knowledge_method(turn,job.name) and code=="INVALID_ARGUMENT":
        job.repair=not any(r["tool"]==job.name and r.get("repairable") for r in ctx.records)
    if code=="AMBIGUOUS":emit(log.finish("同名对象，等待用户说明",step=job.step))
    elif job.repair:emit(log.finish(reason+"已请智能体核对条件。",True,step=job.step))
    else:emit(log.finish(reason,True,step=job.step))
    if tool_recovery.stops_scope(turn, job, code):
        turn.scope_state.blocked = True


def complete_job(ctx,job,emit):
    turn,log=ctx.turn,ctx.log
    scope=turn.scope_state
    if job.name=="find_subjects" or job.name=="search_customers" and job.args.get("query"):
        rows=job.data["items"] if job.name=="find_subjects" else [
            turn.directory.get("customer",row["customer_id"]) for row in job.data["items"]]
        scope.bind_search(rows,job.data["total"])
        job.targets=scope.targets.copy()
        if not scope.blocked:job.detail=KINDS[scope.target["kind"]]+" · "+scope.target["label"]
    for old in tool_recovery.corrected_steps(job, ctx.records):
        old["recovered"]=True
        emit(chat.event("step",step=old))
    if job.name in lifecycle.shop_sheets():
        for r in ctx.records:
            if r["tool"]=="load_skill" and r.get("repairable") and not r["step"].get("recovered"):
                r["step"]["skipped"]=True
                emit(chat.event("step",step=r["step"]))
    summary=chat.outcome(job.name,job.data)
    if job.segment:summary=job.segment+" · "+summary
    turn.archive.capture(job,"done")
    detail=summary if summary.startswith(job.detail+" · ") else job.detail+" · "+summary
    emit(log.finish(detail,summary=summary,step=job.step,finding=step_notes.finding(job.name,job.data)))


async def finish_job(ctx, job, emit, can_retry):
    if not job.error:
        await anyio.to_thread.run_sync(agent_runtime.deliverables.verify_job, ctx.turn, job)
    if job.error:
        fail_job(ctx, job, emit, can_retry)
    else:
        complete_job(ctx, job, emit)


async def dispatch(ctx,jobs,emit,*,can_retry):
    # The scheduler owns cross-run user and store permits. Tool completion
    # updates the timeline immediately, regardless of the eventual record order.
    # A batch is a barrier. Each internal read acquires its own user/store slot.
    if len(jobs)==1 and jobs[0].name==agent_team.NAME:
        job=jobs[0]
        begin_job(ctx,job,emit)
        if not job.error:
            job.data=await agent_team.Group(ctx,job,emit).run()
        await finish_job(ctx, job, emit, False)
        return
    if len(jobs)==1 and jobs[0].name==lifecycle.batch_name():
        job=jobs[0]
        begin_job(ctx,job,emit)
        def progress(message):
            job.step["summary"]=message
            emit(chat.event("step",step=job.step))
        if not job.error:
            try:
                ctx.turn.batch.results=ctx.records
                job.data=await lifecycle.batch_execute(ctx.turn,job.args,progress)
            except (ValueError,Rule) as exc:
                if isinstance(exc,Rule) and exc.status in (401,403,409):raise
                job.error=exc
        await finish_job(ctx, job, emit, False)
        return
    async with aclosing(chat.dispatch_queries(ctx.turn,jobs)) as stream:
        async for job,started in stream:
            if started:begin_job(ctx,job,emit)
            else:await finish_job(ctx, job, emit, can_retry)


async def tools(state: ChatState, runtime: Runtime[TurnContext]):
    ctx=runtime.context
    if any(task_journal.side_effect(ctx.turn,j) for j in ctx.jobs):
        # Ask before the write-ahead marker. An unapproved proposal has no
        # effect and can be resumed from its original inputs without replanning.
        for job in ctx.jobs:
            if job.error or job.name == lifecycle.batch_name():
                continue
            try:
                await anyio.to_thread.run_sync(ctx.turn.kernel.check_policy, ctx.turn, job.name, job.args)
            except chat.ConfirmationRequired as exc:
                await anyio.to_thread.run_sync(task_journal.await_approval, ctx, state["batch"], exc)
                raise
        await anyio.to_thread.run_sync(task_journal.before_effect,ctx.turn)
    await dispatch(ctx,ctx.jobs,runtime.stream_writer,can_retry=True)
    return ChatState(retry_reads=any(j.retry for j in ctx.jobs))


async def retry_reads(state: ChatState, runtime: Runtime[TurnContext]):
    """Only the failed, transient, read-only subset may use this edge."""
    ctx=runtime.context
    retry=[j for j in ctx.jobs if j.retry]
    await asyncio.sleep(1 if any(j.error.code=="CONNECTOR_RATE_LIMITED" for j in retry) else .25)
    await anyio.to_thread.run_sync(ctx.turn.checkpoint)
    replacements={id(j):replace(j,error=None,step=None,retry=False,previous_step=j.step,
                                caption="",title="重试 · "+j.title) for j in retry}
    ctx.jobs=[replacements.get(id(j),j) for j in ctx.jobs]
    await dispatch(ctx,list(replacements.values()),runtime.stream_writer,can_retry=False)
    return ChatState(retry_reads=False)


async def collect(state: ChatState, runtime: Runtime[TurnContext]):
    ctx=runtime.context
    turn=ctx.turn
    for job in ctx.jobs:
        if job.name in turn.external and not lifecycle.read_only(turn,job.name) and job.error and not lifecycle.knowledge_method(turn,job.name):
            turn.unknown_effect=True
        if job.name==read_plan.NAME and not job.error:
            turn.task.queued.extend(read_plan.schedule(turn,job.data))
            job.data.pop("requests")
        result,subject=chat.record_query(turn,job,ctx.executed)
        agent_runtime.deliverables.observe(turn, job)
        if job.error:
            result["error_code"]=(job.error.code if isinstance(job.error,Rule) else "INVALID_ARGUMENT")
            result["retryable"]=bool(job.repair)
            if hasattr(job.error, "location"):
                result["location"] = job.error.location
            if job.repair and job.name in call_edits.EDITABLE and "repair" not in job.raw:
                result["repair_ref"] = f"jr_{state['round_no']}_{len(ctx.records)}"
        if (job.name in developer.LABELS or job.name==developer.SHELL) and result.get("success"):
            # Lazy selection and edits can advance the bound version within a batch.
            ctx.seen.add(developer.signature(job.name,job.args,turn.project_version,ctx.records))
        ctx.records.append(dict(tool=job.name,args=job.raw,id=f"jr_{state['round_no']}_{len(ctx.records)}",
            round=state["round_no"],result=result,resolved=job.args,subject=subject,title=job.title,
            repairable=job.repair,step=job.step,filter_label=job.args.get("status","")))
    if ctx.pending and 'parallel' in ctx.pending[0]:
        del turn.task.queued[:len(ctx.batches[state["batch"]])]
    ctx.jobs=[]
    if ctx.records and ctx.records[-1]["tool"]==developer.SHELL and ctx.records[-1]["result"].get("data",{}).get("passed"):
        ctx.seen.add(developer.signature(developer.SHELL,ctx.records[-1]["resolved"],turn.project_version,ctx.records))
    if turn.task.items:
        plan=next((s for s in reversed(ctx.log.steps) if s.get("tool")==agent_runtime.PLAN and s.get("status")=="done"),None)
        if plan:
            plan["plan"]=[dict(title=i["title"],done=i["done"]) for i in turn.task.checklist(turn,ctx.records)]
            runtime.stream_writer(chat.event("step",step=plan))
    await anyio.to_thread.run_sync(task_journal.checkpoint,ctx)
    allow=state["allow_tools"] and not turn.scope_state.blocked and not turn.unknown_effect
    index=state["batch"]+1
    return ChatState(batch=index,allow_tools=allow,more_batches=allow and not turn.partial and index<state["batch_count"])


async def review(state: ChatState, runtime: Runtime[TurnContext]):
    ctx=runtime.context
    turn,log,emit=ctx.turn,ctx.log,runtime.stream_writer
    allow=state["allow_tools"]
    batch=ctx.records[state["before"]:]
    stage,description=step_notes.review(batch)
    en=step_notes.english(turn.text)
    stage=step_notes.stage_title(batch,stage,en)
    ctx.verified=step_notes.verified(batch,en)
    if en:description="Checking the returned information against your request." if batch else "Using the results already received."
    if state["reused"] and len(ctx.records)==state["before"]:
        turn.work_pending = ("这些参数已有结果，请直接沿用先前回执，不再重复同一请求。"
                             "按原需求继续其他工作；若已满足，直接回答。")
        emit(log.begin("复用已有结果"))
        emit(log.finish("已保留上次结果和其他可用工具。"))
    if turn.attempts>=agent_flow.MAX_CALLS:
        turn.summarize=True
        allow=False
        if turn.partial:
            emit(log.begin("汇总已完成的查询"))
            emit(log.finish(f"已执行 {turn.attempts} 次工具调用，剩余请求未执行。"))
    if turn.requests>=agent_flow.MAX_REQUESTS-1:allow=False
    ctx.batches=[]
    ctx.pending=[]
    return ChatState(stage=stage,description=description,allow_tools=allow,round_no=turn.requests+1,
                     retrying=False,repairing=False,retry_length=False)


async def save(state: ChatState, runtime: Runtime[TurnContext]):
    ctx=runtime.context
    turn=ctx.turn
    need(ctx.answer.strip(),"模型未完成答复，请重新提问。")
    if not turn.task.incomplete and turn.task.outstanding(turn,ctx.records):
        note="\n\n> "+turn.task.mark_incomplete(turn,ctx.records)
        ctx.log.steps[-1]["incomplete"]=True
        ctx.masked+=note
        ctx.delta(runtime.stream_writer,note)
    extra="" if ctx.timed_out else agent_tasks.delivery(turn,ctx.answer)
    if extra and len(ctx.masked)+len(extra)<=agent_flow.MAX_ANSWER:
        ctx.masked+=extra
        ctx.delta(runtime.stream_writer,extra)
    if turn.partial:
        note=f"\n\n> 本次已执行 {turn.attempts} 次工具调用，部分请求尚未执行。以上仅涵盖已返回的数据。"
        ctx.masked+=note
        ctx.delta(runtime.stream_writer,note)
    if not turn.task.incomplete:
        if turn.unknown_effect:
            turn.task.incomplete = "操作结果待核实"
        elif turn.task.file_gaps:
            turn.task.incomplete = "、".join(turn.task.file_gaps.values())
        elif turn.partial:
            turn.task.incomplete = "部分操作未执行"
        elif (any(not r["result"].get("success") for r in ctx.records)
              and not any(r["result"].get("success") and r["tool"] not in agent_runtime.deliverables.DIRECTORY
                          for r in ctx.records)):
            turn.task.incomplete = "没有取得可用的执行结果"
    if turn.task.incomplete:
        ctx.log.steps[-1]["incomplete"] = True
    turn.task.delivery = agent_runtime.deliverables.outcome(turn, ctx.records)
    await anyio.to_thread.run_sync(turn.persist,ctx.answer,ctx.masked,ctx.log.steps,ctx.executed)
    return ChatState(completed=True)


async def extensions(state: ChatState, runtime: Runtime[TurnContext]):
    return await lifecycle.on_extension(ctx=runtime.context,runtime=runtime)


def build_chat_graph():
    """Build the generic lifecycle graph.

    Business-specific implementations are reached through adapter modules and
    lifecycle hooks.  Keeping the graph construction here preserves the SSE
    contract while the model remains responsible for selecting tools.
    """
    graph=StateGraph(ChatState,context_schema=TurnContext)
    for node in (authorize,extensions,model,plan_batches,resolve_batch,tools,retry_reads,collect,review,fallback,save):
        graph.add_node(node)
    graph.add_edge(START,"authorize")
    graph.add_conditional_edges("authorize",lambda s:"extensions" if s["extension"] else s["decision"],
                                {"extensions":"extensions","tools":"plan_batches","retry":"model"})
    graph.add_conditional_edges("extensions",lambda s:s["decision"],{"reply":"save","tools":"plan_batches","retry":"model"})
    graph.add_conditional_edges("model",lambda s:s["decision"],
        {"tools":"plan_batches","inputs":"extensions","retry":"model","reply":"save","fallback":"fallback"})
    graph.add_edge("plan_batches","resolve_batch")
    graph.add_edge("resolve_batch","tools")
    graph.add_conditional_edges("tools",lambda s:s["retry_reads"],{True:"retry_reads",False:"collect"})
    graph.add_edge("retry_reads","collect")
    graph.add_conditional_edges("collect",lambda s:s["more_batches"],{True:"resolve_batch",False:"review"})
    graph.add_conditional_edges("review",lambda s:s.get("decision")=="reply",{True:"save",False:"model"})
    graph.add_edge("fallback","save")
    graph.add_edge("save",END)
    return graph.compile(checkpointer=False,name="junru_chat")


CHAT_GRAPH=build_chat_graph()

async def stream_turn(turn,log):
    """Expose custom SSE frames only. A done event requires a successful save and graph exit."""
    ctx=TurnContext(turn,log)
    turn.task_records=ctx.records
    # A request can plan several batches. Internal graph steps must not replace
    # or narrow the two separate, metered limits.
    options={"recursion_limit":4*agent_flow.MAX_REQUESTS+5*agent_flow.MAX_CALLS+8}
    completed=False
    with workspace_files.selected(turn.directory_id),tracing_context(enabled=False,parent=False):
        stream=CHAT_GRAPH.astream(ChatState(completed=False),config=options,context=ctx,
                                  stream_mode=["custom","values"],version="v2")
        async with aclosing(stream):
            async for part in stream:
                if part["type"]=="custom":yield part["data"]
                elif part["type"]=="values":completed=part["data"].get("completed",False)
    need(completed,"回复尚未保存，请核对会话记录。",502)
    yield chat.event("done",thread_id=turn.thread,sources=turn.evidence.sources,skill=turn.skill_name,
                     delivery=turn.task.delivery,
                     **(dict(question=turn.full_question) if turn.task.updates else {}),
                     model=turn.model,steps=log.steps,month=turn.month,attachments=list(turn.attachments),
                     **(dict(project=turn.project_id,folder=turn.directory_id) if turn.project_id else {}),
                     **(dict(plan=turn.task.checklist(turn,ctx.records)) if turn.task.items or turn.task.required else {}),
                     **(dict(incomplete=turn.task.incomplete) if turn.task.incomplete else {}),
                     **table_details.public(turn.archive.key,turn.profile.get("id"),turn.batch.tables if turn.batch else [],
                                            turn.evidence.sources,turn.batch.focus if turn.batch else 0,
                                            bool(turn.batch and turn.batch.exported)),
                     **chat_media.public(ctx.answer,turn.archive.key,turn.shop,turn.profile.get("id")))
