"""Private synthetic fixtures exercise browser, agent and export with zero HTTP to providers."""
import json
from io import BytesIO
from datetime import date,timedelta
import pytest
from openpyxl import load_workbook
from agent import merchant
from agent.provider_aliases import schema
from backend import store_analytics as stats,commerce,merchant_tools,agent_flow
from backend.core import Rule
from test_commerce import platform,login,share,screen
from test_identity import agent
from test_worktools import issued
from test_agent import ask,fn,provider

STORES=("1688君如","1688君梦","1688智洁")
D=dict(start="2026-12-19",end="2026-12-19")
def allow3(web):
    login(web)
    for n in STORES:share(web,n)
    return issued(web,"shop","accio")

def test_readonly_three_shops_and_weighted_totals(web,platform):
    tok=allow3(web)
    report=agent(web,tok,"shop_1688_ad_compare",**D)
    assert [r[0] for r in report["rows"]]==list(reversed(STORES))
    assert {k['label']:k['value'] for k in report["summary"]}=={
        "消耗":572.7,"展现":6000,"点击":240,"询盘":21,"询盘成本":27.27,"点击率":.04}
    assert report["rows"][-1][1]==95.45 and report["rows"][0][1]==286.35
    assert {v["shop"] for v in platform.calls}=={"sample-shop-1","sample-shop-2","sample-shop-3"}
    assert all(v["args"]==dict(dataSource="AD",apiPath="/ad/customer",params={"startDate":"20261219","endDate":"20261219"}) for v in platform.calls)
    assert "sensitive" not in str(report) and "138000" not in str(report)
    assert not any("authorization" in x for x in report["columns"])
    traffic=agent(web,tok,"shop_1688_source_compare")
    assert traffic["total"]==3 and {r[2] for r in traffic["rows"]}=={300,600,900}
    matrix=agent(web,tok,"shop_1688_ad_matrix",**D)
    assert matrix["total"]==6 and {r[0] for r in matrix["rows"][:3]}==set(STORES)
    assert matrix["summary"]==report["summary"] and matrix["rows"][0][4]==80.14
    channel=agent(web,tok,"shop_1688_channel_compare",date=D["end"])
    assert channel["total"]==3 and {r[1] for r in channel["rows"]}=={11}
    custom=agent(web,tok,"shop_1688_ad_compare",stores=["智洁","君梦"],**D)
    assert len(custom["rows"])==2
    agent(web,tok,"shop_1688_ad_compare",422,stores=["君如",STORES[0]])
    agent(web,tok,"shop_1688_ad_compare",422,stores=["1688君如联营"])
    agent(web,issued(web),"shop_1688_ad_compare",403)

def test_plan_filters_budget_variants_and_nulls(web,platform):
    token=allow3(web)
    def read(name,**args):return agent(web,token,"shop_1688_"+name,store="君梦",**D,**args)
    plans=read("ad_plans",limit=1)
    assert plans["more"] and plans["total"]==3 and len(plans["rows"])==1
    next_row=read("ad_plans",offset=1,limit=1)
    assert next_row["rows"][0][0]==plans["rows"][0][0] and next_row["rows"][0][3]!=plans["rows"][0][3]
    assert next_row["summary"]==plans["summary"]
    original=read("ad_records",plan="消防水箱 · 精准推广")
    assert original["total"]==2 and original['rows'][0][0]=="2026-12-19"
    assert read("ad_solutions")["total"]==1
    assert read("ad_plans",plan="不存在")["total"]==0
    filtered=read("ad_waste")
    assert filtered["total"]==1 and filtered["rows"][0][filtered["columns"].index("询盘成本")] is None
    assert read("ad_waste",min_spend=35)["total"]==0
    assert read("ad_keywords",keyword="保温")["total"]==1
    assert read("ad_regions")["rows"][0][4]=="江苏"
    assert read("ad_audience",campaign_id="123456789012345678",tag="tag_newbyr")["total"]==1
    assert platform.calls[-1]["args"]["params"]["campaign_id"]=="123456789012345678"
    assert stats.ratio(0,0) is None and stats.ratio(1,None) is None
    assert stats.ad_metrics([{"消耗":2},{"消耗":4,"询盘数":2}])["cpl"] is None

def test_details_are_snapshot_paged_and_exported_as_text(web,platform):
    login(web)
    report=web.post("commerce/analytics",dict(action="ad_items",args=dict(store="1688君如",**D)))
    assert report["total"]==31 and report["more"] and len(report["rows"])==25
    handle=report["snapshot"]
    more=web.post("commerce/analytics",dict(snapshot=handle,offset=25))
    assert len(more["rows"])==6 and not more["more"] and len(platform.calls)==1
    assert more["rows"][0][0]=="123456789012345703"
    resp=web.c.post("/api/commerce/analytics/export",json=dict(snapshot=handle)).raise_for_status()
    doc=load_workbook(BytesIO(resp.content))
    assert doc.sheetnames==["推广商品","取数说明"] and doc.active.max_row==34
    assert doc.active["B4"].value=="123456789012345678" and doc.active["B4"].data_type=="s"
    assert all(cell.data_type!="f" for sheet in doc for row in sheet for cell in row)
    assert len(platform.calls)==1
    web.post("commerce/analytics",dict(snapshot=handle,action="ad_items"),422)
    web.post("commerce/analytics/export",dict(snapshot=handle+"bad"),409)
    web.post("commerce/manage",dict(store=STORES[0],decision="release",version=screen(web)["version"]))
    web.post("commerce/analytics/export",dict(snapshot=handle),403)
    web.post("commerce/analytics",dict(snapshot=handle),403)

