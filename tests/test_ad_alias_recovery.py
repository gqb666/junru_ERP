"""Only synthetic merchants and local stub models. No credentials or customer data."""
from collections import Counter
import pytest
from backend import shop_ads,commerce,tool_recovery,agent_flow,db
from test_agent import provider,fn
from test_commerce import platform
from test_shop_agent import shop
from test_store_analytics import allow3,STORES

WINDOW=dict(start="2026-12-15",end="2026-12-21")
PLANS=shop_ads.PLANS
RECORDS=shop_ads.RECORDS

def customer(dt,cost,clicks,inquiries):
    return {"统计时间":dt,"消耗金额/元":cost,"点击量":clicks,"询盘数量":inquiries,
            "计划名称":"个性模式方案","解决方案名称":"个性模式方案","广告产品分类，按BP页面展示分类":shop_ads.SKA,
            "解决方案类型":34,"预算":150,"seller_user_id":"sensitive"}


def audience(dt,cost,clicks,sid,plan):
    return {"统计时间":dt,"消耗":cost,"点击pv":clicks,"询盘uv":888,"ID类型":"campaign","标签类型":"TOTAL",
            "解决方案ID":sid,"解决方案类型":34,"计划ID/解决方案ID":plan,"private":"sensitive"}


def install_alias(web,platform,monkeypatch):
    from test_skill_grants import grant
    allow3(web)
    fields=dict(name="1688 投放方案核对",channel="agent1688",auto=True,tools=[],
                    description="核对广告投放和同名方案，分店列出消耗、点击和询盘。",
                    content="君如的「跨境9.2」是方案 ID 123001，2026-09-01 创建，2026-09-02 开始。\n"
                            "君如的「SKA-个性化解决方案」是方案 ID 123002，2026-08-29 创建，2026-08-31 开始。\n\n"
                            "按用户要求的日期和顺序分店核对。未写日期时用最近七个完整自然日。\n"
                            "先列工具、消耗、点击次数、点击成本、询盘量、询盘转化率和询盘成本，再给建议。\n"
                            "按编号区分同名方案，不含联营。未能核对的日期请单列，不把缺失当零。")
    draft=web.cmd("skill_create",**fields)
    published=web.cmd("skill_publish",id=draft["id"],version=draft["version"])
    grant(web,roles={"ops":{published["id"]:True},"manager":{published["id"]:True}})
    def mock(op,**data):
        if op!="call" or data.get("name")!="1688_query_shop_data":return platform.dispatch(op,**data)
        first,last=(data["args"]["params"][k] for k in ("startDate","endDate"))
        platform.calls.append(data)
        if data["args"]["apiPath"]=="/ad/customer":
            rows=[customer("20261215",20,4,1),customer("20261215",100,10,2),customer("20261221",6,1,0)]
        else:
            rows=[audience("20261215",20,4,"123001",11),audience("20261215",100,10,"123002",12)]
        items=[r for r in rows if first<=r["统计时间"]<=last]
        if not items:return dict(success=True,errorMsg="未查询到符合条件的广告人群数据, apiPath=/ad/crowd")
        return dict(success=True,data=items)
    monkeypatch.setattr(commerce,"rpc",mock)


@pytest.mark.parametrize("role",["U0","B01","P01"])
def test_ska_alias_bound_to_store_for_real_projection_and_saved_details(web,provider,platform,monkeypatch,role):
    install_alias(web,platform,monkeypatch)
    web.use(role)
    provider.reply(fn(PLANS,store="君如",plan="跨境9.2",**WINDOW))
    provider.reply("按已返回日期核对。")
    msg=shop(web,"核对君如的SKA-跨境9.2，不算联营")
    assert msg["type"]=="done",msg
    assert "123001" in provider.requests[0]["messages"][0]["content"]
    item=provider.facts()[0]
    assert item["success"],item
    data=item["data"]
    assert data["rows"]==[["个性模式方案","123001","2026-12-15",20,4,5,1,.25,20]]
    assert "不能按零" in data["note"] and "2026-09-02" in provider.requests[0]["messages"][0]["content"]
    assert not any(x in str(data) for x in ("sensitive","123002","888"))
    step=next(i for i in msg["steps"] if i.get("tool"))
    assert "部分日期" in step["summary"]
    detail=web.post("chat/1688/step",dict(turn=step["inspect"],step=step["id"]))
    assert detail["parameters"]["solution_id"]=="123001" and "plan" not in detail["parameters"]
    assert detail["result"]["rows"]==data["rows"]
    provider.reply(fn(RECORDS,solution_id="123001"))
    provider.reply("已核对逐日数据。")
    follow=shop(web,"逐日明细呢",thread_id=msg["thread_id"])
    assert follow["type"]=="done" and provider.facts()[0]["data"]["window"]==data["window"]


