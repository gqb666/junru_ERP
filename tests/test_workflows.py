"""No real merchant, live model or active user schedule is used."""
from datetime import datetime,timedelta
import time

from sqlalchemy import select
from backend import db,workflows as wf,merchant_inquiries as mi
from backend.models import Workflow,WorkflowRun,TaskRun,User,Inquiry,Draft,uid
from backend.core import CST
from test_agent import provider,fn
from test_personal_workspace import add
from test_store_analytics import allow3
from test_commerce import platform


def spec(**override):
    return dict(name="我的日报",kind="agent",cadence="manual",channel="chat",steps=["按 {业务日期} 查回款","将上一步整理为交接清单"])|override


def sync(destination="draft",**kw):
    return dict(name="询盘早报",kind="inquiry",cadence="manual",inquiry=dict(
        stores=["1688君如","1688智洁"],owner="S01",destination=destination))|kw


def save(web,item):
    return web.post("workflows",dict(action="save",spec=item))


def run(web,item,day="2026-12-19",key=None):
    job=web.post("workflows",dict(action="run",date=day,key=key or uid(),**item))
    for _ in range(160):
        jobs=next(row["runs"] for row in web.c.get("/api/workflows").json()["items"] if row["id"]==item["id"])
        visible=next(j for j in jobs if j["id"]==job["id"])
        if visible["status"] not in wf.ACTIVE:return visible
        time.sleep(0.03)
    raise AssertionError("workflow stuck")


def test_worker_orders_instructions_and_keeps_one_thread(web,provider):
    folder=add(web,"交接资料")["id"]
    item=save(web,spec(folder=folder))
    provider.reply(fn("cash_summary",month="2026-12"))
    provider.reply("已核实回款。")
    provider.reply("已整理清单。")
    key=uid()
    job=run(web,item,key=key)
    assert job["status"]=="done" and job["progress"]==2,job
    assert "按 2026-12-19 查回款" in str(provider.requests[0]["messages"])
    assert "已核实回款" in str(provider.requests[-1]["messages"])
    assert "remember_preference" not in provider.tools()
    assert not any(x.startswith("request_") for x in provider.tools())
    again=run(web,item,key=key)
    assert again["id"]==job["id"] and len(provider.requests)==3
    with db.Session() as s:
        row=s.get(Workflow,item["id"])
        assert "交接" not in row.spec_enc
        runs=list(s.scalars(select(TaskRun).filter_by(thread=job["result"]["thread"])))
        assert len(runs)==2 and all(r.folder==folder for r in runs)
    paused=web.post("workflows",dict(action="pause",**item))
    web.post("workflows",dict(action="run",key=uid(),**paused),409)
    web.post("workflows",dict(action="enable",**item),409)
    enabled=web.post("workflows",dict(action="enable",**paused))
    web.use("S02")
    assert web.c.get("/api/workflows").json()["items"]==[]
    web.post("workflows",dict(action="remove",**enabled),404)
    web.launch()
    web.post("workflows",dict(action="remove",**enabled))
    assert not web.c.get("/api/workflows").json()["items"]


def test_a_claim_without_an_expected_workbook_cannot_advance_the_workflow(web, provider):
    task = save(web, spec(steps=["交付核对表", "汇总上一份材料"], receipts=["file/xlsx", "auto"]))
    provider.reply("文件已生成。")
    provider.reply("目前未生成可下载文件。")
    job = run(web, task)
    assert job["status"] == "partial" and job["progress"] == 0
    assert len(provider.requests) == 2
    assert all("汇总上一份材料" not in str(r["messages"]) for r in provider.requests)
    assert "可下载的 Excel 工作簿" in str(provider.requests[0]["messages"])
    with db.Session() as session:
        receipt = session.get(TaskRun, job["result"]["task"])
        assert receipt.state == "incomplete"
        assert wf.task_journal.public(receipt)["progress"]["delivery"]["files"] == 0


def test_workflow_continues_only_after_repairing_and_checking_the_expected_output(web, provider):
    task = save(web, spec(steps=["统计到账情况", "制表"], receipts=["query", "file/xlsx"]))
    provider.reply(fn("cash_summary", month="2026-12"))
    provider.reply("已核实回款。")
    provider.reply("请手动制作。")
    provider.reply(fn("create_workbook", title="核对表", columns=["状态"], rows=[["已核对"]]))
    provider.reply("已生成。")
    job = run(web, task)
    assert job["status"] == "done" and job["progress"] == 2
    assert len(provider.requests) == 5
    with db.Session() as session:
        receipt = session.get(TaskRun, job["result"]["task"])
        assert wf.task_journal.public(receipt)["progress"]["delivery"] == {"status":"delivered","files":1}


def test_workflow_rejects_unknown_or_misaligned_receipt_types(web, provider):
    for answers in (["auto"], ["file/exe", "auto"], ["query", 42], "auto"):
        web.post("workflows", dict(action="save", spec=spec(receipts=answers)), 422)
    assert not web.c.get("/api/workflows").json()["items"]


