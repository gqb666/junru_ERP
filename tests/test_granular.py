"""Scope, allocations, and cross-period reconciliation. Isolated model-selected MCP calls only."""
from backend import db
from backend.models import Allocation,Payment,Customer,Change
from test_agent import provider,ask,post,fn
from test_identity import agent

Q="云川环保科技的订单情况，以及回款情况"
PERIOD="2027-09"


def tools(result):
    return [item["tool"] for item in result["steps"] if item.get("tool")]


def test_never_substitute_global_totals_for_unknown_names_or_ids(web,provider):
    for text in ("何元安的订单情况，以及回款情况","查一下何元安的回款","客户何元安的订单","订单和回款，客户何元安"):
        provider.reply(fn("list_orders",subject="何元安"))
        provider.reply("请核对客户名称。")
        reply=ask(web,text)
        assert not reply["sources"] and not provider.facts()[0]["success"]
        assert "486000.00" not in str(provider.facts()) and "328000.00" not in str(provider.facts())
    post(web,"订单情况",409,target=dict(kind="customer",id="missing"))


def test_duplicate_and_cross_role_names_require_clarification(web,provider):
    with db.Session.begin() as s:
        s.add(Customer(id="C88",name="云川环保科技",owner_id="S02",team="二组",source="1688",acquired_on="2027-09-11"))
        s.add(Customer(id="C89",name="林晓",owner_id="S01",team="一组",source="百度",acquired_on="2027-09-12"))
    provider.reply(fn("list_orders",subject="林晓"))
    provider.reply("请问指销售还是客户？")
    res=ask(web,"林晓的订单情况")
    assert {r["kind"] for r in provider.facts()[0]["candidates"]}=={"销售","客户"}
    assert not res["sources"]
    provider.reply(fn("list_orders",seller="林晓"))
    provider.reply("销售林晓。")
    ask(web,"销售林晓的订单情况")
    assert provider.facts()[0]["data"]["total"]==8
    token=web.post("agent/token",dict(label="候选",days=1,allow_draft=False))["token"]
    agent(web,token,"list_orders",409,month=PERIOD,customer="云川环保科技")
    assert agent(web,token,"find_subjects",query="云川环保科技")["total"]==2


def test_sellers_only_see_balances_finance_only_receipts(web,provider):
    web.use("S01")
    provider.reply(fn("list_orders",customer="云川环保科技"))
    provider.reply("回款明细没有权限。")
    seller=ask(web,Q)
    assert "list_payments" not in provider.tools(0)
    assert provider.facts()[0]["data"]["collected_to_date"]=="48000.00"
    assert "EX-R09" not in str(seller) and not any(r.get("kind")=="receipt" for r in seller["sources"])
    web.use("S02")
    provider.reply(fn("list_orders",customer="云川环保科技"))
    provider.reply("未找到对应客户。")
    assert not ask(web,Q)["sources"] and not provider.facts()[0]["success"]
    web.use("F01")
    provider.reply(fn("list_payments",customer="云川环保科技"))
    provider.reply("到账 48,000 元。")
    fin=ask(web,Q)
    assert tools(fin)==["list_payments"] and "128000" not in str(provider.facts())
    assert all(r.get("kind")=="receipt" for r in fin["sources"])


