"""Timeout behavior on the wire and through the metered chat graph."""
import asyncio

import pytest

from backend import agent_flow,chat_model,config
from backend.core import Rule
from test_agent import ask,fn,post,provider
from test_agent_space import global_mcp,remote,service as remote_service
from test_chat_model import MESSAGES,TOOLS,collect,delta,encode,fn as native_call,service
from test_commerce import platform
from test_shop_agent import shop
from test_store_analytics import allow3
from test_workbook_layout import QUESTION,photos


def test_model_context_compresses_near_one_megabyte_without_mutating_records():
    record={"tool":"shop_1688_inquiry_details","round":0,"args":{"store":"君如"},
            "resolved":{"store":"君如"},"result":{"success":True,
            "data":{"columns":["原文"],"rows":["x"*20000]*60,"total":60}}}
    records=[record,record|{"round":1}]
    compact=agent_flow.context_records(None,records)
    assert len(config.serialize(compact).encode("utf8"))<agent_flow.MAX_CONTEXT
    assert len(records[0]["result"]["data"]["rows"][0])==20000
    assert compact[0]["args"]=={"context_compressed":True}


@pytest.mark.parametrize("status,error",[
    (408,{}),(504,{}),(524,{}),(200,{"code":"upstream_timeout"}),(200,{"status":504}),
    (200,{"type":"timeout_error"}),
])
def test_timeout_is_specific_and_the_transport_never_retries(service,status,error):
    service.status=status
    service.parts=[b"data: "+encode({"error":error|{"message":"private-upstream"}})+b"\n\n"]
    with pytest.raises(Rule) as caught:collect(service,tools=TOOLS)
    assert caught.value.code=="MODEL_TIMEOUT" and caught.value.status==504
    assert "private-upstream" not in str(caught.value) and len(service.requests)==1


def test_error_text_alone_does_not_trigger_a_retry(service):
    service.parts=[encode({"error":{"code":"invalid_api_key","message":"timeout private-upstream"}})]
    with pytest.raises(Rule) as caught:collect(service)
    assert caught.value.code!="MODEL_TIMEOUT" and "private-upstream" not in str(caught.value)


def test_public_progress_filters_fragmented_private_tags_independently(service):
    service.parts=[
        delta({"public_progress":"核对<ana","content":"<think>不可见"}),
        delta({"public_progress":"lysis\nlang='en'","content":"</think>已核对。"}),
        delta({"public_progress":">内部文字<think>嵌套</think></ana","content":"正在整理。"}),
        delta({"public_progress":"lysis>回款。<thi"}),
        delta({"public_progress":"nk>未闭合的内容","content":"完成。"},"stop"),
    ]
    assert collect(service)==[("progress","核对"),("text","已核对。"),("text","正在整理。"),
                              ("progress","回款。"),("text","完成。")]


@pytest.mark.parametrize("tool",[False,True])
def test_terminal_frame_does_not_wait_for_idle_server(service,tool):
    frame=delta({"tool_calls":[native_call("monthly","{}")]},"tool_calls") if tool else delta({"content":"完成"},"stop")
    service.parts=[frame,None]
    async def run():
        async with asyncio.timeout(2):
            return [e async for e in chat_model.stream(service.provider,"fixture",MESSAGES,TOOLS)]
    expected=("call",{"name":"monthly","arguments":{}}) if tool else ("text","完成")
    assert asyncio.run(run())==[expected]


def test_deadline_before_finish_never_dispatches_an_unconfirmed_call(service,monkeypatch):
    service.parts=[delta({"tool_calls":[native_call("monthly","{}")]}),None]
    monkeypatch.setattr(chat_model,"TOTAL_SECONDS",.25)
    events=[]
    async def run():
        async for e in chat_model.stream(service.provider,"fixture",MESSAGES,TOOLS):events.append(e)
    with pytest.raises(Rule) as caught:asyncio.run(run())
    assert caught.value.code=="MODEL_TIMEOUT" and not events


