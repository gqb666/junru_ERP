"""Only synthetic buyer conversations. Real SDK, MCP, SSE, grants and export."""
import json
from io import BytesIO
import pytest
from openpyxl import load_workbook
from backend import merchant_inquiries as mi,commerce,db,playbooks,web_tools
from backend.models import uid,User
from backend.core import Rule
from test_commerce import platform
from test_identity import agent
from test_store_analytics import allow3,STORES
from test_agent import provider,fn,post as business
from test_permissions import apply
from test_skill_grants import grant

DAY="2026-12-20"
COMPARE="shop_1688_inquiry_compare"
DETAIL="shop_1688_inquiry_details"
BUYER="云海采购01"
SRC="/api/chat/1688/"
STORE="commerce/analytics"

def shop(web,text="查询一下2026.12.20的询盘人数",status=200,**args):
    model=web.state()["model"]
    req=dict(text=text,month="2026-12",key=uid(),thread_id="",skill="",policy=[
        model["id"],model["version"],model.get("provider_version",0)])
    r=web.c.post(SRC+"stream",json=req|args)
    assert r.status_code==status,r.text[:300]
    if status!=200:return r.json()
    events=[json.loads(x[5:]) for x in r.text.splitlines() if x.startswith("data:")]
    assert events
    return events[-1]|dict(events=events)

def safe(data):
    for private in ("private_buyer_","云海采购","青禾工程采购","LOGINID_","private_staff","13800000000","请问有现货","lastInquiryTime","buyerNick","sample-shop-"):
        assert private not in str(data),private

@pytest.fixture
def installed(tmp_path,monkeypatch):
    first="1688-daily-new-inquiry-customers"
    def record(name,category):
        return dict(id=name,title="询盘核对",summary="统计平台询盘",category=category,guide="先核对日期。",
                    tools=["list_inquiries","sales_summary","shop_1688_inquiry_compare"],manual="示例方法说明",mode="mapped",references=[])
    docs={k:record(k,v) for k,v in [(first,"1688"),("dashboard","分析报表"),("jr_named","1688")]}
    monkeypatch.setattr(playbooks,"index",lambda:docs)
    return first

def test_super_admin_keeps_all_modules_and_the_new_agent(web,platform,provider):
    from backend import ai_access
    from agent.toolkit import TOOLS
    with db.Session.begin() as s:
        admin=s.get(User,"U0")
        admin.username="admin"
        admin.name="本机管理员"
    web.use("U0")
    data=web.state()
    assert data["identity"]["username"]=="admin"
    assert data["identity"]["name"]==data["roles"]["owner"]=="超级管理员"
    assert len(data["access"])==15 and set(data["access"].values())=={"edit"}
    assert set(data["permissions"]["manageable"])==set(data["roles"])
    assert set(data["assistant_policy"]["manageable"])==set(data["roles"])
    assert ai_access.BASE_KEYS<=set(data["assistant_rights"])
    assert {t["id"] for t in data["mcp_catalog"]}==set(TOOLS)
    assert {"admin","agent","order","approve","inquiry","inquiry_review","draft","verify_contracts","receipt"}<=set(data["rights"])
    assert "shop_chat" not in data["assistant_policy"]["limits"]["owner"]
    assert not data["assistant_policy"]["roles"]["admin"]["shop_chat"]
    assert all(i["usable"] for i in data["skills"] if i["status"]=="已发布")
    assert web.c.get("/api/commerce/state").json()["can_review"]
    allow3(web)
    provider.reply(fn(COMPARE,date=DAY))
    provider.reply("各店已核对。")
    assert shop(web)["type"]=="done"
    assert len(web.c.get(SRC+"history").json()["threads"])==1
    assert not web.c.get("/api/chat/history").json()["threads"]


def test_shop_agent_can_dispatch_native_web_search(web,platform,provider,monkeypatch):
    allow3(web)
    monkeypatch.setattr(web_tools,"search",lambda query,count=8,freshness="":dict(query=query,results=[dict(title="公开页面",url="https://example.com",snippet="摘要",source="test",published_at="")],source="test"))
    provider.reply(fn("web_search",query="1688 官方规则",count=1))
    provider.reply("联网检索已返回公开页面。")
    result=shop(web,"检查你的联网能力")
    assert result["type"]=="done" and "web_search" in provider.tools(0)
    web.use("P01")
    assert not web.c.get(SRC+"history").json()["threads"]
    assert "admin" not in web.state()["rights"]

def test_role_is_not_derived_from_display_or_login_name(web,provider):
    with db.Session.begin() as s:
        s.get(User,"U0").username="primary"
        s.add(User(id="ADM",name="超级管理员",username="admin",role="admin",department_id="management",team="技术组"))
    web.use("ADM")
    data=web.state()
    assert data["roles"][data["identity"]["role"]]=="系统管理员"
    assert set(data["access"].values())=={"hidden"}
    assert "shop_chat" not in data["assistant_rights"]
    assert "owner" not in data["permissions"]["manageable"]
    assert web.c.get(SRC+"history").status_code==403
    assert web.c.get(SRC+"skills").status_code==403
    assert not web.c.get("/api/commerce/state").json()["can_review"]
    shop(web,status=403)

