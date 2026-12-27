"""Authenticated, synthetic 1688 sessions. No provider or remote execution."""
import json
import subprocess
import sys
from io import BytesIO
from types import SimpleNamespace
import pytest
from openpyxl import load_workbook

from backend import chat, cloud, commerce, shop_batch as batch, query_runtime
from backend.core import Rule
from test_agent import provider, fn, ask
from test_chat_inspection import tools, handle, SHOP
from test_commerce import platform
from test_inquiry_overlap import QUESTION, readonly_report
from test_shop_agent import shop, DETAIL
from test_store_analytics import allow3, STORES

SCRIPT = """import json
from collections import Counter
counts=Counter(r[0] for t in data for r in t['rows'])
print(json.dumps(dict(title='门店分析',columns=['店铺','条数'],rows=sorted(counts.items()))))"""

def body(result):
    assert result["type"]=="done",result["events"][-2:]
    return "".join(x["text"] for x in result["events"] if x["type"]=="delta")

def download(web,result):
    item,=[s for s in result["sources"] if s.get("file_id")]
    return load_workbook(BytesIO(web.c.get("/api/work/files/"+item["file_id"]).content),data_only=True)


def test_merchant_id_reads_all_customer_pages(web,platform,monkeypatch):
    allow3(web)
    from backend.models import User
    pages=[]
    original_rpc=commerce.rpc
    def paged_rpc(operation,**kwargs):
        if operation!="call":
            return original_rpc(operation,**kwargs)
        if kwargs["name"]!="customer_list":
            return original_rpc(operation,**kwargs)
        page=kwargs["args"]["pageNum"]
        pages.append(page)
        if page==1:
            return dict(success=True,data=[dict(sellerId="3390404229") for _ in range(50)],total=51,totalPage=2,pageNo=1)
        return dict(success=True,data=[dict(sellerId="3390404229")],total=51,totalPage=2,pageNo=2)
    monkeypatch.setattr(commerce,"rpc",paged_rpc)
    turn=SimpleNamespace(verify=lambda session:session.get(User,"U0"),shop=True,allowed={DETAIL})
    assert batch.merchant_id(turn,"1688君如")=="3390404229"
    assert pages==[1,2]

@pytest.mark.parametrize("legacy",[False,True])
def test_followup_after_report_without_day_queries(web,provider,platform,monkeypatch,legacy):
    allow3(web)
    monkeypatch.setattr(chat,"day",lambda:"2026-12-23")
    if legacy:monkeypatch.setattr(batch.Workspace,"persist",lambda *a:None)
    first=readonly_report(web,provider,monkeypatch,QUESTION)
    body(first)
    before=len(platform.calls)
    provider.reply(fn(batch.NAME,source="previous",merchant_ids=True,export="补充商家编号"))
    provider.reply("123401、123402、123403。")
    answer=shop(web,"商家id我也要",thread_id=first["thread_id"])
    assert "1234" in body(answer)
    assert len(provider.requests)==4 and batch.NAME in provider.tools()
    calls=platform.calls[before:]
    assert "inquiry_data_batch_query" not in str(calls)
    assert str(calls).count("customer_list")== (3 if legacy else 0)
    tab=download(web,answer)
    assert tab["各店重复率"]["F3"].value=="商家ID"
    assert {tab["各店重复率"][f"F{i}"].value for i in range(4,7)}=={"123401","123402","123403"}
    assert tab["全部买家"]["A3"].value=="旺旺账号"
    assert tab["取数核对"].max_row==93
    assert download(web,first)["各店重复率"].max_column==5
    assert len(tools(answer))==1


def test_model_generated_script_with_repair_and_followup(web,provider,platform,monkeypatch):
    allow3(web)
    attempted=[]
    def worker(job):
        assert job["action"]=="python" and job["entry"]=="tables" and set(job)=={"action","entry","code","data"}
        attempted.append(job)
        if len(attempted)==1:
            raise Rule("代码执行失败",422,"JOB_FAILED")
        assert job["code"]==SCRIPT
        assert len(job["data"][0]["rows"])==39
        raw=json.dumps(job["data"])
        assert "sellerId" not in raw and "请问有现货" not in raw
        run=subprocess.run([sys.executable,"-IBS","-c","import json,sys\ndata=json.load(sys.stdin)\n"+SCRIPT],
                           input=raw.encode(),capture_output=True,timeout=5,check=True)
        return dict(stdout=run.stdout.decode())
    monkeypatch.setattr(cloud,"request",worker)
    req=dict(tool=DETAIL,stores=list(STORES),start="2026-11-01",end="2026-11-03")
    provider.reply(fn(batch.NAME,queries=[req],code="incomplete"))
    provider.reply(fn(batch.NAME,source="current",code=SCRIPT,export="三店分析"))
    provider.reply("计算完成。")
    result=shop(web,"三家店11月1日到3日询盘分组统计并制表")
    body(result)
    assert batch.NAME in provider.tools(0)
    assert len(attempted)==2 and attempted[0]["data"]==attempted[1]["data"]
    assert len(tools(result))==2 and str(platform.calls).count("inquiry_data_batch_query")==9
    sheet=download(web,result)["门店分析"]
    assert sorted(r[1].value for r in list(sheet.rows)[3:])==[9,15,15]
    assert SCRIPT not in str(web.post(SHOP,handle(tools(result)[1])))
    before=len(platform.calls)
    provider.reply(fn(batch.NAME,source="previous",columns=["条数","店铺"],export="换序"))
    provider.reply("已调整列序。")
    later=shop(web,"把条数改到第一列再导出",thread_id=result["thread_id"])
    body(later)
    assert len(platform.calls)==before and download(web,later).active["A3"].value=="条数"
    assert not query_runtime._stores


