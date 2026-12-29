"""LangGraph execution for business chat, shop chat and their user-created agents.

The compiled graph is shared. Each run gets new control state and a private TurnContext.
Only the existing SSE projection may leave a node. No checkpoint contains request
objects, tool payloads, member credentials, attachments or model input.
"""
from __future__ import annotations

import asyncio
import re
from contextlib import aclosing
from dataclasses import dataclass, field, replace
from typing import Literal, TypedDict

import anyio
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langsmith import tracing_context

from . import (agent_flow, agent_result, agent_runtime, agent_tasks, artifacts, call_edits,
               chat, chat_media, config, lifecycle, step_notes, task_journal, tool_adapters,
               tool_recovery, turn_updates, workspace_files)
from .agent_core.doom_loop import DoomLoopDetector
from .core import Rule, need


class ChatState(TypedDict, total=False):
    """Routing state only. Keep the member's content in the request context."""
    allow_tools: bool
    stage: str
    description: str
    retrying: bool
    repairing: bool
    retry_length: bool
    decision: Literal["retry", "tools", "reply", "fallback"]
    round_no: int
    before: int
    batch: int
    batch_count: int
    retry_reads: bool
    more_batches: bool
    reused: bool
    covered: bool
    completed: bool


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
    corrections: set[str] = field(default_factory=set)
    repair_prompts: set[str] = field(default_factory=set)
    doom: DoomLoopDetector = field(default_factory=DoomLoopDetector)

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


def _progress_only(text):
    """A progress caption is never a completed assistant answer."""
    if not isinstance(text,str) or not text.strip():
        return False
    value=re.sub(r"\s+", " ", text).strip()
    return bool(re.fullmatch(r"(?:【进度】[^【】]{2,240})+", value))


async def authorize(state: ChatState, runtime: Runtime[TurnContext]):
    ctx=runtime.context
    turn,log,emit=ctx.turn,ctx.log,runtime.stream_writer
    if turn.resume_state is not None:
        task_journal.restore(ctx)
        await anyio.to_thread.run_sync(lifecycle.restore_references, ctx)
        failures = await anyio.to_thread.run_sync(agent_runtime.deliverables.check_files,turn)
        for failure in failures:
            turn.task.file_gaps[failure["target"]] = failure["reason"]
        for step in log.steps:emit(chat.event("step",step=step))
    emit(log.begin("核对会话权限"))
    await anyio.to_thread.run_sync(turn.checkpoint)
    emit(log.finish(lifecycle.opening(turn)))
    opening=step_notes.received(turn.attachments,step_notes.english(turn.text))
    if turn.resume_state is not None:
        emit(log.begin("从最近的任务记录继续"))
        emit(log.finish(f"已保留 {len(ctx.executed)} 次成功操作"))
    waiting = (turn.resume_state or {}).get("waiting")
    ctx.pending = waiting["calls"] if waiting and turn.confirmed_actions else []
    return ChatState(decision="tools" if ctx.pending else "retry",stage="阅读问题",
                     description=opening,allow_tools=True,retrying=False,repairing=False,
                     retry_length=False,round_no=0 if ctx.pending else turn.requests+1)