def test_schedule_using_business_clock_and_once_per_slot(web,provider,monkeypatch):
    frozen=datetime(2027,1,3,23,59,59,tzinfo=CST)
    monkeypatch.setattr(wf,"clock",lambda:frozen)
    scheduled=spec(cadence="weekly",weekday=0,time="00:00")
    due=datetime.fromtimestamp(wf.next_due(scheduled,frozen),CST)
    assert due==frozen+timedelta(seconds=1) and wf.next_due(scheduled,due)==int(due.timestamp())+604800
    # Test the durable queue directly. No production trigger.
    item=save(web,scheduled)
    wf.tick(frozen)
    with db.Session() as s:assert not s.scalar(select(WorkflowRun))
    provider.reply("日报第一步。")
    provider.reply("日报第二步。")
    wf.tick(due);wf.tick(due)
    with db.Session() as s:
        job,=s.scalars(select(WorkflowRun))
        assert job.business_day=="2027-01-03"
        assert s.get(Workflow,item["id"]).due==int(due.timestamp())+604800


def test_grant_revoked_and_restart_never_replays_running_jobs(web,provider):
    item=save(web,spec())
    with db.write() as (s,_):
        job=wf.enqueue(s,s.get(Workflow,item["id"]),"auto:99","2026-12-20")
        job.lease="past-service"
        job.state="running"
        user=s.get(User,"U0")
        user.auth_version+=1
    with wf.task_journal.transaction() as s:wf.recover(s)
    with db.Session() as s:
        assert s.scalar(select(WorkflowRun)).state=="review"
    web.launch()
    assert web.c.get("/api/workflows").json()["items"][0]["stale"]
    web.post("workflows",dict(action="run",key=uid(),**item),403)
    assert not provider.requests


def sources(monkeypatch):
    def transcripts(link,day):
        all_rows=mi.ConversationRows()
        all_rows.accounts={"ChatOnly","Both"}
        return all_rows,True
    monkeypatch.setattr(mi,"conversations",transcripts)
    monkeypatch.setattr(mi,"customers",lambda link,day:({"Both":("12:00:00",None),"CrmOnly":("09:30:00",None)},False))


def test_collect_daily_draft_reconcile_missing_sources_and_no_duplicate(web,provider,platform,monkeypatch):
    allow3(web)
    sources(monkeypatch)
    options=web.c.get("/api/workflows").json()["inquiry"]
    assert options["draft"] and len(options["stores"])==3
    item=save(web,sync())
    job=run(web,item)
    assert job["status"]=="partial" and job["result"]["created"]==6,job
    assert job["result"]["gaps"]==["1688君如 CRM","1688智洁 CRM"]
    assert not provider.requests and "ChatOnly" not in str(job)
    with db.Session() as s:
        assert not s.scalar(select(Inquiry).filter_by(origin="workflow"))
        draft=s.get(Draft,job["result"]["draft"])
        from backend import assistant
        body=assistant.open_draft(draft)
        assert {r["account"] for r in body["records"]}=={"Both","CrmOnly","ChatOnly"}
    again=run(web,item)
    assert again["result"]["skipped"]==6 and not again["result"]["created"]
    web.confirm(body)
    final=run(web,item)
    assert final["result"]["skipped"]==6


def test_collect_only_on_explicit_register_keeps_store_and_date(web,provider,platform,monkeypatch):
    allow3(web)
    sources(monkeypatch)
    monkeypatch.setattr(mi,"customers",lambda link,day:({},True))
    item=save(web,sync("register"))
    job=run(web,item)
    assert job["status"]=="done" and job["result"]["counts"]=={"有效":2,"重复":2},job
    assert run(web,item)["result"]["skipped"]==4
    assert run(web,item,"2026-12-20")["result"]["counts"]=={"重复":4}
    with db.Session() as s:
        rows=list(s.scalars(select(Inquiry).filter_by(origin="workflow")))
        assert len(rows)==8 and all(r.owner_id=="S01" for r in rows)
    web.use("S01")
    assert web.c.get("/api/workflows").json()["inquiry"] is None
    web.post("workflows",dict(action="save",spec=sync("register")),403)


def test_binding_changes_during_fetch_discard_whole_batch(web,provider,platform,monkeypatch):
    allow3(web)
    sources(monkeypatch)
    item=save(web,sync("register"))
    original=wf.finish_inquiry
    def revoke(identity,entries):
        with db.write() as (s,_):s.get(User,"S01").enabled=False
        return original(identity,entries)
    monkeypatch.setattr(wf,"finish_inquiry",revoke)
    job=run(web,item)
    assert job["status"]=="failed"
    with db.Session() as s:assert not s.scalar(select(Inquiry).filter_by(origin="workflow"))


def test_chat_draft_requires_confirmation_and_is_personal(web,provider):
    from test_agent import ask
    from backend import assistant
    provider.reply(fn("prepare_business_draft",kind="inquiry",
                      records=[dict(date="2027-09-14",platform="1688",owner="林晓",account="MyID")]))
    provider.reply("请核对录入草稿。")
    reply=ask(web,"给林晓创建一条询盘草稿，1688 账号 MyID，2027-09-14。")
    source,=reply["sources"]
    assert source["draft_id"] and source["route"]=="drafts"
    with db.Session() as s:
        assert not s.scalar(select(Inquiry).filter_by(account="MyID"))
        data=assistant.open_draft(s.get(Draft,source["draft_id"]))
        assert data["status"]=="待确认" and data["records"][0]["owner_id"]=="S01"
    web.confirm(data)
    with db.Session() as s:assert s.scalar(select(Inquiry).filter_by(account="MyID"))
    provider.reply("不创建草稿。")
    ask(web,"不要给我创建草稿")
    assert "prepare_business_draft" in provider.tools()
