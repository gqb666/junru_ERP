from backend.write_policy import Decision,classify
from backend.agent_kernel import AgentKernel,AgentSessionContext,ToolRegistry,ToolSpec,ConfirmationRequired


def test_write_policy_is_independent_of_user_wording():
    assert classify("cash_summary",granted=True).decision==Decision.ALLOW
    assert classify("delete_file",granted=True).decision==Decision.ASK
    assert classify("delete_file",granted=True,confirmed=True).decision==Decision.ALLOW
    assert classify("delete_file",granted=False).decision==Decision.DENY


def test_kernel_ask_never_calls_handler_and_confirmation_is_single_operation():
    calls=[]
    registry=ToolRegistry()
    registry.register(ToolSpec("delete_file","delete",{"type":"object"},
                               lambda s,a:calls.append(a) or True,side_effect=True))
    kernel=AgentKernel(registry,authorize=lambda:None)
    session=type("Session",(),{"actor":"u","thread":"t","policy":"p","confirmed_actions":set()})()
    try:kernel.dispatch(AgentSessionContext("t","u"),"delete_file",{"path":"a"},session)
    except ConfirmationRequired as exc:approval=exc.approval_id
    else:raise AssertionError("handler executed without approval")
    assert calls==[]
    session.confirmed_actions={approval}
    assert kernel.dispatch(AgentSessionContext("t","u"),"delete_file",{"path":"a"},session)
    assert calls==[{"path":"a"}]
    try:kernel.dispatch(AgentSessionContext("t","u"),"delete_file",{"path":"b"},session)
    except ConfirmationRequired:pass
    else:raise AssertionError("approval leaked to another operation")
    try:kernel.dispatch(AgentSessionContext("t","u"),"delete_file",{"path":"a"},session)
    except ConfirmationRequired:pass
    else:raise AssertionError("approval token was reusable")
