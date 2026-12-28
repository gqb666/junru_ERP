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


def test_sixty_requests_and_sixty_executions_survive_history(web,provider):
    calls=[fn("cash_summary",month=f"{2022+i//12}-{1+i%12:02}",progress="核对各月实际回款和退款记录") for i in range(60)]
    provider.reply(*calls[:2])
    for item in calls[2:]:provider.reply(item)
    provider.reply("已逐月核对。")
    result=ask(web,"按月核对回款记录")
    assert len(provider.requests)==60 and not provider.tools()
    assert all(provider.tools(i) for i in range(59))
    assert len([s for s in result["steps"] if s.get("tool")])==60
    assert result["body"]=="已逐月核对。"
    saved=history(web)[0]["messages"][0]
    assert saved["steps"]==result["steps"] and saved["sources"]==result["sources"]
    assert len(saved["sources"])==60
    provider.reply("已核对上次结果。")
    ask(web,"再说明一下",thread_id=result["thread_id"])
    assert "已逐月核对。" in str(provider.requests[-1]["messages"])


def test_sixty_dsml_and_json_requests_in_one_batch():
    raw=[dict(name="cash_summary",arguments={"month":f"{2022+i//12}-{1+i%12:02}"}) for i in range(60)]
    xml="".join(packet(args=x["arguments"]) for x in raw).replace("</｜DSML｜calls><｜DSML｜calls>","")
    parser=ModelContent()
    assert not parser.feed(xml)
    expected=[("call",x) for x in raw]
    assert parser.finish({"cash_summary"},False)==expected
    assert agent_flow.decode_calls(json.dumps({"calls":raw}),{"cash_summary"})==expected


def test_json_only_model_can_continue_across_batches(web,provider):
    from backend import chat_model
    rejection=chat_model.Unsupported(400)
    rejection.option="tools"
    provider.reply(rejection)
    for month in range(1,6):
        provider.reply(json.dumps({"calls":[dict(name="cash_summary",arguments=dict(month=f"2027-{month:02}"))]}))
    provider.reply("已分月核对。")
    result=ask(web,"分月汇总回款")
    assert result["body"]=="已分月核对。" and len(result["sources"])==5
    assert not any(provider.tools(i) for i in range(1,7))


def test_dsml_store_and_chart_arguments_are_typed():
    for name,args in (("shop_1688_ad_compare",{"stores":["君如","君梦"]}),
                      ("draw_chart",{"columns":["工具","金额"],"rows":[["推广",0.45],["空值",None]]})):
        parser=ModelContent()
        xml=packet(name,{k:json.dumps(v,ensure_ascii=False) for k,v in args.items()}).replace('string="true"','string="false"')
        assert not parser.feed(xml)
        assert parser.finish({name},False)==[fn(name,**args)]


def test_large_chat_payload_keeps_acl_and_aliases_in_round_trip():
    from backend.chat import encode_turn,decode_turn
    msg=dict(question="汇总",answer="按月查询",references=[["client","C12"]],model="fixture",month="2026-12",
             skill="",masked="汇总",steps=[dict(id=str(i),caption="核对数据"*20,detail="已获得数据"*40) for i in range(120)],
             sources=[{"title":"示例"}]*60,aliases={"客户一":"示例"},prior={"calls":[]})
    encrypted=encode_turn(msg)
    assert len(encrypted)<64000 and decode_turn(encrypted)==msg
    assert json.loads(config.decrypt(encrypted))["references"]==msg["references"]
    assert decode_turn(config.encrypt(config.serialize(msg)))==msg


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


def test_duplicate_call_preserves_approved_tools_and_filters_control_packets(web,provider):
    provider.reply(fn("cash_summary",customer="云川环保科技"))
    provider.reply(fn("cash_summary",customer="云川环保科技"))
    provider.reply(*packet(args={"customer":"云川环保科技"}))
    provider.reply("净回款 4.8 万元。")
    ans=ask(web,"云川环保科技的回款")
    assert "DSML" not in str(ans) and "48000.00" in str(provider.requests[-1]["messages"])
    assert len(provider.requests) == 4 and provider.tools() == provider.tools(0)
    assert sum(s.get("tool") == "cash_summary" for s in ans["steps"]) == 1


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


def test_internal_action_payload_is_not_saved_as_answer_text():
    buf=ModelContent()
    with pytest.raises(ProtocolError):
        buf.feed("【动作】创建 Word 报告\\n```json {\\\"command\\\":\\\"python3 build.py\\\"}```")


@pytest.mark.parametrize("payload", [
    "```bash\ncat >> build_doc.py <<'PY'\nfrom docx import Document\nPY\n```",
    "```python\nfrom docx import Document\ndoc.save('outputs/report.docx')\n```",
    "```sh\npython3 generate_report.py\n```",
])
def test_execution_recipe_is_not_saved_as_user_answer(payload):
    buf=ModelContent()
    with pytest.raises(ProtocolError):
        buf.feed(payload)


def test_execution_recipe_split_across_stream_frames_is_rejected():
    buf=ModelContent()
    buf.feed("```bash\n")
    with pytest.raises(ProtocolError):
        buf.feed("cat >> build_doc.py <<'PY'\nfrom docx import Document\nPY\n```")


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