def proposed_call(turn,value,allowed):
    from . import execution_profile
    # Checkpoints and provider context can contain the pre-VM
    # ``project_command`` name even after a turn has been granted only the
    # shared ``project_shell`` capability.  Normalize that compatibility call
    # before authorization so one stale tool name does not consume a model
    # retry or terminate an otherwise recoverable task.
    if (isinstance(value, dict) and value.get("name") == "project_command"
            and "project_command" not in turn.allowed
            and "project_shell" in turn.allowed):
        value = value | {"name": "project_shell"}
    if execution_profile.vm_only() and isinstance(value, dict) and value.get("name") in {
            "create_presentation", "create_document", "create_workbook", "draw_chart",
            "run_python", "run_skill_script"}:
        raise Rule("生产执行模式只允许通过共享虚拟机脚本完成该操作。",403,"FORBIDDEN")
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
    if lifecycle.disconnected(turn):
        ctx.masked=lifecycle.knowledge_gap(turn,ctx.records)
        turn.task.incomplete="知识库正文检索未开放"
        ctx.delta(emit,turn.evidence.visible(ctx.masked,True))
        return ChatState(decision="reply")
    ungrounded = lifecycle.missing_evidence(turn, ctx.records)
    # Never withhold replies from regex file guessing; only honour an explicit
    # model-authored task_plan when the model itself declared pending items.
    missing=turn.task.outstanding(turn,ctx.records)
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
            if kind in ("thinking","text","progress") and turn_updates.pending(turn):
                # Instant OpenCode-style steering: abort the stale in-flight
                # model stream as soon as the user submits a mid-turn update.
                ctx.pending.clear()
                break
            if kind=="retry_model":
                need(not ctx.pending,"未能完整核对工具请求。",502)
                return ChatState(decision="retry",retrying=True,**value)
            if kind=="recovery":
                # The preceding model stream may already have yielded a
                # partial tool call before timing out.  It has not reached
                # dispatch, so retaining it would make the following
                # retry_model branch treat a recoverable timeout as a broken
                # request.  Drop the unexecuted proposal and let the compact
                # retry choose again from the saved records.
                ctx.pending.clear()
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
            elif kind=="thinking":
                if not isinstance(value,str) or not value:continue
                emit(log.thinking(value))
            elif kind=="format_error":
                ctx.timed_out=value=="MODEL_TIMEOUT"
                return ChatState(decision="fallback")
            elif kind=="reset":
                ctx.reset(emit)
            elif kind=="call":
                # Explicit plan mode is a user-facing contract.  Do not let a
                # provider jump straight to a write or query before the plan
                # receipt has been recorded.
                if getattr(turn,"plan_mode",False) and not turn.task.items:
                    raw_name=value.get("name") if isinstance(value,dict) else ""
                    if raw_name != agent_runtime.PLAN:
                        continue
                try:
                    item=proposed_call(turn,value,state["allow_tools"])
                except Rule as exc:
                    # A hallucinated tool name or malformed arguments never
                    # executed anything. Return the contract error to the model
                    # and let it select again instead of ending the whole turn
                    # as a terminal 403 (the user's completed query records stay
                    # available for the follow-up call).
                    ctx.pending.clear()
                    ctx.masked=""
                    turn.work_pending=("上一轮工具调用未通过目录或参数校验，尚未执行。"
                                       + str(getattr(exc,"message",exc))
                                       + "请只调用本轮已开放工具目录中的工具，并传入 JSON 对象 arguments。")
                    emit(log.finish("工具选择不符合目录，重新选择"))
                    return ChatState(decision="retry", stage="调整工具选择",
                                     description="复用已核实的查询结果，按已开放工具目录重新选择下一步。",
                                     round_no=turn.requests+1, retrying=False,
                                     repairing=False, retry_length=False)
                request=(item["name"],config.serialize(item["arguments"]))
                if request not in proposed:
                    proposed.add(request)
                    ctx.pending.append(item)
            elif kind=="text" and not ctx.pending:
                need(isinstance(value,str) and len(ctx.masked)+len(value)<=agent_flow.MAX_ANSWER,
                     "模型回复过长，请缩小范围。")
                # A provider may emit a legacy DSML control packet as ordinary
                # text after a failed tool call.  Never stream or persist that
                # packet as the assistant's answer.  Let the normal repair
                # loop choose a valid JSON/tool call instead.
                if chat.contains_packet(value):
                    ctx.masked=""
                    turn.work_pending="上一轮返回了未执行的工具控制包，已丢弃。请使用已开放工具的 JSON 参数重试，不要输出 XML 或 DSML。"
                    emit(log.finish("丢弃未执行的控制包，正在重新选择"))
                    return ChatState(decision="retry",stage="修复工具调用",description="重新选择已开放的工具并校验参数。",
                                     round_no=turn.requests+1,retrying=False,repairing=True,retry_length=False)
                if not ctx.masked or clock()-last_at>0.7:
                    await anyio.to_thread.run_sync(turn.checkpoint)
                    last_at=clock()
                ctx.masked+=value
                if not (hold or retryable or ungrounded):ctx.delta(emit,turn.evidence.visible(value))
    await anyio.to_thread.run_sync(turn.checkpoint)
    if getattr(turn,"plan_mode",False) and not turn.task.items and not any(
            item.get("name")==agent_runtime.PLAN for item in ctx.pending):
        turn.work_pending="当前为计划模式，请先调用 task_plan 列出 3–5 个可验证步骤。"
        emit(log.finish("等待任务计划"))
        return ChatState(decision="retry",stage="先列计划",description="先列出可验证步骤，再执行第一步。",
                         round_no=turn.requests+1,retrying=False,repairing=False,retry_length=False)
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
    if not ctx.pending:
        # Some providers finish a long run by emitting only public progress
        # captions.  They are useful in the live trace, but cannot be stored
        # as the assistant's final answer.  Re-render the verified records so
        # the user receives a real result and the turn is not falsely closed.
        if _progress_only(ctx.answer) or _progress_only(ctx.masked):
            ctx.reset(emit)
            turn.task.incomplete = turn.task.incomplete or "模型未完成最终答复"
            return ChatState(decision="fallback")
        if ungrounded:
            ctx.masked = lifecycle.knowledge_gap(turn, ctx.records)
            turn.task.incomplete = "知识库正文未取得可核实内容"
            ctx.delta(emit, turn.evidence.visible(ctx.masked, True))
            emit(log.finish("尚未取得可核实的正文"))
            return ChatState(decision="reply")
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
    if hold or retryable or ungrounded:ctx.masked=""
    elif ctx.masked:ctx.reset(emit)
    turn.work_pending=""
    labels=ctx.labels
    selected=dict.fromkeys(labels[item["name"]] for item in ctx.pending)
    emit(log.finish("模型选择 · "+"、".join(selected)))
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
    # A scope block can be raised after valid reads when a later preparation
    # step fails. Those verified records are still useful and must be shown as
    # an incomplete result instead of being converted into a generic
    # INVALID_ARGUMENT error. An empty blocked task still needs user input.
    need(not ctx.pending and not scope.choices and (not scope.blocked or ctx.records),
         "未能完成查询，请补充对象或日期后重试。",502)
    if scope.blocked:
        turn.task.incomplete = turn.task.incomplete or "部分操作未完成，已保留已核实结果"
    count=sum(bool(src.get("file_id")) for src in turn.evidence.sources)
    visible, text = lifecycle.fallback_data(turn, ctx.records)
    en = step_notes.english(turn.text)
    if not text and count:
        text=(f"Files generated: {count}. You can download them below." if en else
              f"已生成 {count} 个文件，可在下方下载。模型未完成文字说明，请核对文件和执行记录。")
    elif not text:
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
    if ctx.pending and "parallel" not in ctx.pending[0]:
        ctx.pending = lifecycle.schedule(turn, ctx.pending)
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
        title = lifecycle.proposed_title(turn, name, labels[name])
        job=chat.Query(name,item["arguments"],title,item["caption"],segment=item.get("segment",""),span=item.get("span",()))
        try:
            job.raw = call_edits.expand(name, job.raw, ctx.records)
            args = await anyio.to_thread.run_sync(lifecycle.resolve, turn, name, job.raw, ctx.records)
            signature = lifecycle.signature(ctx, name, args)
            if signature in ctx.seen or agent_result.covered_plan(name,args,ctx.records):
                previous = next((r for r in reversed(ctx.records) if r["tool"] == name
                                 and r.get("resolved") == args), None)
                if (previous and not previous["result"].get("success") and signature in ctx.seen
                        and lifecycle.supports_repair(name)):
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
    hint = lifecycle.describe_start(turn, job)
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
    if (can_retry and tool_recovery.retry_read(job.name, code)
            and turn.attempts<agent_flow.MAX_CALLS):
        job.retry=True
        turn.attempts+=1
        emit(log.finish(reason+"正在核对授权并重试。",True,step=job.step))
        return
    job.repair = lifecycle.repairable(ctx, job, code)
    if code=="AMBIGUOUS":emit(log.finish("同名对象，等待用户说明",step=job.step))
    elif job.repair:emit(log.finish(reason+"已请智能体核对条件。",True,step=job.step))
    else:emit(log.finish(reason,True,step=job.step))
    if tool_recovery.stops_scope(turn, job, code):
        turn.scope_state.blocked = True


