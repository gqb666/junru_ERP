from io import BytesIO
import hashlib
import json
import shutil
from urllib.parse import urlencode
import pytest
from openpyxl import load_workbook

from backend import commerce as c,merchant_tools as mt,db,config,operations
from backend.models import User
from backend.store_sources import PRIMARY,JOINT
from cloud.connector_bridge import Broker,Problem,check_url
from commerce_fixture import Sample
from test_identity import agent
from test_worktools import M,ad,issued

@pytest.fixture
def platform(web,tmp_path,monkeypatch):
    server=Sample()
    monkeypatch.setattr(c,"installed",lambda:True)
    monkeypatch.setattr(c,"rpc",server.dispatch)
    monkeypatch.setattr(c,"INDEX",tmp_path/"mapping")
    monkeypatch.setattr(mt,"QUEUE",tmp_path/"queue")
    monkeypatch.setattr(mt,"CACHE",{})
    return server

def screen(web):
    return web.c.get("/api/commerce/state").raise_for_status().json()

def login(web):
    flow=web.post("commerce/start",dict(kind="login"))
    assert flow["url"]=="https://www.accio.com/login"
    assert web.post("commerce/poll",dict(flow=flow["flow"]))["status"]=="done"
    return screen(web)

def share(web,store=PRIMARY):
    return web.post("commerce/manage",dict(decision="share",store=store,version=screen(web)["version"],shared=True))

def test_registration_separates_joint_campaign_and_full_store(web):
    ad(web)
    ad(web,tool="联营",expect=422)
    ad(web,store=JOINT,tool="联营广告",expect=422)
    with db.write() as (s,ws):
        operations.write_new(s,s.get(User,"U0"),dict(kind="ad",store=JOINT,tool="联营",month=M,start=M+"-01",end=M+"-07",spend=12050,clicks=12,leads=2))
    web.cmd("ad_save",kind="plan",store=PRIMARY,platform_fee="150",month=M,budget="1000")
    web.cmd("ad_save",kind="plan",store=JOINT,platform_fee="150",month=M,expect=422)
    snap=web.state()
    assert [s["store"] for s in snap["work"]["stores"]]==[PRIMARY,"1688君梦","1688智洁"]
    assert JOINT not in snap["ad_stores"] and JOINT not in snap["deal_sources"]["1688"] and "联营" not in snap["ad_tools"]
    assert snap["ad_monitor"]["has_archive"] and not web.state("2027-10")["ad_monitor"]["has_archive"]
    board=snap["ad_monitor"]
    assert len(board["stores"])==1 and len(board["breakdown"])==2
    assert board["stores"][0]["spend"]==60050
    assert board["stores"][0]["budget"]==100000
    assert sum(x["spend"] for x in board["breakdown"])==60050
    assert not any(x["label"]==JOINT for x in snap["online"]["stores"])
    money=next(s for s in snap["online"]["stores"] if s["label"]==PRIMARY)
    assert money["net_cost"]==75050
    token=issued(web,"shop")
    assert agent(web,token,"list_1688_stores")["total"]==3
    agent(web,token,"shop_1688_products",422,store=JOINT)
    agent(web,token,"online_store_roi",422,store=JOINT,month=M)
    agent(web,token,"ad_monitor",422,store=JOINT,month=M)
    for name in ("online_by_source","ad_spend_by_source"):
        r=agent(web,token,name,month=M,store=JOINT)
        assert r["total"]==1 and r["rows"][0][:2]==[PRIMARY,JOINT]
        assert r["rows"][0][r["columns"].index("广告消耗")]==120.50
        assert "平台基础费" not in r["columns"] and "总ROI" not in r["columns"]
    for page,tab in [("ads","广告来源明细"),("online","线上来源明细")]:
        binary=web.c.post("/api/work/export",json=dict(module=page,month=M)).raise_for_status().content
        values=list(load_workbook(BytesIO(binary))[tab].values)
        assert any(row[:2]==(PRIMARY,JOINT) and row[values[2].index("广告消耗")]==120.50 for row in values[3:])

