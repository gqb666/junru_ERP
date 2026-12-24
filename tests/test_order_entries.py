"""First-entry vs. signing dates, delegation, and a bad closing message after verified MCP reads."""
from datetime import date,timedelta
import pytest

from backend import db,chat_model
from backend.core import day,Rule
from backend.models import Sale
from test_agent import ask,post,fn,provider
from test_business import order
from test_identity import agent
from test_chat_protocol import packet

TODAY=day()
EARLIER=(date.fromisoformat(TODAY)-timedelta(days=2)).isoformat()
DATES={"start":TODAY,"end":TODAY}
ENTRIES=dict(date_basis="entered",**DATES)


def add(web,n,amount="100.00",sales="S01",signed=EARLIER):
    record=order(number=f"ENTRY-{n}",name=f"测试登记单位{n}",signed_on=signed,owner_id=sales,
                 lines=[dict(product="方形",amount=amount)],amount=amount)
    return web.cmd("order",**record)["id"]


def read_access(web):
    return web.post("agent/token",dict(label="核实录单",days=1,allow_draft=False))["token"]


def two_orders(web):
    ids=[add(web,"甲","5000.00"),add(web,"乙","7500.00")]
    for key in ids:web.cmd("review",id=key,version=1,decision="approve")
    return ids


def test_two_registrations_by_owner_and_operator(web):
    ids=two_orders(web)
    # A preloaded order also has a timestamp today, but there was no registration.
    token=read_access(web)
    entry=agent(web,token,"list_orders",seller="林晓",**ENTRIES)
    assert entry["total"]==entry["approved_count"]==entry["delegated_count"]==2
    assert entry["entry_amount"]==entry["signed_amount"]=="12500.00"
    assert entry["self_entered_count"]==entry["unknown_operator_count"]==0
    assert {row["order_id"] for row in entry["items"]}==set(ids)
    for row in entry["items"]:
        assert row["signed_on"]==EARLIER and row["entered_on"]==TODAY
        assert row["entry_type"]=="他人代录" and len(row["entry_time"])==8
    assert agent(web,token,"list_orders",seller="林晓",entry_scope="operator",**ENTRIES)["total"]==0
    assert agent(web,token,"list_orders",seller_id="U0",entry_scope="operator",**ENTRIES)["total"]==2
    assert not any(i["order_id"] in ids for i in agent(web,token,"list_orders",**DATES)["items"])
    assert agent(web,token,"list_orders",date_basis="signed",**DATES)==agent(web,token,"list_orders",**DATES)
    assert agent(web,token,"list_orders",start=EARLIER,end=EARLIER,group_by="day")["approved_count"]>=2
    agent(web,token,"list_orders",422,entry_scope="operator",**ENTRIES)
    agent(web,token,"list_orders",422,entry_scope="operator",seller_id="S01",**DATES)
    agent(web,token,"list_orders",422,date_basis="invalid",**DATES)


def test_beijing_midnight_status_pagination_and_reentry(web):
    ids=[add(web,"UTC-1"),add(web,"UTC-2"),add(web,"UTC-3")]
    # Registration just before and just after midnight in Beijing.
    with db.Session.begin() as s:
        for oid,at in zip(ids,["2027-01-31T15:59:59+00:00","2027-01-31T16:00:00+00:00","2027-02-01T16:01:00+00:00"]):
            s.get(Sale,oid).created_at=at
    web.cmd("review",id=ids[0],version=1,decision="reject",reason="更正金额")
    web.cmd("review",id=ids[1],version=1,decision="reject",reason="签约日期有误")
    who=next(o for o in web.state()["orders"] if o["id"]==ids[1])
    web.cmd("order",**order(edit_id=ids[1],number=who["number"],customer_id=who["customer_id"],version=2))
    web.cmd("review",id=ids[1],version=3,decision="approve")
    token=read_access(web)
    a=agent(web,token,"list_orders",start="2027-02-01",end="2027-02-01",date_basis="entered")
    assert a["total"]==1 and a["items"][0]["order_id"]==ids[1] and a["items"][0]["entry_time"]=="00:00:00"
    args=dict(start="2027-01-31",end="2027-02-02",date_basis="entered",group_by="day")
    d=agent(web,token,"list_orders",**args)
    assert d["total"]==3 and d["pending_count"]==d["approved_count"]==d["rejected_count"]==1
    assert [g["label"] for g in d["groups"]]==["2027-01-31","2027-02-01","2027-02-02"]
    assert d["entry_amount"]=="100200.00" and d["signed_amount"]=="100000.00"
    page=agent(web,token,"list_orders",limit=1,offset=1,**args)
    assert page["total"]==3 and page["items"][0]["order_id"]==ids[1]
    assert agent(web,token,"list_orders",status="已退回",**args)["total"]==1


