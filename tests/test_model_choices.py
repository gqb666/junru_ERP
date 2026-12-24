"""Exercise choices through the normal SSE interface with synthetic records."""
import pytest

from backend import config, inquiry_overlap, model_catalog, shop_batch
from test_agent import ask, fn, provider
from test_agent_space import AGENT,save
from test_chat_uploads import upload
from test_commerce import platform
from test_customer_knowledge import SEARCH, support
from test_inquiry_overlap import compare
from test_shop_agent import shop
from test_store_analytics import STORES, allow3


@pytest.mark.parametrize("agent",[False, True])
def test_selecting_workbook_preserves_every_already_granted_tool(web,provider,platform,agent):
    if agent:
        allow3(web)
    send = shop if agent else ask
    provider.reply("可以处理。")
    send(web,"先介绍一下可选的方法")
    provider.reply("可以处理。")
    send(web,"先介绍一下可选的方法",skill="guide:xlsx")
    assert provider.tools(0) == provider.tools(1)
    assert {"execute_script", "load_skill", "web_fetch"} <= provider.tools()
    assert not platform.calls


def test_model_decides_which_days_to_read_even_on_month_question(web,provider,platform):
    allow3(web)
    provider.reply(fn("shop_1688_channel_traffic", store="君如",date="2026-11-01"))
    provider.reply("已查看第一天，其他日期未读取。")
    result=shop(web,"汇报上个月流量")
    assert result["type"]=="done"
    assert [s["tool"] for s in result["steps"] if s.get("tool")]==["shop_1688_channel_traffic"]


def test_explicit_selection_supports_attachment_and_an_unusual_request(web,provider,platform,monkeypatch):
    allow3(web)
    calls=[]
    def sample(turn, store, link, stamp):
        assert len(provider.requests)==2
        calls.append((store,stamp))
        chats, crm = {STORES[0]:("AB","AC"),STORES[1]:("BD","D"),STORES[2]:("BE","C")}[store]
        return inquiry_overlap.Sample(store,stamp,set(chats),set(crm),True,True)
    monkeypatch.setattr(inquiry_overlap, "read_day", sample)
    file_id=upload(web,"约定.md","比较 A、B、C 三家店，之后再讨论图表。")
    provider.reply(fn("read_file"))
    period=compare("2026-11-03","2026-11-03")
    provider.reply(fn(shop_batch.NAME,inquiries=period))
    provider.reply(fn(shop_batch.NAME,inquiries=period,export="相遇的访客"))
    provider.reply("5 个账号里有 2 个跨店。")
    out=shop(web,"把附件说的相遇者用一张清单给我，趋势图先放一放。",file_id=file_id)
    assert out["type"]=="done" and out["details"]["count"]==2
    assert len(calls)==len(set(calls))==3
    facts=provider.facts()
    assert "40.00%" in facts[1]["data"]["comparison"]
    assert facts[2]["data"]["reads"]==0
    assert out["delivery"]["status"]=="delivered"
    assert "shop_1688_inquiry_details" in provider.tools(-1)


def test_greeting_without_a_knowledge_service_is_answered_by_the_model(web, provider):
    agent=save(web,AGENT|dict(name="售后客服",content="基于知识库回答服务政策"))
    provider.reply("您好，想了解哪款产品？")
    result=ask(web,"你好",profile=agent["id"])
    assert result["body"]=="您好，想了解哪款产品？" and not result.get("incomplete")
    assert len(provider.requests)==1


def test_empty_search_is_not_a_stop_instruction(web,provider,support):
    profile,calls,key,_,results=support
    results.extend(['{"results":[]}', '{"results":[{"content":"限当地配送"}]}'])
    provider.reply(fn(key(SEARCH),query="配送规则"))
    provider.reply(fn(key(SEARCH),query="运输范围"))
    provider.reply("限当地配送。")
    out=ask(web,"能送货吗",profile=profile)
    assert out["body"]=="限当地配送。" and not out.get("incomplete")
    assert [args["query"] for _,args in calls]==["配送规则","运输范围"]


def test_public_question_cannot_use_a_ledger_even_if_model_attempts_it(web,provider,support):
    profile,calls,key,_,_=support
    provider.reply(fn("cash_summary",month="2027-09"))
    provider.reply(fn(key(SEARCH),query="上门安装"))
    provider.reply("按地区单独报价。")
    out=ask(web,"上门收费吗",profile=profile)
    assert provider.facts()[0]["error_code"]=="SOURCE_SCOPE"
    assert "328000" not in str(provider.requests) and "328000" not in str(out)
    assert [name for name,_ in calls]==[SEARCH]


def test_tool_directory_can_expand_any_authorized_name():
    def definition(n):
        return {"type":"function", "function":{"name":n, "description":"核对字段",
                "parameters":{"type":"object","properties":{}}}}
    names=["search_capabilities", *(f"read_{i}" for i in range(210))]
    all_specs=[definition(i) for i in names]
    first, note=model_catalog.select(all_specs,[])
    assert len(first)==128 and "read_209" in note
    chosen={"tool":"search_capabilities", "result":{"success":True, "data":{
            "items":[{"kind":"tool","name":"read_209"},{"kind":"tool","name":"not_granted"}]}}}
    promoted,_=model_catalog.select(all_specs,[chosen])
    assert definition("read_209") in promoted and "not_granted" not in config.serialize(promoted)