def test_role_whitelist_even_with_direct_calls_and_individual_override(web,provider,installed):
    with db.Session.begin() as s:
        s.add(User(id="ADM",name="管理员测试",username="test-super",role="admin",department_id="management",team="管理"))
    for user in ("S01","L01","F01","ADM","U0","P01","B01"):
        if user=="U0":web.launch()
        else:web.use(user)
        ok=user in ("U0","P01","B01")
        snapshot=web.state()
        assert ("shop_chat" in snapshot["assistant_rights"])==ok
        assert ("shop_chat_scope" in snapshot)==ok
        for route in ("history","skills"):
            assert web.c.get(SRC+route).status_code==(200 if ok else 403)
        if ok:
            entries=web.c.get(SRC+"skills").json()["items"]
            assert [i["id"] for i in entries]==[installed]
            assert COMPARE in entries[0]["tools"] and "list_inquiries" not in entries[0]["tools"]
            for key in ("guide:dashboard","guide:jr_named","monthly","inquiry","test:monthly"):
                shop(web,skill=key,status=403)
        else:
            shop(web,status=403)
            assert web.c.post(SRC+"delete",json={"id":"sample"}).status_code==403
            web.post("work/export",dict(module="agent1688",month="2026-12",thread_id="sample"),403)
    web.launch()
    spec=web.state()["assistant_policy"]
    web.cmd("assistant_policy",expect=403,version=spec["version"],roles={},users={"S01":{"shop_chat":True}})
    with db.write() as (s,ws):
        old=ws.options.get("assistants",{})
        ws.options={**ws.options,"assistants":{**old,"users":{"S01":{"shop_chat":True,"shop":True}}}}
    web.use("S01")
    assert "shop_chat" not in web.state()["assistant_rights"] and not provider.requests

def test_separate_threads_mcp_model_permissions_and_followup(web,platform,provider,installed):
    allow3(web)
    web.use("P01")
    provider.reply("这是内部会话。")
    e=business(web,"内部台账的问题")
    regular=e[-1]["thread_id"]
    shop(web,status=404,thread_id=regular)
    provider.reply(fn(COMPARE,date=DAY))
    provider.reply("店内去重合计 **13 个账号**，平台询盘数为 15。")
    r=shop(web)
    assert r["type"]=="done",r
    assert r["sources"][0]["tab"]=="inquiry:2026-12-20:"
    thread=r["thread_id"]
    scope=provider.tools(-2)
    assert {COMPARE,DETAIL,"search_skills","load_skill","create_workbook"}<=scope
    assert not {"inquiry_summary","list_inquiries","sales_summary","run_python","read_file","request_accio_action"}&scope
    assert "内部台账的问题" not in str(provider.requests[-2:])
    sheet=next(i["function"] for i in provider.requests[-2]["tools"] if i["function"]["name"]=="create_workbook")
    assert "dataset" not in sheet["parameters"]["properties"]
    first=provider.facts()[0]["data"]
    assert [v[:3] for v in first["rows"]]==[[STORES[0],5,6],[STORES[1],5,5],[STORES[2],3,4]]
    assert [s["value"] for s in first["summary"]]==[13,15]
    provider.reply(fn(DETAIL,store="君如"))
    provider.reply("找到 5 位买家。")
    reply=shop(web,"1688君如的询盘详情",thread_id=thread)
    assert reply["type"]=="done" and reply["sources"][0]["tab"]=="inquiry:"+DAY+":1688君如"
    data=provider.facts()[0]["data"]
    assert data["total"]==5 and data["window"]==DAY and data["rows"][0][1:5]==["08:15:08","08:15:09",2,1]
    assert data["columns"][0]=="旺旺账号" and data["rows"][0][0]==BUYER
    assert "LOGINID_" not in str(data) and "Accio" not in str(data)
    assert "13800000000" not in str(provider.requests)
    safe([r,reply])
    h=web.c.get(SRC+"history").json()["threads"]
    assert len(h)==1 and len(h[0]["messages"])==2 and h[0]["id"]==thread
    safe(h)
    assert [i["id"] for i in web.c.get("/api/chat/history").json()["threads"]]==[regular]
    business(web,status=404,thread_id=thread)
    web.post("chat/delete",dict(id=thread),404)
    web.post("chat/1688/delete",dict(id=regular),404)
    book=web.c.post("/api/work/export",json=dict(module="agent1688",month="2026-12",thread_id=thread)).raise_for_status()
    cells=str(list(load_workbook(BytesIO(book.content)).active.values))
    assert '找到 5 位买家' in cells and '内部台账的问题' not in cells
    web.use("B01")
    assert web.c.get(SRC+"history").json()["threads"]==[]
    shop(web,status=404,thread_id=thread)
    web.use("P01")
    web.post("chat/1688/delete",dict(id=thread))
    assert web.c.get(SRC+"history").json()["threads"]==[]

def test_hidden_erp_actions_and_controls(web,platform,provider,installed):
    allow3(web)
    web.use("B01")
    for name,params in (("inquiry_summary",{}),("create_workbook",{"dataset":"daily"}),("load_skill",{"id":"jr_named"})):
        provider.reply(fn(name,**params))
        r=shop(web,"测试权限")
        assert r["type"]=="error" and not platform.calls,r
    provider.reply(fn("search_skills",query="询盘"))
    provider.reply("仅有平台技能。")
    assert shop(web)["type"]=="done"
    assert [i["id"] for i in provider.facts()[0]["data"]["items"]]==[installed]
    provider.reply(fn(DETAIL,store="君梦",date=DAY))
    provider.reply("已核对。")
    assert shop(web,skill="guide:"+installed)["type"]=="done"
    assert BUYER in str(provider.requests) and "请问有现货" not in str(provider.requests)
    web.launch()
    apply(web,"manager",inquiries="hidden")
    web.use("B01")
    assert "shop_chat" in web.state()["assistant_rights"]
    provider.reply("当前没有查询询盘权限。")
    shop(web)
    assert {COMPARE,DETAIL}.isdisjoint(provider.tools())
    web.post(STORE,dict(action="inquiry_compare",args=dict(date=DAY)),403)
    web.launch()
    grant(web,users={"B01":{"shop_chat":False}})
    web.use("B01")
    assert "shop_chat" not in web.state()["assistant_rights"]
    assert web.c.get(SRC+"history").status_code==403


