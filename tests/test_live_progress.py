"""Real chat graph with temporary shops, mock provider events and scoped file checks."""
from io import BytesIO
from openpyxl import load_workbook
import pytest

from backend import chat_model,shop_ads
from test_agent import ask,fn,provider
from test_agent_space import global_mcp,remote,service as remote_service
from test_commerce import platform
from test_ad_alias_recovery import customer,PLANS,WINDOW,MATRIX
from test_store_analytics import allow3
from test_shop_agent import shop
from test_workbook_layout import QUESTION,photos


def steps(answer):
    return [s for s in answer["steps"] if s.get("model_step")]


def test_photo_task_opens_each_stage_with_real_facts_and_keeps_summary(web,provider,platform):
    allow3(web)
    provider.reply(("progress","正在逐张核对表头，"),("progress","按图片顺序匹配店铺。"),fn(MATRIX,**WINDOW))
    provider.reply(("progress","已收到投放明细，正在核对每家店的消耗。"),fn(PLANS,store="君如",**WINDOW))
    provider.reply(("progress","正在整理各店的投放指标。"),"核对完成。")
    result=shop(web,QUESTION,**photos(web,"agent1688"))
    assert result["type"]=="done"
    intro,review,final=steps(result)
    assert "3 张图片" in intro["purpose"] and "按图片顺序" in intro["caption"]
    assert review["title"]=="核对 6 条投放明细" and final["title"]=="核对君如的 3 条投放计划"
    assert "各店投放明细返回 6 条" in review["finding"]
    assert "投放计划返回 3 条" in final["finding"]
    assert all(s.get("caption") and s["status"]=="done" for s in steps(result))
    events=result["events"]
    for complete in steps(result):
        start=next(i for i,e in enumerate(events) if e["type"]=="step" and e["step"]["id"]==complete["id"])
        assert events[start]["step"]["status"]=="running"
        assert events[start]["step"].get("finding")==complete.get("finding")
        parts=[(i,e["text"]) for i,e in enumerate(events) if e["type"]=="progress" and e["id"]==complete["id"]]
        assert start<parts[0][0] and "".join(chunk for _,chunk in parts)==complete["caption"]
    stored=web.c.get("/api/chat/1688/history").json()["threads"][0]["messages"][0]
    assert stored["answer"]=="核对完成。" and steps(stored)==steps(result)
    assert all("【进度】" in req["messages"][0]["content"] for req in provider.requests)


def test_language_and_status_without_public_model_text(web,provider):
    provider.reply(("progress","Checking signed orders."),fn("list_orders",month="2027-09"))
    provider.reply("Orders checked.")
    msg=ask(web,"Check signed orders.")
    intro,last=steps(msg)
    assert intro["caption"]=="Checking signed orders." and "caption" not in last
    assert last["finding"]=="Received 1 tool result." and msg["body"]=="Orders checked."
    assert "用户本轮" in provider.requests[-1]["messages"][0]["content"]
    provider.reply(("progress","正在分析 Excel 表头。"),"已确认。")
    assert steps(ask(web,"表头用中文"))[0]["caption"]=="正在分析 Excel 表头。"


@pytest.mark.parametrize("n",[19,40,28,17,53])
def test_plan_page_is_delivered_once_with_accurate_ranges(web,platform,provider,n,monkeypatch):
    allow3(web)
    calls=[]
    def read(link,action,args,start,end):
        calls.append(action)
        return [customer("20261215",i+1,1,1)|{"计划名称":f"推广方案{i}"+("长"*45)} for i in range(n)]
    monkeypatch.setattr(shop_ads.sa,"ad_read",read)
    provider.reply(fn(PLANS,store="君如",**WINDOW))
    if n>50:provider.reply(fn(PLANS,store="君如",offset=50,**WINDOW))
    provider.reply("已完成。")
    msg=shop(web,"列出君如的所有投放计划")
    assert msg["type"]=="done",msg
    params=next(t["function"]["parameters"] for t in provider.requests[0]["tools"] if t["function"]["name"]==PLANS)
    assert params["properties"]["limit"]["maximum"]==50
    pages=[r["data"] for r in provider.facts()]
    assert len(calls)==1 and sum(len(p["rows"]) for p in pages)==n
    assert pages[0]["shown"]==min(n,50) and not pages[-1]["more"]
    labels=[s["summary"] for s in msg["steps"] if s.get("tool")]
    assert all("君如" in v for v in labels)
    if n>50:
        assert pages[0]["next_offset"]==50
        assert "第 1–50 条，共 53 条" in labels[0] and "第 51–53 条，共 53 条" in labels[1]
    else:assert len(labels)==1 and f"{n} 条记录" in labels[0]


def test_old_page_request_does_not_disable_export_or_skip_a_new_filter(web,platform,provider):
    allow3(web)
    provider.reply(fn(PLANS,store="君如",**WINDOW))
    provider.reply(fn(PLANS,store="君如",offset=0,limit=2,**WINDOW))
    provider.reply(fn(PLANS,store="君如",plan="保温工程 · 场景推广",**WINDOW))
    provider.reply(fn("create_workbook",columns=["店铺","计划"],rows=[["君如","保温工程 · 场景推广"]]))
    provider.reply("已导出。")
    msg=shop(web,"查君如的投放计划，只导出保温工程。")
    assert msg["type"]=="done" and [s["tool"] for s in msg["steps"] if s.get("tool")]==[PLANS,PLANS,"create_workbook"]
    assert "create_workbook" in provider.tools(2) and provider.facts()[-2]["data"]["total"]==1
    f=next(s["file_id"] for s in msg["sources"] if "file_id" in s)
    assert load_workbook(BytesIO(web.c.get("/api/work/files/"+f).content)).active.max_column==2


def test_mixed_shop_and_knowledge_base_timeout_preserves_rows_and_history(web,platform,provider,remote_service):
    allow3(web)
    global_mcp(web)
    provider.reply("准备就绪。")
    shop(web,"能使用哪些工具？")
    external=next(n for n in provider.tools() if n.startswith(remote.PREFIX))
    provider.reply(fn(MATRIX,**WINDOW))
    provider.reply(fn(external,title="模拟工程"))
    provider.reply(chat_model.model_timeout())
    provider.reply(chat_model.model_timeout())
    msg=shop(web,QUESTION,**photos(web,"agent1688"))
    assert msg["type"]=="done",msg
    assert len(remote_service)==1 and not provider.tools()
    assert any("超时" in s["title"] for s in steps(msg))
    assert "核对外部资料" in [s["title"] for s in steps(msg)]
    assert not any(e["type"]=="error" for e in msg["events"])
    stored=web.c.get("/api/chat/1688/history").json()["threads"][0]["messages"][0]
    assert "超时" in stored["answer"] and "各店投放明细" in stored["answer"]
    assert "模拟工程已发货" not in stored["answer"] and len(stored["attachments"])==3
    assert stored["steps"]==msg["steps"] and len(stored["sources"])==1
    assert steps(stored)[-1]["partial_result"] is True