def complete_job(ctx,job,emit):
    turn,log=ctx.turn,ctx.log
    for step in lifecycle.on_success(ctx, job):
        emit(chat.event("step", step=step))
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
    if len(jobs) == 1 and ctx.turn.kernel.registry.get(jobs[0].name).coordinates:
        job = jobs[0]
        begin_job(ctx, job, emit)
        if not job.error:
            execution = tool_adapters.Execution(ctx, job, emit)
            try:
                job.data = await chat.query_one(ctx.turn, job.name, job.args, execution=execution)
                await anyio.to_thread.run_sync(ctx.turn.checkpoint)
            except (ValueError, Rule) as exc:
                if isinstance(exc, Rule) and exc.status in (401, 403, 409):
                    raise
                job.error = exc
        await finish_job(ctx, job, emit, False)
        return
    loop = asyncio.get_running_loop()
    async with aclosing(chat.dispatch_queries(ctx.turn,jobs)) as stream:
        async for job,started in stream:
            if started:
                begin_job(ctx,job,emit)
                if job.name == "project_shell" and job.step:
                    ctx.turn._tool_output_cb = lambda text, s=job.step: loop.call_soon_threadsafe(
                        emit, ctx.log.tool_output(s, text)
                    )
            else:
                if job.name == "project_shell":
                    ctx.turn._tool_output_cb = None
                await finish_job(ctx, job, emit, can_retry)