def test_store_ad_spend_and_conversion_roll_up_once():
    view=dict(users=[],inquiries=[dict(id="L",store=JOINT,platform="1688",phone_mask="",owner_id="S",date=M+"-01",status="有效")],
        contract_orders=[dict(id="O",inquiry_id="L",owner_id="S",channel="1688",category="首购",signed_on=M+"-07",amount=200000,
          deal=dict(extra=dict(store=JOINT,rate=25)),changes=[])])
    rows=[dict(kind="ad",store=PRIMARY,month=M,spend=8000,tool="联营"),
          dict(kind="plan",store=PRIMARY,month=M,platform_fee=2000),
          dict(kind="ad",store=PRIMARY,month=M,spend=10000,tool="首位展示")]
    rights={"view_inquiries","view_contracts","view_ads"}
    r=operations.online(view,rows,M,rights)
    assert len(r["stores"])==1 and r["stores"][0]["label"]==PRIMARY and len(r["breakdown"])==2
    assert r["totals"]["net_cost"]==20000 and r["totals"]["roi"]==2.5
    assert r["totals"]["orders"]==1 and sum(x["orders"] for x in r["breakdown"])==1
    j=next(x for x in r["breakdown"] if x["label"]==JOINT)
    assert j["converted"]==1 and j["customer_rate"]==1 and j["spend"]==8000 and j["effective_cost"]==8000
    assert "roi" not in j and not r["gaps"]
    rows.append(dict(kind="plan",store=JOINT,month=M,platform_fee=2000))
    r=operations.online(view,rows,M,rights)
    assert r["totals"]["net_cost"] is None and any(g["code"]=="legacy_plan" for g in r["gaps"])

def test_binding_scope_and_user_switch(web,platform):
    data=login(web)
    assert len(data["accounts"])==4 and sum(a["seller"] for a in data["accounts"])==3
    response=web.c.post('/api/work/export',json=dict(month=M,module="connections"))
    rows=list(load_workbook(BytesIO(response.raise_for_status().content)).active.values)
    assert len(rows)==6 and "联营" not in str(rows) and "sample-shop-" not in str(rows)
    assert all(s["binding"] and not s["binding"]["shared"] for s in data["shops"])
    assert "sample-shop-" not in str(data)
    assert b"sample-shop-" not in c.INDEX.read_bytes()
    # Account order is deliberately unspecified. Select by the claim under test.
    buyer=next(a["ref"] for a in data["accounts"] if a["seller"] is False)
    other=next(a["ref"] for a in data["accounts"] if a["suggested"]=="1688君梦")
    same=next(a["ref"] for a in data["accounts"] if a["suggested"]==PRIMARY)
    web.post("commerce/manage",dict(store=JOINT,decision="bind",ref=same,version=data["version"]),422)
    web.post("commerce/manage",dict(store=PRIMARY,decision="bind",ref=buyer,version=data["version"]),422)
    web.post("commerce/manage",dict(store=PRIMARY,decision="bind",ref=other,version=data["version"]),422)
    selected=web.post("commerce/preview",dict(action="products",store=PRIMARY))
    result=json.loads(selected["report_json"])
    assert result["商品总数"]==321 and len(result)==8 and "sensitive" not in str(result)
    second=web.post("commerce/preview",dict(action="daily_trade",store="1688君梦",date="2026-12-17"))
    assert json.loads(second["report_json"])==dict(visitors=420)
    assert platform.calls[-1]["shop"]!=platform.calls[-2]["shop"]
    data_x=web.c.post("/api/commerce/export",json=selected)
    assert data_x.status_code==200
    book=load_workbook(BytesIO(data_x.content))
    assert book.active.max_row==11 and "模拟" not in book.active["A2"].value
    web.post("commerce/export",selected|dict(report_json="{}"),409)
    token=issued(web,"shop","accio")
    agent(web,token,"shop_1688_products",409,store=PRIMARY)
    agent(web,token,"read_accio_tool",409,name=mt.PRODUCTS,store=PRIMARY)
    share(web)
    result=agent(web,token,"shop_1688_products",store=PRIMARY)
    assert json.loads(result["report_json"])["商品总数"]==321
    assert agent(web,token,"read_accio_tool",name=mt.PRODUCTS,store=PRIMARY)["report_json"]==result["report_json"]
    agent(web,token,"read_accio_tool",422,name=mt.PRODUCTS,store=PRIMARY,arguments_json='{"connectorId":"wrong"}')
    web.post("commerce/manage",dict(store=PRIMARY,decision="release",version=data["version"]),409)
    platform.rows["sample-shop-1"]["company"]="模拟企业已变更"
    agent(web,token,"read_accio_tool",409,name=mt.PRODUCTS,store=PRIMARY)
    latest=web.post("commerce/sync",{})
    assert latest["shops"][0]["binding"]["stale"] and not latest["shops"][0]["binding"]["shared"]
    web.post("commerce/export",selected,403)
    web.use("P01")
    assert web.c.get("/api/commerce/state").status_code==403
    web.post("commerce/catalog",{},403)
    web.post("commerce/preview",dict(store=PRIMARY,action="products"),403)
    web.post("commerce/start",dict(kind="login"),403)

