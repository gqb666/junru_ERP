"""Contracts for model-owned intent decisions and the generic runtime."""

from pathlib import Path
from backend import knowledge, shop_discovery
from backend.agent_kernel import AgentKernel,AgentSessionContext,ToolRegistry,ToolSpec,ConfirmationRequired
from backend.core import Rule


def test_knowledge_scope_is_open_and_does_not_classify_user_text():
    profile={"name":"客服","content":"通过知识库回答","skills":[]}
    external={
        "mcp_search":{"spec":{"name":"search_knowledge","readonly":True},"name":"资料"},
        "mcp_write":{"spec":{"name":"write_remote","readonly":False},"name":"写入"},
    }
    scope=knowledge.scope(profile,False,"请查内部销售额",external,False)
    assert scope and scope.mode=="open"
    assert set(scope.restrict(set(external),external))==set(external)


def test_shop_discovery_exposes_authorized_tools_without_regex_routing():
    class Turn:
        shop=True
        shop_names=("1688君如",)
        skill_id=""
        allowed={"search_1688_tools","read_1688_tool"}
        external={"mcp_search":{"spec":{"name":"search_knowledge","readonly":True}}}
        task=type("Task",(),{"capabilities":{}})()
        previous={}
        text="随便聊聊"
    turn=Turn()
    # Avoid the connector registry in this unit contract. The important
    # assertion is that configuration never removes unrelated MCP entries.
    original=shop_discovery.registry.authorize_scope
    shop_discovery.registry.authorize_scope=lambda allowed,skill_id: ()
    try:
        shop_discovery.configure(turn,turn.allowed)
    finally:
        shop_discovery.registry.authorize_scope=original
    assert turn.external


def test_kernel_rechecks_authorization_before_each_dispatch():
    checks=[]
    registry=ToolRegistry()
    registry.register(ToolSpec("read_demo","read",{"type":"object"},lambda s,a:{"ok":True},readonly=True))
    kernel=AgentKernel(registry,authorize=lambda: checks.append("verify"))
    context=AgentSessionContext("session","actor")
    assert kernel.dispatch(context,"read_demo",{},object())=={"ok":True}
    assert checks==["verify"]


def test_generic_graph_has_no_domain_symbol_coupling():
    source=Path(__file__).parents[1].joinpath("backend","agent_graph.py").read_text(encoding="utf8")
    for token in ("PLAN_TOOLS","shop_ads","shop_agent","shop_batch","inquiry_overlap","excel_skill","knowledge.",
                  "developer.", "table_details.", "agent_team."):
        assert token not in source


def test_kernel_blocks_ask_until_single_approval():
    calls=[]
    registry=ToolRegistry()
    registry.register(ToolSpec("project_edit","edit",{"type":"object"},
                               lambda s,a:calls.append(a) or {"ok":True},side_effect=True))
    kernel=AgentKernel(registry,authorize=lambda:None)
    session=type("Session",(),{"actor":"u","thread":"t","policy":"p","confirmed_actions":set()})()
    ctx=AgentSessionContext("t","u")
    try:
        kernel.dispatch(ctx,"project_edit",{"files":[{"path":"a","op":"delete"}]},session)
    except ConfirmationRequired as exc:
        approval=exc.approval_id
    else:
        raise AssertionError("unconfirmed write was executed")
    assert calls==[] and ctx.tool_calls==0
    session.confirmed_actions={approval}
    assert kernel.dispatch(ctx,"project_edit",{"files":[{"path":"a","op":"delete"}]},session)=={"ok":True}
    assert calls==[{"files":[{"path":"a","op":"delete"}]}]
