"""Exercise scheduled and ordinary tools through the actual registry."""
import asyncio
import pytest

from backend.agent_kernel import AgentKernel, AgentSessionContext, ToolRegistry, ToolSpec
from backend.core import Rule
from test_agent import fn, provider
from test_agent_team import assign
from test_commerce import platform
from test_shop_agent import shop
from test_store_analytics import allow3


def test_nested_tasks_are_registered_and_measured_in_the_same_kernel(web, platform, provider, monkeypatch):
    allow3(web)
    seen = []
    original = ToolRegistry.invoke

    def trace(registry, session, name, args, **kwargs):
        execution = kwargs.get("execution")
        if execution:
            assert session.task_records is execution.context.records
            assert execution.job.name == name
        seen.append((name, session.kernel_ctx, bool(execution)))
        return original(registry, session, name, args, **kwargs)

    monkeypatch.setattr(ToolRegistry, "invoke", trace)
    provider.reply(fn("delegate_tasks", tasks=[assign("analyst", "查店铺名")]))
    provider.reply(fn("list_1688_stores"))
    provider.reply("三家授权店铺。")
    provider.reply(fn("batch_shop_data", queries=[
        dict(tool="shop_1688_channel_traffic", stores=["君如"], start="2026-12-18", end="2026-12-18")]))
    provider.reply("已核对。")
    reply = shop(web, "先核实店铺，再核对指定日期。")
    assert [(name, coordinated) for name, _, coordinated in seen] == [
        ("delegate_tasks", True), ("list_1688_stores", False), ("batch_shop_data", True)]
    parent, child = seen[0][1], seen[1][1]
    assert seen[2][1] is parent and parent is not child
    assert parent.session_id == reply["thread_id"] and parent.actor_id == child.actor_id
    assert parent.tool_calls == 2 and parent.attempts == 3 and parent.requests == 5
    assert [r["tool"] for r in parent.records] == ["delegate_tasks", "batch_shop_data"]
    assert [r["tool"] for r in child.records] == ["list_1688_stores"]


def test_registry_async_rechecks_grant_before_handler():
    seen = []

    def authorize(name):
        seen.append(name)
        raise Rule("当前授权已变化", 403, "FORBIDDEN")

    registry = ToolRegistry(authorize=authorize)
    registry.register(ToolSpec("read_test", "read", {"type":"object"},
                               lambda session, args: seen.append("executed"), readonly=True))
    kernel = AgentKernel(registry, authorize=lambda: seen.append("session"))
    ctx = AgentSessionContext("thread", "member")
    with pytest.raises(Rule) as denied:
        asyncio.run(kernel.dispatch_async(ctx, "read_test", {}, object()))
    assert denied.value.status == 403 and seen == ["session", "read_test"]
    assert not ctx.tool_calls and not ctx.records