def test_admin_manages_without_data_privilege(web,platform):
    login(web)
    with db.Session.begin() as s:s.add(User(id="A01",username="ops-admin",name="模拟管理员",role="admin",department_id="management"))
    web.use("A01")
    view=web.post("commerce/sync",{})
    assert len(view["shops"])==3 and not view["can_review"]
    web.post("commerce/preview",dict(store=PRIMARY,action="products"),403)
    web.post("commerce/manage",dict(store=PRIMARY,version=view["version"],decision="share",shared=True),403)
    out=web.post("commerce/manage",dict(store=PRIMARY,version=view["version"],decision="release"))
    assert out["shops"][0]["binding"] is None
    assert web.post("commerce/catalog",dict(query="交易日报"))["total"]==1
    x=web.post("commerce/start",dict(kind="store"))
    web.use("U0")
    web.post("commerce/poll",dict(flow=x["flow"]),409)

def test_request_denied_without_scope_and_never_replayed(web,platform):
    login(web);share(web)
    simple=issued(web)
    token=issued(web,"accio","shop")
    agent(web,simple,"search_accio_tools",403)
    agent(web,issued(web,"accio"),"read_accio_tool",403,name=mt.PRODUCTS,store=PRIMARY)
    all_=agent(web,token,"search_accio_tools",limit=3,offset=1)
    assert len(all_["items"])==3 and all_["total"]==all_["directory"]==len(platform.tools)
    most=agent(web,token,"describe_accio_tool",name="sample_1688_plan")
    assert most["mode"]=="review" and "budget" in most["schema_json"]
    assert agent(web,token,"describe_accio_tool",name="start_ali1688_auth")["mode"]=="managed"
    sample=dict(name="sample_1688_plan",store=PRIMARY,request_id="plan-test",arguments_json='{"budget":105}')
    for name in ("start_ali1688_auth","1688_query_shop_data",mt.PRODUCTS):
        agent(web,token,"request_accio_action",403,**(sample|dict(name=name)))
    for val in ('{"budget":-5}','{"budget":8,"_meta":{}}','{"login_id":"override"}','{"budget":7,"budget":8}'):
        agent(web,token,"request_accio_action",422,**(sample|dict(arguments_json=val)))
    a=agent(web,token,"request_accio_action",**sample)
    assert a["state"]=="待确认" and not platform.calls
    assert agent(web,token,"request_accio_action",**sample)==a
    agent(web,token,"request_accio_action",409,**(sample|dict(arguments_json='{"budget":115}')))
    agent(web,issued(web,"accio","shop"),"get_accio_action",404,id=a["id"])
    assert web.post("commerce/review",dict(id=a["id"],approve=True))["state"]=="已响应"
    assert len(platform.calls)==1
    web.post("commerce/review",dict(id=a["id"],approve=True),409)
    assert len(platform.calls)==1 and "sensitive" not in str(agent(web,token,"get_accio_action",id=a["id"]))
    b=agent(web,token,"request_accio_action",**(sample|dict(request_id="plan-test-2")))
    platform.problem="TIMEOUT"
    assert web.post("commerce/review",dict(id=b["id"],approve=True))["state"]=="需人工核对"
    web.post("commerce/review",dict(id=b["id"],approve=True),409)
    assert len(platform.calls)==2
    d=agent(web,token,"request_accio_action",**(sample|dict(request_id="plan-test-3")))
    assert web.post("commerce/review",dict(id=d["id"],approve=False))["state"]=="已拒绝"
    assert len(platform.calls)==2

