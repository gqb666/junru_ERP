"""Domain lifecycle callbacks. They operate on explicit calls and checked evidence only."""
from __future__ import annotations

from agent.extended_schemas import EXTRA
from . import (agent_runtime, agent_tasks, agent_team, ai_access, call_edits, developer,
               knowledge, read_plan, shop_ads, shop_agent, shop_batch, shop_discovery,
               table_details, tool_recovery)
from .agent_context import KINDS
from .write_policy import AccessMode


def labels(turn):
    return (ai_access.TOOL_NAMES | agent_runtime.LABELS
            | {shop_batch.NAME: shop_batch.LABEL, table_details.TOOL: table_details.LABEL}
            | {key: knowledge.label(turn, key, info) for key, info in turn.external.items()})


def disconnected(turn):
    return knowledge.disconnected(turn)


def knowledge_gap(turn, records):
    return knowledge.gap(turn, records)


def missing_evidence(turn, records):
    return knowledge.missing_evidence(turn, records)


def restore_references(ctx):
    from . import conversation_memory
    from .core import need

    turn = ctx.turn
    number = turn.resume_state.get("photo_turn")
    if number:
        need(conversation_memory.NAME in turn.allowed and number in turn.window.photo_choices,
             "参考图片已不可用，不能继续原操作。", 409, "STALE_VERSION")
        conversation_memory.excerpt(turn, {"section": "images", "number": number}, ctx.records)


def opening(turn):
    description = [f"衔接 {turn.history_count} 轮对话" if turn.memory else "新问题"]
    if turn.template and turn.template.mode == "reference":
        description.append("已参考本会话的表格模板")
    elif turn.template and turn.template.previews:
        description.append("已附上本会话的参考图")
    if turn.knowledge and turn.knowledge.public and turn.profile.get("skills"):
        description.append("已加载" + "、".join("「" + v["name"] + "」" for v in turn.profile["skills"][:4]))
    if turn.skill:
        description.append("已加载「" + turn.skill["name"] + "」")
    if turn.include_excel_guide:
        description.append("已加载「Excel 工作簿」")
    return " · ".join(description)


def schedule(turn, proposals):
    history = turn.scope_state.calls or turn.scope_state.previous.get("calls", [])
    if turn.batch:
        proposals = shop_batch.coalesce(turn, proposals)
    from .agent_flow import MAX_CALLS
    return tool_recovery.split_ranges(proposals, MAX_CALLS, history)


def proposed_title(turn, name, label):
    if name == developer.SHELL:
        turn.task.expect("tool/" + name, "运行并核对 Shell 命令")
    if name == "find_subjects":
        return "查找业务对象"
    if (name in EXTRA or name in turn.external or name in turn.task.capabilities
            or name in (shop_batch.NAME, table_details.TOOL)):
        return label
    return "查询" + label


def resolve(turn, name, raw, records):
    if name == "run_python":
        raw = agent_tasks.with_results(raw, records)
    if (name == developer.SHELL and turn.access_mode is AccessMode.FULL
            and not turn.confirmed_actions and "network" not in raw and "source" not in raw
            and "skill_id" not in raw):
        # Resolve defaults before signatures, policy and receipts. Preserve the
        # exact arguments of any action frozen in an earlier approval request.
        raw = {**raw, "network": True}
    resolved = turn.resolve_sync(name, raw)
    if name == developer.SHELL and resolved.get("skill_id"):
        from . import project_shell
        return project_shell.resolve_skill(turn, resolved)
    return resolved


def signature(ctx, name, args):
    return developer.signature(name, args, ctx.turn.project_version, ctx.records)


def supports_repair(name):
    return name in call_edits.EDITABLE or name == shop_batch.NAME


