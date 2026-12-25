"""Opt-in local browser flow. Run pytest against this file explicitly after building web/."""
import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import threading
import time

import uvicorn
from openpyxl import load_workbook
from backend import auth, chat_model, config, db, web_tools
from backend.app import app, UI_ORIGIN
from test_action_continuity import book
from test_agent import ask, fn, provider
from test_agent_space import AGENT, SPEC, global_mcp, remote, save, service
from test_commerce import platform
from test_shop_agent import shop
from test_store_analytics import allow3


def test_conversations(web, provider, platform, service, monkeypatch, tmp_path):
    assert not db.use_mysql() and db.engine.dialect.name=="sqlite"
    allow3(web)
    assistant=save(web,AGENT|dict(name="客服问答助手",content="按产品手册回答用户的问题。"))
    reviewer=save(web,AGENT|dict(name="合同复核助手",content="根据授权资料协助审阅合同。"))
    monkeypatch.setitem(SPEC,"readonly",False)
    global_mcp(web)
    group=[
        ("chat", "", "十一月跨部门工作安排", "已核对日程。"),
        ("chat", "", "发货清单与备货数量", "请复核清单。"),
        ("agent1688", "", "比较三店近七天投放", "模拟报表已核对。"),
        ("agent1688", "", "整理询盘买家明细", "复核口径为店内去重。"),
        ("chat", assistant["id"], "保温管规格怎么选", "先确认保温厚度。"),
        ("chat", assistant["id"], "询问现场安装服务", "按现场条件核对报价。"),
        ("chat", reviewer["id"], "核对交货时间与回款节点", "请以签署的合同为准。"),
        ("chat", "", "本周待办和交付时间", "先确认周三的交付安排。"),
    ]
    ids=[]
    for channel,profile,question,answer in group:
        provider.reply(answer)
        out=(shop if channel=="agent1688" else ask)(web,question,profile=profile)
        assert out["type"]=="done"
        ids.append(out["thread_id"])
    web.post("chat/conversations/pin",dict(id=ids[-1],channel="chat",pinned=True))
    monkeypatch.setattr(web_tools, "_provider",lambda *a,**k:[dict(
        url="https://example.org/manual",title="产品选型手册",source="test",snippet="合成资料",published_at="2026-12-20")])

    resumed = {"reads": 0, "summaries": 0}

    async def model(p,m,messages,tools=None,streaming=True):
        text=next(v["content"] for v in reversed(messages) if v["role"]=="user")
        replies=[json.loads(x["content"]) for x in messages if x["role"]=="tool"]
        if "暂停前的记录" in text:
            if not replies:
                resumed["reads"] += 1
                yield fn("cash_summary", month="2027-09")
            else:
                resumed["summaries"] += 1
                if resumed["summaries"] == 1:
                    yield "progress", "使用现有回执继续核对"
                    await asyncio.sleep(25)
                    raise AssertionError("Stopped work must not run to completion")
                assert replies[0]["success"] and replies[0]["tool"] == "cash_summary"
                yield "text", "已从上次的回款记录继续。"
        elif "保留原有数值" in text:
            if not replies:
                yield fn("extend_workbook", version=1, title="五表复核附地区",
                         columns=[dict(sheet=4, header="地区", values=["华东"]*15)])
            else:
                assert replies[-1]["success"]
                yield "text", "第四张表已补充地区，原工作簿仍可下载。"
        elif "离线报告" in text:
            skill = "1688-common-html-report-generator"
            if not replies:
                yield fn("load_skill", id=skill)
            elif len(replies)==1:
                yield fn("run_skill_script", skill_name=skill, script_path="scripts/generate.py")
            else:
                assert replies[-1]["success"]
                yield "text","本地报告已生成，可直接预览。"
        elif "公开" in text:
            if not replies:
                yield fn("web_search", query="产品选型手册")
            else:
                yield "text","已找到产品选型手册，详见来源。"
        elif "五张" in text:
            if not replies:
                yield fn("create_workbook", **book())
            elif len(replies)==1:
                assert replies[0]["location"]["cell"]=="B16"
                yield fn("create_workbook",repair=dict(ref=replies[0]["repair_ref"],edits=[
                    dict(path="/worksheets/3/cells/15/1", value_json="15")]))
            else:
                assert replies[-1]["success"]
                yield "text","**五张表已生成。** 第四张表 B16 已按报价单修正为 15，工作簿可下载。"
        elif "绘制柱状图" in text:
            if not replies:
                yield fn("draw_chart", title="询盘渠道对比", columns=["地区", "询盘人数", "渠道", "统计周期"],
                         rows=[["华东", 12, "线下", "本月"], ["华北", None, "门店", "本月"],
                               ["华东", 8, "线上", "本月"], ["华南", 11, "线上", "本月"]],
                         x="地区", y="询盘人数", kind="bar")
            else:
                yield "text", "三个渠道有可核对的记录。华北门店数据尚未返回。"
        elif "登记项目" in text:
            if not replies:
                tool=next(t["function"]["name"] for t in tools if t["function"]["name"].startswith(remote.PREFIX))
                yield fn(tool,title=text.partition("，")[2] or "核对发货进度")
            else:
                yield "text","项目资料已更新。"
        elif "核对排期" in text:
            if "加上交付日期" not in text:
                yield "progress","核对发货清单"
                await asyncio.sleep(4)
                yield "text","尚未补充日期。"
            else:
                yield "text","已补充交付日期。"
        else:
            yield "text","当前助手已接续原会话。"
    monkeypatch.setattr(chat_model,"stream",model)
    root=Path(__file__).resolve().parents[1]
    server=uvicorn.Server(uvicorn.Config(app,host="127.0.0.1",port=config.WEB_PORT,lifespan="off",
                                        log_level="error",access_log=False))
    folder=Path(os.getenv("JUNRU_EVIDENCE",str(tmp_path/"shots")))
    folder.mkdir(parents=True,exist_ok=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",config.WEB_PORT))
        thread=threading.Thread(target=server.run,kwargs={"sockets":[sock]},daemon=True)
        thread.start()
        try:
            for _ in range(300):
                if server.started:
                    break
                time.sleep(.01)
            assert server.started
            fixture=dict(origin=UI_ORIGIN,ticket=auth.issue_ticket(),output=str(folder),
                         assistant=assistant["id"],ids=ids)
            result=subprocess.run(["node",str(root/"tests"/"ui_conversations.cjs")],
                                  input=json.dumps(fixture).encode(),timeout=160)
            assert result.returncode==0
            wb = load_workbook(folder / "五表复核-模拟数据.xlsx", read_only=True, data_only=True)
            try:
                assert len(wb.worksheets) == 5
                assert sum(sheet.max_row for sheet in wb) == 161
                assert wb.worksheets[3]["B16"].value == 15
                assert wb.worksheets[0]["A33"].value == "明细32"
            finally:
                wb.close()
            wb = load_workbook(folder / "五表复核附地区-模拟数据.xlsx", read_only=True, data_only=True)
            try:
                assert sum(sheet.max_row for sheet in wb) == 161
                assert wb.worksheets[3]["B16"].value == 15
                assert wb.worksheets[3]["C16"].value == "华东"
                assert wb.worksheets[3]["C1"].value == "地区"
            finally:
                wb.close()
            assert "验证报告" in (folder / "本地报告-模拟数据.html").read_text("utf8")
            assert resumed == {"reads": 1, "summaries": 2}
            assert [call[-1]["title"] for call in service] == [
                "核对发货进度", "确认排产计划", "跟进首批交付", "记录发货日期", "更新预计到货日期"
            ]
            assert not platform.calls
        finally:
            server.should_exit=True
            thread.join(10)