def test_timeout_resets_partial_prose_and_retries_only_once(web,provider):
    provider.reply("中断前的片段",chat_model.model_timeout())
    provider.reply("已完成。")
    result=ask(web,"帮我整理一下")
    assert result["body"]=="已完成。" and len(provider.requests)==2
    assert any(e["type"]=="reset" for e in result["events"])
    assert "中断前的片段" not in str(provider.requests[1])
    assert len(config.serialize(provider.requests[1]))<len(config.serialize(provider.requests[0]))
    provider.reply(chat_model.model_timeout())
    provider.reply(chat_model.model_timeout())
    failed=post(web,"另一个问题")
    assert failed[-1]["type"]=="error" and "超时" in failed[-1]["message"] and len(provider.requests)==4


@pytest.mark.parametrize("status",[401,403,429])
def test_denial_and_quota_errors_are_not_timeouts(web,provider,status):
    provider.reply(Rule("访问被拒绝",status))
    assert post(web)[-1]["type"]=="error" and len(provider.requests)==1


def test_compact_retry_keeps_ordered_images_and_public_update_instructions(web,platform,provider):
    allow3(web)
    provider.reply(fn("list_1688_stores"))
    provider.reply(chat_model.model_timeout())
    provider.reply(fn("create_workbook",title="复核",worksheets=[dict(name="清单",cells=[["内容"]])]))
    provider.reply("文件已生成。")
    result=shop(web,QUESTION,**photos(web,"agent1688"))
    assert result["type"]=="done" and "create_workbook" in provider.tools(2)
    before,after=[r["messages"] for r in provider.requests[1:3]]
    assert before[1]["content"][1:]==after[-1]["content"][1:] and len(after[-1]["content"])==4
    assert "1688君如" in after[-1]["content"][0]["text"]
    assert all("【进度】" in r["messages"][0]["content"] for r in provider.requests)
    assert [s["tool"] for s in result["steps"] if s.get("tool")]==["list_1688_stores","create_workbook"]


def test_timeout_after_file_preserves_one_download_even_when_retry_fails(web,provider):
    provider.reply(fn("create_workbook",columns=["货号"],rows=[["301"]]))
    provider.reply(chat_model.model_timeout())
    provider.reply(chat_model.model_timeout())
    result=ask(web,"请生成文件")
    assert len(provider.requests)==3 and not provider.tools()
    assert "【进度】" in provider.requests[-1]["messages"][0]["content"]
    assert len(result["sources"])==1 and len(web.c.get("/api/work/files").json()["items"])==1
    assert web.c.get("/api/work/files/"+result["sources"][0]["file_id"]).content.startswith(b"PK")


def test_timeout_after_external_tool_only_retries_prose(web,provider,remote_service):
    global_mcp(web)
    provider.reply("准备就绪。")
    ask(web,"查看工具")
    name=next(n for n in provider.tools() if n.startswith(remote.PREFIX))
    provider.reply(fn(name,title="模拟工程"))
    provider.reply(chat_model.model_timeout())
    provider.reply("已发货。")
    reply=ask(web,"查询工程")
    assert reply["body"]=="已发货。" and len(remote_service)==1
    assert not provider.tools() and "模拟工程已发货" in str(provider.requests[-1]["messages"])


def test_timeout_after_a_partial_native_tool_call_retries_with_saved_records(web,provider):
    """A tool call followed by a broken provider stream must not lose prior facts."""
    provider.reply(fn("cash_summary",month="2027-09"))
    # The provider emits a new call, then times out before its terminal frame.
    # The call has not been dispatched by the graph and is safe to discard.
    provider.reply(fn("list_orders",month="2027-09"),chat_model.model_timeout())
    provider.reply("已保留回款结果，订单查询稍后再做。")
    result=ask(web,"同时看 9 月回款和订单")
    assert result["type"]=="done"
    assert "已保留回款结果" in result["body"]
    assert any("超时" in step["title"] for step in result["steps"])
    assert len(provider.requests)==3


