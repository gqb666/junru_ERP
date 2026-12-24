import asyncio
from backend.agent_kernel import AgentKernel,AgentSessionContext,ToolRegistry,ToolSpec,ConfirmationRequired
from backend.core import Rule


def test_registry_is_intent_agnostic_and_rechecks_authorization():
    calls=[]
    registry=ToolRegistry(authorize=lambda name:calls.append("auth:"+name))
    registry.register(ToolSpec("echo","read text",{"type":"object"},
                               lambda session,args: {"text":args.get("text")},readonly=True))
    ctx=AgentSessionContext("s1","u1")
    kernel=AgentKernel(registry,authorize=lambda:calls.append("turn"))
    assert kernel.dispatch(ctx,"echo",{"text":"ok"},object())=={"text":"ok"}
    assert calls==["turn","auth:echo"]
    assert ctx.tool_calls==1 and ctx.records[0]["tool"]=="echo"


def test_registry_rejects_unknown_tools_without_bypassing_the_adapter():
    registry=ToolRegistry()
    try:
        registry.get("missing")
    except Rule as error:
        assert error.status==403 and error.code=="FORBIDDEN"
    else:
        raise AssertionError("unknown tool was accepted")


def test_kernel_lifecycle_hooks_and_context_are_reused_for_three_calls():
    hooks=[]
    registry=ToolRegistry()
    registry.register(ToolSpec("echo","read",{"type":"object"},lambda s,a:{"n":a["n"]},readonly=True))
    ctx=AgentSessionContext("s","u")
    kernel=AgentKernel(registry,authorize=lambda:hooks.append("authorize"),
                       before_tool=lambda n,a:hooks.append("before"),
                       after_tool=lambda n,a,r:hooks.append("after"),
                       compact=lambda c:hooks.append("compact"))
    session=object()
    for n in range(3):kernel.dispatch(ctx,"echo",{"n":n},session)
    assert ctx.tool_calls==3 and len(ctx.records)==3
    assert hooks.count("before")==3 and hooks.count("after")==3 and hooks.count("compact")==3


def test_async_ask_is_intercepted_before_handler():
    calls=[]
    registry=ToolRegistry()
    async def handler(session,args):
        calls.append(args);return True
    registry.register(ToolSpec("publish","publish",{"type":"object"},handler,side_effect=True))
    kernel=AgentKernel(registry,authorize=lambda:None)
    async def run():
        try:
            await kernel.dispatch_async(AgentSessionContext("s","u"),"publish",{},type("S",(),{"actor":"u","thread":"s","policy":"p"})())
        except ConfirmationRequired:return
        raise AssertionError("async handler executed without approval")
    asyncio.run(run())
    assert calls==[]
