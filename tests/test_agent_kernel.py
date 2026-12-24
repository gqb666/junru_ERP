from backend.agent_kernel import AgentKernel,AgentSessionContext,ToolRegistry,ToolSpec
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
