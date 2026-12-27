"""Conversation navigation is unified. User, role, thread and store scope stay separate."""
import pytest
from backend import db, chat
from backend.models import Draft, uid
from test_agent import ask, fn, post, provider
from test_agent_space import MCP, service
from test_approval_continuity import trigger
from test_task_journal import tasks, resume
from backend.core import Rule
from test_agent_space import save, change, AGENT
from test_shop_agent import shop
from test_store_analytics import allow3, platform

INDEX="/api/chat/conversations"


def entries(web):
    return web.c.get(INDEX).raise_for_status().json()["threads"]


def pin(web,key,flag=True,channel="chat",status=200):
    return web.post("chat/conversations/pin",dict(id=key,channel=channel,pinned=flag),status)


def test_two_builtins_and_two_profiles_share_only_the_index(web, provider,platform):
    allow3(web)
    keys=[]
    for channel,send in (("chat",ask),("agent1688",shop)):
        agent=save(web,AGENT|dict(name=channel+"专员",channel=channel))
        for profile in ("",agent["id"]):
            provider.reply("私有答复不应出现在索引。")
            first=send(web,"同名任务",profile=profile)
            key=first["thread_id"]
            keys.append(key)
            provider.reply("第二轮回答。")
            send(web,"跟进",profile=profile,thread_id=key)
            route="/api/chat/1688/" if channel=="agent1688" else "/api/chat/"
            record,=web.c.get(route+"history",params={"profile":profile,"thread":key}).json()["threads"]
            assert record["title"]=="同名任务" and len(record["messages"])==2
            if profile:
                assert web.c.get(route+"history",params={"thread":key}).json()["threads"]==[]
                (post if channel=="chat" else shop)(web,"不要串到默认助手",status=403,thread_id=key)
                web.post(route.removeprefix("/api/")+"delete",dict(id=key,profile=""),404)
    all_rows=entries(web)
    assert len(all_rows)==4 and {r["id"] for r in all_rows}==set(keys)
    assert all(set(row)=={"title","channel","profile","id","updated_at","pinned_at"} for row in all_rows)
    assert "答复" not in str(all_rows) and not platform.calls
    assert pin(web,keys[0])["pinned_at"]
    assert entries(web)[0]["id"]==keys[0]
    pin(web,keys[0],False)
    assert not any(r["pinned_at"] for r in entries(web))
    pin(web,keys[1])
    change(web,agent,"agent","disable")
    assert keys[-1] not in str(entries(web))
    pin(web,keys[-1],channel="agent1688",status=404)
    pin(web,keys[1],channel="agent1688",status=404)
    web.use("S01")
    assert not entries(web)
    pin(web,keys[1],status=404)
    assert not web.c.get("/api/chat/history",params={"thread":keys[0]}).json()["threads"]
    web.launch()
    assert entries(web)[0]["pinned_at"]
    web.post("chat/delete",dict(id=keys[1]))
    assert keys[1] not in str(entries(web))


@pytest.mark.parametrize("existing", (False, True))
def test_pending_approval_in_the_sidebar_survives_reload(web, provider, service, monkeypatch, existing):
    name, approval, task = trigger(web, provider, monkeypatch, existing)
    items = entries(web)
    row, = [r for r in items if r["id"] == task["thread"]]
    assert row["pending"] == "approval" and row["profile"] == ""
    assert row["title"] == ("查看工具" if existing else "处理测试项目")
    assert name not in str(items) and approval["approval_id"] not in str(items)
    params = {"thread": row["id"], "pending": "1"}
    thread, = web.c.get("/api/chat/history", params=params).json()["threads"]
    assert len(thread["messages"]) == int(existing)
    item = thread["pending"]
    assert item["approval"]["approval_id"] == approval["approval_id"]
    assert item["id"] == task["id"] and item["version"] == task["version"]
    assert "checkpoint" not in str(item) and MCP["token"] not in str(item)
    assert not service
    web.use("S01")
    assert not entries(web)
    assert not web.c.get("/api/chat/history", params=params).json()["threads"]
    web.launch()
    web.post("tasks/" + task["id"] + "/cancel", {"version": task["version"]})
    assert all("pending" not in t for t in entries(web))
    assert not service