def test_only_visible_orders_are_counted(web):
    add(web,"二组",sales="S02")
    web.use("S01")
    own=add(web,"一组")
    token=read_access(web)
    entries=agent(web,token,"list_orders",**ENTRIES)
    assert entries["total"]==entries["self_entered_count"]==1 and entries["items"][0]["order_id"]==own
    assert entries["items"][0]["entry_type"]=="本人录入"
    assert agent(web,token,"list_orders",entry_scope="operator",seller="林晓",**ENTRIES)["total"]==1
    agent(web,token,"list_orders",404,seller_id="S02",**ENTRIES)
    web.use("F01")
    agent(web,read_access(web),"list_orders",403,**ENTRIES)


@pytest.mark.parametrize("last",["packet","normal","native","empty"])
def test_agent_uses_verified_entries_when_provider_cannot_finish(web,provider,last):
    ids=two_orders(web)
    provider.reply(fn("find_subjects",query="林晓"))
    provider.reply(fn("list_orders",seller="【销售1】",**ENTRIES))
    provider.reply(fn("list_orders",status="待审核",**ENTRIES),fn("list_orders",status="已退回",**ENTRIES))
    if last=="normal":provider.reply("名下共两笔，均为代录。")
    if last=="packet":provider.reply(*packet("list_orders",ENTRIES))
    if last=="native":provider.reply(chat_model.UnexpectedCalls({"list_orders"}))
    # Duplicate reads preserve capabilities. Invalid output can be repaired by
    # the provider once more before the verified local fallback is needed.
    if last!="normal":provider.reply(Rule("模型未返回可用内容",502,"EMPTY_COMPLETION"))
    result=ask(web,"林晓今天的录单信息",month="2027-09")
    assert [i["tool"] for i in result["steps"] if "tool" in i]==["find_subjects","list_orders"]
    assert all(step["status"]=="done" for step in result["steps"])
    assert {s["id"] for s in result["sources"] if s.get("kind")=="order"}==set(ids)
    assert "DSML" not in str(result)
    assert len(provider.requests)==(5 if last in ("packet","native") else 4)
    assert provider.tools(3)==provider.tools(0)
    final=provider.requests[-1]["messages"]
    if last=="native":
        assert not provider.tools()
        assert all(m["role"]!="tool" for m in final)
    else:
        assert [fact["tool"] for fact in provider.facts()]==["find_subjects","list_orders"]
    assert "12500.00" in str(final) and "他人代录" in str(final)
    assert "ENTRY-甲" not in str(provider.requests) and "测试登记单位" not in str(provider.requests)
    if last=="normal":
        assert result["body"]=="名下共两笔，均为代录。"
    else:
        assert all(t in result["body"] for t in ("MCP 查询结果","林晓","12,500 元","2 笔","他人代录","ENTRY-乙",EARLIER))
        cached=web.c.get("/api/chat/history").json()["threads"][0]["messages"][0]
        assert cached["answer"]==result["body"]


