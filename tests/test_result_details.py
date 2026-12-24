"""End-to-end regression for the saved report viewer with synthetic accounts."""
from datetime import date
from io import BytesIO

import pytest
from openpyxl import load_workbook

from backend import chat, cloud, inquiry_overlap, shop_batch, table_details
from test_agent import provider, fn
from test_inquiry_overlap import readonly_report
from test_commerce import platform
from test_shop_agent import shop
from test_store_analytics import allow3, STORES

URL="chat/1688/table"


def buyers(web,monkeypatch,provider):
    allow3(web)
    def sample(turn,store,link,stamp):
        keys={f"Demo_{i:03}" for i in range(51 if store!=STORES[2] else 5)}
        keys.add("only"+store)
        return inquiry_overlap.Sample(store,stamp,keys,set(),True,stamp!="2026-11-05")
    monkeypatch.setattr(inquiry_overlap,"read_day",sample)
    result=readonly_report(web,provider,monkeypatch,"2026年11月三个店询盘重复率，要重复详情，制作一个excel")
    assert result["type"]=="done",result["events"][-1]
    return result


def test_all_repeated_buyers_saved_in_history_search_and_export(web,platform,provider,monkeypatch):
    reply=buyers(web,monkeypatch,provider)
    before=len(platform.calls)
    details=reply["details"]
    assert details["count"]==51 and details["title"]=="跨店买家"
    args=dict(turn=details["turn"],index=details["index"])
    history=web.c.get("/api/chat/1688/history").json()["threads"][0]["messages"][0]
    assert history["details"]==details and "Demo_050" not in str(history)
    full=web.post(URL,args)
    assert full["total"]==len(full["rows"])==51 and full["incomplete"]==3
    assert len(full["columns"])==13
    assert full["rows"][0][-5:-1]==["2026-11-01","2026-11-30","是",30]
    assert full["rows"][-1][-3:-1]==["否",30]
    assert len({row[0] for row in full["rows"]})==51
    assert web.post(URL,args|dict(search="demo_050"))["rows"]==[full["rows"][-1]]
    daily=web.post(URL,args|dict(index=5,page=1))
    assert daily["offset"]==60 and len(daily["rows"])==30 and daily["total"]==90
    assert web.post(URL,args|dict(index=5,search="君梦"))["total"]==30
    assert web.post(URL,args|dict(search="不存在"))["total"]==0
    src=reply["sources"][0]
    book=load_workbook(BytesIO(web.c.get("/api/work/files/"+src["file_id"]).content),data_only=True)
    assert list(book["跨店买家"].iter_rows(min_row=4,values_only=True))==list(map(tuple,full["rows"]))
    # One model selection followed by the reply. Opening and searching the
    # saved result must trigger neither connector reads nor a new model call.
    assert len(platform.calls)==before and len(provider.requests)==2
    for extra in ({"index":-1},{"page":True},{"search":{}},{"page":3},{"session":reply["thread_id"]}):
        web.post(URL,args|extra,422)
    web.use("P01")
    web.post(URL,args,404)
    web.use("U0")
    web.post("chat/1688/delete",dict(id=reply["thread_id"]))
    web.post(URL,args,404)


def test_model_can_page_independently_of_saved_table_and_workbook(web,platform,provider,monkeypatch):
    first=buyers(web,monkeypatch,provider)
    count=len(platform.calls)
    provider.reply(fn(shop_batch.NAME,source="previous",tables=["跨店买家"],limit=30))
    provider.reply(fn(shop_batch.NAME,source="current",tables=["跨店买家"],offset=30,limit=30))
    provider.reply("已核对 51 位买家。")
    result=shop(web,"列出上次数据中的买家编号",thread_id=first["thread_id"])
    assert result["type"]=="done"
    start,end=[fact["data"]["tables"][0] for fact in provider.facts()]
    assert start["more"] and start["next_offset"]==30 and len(start["rows"])==30
    assert not end["more"] and end["offset"]==30 and len(end["rows"])==21
    assert len(platform.calls)==count
    assert result["details"]["count"]==51


def test_script_error_does_not_replace_exported_sheets(web,platform,provider,monkeypatch):
    first=buyers(web,monkeypatch,provider)
    provider.reply(fn(shop_batch.NAME,source="previous",export="重复详情"))
    provider.reply(fn(shop_batch.NAME,source="current",tables=["跨店买家"],code="invalid table"))
    provider.reply("已生成报表。")
    monkeypatch.setattr(cloud,"request",lambda job:dict(stdout='{"title":"表","columns":["序号","名称"],"rows":[[1]]}'))
    result=shop(web,"重新导出核对表",thread_id=first["thread_id"])
    assert result["type"]=="done" and len(result["sources"])==1
    assert "第 1 行" in str(provider.facts()[-1])
    data=web.post(URL,dict(turn=result["details"]["turn"],index=3))
    assert len(data["tables"])==7 and data["total"]==51