def test_paused_first_turn_has_one_title_and_keeps_its_results(web, provider):
    provider.reply(fn("cash_summary", month="2027-09"))
    provider.reply(Rule("模拟中断", 503))
    assert post(web, "核实实际到账")[-1]["type"] == "error"
    task, = tasks(web)
    item, = entries(web)
    assert item["pending"] == "paused" and item["id"] == task["thread"]
    pending = web.c.get("/api/chat/history", params={"thread":item["id"],"pending":"1"}).json()
    info = pending["threads"][0]["pending"]
    assert info["question"] == "核实实际到账" and info["id"] == task["id"]
    assert "approval" not in info and "checkpoint" not in info
    provider.reply("已核对。")
    outcome = resume(web, task)
    row, = entries(web)
    assert "pending" not in row and row["id"] == outcome[-1]["thread_id"]
    assert [v["tool"] for v in provider.facts()] == ["cash_summary"]


def test_paused_followup_stays_in_sidebar_after_browser_resume(web, provider):
    provider.reply("第一轮已完成。")
    first=ask(web,"先建立一个会话")
    provider.reply(fn("cash_summary",month="2027-09"))
    provider.reply(Rule("模型响应超时", 504))
    assert post(web,"继续核对九月回款",thread_id=first["thread_id"])[-1]["type"]=="error"
    row,=[item for item in entries(web) if item["id"]==first["thread_id"]]
    assert row["pending"]=="paused"
    pending=web.c.get("/api/chat/history",params={"thread":first["thread_id"],"pending":"1"}).json()["threads"]
    assert pending and pending[0]["pending"]["question"]=="继续核对九月回款"


def test_paused_history_survives_stale_resume_stamp(web, provider, monkeypatch):
    """Opening history must not require the write-side resume check."""
    from backend import task_journal
    provider.reply(Rule("模型响应超时", 504))
    assert post(web, "后台恢复后继续查看")[-1]["type"] == "error"
    row, = entries(web)
    original = task_journal.prepare
    def stale(*args, **kwargs):
        raise Rule("任务版本已变化", 409, "STALE_VERSION")
    monkeypatch.setattr(task_journal, "prepare", stale)
    body = web.c.get("/api/chat/history", params={"thread": row["id"], "pending": "1"}).json()
    assert body["threads"][0]["pending"]["status"] == "paused"
    monkeypatch.setattr(task_journal, "prepare", original)


def test_running_task_stays_visible_and_reopens_after_browser_reload(web, provider):
    """A disconnected browser must still find the server-owned running task."""
    from test_langgraph import prepare
    from backend import task_journal

    turn = prepare(web, "后台执行中的任务")
    task_journal.start(turn)
    try:
        row, = [item for item in entries(web) if item["id"] == turn.thread]
        assert row["pending"] == "running"
        pending = web.c.get("/api/chat/history", params={"thread": turn.thread, "pending": "1"})
        pending.raise_for_status()
        thread, = pending.json()["threads"]
        assert thread["pending"]["status"] == "running"
        assert thread["pending"]["question"] == "后台执行中的任务"
    finally:
        with task_journal.transaction() as session:
            task = session.get(task_journal.TaskRun, turn.archive.key)
            task.state = "cancelled"
            task.checkpoint = None
        from backend import turn_updates
        turn_updates.release(turn)


def test_inaccessible_reference_cannot_reveal_title_or_pin(web,provider):
    provider.reply("秘密答复。")
    thread=ask(web,"秘密项目")["thread_id"]
    pin(web,thread)
    with db.Session.begin() as s:
        doc=s.query(Draft).filter_by(kind=chat.KIND,model_name=thread).one()
        msg=chat.decode_turn(doc.payload_enc)
        msg["references"]=[["client",uid()]]
        doc.payload_enc=chat.encode_turn(msg)
    assert entries(web)==[]
    pin(web,thread,False,status=404)


def test_title_index_does_not_truncate_a_long_thread_or_accept_a_scripted_title(web,provider):
    provider.reply("一。")
    first=ask(web,"  产品清单\n  华东区域 ")
    with db.Session.begin() as s:
        doc=s.get(Draft,first["turn_id"]) if first.get("turn_id") else s.query(Draft).filter_by(kind=chat.KIND).one()
        for i in range(155):
            s.add(Draft(kind=doc.kind,status=doc.status,actor_id=doc.actor_id,model_name=doc.model_name,
                        payload_enc=doc.payload_enc,origin=doc.origin,request_key=uid(),fingerprint=doc.fingerprint))
    row,=entries(web)
    assert row["title"]=="产品清单 华东区域"
    body=web.c.get("/api/chat/history",params={"thread":first["thread_id"]}).json()["threads"][0]
    assert len(body["messages"])==156
    web.post("chat/conversations/pin",dict(id=row["id"],channel="chat",pinned=True,title="伪造标题"),422)