def test_no_replay_of_query_into_another_user_session(web,platform):
    login(web);share(web)
    report=web.post("commerce/analytics",dict(action="ad_compare",args=D))
    assert report['total']==3
    export=web.c.post("/api/commerce/analytics/export",json={"snapshot":report["snapshot"]}).raise_for_status()
    sheet=load_workbook(BytesIO(export.content)).active
    assert len(sheet._charts)==1 and sheet._charts[0].series[0].val.numRef.f.endswith("!$B$4:$B$6")
    web.use("P01")
    web.post("commerce/analytics",dict(snapshot=report["snapshot"]),403)
    web.post("commerce/analytics/export",dict(snapshot=report["snapshot"]),403)
    allowed=web.post("commerce/analytics",dict(action="ad_compare",args=D))
    assert allowed["total"]==1 and allowed["rows"][0][0]==STORES[0]
    web.use("F01")
    web.post("commerce/analytics",dict(action="ad_compare",args={}),403)

def test_day_bounds_and_partial_failure_does_not_become_zero(web,platform,monkeypatch):
    token=allow3(web)
    for d in ({"start":"2026-12-01"},{"start":"2026-09-09","end":"2026-10-10"},{"end":"2026-12-02","start":"2026-12-03"},{"apiPath":"/ad/item"}):
        agent(web,token,"shop_1688_ad_plans",422,store=STORES[2],**d)
    assert not platform.calls
    original=platform.dispatch
    def failone(op,**p):
        if op=="call" and p["shop"]=="sample-shop-2" and p["name"]==merchant.ADAPTER:
            return {"success":True,"errorMsg":"敏感信息不可见"}
        return original(op,**p)
    monkeypatch.setattr(commerce,"rpc",failone)
    all_=agent(web,token,"shop_1688_ad_compare",**D)
    assert all_["rows"][-1][0]==STORES[1] and all_["rows"][-1][1] is None and not all_["summary"]
    assert "敏感" not in str(all_)
    agent(web,token,"shop_1688_ad_plans",409,store=STORES[1],**D)
    with pytest.raises(Rule):stats.ad_read({"generation":"x","key":"sample-shop-2"},"ad_plans",{},date.today(),date.today())

def test_traffic_dates_and_direct_alias(web,platform):
    token=allow3(web)
    result=agent(web,token,"shop_1688_traffic_trend",store=STORES[1],date="2026-12-20",days=7)
    assert result["total"]==7 and result["rows"][0][0]=="2026-12-14" and result["rows"][-1][0]=="2026-12-20"
    result=agent(web,token,"read_accio_tool",store=STORES[2],name="get_traffic_structure",arguments_json='{"days":30,"channel":"推荐"}')
    assert json.loads(result["report_json"])["rows"]==[["首页推荐","市场",200,.4]]
    assert platform.calls[-1]["shop"]=="sample-shop-3" and platform.calls[-1]["args"]["date_type"]=="RECENT_30"
    assert "days" in schema("read","get_traffic_structure")["properties"]
    agent(web,token,"read_accio_tool",422,store=STORES[2],name="get_traffic_structure",arguments_json='{"url":"https://example.invalid/"}')
    agent(web,token,"read_accio_tool",403,store=STORES[2],name="1688_query_shop_data",arguments_json='{}')

def test_chat_uses_real_rows_and_keeps_store_and_window(web,platform,provider):
    allow3(web)
    provider.reply(fn("shop_1688_ad_plans",store=STORES[1],**D))
    provider.reply("君梦的计划如下。\n\n","|计划|消耗|\n|---|---|\n|消防水箱 · 精准推广|120.24|")
    out=ask(web,"君梦12月19日的投放计划")
    d=provider.facts()[0]["data"]
    assert d["store"]==STORES[1] and d["total"]==3 and "report_json" not in d
    assert "预算档位" in d["columns"] and "sensitive" not in str(d)
    assert "默认两三句话" not in agent_flow.SYSTEM and "Markdown 表格" in agent_flow.SYSTEM
    assert any(s.get("route")=="stores" for s in out["sources"])
    provider.reply(fn("shop_1688_ad_items",plan="消防水箱 · 精准推广"))
    provider.reply("这里是商品明细。")
    ask(web,"这个计划投了哪些商品？",thread_id=out["thread_id"])
    assert provider.facts()[0]["data"]["window"]=="2026-12-19"
    assert platform.calls[-1]["shop"]=="sample-shop-2"
    assert "apiPath" not in str(provider.facts())