@pytest.mark.parametrize("actor,tool",[("P01","draw_chart"),("B01","create_workbook"),("U0","draw_chart")])
def test_shop_ad_file_after_two_queries(web,platform,provider,actor,tool):
    allow3(web)
    web.use(actor)
    period=dict(stores=["君如"],start="2026-12-08",end="2026-12-14")
    provider.reply(fn("shop_1688_ad_compare",**period),fn("shop_1688_ad_matrix",**period))
    columns=["广告工具","消耗","点击次数","点击成本","询盘量","询盘转化率","询盘成本"]
    rows=[["消防水箱 · 精准推广",80.14,30,2.67,4,0.13333333,20.04],["保温工程 · 场景推广",15.31,10,1.53,0,0,None]]
    axes=dict(kind="bar",x="广告工具",y="消耗") if tool=="draw_chart" else {}
    provider.reply(fn(tool,title="君如广告工具",columns=columns,rows=rows,**axes))
    provider.reply("文件已生成。")
    result=shop(web,"查询君如店铺 2026 年 12.8-12.14 的广告工具，绘图和制作 Excel。")
    assert result["type"]=="done",result
    assert [s["tool"] for s in result["steps"] if s.get("tool")]==["shop_1688_ad_compare","shop_1688_ad_matrix",tool]
    # Both views are real tool calls but aggregate the same verified rows.
    assert [c["args"]["apiPath"] for c in platform.calls]==["/ad/customer"]
    definitions={i["function"]["name"]:i["function"]["parameters"] for i in provider.requests[0]["tools"]}
    expected={"columns","rows","title","progress",*axes}
    if tool=="create_workbook":
        # The template skill may instead supply independent worksheets.
        expected.update({"layout","worksheets"})
        assert definitions[tool]["required"]==[]
        assert definitions[tool]["properties"]["worksheets"]["items"]["required"]==["name","cells"]
    else:assert definitions[tool]["required"]==["columns","rows"]
    assert set(definitions[tool]["properties"])==expected
    assert provider.facts()[-1]["data"]["created"]
    file,=[s for s in result["sources"] if s.get("file_id")]
    assert file["file_id"] not in str(provider.requests)
    assert file in web.c.get(SRC+"history").json()["threads"][0]["messages"][0]["sources"]
    url="/api/work/files/"+file["file_id"]
    sheet=load_workbook(BytesIO(web.c.get(url).raise_for_status().content)).active
    assert "2026-12-08 至 2026-12-14" in sheet["A2"].value and "模拟数据" not in sheet["A2"].value
    assert list(sheet.values)[2:]==[tuple(columns),*map(tuple,rows)]
    assert sheet["F4"].number_format=="0.00%" and sheet["B4"].number_format.startswith("#,##0.00")
    assert len(sheet._charts)==int(tool=="draw_chart")
    if axes:
        chart=web.c.get(url+"/preview").raise_for_status().json()["chart"]
        assert chart["format"]=="¥" and [p["value"] for p in chart["points"]]==[80.14,15.31]
    web.use("B01" if actor!="B01" else "P01")
    for suffix in ("","/preview"):assert web.c.get(url+suffix).status_code==404


def test_shop_custom_output_does_not_inherit_filters_or_widen_erp_access(web,platform,provider):
    from backend import shop_agent
    from backend.agent_context import ConversationScope
    from agent.toolkit import TOOLS
    allow3(web)
    state=ConversationScope("按之前的结果做图","2026-12",{"calls":[["shop_1688_ad_plans",{"store":"君如"}]]})
    table=dict(title="推广",columns=["计划","消耗"],rows=[["模拟",20]])
    for tool in shop_agent.SHEETS:
        assert state.resolve(tool,table,None,catalog=shop_agent.CATALOG)==table
        assert "store" not in state.resolve(tool,table,None)
        assert "dataset" in TOOLS[tool]["inputSchema"]["properties"]
        for forbidden in ({"month":"2026-12"},{"store":"君如"},{"dataset":"daily"},{"customer_id":"other"}):
            provider.reply(fn(tool,**table,**forbidden))
            assert shop(web,"生成表格")["type"]=="error"
    assert not web.c.get("/api/work/files").json()["items"]
    grant(web,users={"P01":{"files":False}})
    web.use("P01")
    provider.reply(fn("draw_chart",**table))
    assert shop(web,"绘图")["type"]=="error"
    assert not shop_agent.SHEETS&provider.tools()