def test_old_table_titles_and_large_preview_cursor():
    table=dict(title="重复买家明细",columns=["旺旺账号","询盘店数"],rows=[[f"id{i}",2] for i in range(251)])
    assert table_details.public("turn","",[dict(title="总表",rows=[]),table],[],1)["details"]["index"]==1
    one,=shop_batch.preview([table],0,100)
    two,=shop_batch.preview([table],one["next_offset"],100)
    last,=shop_batch.preview([table],two["next_offset"],100)
    assert one["rows"]+two["rows"]+last["rows"]==table["rows"]
    assert not last["more"]


def test_chat_only_incomplete_text_and_crm_are_unioned(web,platform,provider,monkeypatch):
    from backend import merchant_inquiries as mi
    allow3(web)
    def page(link,args):
        shop_num=link["key"][-1]
        names={"1":["chatOnly","Both","headerOnly"],"2":["chatOnly","headerOnly"],"3":["other"]}[shop_num]
        rows=[]
        for i,k in enumerate(names):
            msg="2026-11-03 10:11:12 买家：询价"
            rows.append(dict(idx=str(i+1),dialogueOffset=0,dialogueComplete=k!="headerOnly",
                             inquiry_data=repr({"日期":"2026-11-03","买家名":k,"对话":msg})))
        return dict(total=len(rows),hasMore=False,returnedCount=len(rows),inquiries=rows)
    def crm(link,stamp):
        values={"1":["Both","crmOnly"],"2":[],"3":["crmOnly"]}[link["key"][-1]]
        return {n:("10:11:12",stamp) for n in values},True
    monkeypatch.setattr(mi,"batch_data",page)
    monkeypatch.setattr(mi,"customers",crm)
    reply=readonly_report(web,provider,monkeypatch,"2026-11-03 三店询盘重复率，导出 Excel",start="2026-11-03",end="2026-11-03")
    info=reply["details"]
    tab=web.post(URL,dict(turn=info["turn"],index=info["index"]))
    assert {r[0] for r in tab["rows"]}=={"chatOnly","headerOnly","crmOnly"}
    assert tab["incomplete"]==2
    assert "仅对话" in next(r[-1] for r in tab["rows"] if r[0]=="headerOnly")
    all_buyers=web.post(URL,dict(turn=info["turn"],index=4))
    assert all_buyers["total"]==5
    assert "对话和 CRM" in next(r[-1] for r in all_buyers["rows"] if r[0]=="Both")
    chats,ok=mi.conversations({"key":"s1"},"2026-11-03")
    assert not ok and "headerOnly" not in dict(chats) and "headerOnly" in mi.observed(chats)


@pytest.mark.parametrize("custom",[False,True])
def test_business_workbook_pages_and_followup_without_attachment(web,provider,custom):
    from test_agent import ask
    from test_agent_space import AGENT,save
    opts=dict(profile=save(web,AGENT)["id"]) if custom else {}
    provider.reply(fn("create_workbook",title="仓库盘点",columns=["物料","库存"],rows=[[f"货号{i}",i] for i in range(122)]))
    provider.reply("已生成文件。")
    msg=ask(web,"制作库存盘点工作簿",**opts)
    ref=msg["details"]
    url="chat/table"+("?profile="+opts["profile"] if custom else "")
    args=dict(turn=ref["turn"],book=0,index=0)
    first=web.post(url,args)
    assert first["columns"]==["物料","库存"] and first["total"]==122
    assert web.post(url,args|dict(page=2))["rows"]==[["货号120",120],["货号121",121]]
    assert web.post(url,args|dict(search="货号115"))["rows"]==[["货号115",115]]
    web.post("chat/1688/table",args,404)
    if custom:web.post("chat/table",args,404)
    provider.reply(fn("read_saved_table",sheet=1,search="货号119"))
    provider.reply("119。")
    ask(web,"上张表中货号119的库存是多少",thread_id=msg["thread_id"],**opts)
    assert provider.facts()[0]["data"]["rows"]==[["货号119",119]]
    provider.reply("你好。")
    ask(web,"新问题",**opts)
    assert "read_saved_table" not in provider.tools()


def test_generic_batch_no_sheet_name_assumptions(web,platform,provider):
    allow3(web)
    provider.reply(fn(shop_batch.NAME,queries=[
        dict(tool="shop_1688_channel_traffic",stores=["君如","君梦"],start="2026-12-18",end="2026-12-20"),
        dict(tool="shop_1688_ad_plans",stores=["君如"],start="2026-12-15",end="2026-12-20")]))
    provider.reply("已读取两种报表。")
    result=shop(web,"对照报表")
    details=result["details"]
    before=len(platform.calls)
    for i in (0,1):
        page=web.post(URL,dict(turn=details["turn"],index=i))
        assert len(page["tables"])==2 and page["total"]==page["tables"][i]["count"]>0
    assert len(platform.calls)==before