async def tools(state: ChatState, runtime: Runtime[TurnContext]):
    ctx=runtime.context
    if any(task_journal.side_effect(ctx.turn,j) for j in ctx.jobs):
        # Ask before the write-ahead marker. An unapproved proposal has no
        # effect and can be resumed from its original inputs without replanning.
        automatic = []
        for job in ctx.jobs:
            if job.error:
                continue
            try:
                policy = await anyio.to_thread.run_sync(
                    ctx.turn.kernel.check_policy, ctx.turn, job.name, job.args)
                if policy.automatic:
                    automatic.append(job.name)
            except chat.ConfirmationRequired as exc:
                await anyio.to_thread.run_sync(task_journal.await_approval, ctx, state["batch"], exc)
                raise
        await anyio.to_thread.run_sync(task_journal.before_effect, ctx.turn, automatic)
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
        lifecycle.before_record(turn, job)
        result,subject=chat.record_query(turn,job,ctx.executed)
        agent_runtime.deliverables.observe(turn, job)
        if job.error:
            result["error_code"]=(job.error.code if isinstance(job.error,Rule) else "INVALID_ARGUMENT")
            result["retryable"]=bool(job.repair)
            if hasattr(job.error, "location"):
                result["location"] = job.error.location
            if job.repair and job.name in call_edits.EDITABLE and "repair" not in job.raw:
                result["repair_ref"] = f"jr_{state['round_no']}_{len(ctx.records)}"
        ctx.records.append(dict(tool=job.name,args=job.raw,id=f"jr_{state['round_no']}_{len(ctx.records)}",
            round=state["round_no"],result=result,resolved=job.args,subject=subject,title=job.title,
            repairable=job.repair,step=job.step,filter_label=job.args.get("status","")))
        lifecycle.after_record(ctx, job, result)
        loop_alert = ctx.doom.observe(
            job.name, job.raw, success=not job.error,
            error_code=result.get("error_code", "") if job.error else "",
        )
        if loop_alert is not None:
            turn.work_pending = loop_alert.guidance
            if loop_alert.hard_stop:
                turn.window.final_only = True
                turn.task.incomplete = turn.task.incomplete or f"连续多次失败（{loop_alert.tool}），已停止无效重试"
    if ctx.pending and 'parallel' in ctx.pending[0]:
        del turn.task.queued[:len(ctx.batches[state["batch"]])]
    ctx.jobs=[]
    if turn.task.items:
        plan=next((s for s in reversed(ctx.log.steps) if s.get("tool")==agent_runtime.PLAN and s.get("status")=="done"),None)
        if plan:
            plan["plan"]=[dict(title=i["title"],done=i["done"]) for i in turn.task.checklist(turn,ctx.records)]
            runtime.stream_writer(chat.event("step",step=plan))
    await anyio.to_thread.run_sync(task_journal.checkpoint,ctx)
    allow=(state["allow_tools"] and not turn.scope_state.blocked
           and not turn.unknown_effect and not turn.partial and not turn.window.final_only)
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
        turn.window.final_only = True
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
    # Keep explicit output formats in the final delivery contract even when
    # the model forgot to emit task_plan.  The model still chooses the tool
    # and filename, while a missing requested artifact is never reported as a
    # completed turn.
    requested=agent_tasks.requested_files(turn.full_question)
    delivered={s.get("file_kind") for s in turn.evidence.sources if s.get("file_id")}
    labels={"docx":"Word", "pptx":"PPT", "xlsx":"Excel", "pdf":"PDF"}
    for kind in requested:
        if kind not in delivered:
            turn.task.file_gaps.setdefault(kind, f"未生成{labels[kind]}文件")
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


