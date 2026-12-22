"""Real graphs and in-process MCP, with isolated SQLite and synthetic models/stores."""
import asyncio
from contextlib import aclosing
import json
from types import SimpleNamespace

import pytest
from langgraph.graph.state import CompiledStateGraph
from langsmith.utils import tracing_is_enabled

from backend import agent_graph, auth, chat, chat_inspection, chat_model, db, entry_graph, query_runtime
from backend.core import Rule
from backend.models import uid
from test_agent import ask, fn, provider
from test_agent_space import AGENT, save
from test_assistant import EXAMPLE, ORDER_FIELDS
from test_commerce import platform
from test_shop_agent import shop
from test_store_analytics import allow3


@pytest.fixture
def nodes(monkeypatch):
    """Observe actual transitions without changing routing, calls or public output."""
    graph=agent_graph.CHAT_GRAPH
    assert isinstance(graph,CompiledStateGraph) and graph.checkpointer is False
    original=graph.astream
    visited=[]
    async def observe(*args,**kwargs):
        assert not tracing_is_enabled()
        assert kwargs["version"]=="v2"
        kwargs["stream_mode"]=[*kwargs["stream_mode"],"updates"]
        async with aclosing(original(*args,**kwargs)) as source:
            async for item in source:
                if item["type"]=="updates":
                    visited.extend(item["data"])
                if item["type"] in ("updates","values"):
                    assert "sensitive-marker" not in str(item)
                    assert "message_v2" not in str(item) and "data:image" not in str(item)
                    assert "file_id" not in str(item) and "api_key" not in str(item)
                yield item
    monkeypatch.setattr(graph,"astream",observe)
    return visited


@pytest.mark.parametrize("channel,custom",[("chat",False),("agent1688",False),("chat",True),("agent1688",True)])
def test_live_routes_use_graph_and_keep_graph_data_out_of_sse(web,provider,platform,nodes,channel,custom):
    allow3(web)
    profile=save(web,AGENT|dict(channel=channel))["id"] if custom else ""
    provider.reply(fn("load_skill",id="guide:xlsx"))
    provider.reply(fn("create_workbook",title="库存表",columns=["货号","库存"],rows=[["sensitive-marker",7]]))
    provider.reply("完成。")
    action=shop if channel=="agent1688" else ask
    reply=action(web,"请制表 Excel sensitive-marker",profile=profile)
    assert reply["type"]=="done" and "sensitive-marker" not in str(reply["events"])
    one=["plan_batches","resolve_batch","tools","collect","review","model"]
    assert nodes==["authorize","model",*one,*one,"save"]
    assert not any(e["type"] in ("values","updates","tasks") for e in reply["events"])
    assert len(provider.requests)==3
    file=next(v["file_id"] for v in reply["sources"] if v.get("file_id"))
    assert web.c.get("/api/work/files/"+file).content.startswith(b"PK")
    assert web.c.get("/api/health").json()["agent_graphs"]==["junru_chat","junru_entry"]


@pytest.mark.parametrize("channel",["chat","agent1688"])
def test_open_ended_question_can_finish_with_no_tools_or_sheet_guide(web,platform,provider,nodes,channel):
    allow3(web)
    provider.reply("可以直接问客户用途、容量和交付地址。")
    send=shop if channel=="agent1688" else ask
    reply=send(web,"给我一句回复客户的话术模板，只要一句话。")
    assert reply["type"]=="done" and not reply["sources"] and not platform.calls
    assert nodes==["authorize","model","save"]
    assert "连续目标按首行" not in provider.requests[0]["messages"][0]["content"]
    assert not web.c.get("/api/work/files").json()["items"]


def test_read_retry_and_model_repair_are_separate_branches(web,provider,nodes,monkeypatch):
    original=chat.query_one
    called=[]
    async def flaky(turn,name,args):
        called.append(name)
        if len(called)==1:raise Rule("临时不可用",503,"UNAVAILABLE")
        return await original(turn,name,args)
    monkeypatch.setattr(chat,"query_one",flaky)
    provider.reply(fn("cash_summary",month="2027-09"))
    provider.reply(chat_model.context_limit())
    provider.reply("已核对回款。")
    reply=ask(web,"9 月回款")
    assert nodes==["authorize","model","plan_batches","resolve_batch","tools","retry_reads","collect",
                   "review","model","model","save"]
    assert called==["cash_summary","cash_summary"] and len(reply["sources"])==1
    assert len(provider.requests)==3 and reply["body"]=="已核对回款。"