def test_combines_daily_calls_and_preserves_noncontiguous_days(web,platform,provider):
    allow3(web)
    provider.reply(*(fn(DETAIL,store="君如",date=f"2026-11-{i:02d}") for i in (1,2,4,5,5)))
    provider.reply("已核对。")
    result=shop(web,"检查指定日期的询盘")
    body(result)
    job,=tools(result)
    assert job["tool"]==batch.NAME
    snap=web.post(SHOP,handle(job))
    assert snap["result"]["reads"]==4 and len(snap["parameters"]["queries"])==2
    assert "2026-11-03" not in str(snap)
    assert provider.facts()[0]["data"]["tables"][0]["count"]==20


def test_private_tool_scopes_and_no_cross_thread(web,platform,provider,monkeypatch):
    allow3(web)
    provider.reply("您好。")
    ask(web)
    assert batch.NAME not in provider.tools()
    web.use("P01")
    provider.reply(fn(batch.NAME,source="previous",code=SCRIPT))
    res=shop(web,"跑个脚本")
    assert res["type"]=="error"
    spec=next(t["function"] for t in provider.requests[-1]["tools"] if t["function"]["name"]==batch.NAME)
    assert "code" not in spec["parameters"]["properties"]
    assert not web.c.get("/api/work/files").json()["items"]
    provider.reply(fn(batch.NAME,queries=[dict(tool="list_orders",stores=["君如"],start="2026-11-01",end="2026-11-01")]))
    provider.reply("该项无法使用。")
    count=len(platform.calls)
    res=shop(web,"查内部订单")
    assert len(platform.calls)==count
    assert all(s["status"]!="done" for s in res.get("steps",[]) if s.get("tool"))


def test_mixed_reports_merge_all_days_and_whole_ranges(web,platform,provider):
    allow3(web)
    provider.reply(fn(batch.NAME,queries=[
        dict(tool="shop_1688_channel_traffic",stores=["君如","君梦"],start="2026-12-18",end="2026-12-20"),
        dict(tool="shop_1688_ad_plans",stores=["君如"],start="2026-12-15",end="2026-12-20"),
        dict(tool="shop_1688_daily_trade",stores=["智洁"],start="2026-12-20",end="2026-12-20"),
    ],export="经营核对"))
    provider.reply("已导出。")
    result=shop(web,"批量核对渠道、计划和交易日报并导出")
    body(result)
    report=download(web,result)
    assert len(report.sheetnames)==3 and report.worksheets[0].max_row>=9
    facts=provider.facts()[0]["data"]
    assert facts["reads"]==8
    assert not facts["tables"][0]["more"] and len(facts["tables"][0]["rows"])==facts["tables"][0]["count"]
    assert not query_runtime._stores


def test_model_selects_explicit_range_and_reuses_account_data(web,platform,provider,monkeypatch):
    allow3(web)
    monkeypatch.setattr(batch,"day",lambda:"2026-12-21")
    provider.reply(fn(batch.NAME,queries=[dict(tool="shop_1688_channel_traffic",stores=["君如"],start="2026-12-18",end="2026-12-20")]))
    provider.reply("已按天核对。")
    result=shop(web,"查君如最近3天渠道流量")
    body(result)
    assert tools(result)[0]["tool"]==batch.NAME
    assert provider.facts()[0]["data"]["reads"]==3
    before=len(platform.calls)
    provider.reply(fn(batch.NAME,source="previous",columns=["店铺","查询期间"],export="日期清单"))
    provider.reply("已导出。")
    again=shop(web,"只留店铺和查询期间导出",thread_id=result["thread_id"])
    body(again)
    assert len(platform.calls)==before and download(web,again).active.max_column==2


def test_new_session_cannot_recover_earlier_tables(web,platform,provider):
    allow3(web)
    provider.reply(fn(DETAIL,store="君如",date="2026-12-20"))
    provider.reply("已核对。")
    first=shop(web,"查君如一日询盘")
    body(first)
    provider.reply(fn(batch.NAME,source="previous",export="未授权文件"))
    provider.reply("这个会话还没有表格。")
    other=shop(web,"之前的数据导出一下")
    assert other["thread_id"]!=first["thread_id"]
    assert not other["sources"] and not web.c.get("/api/work/files").json()["items"]


def test_bulk_limits_only_apply_to_internal_table_job(monkeypatch):
    calls=[]
    monkeypatch.setattr(cloud,"mode",lambda:"server")
    monkeypatch.setattr(cloud,"server",lambda payload,action:calls.append(len(payload)) or {"ok":True,"stdout":"[]"})
    job=dict(action="python",data=["数据"*40000],code="print('[]')")
    with pytest.raises(Rule):cloud.request(job)
    cloud.request(job|dict(entry="tables"))
    assert len(calls)==1 and calls[0]>196608
