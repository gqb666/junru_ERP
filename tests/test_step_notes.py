"""Synthetic public activity, including concurrent tool events and saved history."""
import pytest
from backend import step_notes as notes
from backend.ai_access import TOOL_NAMES
from test_agent import provider,fn,ask
from test_commerce import platform
from test_store_analytics import allow3,D
from test_shop_agent import shop,DETAIL,DAY,BUYER

AD="shop_1688_ad_compare"
MATRIX="shop_1688_ad_matrix"
FLOW="shop_1688_source_compare"


def tools(message):
    return [step for step in message["steps"] if step.get("tool")]


def test_automatic_action_before_result_then_same_history_without_model_caption(web,platform,provider):
    allow3(web)
    provider.reply(fn(AD,**D),fn(MATRIX,**D),fn(FLOW))
    provider.reply("已核对。")
    msg=shop(web,"比较三家店广告和流量")
    ticks=[e["step"] for e in msg["events"] if e["type"]=="step" and e["step"].get("tool")]
    starts={s["id"]:s for s in ticks if s["status"]=="running"}
    assert len(starts)==3 and len(ticks)==6 and len(provider.requests)==2
    final_stage=msg["steps"][-1]
    assert final_stage["title"]=="对照投放和流量来源" and "3 项结果" in final_stage["purpose"]
    assert all(s.get("purpose") and not s.get("caption") and "finding" not in s for s in starts.values())
    for step in tools(msg):
        initial=starts[step["id"]]
        assert initial["tool"]==step["tool"] and initial["purpose"]==step["purpose"]
        assert step in ticks and step.get("finding")
    ads,plans,traffic=tools(msg)
    assert "一条广告询盘" in ads["purpose"] and "¥572.70" in ads["finding"] and "¥27.27" in ads["finding"]
    assert "计划" in plans["purpose"] and "搜索" in traffic["finding"]
    count=len(platform.calls)
    history=web.c.get("/api/chat/1688/history").json()["threads"][0]["messages"][0]
    assert tools(history)==tools(msg) and len(platform.calls)==count and len(provider.requests)==2
    assert "purpose" not in str(provider.requests[-1]["messages"]) and "finding" not in str(provider.requests[-1]["messages"])


def test_message_page_notes_only_use_position_and_speaker_counts(web,platform,provider):
    allow3(web)
    provider.reply(fn(DETAIL,store="君如",date=DAY))
    provider.reply(fn(DETAIL,view="messages",buyer_index=1,limit=1,offset=1))
    provider.reply("已核对。")
    first,page=tools(shop(web,"查看君如用户的对话"))
    assert "CRM" in first["purpose"] and "商品卡片" in first["finding"]
    assert "第 2 段" in page["purpose"] and page["finding"]=="本页买家发言 1 段，店铺回复 0 段。"
    for secret in (BUYER,"请问有现货","13800000000","private_staff","LOGINID_"):
        assert secret not in str([first,page])


def test_public_business_values_are_aggregates_only(web,provider):
    web.use("B01")
    provider.reply(fn("list_orders",customer="云川环保科技"),fn("list_payments",subject="云川环保科技"))
    provider.reply("已完成。")
    orders,cash=tools(ask(web,"云川环保科技的订单回款"))
    assert "签订日期" in orders["purpose"] and "¥128,000.00" in orders["finding"]
    assert "流水" in cash["purpose"] and "¥48,000.00" in cash["finding"]
    for step in (orders,cash):
        assert all(token not in step["purpose"]+step["finding"] for token in ("云川","JR-","customer_id"))
    assert "录入日期" in notes.purpose("list_orders",{"date_basis":"entered"})
    assert "登记金额 ¥9.20" in notes.finding("list_orders",{"date_basis":"entered","entry_amount":"9.20","signed_amount":"95.50"})


def test_rejected_call_does_not_claim_to_have_checked_data(web,provider):
    provider.reply(fn("sales_summary",month="2027-09",password="bad-value"))
    provider.reply("未执行。")
    step,=tools(ask(web,"本月业绩"))
    assert step["status"]=="error" and "purpose" not in step and "finding" not in step


def test_every_registered_tool_has_a_public_action_without_raw_arguments():
    assert all(notes.purpose(tool,{}) for tool in TOOL_NAMES)
    assert all("保密" not in notes.purpose(tool,{"buyer_id":"保密","query":"保密","content":"保密"}) for tool in TOOL_NAMES)
    assert not notes.purpose("not_registered",{})
    assert "付费词" in notes.purpose("shop_1688_ad_waste",{"dimension":"keyword"})
    assert "未跨店去重" in notes.finding("shop_1688_inquiry_compare",dict(summary=[dict(label="店内去重合计",value=34)]))
    assert "暂不合计" in notes.finding("shop_1688_inquiry_compare",dict(note="缺失或不全"))
    assert "未取全" in notes.finding(DETAIL,dict(action="inquiry_messages",note="对话未取全"))
    assert notes.finding("shop_1688_ad_items",dict(columns=["消耗","询盘"],rows=[[15,0],[0,0],[12,None],[21,1]]))=="本页有 1 条记录产生了花费，询盘为零。"


@pytest.mark.parametrize("value",[None,False,float("nan"),"保密内容","无","",{},[]])
def test_no_synthetic_zero_or_text_in_numeric_notes(value):
    assert notes.finding(AD,dict(summary=[dict(label="消耗",value=value)]))==""
    assert not notes.finding("cash_summary",dict(net_received=value))
    assert not notes.finding("shop_1688_ad_keywords",dict(columns=["消耗","询盘"],rows=[[13,value]]))
    assert "为零" in notes.finding(AD,dict(summary=[dict(label="消耗",value=15),dict(label="询盘",value=0)]))


def test_grouped_search_terms_and_products_count_unique_ids_only():
    sample=dict(columns=["商品ID","关键词","消耗","询盘"],rows=[
        ["private-1","private-a",10,2],["private-1","private-b",8,1],["private-2","private-c",5,None]])
    assert notes.finding("shop_1688_ad_items",sample)=="本页有 1 款商品带来询盘。"
    assert notes.finding("shop_1688_ad_keywords",sample)=="本页有 2 个付费词带来询盘。"
    incomplete=dict(columns=["主要流量入口","取数状态"],rows=[["搜索","已核对"],[None,"未开放"]])
    assert notes.finding(FLOW,incomplete)==""
    incomplete["note"]="有店铺未返回可比数据"
    assert "缺少" in notes.finding(FLOW,incomplete)


def test_stage_uses_only_the_previous_batch_and_preserves_failed_states():
    def item(name,ok=True):
        return dict(tool=name,args={"store":"不可公开"},result={"success":ok,"data":{"phone":"不可公开"}})
    for calls,title in [
        ([], "整理已有结果"),
        ([item("find_subjects")], "确认查询范围"),
        ([item("list_orders"),item("list_payments")], "核对订单与回款"),
        ([item("shop_1688_ad_plans")], "核对投放明细"),
        ([item(DETAIL)], "整理询盘记录"),
        ([item("shop_1688_ad_items"),item("shop_1688_ad_keywords")], "整理商品与引流词"),
        ([item("shop_1688_ad_waste")], "核对零询盘消耗"),
        ([item(AD),item(FLOW,False)], "核对查询范围")
    ]:
        heading,explanation=notes.review(calls)
        assert heading==title and "不可公开" not in explanation
    assert "1 项未完成" in notes.review([item(AD),item(FLOW,False)])[1]
