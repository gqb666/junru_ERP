"""Read-only provider packet handling and scoped annual queries, using synthetic records."""
import json
import pytest
from sqlalchemy import select
from backend import config, db, agent_context, agent_flow
from backend.chat_protocol import ModelContent, ProtocolError
from backend.models import Draft, Customer
from test_agent import ask, fn, post, provider


def packet(name="cash_summary", args=None, tag="calls"):
    chunks = [f'<｜DSML｜{tag}><｜DSML｜invoke name="{name}">']
    for k,v in (args or {}).items():
        flag = "true" if isinstance(v, str) else "false"
        chunks.append(f'<｜DSML｜parameter name="{k}" string="{flag}">{v}</｜DSML｜parameter>')
    return "".join(chunks) + f'</｜DSML｜invoke></｜DSML｜{tag}>'


def history(web):
    return web.c.get("/api/chat/history").json()["threads"]


@pytest.mark.parametrize("mode", ["native", "dsml", "duplicate", "omitted"])
def test_customer_year_after_masked_search(web,provider,monkeypatch,mode):
    for module in (agent_context,agent_flow):
        monkeypatch.setattr(module, "day", lambda: "2027-12-20")
    provider.reply(fn("find_subjects", query="云川环保科技"))
    args=dict(start="2027-01-01", end="2027-12-31")
    if mode!="omitted":
        args.update(customer="【客户1】",subject="云川环保科技")
    if mode=="dsml":provider.reply(*packet(args=args))
    elif mode=="duplicate":provider.reply(packet(args=args),fn("cash_summary",**args))
    else:provider.reply(fn("cash_summary",**args))
    provider.reply("【客户1】今年净回款 4.8 万元。")
    result=ask(web,"云川环保科技今年回款了多少？",month="2027-02")
    assert result["body"]=="云川环保科技今年净回款 4.8 万元。"
    assert all(step["status"]=="done" for step in result["steps"])
    assert [s["tool"] for s in result["steps"] if "tool" in s]==["find_subjects","cash_summary"]
    facts=provider.facts()
    assert facts[0]["data"]["items"][0]["label"]=="【客户1】"
    assert facts[1]["success"] and facts[1]["data"]["scoped"]
    assert facts[1]["data"]["start"]=="2027-01-01"
    assert facts[1]["data"]["net_received"]=="48000.00"
    assert any(s.get("period")=="2027 年全年" for s in result["sources"])
    assert any("净回款 48000.00 元" in s["detail"] for s in result["steps"])
    assert not any(x in str(facts) for x in ("云川","C08","JR-2709-006"))
    assert "DSML" not in str(result)+str(history(web))+str(provider.requests)
    provider.reply(fn("list_payments"))
    provider.reply("一笔。")
    ask(web,"哪几笔？",thread_id=result["thread_id"])
    assert provider.facts()[0]["data"]["scoped"] and provider.facts()[0]["data"]["start"]=="2027-01-01"


def test_year_cannot_silently_become_the_display_month(web,provider,monkeypatch):
    for module in (agent_context,agent_flow):
        monkeypatch.setattr(module,"day",lambda: "2027-10-08")
    provider.reply(fn("cash_summary",subject="云川环保科技",month="2027-10"))
    provider.reply(fn("cash_summary",subject="云川环保科技",start="2027-01-01",end="2027-10-08"))
    provider.reply("4.8 万元。")
    res=ask(web,"云川环保科技今年回款多少？")
    facts=provider.facts()
    assert not facts[0]["success"] and facts[1]["data"]["net_received"]=="48000.00"
    assert len(res["sources"])==1


