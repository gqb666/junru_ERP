"""Only synthetic buyer conversations. Real SDK, MCP, SSE, grants and export."""
import json
from io import BytesIO
import pytest
from openpyxl import load_workbook
from backend import merchant_inquiries as mi,commerce,db,playbooks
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
    for private in ("private_buyer_","private_staff","13800000000","请问有现货","lastInquiryTime","buyerNick","sample-shop-"):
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
    safe([provider.requests,r,reply])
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
    safe(provider.requests)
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


def test_snapshot_previews_never_in_mcp_or_excel(web,platform):
    token=allow3(web)
    response=agent(web,token,DETAIL,date=DAY,store="君如")
    safe(response)
    assert response["total"]==5 and response["rows"][0][5]=="1234567"
    r=web.post(STORE,dict(action="inquiry_details",args=dict(date=DAY,store=STORES[0]),limit=2))
    assert r["more"] and r["total"]==5
    page=web.post(STORE,dict(snapshot=r["snapshot"],offset=2))
    safe([page,r])
    endpoint=STORE+"/conversation"
    args=dict(snapshot=r["snapshot"],buyer=r["rows"][0][0])
    data=web.post(endpoint,args)
    assert len(data["messages"])==3 and "请问有现货" in str(data)
    assert "13800000000" not in str(data) and "private_" not in str(data)
    web.post(endpoint,args|dict(buyer="买家 42"),404)
    wb=web.c.post("/api/"+STORE+"/export",json=dict(snapshot=r["snapshot"])).raise_for_status()
    sheet=load_workbook(BytesIO(wb.content)).active
    safe(list(sheet.values))
    assert sheet.max_row==8
    web.use("P01")
    web.post(endpoint,args,403)
    web.launch()
    web.post(endpoint,args,403)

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