def test_three_store_diagnostic_can_continue_after_four_queries(web,platform,provider):
    allow3(web)
    ads=dict(start="2026-12-14",end=DAY)
    first=fn("shop_1688_ad_compare",**ads)
    provider.reply(first,fn("shop_1688_ad_matrix",**ads),fn("shop_1688_source_compare",days=7),fn(COMPARE,date=DAY))
    # A reused result alongside six new calls must not end the diagnostic.
    provider.reply(first,*(fn("shop_1688_"+action,store=store,**ads)
                         for action in ("ad_plans","ad_items") for store in STORES))
    provider.reply(*(fn("shop_1688_ad_keywords",store=store,**ads) for store in STORES))
    provider.reply("已比较三店的推广计划和引流词。")
    result=shop(web,"帮我诊断三家店铺，下一步怎么提高询盘量")
    assert result["type"]=="done",result
    calls=[s for s in result["steps"] if s.get("tool")]
    assert len(calls)==13 and all(s["status"]=="done" for s in calls)
    assert len(result["sources"])==13 and len(provider.facts())==13
    assert "查询范围过大" not in str(result)


@pytest.mark.parametrize("split",[0,4])
def test_shop_executes_sixty_and_summarizes_without_losing_results(web,platform,provider,split):
    from datetime import date,timedelta
    allow3(web)
    calls=[]
    for i in range(61):
        stamp=str(date.fromisoformat(DAY)-timedelta(days=i))
        calls.append(fn("shop_1688_ad_compare",stores=["君如"],start=stamp,end=stamp))
    if split:provider.reply(*calls[:split])
    provider.reply(*calls[split:])
    provider.reply("已核对可用记录。")
    result=shop(web,"君如店逐日投放")
    assert result["type"]=="done",result
    assert not provider.tools() and len(platform.calls)==60
    assert len(result["sources"])==len([s for s in result["steps"] if s.get("tool")])==60
    saved=web.c.get(SRC+"history").json()["threads"][0]["messages"][0]
    assert saved["steps"]==result["steps"] and "部分请求尚未执行" in saved["answer"]
    stamps=[date.fromisoformat(DAY)-timedelta(days=i) for i in range(60)]
    assert sorted(call["args"]["params"]["startDate"] for call in platform.calls)==sorted(d.strftime("%Y%m%d") for d in stamps)
    assert [step["summary"].split(" · ")[1] for step in saved["steps"] if step.get("tool")]==[str(d) for d in stamps]


def test_authorized_snapshot_originals_and_external_aliases(web,platform):
    token=allow3(web)
    response=agent(web,token,DETAIL,date=DAY,store="君如")
    safe(response)
    assert response["total"]==5 and response["rows"][0][5]=="1234567"
    r=web.post(STORE,dict(action="inquiry_details",args=dict(date=DAY,store=STORES[0]),limit=2))
    assert r["more"] and r["total"]==5
    page=web.post(STORE,dict(snapshot=r["snapshot"],offset=2))
    assert r["columns"][0]=="旺旺账号" and r["rows"][0][0]==BUYER
    assert page["rows"][0][0]=="青禾工程采购"
    assert "13800000000" not in str([page,r])
    endpoint=STORE+"/conversation"
    args=dict(snapshot=r["snapshot"],buyer=r["rows"][0][0])
    data=web.post(endpoint,args)
    assert len(data["messages"])==3 and "请问有现货" in str(data)
    assert data["original"] and data["complete"] and not data["truncated"]
    assert "13800000000" in str(data) and "商品标题" in data["messages"][0]["text"]
    assert data["messages"][-1]["speaker"]=="客服"
    web.post(endpoint,args|dict(buyer="买家 42"),404)
    wb=web.c.post("/api/"+STORE+"/export",json=dict(snapshot=r["snapshot"])).raise_for_status()
    sheet=load_workbook(BytesIO(wb.content)).active
    assert BUYER in str(list(sheet.values)) and "13800000000" not in str(list(sheet.values))
    assert sheet.max_row==8
    assert "旺旺账号" in str(list(sheet.values))
    assert not any(word in str(list(tab.values)) for tab in sheet.parent for word in ("LOGINID_","Accio"))
    web.use("P01")
    web.post(endpoint,args,403)
    web.launch()
    web.post(endpoint,args,403)

@pytest.mark.parametrize("user",["P01","B01","U0"])
def test_store_and_agent_keep_source_phone_and_address_text(web,platform,provider,user):
    allow3(web)
    platform.message_examples=True
    web.use(user)
    table=web.post(STORE,dict(action="inquiry_details",args=dict(date=DAY,store=STORES[0])))
    assert table["columns"][0]=="旺旺账号"
    buyer=table["rows"][2][0]
    data=web.post(STORE+"/conversation",dict(snapshot=table["snapshot"],buyer=buyer))
    assert data["original"] and data["complete"] and not data["truncated"]
    messages=data["messages"]
    assert len(messages)==14
    assert [(m["actor"],m["text"]) for m in messages if m["time"] in ("10:15:09","10:15:18","10:15:21")]==[
        ("买家","请问有现货吗？电话 13800000000"),("店铺","地址在哪里呢"),("店铺","139****0123")]
    assert "[已隐藏]" not in str(messages)
    provider.reply(fn(DETAIL,date=DAY,store="君如",view="messages",buyer_id=buyer,limit=20))
    provider.reply("已核对。")
    assert shop(web,"请核对该买家的聊天原文")["type"]=="done"
    tool=next(x["function"] for x in provider.requests[0]["tools"] if x["function"]["name"]==DETAIL)
    assert tool["parameters"]["properties"]["limit"]["maximum"]==50
    page=provider.facts()[0]["data"]
    assert not page["more"] and page["shown"]==14
    rows=page["rows"]
    assert [(r[1],r[2],r[-1]) for r in rows]==[(m["time"],m["actor"],m["text"]) for m in messages]


