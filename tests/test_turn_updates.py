import pytest
from backend import chat_model, turn_updates, db
from backend.core import Rule
from test_agent import provider, fn, ask
from test_task_journal import tasks


def test_change_during_model_call_discards_pending_write_not_previous_result(web, provider, monkeypatch):
    original = provider.stream
    called = []
    async def model(*args, **kwargs):
        if len(provider.requests) == 1:
            key, box = next(iter(turn_updates._live.items()))
            payload = {"thread":box.turn.thread, "key":"extra1", "text":"只给文字，不要生成文件"}
            for _ in range(2):
                assert turn_updates.submit(box.turn.req, key, payload)["accepted"]
            with pytest.raises(Rule):
                turn_updates.submit(box.turn.req, key, payload | {"thread":"not_this_thread"})
            called.append(key)
        async for item in original(*args, **kwargs):
            yield item
    monkeypatch.setattr(chat_model, "stream", model)
    provider.reply(fn("cash_summary", month="2027-09"))
    provider.reply(fn("create_workbook", title="未授权结果", columns=["A"], rows=[[1]]))
    provider.reply("仅展示核对后的数据。")
    out = ask(web, "查看实际到账，生成表格")
    assert len(called) == 1 and not turn_updates._live
    assert sum(f["tool"] == "cash_summary" for f in provider.facts()) == 1
    assert len(provider.facts()) == 1 and "只给文字" in str(provider.requests[-1])
    assert out["question"].count("只给文字") == 1
    assert not web.c.get("/api/work/files").json()["items"]
    assert web.c.get("/api/chat/history").json()["threads"][0]["messages"][0]["question"] == out["question"]
    assert tasks(web)[0]["id"] == called[0]
    assert web.c.post("/api/tasks/"+called[0]+"/updates", json={"thread":out["thread_id"],"key":"late","text":"变化"}).status_code == 404


def test_new_instruction_is_persisted_when_stream_is_interrupted(web, provider, monkeypatch):
    from backend import task_journal
    from backend.models import TaskRun
    from test_agent import post
    from test_task_journal import resume
    original = provider.stream
    async def stop(*args, **kwargs):
        key, box = next(iter(turn_updates._live.items()))
        turn_updates.submit(box.turn.req, key, {"thread":box.turn.thread, "key":"extra2", "text":"加一列日期"})
        raise Rule("暂时中断", 503)
        yield
    monkeypatch.setattr(chat_model, "stream", stop)
    assert post(web,"核对金额")[-1]["type"]=="error"
    row = tasks(web)[0]
    with db.Session() as session:
        state = task_journal.unseal(session.get(TaskRun, row["id"]).checkpoint)
        assert state["updates"][0]["text"] == "加一列日期"
    monkeypatch.setattr(chat_model, "stream", original)
    provider.reply("已补充日期。")
    assert resume(web,row)[-1]["type"] == "done"
    assert "加一列日期" in str(provider.requests[0])