def test_same_name_and_budget_are_not_attribution_keys():
    day="20261215"
    a=customer(day,10,2,1)
    b=customer(day,10,2,2)
    m=audience(day,10,2,111,1)
    n=audience(day,10,2,222,2)
    for rows in ([m,n],[m],[m,m],[m,n|{"标签类型":"cate_kj_crowd"}],[]):
        resolved,unknown=shop_ads.reconcile([a,b],rows)
        assert not resolved and unknown=={"2026-12-15":[a,b]}
    resolved,unknown=shop_ads.reconcile([a,b],[m,n|{"解决方案ID":111}])
    assert not unknown and resolved["2026-12-15"]["111"]==[a,b]


def test_no_binding_reuse_or_unknown_id_and_no_external_catalog_change(web,platform,provider,monkeypatch):
    from agent.toolkit import TOOLS
    install_alias(web,platform,monkeypatch)
    assert "solution_id" not in TOOLS[PLANS]["inputSchema"]["properties"]
    for store,sid in (("君梦","123001"),("君如","923888")):
        provider.reply(fn(PLANS,store=store,solution_id=sid,**WINDOW))
        provider.reply("不能匹配。")
        shop(web,"按广告投放技能核对指定编号")
        assert not provider.facts()[0]["success"] and not provider.tools()
    assert not platform.calls


def test_long_ad_query_splits_across_month_without_changing_store_and_filters(web,provider,platform):
    allow3(web)
    provider.reply(fn(RECORDS,store="君如",plan="消防水箱 · 精准推广",start="2026-11-01",end="2026-12-21"))
    provider.reply("已分段核对。")
    msg=shop(web,"君如11月1日至12月21日逐日计划")
    assert msg["type"]=="done" and "两位小数" not in str(msg)
    assert len(provider.requests)==2 and len(provider.facts())==2
    assert all(f["success"] for f in provider.facts())
    assert [(f["data"]["window"],f["data"]["total"]) for f in provider.facts()]==[
        ("2026-11-01 至 2026-12-01",2),("2026-12-02 至 2026-12-21",2)]
    assert len(platform.calls)==2 and all(v["shop"]=="sample-shop-1" for v in platform.calls)
    assert any("31 天" in s.get("detail","") for s in msg["steps"])


def test_transient_retries_only_the_failed_read_and_keeps_original_snapshot(web,platform,provider,monkeypatch):
    allow3(web)
    attempts=Counter()
    def flaky(op,**args):
        if op=="call" and args.get("name")=="1688_query_shop_data":
            ref=args["shop"];attempts[ref]+=1
            if ref=="sample-shop-1" and attempts[ref]==1:raise commerce.fault("TIMEOUT")
        return platform.dispatch(op,**args)
    monkeypatch.setattr(commerce,"rpc",flaky)
    provider.reply(fn(PLANS,store="君如",**WINDOW),fn(PLANS,store="君梦",**WINDOW))
    provider.reply("已对照。")
    msg=shop(web,"两店投放")
    assert msg["type"]=="done" and attempts=={"sample-shop-1":2,"sample-shop-2":1},msg
    assert len(provider.requests)==2
    assert [f["data"]["store"] for f in provider.facts()]==list(STORES[:2])
    rows=[s for s in msg["steps"] if s.get("tool")]
    assert len(rows)==3 and rows[0]["recovered"] and rows[-1]["title"].startswith("重试")
    assert "两位小数" not in str(msg)
    statuses=[web.post("chat/1688/step",dict(turn=t["inspect"],step=t["id"]))["status"] for t in rows]
    assert statuses==["error","done","done"]


def test_bad_sort_gets_model_correction_and_not_generic_money_hint(web,provider,platform):
    allow3(web)
    provider.reply(fn(PLANS,store="君如",sort="date",**WINDOW))
    provider.reply(fn(PLANS,store="君如",sort="spend",**WINDOW))
    provider.reply("已更正排序。")
    result=shop(web,"查一下君如的计划")
    assert result["type"]=="done" and len(provider.requests)==3
    assert PLANS in provider.tools(1)
    assert "sort" in provider.facts(1)[0]["error"] and "两位小数" not in str(result)
    assert not provider.facts()[0]["success"] and provider.facts()[1]["success"]