def test_committed_workbook_is_not_replayed_by_graph(web,provider,nodes):
    provider.reply(fn("create_workbook",columns=["货号"],rows=[["301"]]))
    provider.reply(chat_model.context_limit())
    provider.reply(chat_model.context_limit())
    result=ask(web,"制作 Excel")
    assert nodes[-2:]==["fallback","save"] and nodes.count("tools")==1
    assert len(web.c.get("/api/work/files").json()["items"])==1
    assert len(result["sources"])==1 and not provider.tools()


def prepare(web,question,shop=False):
    model=web.state()["model"]
    req=SimpleNamespace(cookies={auth.COOKIE:web.c.cookies[auth.COOKIE]})
    data=dict(month="2027-09",text=question,key=uid(),policy=[model["id"],model["version"],model["provider_version"]])
    with db.Session() as s:return chat.prepare(s,req,data,shop)


def test_disconnect_while_tool_is_running_releases_permits_and_archive(web,provider,monkeypatch):
    turn=prepare(web,"核对回款")
    provider.reply(fn("cash_summary"))
    async def run():
        started=asyncio.Event()
        closed=asyncio.Event()
        async def stalled(*_):
            started.set()
            try:await asyncio.Event().wait()
            finally:closed.set()
        monkeypatch.setattr(chat,"query_one",stalled)
        async with asyncio.timeout(5):
            async with aclosing(chat.generate(turn)) as frames:
                async for frame in frames:
                    ev=json.loads(frame[5:])
                    if ev.get("step",{}).get("tool")=="cash_summary":
                        await started.wait()
                        break
            await closed.wait()
    asyncio.run(run())
    assert not chat.RUNNING and not chat_inspection._LIVE
    assert not query_runtime._waiting and not query_runtime._active
    assert not web.c.get("/api/chat/history").json()["threads"]


def test_overlapping_members_isolated_and_stream_before_model_finishes(web,provider,monkeypatch):
    a=prepare(web,"first-private")
    # A second browser has no existing session cookie. Logging into the same
    # cookie jar would intentionally revoke the first member's session.
    web.c.cookies.clear()
    web.use("B01")
    b=prepare(web,"second-private")
    assert a.actor!=b.actor
    async def run():
        release=asyncio.Event()
        received=set()
        async def stream(p,model,messages,*args,**options):
            assert not tracing_is_enabled()
            q=messages[-1]["content"]
            yield "text",q
            await release.wait()
            yield "text","完成"
        monkeypatch.setattr(chat_model,"stream",stream)
        async def read(turn):
            events=[]
            async for frame in chat.generate(turn):
                ev=json.loads(frame[5:])
                assert ev["type"]!="error",ev.get("message")
                events.append(ev)
                if ev["type"]=="delta":
                    received.add(turn.actor)
                    if len(received)==2:release.set()
            return events
        async with asyncio.timeout(8):
            first,second=await asyncio.gather(read(a),read(b))
        assert first[-1]["type"]==second[-1]["type"]=="done"
        assert first[-1]["thread_id"]!=second[-1]["thread_id"]
        assert [row["text"] for row in first if row["type"]=="delta"]==[a.text,"完成"]
        assert [row["text"] for row in second if row["type"]=="delta"]==[b.text,"完成"]
    asyncio.run(run())
    assert not chat.RUNNING and not chat_inspection._LIVE


def test_draft_graph_reuses_idempotency_key_without_a_second_model_call(web,scripted_model,monkeypatch):
    graph=entry_graph.ENTRY_GRAPH
    assert isinstance(graph,CompiledStateGraph) and graph.checkpointer is False
    original=graph.invoke
    states=[]
    def run(*args,**kwargs):
        assert not tracing_is_enabled()
        state=original(*args,**kwargs)
        assert EXAMPLE not in str(state) and "records" not in state
        states.append(state)
        return state
    monkeypatch.setattr(graph,"invoke",run)
    key=uid()
    initial=web.state()["orders"]
    a=scripted_model(EXAMPLE,"order",ORDER_FIELDS,key=key)
    b=scripted_model(EXAMPLE,"order",ORDER_FIELDS,key=key)
    assert a["id"]==b["id"] and a["status"]=="待确认"
    assert [s["existing"] for s in states]==[False,True]
    assert len(scripted_model.calls)==1
    assert web.state()["orders"]==initial
