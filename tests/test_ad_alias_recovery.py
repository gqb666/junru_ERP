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
    skill_id=current_skill(web)["id"]
    provider.reply(fn(PLANS,store="君如",plan="跨境9.2",**WINDOW))
    provider.reply("按已返回日期核对。")
    msg=shop(web,"核对君如的SKA-跨境9.2，不算联营",skill=skill_id)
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
    prior=shop(web,"对照君如跨境9.2",skill=initial["id"])
    fields=skill_fields(initial)
    fields["content"]=fields["content"].replace("跨境9.2","海外新客")+"\n分店列出明细，单列特殊的试算口径。"
    changed=web.cmd("skill_edit",**fields)
    assert changed["version"]==initial["version"]+1
    web.cmd("skill_edit",expect=409,**fields)
    assert current_skill(web)["status"]=="已发布"
    assert prior["thread_id"] in str(web.c.get("/api/chat/1688/history").json())
    provider.reply(fn(PLANS,store="君如",plan="海外新客",**WINDOW))
    provider.reply("核对完成。")
    res=shop(web,"重新查君如海外新客",thread_id=prior["thread_id"],skill=initial["id"])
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
    assert shop(web,"君如跨境9.2",skill=added["id"])["skill"]==data["name"]
    assert provider.facts()[0]["data"]["rows"][0][1]=="123001"
    web.cmd("personal_save",**dict(data,id=added["id"],version=added["version"],publish=True,content="按实际日期核对投放。"))
    provider.reply("请补充编号。")
    shop(web,"君如跨境9.2",skill=added["id"])
    assert "123001" not in str(provider.requests[-1])

MATRIX="shop_1688_ad_matrix"
SOLUTIONS="shop_1688_ad_solutions"
SHEET="请你按照表格要求依次填写三个店铺，分别为：君如、智洁、君梦"


def template_skill(web,platform,*,auto=True,roles=None):
    allow3(web)
    platform.ska_examples=True
    data=dict(kind="skill",channel="agent1688",name="投放核对",description="核对投放与广告花费",
              auto=auto,global_item=True,roles=roles or ["owner","ops","manager"],
              content="君如的「跨境9.2」是方案 ID 123001，2026-09-01 创建，2026-09-02 开始。\n"
                      "君如的「SKA-个性化解决方案」是方案 ID 123002，2026-08-31 开始。\n"
                      "本段说明不能由图片触发。")
    return data,web.cmd("personal_save",**data)


def facts_by_label(row):
    return {item["label"]:item["value"] for item in row["summary"]}


@pytest.mark.parametrize("role",["U0","P01","B01"])
def test_template_question_without_alias_gets_split_rows_before_pagination(web,platform,provider,role):
    template_skill(web,platform)
    web.use(role)
    provider.reply(fn(MATRIX,stores=["君如","智洁","君梦"],**WINDOW))
    provider.reply("已核对。")
    answer=shop(web,SHEET)
    assert answer["type"]=="done" and answer["skill"]==""
    assert "本段说明不能由图片触发" not in str(provider.requests)
    data=provider.facts()[0]["data"]
    items={row[2]:row for row in data["rows"] if row[0]=="1688君如"}
    assert set(items)=={"跨境9.2","SKA-个性化解决方案"}
    assert items["跨境9.2"][4:12]==[630,3500,105,.03,6,21,.2,30]
    assert items["SKA-个性化解决方案"][4:12]==[420,3500,42,.012,10,7,.16666667,60]
    assert not any("跨境" in str(row) for row in data["rows"] if row[0]!="1688君如")
    summaries=facts_by_label(data)
    assert "123001" in summaries["君如 · 跨境9.2"] and "询盘转化率 20.00%" in summaries["君如 · 跨境9.2"]
    assert "123002" in summaries["君如 · SKA-个性化解决方案"]
    assert sum(row[4] for row in data["rows"])==pytest.approx(summaries["消耗"])
    assert sum(row[9] for row in data["rows"])==summaries["询盘"]
    assert "不能由图片" not in str(data) and "900" not in summaries["君如 · 跨境9.2"]
    step=next(s for s in answer["steps"] if s.get("tool")==MATRIX)
    snapshot=web.post("chat/1688/step",dict(turn=step["inspect"],step=step["id"]))
    assert snapshot["result"]["rows"]==data["rows"] and "已核对方案编号" in step["summary"]