@pytest.mark.parametrize("budget,expected",[(2,2),(3,3)])
def test_final_timeout_keeps_verified_facts_within_budget(web,provider,monkeypatch,budget,expected):
    monkeypatch.setattr(agent_flow,"MAX_REQUESTS",budget)
    provider.reply(fn("cash_summary",month="2027-09"))
    provider.reply(chat_model.model_timeout())
    if budget==3:provider.reply(chat_model.model_timeout())
    reply=ask(web,"查询九月回款")
    assert len(provider.requests)==expected and not provider.tools()
    assert "按到账日" in reply["body"] and len(reply["sources"])==1
    stored=web.c.get("/api/chat/history").json()["threads"][0]["messages"][0]
    assert stored["answer"]==reply["body"]


def test_keepalive_during_long_model_wait_does_not_invent_progress():
    from backend.chat import ChatStream
    async def run():
        events=[]
        live=asyncio.Event()
        async def body():
            yield "data: first\n\n"
            await live.wait()
            yield "data: last\n\n"
        async def send(event):
            if event.get("body"):
                events.append(event["body"])
                if event["body"].startswith(b": keep-alive"):live.set()
        response=ChatStream(body())
        response.interval=.01
        await asyncio.wait_for(response.stream_response(send),1)
        assert events[0]==b"data: first\n\n" and events[-1]==b"data: last\n\n"
        assert all(s==b": keep-alive\n\n" for s in events[1:-1])
    asyncio.run(run())


def test_browser_disconnect_does_not_cancel_detached_task(monkeypatch):
    from types import SimpleNamespace
    from backend import chat

    finished=asyncio.Event()
    async def produce(_turn):
        yield "data: first\n\n"
        await asyncio.sleep(.02)
        finished.set()
        yield "data: done\n\n"

    monkeypatch.setattr(chat, "generate", produce)
    turn=SimpleNamespace(run_key="detached-test",thread="a"*32,archive=SimpleNamespace(key="b"*32))
    response=chat.DetachedChatStream(turn)
    async def send(message):
        if message.get("body",b"").startswith(b"data: first"):
            raise RuntimeError("browser closed")
    async def run():
        await response.stream_response(send)
        await asyncio.wait_for(finished.wait(),1)
        await asyncio.sleep(.02)
    asyncio.run(run())
    assert "detached-test" not in chat.DETACHED_RUNS


def test_new_conversation_key_is_independent_of_old_detached_turn():
    from backend import chat
    old=("U0",False,"old-thread")
    new=("U0",False,"new-thread")
    chat.RUNNING.add(old)
    try:
        assert chat.channel_running("U0",False)
        assert new not in chat.RUNNING
    finally:
        chat.RUNNING.discard(old)


def test_repeated_timeout_shows_execution_not_buyer_tables(web,platform,provider):
    allow3(web)
    provider.reply(*(fn("shop_1688_inquiry_details",store="君如",date=f"2026-11-0{i}") for i in range(1,5)))
    provider.reply(chat_model.model_timeout())
    provider.reply(chat_model.model_timeout())
    result=shop(web,"查君如询盘明细并制作 Excel")
    assert result["type"]=="done",result["events"][-2:]
    text="".join(e["text"] for e in result["events"] if e["type"]=="delta")
    assert "涉及 4 个日期" in text and "Excel 未生成" in text
    assert "云海采购" not in text and len(text)<400
    inspected=[x for x in result["steps"] if x.get("inspect")]
    assert len(inspected)==1 and inspected[0]["tool"]=="batch_shop_data"


def test_call_budget_final_timeout_falls_back_without_an_extra_provider_wait(web,platform,provider,monkeypatch):
    """After the tool budget is exhausted, a final model timeout must save facts immediately."""
    monkeypatch.setattr(agent_flow,"MAX_CALLS",1)
    provider.reply(fn("cash_summary",month="2027-09"))
    provider.reply(chat_model.model_timeout())
    provider.reply("这次答复不应再次请求模型。")
    result=ask(web,"查询九月回款")
    assert result["type"]=="done"
    assert len(provider.requests)==2
    assert "按到账日" in result["body"]
