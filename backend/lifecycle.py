"""UI labels and optional adapters for registered capabilities."""
from __future__ import annotations

from . import (agent_runtime, shop_batch, knowledge, ai_access, table_details,
               shop_agent, shop_ads, read_plan, shop_discovery)


def labels(turn):
    return ai_access.TOOL_NAMES|agent_runtime.LABELS|{shop_batch.NAME:shop_batch.LABEL,
        table_details.TOOL:table_details.LABEL}|{key:knowledge.label(turn,key,info)
        for key,info in turn.external.items()}


def disconnected(turn):return knowledge.disconnected(turn)
def knowledge_method(turn,name):return bool(turn.knowledge and turn.knowledge.method(name))
def knowledge_public(turn):return bool(turn.knowledge and turn.knowledge.public)
def knowledge_gap(turn,records):return knowledge.gap(turn,records)
def missing_evidence(turn,records):return knowledge.missing_evidence(turn,records)


def batch_name():return shop_batch.NAME
def batch_coalesce(turn,pending):return shop_batch.coalesce(turn,pending)
def batch_execute(ctx,args,progress):return shop_batch.execute(ctx.turn,args,progress,context=ctx)
def shop_detail():return shop_agent.DETAIL
def shop_guides():return shop_agent.GUIDES
def shop_sheets():return shop_agent.SHEETS
def shop_lookups():return shop_ads.LOOKUPS
def read_only(turn,name):return read_plan.readonly(turn,name)


def decorate_tool_label(name,args):
    if name == shop_batch.NAME and "inquiries" in args and not args.get("code"):
        return "合并对话和 CRM 询盘记录"
    if name==shop_discovery.READ and args.get("operation") in shop_discovery.registry.READS:
        return shop_discovery.registry.READS[args["operation"]].title
    return ""