def test_ambiguous_search_has_distinct_labels_and_no_auto_selection(web,provider):
    with db.Session.begin() as s:
        s.add(Customer(id="C79",name="云川环保科技",owner_id="S02",team="二组",source="1688",acquired_on="2027-09-09"))
    provider.reply(fn("find_subjects",query="云川环保科技"))
    provider.reply(*packet(args={"customer":"【客户1】"}))
    provider.reply("请说明是哪位销售跟进的客户。")
    result=ask(web,"云川环保科技回款")
    assert len([s for s in result["steps"] if s.get("tool")])==1
    assert "DSML" not in str(result)+str(history(web))
    found=json.loads(provider.requests[1]["messages"][-1]["content"])
    assert len({x["label"] for x in found["data"]["items"]})==2
    assert not provider.tools(1) and not provider.tools(2)


def test_duplicate_call_after_results_only_asks_model_for_plain_answer(web,provider):
    provider.reply(fn("cash_summary",customer="云川环保科技"))
    provider.reply(fn("cash_summary",customer="云川环保科技"))
    provider.reply(*packet(args={"customer":"云川环保科技"}))
    provider.reply("净回款 4.8 万元。")
    ans=ask(web,"云川环保科技的回款")
    assert "DSML" not in str(ans) and "48000.00" in str(provider.requests[-1]["messages"])
    assert len(provider.requests)==4 and not provider.tools()


@pytest.mark.parametrize("tag",["calls","tool_calls","function_calls"])
def test_all_packet_split_points_and_normal_markdown(tag):
    args={"month":"2027-09","limit":2}
    for wire in (packet(args=args,tag=tag),packet(args=args,tag=tag).replace("｜","|")):
        for i in range(len(wire)+1):
            buf=ModelContent()
            assert not (buf.feed(wire[:i])+buf.feed(wire[i:]))
            assert buf.finish({"cash_summary"},False)==[fn("cash_summary",**args)]
    msg="本月金额 < 5 万，A & B。**到账**｜统计\n| 日期 | 金额 |\n|--|--|"
    buf=ModelContent()
    assert "".join(buf.feed(x) for x in msg)==msg
    assert buf.finish(set(),False)==[]


@pytest.mark.parametrize("wire",["<｜DSML｜calls>",'<|DSML|invoke name="other">', "示例 "+packet(),
    packet(args={"limit":3}).replace("</｜DSML｜invoke>",'<｜DSML｜parameter name="limit">2</｜DSML｜parameter></｜DSML｜invoke>'),
    packet().replace("</｜DSML｜calls>","<extra/></｜DSML｜calls>")])
def test_unusable_packets_never_execute(wire):
    buf=ModelContent()
    assert "DSML" not in "".join(buf.feed(c) for c in wire)
    with pytest.raises(ProtocolError):
        buf.finish({"cash_summary"},False)


def test_repeated_malformed_output_fails_cleanly(web,provider):
    provider.reply("我来查一下。<｜DS", "ML｜calls>")
    provider.reply("<|DSML|calls>")
    events=post(web,"查回款")
    assert events[-1]["type"]=="error" and not history(web)
    assert "DSML" not in str(events) and not [e for e in events if e.get("step",{}).get("tool")]
    assert any(e["type"]=="reset" for e in events)


def test_dsml_cannot_call_non_readonly_or_unauthorized_tools(web,provider):
    for tool in ("create_order_draft","not_allowed"):
        provider.reply(packet(tool))
        result=post(web)
        assert result[-1]["type"]=="error" and "DSML" not in str(result)
    assert not history(web) and not web.state()["drafts"]


def test_old_broken_turn_cannot_pollute_history_or_model_memory(web,provider):
    provider.reply("初次回复")
    old=ask(web,"查询回款")
    with db.Session.begin() as s:
        doc=s.scalar(select(Draft).filter_by(kind="chat_turn"))
        msg=json.loads(config.decrypt(doc.payload_enc))
        msg["answer"]=msg["masked"]=packet(args={"customer":"不应显示的旧指令"})
        doc.payload_enc=config.encrypt(config.serialize(msg))
    h=history(web)
    assert "DSML" not in str(h) and h[0]["messages"][0]["retryable"]
    provider.reply("好的。")
    ask(web,"继续",thread_id=old["thread_id"])
    assert "DSML" not in str(provider.requests) and "不应显示的旧指令" not in str(provider.requests)