def test_only_authorized_transcript_pages_use_the_larger_limit():
    from backend.agent_context import ConversationScope,tool_definitions
    from backend.shop_agent import CATALOG
    scope=ConversationScope("核对聊天原文","2026-12",{})
    base=dict(date=DAY,store="1688君如")
    def resolve(**args):
        return scope.resolve(DETAIL,base|args,None,catalog=CATALOG)
    assert resolve(limit=50)["limit"]==10
    assert resolve(view="messages")["limit"]==50
    assert resolve(buyer_id=BUYER,limit=60)["limit"]==50
    assert resolve(buyer_id=BUYER,limit=1)["limit"]==1
    scope.calls.append((DETAIL,resolve(buyer_id=BUYER)))
    follow=resolve(offset=10,limit=20)
    assert follow["buyer_id"]==BUYER and follow["view"]=="messages" and follow["limit"]==20
    assert scope.resolve(DETAIL,base|dict(limit=50),None)["limit"]==10
    public=tool_definitions({DETAIL})[0]["function"]["parameters"]["properties"]
    assert public["limit"]["maximum"]==10 and "view" not in public


def test_cursor_join_failures_and_no_message_execution(web,monkeypatch):
    seller={"key":"shop", "generation":"gen"}
    msg="2026-12-20 08:04:19 买家：第一条\n2026-12-20 09:10:03 店铺：收到"
    def segment(offset,body,done):
        row={"日期":"20261220","买家名":"private_buyer_a","对话":body}
        return dict(idx="1",dialogueComplete=done,dialogueOffset=offset,inquiry_data=repr(row))
    chunks=[
        dict(total=1,hasMore=True,nextCursor="as_sent",returnedCount=1,failedIdxs=[],inquiries=[segment(0,msg[:24],False)],ds="20261220"),
        dict(total=1,hasMore=False,returnedCount=1,failedIdxs=[],inquiries=[segment(24,msg[24:],True)],ds="20261220")]
    calls=[]
    def fake(op,**d):
        assert op=="call" and d["name"]==mi.BATCH and d["shop"]=="shop"
        calls.append(d["args"])
        page=chunks[int("cursor" in d["args"])]
        return dict(response=dict(success=True,data=dict(success=True,data=page)))
    monkeypatch.setattr(commerce,"rpc",fake)
    assert mi.conversations(seller,DAY)==([("private_buyer_a",msg)],True)
    assert calls==[{"ds":"20261220","pageSize":"20"},{"ds":"20261220","cursor":"as_sent"}]
    chunks[-1]["inquiries"][0]["dialogueOffset"]=7
    assert mi.conversations(seller,DAY)==([],False)
    chunks[-1]["inquiries"][0]["dialogueOffset"]=24
    chunks[-1].update(hasMore=True,nextCursor="as_sent")
    assert not mi.conversations(seller,DAY)[1]
    chunks[-1].update(hasMore=False,failedIdxs=["1"])
    assert not mi.conversations(seller,DAY)[1]
    for v in ("{'a': ['nested']}","{'a': 123, 'a': 4}",'{"a":1,"a":2}',"{'买家名': open('test')}"):
        with pytest.raises(Rule):mi.decode(v)


def test_image_access_follows_the_authorized_shop_snapshot(web,platform,monkeypatch):
    from backend import inquiry_images as images
    allow3(web)
    args=dict(action="inquiry_details",args=dict(date=DAY,store=STORES[0]))
    r=web.post(STORE,args)
    endpoint=STORE+"/conversation"
    image=endpoint+"/image"
    who=dict(snapshot=r["snapshot"],buyer=r["rows"][1][0])
    msg=web.post(endpoint,who)["messages"]
    last=msg[-1]
    assert last["image_index"]==len(msg)-1 and last["text"].startswith("https://img.alicdn.com/")
    assert all("image_index" not in m for m in msg[:-1])
    req=dict(who,index=last["image_index"])
    for index in (True,None,-1,len(msg),0):
        web.post(image,dict(req,index=index),404 if index==0 and type(index) is int else 422)
    calls=[]
    def fetch(text):
        calls.append(text)
        return {"mime":"image/png","base64":"YQ=="}
    monkeypatch.setattr(images,"load",fetch)
    web.post(image,dict(req,url=last["text"]),422)
    web.post(image,dict(req,buyer="买家 01"),404)
    assert not calls
    assert web.post(image,req)["mime"]=="image/png" and calls==[last["text"]]
    grant(web,users={"U0":{"shop_chat":False}})
    web.post(image,req,403)
    masked=web.post(STORE,args)
    member=dict(snapshot=masked["snapshot"],buyer=masked["rows"][1][0])
    assert "image_index" not in str(web.post(endpoint,member))
    web.post(image,dict(member,index=len(msg)-1),403)
    assert len(calls)==1