def test_wrong_basis_is_sent_back_to_model_and_does_not_return_false_zero(web,provider):
    two_orders(web)
    provider.reply(fn("find_subjects",query="林晓"))
    provider.reply(fn("list_orders",date_basis="signed",**DATES))
    provider.reply(fn("list_orders",**ENTRIES))
    provider.reply(packet("list_orders",ENTRIES))
    # The duplicate is skipped. The model can still continue with another tool.
    provider.reply(Rule("模型未返回可用内容",502,"EMPTY_COMPLETION"))
    result=ask(web,"林晓今天的录单信息")
    assert len(provider.requests)==5 and provider.tools()==provider.tools(0)
    assert "12,500 元" in result["body"]
    assert "date_basis=entered" in str(provider.requests[2]["messages"])
    assert not any("按签约日" in s["detail"] for s in result["steps"])


def test_real_zero_is_not_failed_and_not_requeried(web,provider):
    provider.reply(fn("find_subjects",query="林晓"))
    provider.reply(fn("list_orders",**ENTRIES))
    provider.reply(fn("list_orders",status="待审核",**ENTRIES),fn("list_orders",status="已退回",**ENTRIES))
    provider.reply(packet("list_orders",ENTRIES))
    provider.reply(Rule("模型未返回可用内容",502,"EMPTY_COMPLETION"))
    result=ask(web,"林晓今天的录单信息")
    assert "0 笔" in result["body"] and "首次录单" in result["body"]
    assert len([s for s in result["steps"] if s.get("tool")=="list_orders"])==1


def test_more_questions_keep_the_basis_and_can_switch_to_signing(web,provider):
    two_orders(web)
    provider.reply(fn("list_orders",seller="林晓",entry_scope="owner",**ENTRIES))
    provider.reply("两笔。")
    r=ask(web,"林晓今天的录单信息")
    provider.reply(fn("list_orders",entry_scope="operator"))
    provider.reply("本人录入 0 笔。")
    ask(web,"他自己录的呢？",thread_id=r["thread_id"])
    facts=provider.facts()[0]
    assert facts["success"] and facts["data"]["entry_scope"]=="operator" and facts["data"]["total"]==0
    provider.reply(fn("list_orders",date_basis="signed",**DATES))
    provider.reply("今天签约无记录。")
    ask(web,"那今天新签的呢？",thread_id=r["thread_id"])
    assert "entry_amount" not in provider.facts()[0]["data"]


def test_no_fabricated_result_on_conflict_or_unavailable_provider(web,provider):
    provider.reply(fn("list_orders",customer="未知客户",**ENTRIES))
    provider.reply(packet())
    provider.reply(packet())
    result=post(web,"未知客户的录单信息")
    assert result[-1]["type"]=="error" and "MCP 查询结果" not in str(result)
    provider.reply(fn("list_orders",seller="林晓",**ENTRIES))
    provider.reply(Rule("服务中断",502))
    result=post(web,"林晓今天的录单信息")
    assert result[-1]["type"]=="error" and "服务中断" in result[-1]["message"]


def test_exact_legacy_call_sequence_keeps_the_user_specified_basis(web,provider):
    two_orders(web)
    provider.reply(fn("find_subjects",query="林晓"))
    provider.reply(fn("list_orders",**DATES))
    provider.reply(fn("list_orders",status="待审核",**DATES),fn("list_orders",status="已退回",**DATES))
    provider.reply(*packet("list_orders",DATES))
    provider.reply(Rule("模型未返回可用内容",502,"EMPTY_COMPLETION"))
    result=ask(web,"林晓今天的录单信息")
    assert "12,500 元" in result["body"] and "他人代录 2 笔" in result["body"]
    assert [s["tool"] for s in result["steps"] if s.get("tool")]==["find_subjects","list_orders"]
    assert provider.facts(2)[1]["data"]["date_basis"]=="entered"
    assert not any(s["status"]=="error" for s in result["steps"])
