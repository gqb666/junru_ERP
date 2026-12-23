"""Subtasks use the same actor and quota, never a fresh 60 calls per worker."""
import asyncio
import json
import pytest
from sqlalchemy import select
from backend import chat_model,db,agent_flow,config
from backend.core import Rule
from backend.models import Draft,TaskRun
from test_agent import provider,fn,ask,post
from test_agent_space import AGENT,save
from test_shop_agent import shop
from test_store_analytics import allow3
from test_commerce import platform


def assign(agent,title):
    return dict(agent=agent,title=title,instruction=title)


PAIR=[assign("analyst","核查订单汇总"),assign("reviewer","核查回款汇总")]
QUESTION="请多智能体分工协作，核查本月订单与回款。"


def fixture(monkeypatch,pair=PAIR,*,same=False,failed=False,shop=False):
    class Responses:
        active=0
        peak=0
        calls=[]
        combined=[]
        async def stream(self,p,model,messages,tools=None,streaming=True):
            question=next(m["content"] for m in reversed(messages) if m["role"]=="user")
            allowed={t["function"]["name"] for t in tools or []}
            evidence=[json.loads(m["content"]) for m in messages if m["role"]=="tool"]
            self.calls.append((question,allowed,messages[0]["content"]))
            if question==QUESTION:
                if not allowed and not evidence:
                    yield "text","已返回部分结果。"
                    return
                if not evidence:yield fn("delegate_tasks",tasks=pair)
                else:
                    self.combined.append(evidence[0]["data"])
                    yield "text","已对照各项结果。"
                return
            self.active+=1
            self.peak=max(self.peak,self.active)
            try:
                await asyncio.sleep(.04)
                if not evidence:
                    if failed and question==pair[1]["title"]:yield fn("write_file",name="illegal.md",content="test")
                    elif shop:yield fn("shop_1688_ad_compare",start="2026-12-19",end="2026-12-19")
                    elif same or question==pair[1]["title"]:yield fn("cash_summary",month="2027-09")
                    else:yield fn("sales_summary",month="2027-09")
                else:
                    assert evidence[0]["success"],evidence[0]
                    yield "text",question+"已核对。"
            finally:self.active-=1
    provider=Responses()
    monkeypatch.setattr(chat_model,"stream",provider.stream)
    return provider


def test_parallel_delegates_use_real_reads_meter_and_replay(web,provider,monkeypatch):
    replies=fixture(monkeypatch)
    result=ask(web,QUESTION)
    assert result["body"]=="已对照各项结果。" and "incomplete" not in result
    assert replies.peak==2 and len(replies.calls)==6
    combined,=replies.combined
    assert combined["completed"]==2 and [i["title"] for i in combined["assignments"]]==[t["title"] for t in PAIR]
    assert [i["facts"][0]["tool"] for i in combined["assignments"]]==["sales_summary","cash_summary"]
    for question,allowed,sys in replies.calls:
        if question!=QUESTION:
            assert not allowed&{"delegate_tasks","write_file","create_workbook","execute_script","prepare_business_draft","request_accio_action","draw_chart"}
            assert "协作角色" in sys
    assert web.state()["model"]["used"]==6
    main=next(s for s in result["steps"] if s.get("tool")=="delegate_tasks")
    assert [i["status"] for i in main["assignments"]]==["done","done"]
    assert len([s for s in result["steps"] if s.get("tool")])==3
    with db.Session() as s:
        assert len(list(s.scalars(select(Draft).filter_by(kind="chat_turn"))))==1
        task=s.scalar(select(TaskRun))
        p=json.loads(config.decrypt(task.progress_enc))
        assert p["requests"]==6 and p["calls"]==3
    thread,=web.c.get("/api/chat/history").json()["threads"]
    assert thread["messages"][0]["steps"]==result["steps"]


def test_shared_read_cache_and_single_person_limit(web,provider,monkeypatch):
    with db.write() as (s,ws):
        x=ws.options.get("assistants",{})
        ws.options={**ws.options,"assistants":{**x,"query_concurrency":{"U0":1}}}
    replies=fixture(monkeypatch,same=True)
    result=ask(web,QUESTION)
    assert replies.peak==1 and replies.combined[0]["completed"]==2
    assert len([v for v in result["steps"] if v.get("tool")=="cash_summary"])==1


def test_custom_member_is_available_only_in_its_own_channel(web,provider,monkeypatch):
    a=save(web,AGENT)
    save(web,AGENT|dict(channel="agent1688",name="店铺专员"))
    pair=[assign("member_"+a["id"][:12],"查看项目汇总"),PAIR[1]]
    replies=fixture(monkeypatch,pair)
    r=ask(web,QUESTION)
    assert "已对照" in r["body"]
    assert replies.combined[0]["assignments"][0]["agent"]==AGENT["name"]
    assert AGENT["content"] in next(c[2] for c in replies.calls if c[0]==pair[0]["title"])
    assert all("店铺专员" not in c[2] for c in replies.calls)