def build_chat_graph():
    """Build the generic lifecycle graph.

    Business-specific implementations are reached through adapter modules and
    lifecycle hooks.  Keeping the graph construction here preserves the SSE
    contract while the model remains responsible for selecting tools.
    """
    graph=StateGraph(ChatState,context_schema=TurnContext)
    for node in (authorize,model,plan_batches,resolve_batch,tools,retry_reads,collect,review,fallback,save):
        graph.add_node(node)
    graph.add_edge(START,"authorize")
    graph.add_conditional_edges("authorize", lambda s:s["decision"], {"tools":"plan_batches","retry":"model"})
    graph.add_conditional_edges("model",lambda s:s["decision"],
        {"tools":"plan_batches","retry":"model","reply":"save","fallback":"fallback"})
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
    ctx = TurnContext(turn, log, records=turn.task_records)
    # A request can plan several batches. Internal graph steps must not replace
    # or narrow the two separate, metered limits.
    options={"recursion_limit":4*agent_flow.MAX_REQUESTS+5*agent_flow.MAX_CALLS+8}
    completed=False
    with workspace_files.selected(turn.directory_id), artifacts.staging(), tracing_context(enabled=False, parent=False):
        stream=CHAT_GRAPH.astream(ChatState(completed=False),config=options,context=ctx,
                                  stream_mode=["custom","values"],version="v2")
        async with aclosing(stream):
            async for part in stream:
                if part["type"]=="custom":yield part["data"]
                elif part["type"]=="values":completed=part["data"].get("completed",False)
    need(completed,"回复尚未保存，请核对会话记录。",502)
    usage_snap = turn.window.usage.snapshot() if getattr(turn.window, "usage", None) and turn.window.usage.requests else None
    limits=dict(model_remaining=max(0,agent_flow.MAX_REQUESTS-turn.requests),
                tool_remaining=max(0,agent_flow.MAX_CALLS-turn.attempts),
                model_limit=agent_flow.MAX_REQUESTS,tool_limit=agent_flow.MAX_CALLS)
    yield chat.event("done",thread_id=turn.thread,turn_id=turn.archive.key,sources=turn.evidence.sources,skill=turn.skill_name,
                     delivery=turn.task.delivery,
                      **(dict(usage=usage_snap) if usage_snap else {}),limits=limits,
                     **(dict(question=turn.full_question) if turn.task.updates else {}),
                     model=turn.model,steps=log.steps,month=turn.month,attachments=list(turn.attachments),
                     folder=turn.directory_id, **(dict(project=turn.project_id) if turn.project_id else {}),
                     **(dict(plan=turn.task.checklist(turn,ctx.records)) if turn.task.items or turn.task.required else {}),
                     **(dict(incomplete=turn.task.incomplete) if turn.task.incomplete else {}),
                     **lifecycle.details(turn),
                     **chat_media.public(ctx.answer,turn.archive.key,turn.shop,turn.profile.get("id")))
