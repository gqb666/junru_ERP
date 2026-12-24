
"""Conversation integration. All completions use the fixture model; real MCP executes each call."""
from sqlalchemy import select
from backend import db
from backend.models import Draft,uid
from test_agent import provider,ask,post,fn
from test_skill_grants import grant
from test_permissions import apply


def history(web):
    return web.c.get('/api/chat/history').json()['threads']


def test_monthly_mcp_and_history(web,provider):
    before=web.state()
    provider.reply(fn("sales_summary",month="2027-09"))
    provider.reply("签约 486,000 元，还差 114,000 元。")
    result=ask(web,"2027年9月签约了多少？还差多少达标？",skill="monthly")
    facts=provider.facts()[0]["data"]
    assert facts["net_sales"]=="486000.00" and facts["sales_completion"]=="0.810000"
    assert result["skill"]=="销售月报" and result["sources"][0]["tool"]=="sales_summary"
    provider.reply(fn("sales_summary",month="2027-08"),fn("sales_summary",month="2027-09"))
    provider.reply("相比 8 月增加 96,000 元。")
    again=ask(web,"和8月比呢？",thread_id=result["thread_id"])
    assert [r["data"]["net_sales"] for r in provider.facts()]==["390000.00","486000.00"]
    assert len(again["sources"])==2
    h=history(web)
    assert len(h)==1 and len(h[0]["messages"])==2
    assert h[0]["messages"][0]["steps"]==result["steps"] and h[0]["messages"][0]["answer"]==result["body"]
    assert not web.state()["drafts"] and web.totals()==before["totals"]
    web.use("S02")
    assert not history(web)
    post(web,"再查一次",404,thread_id=result["thread_id"])
    web.post("chat/delete",dict(id=result["thread_id"]),404)
    web.launch()
    web.post("chat/delete",dict(id=result["thread_id"]))
    assert not history(web)
    with db.Session() as s:
        erased=list(s.scalars(select(Draft).filter_by(kind="chat_removed")))
        assert len(erased)==2 and all(not d.payload_enc and not d.model_name for d in erased)
    post(web,"再查一次",404,thread_id=result["thread_id"])


def test_chat_uses_only_assigned_model_and_authorized_tools(web,provider):
    for q,name,params,k,v in [
        ("2027年9月有多少有效询盘","inquiry_summary",{},"effective",5),
        ("9 月哪些合同需要运营核对","deal_queue",{},"pending",6),
        ("9月净到账","cash_summary",{},"net_received","328000.00"),
        ("9月有哪些订单","list_orders",{},"total",8),
        ("合同号 JR-2709-006","get_order",dict(external_no="JR-2709-006"),"net_amount","128000.00"),
        ("查客户 云川","search_customers",dict(query="云川"),"total",1)]:
        provider.reply(fn(name,**params))
        provider.reply("已核对。")
        result=ask(web,q)
        assert result["sources"][0]["tool"]==name and provider.facts()[0]["data"][k]==v
    provider.reply(fn("create_order_draft"))
    assert post(web,"帮我录单")[-1]["type"]=="error"
    assert not web.state()["drafts"] and web.totals()["pending"]==2
    web.use("P01")
    provider.reply("请联系销售。")
    assert not ask(web,"9月销售额")["sources"]
    assert "sales_summary" not in provider.tools()
    post(web,"9月销售额",403,skill="monthly")
    web.use("F01")
    provider.reply(fn("cash_summary"))
    provider.reply("收到了。")
    assert ask(web,"9月回款")["sources"][0]["tool"]=="cash_summary"


def test_revocation_and_personal_grants(web,provider):
    web.use("S01")
    provider.reply(fn("sales_summary"))
    provider.reply("9 月目标。")
    result=ask(web,"9月销售目标")
    web.launch()
    grant(web,users={"S01":{"query":False,"external":True}})
    web.use("S01")
    assert not history(web)
    provider.reply("我可以帮你整理文案。")
    assert not ask(web,"你好")["sources"] and not provider.tools()
    web.launch()
    grant(web,users={"S01":{"chat":False}})
    web.use("S01")
    assert web.c.get("/api/chat/history").status_code==403
    post(web,"9 月签约",403,thread_id=result["thread_id"])
    web.launch()
    apply(web,"sales",cash="hidden")
    grant(web,users={"S01":{"cash":True}});web.use("S01")
    post(web,"9月净到账",403,skill="cash")


def test_custom_skill_lifecycle_and_retry(web,provider):
    item=web.cmd("skill_create",name="新月度总结",content="按月列出已审合同总额。",description="查销售",tools=["sales_summary"])
    key=item["id"]
    post(web,"统计当月",403,skill=key)
    provider.reply(fn("sales_summary"))
    provider.reply("测试回答")
    assert ask(web,"9月",skill="test:"+key)["body"]=="测试回答"
    assert "按月列出已审合同总额" in str(provider.requests[0]) and "sales_summary" in provider.tools(0)
    web.cmd('skill_publish',id=key,version=1)
    grant(web,users={"S01":{key:True}})
    web.use("S01")
    nonce=uid()
    provider.reply("已应用")
    assert ask(web,"9月",skill=key,key=nonce)["skill"]=="新月度总结"
    post(web,"9月",409,skill=key,key=nonce)
    web.launch()
    web.cmd("skill_delete",id=key,version=2)
    web.use("S01")
    post(web,"9月",403,skill=key)
    assert not history(web)