def test_bad_auth_links_and_cloud_callbacks_are_rejected(web):
    url="https://www.accio.com/login?"+urlencode(dict(state="ok",code_challenge="test",
           code_challenge_method="S256",return_url="http://localhost:17321/auth/callback"))
    assert check_url(url,"login",17321)=="ok"
    for link in (url.replace("www.accio.com","example.invalid"),url+"&state=wrong",url.replace("17321","17320"),url.replace("https:","http:")):
        with pytest.raises(Problem):check_url(link,"login",17321)
    assert web.c.get("/auth/callback?state=test&code=test",headers={"host":"localhost:17365"}).status_code==400
    assert web.c.get("/api/health",headers={"host":"localhost:17365"}).status_code==403

def test_real_stdio_client_contract_with_synthetic_provider(tmp_path):
    node=shutil.which("node")
    if not node:pytest.skip("Node required for standard I/O fixture")
    cli=tmp_path/"mock.mjs"
    cli.write_text("""import readline from 'node:readline';
const send=(id,result)=>console.log(JSON.stringify({jsonrpc:'2.0',id,result}))
for await(const line of readline.createInterface({input:process.stdin})){
 const q=JSON.parse(line)
 if(q.method==='initialize')send(q.id,{serverInfo:{name:'accio-standalone-unofficial'}})
 if(q.method==='tools/call'){
 const data={success:q.params.name!=='failed',data:{bound:q.params._meta?.connectId==='ali1688:demo-1'}}
 send(q.id,{content:[{type:'text',text:JSON.stringify(data)}]})
 }
}""",encoding="utf8")
    link=Broker(node,cli,hashlib.sha256(cli.read_bytes()).hexdigest(),tmp_path/"config",existing=True)
    assert link.mcp("ok",{},"demo-1")["data"]["bound"] is True
    with pytest.raises(Problem):link.mcp("failed",{},"demo-1")
    cli.write_text("invalid",encoding="utf8")
    with pytest.raises(Problem):link.mcp("ok",{},"demo-1")

def test_renewal_without_replay_and_refused_replacement(web,platform):
    login(web)
    share(web)
    previous=screen(web)
    key=previous["shops"][0]["binding"]["ref"]
    platform.active=False
    web.post("commerce/sync",{},409)
    platform.active=True
    drive=web.post("commerce/start",{"kind":"login"})
    web.post("commerce/poll",dict(flow=drive["flow"],cancel=True))
    web.post("commerce/poll",dict(flow=drive["flow"]),409)
    assert screen(web)["shops"][0]["binding"]["ref"]==key
    renewed=login(web)
    assert key!=renewed["shops"][0]["binding"]["ref"] and not renewed["shops"][0]["binding"]["shared"]
    assert not mt.pending()

def test_action_rechecks_role_grants_before_approval(web,platform):
    login(web);share(web)
    from backend.models import Token
    tok=web.post("agent/token",dict(label="模拟接入",days=1,scopes=["shop","accio"]))
    payload=dict(name="sample_1688_plan",store=PRIMARY,request_id="request-871",arguments_json='{"budget":99}')
    reply=agent(web,tok["token"],"request_accio_action",**payload)
    with db.Session.begin() as s:s.get(Token,tok["id"]).enabled=False
    web.post("commerce/review",dict(id=reply["id"],approve=True),403)
    assert not platform.calls
    q=mt.pending()
    q[reply["id"]]["expire"]=0
    c.save(q,mt.QUEUE)
    web.post("commerce/review",dict(id=reply["id"],approve=True),409)

def test_public_catalog_does_not_route_credentials_or_raw_actions(web,platform):
    login(web)
    platform.tools.append(dict(name="sample_test",description="查看 https://invalid.example/?s=abc",readonly=True,
                        schema={"properties":{"accessToken":{"type":"string"},"num":{"type":"number"}},"required":["num"]}))
    detail=mt.describe("sample_test")
    assert detail["mode"]=="review" and not any(v in str(detail) for v in ("accessToken","invalid.example"))
    assert mt.permission("any_raw_token_refresh")=="managed"
    assert mt.permission("test_shell_tool")=="managed"
    platform.rows["second-0001"]=dict(company="模拟君如二店",seller=True,title="")
    assert not login(web)["shops"][0]["binding"]
    assert not any(b in config.serialize(web.state()) for b in ("sample-shop-1","second-0001","模拟君如二店"))