def describe_start(turn, job):
    name, args = job.name, job.args
    store = args.get("store", "")
    hint = next((s.removeprefix("1688") for s in turn.shop_names
                 if store in (s, s.removeprefix("1688"))), "")
    if name == shop_batch.NAME:
        if args.get("code"):
            job.title = "运行本次分析脚本"
        elif "inquiries" in args:
            job.title = "合并对话和 CRM 询盘记录"
    elif name == shop_agent.DETAIL and args.get("view") == "messages":
        job.title = "1688 询盘聊天记录"
    elif name == shop_discovery.READ and args.get("operation") in shop_discovery.registry.READS:
        job.title = shop_discovery.registry.READS[args["operation"]].title
    elif name in shop_ads.LOOKUPS and args.get("solution_id"):
        job.title = ("重试 · " if job.previous_step else "") + "1688 SKA 方案核对"
    if job.segment:
        hint = " · ".join(filter(None, (hint, job.segment)))
    return hint


def repairable(ctx, job, code):
    scripts = {shop_batch.NAME, "run_python", agent_runtime.SCRIPT, read_plan.NAME, developer.SHELL}
    if code in ("BATCH_INPUT", "TASK_INPUT") or (job.name in scripts and code in ("JOB_FAILED", "INVALID_ARGUMENT")):
        return not any(r["tool"] == job.name and r.get("repairable") and r["args"] == job.raw
                       for r in ctx.records)
    if ctx.turn.knowledge and ctx.turn.knowledge.method(job.name) and code == "INVALID_ARGUMENT":
        return not any(r["tool"] == job.name and r.get("repairable") for r in ctx.records)
    return tool_recovery.repairable(job, ctx.records)


def on_success(ctx, job):
    """Bind lookup results and update only earlier steps for the affected operation."""
    turn = ctx.turn
    scope = turn.scope_state
    if job.name in developer.LABELS or job.name == developer.SHELL:
        ctx.seen.add(signature(ctx, job.name, job.args))
    if job.name == "find_subjects" or job.name == "search_customers" and job.args.get("query"):
        rows = job.data["items"]
        if job.name == "search_customers":
            rows = [turn.directory.get("customer", row["customer_id"]) for row in rows]
        scope.bind_search(rows, job.data["total"])
        job.targets = scope.targets.copy()
        if not scope.blocked:
            job.detail = KINDS[scope.target["kind"]] + " · " + scope.target["label"]
    for old in tool_recovery.corrected_steps(job, ctx.records):
        old["recovered"] = True
        yield old
    if job.name in shop_agent.SHEETS:
        for record in ctx.records:
            if (record["tool"] == "load_skill" and record.get("repairable")
                    and not record["step"].get("recovered")):
                record["step"]["skipped"] = True
                yield record["step"]


def before_record(turn, job):
    if (job.error and job.name in turn.external and not read_plan.readonly(turn, job.name)
            and not (turn.knowledge and turn.knowledge.method(job.name))):
        turn.unknown_effect = True
    if job.name == read_plan.NAME and not job.error:
        turn.task.queued.extend(read_plan.schedule(turn, job.data))
        job.data.pop("requests")


def after_record(ctx, job, result):
    # A lazy project bind or a successful edit can update the version.
    # Bind a command's second signature to the newly installed packages too.
    if (job.name == developer.SHELL and result.get("success")
            and result.get("data", {}).get("passed")):
        ctx.seen.add(signature(ctx, job.name, job.args))


def fallback_data(turn, records):
    """An external response must not stand in for an authorized ERP table."""
    facts = [r for r in records if r["tool"] not in turn.external
             and r["tool"] not in shop_agent.GUIDES and r["tool"] != "list_1688_stores"]
    if turn.task.team_done or turn.task.team_failed:
        return facts, agent_team.summary(turn)
    if turn.batch and turn.batch.audit:
        return facts, agent_tasks.unfinished(turn, records)
    return facts, ""


def details(turn):
    batch = turn.batch
    return table_details.public(turn.archive.key, turn.profile.get("id"), batch.tables if batch else [],
                                turn.evidence.sources, batch.focus if batch else 0,
                                bool(batch and batch.exported))