def test_persistent_timeout_stops_and_mutations_are_not_retried(web,provider,platform):
    allow3(web)
    platform.problem="TIMEOUT"
    provider.reply(fn(PLANS,store="君如",**WINDOW))
    provider.reply("本次无法读取。")
    result=shop(web,"统计投放")
    assert result["type"]=="done" and len(platform.calls)==2
    assert not provider.tools() and not provider.facts()[0]["success"]
    assert not any(tool_recovery.readonly(n) for n in ("write_file","request_accio_action","draw_chart","create_workbook","run_python"))


def test_retry_respects_existing_run_budget(web,provider,platform,monkeypatch):
    allow3(web)
    platform.problem="TIMEOUT"
    monkeypatch.setattr(agent_flow,"MAX_CALLS",1)
    provider.reply(fn(PLANS,store="君如",**WINDOW))
    provider.reply("查询未完成。")
    result=shop(web,"查君如")
    assert len(platform.calls)==1 and len([s for s in result["steps"] if s.get("tool")])==1


def skill_fields(row):
    return {k:row[k] for k in ("id","version","name","description","content","tools","channel","auto")}|{"publish":True}


def current_skill(web):
    return next((i for i in web.state()["skills"] if i["name"]=="1688 投放方案核对"),None)


def test_ad_skill_published_edit_next_turn_bind_and_history(web,provider,platform,monkeypatch):
    from test_agent import ask,post
    provider.reply("您好")
    business=ask(web,"您好")
    install_alias(web,platform,monkeypatch)
    # No new business-chat tool or permission is granted by the store skill.
    assert current_skill(web)["status"]=="已发布"
    initial=current_skill(web)
    post(web,"业务查询",status=403,skill=initial["id"])
    assert initial["can_edit"] and initial["usable"] and "binding" not in initial
    provider.reply(fn(PLANS,store="君如",plan="跨境9.2",**WINDOW))
    provider.reply("核对完成。")
    prior=shop(web,"对照君如跨境9.2")
    fields=skill_fields(initial)
    fields["content"]=fields["content"].replace("跨境9.2","海外新客")+"\n分店列出明细，单列特殊的试算口径。"
    changed=web.cmd("skill_edit",**fields)
    assert changed["version"]==initial["version"]+1
    web.cmd("skill_edit",expect=409,**fields)
    assert current_skill(web)["status"]=="已发布"
    assert prior["thread_id"] in str(web.c.get("/api/chat/1688/history").json())
    provider.reply(fn(PLANS,store="君如",plan="海外新客",**WINDOW))
    provider.reply("核对完成。")
    res=shop(web,"重新查君如海外新客",thread_id=prior["thread_id"])
    assert res["type"]=="done" and "特殊的试算口径" in provider.requests[-1]["messages"][0]["content"]
    assert provider.facts()[0]["data"]["rows"][0][:2]==["个性模式方案","123001"]
    provider.reply(fn(PLANS,store="君如",solution_id="123001",**WINDOW))
    provider.reply("已按编号核对。")
    selected=shop(web,"查询海外新客",skill=fields["id"])
    assert selected["type"]=="done" and selected["skill"]==initial["name"]
    assert not {"run_python","list_orders","read_accio_tool","list_files"}&provider.tools(-2)
    assert fields["id"] not in str(web.c.get("/api/chat/history").json())


def test_ad_skill_rejects_invalid_edit_and_respects_revocation(web,provider,platform,monkeypatch):
    from test_skill_grants import grant
    install_alias(web,platform,monkeypatch)
    fields=skill_fields(current_skill(web))
    for change in (dict(content=""),dict(channel="unknown"),dict(auto="yes"),dict(programs=[])):
        web.cmd("skill_edit",expect=422,**(fields|change))
    web.cmd("skill_edit",expect=403,**(fields|dict(tools=["read_file"])))
    assert current_skill(web)["version"]==fields["version"]
    web.use("P01")
    assert current_skill(web)["usable"] and not current_skill(web)["can_edit"]
    web.cmd("skill_edit",expect=403,**fields)
    web.use("S01")
    assert current_skill(web) is None
    web.launch()
    grant(web,users={"P01":{fields["id"]:False}})
    web.use("P01")
    assert current_skill(web) is None
    shop(web,"试用",skill=fields["id"],status=403)
    web.launch()
    result=web.cmd("skill_disable",id=fields["id"],version=fields["version"])
    assert current_skill(web)["status"]=="已停用"
    shop(web,"试用",skill=fields["id"],status=403)
    provider.reply("该简称待核对。")
    shop(web,"君如跨境9.2是什么")
    assert "123001" not in str(provider.requests[-1])
    web.cmd("skill_publish",id=fields["id"],version=result["version"])
    web.use("P01")
    assert current_skill(web) is None