def test_image_transport_does_not_follow_urls_or_trust_file_extensions(monkeypatch):
    import httpx,base64
    from backend import inquiry_images as images
    good="https://img.alicdn.com/imgextra/fixture.jpg?x-test=test"
    for text in ["http://img.alicdn.com/x.jpg","https://img.alicdn.com.example.org/x.jpg",
                 "https://img.alicdn.com@invalid.test/x.png",good+"\n","商品："+good,
                 "https://img.alicdn.com/a.svg",good+"#frag","https://img.alicdn.com/x.html?a=1.jpg"]:
        assert not images.is_image(text)
        with pytest.raises(Rule):images.load(text)
    picture=b"RIFF1234WEBPsample"
    replies=[(200,"image/webp",picture),(302,"image/webp",picture),(200,"text/html",picture),
             (200,"image/webp",b"<svg>"),(200,"image/webp",picture*12)]
    called=[]
    client=httpx.Client
    def handler(request):
        called.append(str(request.url))
        assert all(h not in request.headers for h in ("authorization","cookie","referer"))
        status,mime,payload=replies.pop(0)
        return httpx.Response(status,headers={"Content-Type":mime,"Location":"https://example.invalid/"},
                              stream=httpx.ByteStream(payload))
    def mock(**kw):
        assert not kw["follow_redirects"] and not kw["trust_env"]
        return client(transport=httpx.MockTransport(handler),**kw)
    monkeypatch.setattr(images.httpx,"Client",mock)
    monkeypatch.setattr(images,"_LIMIT",64)
    data=images.load(good)
    assert data["mime"]=="image/webp" and base64.b64decode(data["base64"])==picture
    for status in (502,422,422,413):
        with pytest.raises(Rule) as err:images.load(good)
        assert err.value.status==status
    assert called==[good]*5


@pytest.mark.parametrize("member",["U0","P01","B01"])
def test_1688_only_original_inquiry_ids_and_chat_followup(web,platform,provider,member):
    allow3(web)
    if member!="U0":web.use(member)
    provider.reply(fn(DETAIL,date=DAY,store="君如"))
    provider.reply("第一个买家是 "+BUYER)
    first=shop(web,"2026.12.20 君如询盘情况")
    assert first["type"]=="done",first
    view=next(item["function"] for item in provider.requests[0]["tools"] if item["function"]["name"]==DETAIL)
    assert {"buyer_id","view"}<=set(view["parameters"]["properties"])
    assert "脱敏序号" not in str(view)
    assert BUYER==provider.facts()[0]["data"]["rows"][0][0]
    assert "请问有现货" not in str(provider.requests)
    provider.reply(fn(DETAIL,view="messages",buyer_id=BUYER))
    provider.reply("买家问了库存，留的电话是 13800000000。")
    second=shop(web,"第一位买家聊了什么？",thread_id=first["thread_id"])
    assert second["type"]=="done",second
    data=provider.facts()[0]["data"]
    assert data["action"]=="inquiry_messages" and data["total"]==3
    assert data["store"]=="1688君如" and data["window"]==DAY
    assert all(row[0]==BUYER for row in data["rows"])
    assert [row[3] for row in data["rows"]]==["买家","买家","客服"]
    assert data["rows"][1][-1]=="请问有现货吗？电话 13800000000"
    assert "private_staff" not in str(data) and "sample-shop-" not in str(data)
    assert second["sources"][0]["buyer"]==BUYER
    assert BUYER not in str(second["steps"]) and "13800000000" not in str(second["steps"])
    history=web.c.get(SRC+"history").json()["threads"][0]["messages"]
    assert history[1]["answer"].endswith("13800000000。")
    assert not web.c.get("/api/chat/history").json()["threads"]
    provider.reply(fn(DETAIL,view="messages",buyer_id="没有此买家"))
    provider.reply("未匹配。")
    assert shop(web,"另一个买家的记录",thread_id=first["thread_id"])["type"]=="done"
    data=provider.facts()[0]["data"]
    assert not data["rows"] and "未返回匹配" in data["note"]


def test_external_mcp_and_business_chat_cannot_request_originals(web,platform,provider):
    token=allow3(web)
    for extra in (dict(view="messages"),dict(buyer_id=BUYER),dict(original=True)):
        agent(web,token,DETAIL,422,date=DAY,store=STORES[0],**extra)
        web.post(STORE,dict(action="inquiry_details",args=dict(store=STORES[0],date=DAY,**extra)),422)
    provider.reply(fn(DETAIL,date=DAY,store="君如"))
    provider.reply("仅显示临时编号。")
    business(web,"1688君如的询盘情况")
    data=provider.facts()[0]["data"]
    assert data["rows"][0][0]=="买家 01"
    safe(data)
    public=next(t["function"] for t in provider.requests[0]["tools"] if t["function"]["name"]==DETAIL)
    assert not {"buyer_id","view"}&set(public["parameters"]["properties"])
    calls=len(platform.calls)
    provider.reply(fn(DETAIL,date=DAY,store="君如",view="messages"))
    provider.reply("查询失败。")
    business(web,"获取聊天原文")
    assert len(platform.calls)==calls
    safe(provider.requests)


def test_buyer_row_is_bound_to_originating_shop_day_and_page(web,platform,provider):
    allow3(web)
    provider.reply(fn(DETAIL,date=DAY,store="君如",limit=2,offset=2))
    provider.reply("展示了本页两个买家。")
    ref=shop(web)
    buyer=provider.facts()[0]["data"]["rows"][0][0]
    assert buyer=="青禾工程采购"
    provider.reply(fn(DETAIL,view="messages",buyer_index=1))
    provider.reply("已核对聊天。")
    r=shop(web,"第一位聊了什么？",thread_id=ref["thread_id"])
    assert r["type"]=="done" and r["sources"][0]["buyer"]==buyer
    assert all(row[0]==buyer for row in provider.facts()[0]["data"]["rows"])
    calls=len(platform.calls)
    for wrong in [dict(store="智洁"),dict(date="2026-12-19"),dict(buyer_id=BUYER),dict(buyer_index=4),dict(buyer_index=None)]:
        provider.reply(fn(DETAIL,**(dict(view="messages",buyer_index=1)|wrong)))
        provider.reply("请先核对明细。")
        r=shop(web,"那第一位呢？",thread_id=ref["thread_id"])
        assert r["type"]=="done" and not r["sources"]
        assert len(platform.calls)==calls