def test_campaign_retirement_covers_live_input_and_history(web):
    from backend import shops
    from backend.models import Inquiry,Sale
    from backend.deals import unpack,pack
    assert JOINT not in shops.PLATFORMS and JOINT in shops.variants(PRIMARY)
    assert shops.base(JOINT)=="1688"
    web.cmd("inquiry",date=M+"-11",account="模拟",team="一组",owner_id="S01",platform=JOINT,phone="",expect=422)
    s=web.state()
    assert not s["ad_monitor"]["has_archive"] and not s["online"]["has_archive"]
    assert JOINT not in str(s["ad_stores"]+s["work"]["stores"])
    with db.Session.begin() as session:
        sale=session.get(Sale,"O09")
        t,info=unpack(sale.note)
        sale.note=pack(t,info|dict(store=JOINT))
    web.cmd("deal",id="O09",version=1,extra=dict(store=JOINT,address="保留原归属"))
    updated=web.state()
    assert updated["online"]["has_archive"]
    assert JOINT not in [r["label"] for r in updated["online"]["stores"]]
    assert any(x["label"]==JOINT for x in updated["online"]["breakdown"])
    assert s["totals"]["sales"]==updated["totals"]["sales"]

from test_agent import provider,ask
def test_embedded_chat_uses_access_checked_scopes_with_mock_model(web,provider,platform):
    login(web);share(web)
    provider.reply(("call",dict(name="search_accio_tools",arguments=dict(query="商品概况"))))
    provider.reply(("call",dict(name="read_accio_tool",arguments=dict(name=mt.PRODUCTS,store=PRIMARY))))
    provider.reply("商品总数为 321。")
    result=ask(web,"通过 Accio 查询 1688君如商品概况")
    assert "321" in result["body"] and "321" in str(provider.facts())
    assert "sample-shop-" not in str(provider.requests) and "sensitive" not in str(provider.requests)
    assert len(platform.calls)==1
    assert "request_accio_action" in provider.tools(0)

def test_cloud_callback_loopback_state_one_use_and_timeout(tmp_path,monkeypatch):
    # Simulate a CLI callback listener on the private loopback. No OAuth provider calls.
    import time,http.client
    state="test-state-roundtrip"
    class Live:
        def poll(self):return None
    record=[]
    class Connection:
        def __init__(self,host,port,**kw):
            assert (host,port)==("127.0.0.1",17321)
        def request(self,method,path,**kw):record.append((method,path))
        def close(self):pass
        def getresponse(self):return self
        def read(self,*a):return b""
        status=200
    monkeypatch.setattr(http.client,"HTTPConnection",Connection)
    cli=Broker("invalid","invalid","",tmp_path/"tmp",remote=True)
    cli.live=dict(process=Live(),state=state,expires=time.monotonic()+20,kind="login",used=False)
    for bad in ("code=sample", "state=test&code=sample","state="+state+"&state=other&code=t"):
        with pytest.raises(Problem):cli.callback(bad)
    assert not record
    query="state="+state+"&code=sample"
    assert cli.callback(query)==dict(accepted=True)
    with pytest.raises(Problem):cli.callback(query)
    assert len(record)==1