def test_disallowed_child_effect_is_not_executed_or_claimed(web,provider,monkeypatch):
    replies=fixture(monkeypatch,failed=True)
    r=ask(web,QUESTION)
    assert r.get("incomplete") and "尚未完成" in r["body"]
    assert replies.combined[0]["completed"]==1
    assert not any(s.get("tool")=="write_file" for s in r["steps"])
    assert web.c.get("/api/work/files").json()["items"]==[]


def test_parent_keeps_final_round_and_shared_tool_budget(web,provider,monkeypatch):
    replies=fixture(monkeypatch)
    monkeypatch.setattr(agent_flow,"MAX_CALLS",2)
    monkeypatch.setattr(agent_flow,"MAX_REQUESTS",5)
    r=ask(web,QUESTION)
    assert len(replies.calls)<=5 and replies.calls[-1][0]==QUESTION
    assert len([s for s in r["steps"] if s.get("tool")])<=2
    assert r.get("incomplete") or any(s.get("partial_result") for s in r["steps"])


def test_shop_group_never_gets_ledger_or_external_writes(web,provider,platform,monkeypatch):
    allow3(web)
    replies=fixture(monkeypatch,shop=True)
    out=shop(web,QUESTION)
    assert out["type"]=="done" and replies.combined[0]["completed"]==2
    for q,tools,_ in replies.calls:
        if q==QUESTION:continue
        assert not {"list_orders","write_file","create_workbook","run_python","delegate_tasks"}&tools
    assert sum(s.get("tool")=="shop_1688_ad_compare" for s in out["steps"])==1


def test_resume_completed_assignments_without_repeating_first_agent(web,provider,monkeypatch):
    from contextlib import aclosing
    from test_langgraph import prepare
    from test_task_journal import resume,tasks
    from backend import chat
    with db.write() as (s,ws):
        ws.options={**ws.options,"assistants":{"query_concurrency":{"U0":1}}}
    leads=[]
    opened=[]
    async def stream(p,model,messages,tools=None,streaming=True):
        question=next(m["content"] for m in reversed(messages) if m["role"]=="user")
        facts=[m for m in messages if m["role"]=="tool"]
        if question==QUESTION:
            leads.append(messages[0]["content"])
            if facts:yield "text","汇总已完成。"
            else:yield fn("delegate_tasks",tasks=PAIR)
        elif question==PAIR[0]["title"]:
            opened.append("first")
            yield "text","已看订单。"
        elif len(leads)==1:
            await asyncio.Event().wait()
        else:
            opened.append("second")
            yield "text","已看回款。"
    monkeypatch.setattr(chat_model,"stream",stream)
    async def interrupt():
        turn=prepare(web,QUESTION)
        async with aclosing(chat.generate(turn)) as frames:
            async for frame in frames:
                if json.loads(frame[5:]).get("step",{}).get("title")==PAIR[1]["title"]:return
    asyncio.run(interrupt())
    task,=tasks(web)
    assert task["status"]=="paused"
    result=resume(web,task)
    assert result[-1]["type"]=="done" and not result[-1].get("incomplete")
    assert opened==["first","second"] and "已看订单" in leads[1]


@pytest.mark.parametrize("select_project",[False,True])
def test_team_reads_business_and_project_without_write_rights(web,provider,monkeypatch,select_project):
    from test_projects import seed
    row=seed(web)
    calls=[]
    async def stream(p,model,messages,tools=None,streaming=True):
        question=next(m["content"] for m in reversed(messages) if m["role"]=="user")
        if any(m["role"]=="tool" for m in messages):
            yield "text","两项审阅已完成。"
        elif question==QUESTION:
            yield fn("delegate_tasks",tasks=PAIR)
        else:
            calls.append({t["function"]["name"] for t in tools})
            yield fn("project_files",op="list")
    monkeypatch.setattr(chat_model,"stream",stream)
    result=ask(web,QUESTION,**({"project":row["id"]} if select_project else {"folder":row["folder"]}))
    assert result["project"]==row["id"]
    assert result["body"]=="两项审阅已完成。"
    assert len(calls)==2
    for names in calls:
        assert {"project_files","cash_summary"}<=names
        assert not names & {"project_edit","project_command","project_export","write_file","prepare_business_draft"}
    assert len([s for s in result["steps"] if s.get("tool")=="project_files"])==1