def test_consecutive_buyer_followups_keep_page_and_message_filter(web,platform,provider):
    allow3(web)
    provider.reply(fn(DETAIL,date=DAY,store="1688君如",limit=2,offset=2))
    provider.reply("本页按时间列了两位买家。")
    thread=shop(web,"君如询盘，第二页",thread_id="")["thread_id"]
    page=[x[0] for x in provider.facts()[0]["data"]["rows"]]
    assert len(page)==2
    # An explicit ID also selects message mode. A continuation must retain it.
    provider.reply(fn(DETAIL,buyer_id=page[0],limit=1))
    provider.reply("第一条。")
    assert shop(web,"第一位的第一条消息",thread_id=thread)["sources"][0]["buyer"]==page[0]
    provider.reply(fn(DETAIL,store="君如",view="messages",offset=1,limit=1))
    provider.reply("第二条。")
    more=shop(web,"下一条",thread_id=thread)
    assert more["sources"][0].get("buyer")==page[0]
    assert provider.facts()[0]["data"]["rows"][0][0]==page[0]
    for n in (2,1):
        provider.reply(fn(DETAIL,store="君如",view="messages",buyer_index=n))
        provider.reply("已核对。")
        r=shop(web,f"那第{n}位呢？",thread_id=thread)
        assert r["type"]=="done" and r["sources"][0]["buyer"]==page[n-1]
        assert {x[0] for x in provider.facts()[0]["data"]["rows"]}=={page[n-1]}
    provider.reply(fn(DETAIL,store="君如",view="messages",buyer_index=1))
    provider.reply("请先核对明细。")
    assert not shop(web,"新的会话查第一位",thread_id="")["sources"]


def test_inquiry_ambiguous_store_and_changed_scope_do_not_widen_chat():
    from backend.agent_context import ConversationScope
    from backend.shop_agent import CATALOG
    last=[(DETAIL,dict(date=DAY,store=store,buyer_ids=["会员_测试01"])) for store in STORES[:2]]
    scope=ConversationScope("第一位聊了什么","2026-12",dict(calls=last))
    with pytest.raises(Rule,match="店铺"):
        scope.resolve(DETAIL,dict(buyer_index=1),None,catalog=CATALOG)
    assert scope.resolve(DETAIL,dict(store=STORES[0],buyer_index=1),None,catalog=CATALOG)["buyer_id"]=="会员_测试01"
    # Prior releases could store an explicit ID without a view flag.
    last=[(DETAIL,dict(date=DAY,store=STORES[0],buyer_id="会员_测试01"))]
    scope=ConversationScope("再看下一条","2026-12",dict(calls=last))
    more=dict(view="messages",offset=1)
    assert scope.resolve(DETAIL,more,None,catalog=CATALOG)["buyer_id"]=="会员_测试01"
    for changed in (dict(store=STORES[1]),dict(date="2026-12-19")):
        with pytest.raises(Rule,match="核对店铺"):
            scope.resolve(DETAIL,more|changed,None,catalog=CATALOG)


def test_snapshot_loses_original_access_on_agent_revocation(web,platform):
    allow3(web)
    req=dict(action="inquiry_details",args=dict(date=DAY,store=STORES[0]))
    saved=web.post(STORE,req)
    assert saved["rows"][0][0]==BUYER
    grant(web,users={"U0":{"shop_chat":False}})
    web.post(STORE,dict(snapshot=saved["snapshot"]),403)
    web.post(STORE+"/conversation",dict(snapshot=saved["snapshot"],buyer=BUYER),403)
    web.post(STORE+"/export",dict(snapshot=saved["snapshot"]),403)
    masked=web.post(STORE,req)
    assert masked["rows"][0][0]=="买家 01"
    preview=web.post(STORE+"/conversation",dict(snapshot=masked["snapshot"],buyer="买家 01"))
    assert not preview["original"] and "13800000000" not in str(preview)
    web.post(STORE+"/conversation",dict(snapshot=masked["snapshot"],buyer=BUYER),404)
    safe(masked)


def test_long_chat_preserves_newlines_emoji_and_all_segments(monkeypatch):
    from backend.agent_evidence import Evidence
    line="  13900001111\n留言：ＡＢＣ🙂"+("产品尺寸"*1660)+"　"
    body=f"{DAY} 08:00:00 买家："+line+"\n"+"\n".join(f"{DAY} 09:{i//60:02}:{i%60:02} 客服甲：回复 {i}" for i in range(130))
    b=mi.Buyer()
    b.add(body,DAY,True,original=True)
    assert len(b.messages)==131 and not b.cut and b.messages[0]["text"]==line
    monkeypatch.setattr(mi,"conversations",lambda *a:([(BUYER,body)],True))
    monkeypatch.setattr(commerce,"verify_snapshot",lambda *a:None)
    raw=[]
    offset=0
    while True:
        data=mi.message_report({},"君如",dict(date=DAY,buyer_id=BUYER,offset=offset,limit=50))
        page=Evidence().store_facts(data)
        raw.extend(page["rows"])
        assert page["summary"][0]["value"]==131
        if not page["more"]:break
        assert page["next_offset"]>offset
        offset=page["next_offset"]
    assert "".join(row[-1] for row in raw if row[4]==1)==line
    assert raw[-1][-1]=="回复 129" and raw[-1][3]=="客服甲"
    assert [row[4] for row in raw[3:]]==list(range(2,132))
    monkeypatch.setattr(mi,"conversations",lambda *a:([(BUYER,body)],False))
    assert "未取全" in mi.message_report({},"君如",dict(date=DAY))["note"]
    with pytest.raises(Rule):mi.message_report({},"君如",dict(date=DAY,buyer_id="missing"))