def test_provider_pagination_scope_and_immediate_revoke(web,platform):
    from backend.app import app, UI_ORIGIN
    from agent.provider_aliases import public_name
    from mcp import ClientSession,StdioServerParameters
    from mcp.client.stdio import stdio_client
    from backend.models import uid
    import sys,time,threading,asyncio,uvicorn
    assert db.engine.dialect.name=="sqlite"
    login(web);share(web)
    platform.tools.extend(dict(name="sample_business_"+str(n),description="示例",schema={},readonly=False) for n in range(193))
    manager=web.post("agent/token",dict(days=1,label="外部模拟客户端",scopes=["shop","accio"]))
    token=manager["token"]
    async def run(flags):
        std=StdioServerParameters(command=sys.executable,
            args=["-B",str(config.ROOT/"agent"/"server.py"),"--backend","api",*flags],
            env=dict(JUNRU_API_BASE=UI_ORIGIN+"/api/v1",JUNRU_API_TOKEN=token,PYTHONUTF8="1"))
        async with stdio_client(std) as streams:
            async with ClientSession(*streams) as client:
                await client.initialize()
                first=await client.list_tools()
                assert "search_accio_tools" in {t.name for t in first.tools}
                if "--compact-catalog" in flags:
                    assert not first.nextCursor
                    return
                current=first
                entries=[]
                while current.nextCursor:
                    current=await client.list_tools(cursor=current.nextCursor)
                    assert len(current.tools)<=96
                    entries.extend(t.name for t in current.tools)
                assert len(entries)==len(set(entries))==len(platform.tools)
                assert all(len(name)<=64 for name in entries)
                scoped=public_name("read",mt.PRODUCTS)
                create=public_name("request","sample_1688_plan")
                info=public_name("info","start_ali1688_auth")
                assert scoped in entries and info in entries
                if "--read-only" in flags:
                    assert create not in entries
                    assert (await client.call_tool(create,{})).isError
                    return
                assert create in entries
                detail=await client.call_tool(info,{})
                assert not detail.isError and detail.structuredContent["data"]["mode"]=="managed"
                assert (await client.call_tool(scoped,dict(store=PRIMARY,connectId="invalid"))).isError
                report=await client.call_tool(scoped,dict(store=PRIMARY))
                assert not report.isError and "321" in report.structuredContent["data"]["report_json"]
                response=await client.call_tool(create,dict(store=PRIMARY,arguments_json='{"budget":100}',request_id="linked-probe"))
                assert not response.isError and response.structuredContent["data"]["state"]=="待确认"
                assert len(platform.calls)==1
                web.cmd("revoke_token",id=manager["id"])
                assert not (await client.list_tools()).tools
                assert (await client.call_tool(scoped,dict(store=PRIMARY))).isError
                assert len(platform.calls)==1
    server=uvicorn.Server(uvicorn.Config(app,host="127.0.0.1",port=config.WEB_PORT,log_level="error",proxy_headers=False,access_log=False))
    thread=threading.Thread(target=server.run,daemon=True);thread.start()
    try:
        start=time.monotonic()
        while not server.started:
            if time.monotonic()-start>10:raise TimeoutError("loopback server did not start")
            time.sleep(.02)
        for flags in (["--compact-catalog"],["--read-only"],[]):asyncio.run(run(flags))
    finally:server.should_exit=True;thread.join(8)
    assert not thread.is_alive()

def test_add_another_seller_and_keep_deliberate_unbind(web,platform):
    login(web)
    platform.rows["sample-shop-5"]=dict(company="示例华南分公司",title="华南二店",seller=True)
    state=web.post("commerce/sync",{})
    item=next(v for v in state["accounts"] if v["company"]=="示例华南分公司")
    def add(label,expect):
        return web.post("commerce/manage",dict(store=label,decision="add",version=screen(web)["version"],ref=item["ref"]),expect)
    add("君如联营",422)
    add("1688君如",409)
    assert len(add("华南二店",200)["shops"])==4
    add("重复关联",422)
    name="1688华南二店"
    assert web.state()["work"]["stores"][-1]["store"]==name
    read=web.post("commerce/preview",dict(action="products",store=name))
    assert json.loads(read["report_json"])["商品总数"]==325
    token=issued(web,"shop","accio")
    assert agent(web,token,"list_1688_stores")["total"]==3
    share(web,name)
    assert agent(web,token,"list_1688_stores")["total"]==4
    assert "325" in agent(web,token,"read_accio_tool",name=mt.PRODUCTS,store=name)["report_json"]
    renewed=login(web)
    assert len(renewed["shops"])==4 and not any(v["binding"]["shared"] for v in renewed["shops"])
    web.post("commerce/manage",dict(store=PRIMARY,decision="release",version=renewed["version"]))
    after=login(web)
    assert after["shops"][0]["binding"] is None
    web.post("commerce/manage",dict(store=name,decision="release",version=after["version"]))
    assert len(screen(web)["shops"])==3

