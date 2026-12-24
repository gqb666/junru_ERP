"""Optional domain lifecycle hooks consumed by the generic graph."""
from __future__ import annotations

import anyio
from datetime import date
from typing import Protocol, Any
from . import (agent_runtime,inquiry_overlap,shop_batch,task_journal,knowledge,
               ai_access,table_details,shop_agent,shop_ads,excel_skill,developer,
               read_plan,tool_recovery,agent_data,agent_team,agent_result,step_notes,
               config,shop_discovery)
from agent.merchant import PLAN_TOOLS
from agent.extended_schemas import EXTRA


class DomainHook(Protocol):
    """Optional domain extension point used by the generic graph."""

    name: str

    def supports(self, turn: Any) -> bool: ...

    async def on_turn_start(self, ctx: Any, runtime: Any) -> dict: ...


_HOOKS: list[DomainHook] = []


def register_hook(hook: DomainHook) -> DomainHook:
    """Register a domain extension without changing graph topology."""
    if hook not in _HOOKS:
        _HOOKS.append(hook)
    return hook


def labels(turn):
    return ai_access.TOOL_NAMES|agent_runtime.LABELS|{shop_batch.NAME:shop_batch.LABEL,
        table_details.TOOL:table_details.LABEL}|{key:knowledge.label(turn,key,info)
        for key,info in turn.external.items()}


def start_overlap(turn,day):
    return inquiry_overlap.plan(turn,date.fromisoformat(day)) if turn.shop else None


def initial_pending(turn,records):
    return knowledge.initial(turn,records) or (shop_discovery.next_step(turn,records) if turn.shop else [])


def knowledge_content(name):return name in knowledge.CONTENT
def knowledge_method_name(turn,name):return turn.knowledge.method(name) if turn.knowledge else name
def knowledge_method(turn,name):return bool(turn.knowledge and turn.knowledge.method(name))
def knowledge_public(turn):return bool(turn.knowledge and turn.knowledge.public)
def knowledge_grounded(turn):return bool(turn.knowledge and turn.knowledge.grounded)
def knowledge_gap(turn,records):return knowledge.gap(turn,records)
def knowledge_evidence(turn,records):return knowledge.evidence(turn,records)
def knowledge_retry(turn,records):return knowledge.retry_query(turn,records)
def knowledge_list(turn,name):return bool(turn.knowledge and turn.knowledge.method(name)==knowledge.LIST)

def batch_name():return shop_batch.NAME
def batch_label():return shop_batch.LABEL
def batch_coalesce(turn,pending):return shop_batch.coalesce(turn,pending)
def batch_execute(turn,args,progress):return shop_batch.execute(turn,args,progress)
def batch_is(name):return name==shop_batch.NAME
def table_is(name):return name==table_details.TOOL
def table_name():return table_details.TOOL
def table_label():return table_details.LABEL
def script_name():return agent_runtime.SCRIPT
def inspect_name():return agent_data.INSPECT
def cli_name():return developer.CLI
def shell_name():return developer.SHELL
def plan_tools():return PLAN_TOOLS
def extra_tools():return EXTRA
def shop_detail():return shop_agent.DETAIL
def shop_guides():return shop_agent.GUIDES
def shop_sheets():return shop_agent.SHEETS
def shop_lookups():return shop_ads.LOOKUPS
def read_only(turn,name):return read_plan.readonly(turn,name)
def project_signature(name,args,version,records):return developer.signature(name,args,version,records)
def describe(plan,name,args):return chat_describe(plan,name,args)
def chat_describe(plan,name,args):
    from . import chat
    return chat.describe(plan,name,args)
def public_table(*args):return table_details.public(*args)
def media_public(*args):
    from . import chat_media
    return chat_media.public(*args)

def decorate_tool_label(name,args):
    if name==shop_discovery.READ and args.get("operation") in shop_discovery.registry.READS:
        return shop_discovery.registry.READS[args["operation"]].title
    return ""


class ShopInquiryHook:
    """Cross-store inquiry behavior kept outside the generic graph."""

    name="shop_inquiry"

    def supports(self, turn):
        return bool(getattr(turn,"shop",False))

    async def on_turn_start(self, ctx, runtime):
        if isinstance(ctx.overlap,str):
            ctx.masked=ctx.overlap
            ctx.delta(runtime.stream_writer,ctx.masked)
            return dict(decision="reply")
        report=await inquiry_overlap.execute(ctx,runtime.stream_writer)
        if not ctx.turn.batch.compute:
            if report.request.export:
                await anyio.to_thread.run_sync(task_journal.before_effect,ctx.turn)
            text=await inquiry_overlap.standard(ctx,runtime.stream_writer,report)
            await anyio.to_thread.run_sync(agent_runtime.deliverables.check_files,ctx.turn)
            ctx.records.append(dict(tool=shop_batch.NAME,id="jr_summary",args={},round=0,
                result=dict(success=True,data=dict(summary=text,tables=shop_batch.preview(ctx.turn.batch.tables,0,6)))))
            await anyio.to_thread.run_sync(task_journal.checkpoint,ctx)
            return dict(allow_tools=False,decision="retry",stage="核对报表与本次要求")
        ctx.turn.batch.planned=None
        await anyio.to_thread.run_sync(task_journal.checkpoint,ctx)
        return dict(decision="tools")


register_hook(ShopInquiryHook())


async def on_extension(ctx,runtime):
    for hook in _HOOKS:
        if hook.supports(ctx.turn):
            return await hook.on_turn_start(ctx,runtime)
    return dict(decision="retry")