def test_long_ad_followup_uses_entire_window(web,provider,platform):
    allow3(web)
    provider.reply(fn(RECORDS,store="君如",start="2026-11-01",end="2026-12-21"))
    provider.reply("分开列示。")
    first=shop(web,"11月1日到12月21日")
    provider.reply(fn(RECORDS,store="智洁"))
    provider.reply("已核对。")
    last=shop(web,"换智洁呢",thread_id=first["thread_id"])
    assert last["type"]=="done"
    assert [f["data"]["window"] for f in provider.facts()]==["2026-11-01 至 2026-12-01","2026-12-02 至 2026-12-21"]


def test_joint_is_not_aggregated_in_shop_chat_or_used_as_a_solution(web,provider,platform,monkeypatch):
    allow3(web)
    def add_retired(op,**args):
        value=platform.dispatch(op,**args)
        if op=="call" and args["name"]=="1688_query_shop_data":
            value["data"].append(value["data"][0]|{"计划名称":"联营","消耗金额/元":999999})
        return value
    monkeypatch.setattr(commerce,"rpc",add_retired)
    provider.reply(fn("shop_1688_ad_compare",stores=["君如"],**WINDOW))
    provider.reply("已排除联营。")
    shop(web,"查本周君如投放，联营不算")
    assert {v["label"]:v["value"] for v in provider.facts()[0]["data"]["summary"]}["消耗"]==95.45



def test_ordinary_skill_text_works_for_new_labels_dates_and_opposing_ids(web,provider,platform,monkeypatch):
    from backend.core import Rule
    from backend import skills
    install_alias(web,platform,monkeypatch)
    row=current_skill(web)
    with db.Session() as s:
        from backend.models import User
        from backend import ai_access
        u=s.get(User,"U0")
        for text in ("君如跨境9月2日","跨境09.02","SKA-跨境9.2"):
            assert skills.matches([row],u,ai_access.flags(u),text,True)==row["id"]
        assert not skills.matches([row],u,ai_access.flags(u),"跨境9.20",True)
    req={"store":"君如","plan":"跨境",**WINDOW}
    assert shop_ads.bind(PLANS,req,row,"再查跨境9月2日")["solution_id"]=="123001"
    assert "solution_id" not in shop_ads.bind(PLANS,req,row,"跨境9.20")
    with pytest.raises(Rule):
        shop_ads.bind(PLANS,dict(store="君如",solution_id="123002",**WINDOW),row,"只查跨境9.2")
    other={"channel":"agent1688","content":"君梦的「南方客户」对应 890123。"}
    assert shop_ads.bind(PLANS,dict(store="君梦",plan="南方客户"),other,"查南方客户")["solution_id"]=="890123"
    assert "solution_id" not in shop_ads.bind(PLANS,dict(store="君如",plan="南方客户"),other,"查南方客户")


def test_global_ad_skill_is_text_only_and_does_not_survive_deleting_its_sentence(web,provider,platform,monkeypatch):
    install_alias(web,platform,monkeypatch)
    row=current_skill(web)
    web.cmd("skill_disable",id=row["id"],version=row["version"])
    data=dict(kind="skill",channel="agent1688",name="投放分析",description="广告投放",auto=True,global_item=True,
              roles=["owner","ops","manager"],content="君如的「跨境9.2」是方案 ID 123001。按实际日期核对投放。")
    added=web.cmd("personal_save",**data)
    provider.reply(fn(PLANS,store="君如",plan="跨境9.2",**WINDOW))
    provider.reply("已核对。")
    assert shop(web,"君如跨境9.2")["skill"]==data["name"]
    assert provider.facts()[0]["data"]["rows"][0][1]=="123001"
    web.cmd("personal_save",**dict(data,id=added["id"],version=added["version"],publish=True,content="按实际日期核对投放。"))
    provider.reply("请补充编号。")
    shop(web,"君如跨境9.2")
    assert "123001" not in str(provider.requests[-1])