def test_dedup_inside_shop_does_not_discard_crm_only_buyers(monkeypatch):
    monkeypatch.setattr(mi,"trade_count",lambda *a:7)
    monkeypatch.setattr(mi,"customers",lambda *a:({"b":("08:00:00",None),"c":("12:00:00",None)},True))
    monkeypatch.setattr(mi,"conversations",lambda *a:([("a","first"),("b","next"),("b","last")],True))
    monkeypatch.setattr(commerce,"verify_snapshot",lambda *a:None)
    r=mi.collect({},"店铺",DAY)
    assert r.row()==["店铺",3,7,2,2,1,1,1,"已核对"]
    monkeypatch.setattr(mi,"conversations",lambda *a:([],False))
    assert mi.collect({},"店铺",DAY).row()==["店铺",2,7,None,2,None,None,None,"对话不全"]
    monkeypatch.setattr(mi,"customers",lambda *a:({},False))
    r=mi.collect({},"店铺",DAY)
    assert r.known is None and not r.ready
    monkeypatch.setattr(mi,"customers",lambda *a:(_ for _ in ()).throw(Rule("已变更",409,"CONFLICT")))
    with pytest.raises(Rule):mi.collect({},"店铺",DAY)


def test_explicit_date_and_scope_withdrawal(web,platform,provider):
    allow3(web)
    web.use("P01")
    provider.reply(fn(COMPARE,date="2026-12-19"))
    provider.reply(fn(COMPARE,date=DAY,stores=["君如"]))
    provider.reply("已核对。")
    r=shop(web)
    assert r["type"]=="done" and r["sources"][0]["period"]==DAY
    assert len(platform.calls)==3 and platform.calls[1]["args"]["ds"]=="20261220"
    provider.reply(fn(DETAIL))
    provider.reply("这一天的买家明细。")
    assert shop(web,"看详细记录",thread_id=r["thread_id"])["type"]=="done"
    assert provider.facts()[0]["data"]["store"]=="1688君如"
    saved=web.post(STORE,dict(action="inquiry_details",args=dict(date=DAY,store=STORES[0])))
    name=STORES[0]
    commerce.manage(name,commerce.load()["version"],"share",shared=False)
    assert web.c.get(SRC+"history").json()=={"threads":[]}
    shop(web,"之前的情况",404,thread_id=r["thread_id"])
    web.post(STORE+"/conversation",dict(snapshot=saved["snapshot"],buyer="买家 01"),403)

def test_own_toggle_independent_and_scope_changes(web,platform,provider):
    allow3(web)
    grant(web,users={"P01":{"chat":False,"shop_chat":True}})
    web.use("P01")
    assert "shop_chat" in web.state()["assistant_rights"] and "chat" not in web.state()["assistant_rights"]
    assert web.c.get("/api/chat/history").status_code==403
    assert web.c.get(SRC+"history").status_code==200
    provider.reply("可以只问店铺。")
    assert shop(web,text="你好")["type"]=="done"
    web.launch()
    grant(web,users={"P01":{"shop_chat":True,"shop":False}})
    web.use("P01")
    assert "shop_chat" not in web.state()["assistant_rights"]
    assert web.c.get(SRC+"skills").status_code==403

def test_crm_boundaries_and_inquiry_data_not_raw(web,platform,monkeypatch):
    token=allow3(web)
    from backend import merchant_tools
    from agent.provider_aliases import translate
    row=("read",mi.BATCH,True,"")
    key,args=translate(row,{"date":DAY,"store":STORES[0]})
    assert key=="read_accio_tool"
    out=agent(web,token,key,**args)
    safe(out)
    assert json.loads(out["report_json"])["total"]==5
    with pytest.raises(ValueError):translate(row,{"date":DAY,"store":STORES[0],"cursor":"not-allowed"})
    agent(web,token,key,422,name=mi.BATCH,store=STORES[0],arguments_json='{"ds":"20261220","buyer_loginId":"arbitrary"}')
    assert merchant_tools.permission(mi.BATCH)=="read"
    calls=[]
    def remote(op,**d):
        n=d["args"]["pageNum"]
        calls.append(d["args"])
        return dict(success=True,pageNo=n,total=2,totalPage=2,data=[dict(
            buyerNick="client-"+str(n),first_chat_time="2026-12-31 13:30:00",lastInquiryTime="2026-12-31 23:59:00")])
    monkeypatch.setattr(commerce,"rpc",remote)
    people,ok=mi.customers({"key":"store","generation":"gen"},"2026-12-31")
    assert ok and len(people)==2 and all(q["filters"][1]["value"]=="2027-01-01 00:00:00" for q in calls)
