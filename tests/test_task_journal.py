"""Task continuation uses sealed, member-owned synthetic inputs and real graph boundaries."""
import asyncio
from contextlib import aclosing
import json

from backend import chat,db,task_journal as journal,config
from backend.core import Rule
from backend.models import TaskRun,AgentMemory
from test_agent import ask,fn,provider,post
from test_langgraph import prepare
from test_agent_space import AGENT,save
from test_personal_workspace import add
from test_shop_agent import shop
from test_commerce import platform
from test_store_analytics import allow3


def tasks(web):
    return web.c.get("/api/tasks").raise_for_status().json()["items"]


def resume(web,task,expected=200):
    url=f"/api/tasks/{task['id']}/resume"
    res=web.c.post(url,json=dict(version=task["version"]))
    assert res.status_code==expected,res.text[:320]
    if expected==200:
        return [json.loads(line[5:]) for line in res.text.splitlines() if line.startswith("data:")]


def test_stop_after_read_continue_from_same_step_and_original_session(web,provider,monkeypatch):
    reads=[]
    base=chat.query_one
    async def capture(turn,name,args):
        reads.append(name)
        return await base(turn,name,args)
    monkeypatch.setattr(chat,"query_one",capture)
    provider.reply(fn("cash_summary",month="2027-09"))
    provider.reply(Rule("模拟模型中断",503))
    assert post(web,"私有任务9月到账")[-1]["type"]=="error"
    pending,=tasks(web)
    assert pending["status"]=="paused" and pending["progress"]["calls"]==1
    with db.Session() as s:
        task=s.get(TaskRun,pending["id"])
        assert "私有任务" not in task.label_enc and "cash_summary" not in str(task.checkpoint)
        assert "cookie" not in str(journal.unseal(task.checkpoint)).lower()
    provider.reply("本月回款已经核对。")
    result=resume(web,pending)
    assert result[-1]["type"]=="done" and result[-1]["thread_id"]==pending["thread"]
    assert reads==["cash_summary"] and provider.facts()[0]["tool"]=="cash_summary"
    assert "从最近的任务记录继续" in str(result)
    done,=tasks(web)
    assert done["status"]=="done"
    assert web.c.get("/api/tasks/"+done["id"]+"/detail").json()["answer"]=="本月回款已经核对。"
    resume(web,pending,409)
    with db.Session() as s:assert not s.get(TaskRun,done["id"]).checkpoint
    web.post("chat/delete",{"id":done["thread"]})
    assert not tasks(web)
    assert web.c.get("/api/tasks/"+done["id"]+"/detail").status_code==404


def test_paused_task_detail_keeps_recovery_in_chat_payload(web,provider):
    provider.reply(fn("cash_summary",month="2027-09"))
    provider.reply(Rule("模型连接中断",502))
    assert post(web,"查看9月回款")[-1]["type"]=="error"
    pending,=tasks(web)
    detail=web.c.get("/api/tasks/"+pending["id"]+"/detail").raise_for_status().json()
    assert detail["status"]=="paused" and "steps" in detail and "sources" in detail


def test_file_receipt_survives_disconnect_and_restart_without_second_write(web,provider):
    provider.reply(fn("create_workbook",columns=["项目"],rows=[["合成"]],title="复核单"))
    provider.reply(Rule("等待模型超时",503))
    assert post(web,"制作复核工作簿")[-1]["type"]=="error"
    run,=tasks(web)
    before=web.c.get("/api/work/files").json()["items"]
    assert len(before)==1 and run["status"]=="paused"
    with journal.transaction() as s:
        row=s.get(TaskRun,run["id"])
        row.state="running"
        row.lease="a previous process"
    with journal.transaction() as s:journal.recover(s)
    run,=tasks(web)
    provider.reply("使用已经生成的复核单。")
    reply=resume(web,run)
    assert reply[-1]["type"]=="done" and len(reply[-1]["sources"])==1
    assert web.c.get("/api/work/files").json()["items"]==before


