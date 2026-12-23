"""Session IDs correlate authorized conversations, not credentials or per-turn request IDs."""
import json
import re
import pytest
from backend import db
from backend.chat_session import lookup
from backend.core import Rule
from backend.models import uid
from test_agent import provider
from test_agent_space import AGENT, save, change
from test_commerce import platform
from test_store_analytics import allow3


def send(web,text,thread="",channel="chat",profile="",failed=False):
    m=web.state()["model"]
    payload=dict(text=text,key=uid(),skill="",thread_id=thread,profile=profile,month="2027-09",
                 policy=[m["id"],m["version"],m.get("provider_version",0)])
    r=web.c.post("/api/"+channel+"/stream",json=payload)
    assert r.status_code==200
    session=r.headers["X-Junru-Session-ID"]
    assert re.fullmatch("[a-f0-9]{32}",session)
    last=[json.loads(x[5:]) for x in r.text.splitlines() if x.startswith("data:")][-1]
    if failed:assert last["type"]=="error"
    else:assert last["type"]=="done" and last["thread_id"]==session
    return session


def read(key,full=False):
    with db.Session() as s:return lookup(s,key,messages=full)


@pytest.mark.parametrize("channel",["chat","chat/1688"])
def test_session_id_retained_on_followup_and_separate_by_conversation(web,provider,platform,channel):
    if channel!="chat":allow3(web)
    provider.reply("第一条回复")
    first=send(web,"同一个标题",channel=channel)
    provider.reply("第二条回复")
    assert send(web,"继续",first,channel)==first
    provider.reply("另一段回复")
    second=send(web,"同一个标题",channel=channel)
    assert first!=second
    history=web.c.get("/api/"+channel+"/history").json()["threads"]
    assert {t["id"] for t in history}=={first,second}
    assert "第一条回复" not in str(read(first))
    assert [t["answer"] for t in read(first,True)["turns"]]==["第一条回复","第二条回复"]
    web.post(channel+"/delete",{"id":first})
    with pytest.raises(Rule):read(first,True)
    assert read(second,True)["turns"][0]["answer"]=="另一段回复"


def test_session_id_custom_agent_respects_withdrawal(web,provider):
    agent=save(web,AGENT)
    provider.reply("资料已汇总")
    key=send(web,"按项目汇总",profile=agent["id"])
    assert read(key)["profile"]==agent["id"]
    change(web,agent,"agent","disable")
    with pytest.raises(Rule):read(key,True)


def test_interrupted_session_records_code_only(web,provider,monkeypatch):
    from backend import agent_graph
    async def stop(*args):
        raise Rule("模拟上游错误，勿入日志",502,"EXAMPLE_FAILURE")
        yield
    monkeypatch.setattr(agent_graph,"stream_turn",stop)
    key=send(web,"未完成的第一轮",failed=True)
    report=read(key,True)
    assert report["turns"]==[] and "EXAMPLE_FAILURE" in report["errors"][0]["code"]
    assert "未完成的第一轮" not in str(report) and "勿入日志" not in str(report)
    with pytest.raises(Rule):read("not-an-id")
    with pytest.raises(Rule):read(uid())