def test_template_reuses_evidence_for_pages_summaries_and_targeted_lookups(web,platform,provider):
    template_skill(web,platform)
    provider.reply(fn(PLANS,store="君如",limit=1,**WINDOW),
                   fn(SOLUTIONS,store="君如",**WINDOW),
                   fn("shop_1688_ad_compare",stores=["君如"],**WINDOW))
    provider.reply(fn(PLANS,store="君如",limit=1,offset=1,**WINDOW),
                   fn(RECORDS,store="君如",**WINDOW),
                   fn(PLANS,store="君如",plan="SKA-跨境9.2",**WINDOW))
    provider.reply("完成。")
    result=shop(web,SHEET)
    assert result["type"]=="done"
    pages,groups,comparison,more,daily,one=[f["data"] for f in provider.facts()]
    for d in (pages,groups,comparison,more,daily):
        totals=facts_by_label(d)
        assert totals["消耗"]==1050 and totals["点击"]==147 and totals["询盘"]==28
        assert "630.00" in totals["君如 · 跨境9.2"] and "420.00" in totals["君如 · SKA-个性化解决方案"]
    assert pages["rows"][0][0]=="跨境9.2" and more["rows"][0][0]=="SKA-个性化解决方案"
    assert {r[0] for r in groups["rows"]}=={"跨境9.2","SKA-个性化解决方案"}
    assert daily["total"]==14 and comparison["rows"][0][-3]=="跨境9.2"
    assert one["action"]=="ad_solution_detail" and one["rows"][0][1]=="123001"
    assert one["rows"][0][3:]==[630,105,6,21,.2,30]
    paths=[c["args"]["apiPath"] for c in platform.calls if c["name"]=="1688_query_shop_data"]
    assert Counter(paths)=={"/ad/customer":1,"/ad/crowd":1}
    provider.reply(fn(MATRIX,stores=["君如"],**WINDOW))
    provider.reply("已再次复查。")
    shop(web,SHEET,thread_id=result["thread_id"])
    assert len([c for c in platform.calls if c["name"]=="1688_query_shop_data"])==4


@pytest.mark.parametrize("aliases",[False,True])
def test_plan_rows_shared_by_all_stores_across_views_filters_and_pages(web,platform,provider,aliases):
    if aliases:template_skill(web,platform)
    else:
        allow3(web)
        platform.ska_examples=True
    provider.reply(fn(MATRIX,stores=list(STORES),**WINDOW),fn("shop_1688_ad_compare",**WINDOW))
    provider.reply(fn(SOLUTIONS,store="智洁",**WINDOW),fn(PLANS,store="君梦",limit=1,**WINDOW))
    provider.reply(fn(PLANS,store="1688君梦",limit=1,offset=1,**WINDOW),
                   fn(PLANS,store="君梦",plan="保温工程 · 场景推广",**WINDOW),
                   fn(RECORDS,store="智洁",**WINDOW))
    provider.reply("三店已核对。")
    result=shop(web,SHEET)
    assert result["type"]=="done"
    matrix,comparison,solutions,first,second,filtered,detail=[r["data"] for r in provider.facts()]
    assert matrix["summary"]==comparison["summary"]
    assert solutions["store"]==detail["store"]=="1688智洁"
    assert solutions["total"]==1 and detail["total"]==3
    assert first["total"]==second["total"]==3 and first["next_offset"]==second["offset"]==1
    assert first["rows"][0][3]!=second["rows"][0][3]
    assert filtered["total"]==1 and filtered["rows"][0][0]=="保温工程 · 场景推广"
    assert not any(x in str(provider.facts()) for x in ("sensitive","13800000000"))
    counts=Counter((c["shop"],c["args"]["apiPath"]) for c in platform.calls)
    expected=Counter((f"sample-shop-{i}","/ad/customer") for i in (1,2,3))
    if aliases:expected["sample-shop-1","/ad/crowd"]+=1
    assert counts==expected
    provider.reply(fn(MATRIX,stores=["智洁"],**WINDOW))
    provider.reply("已按新请求核对。")
    shop(web,"智洁再核查一次",thread_id=result["thread_id"])
    assert len(platform.calls)==sum(expected.values())+1


def test_no_alias_fetches_attribution_only_on_explicit_solution_lookup(web,platform,provider):
    allow3(web)
    platform.ska_examples=True
    provider.reply(fn(PLANS,store="君如",**WINDOW))
    provider.reply(fn(PLANS,store="君如",solution_id="123001",**WINDOW),
                   fn(RECORDS,store="君如",solution_id="123001",**WINDOW))
    provider.reply(fn(SOLUTIONS,store="君如",**WINDOW))
    provider.reply("已核对编号。")
    result=shop(web,"君如核对方案 123001 的消耗和逐日记录，另查所有方案。")
    assert result["type"]=="done"
    plans,one,daily,solutions=[r["data"] for r in provider.facts()]
    assert plans["total"]==solutions["total"]==1 and daily["total"]==7
    assert one["rows"][0][1]=="123001" and one["rows"][0][3]==630
    assert "123001" not in str(solutions) and "123002" not in str(provider.facts())
    assert [c["args"]["apiPath"] for c in platform.calls]==["/ad/customer","/ad/crowd"]