def test_remove_nonmerchant_and_do_not_reimport_on_refresh_or_login(web,platform):
    d=login(web)
    buyer=next(a["ref"] for a in d["accounts"] if not a["seller"])
    shop=next(a["ref"] for a in d["accounts"] if a["seller"])
    web.post("commerce/exclude",dict(version=d["version"],ref=shop),422)
    result=web.post("commerce/exclude",dict(version=d["version"],ref=buyer))
    assert len(result["accounts"])==3 and buyer not in str(result)
    web.post("commerce/exclude",dict(version=d["version"],ref=buyer),409)
    for phase in (web.post("commerce/sync",{}),login(web)):
        assert len(phase["accounts"])==3 and all(r["seller"] for r in phase["accounts"])
        assert len([s for s in phase["shops"] if s["binding"]])==3
    assert len(platform.rows)==4

def test_approval_rechecks_caller_and_does_not_pin_sql_during_delivery(web,platform,monkeypatch):
    login(web);share(web)
    token=issued(web,"accio","shop")
    task=dict(name="sample_1688_plan",store=PRIMARY,request_id="pool-check-01",arguments_json='{"budget":112}')
    job=agent(web,token,"request_accio_action",**task)
    calls=[]
    def measured(kind,**kwargs):
        calls.append((kind,db.engine.pool.checkedout()))
        return platform.dispatch(kind,**kwargs)
    monkeypatch.setattr(c,"rpc",measured)
    assert web.post("commerce/review",dict(id=job["id"],approve=True))["state"]=="已响应"
    assert calls and all(count==0 for kind,count in calls),calls
    again=agent(web,token,"request_accio_action",**(task|dict(request_id="pool-check-02")))
    original=mt.entry
    def expired(*args,**kwargs):
        result=original(*args,**kwargs)
        with db.write() as(s,_):s.get(User,"U0").auth_version+=1
        return result
    monkeypatch.setattr(mt,"entry",expired)
    web.post("commerce/review",dict(id=again["id"],approve=True),401)
    assert len(platform.calls)==1


def test_approval_delayed_response_cannot_replace_expired_lease(web,platform,monkeypatch):
    login(web);share(web)
    token=issued(web,"accio","shop")
    job=agent(web,token,"request_accio_action",name="sample_1688_plan",store=PRIMARY,
              request_id="expiry-001",arguments_json='{"budget":112}')
    def delayed(kind,**kwargs):
        if kind=="call" and kwargs.get("name")=="sample_1688_plan":
            jobs=c.load(mt.QUEUE)
            assert jobs[job["id"]]["state"]=="执行中"
            jobs[job["id"]]["sent"]-=100
            c.save(jobs,mt.QUEUE)
        return platform.dispatch(kind,**kwargs)
    monkeypatch.setattr(c,"rpc",delayed)
    assert web.post("commerce/review",dict(id=job["id"],approve=True))["state"]=="需人工核对"
    web.post("commerce/review",dict(id=job["id"],approve=True),409)
    assert len(platform.calls)==1 and "params" not in c.load(mt.QUEUE)[job["id"]]

def test_manager_is_rechecked_after_slow_account_lookup(web,platform,monkeypatch):
    current=login(web)
    original=c.generation
    calls=[]
    def revoke():
        assert db.engine.pool.checkedout()==0
        if not calls:
            with db.write() as(s,_):s.get(User,"U0").auth_version+=1
        calls.append(True)
        return original()
    monkeypatch.setattr(c,"generation",revoke)
    web.post("commerce/manage",dict(store=PRIMARY,decision="share",version=current["version"],shared=True),401)
    assert calls and c.load()["version"]==current["version"]


def test_authorized_retries_transient_connector_failure(web,platform,monkeypatch):
    login(web)
    share(web)
    original=c.accounts
    attempts=[]
    def flaky(gen):
        if not attempts:
            attempts.append(True)
            raise c.fault("PROVIDER_FAILED")
        return original(gen)
    monkeypatch.setattr(c,"accounts",flaky)
    link=c.authorized(PRIMARY,False,True)
    assert link["key"] and attempts==[True]