def test_split_receipts_refund_and_changes_by_date(web,provider):
    # Shared payment has 12k for C08, 3k for another customer and 5k not allocated.
    with db.Session.begin() as s:
        s.add(Payment(id="mix",number="MIX-01",posted_on="2027-10-05",payer="公共付款方",amount=2000000,actor_id="F01"))
        s.flush()
        s.add_all([Allocation(payment_id="mix",sale_id=key,amount=v,actor_id="F01") for key,v in (("O09",1200000),("O08",300000))])
        s.add(Payment(id="back",number="BACK-01",posted_on="2027-10-06",payer="公共付款方",amount=-200000,actor_id="F01",original_id="mix"))
        s.flush()
        s.add(Allocation(payment_id="back",sale_id="O09",amount=-200000,actor_id="F01"))
        s.add(Change(sale_id="O09",amount=-300000,effective_on="2027-10-10",actor_id="L01",reason="核减",lines=[dict(product="方形",net=-300000)]))
    token=web.post("agent/token",dict(label="日期与分摊",days=1,allow_draft=False))["token"]
    def query(name,**args):return agent(web,token,name,**args)
    scoped=dict(month="2027-10",customer_id="C08")
    p=query("list_payments",**scoped)
    assert (p["received"],p["refunds"],p["net_received"],p["unassigned"])==("12000.00","2000.00","10000.00","0.00")
    assert "O08" not in str(p)
    from decimal import Decimal
    by_client=query("cash_summary",month="2027-10",group_by="customer")
    assert by_client["group_total"]==3
    assert sum(Decimal(r["net_received"]) for r in by_client["groups"])==Decimal("18000.00")
    assert sum(r["total"] for r in by_client["groups"])==4 and by_client["total"]==2
    by_day=query("cash_summary",month="2027-10",group_by="day")
    assert [(r["label"],r["net_received"]) for r in by_day["groups"]]==[("2027-10-05","20000.00"),("2027-10-06","-2000.00")]
    assert query("list_payments",month="2027-10",payer="公共付款方")["net_received"]=="18000.00"
    assert query("cash_summary",month="2027-10",kind="未分配")["net_received"]=="5000.00"
    assert query("get_payment",number="MIX-01",**scoped)["amount"]=="12000.00"
    assert query("list_orders",**scoped)["total"]==0
    assert query("receivables",**scoped)["receivable"]=="67000.00"
    assert query("get_order",order_id="O09",end="2027-10-04")["receivable"]=="80000.00"
    assert query("get_order",order_id="O09",end="2027-10-05")["receivable"]=="68000.00"
    month=query("sales_summary",**scoped)
    assert month["net_sales"]=="-3000.00" and month["allocated_cash"]=="10000.00"
    assert month["sales_target"] is None and month["receivable_end"]=="67000.00"
    provider.reply(fn("list_orders",customer="云川环保科技"),fn("list_payments",customer="云川环保科技"))
    provider.reply("本期没有符合条件的订单，净到账 10,000 元。")
    lead=ask(web,Q,month="2027-10")
    assert "10,000 元" in lead["body"] and "没有符合条件的订单" in lead["body"]
    assert provider.facts()[0]["data"]["total"]==0 and provider.facts()[1]["data"]["net_received"]=="10000.00"
    provider.reply(fn("receivables"))
    provider.reply("未收 67,000 元。")
    owing=ask(web,"还有哪些未收？",month="2027-10",thread_id=lead["thread_id"])
    assert provider.facts()[0]["data"]["receivable"]=="67000.00"
    assert "67,000 元" in owing["body"] and tools(owing)==["receivables"]
    assert query("sales_summary",month=PERIOD)["net_sales"]=="486000.00"


def test_catalog_reflects_token_scope_and_revocation(web):
    def available(tok,status=200):
        resp=web.c.post("/api/v1/agent/catalog",json={},headers={"Authorization":"Bearer "+tok})
        assert resp.status_code==status,resp.text[:100]
        return resp.json().get("tools",[])
    owner=web.post("agent/token",dict(label="只读",days=1,allow_draft=False))
    visible=available(owner["token"])
    assert set(visible)=={t["id"] for t in web.state()["mcp_catalog"] if t["mode"]=="业务查询"}
    from agent.extended_schemas import REPORTS
    assert len(visible)==14+len(REPORTS) and "create_order_draft" not in visible
    web.cmd("revoke_token",id=owner["id"])
    assert not available(owner["token"],401)
    web.use("F01")
    cash=web.post("agent/token",dict(label="财务",days=1,allow_draft=False))
    assert set(available(cash["token"]))=={"list_payments","cash_summary","get_payment","list_allocations","cash_balance","list_cash_pool"}
    assert set(available(cash["token"]))=={t["id"] for t in web.state()["mcp_catalog"] if t["mode"]=="业务查询"}
    agent(web,cash["token"],"list_orders",403,month=PERIOD)



