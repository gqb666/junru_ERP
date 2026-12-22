"""Isolated model, browser API and connector tests. No merchant or model network calls."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Lock

import pytest
from agent import merchant
from backend import chat, commerce, db, query_runtime as runtime, store_analytics as sa
from backend.core import Rule
from backend.models import uid, User
from cloud.connector_bridge import Broker, READ_SLOTS, shared_read
from test_agent import provider, fn, ask
from test_commerce import platform
from test_shop_agent import shop, DAY, DETAIL, SRC
from test_store_analytics import STORES, allow3

AD="shop_1688_ad_plans"
FLOW="shop_1688_traffic_keywords"
PERIOD={"start":DAY,"end":DAY}


def configure(web, **edits):
    rev=web.state()["assistant_policy"]["version"]
    return web.cmd("assistant_policy",version=rev,query_concurrency=edits)


def test_only_manageable_members_versioned_atomic_and_audited(web):
    admin=web.cmd("user",name="模拟管理员",username="parallel-admin",team="管理组",role="admin",
                  department_id="management",password=uid())["id"]
    with db.Session.begin() as s:s.get(User,admin).must_change=False
    web.use(admin)
    policy=web.state()["assistant_policy"]
    assert policy["concurrency"]==dict(default=3,maximum=60,users={})
    for denied in ("U0",admin,"missing"):
        web.cmd("assistant_policy",version=policy["version"],query_concurrency={"P01":1,denied:4},expect=403)
    for bad in ({"P01":True},{"P01":"2"},{"P01":1.5},{"P01":0},{"P01":61},[],None):
        web.cmd("assistant_policy",version=policy["version"],query_concurrency=bad,expect=422)
    assert web.state()["assistant_policy"]==policy
    configure(web,P01=2,S01=60)
    edited=web.state()
    assert edited["assistant_policy"]["concurrency"]["users"]=={"P01":2,"S01":60}
    assert any(row["target"]=="P01" and row["event"]=="调整助手并发查询数" for row in edited["audit"])
    web.cmd("assistant_policy",version=policy["version"],query_concurrency={"P01":1},expect=409)
    web.use("P01")
    current=web.state()
    assert current["query_concurrency"]==2 and "assistant_policy" not in current
    web.cmd("assistant_policy",version=edited["assistant_policy"]["version"],query_concurrency={"P01":60},expect=403)
    web.use("S01")
    assert web.state()["query_concurrency"]==60 and "shop_chat" not in web.state()["assistant_rights"]
    web.use("U0")
    configure(web,P01=3,U0=2)
    assert web.state()["assistant_policy"]["concurrency"]["users"]=={"U0":2,"S01":60}


@pytest.mark.parametrize("limit",[1,2,3,60])
def test_actual_max_parallel_order_and_dedup(web,platform,provider,monkeypatch,limit):
    allow3(web)
    if limit!=3:configure(web,U0=limit)
    original=chat.query_one
    active=peak=0
    started=[];finished=[]
    goal=min(limit,3)
    async def measured(turn,tool,args):
        nonlocal active,peak
        active+=1
        peak=max(peak,active)
        store=args["store"]
        started.append(store)
        try:
            if len(started)<goal:
                async with asyncio.timeout(3):
                    while len(started)<goal:await asyncio.sleep(.003)
            if store==STORES[0] and goal>1:
                async with asyncio.timeout(3):
                    while not finished:await asyncio.sleep(.003)
            return await original(turn,tool,args)
        finally:
            active-=1
            finished.append(store)
    monkeypatch.setattr(chat,"query_one",measured)
    calls=[fn(AD,store=name,**PERIOD) for name in STORES]
    provider.reply(*calls,calls[1])
    provider.reply("三店计划已核对。")
    result=shop(web,"三店计划")
    assert result["type"]=="done",result
    assert peak==goal and len(started)==len(finished)==3
    if goal>1:assert finished[0]!=STORES[0]
    assert [r["data"]["store"] for r in provider.facts()]==list(STORES)
    assert len(platform.calls)==len(result["sources"])==3
    steps=[r for r in result["steps"] if r.get("tool")]
    assert [r["summary"].split(" · ")[0] for r in steps]==[name[4:] for name in STORES]
    saved=web.c.get(SRC+"history").json()["threads"][0]["messages"][0]
    assert saved["steps"]==result["steps"]
    configure(web,U0=2 if limit!=2 else 1)
    assert web.c.get(SRC+"history").json()["threads"][0]["messages"][0]==saved


@pytest.mark.parametrize("limit",[1,2,3])
def test_one_multi_store_call_uses_only_spare_personal_slots(web,platform,provider,monkeypatch,limit):
    allow3(web)
    if limit!=3:configure(web,U0=limit)
    active=peak=0
    lock=Lock()
    overlap=Event()
    def measured(op,**data):
        nonlocal active,peak
        if data.get("name")!="get_traffic_structure":return platform.dispatch(op,**data)
        with lock:
            active+=1
            peak=max(peak,active)
            if peak==limit:overlap.set()
        try:
            assert overlap.wait(3)
            return platform.dispatch(op,**data)
        finally:
            with lock:active-=1
    monkeypatch.setattr(commerce,"rpc",measured)
    provider.reply(fn("shop_1688_source_compare",days=7,stores=list(STORES)))
    provider.reply("已核对流量。")
    result=shop(web,"比较三店流量")
    assert result["type"]=="done" and peak==limit and len(result["sources"])==1
    assert [row[0] for row in provider.facts()[0]["data"]["rows"]]==list(STORES)


def test_shared_user_budget_across_channels_cancellation_and_isolation():
    async def scenario():
        async with runtime.slot("one",1,True):
            first=asyncio.create_task(visit("one",False))
            second=asyncio.create_task(visit("one",True))
            await asyncio.sleep(0)
            assert not first.done() and not second.done()
            async with asyncio.timeout(1):await visit("other",True)
            first.cancel()
            with pytest.raises(asyncio.CancelledError):await first
        async with asyncio.timeout(1):await second
        assert not runtime._waiting and not runtime._active and runtime._stores==0
    async def visit(actor,shop):
        async with runtime.slot(actor,1,shop):pass
    asyncio.run(scenario())


def test_dependent_buyer_lookup_is_a_barrier(web,platform,provider):
    allow3(web)
    provider.reply(fn(DETAIL,store="君如",date=DAY),fn(DETAIL,store="君梦",date=DAY),
                   fn(DETAIL,store="君如",date=DAY,buyer_index=1,view="messages"))
    provider.reply("已读取第一位买家的消息。")
    result=shop(web,"比较君如与君梦，再看君如第一位买家的对话")
    facts=provider.facts()
    assert result["type"]=="done" and len(facts)==3
    assert facts[2]["data"]["store"]=="1688君如"
    assert all(r[0]==facts[0]["data"]["rows"][0][0] for r in facts[2]["data"]["rows"])
    ticks=[r["step"] for r in result["events"] if r["type"]=="step" and "tool" in r["step"]]
    assert [s["status"] for s in ticks]==["running","running","done","done","running","done"]


def test_no_concurrent_side_effects_or_implicit_buyer_resolution():
    raw=[fn(AD,store="君如",**PERIOD),fn(AD,store="君梦",**PERIOD),
         fn("draw_chart"),fn("create_workbook"),fn("find_subjects"),fn("read_file"),
         fn(DETAIL,store="君如",date=DAY,offset=1),fn(DETAIL,buyer_index=1),
         fn("request_accio_action"),fn("run_python"),fn("write_file")]
    assert [len(batch) for batch in chat.groups([c for _,c in raw],3)]==[2]+[1]*9


def test_connector_allows_only_reviewed_reads_and_blocks_writes(tmp_path):
    assert READ_SLOTS==runtime.STORE_SLOTS
    broker=Broker("node","mock","",tmp_path/"test",existing=True)
    args=dict(op="call",generation="desktop",shop="demo",args={},name="get_traffic_structure")
    assert all(shared_read(args|dict(name=spec.provider)) for spec in merchant.SPECS.values()
               if spec.provider!=merchant.ADAPTER)
    assert not shared_read(args|dict(name="start_ali1688_auth"))
    for path in ("/ad/customer","/ad/item","/ad/item/searchKeyword","/ad/crowd","/not-a-report"):
        d=args|dict(name=merchant.ADAPTER,args=dict(apiPath=path,dataSource="AD"))
        assert shared_read(d)==(path!="/not-a-report")
    assert not shared_read(args|dict(name="change_item_price"))
    readers=0
    lock=Lock()
    all_in=Event();release=Event();wrote=Event()
    def call(name,params,shop):
        nonlocal readers
        if name=="change_item_price":
            with lock:assert not readers
            wrote.set()
            return True
        with lock:
            readers+=1
            if readers==READ_SLOTS:all_in.set()
        try:
            assert release.wait(3)
            return True
        finally:
            with lock:readers-=1
    broker.mcp=call
    with ThreadPoolExecutor(max_workers=4) as pool:
        reads=[pool.submit(broker.dispatch,args) for _ in range(3)]
        assert all_in.wait(2)
        write=pool.submit(broker.dispatch,args|dict(name="change_item_price"))
        assert not wrote.wait(.05)
        release.set()
        assert all(f.result() for f in reads) and write.result() and wrote.is_set()
    assert broker.respond(args|dict(generation="changed"))=={"error":"STALE"}
    assert broker.readers==broker.writers==0


def test_keyword_fallback_uses_actual_end_and_never_broadens_device_or_range(web,platform,provider,monkeypatch):
    allow3(web)
    probes=[]
    def limited(op,**data):
        if data.get("name")=="get_traffic_structure":
            return {"date_range":{"start":"2026-12-15","end":"2026-12-21"},"traffic":{"sources":[]}}
        if data.get("name")=="get_search_channel_detail":
            probes.append((data["shop"],data["args"]))
            return [{"日期":stamp,"进店关键词":term,"近7天访客数":count} for stamp,term,count in [
                ("20261220","保温水箱",7),("20261219","旧词",9),("20261222","未来",6),("20261220","消防",2)]]
        return platform.dispatch(op,**data)
    monkeypatch.setattr(commerce,"rpc",limited)
    provider.reply(fn(FLOW,store="君如",days=7,keyword="水箱"),fn(FLOW,store="君梦",days=1),
                   fn(FLOW,store="智洁",days=7,device="PC"))
    provider.reply("截至 12 月 20 日。")
    result=shop(web,"比较进店搜索词")
    assert result["type"]=="done" and len(result["sources"])==3
    assert probes==[("sample-shop-1",{"query_date":"2026-12-21"})]
    one,two,three=[item["data"] for item in provider.facts()]
    assert one["window"]=="近7天，截至 2026-12-20" and "2026-12-21" in one["note"]
    assert one["rows"]==[["保温水箱",7]] and one["store"]==STORES[0]
    for other in (two,three):
        assert not other["rows"] and "不能判定为零" in other["note"]
    assert all(step["status"]=="done" for step in result["steps"])


def test_independent_failures_do_not_discard_successful_siblings(web,platform,provider,monkeypatch):
    allow3(web)
    original=chat.query_one
    async def one_fails(turn,name,args):
        if args["store"]==STORES[1]:raise Rule("平台未返回商品数据",422,"SHOP_FAILED")
        return await original(turn,name,args)
    monkeypatch.setattr(chat,"query_one",one_fails)
    provider.reply(*(fn(AD,store=store,**PERIOD) for store in STORES))
    provider.reply("有一家店没有返回数据。")
    result=shop(web,"对比三店")
    assert result["type"]=="done" and len(result["sources"])==2
    assert [r["status"] for r in result["steps"] if r.get("tool")]==["done","error","done"]
    assert [r["success"] for r in provider.facts()]==[True,False,True]


def test_permission_failure_cancels_other_reads_and_keeps_history_empty(web,platform,provider,monkeypatch):
    allow3(web)
    started=0;cancelled=[]
    async def revoke(turn,name,args):
        nonlocal started
        started+=1
        if args["store"]==STORES[0]:
            async with asyncio.timeout(2):
                while started<3:await asyncio.sleep(.003)
            raise Rule("授权变更",403,"FORBIDDEN")
        try:await asyncio.sleep(3)
        except asyncio.CancelledError:
            cancelled.append(args["store"])
            raise
        raise AssertionError("late result")
    monkeypatch.setattr(chat,"query_one",revoke)
    provider.reply(*(fn(AD,store=store,**PERIOD) for store in STORES))
    result=shop(web,"三店核对")
    assert result["type"]=="error" and "授权变更" in result["message"]
    assert len(cancelled)==2 and not provider.outputs
    assert not runtime._waiting and not runtime._active and not runtime._stores
    assert web.c.get(SRC+"history").json()["threads"]==[]


def test_diagnosis_twenty_one_queries_handles_late_reports(web,platform,provider,monkeypatch):
    """The day after midnight, CRM is present but daily reports are still missing."""
    allow3(web)
    stamp="2026-12-21"
    window=dict(start="2026-12-15",end=stamp)
    def lag(op,**params):
        name=params.get("name")
        if name=="get_traffic_structure":
            return {"date_range":window,"traffic":{"sources":[dict(name="搜索",visitors=13)]}}
        if name=="get_search_channel_detail":
            return [{"日期":"20261220","进店关键词":"示例搜索词","近7天访客数":4}]
        if name=="inquiry_data_batch_query":return {"response":{"success":True,"data":{"success":False}}}
        if name=="skill_1688_shop_daily_report_get_trade_data":raise commerce.fault("PROVIDER_FAILED")
        return platform.dispatch(op,**params)
    monkeypatch.setattr(commerce,"rpc",lag)
    def three(key,**args):
        return [fn("shop_1688_"+key,store=store,**args) for store in STORES]
    provider.reply(fn("shop_1688_inquiry_compare",date=stamp),fn("shop_1688_ad_compare",**window),
                   fn("shop_1688_source_compare",days=7),fn("shop_1688_ad_matrix",limit=3,**window))
    provider.reply(*three("ad_waste",dimension="plan",**window),fn("shop_1688_ad_matrix",limit=3,offset=3,**window))
    provider.reply(*three("ad_keywords",**window),*three("inquiry_details",date=stamp))
    provider.reply(*three("ad_items",**window),*three("ad_waste",dimension="keyword",**window),fn(FLOW,store="君如",days=7))
    provider.reply("对话和平台汇总还没返回，进店搜索词截至 12 月 20 日。")
    result=shop(web,"分析全部店铺，给出提高询盘量的建议")
    assert result["type"]=="done",result
    steps=[s for s in result["steps"] if s.get("tool")]
    facts=[s["data"] for s in provider.facts() if s["success"]]
    assert len(steps)==len(facts)==len(result["sources"])==21
    matrix=[row for row in facts if row["action"]=="ad_matrix"]
    assert [len(page["rows"]) for page in matrix]==[3,3] and matrix[0]["next_offset"]==3
    assert not matrix[1]["more"]
    assert all(s["status"]=="done" for s in steps)
    assert facts[-1]["window"]=="近7天，截至 2026-12-20"
    assert len(facts[0]["rows"])==3 and not facts[0]["summary"]
    assert all(r[2] is None and r[3] is None and "对话不全" in r[-1] for r in facts[0]["rows"])
    assert all("对话未取全" in s["summary"] for s in steps if s["tool"]==DETAIL)
    assert [data["store"] for data in facts if data["action"]=="inquiry_details"]==list(STORES)


def test_long_batch_does_not_starve_another_member(monkeypatch):
    from types import SimpleNamespace
    async def scenario():
        running=[];release=asyncio.Event();started=asyncio.Event()
        async def fake(turn,name,args):
            running.append(turn.actor)
            if len(running)==3:started.set()
            await release.wait()
            return {}
        monkeypatch.setattr(chat,"query_one",fake)
        async def dispatch(actor,n):
            t=SimpleNamespace(actor=actor,concurrency=60,checkpoint=lambda:None)
            jobs=[chat.Query(AD,{},"店铺","") for _ in range(n)]
            async for job,active in chat.dispatch_queries(t,jobs):pass
        first=asyncio.create_task(dispatch("A",24))
        async with asyncio.timeout(3):await started.wait()
        second=asyncio.create_task(dispatch("B",1))
        async with asyncio.timeout(3):
            while not runtime._waiting:await asyncio.sleep(.002)
        release.set()
        await asyncio.gather(first,second)
        assert running.index("B")==3 and running.count("A")==24
        assert not runtime._active and not runtime._waiting and not runtime._stores
    asyncio.run(scenario())