def test_plans_never_reuse_changed_authorization(web,platform):
    from backend.core import Rule
    from test_commerce import screen,share
    allow3(web)
    store=STORES[0]
    view=shop_ads.PlanReports({},{})
    link=commerce.authorized(store,False,True)
    dates=shop_ads.sa.between(WINDOW)
    assert view.fetch(store,link,*dates)[0]
    web.post("commerce/manage",dict(decision="share",store=store,version=screen(web)["version"],shared=False))
    with pytest.raises(Rule) as stale:view.fetch(store,link,*dates)
    assert stale.value.code=="CONFLICT"
    with pytest.raises(Rule) as hidden:view.run("ad_plans",dict(store=store,**WINDOW))
    assert hidden.value.code=="SHOP_AUTH_REQUIRED"
    share(web,store)
    assert view.run("ad_plans",dict(store=store,**WINDOW))["total"]==3
    assert len(platform.calls)==2
    current=commerce.authorized(store,False,True)
    platform.generation="changed"
    with pytest.raises(Rule) as changed:view.fetch(store,current,*dates)
    assert changed.value.code=="CONFLICT"


def test_plan_only_breakdowns_never_replace_item_or_keyword_reads(web,platform):
    allow3(web)
    view=shop_ads.PlanReports({},{})
    args=dict(store="君梦",**WINDOW)
    assert view.run("ad_plans",args)["total"]==3
    assert view.run("ad_trend",args)["total"]==1
    assert view.run("ad_waste",args)["total"]==1
    assert view.run("ad_waste",args|dict(dimension="item"))["total"]==0
    assert view.run("ad_waste",args|dict(dimension="keyword"))["total"]==0
    assert Counter(c["args"]["apiPath"] for c in platform.calls)=={
        "/ad/customer":1,"/ad/item":2,"/ad/item/searchKeyword":2}


