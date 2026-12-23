"""LangGraph entry workflow. The only write destination here is an unconfirmed draft."""
from __future__ import annotations

from dataclasses import dataclass
from typing import TypedDict
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langsmith import tracing_context
from sqlalchemy import select

from . import admin, ai_access, assistant, chat_uploads, config, db, shops
from .core import Rule, can_sell, choice, get, in_team, need, require, rights, trace
from .models import User


class EntryState(TypedDict, total=False):
    hint: str
    kind: str
    existing: bool
    completed: bool


@dataclass(repr=False)
class EntryContext:
    actor: str
    auth_version: int
    request: dict
    key: str
    fingerprint: str
    text: str
    images: list
    ids: list
    month: str
    parsed: list | None = None
    model: str = ""
    result: dict | None = None

    def active(self,s):
        user=get(s,User,self.actor)
        need(user.enabled and user.auth_version==self.auth_version and not user.must_change,'登录已失效，请重新进入',401)
        require(user,'draft')
        ai_access.require_flag(user,"entry",admin.effective(s,user)[0])
        return user

    def check_model(self,info,message):
        need(info["mode"]=="remote" and self.request.get("policy")==[info["id"],info["version"],info["provider_version"]],
             message,409)


def check_entry(state: EntryState, runtime: Runtime[EntryContext]):
    ctx=runtime.context
    d=ctx.request
    with db.Session() as s:
        u=ctx.active(s)
        hint=choice(d.get("kind"),("auto","order","inquiry","slip"),"录入类型")
        if hint!="auto":require(u,hint)
        need(not d.get("local"),"智能录入仅支持管理员接入的大模型")
        prev=assistant.draft_exists(s,u,ctx.key,ctx.fingerprint)
        if prev:
            require(u,prev.kind)
            ctx.result=assistant.open_draft(prev,session=s,user=u)
            return EntryState(existing=True,completed=True)
        info,_=admin.effective(s,u)
        need(info["mode"]!="off","当前账号已停用智能录入",403)
        need(info["mode"]=="remote","请先在系统设置中添加模型服务并分配模型，或联系管理员")
        if ctx.images or ctx.ids:need(info["vision"],"请先启用支持图片的模型")
        need(d.get("consent") is True,"发送前请确认模型服务和提交内容")
        photos=chat_uploads.take(ctx.actor,ctx.auth_version,"entry",d["key"].strip(),ctx.ids)
        ctx.images.extend(p["image"] for p in photos)
    return EntryState(hint=hint,existing=False)


def extract_fields(state: EntryState, runtime: Runtime[EntryContext]):
    ctx=runtime.context
    hint=state["hint"]
    # Meter once. Never hold a database transaction open across the provider call.
    with db.write() as (s,_):
        u=ctx.active(s)
        if hint!="auto":require(u,hint)
        info,provider=admin.effective(s,u,True)
        ctx.check_model(info,"模型分配已更换，请刷新并确认新服务")
        ctx.model=info["model"]
        trace(s,u,"调用模型解析",provider.id,ctx.model)
    kind,ctx.parsed=assistant.extract_remote(provider,ctx.model,hint,ctx.text,ctx.images,ctx.month)
    need(hint!="slip" or kind=="slip","当前选择了成交报单，但模型判断类型不同。请补充群报单信息后重试，未登记任何业务。")
    return EntryState(kind=kind)


def normalize_records(s,u,kind,month,parsed):
    staff=[v for v in s.scalars(select(User)) if can_sell(v) and (u.role=='ops' or in_team(u,v.id,v.team))]
    records=[];warnings=[]
    for raw,notes in parsed:
        row,alerts=assistant.to_draft(s,u,raw,kind,month,staff,notes)
        if kind=="slip":shops.populate(s,u,row)
        if kind=="order" and "edit_contracts" not in rights(u) and row.pop("deal",None):
            alerts.append("无成交资料编辑权限，仅提取订单字段")
        records.append(row);warnings.append(alerts)
    fields=("name","amount","number","signed_on","account","phone","platform","date")
    need(any(r.get(k) for r in records for k in fields),"没有识别到业务字段，请补充合同号、客户或平台账号")
    need(len(config.serialize(records).encode())<=36000,"单批结果过长，请分批发送")
    return records,warnings


def save_draft(state: EntryState, runtime: Runtime[EntryContext]):
    ctx=runtime.context
    kind,hint=state["kind"],state["hint"]
    with db.write() as (s,_):
        u=ctx.active(s)
        if kind=="slip" and "slip" not in rights(u):
            raise Rule("识别为销售群报单，请交给运营在成交表登记",403)
        require(u,kind)
        ctx.check_model(admin.effective(s,u)[0],"解析期间模型权限已更新，请重新确认")
        prev=assistant.draft_exists(s,u,ctx.key,ctx.fingerprint)
        if prev:
            require(u,prev.kind)
            ctx.result=assistant.open_draft(prev,session=s,user=u)
            return EntryState(existing=True,completed=True)
        records,warnings=normalize_records(s,u,kind,ctx.month,ctx.parsed)
        if hint not in ("auto",kind):
            warnings[0].insert(0,"模型判断为"+dict(slip="成交报单",order="合同订单",inquiry="线上询盘")[kind]+"，请核对录入位置")
        saved=assistant.put_draft(s,u,kind,"assistant",ctx.model,dict(records=records,warnings=warnings),ctx.key,ctx.fingerprint)
        ctx.result=assistant.open_draft(saved)
    return EntryState(completed=True)


def build_entry_graph():
    graph=StateGraph(EntryState,context_schema=EntryContext)
    graph.add_node(check_entry)
    graph.add_node(extract_fields)
    graph.add_node(save_draft)
    graph.add_edge(START,"check_entry")
    graph.add_conditional_edges("check_entry",lambda s:s["existing"],{True:END,False:"extract_fields"})
    graph.add_edge("extract_fields","save_draft")
    graph.add_edge("save_draft",END)
    return graph.compile(checkpointer=False,name="junru_entry")


ENTRY_GRAPH=build_entry_graph()


def run_entry(ctx: EntryContext):
    with tracing_context(enabled=False,parent=False):
        state=ENTRY_GRAPH.invoke(EntryState(completed=False),context=ctx)
    need(state["completed"] and ctx.result is not None,"录入草稿尚未生成，请重试。",502)
    return ctx.result