def test_grouped_queries_and_channel_filters(web):
    t=web.post("agent/token",dict(label="按组",days=1,allow_draft=False))["token"]
    def call(tool,**a):return agent(web,t,tool,month=PERIOD,**a)
    assert call("list_orders",category="复购")["total"]==1
    assert call("list_orders",group_by="seller")["groups"][0]["total"]==8
    assert sum(g["approved_count"] for g in call("list_orders",group_by="day")["groups"])==6
    assert sum(g["total"] for g in call("list_orders",group_by="status")["groups"])==8
    assert call("sales_summary",online=True)["sales_target"] is None
    assert call("list_orders",online=False)["total"]==sum(
        o["channel"]=="线下开发" and o["signed_on"][:7]==PERIOD for o in web.state()["orders"])

    assert call("cash_summary",group_by="seller")["groups"][0]["net_received"]=="328000.00"


def test_date_ranges_pagination_and_funnel(web,provider):
    for question,tool,args,key,v in [
        ("2027年9月26日的订单","list_orders",dict(start="2027-09-26",end="2027-09-26"),"signed_amount","128000.00"),
        ("2027-09-26至2027-09-28的回款明细","list_payments",dict(start="2027-09-26",end="2027-09-28"),"net_received","48000.00"),
        ("9月按渠道统计销售额","sales_summary",dict(group_by="channel"),"net_sales","486000.00"),
        ("9月按店铺统计询盘","inquiry_summary",dict(group_by="store"),"effective",5),
        ("9月重复询盘明细","list_inquiries",dict(status="重复"),"total",1),
        ("9月成交明细","list_deals",{},"total",6),
        ("云川环保科技的跟进记录","customer_followups",dict(customer="云川环保科技"),"total",0),
        ("流水号 EX-R09","get_payment",dict(number="EX-R09"),"amount","48000.00"),
        ("近三个月销售额按月汇总","sales_summary",dict(start="2027-07-01",end="2027-09-30",group_by="month"),"net_sales","876000.00"),
    ]:
        provider.reply(fn(tool,**args))
        provider.reply("已查询。")
        result=ask(web,question)
        assert tools(result)==[tool] and provider.facts()[0]["data"][key]==v,question
    provider.reply(fn("list_orders",limit=2))
    provider.reply("前两笔。")
    first=ask(web,"9月前2笔订单")
    provider.reply(fn("list_orders",limit=2,offset=2))
    provider.reply("下一页。")
    second=ask(web,"下一页",thread_id=first["thread_id"])
    assert not {s["id"] for s in first["sources"]}&{s["id"] for s in second["sources"]}


def test_repeated_model_call_is_deduplicated(web,provider):
    for _ in range(2):provider.reply(fn("list_orders",customer="云川环保科技"))
    provider.reply("已核对。")
    result=ask(web,Q)
    assert sum(s.get("tool")=="list_orders" and "已审" in s["detail"] for s in result["steps"])==1
    assert len(provider.requests) == 3 and provider.tools() == provider.tools(0)
    assert len(provider.facts()) == 1 and provider.facts()[0]["tool"] == "list_orders"


def test_model_cannot_switch_to_another_customer_silently(web,provider):
    provider.reply(fn("list_orders",customer="云川环保科技"))
    provider.reply(fn("list_payments",customer="新禾食品工业"))
    provider.reply("不能更换对象。")
    result=ask(web,Q)
    assert not provider.facts()[1]["success"]
    assert not any(r.get("kind")=="receipt" for r in result["sources"])