def test_concurrent_same_window_reads_share_a_fetch_without_blocking_other_dates(web,platform,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    allow3(web)
    view=shop_ads.PlanReports({},{})
    store=STORES[0]
    link=commerce.authorized(store,False,True)
    start,end=shop_ads.sa.between(WINDOW)
    started,release=Event(),Event()
    original=shop_ads.sa.ad_read
    def pause(binding,kind,args,a,b):
        if a==start:
            started.set()
            assert release.wait(6)
        return original(binding,kind,args,a,b)
    monkeypatch.setattr(shop_ads.sa,"ad_read",pause)
    with ThreadPoolExecutor(max_workers=3) as workers:
        first=workers.submit(view.fetch,store,link,start,end)
        try:
            assert started.wait(3)
            same=workers.submit(view.fetch,store,link,start,end)
            other=workers.submit(view.fetch,store,link,end,end)
            assert other.result(3)[0][0]["统计时间"]=="20261221"
        finally:release.set()
        assert same.result()[0] is first.result()[0]
    assert len(platform.calls)==2


def test_retry_attribution_does_not_repeat_successful_plan_read(web,platform,provider,monkeypatch):
    template_skill(web,platform)
    counts=Counter()
    def flaky(op,**data):
        if op=="call" and data.get("name")=="1688_query_shop_data":
            path=data["args"]["apiPath"]
            counts[path]+=1
            if path=="/ad/crowd" and counts[path]==1:raise commerce.fault("TIMEOUT")
        return platform.dispatch(op,**data)
    monkeypatch.setattr(commerce,"rpc",flaky)
    provider.reply(fn(PLANS,store="君如",**WINDOW))
    provider.reply("已核对。")
    result=shop(web,SHEET)
    assert result["type"]=="done" and "君如 · 跨境9.2" in facts_by_label(provider.facts()[0]["data"])
    assert counts=={"/ad/customer":1,"/ad/crowd":2}


def test_template_does_not_import_unassigned_disabled_or_business_skills(web,platform,provider):
    from test_agent import ask
    _,row=template_skill(web,platform,roles=["owner"])
    web.use("P01")
    provider.reply(fn(PLANS,store="君如",**WINDOW))
    provider.reply("普通报表。")
    shop(web,SHEET)
    assert "跨境9.2" not in str(provider.facts())
    web.launch()
    provider.reply(fn(PLANS,store="君如",**WINDOW))
    provider.reply("普通报表。")
    ask(web,SHEET)
    assert "跨境9.2" not in str(provider.facts())
    from test_agent_space import change
    change(web,row,"skill","disable")
    provider.reply(fn(MATRIX,stores=["君如"],**WINDOW))
    provider.reply("技能已停用。")
    shop(web,SHEET)
    assert "123001" not in str(provider.facts())
    assert not any(c["args"]["apiPath"]=="/ad/crowd" for c in platform.calls if c["name"]=="1688_query_shop_data")


def test_template_manual_only_and_bound_profile(web,platform,provider):
    from test_agent_space import AGENT,save
    _,skill=template_skill(web,platform,auto=False)
    profile=save(web,AGENT|dict(channel="agent1688",skills=[skill["id"]]))
    for params,matched in [({},False),({"profile":profile["id"]},True),({"skill":skill["id"]},True)]:
        provider.reply(fn(SOLUTIONS,store="君如",**WINDOW))
        provider.reply("已核实。")
        shop(web,SHEET,**params)
        assert ("123001" in str(provider.facts()))==matched


def test_template_incomplete_identity_keeps_unknown_and_totals_separate(web,platform,provider,monkeypatch):
    install_alias(web,platform,monkeypatch)
    provider.reply(fn(SOLUTIONS,store="君如",**WINDOW))
    provider.reply("部分日期已核实。")
    result=shop(web,SHEET)
    data=provider.facts()[0]["data"]
    totals=facts_by_label(data)
    assert totals["消耗"]==126 and totals["询盘"]==3
    assert "1/7 天" in totals["君如 · 跨境9.2"] and "20.00" in totals["君如 · 跨境9.2"]
    assert "2026-12-21" in totals["君如 · 待归属"]
    assert {row[0]:row[3] for row in data["rows"]}=={"跨境9.2":20,"SKA-个性化解决方案":100,"个性模式方案（待归属）":6}
    assert result["type"]=="done"


def test_ambiguous_shop_or_alias_can_never_be_automatically_assigned():
    text="君如与君梦的「同名」是方案 ID 123001。没有店铺的「试投」方案 ID 123002。君如「冲突」是方案 ID 123003。"
    text+="君如「冲突」是方案 ID 123004。智洁「调整」是方案 ID 123006。君梦「秋季」对应 123005。"
    text+="君如「额外产品」的商品ID：123009。君如「预算」：123456。"
    assert shop_ads.mappings(shop_ads.declarations(text,STORES))=={"智洁":{"123006":"调整"},"君梦":{"123005":"秋季"}}

def test_audience_unavailable_keeps_unassigned_rows_without_duplicating_cost(web,platform,provider,monkeypatch):
    template_skill(web,platform)
    def offline(op,**data):
        if op=="call" and data.get("args",{}).get("apiPath")=="/ad/crowd":
            return dict(success=False,errorMsg="no report today")
        return platform.dispatch(op,**data)
    monkeypatch.setattr(commerce,"rpc",offline)
    provider.reply(fn(MATRIX,stores=["君如"],**WINDOW))
    provider.reply("该店的同名方案缺少编号。")
    result=shop(web,SHEET)
    data=provider.facts()[0]["data"]
    assert data["total"]==1 and data["rows"][0][2]=="个性模式方案（待归属）"
    assert facts_by_label(data)["消耗"]==1050 and "君如 · 待归属" in facts_by_label(data)
    assert "123001" not in str(data) and "123002" not in str(data)
    assert any("部分方案待归属" in step.get("summary","") for step in result["steps"])


def test_revoke_auto_skill_while_reading_prevents_release_of_previous_numbers(web,platform,provider,monkeypatch):
    from test_agent_space import reference
    from backend import agent_space
    from backend.models import User
    _,item=template_skill(web,platform)
    def revoke(op,**data):
        if op=="call" and data.get("args",{}).get("apiPath")=="/ad/crowd":
            with db.write() as (s,ws):
                agent_space.change(s,s.get(User,"U0"),dict(kind="skill",action="disable",**reference(item)))
        return platform.dispatch(op,**data)
    monkeypatch.setattr(commerce,"rpc",revoke)
    provider.reply(fn(PLANS,store="君如",**WINDOW))
    outcome=shop(web,SHEET)
    assert outcome["type"]=="error" and len(provider.requests)==1
    assert "123001" not in str(provider.requests)+str(outcome)
    assert not web.c.get("/api/chat/1688/history").json()["threads"]


def test_filter_by_alias_or_platform_name_is_scoped_to_matching_store(web,platform,provider):
    template_skill(web,platform)
    provider.reply(fn(SOLUTIONS,store="君如",solution="SKA-跨境09.02",**WINDOW),
                   fn(PLANS,store="君如",plan="个性模式方案",**WINDOW),
                   fn(SOLUTIONS,store="智洁",solution="SKA-跨境09.02",**WINDOW))
    provider.reply("按各自范围核对。")
    result=shop(web,SHEET)
    assert result["type"]=="done"
    single,both,other=[r["data"] for r in provider.facts()]
    assert single["total"]==1 and facts_by_label(single)["消耗"]==630 and "123002" not in str(single)
    assert both["total"]==2 and facts_by_label(both)["消耗"]==1050
    assert other["total"]==0 and "123001" not in str(other)