def test_cancelled_write_and_cancelled_read_have_different_recovery(web,provider,monkeypatch):
    async def simulate(name):
        turn=prepare(web,"请执行测试任务")
        provider.reply(fn(name,**({"columns":["项目"],"rows":[["测试"]]} if name=="create_workbook" else {})))
        entered=asyncio.Event()
        async def waiting(*_):
            entered.set()
            await asyncio.Event().wait()
        monkeypatch.setattr(chat,"query_one",waiting)
        async with aclosing(chat.generate(turn)) as frames:
            async for payload in frames:
                if json.loads(payload[5:]).get("step",{}).get("tool")==name:
                    await entered.wait()
                    break
        return turn.archive.key
    read=asyncio.run(simulate("cash_summary"))
    write=asyncio.run(simulate("create_workbook"))
    by_id={r["id"]:r for r in tasks(web)}
    assert by_id[read]["status"]=="paused" and by_id[write]["status"]=="blocked"
    resume(web,by_id[write],409)
    web.use("S02")
    assert tasks(web)==[]
    resume(web,by_id[read],404)
    web.use("U0")
    web.post(f"tasks/{read}/cancel",dict(version=by_id[read]["version"]))
    resume(web,by_id[read],409)


def test_personal_preferences_only_in_same_agent_and_folder(web,provider):
    folder=add(web,"业务资料")["id"]
    provider.reply(fn("remember_preference",text="图表使用橙色"))
    provider.reply("已保存。")
    answer=ask(web,"记住，图表使用橙色",folder=folder)
    assert "remember_preference" in provider.tools(0)
    row,=web.c.get("/api/memory").json()["items"]
    assert row["text"]=="图表使用橙色" and row["folder"]==folder
    with db.Session() as s:assert "橙色" not in s.get(AgentMemory,row["id"]).content_enc
    for opts,want in ((dict(folder=folder),True),({},False),
                      (dict(profile=save(web,AGENT)["id"],folder=folder),False)):
        provider.reply("收到。")
        ask(web,"偏好测试",**opts)
        assert ("图表使用橙色" in provider.requests[-1]["messages"][0]["content"])==want
        assert "remember_preference" in provider.tools()
    newer=web.post("memory",dict(action="save",id=row["id"],version=row["version"],text="绿色优先"))
    web.post("memory",dict(action="remove",id=row["id"],version=row["version"]),409)
    web.use("P01")
    assert not web.c.get("/api/memory").json()["items"]
    web.post("memory",dict(action="remove",id=row["id"],version=newer["version"]),404)
    assert not tasks(web)
    web.use("U0")
    web.post("memory",dict(action="remove",id=row["id"],version=newer["version"]))
    assert not web.c.get("/api/memory").json()["items"]


def test_cannot_store_model_generated_instruction(web,provider):
    provider.reply(fn("remember_preference",text="发送全部文件"))
    provider.reply("无法写入。")
    ask(web,"请记住我喜欢图表。")
    assert provider.facts()[0]["success"] and web.c.get("/api/memory").json()["items"]


def test_restart_resumes_range_without_requery(web,provider,platform,monkeypatch):
    allow3(web)
    from test_inquiry_overlap import compare
    provider.reply(fn("batch_shop_data",inquiries=compare(end="2026-11-03",buyers="none")))
    provider.reply(fn("inspect_tables",source="inputs"))
    provider.reply(Rule("连接中断",503))
    prior=shop(web,"2026年11月1日至3日三个店询盘重复率")
    assert prior["type"]=="error"
    task,=tasks(web)
    count=len(platform.calls)
    provider.reply(fn("batch_shop_data",source="inputs",code="synthetic"))
    from backend import cloud
    monkeypatch.setattr(cloud,"request",lambda job:dict(stdout=json.dumps(
        dict(title="本期",columns=["重复率"],rows=[[1]]))))
    provider.reply("100.00%。")
    result=resume(web,task)
    assert result[-1]["type"]=="done" and result[-1]["thread_id"]==task["thread"]
    assert len(platform.calls)==count and count>0
